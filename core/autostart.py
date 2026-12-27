r"""Автозапуск KbdLauncher через реестр Windows (Этап 3c).

Для текущего пользователя, без прав администратора, в
HKCU\Software\Microsoft\Windows\CurrentVersion\Run записывается строковое
значение KbdLauncher с командой запуска pythonw.exe и абсолютного main.py.
Используется только стандартный модуль winreg; COM и ярлыки не нужны.
"""

from __future__ import annotations

import sys
import winreg
from pathlib import Path
from typing import Protocol

from core.commands import Command
from core.matching import normalize
from core.search import ResultKind, SearchResult

# Ветка HKEY_CURRENT_USER, в которую Windows читает пользовательский автозапуск.
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "KbdLauncher"


class AutostartError(RuntimeError):
    """Ошибка настройки автозапуска; текст показывается в палитре."""


class RegistryStore(Protocol):
    """Минимальный интерфейс хранилища значений Run для тестов."""

    def exists(self, value_name: str) -> bool: ...

    def read(self, value_name: str) -> object | None: ...

    def write(self, value_name: str, command: str) -> None: ...

    def delete(self, value_name: str) -> bool: ...


class WindowsRegistryStore:
    r"""Хранилище в HKCU\Software\Microsoft\Windows\CurrentVersion\Run."""

    @staticmethod
    def _close(key) -> None:
        if key is None:
            return
        try:
            winreg.CloseKey(key)
        except OSError:
            pass

    @staticmethod
    def _open(access: int):
        return winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, access
        )

    def exists(self, value_name: str) -> bool:
        key = None
        try:
            key = self._open(winreg.KEY_QUERY_VALUE)
            winreg.QueryValueEx(key, value_name)
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise AutostartError(
                f"Не удалось проверить автозапуск в реестре: {exc}"
            ) from exc
        finally:
            self._close(key)

    def read(self, value_name: str) -> object | None:
        key = None
        try:
            key = self._open(winreg.KEY_QUERY_VALUE)
            data, _value_type = winreg.QueryValueEx(key, value_name)
            return data
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise AutostartError(
                f"Не удалось проверить автозапуск в реестре: {exc}"
            ) from exc
        finally:
            self._close(key)

    def write(self, value_name: str, command: str) -> None:
        key = None
        try:
            key = winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
            )
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, command)
        except OSError as exc:
            raise AutostartError(
                f"Не удалось включить автозапуск: {exc}"
            ) from exc
        finally:
            self._close(key)

    def delete(self, value_name: str) -> bool:
        key = None
        try:
            key = self._open(winreg.KEY_SET_VALUE)
            winreg.DeleteValue(key, value_name)
            return True
        except FileNotFoundError:
            # Нет ни ключа Run, ни самого значения — выключать уже нечего.
            return False
        except OSError as exc:
            raise AutostartError(
                f"Не удалось выключить автозапуск: {exc}"
            ) from exc
        finally:
            self._close(key)


class AutostartActions:
    """Включает, выключает и проверяет автозапуск текущего пользователя."""

    def __init__(
        self,
        *,
        pythonw_path: Path | None = None,
        main_script: Path | None = None,
        registry_store: RegistryStore | None = None,
        value_name: str = RUN_VALUE_NAME,
    ) -> None:
        self._pythonw_path = (
            Path(pythonw_path)
            if pythonw_path is not None
            else Path(sys.executable).with_name("pythonw.exe")
        )
        self._main_script = (
            Path(main_script)
            if main_script is not None
            else Path(__file__).resolve().parents[1] / "main.py"
        )
        self._registry = (
            registry_store if registry_store is not None else WindowsRegistryStore()
        )
        self._value_name = value_name

    @property
    def pythonw_path(self) -> Path:
        return self._pythonw_path

    @property
    def main_script(self) -> Path:
        return self._main_script

    @property
    def project_dir(self) -> Path:
        return self._main_script.parent

    @property
    def value_name(self) -> str:
        return self._value_name

    @property
    def registry_path(self) -> str:
        return f"HKCU\\{RUN_KEY_PATH}"

    @property
    def command(self) -> str:
        """Команда для значения Run: оба пути заключены в кавычки."""

        return f'"{self._pythonw_path}" "{self._main_script}"'

    def is_enabled(self) -> bool:
        return self._registry.exists(self._value_name)

    def enable(self) -> bool:
        """Записывает команду в Run; возвращает True, если значение изменилось."""

        command = self.command
        previous = self._registry.read(self._value_name)
        # Пишем всегда: это заодно заменяет устаревший путь или неверный тип.
        self._registry.write(self._value_name, command)
        return previous != command

    def disable(self) -> bool:
        """Удаляет значение Run; возвращает False, если его уже не было."""

        return self._registry.delete(self._value_name)


class AutostartProvider:
    """Команда autostart и её русские алиасы."""

    NAMES = ("autostart", "автозапуск", "старт")

    def __init__(self, actions: AutostartActions) -> None:
        self._actions = actions

    @property
    def actions(self) -> AutostartActions:
        return self._actions

    def search(self, query: str) -> list[SearchResult]:
        parts = normalize(query).split()
        if not parts or parts[0] not in self.NAMES:
            return []
        if len(parts) == 1:
            return [self._status_result()]
        if len(parts) == 2 and parts[1] in ("on", "off"):
            return [self._on_result() if parts[1] == "on" else self._off_result()]
        return [self._hint_result()]

    def _make_result(
        self,
        *,
        title: str,
        description: str,
        query: str,
        handler,
        status_message: str | None = None,
    ) -> SearchResult:
        return SearchResult(
            title=title,
            description=description,
            kind=ResultKind.AUTOSTART,
            score=1000.0,
            exact=True,
            command=Command(name=title, aliases=(), description=description, handler=handler),
            query=query,
            status_message=status_message,
        )

    def _status_result(self) -> SearchResult:
        try:
            enabled = self._actions.is_enabled()
        except Exception:
            enabled = False
        state = "включён" if enabled else "выключен"
        title = f"Автозапуск {state}"

        def execute(_context) -> None:
            # Статус только показывается; Enter не должен ничего менять.
            return None

        return self._make_result(
            title=title,
            description=f"Значение реестра: {self._actions.registry_path}\\{self._actions.value_name}",
            query="autostart",
            handler=execute,
            status_message=title,
        )

    def _on_result(self) -> SearchResult:
        def execute(_context) -> None:
            self._actions.enable()

        return self._make_result(
            title="Включить автозапуск",
            description=f"Записать значение «{self._actions.value_name}» в {self._actions.registry_path}",
            query="autostart on",
            handler=execute,
            status_message="Автозапуск включён",
        )

    def _off_result(self) -> SearchResult:
        def execute(_context) -> None:
            self._actions.disable()

        return self._make_result(
            title="Выключить автозапуск",
            description=f"Удалить значение «{self._actions.value_name}» из {self._actions.registry_path}",
            query="autostart off",
            handler=execute,
            status_message="Автозапуск выключен",
        )

    def _hint_result(self) -> SearchResult:
        def execute(_context) -> None:
            return None

        return self._make_result(
            title="Формат: autostart on|off",
            description="autostart без аргумента показывает текущий статус",
            query="autostart",
            handler=execute,
        )
