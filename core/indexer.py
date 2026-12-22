"""Сканирование Start Menu и быстрых папок для индекса KbdLauncher."""

from __future__ import annotations

import ctypes
import logging
import os
import stat
import sys
import uuid
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from core.index import IndexItemKind, IndexSnapshot, IndexedItem

logger = logging.getLogger(__name__)

_FOLDER_IDS = {
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "programs": "{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}",
    "common_programs": "{0139D44E-6AFE-49F2-8690-3DAFCAE6FFB8}",
}

_SKIP_NAMES = {"desktop.ini", "thumbs.db"}
_HIDDEN_OR_SYSTEM = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0) | getattr(
    stat, "FILE_ATTRIBUTE_SYSTEM", 0
)


@dataclass(frozen=True, slots=True)
class IndexLocations:
    """Каталоги, которые индексируются, и каталоги быстрых алиасов."""

    start_menu: tuple[Path, ...] = ()
    desktop: Path | None = None
    downloads: Path | None = None
    documents: Path | None = None
    project_folder: Path | None = None
    home: Path = field(default_factory=Path.home)


@dataclass(frozen=True, slots=True)
class QuickFolder:
    alias: str
    name: str
    path: Path


_QUICK_FOLDER_SPECS = (
    ("dl", "Downloads", "downloads"),
    ("docs", "Documents", "documents"),
    ("desk", "Desktop", "desktop"),
    ("proj", "Папка проекта", "project_folder"),
)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _known_folder_path(folder_id: str) -> Path | None:
    """Возвращает реальный путь Known Folder Windows (учитывает OneDrive-редиректы)."""

    if sys.platform != "win32":
        return None

    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        guid = _GUID.from_buffer_copy(uuid.UUID(folder_id).bytes_le)
        raw_path = ctypes.c_wchar_p()

        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        result = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(raw_path))
        if result != 0:
            return None

        try:
            value = raw_path.value
            return Path(value) if value else None
        finally:
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ole32.CoTaskMemFree.restype = None
            ole32.CoTaskMemFree(ctypes.cast(raw_path, ctypes.c_void_p))
    except Exception:  # noqa: BLE001 - API оболочки не должна ронять индексатор
        logger.debug("Не удалось получить Known Folder %s", folder_id, exc_info=True)
        return None


def _fallback_path(name: str) -> Path | None:
    home = Path.home()
    if name == "desktop":
        return home / "Desktop"
    if name == "downloads":
        return home / "Downloads"
    if name == "documents":
        return home / "Documents"

    appdata = os.environ.get("APPDATA")
    if name == "programs":
        base = Path(appdata) if appdata else home / "AppData" / "Roaming"
        return base / "Microsoft" / "Windows" / "Start Menu" / "Programs"

    programdata = os.environ.get("PROGRAMDATA")
    if name == "common_programs":
        base = Path(programdata) if programdata else Path("C:/ProgramData")
        return base / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return None


def _discover_folder(name: str) -> Path | None:
    path = _known_folder_path(_FOLDER_IDS[name])
    if path is None:
        path = _fallback_path(name)
    if path is None or not path.is_dir():
        return None
    return path


def resolve_project_folder(value: str, base_dir: Path | None = None) -> Path | None:
    """Разворачивает project_folder; относительный путь считается от папки конфига."""

    text = value.strip()
    if not text:
        return None

    expanded = os.path.expandvars(os.path.expanduser(text))
    path = Path(expanded)
    if not path.is_absolute() and base_dir is not None:
        path = Path(base_dir) / path
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def discover_locations(
    project_folder: str = "",
    *,
    base_dir: Path | None = None,
) -> IndexLocations:
    """Находит Start Menu, Desktop, Downloads, Documents и project_folder."""

    start_menu: list[Path] = []
    seen: set[str] = set()
    for name in ("programs", "common_programs"):
        path = _discover_folder(name)
        if path is None:
            continue
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            start_menu.append(path)

    return IndexLocations(
        start_menu=tuple(start_menu),
        desktop=_discover_folder("desktop"),
        downloads=_discover_folder("downloads"),
        documents=_discover_folder("documents"),
        project_folder=resolve_project_folder(project_folder, base_dir),
        home=Path.home(),
    )


