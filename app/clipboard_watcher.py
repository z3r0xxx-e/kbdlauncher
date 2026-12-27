"""Фоновый слушатель буфера обмена (Этап 3b-2).

Подписывается на QClipboard.dataChanged и при появлении нового текста
добавляет его в историю. Никаких опросов по таймеру и записи на диск нет.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Slot
from PySide6.QtGui import QClipboard

from core.clipboard_history import ClipboardHistory


class ClipboardWatcher(QObject):
    """Слушает сигнал dataChanged и пополняет историю непустым текстом."""

    def __init__(
        self,
        clipboard: QClipboard | None,
        history: ClipboardHistory,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._clipboard = clipboard
        self._history = history
        self._connected = False
        signal = getattr(clipboard, "dataChanged", None)
        if signal is not None:
            signal.connect(self._on_clipboard_changed)
            self._connected = True

    @property
    def is_listening(self) -> bool:
        return self._connected

    def stop(self) -> None:
        """Отписывается от буфера; повторный вызов безопасен."""

        if not self._connected:
            return
        self._connected = False
        clipboard = self._clipboard
        if clipboard is None:
            return
        try:
            clipboard.dataChanged.disconnect(self._on_clipboard_changed)
        except (RuntimeError, TypeError):
            # Объект QClipboard уже удалён или сигнал уже отключён.
            pass

    @Slot()
    def _on_clipboard_changed(self) -> None:
        if not self._connected or self._clipboard is None:
            return
        mime = self._clipboard.mimeData()
        if mime is None or not mime.hasText():
            return
        text = mime.text()
        if not isinstance(text, str) or not text.strip():
            # Пустой и состоящий из одних пробелов текст в истории бесполезен.
            return
        self._history.add(text)
