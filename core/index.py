"""Модель индекса KbdLauncher и его JSON-кэш."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

INDEX_CACHE_VERSION = 1


class IndexItemKind(str, Enum):
    """Тип элемента индекса: ярлык программы, файл или папка."""

    PROGRAM = "program"
    FILE = "file"
    FOLDER = "folder"


@dataclass(frozen=True, slots=True)
class IndexedItem:
    """Один элемент индекса.

    icon — путь-источник для получения системной иконки оболочки Windows.
    UI пытается загрузить её через QFileIconProvider, а при неудаче рисует
    цветную иконку-заглушку по типу результата.
    """

    name: str
    path: str
    kind: IndexItemKind
    icon: str | None = None
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "kind": self.kind.value,
            "icon": self.icon,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "IndexedItem":
        if not isinstance(raw, dict):
            raise ValueError("элемент индекса должен быть объектом")

        name = raw.get("name")
        path = raw.get("path")
        kind_raw = raw.get("kind")
        icon = raw.get("icon")
        source = raw.get("source", "")

        if not isinstance(name, str) or not name.strip():
            raise ValueError("у элемента индекса нет имени")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("у элемента индекса нет пути")
        if not isinstance(kind_raw, str):
            raise ValueError("у элемента индекса неверный тип")
        try:
            kind = IndexItemKind(kind_raw)
        except ValueError as exc:
            raise ValueError(f"неизвестный тип элемента индекса: {kind_raw!r}") from exc
        if icon is not None and not isinstance(icon, str):
            raise ValueError("поле icon должно быть строкой или null")
        if not isinstance(source, str):
            raise ValueError("поле source должно быть строкой")

        return cls(
            name=name.strip(),
            path=path.strip(),
            kind=kind,
            icon=icon or None,
            source=source,
        )


@dataclass(frozen=True, slots=True)
class IndexSnapshot:
    """Неизменяемый снимок индекса, который можно безопасно передавать между потоками."""

    items: tuple[IndexedItem, ...] = ()
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": INDEX_CACHE_VERSION,
            "updated_at": self.updated_at,
            "items": [item.to_dict() for item in self.items],
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "IndexSnapshot":
        if not isinstance(raw, dict):
            raise ValueError("корень кэша индекса должен быть объектом")
        version = raw.get("version", INDEX_CACHE_VERSION)
        if version != INDEX_CACHE_VERSION:
            raise ValueError(f"неподдерживаемая версия кэша индекса: {version!r}")

        raw_items = raw.get("items", [])
        if not isinstance(raw_items, list):
            raise ValueError("поле items кэша индекса должно быть списком")

        items: list[IndexedItem] = []
        skipped = 0
        for raw_item in raw_items:
            try:
                items.append(IndexedItem.from_dict(raw_item))
            except (TypeError, ValueError):
                skipped += 1
        if skipped:
            logger.warning("Кэш индекса: пропущено повреждённых элементов: %d", skipped)

        updated_at = raw.get("updated_at", "")
        if not isinstance(updated_at, str):
            updated_at = ""
        return cls(items=tuple(items), updated_at=updated_at)


def default_index_cache_path() -> Path:
    r"""Путь к кэшу в профиле пользователя: %LOCALAPPDATA%\KbdLauncher\index_cache.json."""

    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return base / "KbdLauncher" / "index_cache.json"


def load_index_cache(path: str | Path) -> IndexSnapshot | None:
    """Читает кэш; отсутствие или повреждение файла не является ошибкой запуска."""

    cache_path = Path(path)
    try:
        text = cache_path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning("Не удалось прочитать кэш индекса %s: %s", cache_path, exc)
        return None

    try:
        raw = json.loads(text)
        return IndexSnapshot.from_dict(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("Кэш индекса %s повреждён и будет перестроен: %s", cache_path, exc)
        return None


def save_index_cache(snapshot: IndexSnapshot, path: str | Path) -> None:
    """Атомарно сохраняет снимок индекса в UTF-8 JSON."""

    cache_path = Path(path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(snapshot.to_dict(), ensure_ascii=False, indent=2)

    temp_path = cache_path.with_name(f".{cache_path.name}.tmp")
    try:
        temp_path.write_text(payload + "\n", encoding="utf-8")
        os.replace(temp_path, cache_path)
    finally:
        temp_path.unlink(missing_ok=True)
