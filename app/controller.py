"""Связка палитры, трея и глобального хоткея."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtWidgets import QApplication

from app.hotkey import GlobalHotkey, HotkeyRegistrationError
from app.index_manager import IndexManager
from config import AppConfig
from core.commands import Command, CommandContext, CommandRegistry
from core.index import IndexSnapshot
from core.index_search import IndexSearchProvider
from core.search import SearchProvider, SearchResult, SearchService
from ui.palette import PaletteWindow
from ui.tray import TrayIcon

logger = logging.getLogger(__name__)


class KbdLauncherController(QObject):
    """Управляет временем жизни Этапа 1 и связывает независимые компоненты."""

    def __init__(
        self,
        qt_app: QApplication,
        config: AppConfig,
        registry: CommandRegistry,
        parent: QObject | None = None,
        *,
        hotkey: GlobalHotkey | None = None,
        providers: Sequence[SearchProvider] | None = None,
        index_manager: IndexManager | None = None,
        index_provider: IndexSearchProvider | None = None,
    ) -> None:
        super().__init__(parent)
        self._app = qt_app
        self._config = config
        self._started = False
        self._shut_down = False
        self._index_manager = index_manager
        self._index_provider = index_provider

        self._search = SearchService(registry, providers)
        self._palette = PaletteWindow(self._search, hotkey=config.hotkey)
        self._tray = TrayIcon(config.hotkey, self)
        # В тестах можно подменить бэкенд хоткея; в приложении используется keyboard.
        self._hotkey = hotkey if hotkey is not None else GlobalHotkey(self)

        self._palette.result_activated.connect(self._execute_result)
        self._palette.alternate_activated.connect(self._execute_alternate)
        self._palette.visibility_changed.connect(self._tray.set_palette_visible)
        self._tray.toggle_requested.connect(self._palette.toggle)
        self._tray.quit_requested.connect(self.quit)
        self._hotkey.activated.connect(self._on_hotkey_activated, Qt.ConnectionType.QueuedConnection)
        if self._index_manager is not None:
            self._index_manager.updated.connect(self._on_index_updated)
        self._app.aboutToQuit.connect(self.shutdown)

    @property
    def palette(self) -> PaletteWindow:
        return self._palette

    def start(self, *, show_on_start: bool = True) -> None:
        if self._started:
            return
        self._started = True

        if self._index_manager is not None:
            # Кэш читается синхронно, а сканирование уходит в фоновый поток.
            self._index_manager.start()
        self._tray.show()
        self._tray.set_palette_visible(False)

        try:
            self._hotkey.register(self._config.hotkey)
        except HotkeyRegistrationError as exc:
            self._report_hotkey_error(str(exc))

        if show_on_start:
            self._palette.show_palette()

    def _report_hotkey_error(self, message: str) -> None:
        """Не роняем приложение: показываем баннер в палитре и уведомление в трее."""

        logger.error("%s", message)
        self._palette.show_notice(message)
        self._tray.notify("KbdLauncher: хоткей недоступен", message, error=True)

    @Slot()
    def _on_hotkey_activated(self) -> None:
        self._palette.toggle()

    @Slot(object)
    def _execute_result(self, result: SearchResult) -> None:
        if not isinstance(result, SearchResult):
            return
        self._execute_command(result.command, result.query)

    @Slot(object)
    def _execute_alternate(self, result: SearchResult) -> None:
        """Ctrl+Enter: выполнить альтернативное действие (показ файла в Проводнике)."""

        if not isinstance(result, SearchResult) or result.alternate_command is None:
            return
        self._execute_command(result.alternate_command, result.query)

    def _execute_command(self, command: Command, query: str) -> None:
        context = CommandContext(query=query, config=self._config)
        try:
            command.execute(context)
        except Exception:
            # Ошибка одной команды не должна завершать приложение.
            logger.exception("Ошибка выполнения команды %r", getattr(command, "name", command))

    @Slot(object)
    def _on_index_updated(self, snapshot: IndexSnapshot) -> None:
        if not isinstance(snapshot, IndexSnapshot):
            return
        if self._index_provider is not None:
            self._index_provider.set_snapshot(snapshot)
        # Если палитра открыта и в поле уже есть запрос, новые элементы появятся сразу.
        self._palette.refresh_results()
        logger.info("Индекс обновлён: элементов %d", len(snapshot.items))

    def quit(self) -> None:
        self._app.quit()

    @Slot()
    def shutdown(self) -> None:
        """Снимает хоткей и иконку трея; вызывается и при штатном выходе."""

        if self._shut_down:
            return
        self._shut_down = True
        if self._index_manager is not None:
            self._index_manager.stop()
        self._hotkey.unregister()
        self._tray.hide()
