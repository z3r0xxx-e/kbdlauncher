"""Связка палитры, трея и глобального хоткея."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtWidgets import QApplication

from app.hotkey import GlobalHotkey, HotkeyRegistrationError
from app.index_manager import IndexManager
from app.timer import CountdownTimer
from config import AppConfig
from core.commands import Command, CommandContext, CommandRegistry
from core.index import IndexSnapshot
from core.index_search import IndexSearchProvider
from core.matching import normalize
from core.search import ResultKind, SearchProvider, SearchResult, SearchService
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
        timer: CountdownTimer | None = None,
        confirmation_timeout_ms: int = 5000,
    ) -> None:
        super().__init__(parent)
        self._app = qt_app
        self._config = config
        self._started = False
        self._shut_down = False
        self._index_manager = index_manager
        self._index_provider = index_provider
        # Таймер Этапа 3b живёт всё время работы приложения (один на приложение).
        self._timer = timer if timer is not None else CountdownTimer(self)
        self._confirmation_timeout_ms = max(1, int(confirmation_timeout_ms))
        self._pending_system: SearchResult | None = None
        self._confirm_timer = QTimer(self)
        self._confirm_timer.setSingleShot(True)
        self._confirm_timer.timeout.connect(self._cancel_system_confirmation)

        self._search = SearchService(registry, providers)
        self._palette = PaletteWindow(self._search, hotkey=config.hotkey)
        self._tray = TrayIcon(config.hotkey, self)
        # В тестах можно подменить бэкенд хоткея; в приложении используется keyboard.
        self._hotkey = hotkey if hotkey is not None else GlobalHotkey(self)

        self._palette.result_activated.connect(self._execute_result)
        self._palette.alternate_activated.connect(self._execute_alternate)
        self._palette.confirmation_submitted.connect(self._on_confirmation_submitted)
        self._palette.confirmation_cancelled.connect(self._cancel_system_confirmation)
        self._palette.visibility_changed.connect(self._tray.set_palette_visible)
        self._tray.toggle_requested.connect(self._palette.toggle)
        self._tray.quit_requested.connect(self.quit)
        self._hotkey.activated.connect(self._on_hotkey_activated, Qt.ConnectionType.QueuedConnection)
        if self._index_manager is not None:
            self._index_manager.updated.connect(self._on_index_updated)
        self._timer.remaining_changed.connect(self._on_timer_remaining)
        self._timer.finished.connect(self._on_timer_finished)
        self._timer.cancelled.connect(self._on_timer_cancelled)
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
        if result.kind is ResultKind.SYSTEM:
            # Системные команды сначала спрашивают подтверждение "y".
            self._begin_system_confirmation(result)
            return
        self._execute_command(result.command, result.query, result=result)

    @Slot(object)
    def _execute_alternate(self, result: SearchResult) -> None:
        """Ctrl+Enter: выполнить альтернативное действие (показ файла в Проводнике)."""

        if not isinstance(result, SearchResult) or result.alternate_command is None:
            return
        self._execute_command(result.alternate_command, result.query, result=result)

    def _execute_command(
        self, command: Command, query: str, *, result: SearchResult | None = None
    ) -> bool:
        context = CommandContext(query=query, config=self._config)
        try:
            command.execute(context)
        except Exception as exc:
            # Ошибка одной команды не должна завершать приложение: показываем её в палитре.
            logger.exception("Ошибка выполнения команды %r", getattr(command, "name", command))
            self._palette.show_notice(f"Не удалось выполнить: {exc}")
            return False

        if result is not None:
            if result.kind == ResultKind.CALCULATOR:
                # Значение берём из заголовка ("= 8"), а не из query (там выражение).
                value = result.title.removeprefix("= ").strip()
                self._palette.show_status(f"Скопировано: {value}")
            elif result.status_message:
                self._palette.show_status(result.status_message)
        return True

    @property
    def timer(self) -> CountdownTimer:
        return self._timer

    def _begin_system_confirmation(self, result: SearchResult) -> None:
        """Первый Enter на системной команде: баннер и ожидание "y" (5 секунд)."""

        self._pending_system = result
        self._palette.begin_confirmation(result.description)
        self._confirm_timer.start(self._confirmation_timeout_ms)

    @Slot(str)
    def _on_confirmation_submitted(self, text: str) -> None:
        result = self._pending_system
        self._confirm_timer.stop()
        self._pending_system = None
        self._palette.end_confirmation()
        if result is None:
            return
        if normalize(text) == "y":
            if self._execute_command(result.command, result.query, result=result):
                self._palette.hide_palette()
        else:
            # Любой ввод, кроме y, — отмена без выполнения.
            self._palette.hide_palette()

    @Slot()
    def _cancel_system_confirmation(self) -> None:
        """Esc или истечение 5 секунд: отменяем ожидающее системное действие."""

        if self._pending_system is None:
            return
        self._pending_system = None
        self._confirm_timer.stop()
        self._palette.end_confirmation()
        self._palette.hide_palette()

    @Slot(str)
    def _on_timer_remaining(self, remaining: str) -> None:
        self._tray.set_timer_remaining(remaining)

    @Slot()
    def _on_timer_cancelled(self) -> None:
        self._tray.set_timer_remaining(None)

    @Slot(str)
    def _on_timer_finished(self, message: str) -> None:
        self._tray.set_timer_remaining(None)
        self._tray.notify("Таймер", message)
        self._beep()

    def _beep(self) -> None:
        """Звуковой сигнал таймера; отдельный метод, чтобы тесты могли подменить."""

        QApplication.beep()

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
        self._confirm_timer.stop()
        self._timer.cancel()
        if self._index_manager is not None:
            self._index_manager.stop()
        self._hotkey.unregister()
        self._tray.hide()
