"""Реальные системные действия Этапа 2: open/reveal/terminal."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def terminal_command(shell: str) -> list[str]:
    """Команда для интерактивного терминала выбранной оболочки."""

    key = shell.strip().casefold()
    if key == "cmd":
        return [os.environ.get("COMSPEC") or "cmd.exe"]
    if key == "powershell":
        executable = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
        return [executable, "-NoExit"]
    raise ValueError(f"Неподдерживаемая оболочка терминала: {shell!r}")


class SystemActions:
    """Изолирует вызовы ОС, чтобы команды и провайдеры было легко тестировать."""

    def open_path(self, path: str | Path) -> None:
        """Открыть файл, папку или ярлык ассоциированной программой Windows."""

        os.startfile(os.fspath(path))  # type: ignore[attr-defined]

    def reveal_file(self, path: str | Path) -> None:
        """Открыть Проводник с выделенным файлом (аргумент /select,<path>)."""

        subprocess.Popen(["explorer", f"/select,{os.fspath(path)}"])

    def open_terminal(self, directory: str | Path, shell: str = "cmd") -> None:
        """Открыть новое окно cmd/PowerShell с рабочей директорией directory."""

        cwd = Path(directory)
        if not cwd.is_dir():
            raise FileNotFoundError(f"Папка для терминала не найдена: {cwd}")

        args = terminal_command(shell)
        creation_flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        subprocess.Popen(args, cwd=str(cwd), creationflags=creation_flags)

