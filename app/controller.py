"""Связка палитры, трея и глобального хоткея."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtWidgets import QApplication

from app.hotkey import GlobalHotkey, HotkeyRegistrationError
from config import AppConfig
from core.commands import CommandContext, CommandRegistry
from core.search import SearchResult, SearchService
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
    ) -> None:
        super().__init__(parent)
        self._app = qt_app
        self._config = config
        self._started = False
        self._shut_down = False

        self._search = SearchService(registry)
        self._palette = PaletteWindow(self._search, hotkey=config.hotkey)
        self._tray = TrayIcon(config.hotkey, self)
        # В тестах можно подменить бэкенд хоткея; в приложении используется keyboard.
        self._hotkey = hotkey if hotkey is not None else GlobalHotkey(self)

        self._palette.result_activated.connect(self._execute_result)
        self._palette.visibility_changed.connect(self._tray.set_palette_visible)
        self._tray.toggle_requested.connect(self._palette.toggle)
        self._tray.quit_requested.connect(self.quit)
        self._hotkey.activated.connect(self._on_hotkey_activated, Qt.ConnectionType.QueuedConnection)
        self._app.aboutToQuit.connect(self.shutdown)

    @property
    def palette(self) -> PaletteWindow:
        return self._palette

    def start(self, *, show_on_start: bool = True) -> None:
        if self._started:
            return
        self._started = True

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
        context = CommandContext(query=result.query, config=self._config)
        try:
            result.command.execute(context)
        except Exception:
            # Ошибка одной команды не должна завершать приложение.
            logger.exception("Ошибка выполнения команды %r", result.command.name)

    def quit(self) -> None:
        self._app.quit()

    @Slot()
    def shutdown(self) -> None:
        """Снимает хоткей и иконку трея; вызывается и при штатном выходе."""

        if self._shut_down:
            return
        self._shut_down = True
        self._hotkey.unregister()
        self._tray.hide()
