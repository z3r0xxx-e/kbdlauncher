"""Провайдеры результатов Этапа 2: индекс, быстрые папки и терминал."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Protocol, Sequence

from core.commands import Command, CommandContext
from core.index import IndexItemKind, IndexSnapshot, IndexedItem
from core.indexer import IndexLocations, QuickFolder
from core.matching import match_text
from core.search import ResultKind, SearchResult

MAX_INDEX_RESULTS = 50
_RESULT_KIND_BY_INDEX_KIND = {
    IndexItemKind.PROGRAM: ResultKind.PROGRAM,
    IndexItemKind.FILE: ResultKind.FILE,
    IndexItemKind.FOLDER: ResultKind.FILE,
}
_INDEX_KIND_LABELS = {
    IndexItemKind.PROGRAM: "Программа",
    IndexItemKind.FILE: "Файл",
    IndexItemKind.FOLDER: "Папка",
}


class Actions(Protocol):
    """Минимальный интерфейс SystemActions, нужный провайдерам."""

    def open_path(self, path: str | Path) -> None: ...

    def reveal_file(self, path: str | Path) -> None: ...

    def open_terminal(self, directory: str | Path, shell: str = "cmd") -> None: ...


class IndexSearchProvider:
    """Ищет по снимку индекса; снимок можно заменить после фонового обновления."""

    def __init__(self, actions: Actions, snapshot: IndexSnapshot | None = None) -> None:
        self._actions = actions
        self._snapshot = snapshot or IndexSnapshot()
        self._lock = threading.Lock()

    @property
    def snapshot(self) -> IndexSnapshot:
        with self._lock:
            return self._snapshot

    def set_snapshot(self, snapshot: IndexSnapshot) -> None:
        with self._lock:
            self._snapshot = snapshot

    def search(self, query: str) -> list[SearchResult]:
        clean_query = " ".join(query.split())
        if not clean_query:
            return []

        matches: list[tuple[float, bool, IndexedItem]] = []
        for item in self.snapshot.items:
            found = match_text(clean_query, item.name)
            if found is not None:
                matches.append((found.score, found.exact, item))

        matches.sort(key=lambda entry: (not entry[1], -entry[0]))
        return [
            self._make_result(item, clean_query, score, exact)
            for score, exact, item in matches[:MAX_INDEX_RESULTS]
        ]

    def _make_result(
        self,
        item: IndexedItem,
        query: str,
        score: float,
        exact: bool,
    ) -> SearchResult:
        description = f"{_INDEX_KIND_LABELS[item.kind]} · {item.path}"
        command = Command(
            name=item.name,
            aliases=(),
            description=description,
            handler=self._open_handler(item.path),
        )

        alternate_command: Command | None = None
        if item.kind is IndexItemKind.FILE:
            alternate_command = Command(
                name=f"Показать в проводнике: {item.name}",
                aliases=(),
                description=description,
                handler=self._reveal_handler(item.path),
            )

        return SearchResult(
            title=item.name,
            description=description,
            kind=_RESULT_KIND_BY_INDEX_KIND[item.kind],
            score=score,
            exact=exact,
            command=command,
            query=query,
            icon_path=item.icon or item.path,
            alternate_command=alternate_command,
        )

    def _open_handler(self, path: str):
        actions = self._actions

        def handler(_context: CommandContext) -> None:
            actions.open_path(path)

        return handler

    def _reveal_handler(self, path: str):
        actions = self._actions

        def handler(_context: CommandContext) -> None:
            actions.reveal_file(path)

        return handler


class QuickFolderProvider:
    """Алиасы dl/docs/desk/proj: каждый ведёт в заранее найденную папку."""

    def __init__(self, actions: Actions, folders: Sequence[QuickFolder]) -> None:
        self._actions = actions
        self._entries: list[tuple[Command, QuickFolder]] = []
        for folder in folders:
            description = f"Быстрый переход · {folder.path}"

            def open_folder(_context: CommandContext, path: str = str(folder.path)) -> None:
                actions.open_path(path)

            command = Command(
                name=folder.name,
                aliases=(folder.alias,),
                description=description,
                handler=open_folder,
            )
            self._entries.append((command, folder))

    def search(self, query: str) -> list[SearchResult]:
        clean_query = " ".join(query.split())
        if not clean_query:
            return []

        results: list[SearchResult] = []
        for command, folder in self._entries:
            found = command.match(clean_query)
            if found is None:
                continue
            results.append(
                SearchResult(
                    title=command.name,
                    description=command.description,
                    kind=ResultKind.FILE,
                    score=found.score,
                    exact=found.exact,
                    command=command,
                    query=clean_query,
                    icon_path=str(folder.path),
                )
            )
        return results


def parse_terminal_query(query: str) -> str | None:
    """Возвращает путь из ``term ...`` / ``> ...``; None, если это не команда терминала."""

    stripped = query.strip()
    if stripped.startswith(">"):
        return stripped[1:].strip()
    if stripped[:4].casefold() == "term" and (len(stripped) == 4 or stripped[4].isspace()):
        return stripped[4:].strip()
    return None


def _strip_quotes(text: str) -> str:
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


class TerminalProvider:
    """Динамическая команда «терминал в папке» для синтаксиса term/>."""

    def __init__(self, actions: Actions, locations: IndexLocations, shell: str = "cmd") -> None:
        normalized_shell = shell.strip().casefold()
        if normalized_shell not in {"cmd", "powershell"}:
            raise ValueError(f"Неподдерживаемая оболочка терминала: {shell!r}")
        self._actions = actions
        self._locations = locations
        self._shell = normalized_shell

    def _shell_label(self) -> str:
        return "PowerShell" if self._shell == "powershell" else "cmd.exe"

    def _default_directory(self) -> Path:
        project_folder = self._locations.project_folder
        if project_folder is not None and project_folder.is_dir():
            return project_folder
        return self._locations.home

    def _resolve_directory(self, raw_path: str) -> Path:
        path_text = _strip_quotes(raw_path.strip())
        if not path_text:
            return self._default_directory()

        expanded = os.path.expandvars(os.path.expanduser(path_text))
        path = Path(expanded)
        if not path.is_absolute():
            path = Path.cwd() / path
        try:
            return path.resolve()
        except OSError:
            return path.absolute()

    def search(self, query: str) -> list[SearchResult]:
        raw_path = parse_terminal_query(query)
        if raw_path is None:
            return []

        clean_query = " ".join(query.split())
        directory = self._resolve_directory(raw_path)
        exists = directory.is_dir()
        shell_label = self._shell_label()

        if exists:
            title = f"Терминал: {directory}"
            description = f"{shell_label} · рабочая папка {directory}"
        else:
            title = "Терминал: папка не найдена"
            description = f"{shell_label} · {directory}"

        actions = self._actions
        shell = self._shell

        def handler(_context: CommandContext) -> None:
            if not exists:
                print(
                    f"[KbdLauncher] Папка для терминала не найдена: {directory}",
                    file=sys.stderr,
                    flush=True,
                )
                return
            actions.open_terminal(directory, shell)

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
                kind=ResultKind.PROGRAM,
                score=990.0,
                exact=False,
                command=command,
                query=clean_query,
            )
        ]
