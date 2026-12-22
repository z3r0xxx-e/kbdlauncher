"""Объединение результатов поиска и их приоритетная сортировка."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol, Sequence

from core.commands import Command, CommandContext, CommandRegistry


class ResultKind(IntEnum):
    """Приоритетные группы результатов (чем меньше значение, тем выше)."""

    PROGRAM = 0   # команды/программы; на Этапе 1 сюда попадают три заглушки
    FILE = 1      # будущие файлы и папки
    URL = 2       # будущие URL и домены
    GOOGLE = 3    # Google fallback


@dataclass(frozen=True, slots=True)
class SearchResult:
    title: str
    description: str
    kind: ResultKind
    score: float
    exact: bool
    command: Command
    query: str
    # Необязательные поля Этапа 2 добавлены с значениями по умолчанию,
    # чтобы не менять старые позиционные вызовы SearchResult(...).
    icon_path: str | None = None
    alternate_command: Command | None = None


def priority_bucket(result: SearchResult) -> int:
    """0 — точное имя, затем PROGRAM → FILE → URL → GOOGLE (1…4)."""

    return 0 if result.exact else int(result.kind) + 1


def sort_results(results: Sequence[SearchResult]) -> list[SearchResult]:
    """Сортирует по приоритетной группе, внутри группы — по score."""

    return sorted(results, key=lambda result: (priority_bucket(result), -result.score))


class SearchProvider(Protocol):
    """Точка расширения для будущих источников файлов, URL и программ.

    На Этапе 1 конкретные провайдеры намеренно не реализованы. SearchService
    уже умеет принимать их и сортировать результаты по ResultKind.
    """

    def search(self, query: str) -> Sequence[SearchResult]: ...


def _execute_google_stub(query: str) -> None:
    """Заглушка Google fallback: браузер на Этапе 1 не открывается."""

    print(
        f"[KbdLauncher] Заглушка «Поиск в Google»: запрос «{query}» "
        "не отправлен — действие пока не реализовано.",
        flush=True,
    )


class SearchService:
    """Ищет по реестру команд, добавляет провайдеров и Google fallback."""

    def __init__(
        self,
        registry: CommandRegistry,
        providers: Sequence[SearchProvider] | None = None,
    ) -> None:
        self._registry = registry
        self._providers = tuple(providers or ())

    def search(self, query: str) -> list[SearchResult]:
        clean_query = " ".join(query.split())

        if not clean_query:
            # Пустой запрос — просто все зарегистрированные команды.
            return [
                SearchResult(
                    title=command.name,
                    description=command.description,
                    kind=ResultKind.PROGRAM,
                    score=0.0,
                    exact=False,
                    command=command,
                    query="",
                )
                for command in self._registry.all()
            ]

        results = [
            SearchResult(
                title=match.command.name,
                description=match.command.description,
                kind=ResultKind.PROGRAM,
                score=match.score,
                exact=match.exact,
                command=match.command,
                query=clean_query,
            )
            for match in self._registry.search(clean_query)
        ]

        # Будущие провайдеры уже встраиваются в общую сортировку.
        for provider in self._providers:
            results.extend(provider.search(clean_query))

        results.append(self._google_fallback(clean_query))
        return sort_results(results)

    @staticmethod
    def _google_fallback(query: str) -> SearchResult:
        def handler(_context: CommandContext) -> None:
            _execute_google_stub(query)

        fallback_command = Command(
            name="Поиск в Google",
            aliases=(),
            description="Заглушка: Google-поиск появится позже.",
            handler=handler,
        )
        return SearchResult(
            title=f"Искать «{query}» в Google",
            description="Заглушка · переход в браузер пока не реализован",
            kind=ResultKind.GOOGLE,
            score=0.0,
            exact=False,
            command=fallback_command,
            query=query,
        )
