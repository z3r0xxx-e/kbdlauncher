"""Объединение результатов поиска и их приоритетная сортировка."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol, Sequence
from urllib.parse import quote_plus
import webbrowser

from core.commands import Command, CommandContext, CommandRegistry


class ResultKind(IntEnum):
    """Приоритетные группы результатов.

    Порядок приоритета (см. priority_bucket): калькулятор → точное совпадение
    системной команды/таймера/cb/оконной команды/автозапуска → точное имя
    программы → программа → файл/папка → URL/домен → Google fallback.
    Эти точные команды всегда идут выше обычных совпадений.
    """

    CALCULATOR = 0
    SYSTEM = 1
    TIMER = 2
    CLIPBOARD = 3
    PROGRAM = 4
    FILE = 5
    URL = 6
    GOOGLE = 7
    # Этап 3c: команды закрытия окон и автозапуска. Значения добавлены в конец,
    # чтобы не сдвигать числовые значения уже существующих видов.
    WINDOW = 8
    AUTOSTART = 9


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
    # Текст статуса после успешного выполнения (таймер: «Таймер запущен: 25:00»).
    status_message: str | None = None


def priority_bucket(result: SearchResult) -> int:
    """Порядок: калькулятор → SYSTEM/TIMER/CLIPBOARD/WINDOW/AUTOSTART → точное имя → PROGRAM → FILE → URL → GOOGLE.

    Калькулятор намеренно выше точного совпадения имени: запрос вида "2+2"
    должен давать результат вычисления, а не случайное совпадение по имени.
    Системные, оконные команды, таймер, история буфера и автозапуск появляются
    только при точном вводе своей команды, поэтому их группа стоит сразу после
    калькулятора и выше точного имени программы с тем же текстом.
    """

    if result.kind is ResultKind.CALCULATOR:
        return 0
    if result.kind in (
        ResultKind.SYSTEM,
        ResultKind.TIMER,
        ResultKind.CLIPBOARD,
        ResultKind.WINDOW,
        ResultKind.AUTOSTART,
    ):
        return 1
    if result.exact:
        return 2
    return int(result.kind)


def sort_results(results: Sequence[SearchResult]) -> list[SearchResult]:
    """Сортирует по приоритетной группе, внутри группы — по score."""

    return sorted(results, key=lambda result: (priority_bucket(result), -result.score))


class SearchProvider(Protocol):
    """Точка расширения для источников результатов (индекс, калькулятор, URL и т.д.)."""

    def search(self, query: str) -> Sequence[SearchResult]: ...


def _open_google(query: str) -> None:
    url = "https://www.google.com/search?q=" + quote_plus(query)
    webbrowser.open(url)


class SearchService:
    """Ищет по реестру команд, добавляет провайдеров и Google fallback."""

    def __init__(
        self,
        registry: CommandRegistry,
        providers: Sequence[SearchProvider] | None = None,
        fallback_provider: SearchProvider | None = None,
    ) -> None:
        self._registry = registry
        self._providers = tuple(providers or ())
        # Внешний fallback (если передан) используется вместо встроенного.
        self._fallback_provider = fallback_provider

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

        # Провайдеры встраиваются в общую сортировку.
        for provider in self._providers:
            results.extend(provider.search(clean_query))

        # Google fallback всегда последний пункт (совместимость со Stage 1/2).
        # При этом реальные результаты (калькулятор/команды/программы/файлы/URL)
        # остаются выше благодаря priority_bucket в sort_results.
        if self._fallback_provider is not None:
            results.extend(self._fallback_provider.search(clean_query))
        else:
            results.append(self._google_fallback(clean_query))
        return sort_results(results)

    @staticmethod
    def _google_fallback(query: str) -> SearchResult:
        """Всегда доступный последний пункт: поиск в Google."""

        command = Command(
            name=f"Найти в Google: {query}",
            aliases=("гугл", "google", "g"),
            description="Открыть поиск в браузере по умолчанию",
            handler=lambda ctx: _open_google(ctx.query),
        )
        return SearchResult(
            title=command.name,
            description=command.description,
            kind=ResultKind.GOOGLE,
            score=0.0,
            exact=False,
            command=command,
            query=query,
        )
