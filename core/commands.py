"""Команда и реестр команд KbdLauncher."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from core.matching import TextMatch, match_text, normalize

if TYPE_CHECKING:
    from config import AppConfig


@dataclass(frozen=True, slots=True)
class CommandContext:
    """Контекст вызова execute(). Пока содержит запрос и настройки приложения."""

    query: str = ""
    config: "AppConfig | None" = None


CommandHandler = Callable[[CommandContext], None]


@dataclass(frozen=True, slots=True)
class Command:
    """Команда с публичным интерфейсом name, aliases, description, match, execute."""

    name: str
    aliases: tuple[str, ...]
    description: str
    handler: CommandHandler = field(compare=False, repr=False)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Имя команды не может быть пустым")
        if not callable(self.handler):
            raise TypeError("handler команды должен быть вызываемым")
        if isinstance(self.aliases, str) or not isinstance(self.aliases, Sequence):
            raise TypeError("aliases должны быть последовательностью строк")
        if any(not isinstance(alias, str) or not alias.strip() for alias in self.aliases):
            raise ValueError("Алиасы команды должны быть непустыми строками")
        object.__setattr__(self, "aliases", tuple(alias.strip() for alias in self.aliases))

    def match(self, query: str) -> TextMatch | None:
        """Возвращает лучшее совпадение по имени или алиасу либо None.

        Имя имеет небольшой приоритет над алиасами при равном качестве.
        Точное совпадение алиаса тоже помечается exact=True — это альтернативное
        имя команды и оно относится к верхней приоритетной группе.
        """

        if not query.strip():
            return None

        best: TextMatch | None = None
        for index, candidate in enumerate((self.name, *self.aliases)):
            found = match_text(query, candidate)
            if found is None:
                continue
            adjusted = TextMatch(score=found.score - index * 2.0, exact=found.exact)
            if best is None or adjusted.score > best.score:
                best = adjusted
        return best

    def execute(self, context: CommandContext) -> None:
        self.handler(context)


@dataclass(frozen=True, slots=True)
class CommandMatch:
    """Команда, найденная реестром, вместе с оценкой совпадения."""

    command: Command
    score: float
    exact: bool


class CommandRegistry:
    """Реестр команд: регистрация по имени и поиск с учётом алиасов."""

    def __init__(self) -> None:
        self._commands: dict[str, Command] = {}

    def register(self, command: Command) -> Command:
        key = normalize(command.name)
        if not key:
            raise ValueError("Имя команды не может быть пустым")
        if key in self._commands:
            raise ValueError(f"Команда уже зарегистрирована: {command.name!r}")
        self._commands[key] = command
        return command

    def unregister(self, name: str) -> bool:
        return self._commands.pop(normalize(name), None) is not None

    def all(self) -> tuple[Command, ...]:
        """Команды в порядке регистрации."""

        return tuple(self._commands.values())

    def search(self, query: str) -> list[CommandMatch]:
        """Возвращает найденные команды: точные выше, затем по score."""

        if not query.strip():
            return []

        matches: list[CommandMatch] = []
        for command in self._commands.values():
            found = command.match(query)
            if found is not None:
                matches.append(CommandMatch(command, found.score, found.exact))

        # Сортировка стабильна: при равенстве сохраняется порядок регистрации.
        return sorted(matches, key=lambda item: (not item.exact, -item.score))

    def __len__(self) -> int:
        return len(self._commands)

    def __iter__(self) -> Iterator[Command]:
        return iter(self._commands.values())
