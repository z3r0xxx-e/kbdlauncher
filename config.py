"""Загрузка, проверка и сохранение JSON-конфигурации KbdLauncher."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_HOTKEY = "ctrl+space"
SUPPORTED_THEME = "dark"
DEFAULT_TERMINAL_SHELL = "cmd"
SUPPORTED_TERMINAL_SHELLS = {"cmd", "powershell"}
DEFAULT_CONFIG_PATH = Path(__file__).resolve().with_name("config.json")


class ConfigError(ValueError):
    """Конфигурационный файл отсутствует, повреждён или содержит неверные поля."""


@dataclass(slots=True)
class AppConfig:
    """Настройки Этапа 1. Поля для будущих этапов только хранятся."""

    hotkey: str = DEFAULT_HOTKEY
    theme: str = SUPPORTED_THEME
    folders_to_index: list[str] = field(default_factory=list)
    project_folder: str = ""
    clipboard_limit: int = 10
    # Необязательное поле Этапа 2. В JSON по умолчанию не пишется, чтобы
    # сохранить прежний формат config.json; добавляется только при отличии от cmd.
    terminal_shell: str = DEFAULT_TERMINAL_SHELL

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "hotkey": self.hotkey,
            "theme": self.theme,
            "folders_to_index": list(self.folders_to_index),
            "project_folder": self.project_folder,
            "clipboard_limit": self.clipboard_limit,
        }
        if self.terminal_shell != DEFAULT_TERMINAL_SHELL:
            data["terminal_shell"] = self.terminal_shell
        return data


def _parse_config(raw: Any) -> AppConfig:
    """Проверяет сырые данные JSON и возвращает типизированный конфиг."""

    if not isinstance(raw, dict):
        raise ConfigError("корень JSON-конфига должен быть объектом")

    defaults = AppConfig()

    hotkey = raw.get("hotkey", defaults.hotkey)
    if not isinstance(hotkey, str) or not hotkey.strip():
        raise ConfigError("поле 'hotkey' должно быть непустой строкой")

    theme = raw.get("theme", defaults.theme)
    if theme != SUPPORTED_THEME:
        raise ConfigError(f"поле 'theme': поддерживается только {SUPPORTED_THEME!r}")

    folders = raw.get("folders_to_index", defaults.folders_to_index)
    if not isinstance(folders, list) or not all(isinstance(item, str) for item in folders):
        raise ConfigError("поле 'folders_to_index' должно быть списком строк")

    project_folder = raw.get("project_folder", defaults.project_folder)
    if not isinstance(project_folder, str):
        raise ConfigError("поле 'project_folder' должно быть строкой")

    clipboard_limit = raw.get("clipboard_limit", defaults.clipboard_limit)
    if (
        isinstance(clipboard_limit, bool)
        or not isinstance(clipboard_limit, int)
        or clipboard_limit <= 0
    ):
        raise ConfigError("поле 'clipboard_limit' должно быть положительным целым числом")

    terminal_shell = raw.get("terminal_shell", defaults.terminal_shell)
    if not isinstance(terminal_shell, str):
        raise ConfigError("поле 'terminal_shell' должно быть строкой 'cmd' или 'powershell'")
    terminal_shell = terminal_shell.strip().casefold()
    if terminal_shell not in SUPPORTED_TERMINAL_SHELLS:
        raise ConfigError("поле 'terminal_shell': поддерживаются только 'cmd' и 'powershell'")

    return AppConfig(
        hotkey=hotkey.strip(),
        theme=theme,
        folders_to_index=list(folders),
        project_folder=project_folder,
        clipboard_limit=clipboard_limit,
        terminal_shell=terminal_shell,
    )


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> AppConfig:
    """Читает и валидирует JSON-конфиг; при ошибке выбрасывает ConfigError."""

    config_path = Path(path)
    try:
        text = config_path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise ConfigError(f"не удалось прочитать {config_path}: {exc}") from exc

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"некорректный JSON в {config_path}: {exc.msg} "
            f"(строка {exc.lineno}, столбец {exc.colno})"
        ) from exc

    try:
        return _parse_config(raw)
    except ConfigError as exc:
        raise ConfigError(f"{config_path}: {exc}") from exc


def save_config(config: AppConfig, path: str | Path = DEFAULT_CONFIG_PATH) -> None:
    """Атомарно сохраняет конфиг в UTF-8 с человекочитаемым форматированием."""

    config_path = Path(path)
    payload = json.dumps(_parse_config(config.to_dict()).to_dict(), ensure_ascii=False, indent=2)
    config_path.parent.mkdir(parents=True, exist_ok=True)

    # Сначала пишем во временный файл рядом, затем подменяем им конфиг целиком.
    temp_path = config_path.with_name(f".{config_path.name}.tmp")
    try:
        temp_path.write_text(payload + "\n", encoding="utf-8")
        os.replace(temp_path, config_path)
    finally:
        temp_path.unlink(missing_ok=True)


def load_or_create_config(path: str | Path = DEFAULT_CONFIG_PATH) -> AppConfig:
    """Читает конфиг, а при первом запуске создаёт файл со значениями по умолчанию."""

    config_path = Path(path)
    if not config_path.exists():
        config = AppConfig()
        save_config(config, config_path)
        return config
    return load_config(config_path)