def available_quick_folders(locations: IndexLocations) -> tuple[QuickFolder, ...]:
    """Возвращает только активные алиасы: пустой/несуществующий project_folder не попадает."""

    folders: list[QuickFolder] = []
    for alias, name, attribute in _QUICK_FOLDER_SPECS:
        path = getattr(locations, attribute)
        if path is not None and path.is_dir():
            folders.append(QuickFolder(alias=alias, name=name, path=path))
    return tuple(folders)


def _path_key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _absolute(path: str | Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def _walk_start_menu(root: Path) -> Iterator[Path]:
    def on_error(error: OSError) -> None:
        logger.warning("Не удалось прочитать часть Start Menu %s: %s", root, error)

    for directory, dirnames, filenames in os.walk(root, onerror=on_error, followlinks=False):
        dirnames.sort(key=str.casefold)
        filenames.sort(key=str.casefold)
        for filename in filenames:
            candidate = Path(directory) / filename
            if candidate.suffix.casefold() == ".lnk":
                yield candidate


def _skip_entry(entry: os.DirEntry[str]) -> bool:
    if entry.name.startswith(".") or entry.name.casefold() in _SKIP_NAMES:
        return True
    try:
        attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attributes & _HIDDEN_OR_SYSTEM)


def _scan_top_level(root: Path, source: str) -> list[IndexedItem]:
    if not root.is_dir():
        return []
    try:
        with os.scandir(root) as iterator:
            entries = sorted(iterator, key=lambda entry: entry.name.casefold())
    except OSError as exc:
        logger.warning("Не удалось прочитать папку индекса %s: %s", root, exc)
        return []

    found: list[IndexedItem] = []
    for entry in entries:
        if _skip_entry(entry):
            continue
        try:
            if entry.is_dir(follow_symlinks=False):
                kind = IndexItemKind.FOLDER
            elif entry.is_file(follow_symlinks=False):
                kind = IndexItemKind.FILE
            else:
                continue
        except OSError:
            continue

        path = _absolute(entry.path)
        found.append(
            IndexedItem(
                name=entry.name,
                path=str(path),
                kind=kind,
                icon=str(path),
                source=source,
            )
        )
    return found


def build_index(locations: IndexLocations) -> IndexSnapshot:
    """Строит полный снимок индекса: ярлыки Start Menu и верхний уровень папок."""

    items: list[IndexedItem] = []
    seen_paths: set[str] = set()

    def add(item: IndexedItem) -> None:
        key = _path_key(item.path)
        if key in seen_paths:
            return
        seen_paths.add(key)
        items.append(item)

    for root in locations.start_menu:
        if not root.is_dir():
            continue
        for shortcut in _walk_start_menu(root):
            name = shortcut.stem.strip()
            if not name:
                continue
            path = _absolute(shortcut)
            add(
                IndexedItem(
                    name=name,
                    path=str(path),
                    kind=IndexItemKind.PROGRAM,
                    icon=str(path),
                    source="start_menu",
                )
            )

    top_level_sources: tuple[tuple[Path | None, str], ...] = (
        (locations.desktop, "desktop"),
        (locations.downloads, "downloads"),
        (locations.documents, "documents"),
        (locations.project_folder, "project_folder"),
    )
    for root, source in top_level_sources:
        if root is None:
            continue
        for item in _scan_top_level(root, source):
            add(item)

    items.sort(key=lambda item: (item.name.casefold(), item.kind.value, item.path.casefold()))
    return IndexSnapshot(
        items=tuple(items),
        updated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
