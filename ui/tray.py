"""Трей-иконка KbdLauncher с меню «показать/скрыть» и «выход»."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ui.icons import make_app_icon


class TrayIcon(QObject):
    toggle_requested = Signal()
    quit_requested = Signal()

    def __init__(self, hotkey: str, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self._tray = QSystemTrayIcon(make_app_icon(), self)
        self._base_tooltip = f"KbdLauncher · {hotkey}"
        self._tray.setToolTip(self._base_tooltip)

        self._menu = QMenu()
        self._toggle_action = QAction("Показать палитру", self)
        self._toggle_action.triggered.connect(lambda _checked=False: self.toggle_requested.emit())
        self._quit_action = QAction("Выход", self)
        self._quit_action.triggered.connect(lambda _checked=False: self.quit_requested.emit())
        self._menu.addAction(self._toggle_action)
        self._menu.addSeparator()
        self._menu.addAction(self._quit_action)
        self._tray.setContextMenu(self._menu)

        # Одиночный клик по иконке тоже переключает палитру. Правый клик открывает меню.
        self._tray.activated.connect(self._on_activated)

    def show(self) -> None:
        self._tray.show()

    def hide(self) -> None:
        self._tray.hide()

    def set_palette_visible(self, visible: bool) -> None:
        self._toggle_action.setText("Скрыть палитру" if visible else "Показать палитру")

    @property
    def tooltip(self) -> str:
        """Текущий tooltip трея (используется тестами и для отладки)."""

        return self._tray.toolTip()

    def set_timer_remaining(self, remaining: str | None) -> None:
        """Показывает в tooltip оставшееся время таймера; None — обычный текст."""

        if remaining is None:
            self._tray.setToolTip(self._base_tooltip)
        else:
            self._tray.setToolTip(f"Таймер: {remaining}")

    def notify(self, title: str, message: str, *, error: bool = False) -> bool:
        """Показывает системное уведомление, если системный трей доступен."""

        if not QSystemTrayIcon.isSystemTrayAvailable():
            return False
        icon = (
            QSystemTrayIcon.MessageIcon.Warning
            if error
            else QSystemTrayIcon.MessageIcon.Information
        )
        self._tray.showMessage(title, message, icon, 10000)
        return True

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_requested.emit()

