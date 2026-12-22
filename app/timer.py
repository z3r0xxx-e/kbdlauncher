"""Обратный отсчёт для команды "t": один таймер, состояние только в памяти."""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from core.duration import duration_message, format_clock


class CountdownTimer(QObject):
    """Один таймер на приложение: секундный тик, сигналы для трея и уведомлений."""

    remaining_changed = Signal(str)  # "24:59"
    finished = Signal(str)  # "25 минут истекло"
    started = Signal(int)  # длительность в секундах
    cancelled = Signal()  # таймер остановлен (в т.ч. новым запуском)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(parent)
        # Часы подменяемы, чтобы тесты не ждали реальные минуты.
        self._clock = clock
        self._deadline = 0.0
        self._total = 0
        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._on_tick)

    @property
    def is_active(self) -> bool:
        return self._tick.isActive()

    @property
    def total_seconds(self) -> int:
        return self._total

    def remaining_seconds(self) -> int:
        if not self.is_active:
            return 0
        return max(0, math.ceil(self._deadline - self._clock()))

    def remaining_text(self) -> str | None:
        if not self.is_active:
            return None
        return format_clock(self.remaining_seconds())

    def start(self, seconds: int) -> None:
        if seconds <= 0:
            raise ValueError("Длительность таймера должна быть положительной")
        # Один таймер одновременно: новый запуск заменяет предыдущий.
        self.cancel()
        self._total = int(seconds)
        self._deadline = self._clock() + self._total
        self._tick.start()
        self.started.emit(self._total)
        self.remaining_changed.emit(self.remaining_text() or "00:00")

    def cancel(self) -> None:
        was_active = self._tick.isActive()
        self._tick.stop()
        self._deadline = 0.0
        self._total = 0
        if was_active:
            self.cancelled.emit()

    def _on_tick(self) -> None:
        remaining = self.remaining_seconds()
        if remaining <= 0:
            total = self._total
            self.cancel()
            self.remaining_changed.emit("00:00")
            self.finished.emit(duration_message(total))
            return
        self.remaining_changed.emit(format_clock(remaining))
