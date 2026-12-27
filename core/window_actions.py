"""Закрытие окон Windows через pywin32 (Этап 3c).

Модуль не импортирует pywin32 на уровне модуля: без установленного pywin32
остальные команды лаунчера продолжают работать, а окна просто недоступны.
Все опасные вызовы изолированы в WindowActions, чтобы тесты подменяли их
фейковым бэкендом и никогда не трогали реальные окна.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

from core.commands import Command
from core.matching import normalize
from core.search import ResultKind, SearchResult


class WindowActionError(RuntimeError):
    """Ошибка операции с окном; текст показывается в палитре как есть."""


class WindowActionsLike(Protocol):
    """Минимальный интерфейс бэкенда окон для WindowCommandProvider."""

    def foreground_window(self) -> int | None: ...

    def is_window(self, hwnd: int) -> bool: ...

    def close_window(self, hwnd: int) -> None: ...

    def find_window(self, title: str, *, exclude_hwnd: int | None = None) -> int | None: ...

    def close_process_windows(
        self, process_name: str, *, exclude_hwnd: int | None = None
    ) -> int: ...


@dataclass(slots=True)
class WindowContext:
    """HWND, общий для контроллера и провайдера команд закрытия."""

    # Окно, активное непосредственно перед показом палитры.
    previous_hwnd: int | None = None
    # Собственное окно лаунчера: его нельзя закрывать командами.
    own_hwnd: int | None = None


def normalize_process_name(value: str) -> str:
    """Приводит имя процесса к виду без пути и расширения .exe."""

    name = value.strip().strip(chr(34) + chr(39)).strip().casefold()
    name = os.path.basename(name)
    if name.endswith(".exe"):
        name = name[:-4]
    return name


class WindowActions:
    """Реальные вызовы Win32; pywin32 импортируется лениво."""

    @staticmethod
    def _modules():
        import win32api  # noqa: PLC0415 - ленивый импорт ради тестов без pywin32
        import win32con  # noqa: PLC0415
        import win32gui  # noqa: PLC0415
        import win32process  # noqa: PLC0415

        return win32api, win32con, win32gui, win32process

    def foreground_window(self) -> int | None:
        """HWND активного окна; вызывается до показа палитры."""

        try:
            _win32api, _win32con, win32gui, _win32process = self._modules()
            hwnd = int(win32gui.GetForegroundWindow())
        except Exception as exc:
            raise WindowActionError("Не удалось определить активное окно") from exc
        return hwnd or None

    def is_window(self, hwnd: int) -> bool:
        """Проверяет, что HWND всё ещё существует; ошибки считаются «нет окна»."""

        try:
            _win32api, _win32con, win32gui, _win32process = self._modules()
            return bool(win32gui.IsWindow(int(hwnd)))
        except Exception:
            return False

    def close_window(self, hwnd: int) -> None:
        """Отправляет WM_CLOSE. Успех PostMessage не гарантирует закрытие приложения."""

        try:
            _win32api, win32con, win32gui, _win32process = self._modules()
            posted = win32gui.PostMessage(int(hwnd), win32con.WM_CLOSE, 0, 0)
        except Exception as exc:
            raise WindowActionError("Не удалось закрыть окно") from exc
        # win32gui.PostMessage обычно возвращает None; False/0 — явная ошибка.
        if posted is False or posted == 0:
            raise WindowActionError("Не удалось закрыть окно")

    def _enum_handles(self) -> list[int]:
        _win32api, _win32con, win32gui, _win32process = self._modules()
        handles: list[int] = []

        def collect(hwnd, _param) -> bool:
            handles.append(int(hwnd))
            return True

        try:
            win32gui.EnumWindows(collect, None)
        except Exception as exc:
            raise WindowActionError("Не удалось получить список окон") from exc
        return handles

    def _window_title(self, win32gui, hwnd: int) -> str:
        try:
            return str(win32gui.GetWindowText(hwnd) or "")
        except Exception:
            return ""

    def _is_visible(self, win32gui, hwnd: int) -> bool:
        try:
            return bool(win32gui.IsWindowVisible(hwnd))
        except Exception:
            return False

    def _process_name(self, pid: int) -> str | None:
        """Имя exe через win32api/win32process (без psutil)."""

        win32api, win32con, _win32gui, win32process = self._modules()
        handle = None
        try:
            access = int(win32con.PROCESS_QUERY_INFORMATION) | int(win32con.PROCESS_VM_READ)
            handle = win32api.OpenProcess(access, False, int(pid))
            path = win32process.GetModuleFileNameEx(handle, 0)
            return os.path.basename(str(path)) or None
        except Exception:
            # Защищённые/системные процессы могут быть недоступны — пропускаем их.
            return None
        finally:
            if handle is not None:
                try:
                    win32api.CloseHandle(handle)
                except Exception:
                    pass

    def find_window(self, title: str, *, exclude_hwnd: int | None = None) -> int | None:
        """Первое видимое окно, заголовок которого содержит title без учёта регистра."""

        needle = title.strip().casefold()
        if not needle:
            return None
        _win32api, _win32con, win32gui, _win32process = self._modules()
        for hwnd in self._enum_handles():
            if exclude_hwnd is not None and hwnd == exclude_hwnd:
                continue
            if not self._is_visible(win32gui, hwnd):
                continue
            window_title = self._window_title(win32gui, hwnd)
            if window_title and needle in window_title.casefold():
                return hwnd
        return None

    def close_process_windows(
        self, process_name: str, *, exclude_hwnd: int | None = None
    ) -> int:
        """Отправляет WM_CLOSE всем видимым окнам указанного процесса."""

        target = normalize_process_name(process_name)
        if not target:
            raise WindowActionError("Укажите имя процесса")
        _win32api, _win32con, win32gui, win32process = self._modules()
        cache: dict[int, str | None] = {}
        matched: list[int] = []
        for hwnd in self._enum_handles():
            if exclude_hwnd is not None and hwnd == exclude_hwnd:
                continue
            if not self._is_visible(win32gui, hwnd):
                continue
            try:
                _thread_id, pid = win32process.GetWindowThreadProcessId(hwnd)
            except Exception:
                continue
            pid = int(pid)
            if pid not in cache:
                cache[pid] = self._process_name(pid)
            name = cache[pid]
            if name and normalize_process_name(name) == target:
                matched.append(hwnd)
        if not matched:
            raise WindowActionError(f"Окна процесса «{process_name.strip()}» не найдены")
        for hwnd in matched:
            self.close_window(hwnd)
        return len(matched)


class WindowCommandProvider:
    """Команды cls, close <заголовок> и closeall <процесс>."""

    def __init__(
        self,
        actions: WindowActionsLike,
        context: WindowContext | None = None,
    ) -> None:
        self._actions = actions
        self._context = context if context is not None else WindowContext()

    @property
    def actions(self) -> WindowActionsLike:
        return self._actions

    @property
    def context(self) -> WindowContext:
        return self._context

    def search(self, query: str) -> list[SearchResult]:
        parts = query.strip().split(maxsplit=1)
        if not parts:
            return []
        head = normalize(parts[0])
        argument = parts[1].strip() if len(parts) > 1 else ""

        if head == "cls":
            # Только точная команда cls; cls с аргументом не является командой.
            return [] if argument else [self._close_previous_result()]
        if head == "close":
            return [self._close_by_title_result(argument)] if argument else []
        if head == "closeall":
            return [self._close_process_result(argument)] if argument else []
        return []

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
            kind=ResultKind.WINDOW,
            score=1000.0,
            exact=True,
            command=Command(name=title, aliases=(), description=description, handler=handler),
            query=query,
            status_message=status_message,
        )

    def _close_previous_result(self) -> SearchResult:
        def execute(_context) -> None:
            hwnd = self._context.previous_hwnd
            own_hwnd = self._context.own_hwnd
            if not hwnd or (own_hwnd is not None and hwnd == own_hwnd):
                raise WindowActionError("Предыдущее окно не найдено")
            try:
                valid = self._actions.is_window(hwnd)
            except Exception:
                valid = False
            if not valid:
                raise WindowActionError("Предыдущее окно не найдено")
            self._actions.close_window(hwnd)

        return self._make_result(
            title="Закрыть предыдущее окно",
            description="Отправить WM_CLOSE окну, активному до открытия палитры",
            query="cls",
            handler=execute,
            status_message="Окно закрыто",
        )

    def _close_by_title_result(self, title: str) -> SearchResult:
        def execute(_context) -> None:
            hwnd = self._actions.find_window(
                title, exclude_hwnd=self._context.own_hwnd
            )
            if not hwnd:
                raise WindowActionError(f"Окно с заголовком «{title}» не найдено")
            self._actions.close_window(hwnd)

        return self._make_result(
            title=f"Закрыть окно: {title}",
            description="Найти окно по заголовку без учёта регистра и отправить WM_CLOSE",
            query=f"close {title}",
            handler=execute,
            status_message="Окно закрыто",
        )

    def _close_process_result(self, process_name: str) -> SearchResult:
        def execute(_context) -> None:
            self._actions.close_process_windows(
                process_name, exclude_hwnd=self._context.own_hwnd
            )

        return self._make_result(
            title=f"Закрыть окна процесса: {process_name}",
            description="Отправить WM_CLOSE всем видимым окнам процесса",
            query=f"closeall {process_name}",
            handler=execute,
            status_message="Закрытие окон отправлено",
        )
