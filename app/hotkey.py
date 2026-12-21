"""Глобальный хоткей Windows через библиотеку keyboard."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)


class HotkeyRegistrationError(RuntimeError):
    """Понятная ошибка регистрации глобального хоткея."""


class GlobalHotkey(QObject):
    """Регистрирует сочетание и передаёт нажатие в GUI-поток через сигнал.

    Callback библиотеки keyboard выполняется в её фоновом потоке, поэтому
    контроллер подключает activated с QueuedConnection.
    """

    activated = Signal()

    def __init__(self, parent: QObject | None = None, *, backend: Any = None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._handle: Any = None
        self._registered = False

    def register(self, hotkey: str) -> None:
        """Регистрирует сочетание или выбрасывает HotkeyRegistrationError."""

        self.unregister()
        combo = hotkey.strip()
        if not combo:
            raise HotkeyRegistrationError(
                "Не удалось зарегистрировать глобальный хоткей: сочетание пустое. "
                "Палитру можно открыть из меню трея."
            )

        backend = self._backend
        if backend is None:
            try:
                import keyboard as backend  # type: ignore[no-redef]
            except ImportError as exc:
                raise HotkeyRegistrationError(
                    "Не удалось зарегистрировать глобальный хоткей: библиотека keyboard не установлена. "
                    "Установите зависимости командой python -m pip install -r requirements.txt. "
                    "Палитру можно открыть из меню трея."
                ) from exc
            self._backend = backend

        try:
            handle = backend.add_hotkey(combo, self._on_hotkey)
        except Exception as exc:
            raise HotkeyRegistrationError(
                f"Не удалось зарегистрировать глобальный хоткей «{combo}»: {exc}. "
                "Проверьте сочетание и запустите KbdLauncher без конфликтующих программ. "
                "Палитру можно открыть из меню трея."
            ) from exc

        self._handle = handle
        self._registered = True

    def unregister(self) -> None:
        """Снимает регистрацию; повторный вызов безопасен."""

        if not self._registered:
            return

        backend = self._backend
        handle = self._handle
        self._registered = False
        self._handle = None
        try:
            backend.remove_hotkey(handle)
        except Exception:
            # При выходе из приложения ошибка снятия хука не должна ронять процесс.
            logger.exception("Не удалось снять глобальный хоткей")

    def _on_hotkey(self) -> None:
        # Этот метод вызывается из потока keyboard; Qt сам поставит сигнал в очередь.
        self.activated.emit()

