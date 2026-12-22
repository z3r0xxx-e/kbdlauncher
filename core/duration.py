"""Разбор и форматирование длительностей для таймера Этапа 3b."""

from __future__ import annotations

import re

_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600}
_DURATION_RE = re.compile(r"^(\d+)([smh])?$")


def parse_duration(text: str) -> int | None:
    """Разбирает "25", "90s", "5m", "1h" в секунды; None — если формат неверный.

    По умолчанию единица — минуты, как в команде "t 25".
    """

    match = _DURATION_RE.match(text.strip().casefold())
    if match is None:
        return None
    amount = int(match.group(1))
    if amount <= 0:
        return None
    return amount * _UNIT_SECONDS[match.group(2) or "m"]


def format_clock(total_seconds: int) -> str:
    """MM:SS либо H:MM:SS для часовых таймеров."""

    total = max(0, int(total_seconds))
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def format_human(total_seconds: int) -> str:
    """Короткая подпись длительности: "25 мин", "90 сек", "1 ч"."""

    total = max(0, int(total_seconds))
    if total and total % 3600 == 0:
        return f"{total // 3600} ч"
    if total and total % 60 == 0:
        return f"{total // 60} мин"
    return f"{total} сек"


def _plural(number: int, one: str, few: str, many: str) -> str:
    if number % 10 == 1 and number % 100 != 11:
        return one
    if 2 <= number % 10 <= 4 and not 12 <= number % 100 <= 14:
        return few
    return many


def duration_message(total_seconds: int) -> str:
    """Текст уведомления: "25 минут истекло" / "10 секунд истекло"."""

    if total_seconds % 60 == 0:
        minutes = total_seconds // 60
        return f"{minutes} {_plural(minutes, 'минута', 'минуты', 'минут')} истекло"
    return f"{total_seconds} {_plural(total_seconds, 'секунда', 'секунды', 'секунд')} истекло"
