"""Команда таймера Этапа 3b: "t 25", "t 90s", "t cancel"."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from core.commands import Command
from core.duration import format_clock, format_human, parse_duration
from core.matching import normalize
from core.search import ResultKind, SearchResult

_PREFIXES = {"t", "timer", "таймер"}
_CANCEL_WORDS = {"cancel", "off", "отмена", "стоп"}


class TimerLike(Protocol):
    """Минимальный интерфейс таймера, нужный провайдеру (легко подменить в тестах)."""

    @property
    def is_active(self) -> bool: ...

    def remaining_text(self) -> str | None: ...

    def start(self, seconds: int) -> None: ...

    def cancel(self) -> None: ...


@dataclass(frozen=True, slots=True)
class TimerRequest:
    """Разобранный запрос: start/cancel/status/invalid и длительность в секундах."""

    kind: str
    seconds: int = 0


def parse_timer_query(query: str) -> TimerRequest | None:
    """Возвращает запрос таймера или None, если это не команда "t ..."."""

    parts = normalize(query).split()
    if not parts or parts[0] not in _PREFIXES:
        return None
    arguments = parts[1:]
    if not arguments:
        return TimerRequest("status")
    if len(arguments) > 1:
        return TimerRequest("invalid")
    argument = arguments[0]
    if argument in _CANCEL_WORDS:
        return TimerRequest("cancel")
    seconds = parse_duration(argument)
    if seconds is None:
        return TimerRequest("invalid")
    return TimerRequest("start", seconds)


class TimerProvider:
    """Первый результат для "t 25" — запуск таймера; "t" — статус или подсказка."""

    def __init__(self, timer: TimerLike) -> None:
        self._timer = timer

    def search(self, query: str) -> list[SearchResult]:
        request = parse_timer_query(query)
        if request is None:
            return []

        if request.kind == "start":
            seconds = request.seconds
            title = f"Запустить таймер на {format_human(seconds)}"
            description = "Enter — запустить · t cancel — отменить"
            handler = lambda _ctx: self._timer.start(seconds)
            status = f"Таймер запущен: {format_clock(seconds)}"
        elif request.kind == "cancel":
            active = self._timer.is_active
            title = "Отменить таймер"
            description = "Таймер будет остановлен" if active else "Активного таймера нет"
            handler = lambda _ctx: self._timer.cancel()
            status = "Таймер отменён" if active else "Активного таймера нет"
        elif request.kind == "invalid":
            title = "Не понял длительность таймера"
            description = "Формат: t 25, t 90s, t 5m, t 1h"
            handler = lambda _ctx: None
            status = "Формат: t 25, t 90s, t 5m, t 1h"
        else:
            remaining = self._timer.remaining_text()
            if remaining is not None:
                title = f"Осталось: {remaining}"
                description = "Таймер активен · t cancel — отменить"
                status = f"Осталось: {remaining}"
            else:
                title = "t <минуты> — запустить таймер"
                description = "Например: t 25, t 90s, t 5m, t 1h"
                status = description
            handler = lambda _ctx: None

        command = Command(
            name=title,
            aliases=(),
            description=description,
            handler=handler,
        )
        return [
            SearchResult(
                title=title,
                description=description,
                kind=ResultKind.TIMER,
                score=900.0,
                exact=False,
                command=command,
                query=query,
                status_message=status,
            )
        ]
