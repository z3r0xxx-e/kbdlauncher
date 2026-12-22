"""Провайдеры Этапа 3a: калькулятор, URL/домен, Google fallback."""

from __future__ import annotations

import re
import webbrowser
from dataclasses import dataclass
from typing import Callable, Sequence
from urllib.parse import quote_plus

from core.calculator import looks_like_expression, safe_calculate
from core.commands import Command
from core.search import ResultKind, SearchProvider, SearchResult


@dataclass(slots=True)
class ClipboardActions:
    """Абстракция буфера обмена (в тестах подменяется)."""

    copy_text: Callable[[str], None]

    def copy(self, text: str) -> None:
        self.copy_text(text)


_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
# Домен: метки из букв/цифр/дефисов, минимум одна точка и TLD из 2+ букв.
_DOMAIN_RE = re.compile(
    r"^(?=.{3,253}$)(?!-)([A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,63}(:\d+)?(/[\w./?%&=+#~:@-]*)?$"
)


def is_url_query(query: str) -> bool:
    q = query.strip()
    if not q or " " in q:
        return False
    if _URL_RE.match(q):
        return True
    # localhost с портом/путём тоже удобно открывать.
    if q.lower().startswith("localhost") and (":" in q or "/" in q or q.lower() == "localhost"):
        return _DOMAIN_LIKE_LOCALHOST(q)
    return bool(_DOMAIN_RE.match(q))


def _DOMAIN_LIKE_LOCALHOST(q: str) -> bool:
    return bool(re.match(r"^localhost(?::\d+)?(?:/.*)?$", q, re.IGNORECASE))


def normalize_url(query: str) -> str:
    q = query.strip()
    if _URL_RE.match(q):
        return q
    return "https://" + q


def _open_url(url: str) -> None:
    webbrowser.open(url)


class CalculatorProvider(SearchProvider):
    def __init__(self, clipboard: ClipboardActions) -> None:
        self._clipboard = clipboard

    def search(self, query: str) -> Sequence[SearchResult]:
        if not looks_like_expression(query):
            return []
        value = safe_calculate(query)
        if value is None:
            return []

        def _copy(_ctx):
            self._clipboard.copy(value)

        cmd = Command(
            name=f"= {value}",
            aliases=(),
            description="Скопировать результат в буфер обмена",
            handler=_copy,
        )
        return [
            SearchResult(
                title=f"= {value}",
                description="Enter — скопировать результат в буфер обмена",
                kind=ResultKind.CALCULATOR,
                score=1000.0,
                exact=False,
                command=cmd,
                query=query,
            )
        ]


class UrlProvider(SearchProvider):
    def search(self, query: str) -> Sequence[SearchResult]:
        if not is_url_query(query):
            return []
        url = normalize_url(query)

        def _open(_ctx):
            _open_url(url)

        cmd = Command(
            name=f"Открыть {url}",
            aliases=(),
            description="Открыть ссылку в браузере по умолчанию",
            handler=_open,
        )
        return [
            SearchResult(
                title=f"Открыть {url}",
                description="Открыть ссылку в браузере по умолчанию",
                kind=ResultKind.URL,
                score=900.0,
                exact=False,
                command=cmd,
                query=query,
            )
        ]


class GoogleFallbackProvider(SearchProvider):
    """Fallback «Найти в Google» — показывается только когда других результатов нет."""

    def search(self, query: str) -> Sequence[SearchResult]:
        q = query.strip()
        if not q:
            return []
        url = "https://www.google.com/search?q=" + quote_plus(q)

        def _open(_ctx):
            _open_url(url)

        cmd = Command(
            name=f"Найти в Google: {q}",
            aliases=(),
            description="Открыть поиск в браузере по умолчанию",
            handler=_open,
        )
        return [
            SearchResult(
                title=f"Найти в Google: {q}",
                description="Открыть поиск в браузере по умолчанию",
                kind=ResultKind.GOOGLE,
                score=0.0,
                exact=False,
                command=cmd,
                query=q,
            )
        ]
