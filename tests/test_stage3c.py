"""Тесты Этапа 3c: закрытие окон, автозапуск и приоритет команд."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.controller import KbdLauncherController
from config import AppConfig
from core import autostart as autostart_module
from core.autostart import (
    RUN_KEY_PATH,
    RUN_VALUE_NAME,
    AutostartActions,
    AutostartError,
    AutostartProvider,
    WindowsRegistryStore,
)
from core.commands import Command, CommandContext, CommandRegistry
from core.search import ResultKind, SearchResult, SearchService, priority_bucket, sort_results
from core.window_actions import (
    WindowActionError,
    WindowActions,
    WindowCommandProvider,
    WindowContext,
    normalize_process_name,
)


class FakeWindowActions:
    """Управляемый бэкенд окон: тесты не вызывают реальные Win32 API."""

    def __init__(
        self,
        *,
        foreground: int = 0,
        windows=None,
        process_names=None,
        fail_close_hwnds=(),
        foreground_error: bool = False,
    ) -> None:
        self.foreground = foreground
        self.foreground_error = foreground_error
        self.valid: set[int] = set()
        self.windows: list[tuple[int, str, int, bool]] = []
        for entry in windows or ():
            if len(entry) == 3:
                hwnd, title, pid = entry
                visible = True
            else:
                hwnd, title, pid, visible = entry
            self.windows.append((int(hwnd), str(title), int(pid), bool(visible)))
        self.process_names = dict(process_names or {})
        self.fail_close_hwnds = set(fail_close_hwnds)
        self.foreground_calls: list[int] = []
        self.on_foreground = None
        self.close_attempts: list[int] = []
        self.closed: list[int] = []
        self.closeall_attempts: list[tuple[str, int | None]] = []

    def foreground_window(self) -> int | None:
        self.foreground_calls.append(int(self.foreground or 0))
        if self.on_foreground is not None:
            self.on_foreground()
        if self.foreground_error:
            raise WindowActionError("Не удалось определить активное окно")
        return self.foreground or None

    def is_window(self, hwnd: int) -> bool:
        return hwnd in self.valid and hwnd not in self.closed

    def close_window(self, hwnd: int) -> None:
        self.close_attempts.append(hwnd)
        if hwnd in self.fail_close_hwnds:
            raise WindowActionError("Не удалось закрыть окно")
        self.closed.append(hwnd)

    def find_window(self, title: str, *, exclude_hwnd: int | None = None) -> int | None:
        needle = title.strip().casefold()
        if not needle:
            return None
        for hwnd, window_title, _pid, visible in self.windows:
            if not visible or hwnd == exclude_hwnd or not window_title:
                continue
            if needle in window_title.casefold():
                return hwnd
        return None

    def close_process_windows(
        self, process_name: str, *, exclude_hwnd: int | None = None
    ) -> int:
        self.closeall_attempts.append((process_name, exclude_hwnd))
        target = normalize_process_name(process_name)
        matched = []
        for hwnd, _title, pid, visible in self.windows:
            if not visible or hwnd == exclude_hwnd:
                continue
            name = self.process_names.get(pid, "")
            if target and normalize_process_name(name) == target:
                matched.append(hwnd)
        if not matched:
            raise WindowActionError(f"Окна процесса «{process_name.strip()}» не найдены")
        for hwnd in matched:
            self.close_window(hwnd)
        return len(matched)


class FakeWinregRegistry:
    r"""Модель ветки HKCU\...\Run в памяти; подменяет core.autostart.winreg."""

    HKEY_CURRENT_USER = "HKCU"
    KEY_QUERY_VALUE = 0x0001
    KEY_SET_VALUE = 0x0002
    REG_SZ = 1
    RUN_PATH = RUN_KEY_PATH

    def __init__(self, initial: dict[str, tuple[object, int]] | None = None) -> None:
        self.values: dict[str, tuple[object, int]] = dict(initial or {})
        self.open_calls: list[tuple[object, str, int, int]] = []
        self.create_calls: list[tuple[object, str, int, int]] = []
        self.query_calls: list[tuple[int, str]] = []
        self.set_calls: list[tuple[int, str, int, int, object]] = []
        self.delete_calls: list[tuple[int, str]] = []
        self.close_calls: list[int] = []
        self.handles: set[int] = set()
        self._next_handle = 100
        self.fail_open = False
        self.fail_create = False
        self.fail_query = False
        self.fail_write = False
        self.fail_delete = False

    def patch(self):
        return patch.object(autostart_module, "winreg", self)

    def _allocate(self) -> int:
        handle = self._next_handle
        self._next_handle += 1
        self.handles.add(handle)
        return handle

    def _check_handle(self, handle: int) -> None:
        if handle not in self.handles:
            raise OSError("invalid handle")

    def _check_location(self, hive, subkey: str) -> None:
        if (hive, subkey) != (self.HKEY_CURRENT_USER, self.RUN_PATH):
            raise AssertionError(f"Неожиданный ключ реестра: {hive!r}, {subkey!r}")

    def OpenKey(self, hive, subkey, reserved=0, access=0) -> int:
        self.open_calls.append((hive, subkey, reserved, access))
        self._check_location(hive, subkey)
        if self.fail_open:
            raise PermissionError("нет доступа")
        return self._allocate()

    def CreateKeyEx(self, hive, subkey, reserved=0, access=0) -> int:
        self.create_calls.append((hive, subkey, reserved, access))
        self._check_location(hive, subkey)
        if self.fail_create:
            raise PermissionError("нет доступа")
        return self._allocate()

    def QueryValueEx(self, handle: int, value_name: str):
        self.query_calls.append((handle, value_name))
        self._check_handle(handle)
        if self.fail_query:
            raise PermissionError("нет доступа")
        try:
            return self.values[value_name]
        except KeyError as exc:
            raise FileNotFoundError(value_name) from exc

    def SetValueEx(self, handle: int, value_name: str, reserved: int, value_type: int, data) -> None:
        self.set_calls.append((handle, value_name, reserved, value_type, data))
        self._check_handle(handle)
        if self.fail_write:
            raise PermissionError("нет доступа")
        self.values[value_name] = (data, value_type)

    def DeleteValue(self, handle: int, value_name: str) -> None:
        self.delete_calls.append((handle, value_name))
        self._check_handle(handle)
        if self.fail_delete:
            raise PermissionError("нет доступа")
        if value_name not in self.values:
            raise FileNotFoundError(value_name)
        del self.values[value_name]

    def CloseKey(self, handle: int) -> None:
        self.close_calls.append(handle)
        self._check_handle(handle)
        self.handles.remove(handle)


def make_autostart() -> AutostartActions:
    return AutostartActions(
        pythonw_path=Path("C:/Project/.venv/Scripts/pythonw.exe"),
        main_script=Path("C:/Project/main.py"),
        registry_store=WindowsRegistryStore(),
    )


def execute_result(result: SearchResult) -> None:
    result.command.execute(CommandContext(query=result.query))


class WindowProviderTests(unittest.TestCase):
    def _provider(self, fake=None):
        fake = fake or FakeWindowActions()
        context = WindowContext()
        return WindowCommandProvider(fake, context), fake, context

    def test_cls_only_exact_and_has_no_aliases(self) -> None:
        provider, _fake, _context = self._provider()
        self.assertEqual(len(provider.search("cls")), 1)
        self.assertEqual(len(provider.search("  CLS  ")), 1)
        for query in ("cls extra", "cls2", "c", "cl", "ch", "sh", "closex"):
            with self.subTest(query=query):
                self.assertEqual(provider.search(query), [])

    def test_close_requires_exact_head_and_nonempty_title(self) -> None:
        provider, _fake, _context = self._provider()
        found = provider.search("close  My Notepad")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kind, ResultKind.WINDOW)
        self.assertEqual(found[0].title, "Закрыть окно: My Notepad")
        for query in ("close", "close   ", "closex Notepad", "cl Notepad", "closeall", "closeall   "):
            with self.subTest(query=query):
                self.assertEqual(provider.search(query), [])

    def test_closeall_requires_process_name(self) -> None:
        provider, _fake, _context = self._provider()
        found = provider.search("closeall notepad")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kind, ResultKind.WINDOW)
        self.assertEqual(found[0].title, "Закрыть окна процесса: notepad")
        for query in ("closeall", "closeall   ", "closeal notepad", "cl all"):
            with self.subTest(query=query):
                self.assertEqual(provider.search(query), [])

    def test_results_exact_window_kind_and_handlers(self) -> None:
        provider, _fake, _context = self._provider()
        for query in ("cls", "close Блокнот", "closeall notepad.exe"):
            with self.subTest(query=query):
                result = provider.search(query)[0]
                self.assertEqual(result.kind, ResultKind.WINDOW)
                self.assertTrue(result.exact)
                self.assertTrue(callable(result.command.handler))
                self.assertEqual(result.query, query)
                self.assertIs(result.kind, ResultKind.WINDOW)

    def test_cls_closes_remembered_valid_window(self) -> None:
        provider, fake, context = self._provider()
        fake.valid.add(100)
        context.previous_hwnd = 100
        context.own_hwnd = 200
        result = provider.search("cls")[0]
        execute_result(result)
        self.assertEqual(fake.closed, [100])
        self.assertEqual(result.status_message, "Окно закрыто")

    def test_cls_missing_invalid_or_own_window_raises_exact_message(self) -> None:
        for previous, valid, own in ((None, False, 200), (100, False, 200), (200, True, 200), (0, True, 200)):
            with self.subTest(previous=previous, valid=valid, own=own):
                provider, fake, context = self._provider()
                context.previous_hwnd = previous
                context.own_hwnd = own
                if valid:
                    fake.valid.add(previous)
                with self.assertRaisesRegex(WindowActionError, "^Предыдущее окно не найдено$"):
                    execute_result(provider.search("cls")[0])
                self.assertEqual(fake.closed, [])

    def test_cls_post_failure_reports_exact_message(self) -> None:
        provider, fake, context = self._provider(FakeWindowActions(fail_close_hwnds={100}))
        fake.valid.add(100)
        context.previous_hwnd = 100
        with self.assertRaisesRegex(WindowActionError, "^Не удалось закрыть окно$"):
            execute_result(provider.search("cls")[0])
        self.assertEqual(fake.close_attempts, [100])

    def test_close_finds_first_case_insensitive_partial_title_and_skips_own(self) -> None:
        fake = FakeWindowActions(windows=[
            (1, "KbdLauncher", 10),
            (2, "", 10),
            (3, "Hidden Notepad", 10, False),
            (4, "My Notepad - Document", 10),
            (5, "Another NOTEPAD", 11),
        ])
        provider, fake, context = self._provider(fake)
        context.own_hwnd = 1
        result = provider.search("close notepad")[0]
        execute_result(result)
        self.assertEqual(fake.closed, [4])
        self.assertEqual(result.status_message, "Окно закрыто")

    def test_close_never_targets_launcher_own_window(self) -> None:
        fake = FakeWindowActions(windows=[(1, "Kbd Launcher", 10), (2, "Kbd Launcher settings", 10)])
        provider, fake, context = self._provider(fake)
        context.own_hwnd = 1
        execute_result(provider.search("close Kbd Launcher")[0])
        self.assertEqual(fake.closed, [2])
        fake.windows = [(1, "Kbd Launcher", 10, True)]
        with self.assertRaisesRegex(WindowActionError, "^Окно с заголовком «Kbd Launcher» не найдено$"):
            execute_result(provider.search("close Kbd Launcher")[0])

    def test_close_not_found_message(self) -> None:
        provider, fake, context = self._provider()
        context.own_hwnd = 1
        with self.assertRaises(WindowActionError) as caught:
            execute_result(provider.search("close Firefox")[0])
        self.assertEqual(str(caught.exception), "Окно с заголовком «Firefox» не найдено")
        self.assertEqual(fake.closed, [])

    def test_close_post_failure_message(self) -> None:
        fake = FakeWindowActions(windows=[(5, "Notepad", 10)], fail_close_hwnds={5})
        provider, fake, _context = self._provider(fake)
        with self.assertRaisesRegex(WindowActionError, "^Не удалось закрыть окно$"):
            execute_result(provider.search("close notepad")[0])

    def test_closeall_closes_all_windows_of_process_and_accepts_exe(self) -> None:
        fake = FakeWindowActions(
            windows=[
                (11, "One", 10),
                (12, "Two", 10),
                (13, "Hidden", 10, False),
                (14, "Other process", 11),
            ],
            process_names={10: "notepad.exe", 11: "firefox.exe"},
        )
        provider, fake, context = self._provider(fake)
        context.own_hwnd = 1
        result = provider.search("closeall NOTEPAD.EXE")[0]
        execute_result(result)
        self.assertEqual(fake.closed, [11, 12])
        self.assertEqual(fake.closeall_attempts, [("NOTEPAD.EXE", 1)])
        self.assertEqual(result.status_message, "Закрытие окон отправлено")
        self.assertEqual(fake.closed, [11, 12])

    def test_closeall_never_closes_own_window(self) -> None:
        fake = FakeWindowActions(
            windows=[(1, "Launcher", 10), (2, "Notepad", 10)],
            process_names={10: "notepad.exe"},
        )
        provider, fake, context = self._provider(fake)
        context.own_hwnd = 1
        execute_result(provider.search("closeall notepad")[0])
        self.assertEqual(fake.closed, [2])
        fake.windows = [(1, "Launcher", 10, True)]
        with self.assertRaisesRegex(WindowActionError, "^Окна процесса «notepad» не найдены$"):
            execute_result(provider.search("closeall notepad")[0])

    def test_closeall_unknown_process_message(self) -> None:
        provider, fake, _context = self._provider()
        with self.assertRaises(WindowActionError) as caught:
            execute_result(provider.search("closeall absent")[0])
        self.assertEqual(str(caught.exception), "Окна процесса «absent» не найдены")
        self.assertEqual(fake.closed, [])

    def test_closeall_post_failure_propagates_exact_message(self) -> None:
        fake = FakeWindowActions(
            windows=[(11, "One", 10), (12, "Two", 10)],
            process_names={10: "notepad.exe"},
            fail_close_hwnds={12},
        )
        provider, fake, _context = self._provider(fake)
        with self.assertRaisesRegex(WindowActionError, "^Не удалось закрыть окно$"):
            execute_result(provider.search("closeall notepad")[0])
        self.assertEqual(fake.close_attempts, [11, 12])


class AutostartTests(unittest.TestCase):
    def test_enable_writes_exact_run_string_value(self) -> None:
        registry = FakeWinregRegistry()
        actions = make_autostart()
        expected = (
            '"' + str(Path("C:/Project/.venv/Scripts/pythonw.exe")) + '" '
            + '"' + str(Path("C:/Project/main.py")) + '"'
        )
        self.assertEqual(actions.pythonw_path, Path("C:/Project/.venv/Scripts/pythonw.exe"))
        self.assertEqual(actions.main_script, Path("C:/Project/main.py"))
        self.assertEqual(actions.project_dir, Path("C:/Project"))
        self.assertEqual(actions.value_name, "KbdLauncher")
        self.assertEqual(actions.value_name, RUN_VALUE_NAME)
        self.assertEqual(actions.registry_path, "HKCU\\" + RUN_KEY_PATH)
        self.assertEqual(actions.registry_path, r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run")
        self.assertEqual(actions.command, expected)

        with registry.patch():
            self.assertFalse(actions.is_enabled())
            self.assertTrue(actions.enable())
            self.assertTrue(actions.is_enabled())

        self.assertEqual(registry.values, {RUN_VALUE_NAME: (expected, registry.REG_SZ)})
        self.assertEqual(len(registry.values), 1)
        self.assertEqual(
            registry.create_calls,
            [(registry.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, registry.KEY_SET_VALUE)],
        )
        self.assertEqual(
            [call[1:] for call in registry.set_calls],
            [(RUN_VALUE_NAME, 0, registry.REG_SZ, expected)],
        )
        self.assertEqual(len(registry.open_calls), 3)
        self.assertTrue(all(call[3] == registry.KEY_QUERY_VALUE for call in registry.open_calls))
        self.assertEqual(registry.handles, set())
        self.assertEqual(len(registry.close_calls), len(registry.open_calls) + len(registry.create_calls))

    def test_repeated_enable_overwrites_single_value_without_duplicates(self) -> None:
        registry = FakeWinregRegistry()
        actions = make_autostart()
        expected = actions.command
        with registry.patch():
            self.assertTrue(actions.enable())
            self.assertFalse(actions.enable())
            self.assertFalse(actions.enable())
            self.assertTrue(actions.is_enabled())
        self.assertEqual(registry.values, {RUN_VALUE_NAME: (expected, registry.REG_SZ)})
        self.assertEqual(len(registry.set_calls), 3)
        self.assertEqual([call[1] for call in registry.set_calls], [RUN_VALUE_NAME] * 3)
        self.assertEqual(registry.handles, set())

    def test_enable_repairs_stale_non_string_value_and_keeps_other_values(self) -> None:
        registry = FakeWinregRegistry(
            {
                RUN_VALUE_NAME: ("C:/old/pythonw.exe old-main.py", 4),
                "OtherApp": ("C:/Other/other.exe", 1),
            }
        )
        actions = make_autostart()
        expected = actions.command
        with registry.patch():
            self.assertTrue(actions.is_enabled())
            self.assertTrue(actions.enable())
            self.assertFalse(actions.enable())
        self.assertEqual(registry.values[RUN_VALUE_NAME], (expected, registry.REG_SZ))
        self.assertEqual(registry.values["OtherApp"], ("C:/Other/other.exe", 1))
        self.assertEqual(len(registry.values), 2)

    def test_disable_removes_only_its_value_and_repeated_disable_is_safe(self) -> None:
        registry = FakeWinregRegistry({"OtherApp": ("C:/Other/other.exe", 1)})
        actions = make_autostart()
        with registry.patch():
            self.assertFalse(actions.disable())
            self.assertEqual(registry.values, {"OtherApp": ("C:/Other/other.exe", 1)})
            self.assertTrue(actions.enable())
            self.assertTrue(actions.disable())
            self.assertFalse(actions.is_enabled())
            self.assertFalse(actions.disable())
        self.assertEqual(registry.values, {"OtherApp": ("C:/Other/other.exe", 1)})
        self.assertEqual([call[1] for call in registry.delete_calls], [RUN_VALUE_NAME] * 3)
        self.assertEqual(registry.handles, set())
        self.assertEqual(len(registry.close_calls), len(registry.open_calls) + len(registry.create_calls))

    def test_default_pythonw_and_main_paths_follow_current_install(self) -> None:
        actions = AutostartActions(registry_store=WindowsRegistryStore())
        self.assertEqual(actions.pythonw_path, Path(sys.executable).with_name("pythonw.exe"))
        self.assertEqual(actions.main_script, Path(__file__).resolve().parents[1] / "main.py")
        self.assertEqual(actions.project_dir, Path(__file__).resolve().parents[1])
        self.assertEqual(actions.value_name, RUN_VALUE_NAME)
        self.assertEqual(actions.registry_path, "HKCU\\" + RUN_KEY_PATH)
        self.assertEqual(
            actions.command,
            f'"{actions.pythonw_path}" "{actions.main_script}"',
        )

    def test_write_failure_raises_autostart_error_and_closes_handle(self) -> None:
        registry = FakeWinregRegistry()
        registry.fail_write = True
        actions = make_autostart()
        with registry.patch():
            with self.assertRaisesRegex(
                AutostartError, "^Не удалось включить автозапуск: нет доступа$"
            ):
                actions.enable()
            self.assertFalse(actions.is_enabled())
        self.assertEqual(registry.values, {})
        self.assertEqual(registry.handles, set())
        self.assertIn(registry.set_calls[-1][0], registry.close_calls)
        self.assertEqual(len(registry.close_calls), 3)

    def test_create_key_failure_raises_autostart_error(self) -> None:
        registry = FakeWinregRegistry()
        registry.fail_create = True
        actions = make_autostart()
        with registry.patch():
            with self.assertRaisesRegex(
                AutostartError, "^Не удалось включить автозапуск: нет доступа$"
            ):
                actions.enable()
        self.assertEqual(registry.values, {})
        self.assertEqual(registry.handles, set())
        self.assertEqual(registry.set_calls, [])

    def test_delete_failure_keeps_value_and_raises_autostart_error(self) -> None:
        registry = FakeWinregRegistry({RUN_VALUE_NAME: ("old", 1)})
        registry.fail_delete = True
        actions = make_autostart()
        with registry.patch():
            with self.assertRaisesRegex(
                AutostartError, "^Не удалось выключить автозапуск: нет доступа$"
            ):
                actions.disable()
            self.assertTrue(actions.is_enabled())
        self.assertEqual(registry.values, {RUN_VALUE_NAME: ("old", 1)})
        self.assertEqual(registry.handles, set())

    def test_query_failure_raises_autostart_error_and_provider_does_not_crash(self) -> None:
        registry = FakeWinregRegistry()
        registry.fail_query = True
        actions = make_autostart()
        provider = AutostartProvider(actions)
        with registry.patch():
            with self.assertRaisesRegex(
                AutostartError, "^Не удалось проверить автозапуск в реестре: нет доступа$"
            ):
                actions.is_enabled()
            status = provider.search("autostart")[0]
            self.assertEqual(status.title, "Автозапуск выключен")
        self.assertEqual(registry.handles, set())

    def test_provider_on_off_and_status_use_registry(self) -> None:
        registry = FakeWinregRegistry()
        actions = make_autostart()
        provider = AutostartProvider(actions)
        with registry.patch():
            status = provider.search("autostart")[0]
            self.assertEqual(status.kind, ResultKind.AUTOSTART)
            self.assertTrue(status.exact)
            self.assertEqual(status.title, "Автозапуск выключен")
            self.assertIn("Run", status.description)
            self.assertNotIn("ярлык", status.description.casefold())
            execute_result(status)
            self.assertFalse(actions.is_enabled())
            self.assertEqual(registry.set_calls, [])
            self.assertEqual(registry.delete_calls, [])

            on = provider.search("autostart on")[0]
            self.assertNotIn("ярлык", on.description.casefold())
            execute_result(on)
            self.assertTrue(actions.is_enabled())
            self.assertEqual(on.kind, ResultKind.AUTOSTART)
            self.assertEqual(on.status_message, "Автозапуск включён")
            self.assertEqual(provider.search("autostart")[0].title, "Автозапуск включён")
            execute_result(provider.search("autostart on")[0])
            self.assertEqual(len(registry.set_calls), 2)
            self.assertEqual(len(registry.values), 1)
            self.assertEqual(registry.values[RUN_VALUE_NAME], (actions.command, registry.REG_SZ))

            off = provider.search("autostart off")[0]
            self.assertNotIn("ярлык", off.description.casefold())
            execute_result(off)
            self.assertFalse(actions.is_enabled())
            self.assertEqual(provider.search("autostart")[0].title, "Автозапуск выключен")
            execute_result(provider.search("autostart off")[0])
            self.assertEqual(registry.values, {})
            self.assertEqual(len(registry.delete_calls), 2)
        self.assertEqual(registry.handles, set())

    def test_aliases_and_case_sensitivity(self) -> None:
        registry = FakeWinregRegistry()
        actions = make_autostart()
        provider = AutostartProvider(actions)
        with registry.patch():
            for query in ("автозапуск", "СТАРТ", "Автозапуск ON", "старт Off", "Autostart"):
                with self.subTest(query=query):
                    result = provider.search(query)[0]
                    self.assertEqual(result.kind, ResultKind.AUTOSTART)
                    self.assertTrue(result.exact)
            for query in ("a", "au", "auto", "autostartx", "авто", "автозапу", "стар", "стартx", "sh", "c"):
                with self.subTest(query=query):
                    self.assertEqual(provider.search(query), [])
            hint = provider.search("autostart always")[0]
            self.assertEqual(hint.title, "Формат: autostart on|off")
            execute_result(hint)
            self.assertFalse(actions.is_enabled())
            self.assertEqual(registry.set_calls, [])
            self.assertEqual(registry.delete_calls, [])

    def test_enable_failure_propagates_from_handler(self) -> None:
        registry = FakeWinregRegistry()
        registry.fail_write = True
        provider = AutostartProvider(make_autostart())
        with registry.patch():
            with self.assertRaisesRegex(
                AutostartError, "^Не удалось включить автозапуск: нет доступа$"
            ):
                execute_result(provider.search("autostart on")[0])
        self.assertEqual(registry.values, {})
        self.assertEqual(registry.handles, set())


class WindowActionsLowLevelTests(unittest.TestCase):
    def test_normalize_process_name(self) -> None:
        for value in ("notepad", "Notepad.EXE", '"notepad.exe"', "C:\\Program Files\\Notepad\\NOTEPAD.EXE"):
            with self.subTest(value=value):
                self.assertEqual(normalize_process_name(value), "notepad")

    def test_foreground_window_and_is_window(self) -> None:
        fake = FakeWin32((101, "Notepad", 10, "notepad.exe"))
        actions = WindowActions()
        with fake.patch():
            self.assertEqual(actions.foreground_window(), 101)
            self.assertTrue(actions.is_window(101))
            self.assertFalse(actions.is_window(999))
            fake.foreground = 0
            self.assertIsNone(actions.foreground_window())
            fake.foreground_error = True
            with self.assertRaisesRegex(WindowActionError, "^Не удалось определить активное окно$"):
                actions.foreground_window()
            fake.iswindow_error = True
            self.assertFalse(actions.is_window(101))

    def test_close_window_posts_wm_close_and_detects_failure(self) -> None:
        fake = FakeWin32((101, "Notepad", 10, "notepad.exe"))
        actions = WindowActions()
        with fake.patch():
            actions.close_window(101)
            self.assertEqual(fake.posts, [(101, 0x0010, 0, 0)])
            for failure in ("false", "zero", "raise"):
                setattr(fake, f"post_{failure}", {101})
                with self.subTest(failure=failure):
                    with self.assertRaisesRegex(WindowActionError, "^Не удалось закрыть окно$"):
                        actions.close_window(101)
                    self.assertEqual(fake.posts[-1], (101, 0x0010, 0, 0))
                setattr(fake, f"post_{failure}", set())

    def test_find_window_is_case_insensitive_partial_and_skips_hidden_empty_own(self) -> None:
        fake = FakeWin32(
            (1, "KbdLauncher", 10, "launcher.exe", True),
            (2, "", 10, "notepad.exe", True),
            (3, "Hidden Notepad", 10, "notepad.exe", False),
            (4, "Мой ОТЧЁТ — Notepad", 10, "notepad.exe", True),
            (5, "Another Notepad", 10, "notepad.exe", True),
        )
        actions = WindowActions()
        with fake.patch():
            self.assertEqual(actions.find_window("notepad", exclude_hwnd=1), 4)
            self.assertEqual(actions.find_window("  отчёт  ".casefold()), 4)
            self.assertEqual(actions.find_window("report"), None)
            self.assertIsNone(actions.find_window(""))
            self.assertEqual(actions.find_window("notepad"), 4)
            self.assertEqual(actions.find_window("Another"), 5)

    def test_closeall_resolves_pids_and_process_names_without_psutil(self) -> None:
        fake = FakeWin32(
            (201, "Notepad A", 10, "C:\\Windows\\System32\\notepad.exe", True),
            (202, "Notepad B", 10, "C:\\Windows\\System32\\NOTEPAD.EXE", True),
            (203, "Chrome", 11, "C:\\Program Files\\Chrome\\chrome.exe", True),
            (204, "Hidden", 10, "C:\\Windows\\System32\\notepad.exe", False),
            (205, "Denied", 12, "C:\\Windows\\System32\\notepad.exe", True),
            (300, "KbdLauncher", 10, "C:\\Project\\.venv\\Scripts\\pythonw.exe", True),
        )
        fake.denied_pids.add(12)
        actions = WindowActions()
        with fake.patch():
            count = actions.close_process_windows("notepad", exclude_hwnd=300)
            self.assertEqual(count, 2)
            self.assertEqual([post[0] for post in fake.posts], [201, 202])
            self.assertTrue(all(post[1:] == (0x0010, 0, 0) for post in fake.posts))
        expected_access = 0x0400 | 0x0010
        self.assertEqual(fake.open_calls, [(expected_access, False, 10), (expected_access, False, 11), (expected_access, False, 12)])
        self.assertEqual(fake.closed_handles, [9010, 9011])

    def test_closeall_accepts_exe_suffix_and_reports_absence(self) -> None:
        fake = FakeWin32(
            (201, "Notepad", 10, "C:\\Windows\\notepad.exe", True),
            (203, "Chrome", 11, "C:\\Chrome\\chrome.exe", True),
        )
        actions = WindowActions()
        with fake.patch():
            self.assertEqual(actions.close_process_windows("NOTEPAD.EXE"), 1)
            with self.assertRaisesRegex(WindowActionError, "^Окна процесса «unknown» не найдены$"):
                actions.close_process_windows("unknown")
            fake.post_zero = {201}
            with self.assertRaisesRegex(WindowActionError, "^Не удалось закрыть окно$"):
                actions.close_process_windows("notepad")


class FakeWin32:
    """Подставные win32-модули для проверки WindowActions без pywin32."""

    def __init__(self, *windows) -> None:
        self.windows = []
        self.existing = set()
        for entry in windows:
            hwnd, title, pid, process = entry[:4]
            visible = entry[4] if len(entry) > 4 else True
            self.windows.append((int(hwnd), str(title), int(pid), str(process), bool(visible)))
            self.existing.add(int(hwnd))
        self.foreground = int(windows[0][0]) if windows else 0
        self.foreground_error = False
        self.iswindow_error = False
        self.enum_error = False
        self.posts: list[tuple[int, int, int, int]] = []
        self.post_false: set[int] = set()
        self.post_zero: set[int] = set()
        self.post_raise: set[int] = set()
        self.open_calls: list[tuple[int, bool, int]] = []
        self.closed_handles: list[int] = []
        self.denied_pids: set[int] = set()

    def patch(self):
        modules = (self.api, self.con, self.gui, self.process)
        return patch.object(WindowActions, "_modules", return_value=modules)

    def GetForegroundWindow(self):
        if self.foreground_error:
            raise OSError("foreground")
        return self.foreground

    def IsWindow(self, hwnd):
        if self.iswindow_error:
            raise OSError("is window")
        return int(hwnd) in self.existing

    def PostMessage(self, hwnd, message, wparam, lparam):
        self.posts.append((int(hwnd), int(message), int(wparam), int(lparam)))
        if hwnd in self.post_raise:
            raise OSError("post")
        if hwnd in self.post_false:
            return False
        if hwnd in self.post_zero:
            return 0
        return None

    def EnumWindows(self, callback, param):
        if self.enum_error:
            raise OSError("enum")
        for hwnd, *_rest in self.windows:
            if callback(hwnd, param) is False:
                break
        return True

    def GetWindowText(self, hwnd):
        for entry in self.windows:
            if entry[0] == hwnd:
                return entry[1]
        return ""

    def IsWindowVisible(self, hwnd):
        for entry in self.windows:
            if entry[0] == hwnd:
                return entry[4]
        return False

    def GetWindowThreadProcessId(self, hwnd):
        for entry in self.windows:
            if entry[0] == hwnd:
                return (1, entry[2])
        raise OSError("no hwnd")

    def OpenProcess(self, access, inherit, pid):
        self.open_calls.append((int(access), bool(inherit), int(pid)))
        if pid in self.denied_pids:
            raise OSError("access denied")
        return 9000 + int(pid)

    def CloseHandle(self, handle):
        self.closed_handles.append(int(handle))
        return True

    def GetModuleFileNameEx(self, handle, module):
        pid = int(handle) - 9000
        for entry in self.windows:
            if entry[2] == pid:
                return entry[3]
        raise OSError("no process")

    @property
    def api(self):
        return SimpleNamespace(OpenProcess=self.OpenProcess, CloseHandle=self.CloseHandle)

    @property
    def con(self):
        return SimpleNamespace(
            WM_CLOSE=0x0010,
            PROCESS_QUERY_INFORMATION=0x0400,
            PROCESS_VM_READ=0x0010,
        )

    @property
    def gui(self):
        return SimpleNamespace(
            GetForegroundWindow=self.GetForegroundWindow,
            IsWindow=self.IsWindow,
            PostMessage=self.PostMessage,
            EnumWindows=self.EnumWindows,
            GetWindowText=self.GetWindowText,
            IsWindowVisible=self.IsWindowVisible,
        )

    @property
    def process(self):
        return SimpleNamespace(
            GetWindowThreadProcessId=self.GetWindowThreadProcessId,
            GetModuleFileNameEx=self.GetModuleFileNameEx,
        )


class PriorityTests(unittest.TestCase):
    def _window_and_autostart(self):
        window_context = WindowContext(previous_hwnd=7)
        window_fake = FakeWindowActions(foreground=7)
        window_fake.valid.add(7)
        registry = FakeWinregRegistry()
        patcher = registry.patch()
        patcher.start()
        self.addCleanup(patcher.stop)
        return (
            WindowCommandProvider(window_fake, window_context),
            AutostartProvider(make_autostart()),
        )

    def test_new_kinds_are_in_priority_group_one_but_after_calculator(self) -> None:
        window, autostart = self._window_and_autostart()
        window_result = window.search("cls")[0]
        autostart_result = autostart.search("autostart")[0]
        for result in (window_result, autostart_result):
            with self.subTest(kind=result.kind):
                self.assertEqual(priority_bucket(result), 1)
        calculator = SearchResult(
            title="= 2",
            description="",
            kind=ResultKind.CALCULATOR,
            score=1.0,
            exact=False,
            command=Command(name="2", aliases=(), description="", handler=lambda _ctx: None),
            query="2",
        )
        ordered = sort_results([calculator, window_result, autostart_result])
        self.assertEqual([r.kind for r in ordered], [ResultKind.CALCULATOR, ResultKind.WINDOW, ResultKind.AUTOSTART])
        self.assertEqual(priority_bucket(calculator), 0)

    def test_exact_window_and_autostart_results_precede_exact_program_name(self) -> None:
        registry = CommandRegistry()
        for name in ("cls", "autostart"):
            registry.register(Command(name=name, aliases=(), description="program", handler=lambda _ctx: None))
        window, autostart = self._window_and_autostart()
        service = SearchService(registry, [window, autostart])
        for query, expected in (("cls", ResultKind.WINDOW), ("autostart", ResultKind.AUTOSTART)):
            with self.subTest(query=query):
                results = service.search(query)
                self.assertEqual(results[0].kind, expected)
                programs = [r for r in results if r.kind is ResultKind.PROGRAM]
                self.assertEqual(len(programs), 1)
                self.assertTrue(programs[0].exact)
                self.assertEqual([priority_bucket(r) for r in results], [1, 2, 7])

    def test_c_c_l_ch_sh_do_not_produce_window_or_autostart_results(self) -> None:
        window, autostart = self._window_and_autostart()
        service = SearchService(CommandRegistry(), [window, autostart])
        for query in ("c", "cl", "ch", "sh", "a", "au", "auto", "авто", "стар"):
            with self.subTest(query=query):
                kinds = [r.kind for r in service.search(query)]
                self.assertEqual(kinds, [ResultKind.GOOGLE])


class ControllerUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["kbdlauncher-tests"])

    def _make(
        self,
        *,
        actions: FakeWindowActions | None = None,
        providers=None,
        start: bool = True,
        show: bool = True,
    ):
        actions = actions or FakeWindowActions()
        config = AppConfig(hotkey="ctrl+alt+shift+f12", project_folder=".", clipboard_limit=10)
        controller = KbdLauncherController(
            self.app,
            config,
            CommandRegistry(),
            providers=list(providers or ()),
            window_actions=actions,
        )
        self.addCleanup(controller.shutdown)
        if start:
            controller.start(show_on_start=show)
            self.app.processEvents()
        return controller, actions

    def _type(self, controller, text: str) -> None:
        controller.palette.input.setText(text)
        self.app.processEvents()

    def _enter(self, controller) -> None:
        QTest.keyClick(controller.palette.input, Qt.Key.Key_Return)
        self.app.processEvents()

    def _results(self, controller) -> list[SearchResult]:
        palette = controller.palette
        return [
            palette.results.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(palette.results.count())
        ]

    def _notice(self, controller) -> str:
        return controller.palette._notice.text()

    def test_show_captures_foreground_before_visible_and_updates_each_reopen(self) -> None:
        actions = FakeWindowActions(foreground=111)
        controller, actions = self._make(actions=actions, start=False)
        seen_visible: list[bool] = []
        actions.on_foreground = lambda: seen_visible.append(controller.palette.isVisible())
        controller.start(show_on_start=True)
        self.app.processEvents()
        self.assertTrue(controller.palette.isVisible())
        self.assertEqual(seen_visible, [False])
        self.assertEqual(controller.previous_window_hwnd, 111)
        self.assertEqual(actions.foreground_calls, [111])

        controller.palette.hide_palette()
        self.app.processEvents()
        self.assertFalse(controller.palette.isVisible())
        actions.foreground = 222
        controller.palette.show_palette()
        self.app.processEvents()
        self.assertTrue(controller.palette.isVisible())
        self.assertEqual(seen_visible, [False, False])
        self.assertEqual(controller.previous_window_hwnd, 222)
        self.assertEqual(actions.foreground_calls, [111, 222])

        controller.palette.hide_palette()
        actions.foreground = 0
        controller.palette.show_palette()
        self.app.processEvents()
        self.assertIsNone(controller.previous_window_hwnd)

    def test_cls_enter_closes_previous_clears_input_keeps_palette_and_focus(self) -> None:
        actions = FakeWindowActions(foreground=777)
        actions.valid.add(777)
        controller, actions = self._make(actions=actions)
        palette = controller.palette
        self.assertEqual(controller.previous_window_hwnd, 777)
        self._type(controller, "cls")
        first = self._results(controller)[0]
        self.assertEqual(first.kind, ResultKind.WINDOW)
        self.assertEqual(first.title, "Закрыть предыдущее окно")
        self._enter(controller)

        self.assertEqual(actions.closed, [777])
        self.assertTrue(palette.isVisible())
        self.assertEqual(palette.input.text(), "")
        self.assertEqual(controller.previous_window_hwnd, 777)
        self.assertEqual(palette._status.text(), "Окно закрыто")
        self.assertTrue(palette._status.isVisible())
        self.assertTrue(palette.input.hasFocus())
        self.assertIs(self.app.focusWidget(), palette.input)
        # WINDOW-команды не скрывают палитру по таймеру 900 мс.
        QTest.qWait(1000)
        self.app.processEvents()
        self.assertTrue(palette.isVisible())
        self.assertEqual(palette.input.text(), "")

    def test_cls_error_when_previous_window_already_closed(self) -> None:
        actions = FakeWindowActions(foreground=555)
        controller, actions = self._make(actions=actions)
        palette = controller.palette
        self._type(controller, "cls")
        self._enter(controller)
        self.assertEqual(actions.closed, [])
        self.assertEqual(self._notice(controller), "Предыдущее окно не найдено")
        self.assertTrue(palette._notice.isVisible())
        self.assertTrue(palette.isVisible())
        self.assertEqual(palette.input.text(), "cls")

    def test_cls_post_failure_shows_exact_notice_without_crash(self) -> None:
        actions = FakeWindowActions(foreground=777, fail_close_hwnds={777})
        actions.valid.add(777)
        controller, actions = self._make(actions=actions)
        palette = controller.palette
        self._type(controller, "cls")
        self._enter(controller)
        self.assertEqual(actions.close_attempts, [777])
        self.assertEqual(actions.closed, [])
        self.assertEqual(self._notice(controller), "Не удалось закрыть окно")
        self.assertTrue(palette.isVisible())
        self.assertEqual(palette.input.text(), "cls")

    def test_foreground_capture_error_is_handled(self) -> None:
        actions = FakeWindowActions(foreground=777, foreground_error=True)
        controller, actions = self._make(actions=actions)
        self.assertIsNone(controller.previous_window_hwnd)
        self.assertTrue(controller.palette.isVisible())
        self._type(controller, "cls")
        self._enter(controller)
        self.assertEqual(self._notice(controller), "Предыдущее окно не найдено")
        self.assertEqual(actions.closed, [])
        self.assertTrue(controller.palette.isVisible())

    def test_close_and_closeall_execute_immediately_and_clear_input(self) -> None:
        actions = FakeWindowActions(
            foreground=999,
            windows=[(21, "My Notepad", 10), (22, "Second Notepad", 10)],
            process_names={10: "notepad.exe"},
        )
        controller, actions = self._make(actions=actions)
        palette = controller.palette
        self._type(controller, "close notepad")
        first = self._results(controller)[0]
        self.assertEqual(first.kind, ResultKind.WINDOW)
        self._enter(controller)
        self.assertEqual(actions.closed, [21])
        self.assertEqual(palette.input.text(), "")
        self.assertEqual(palette._status.text(), "Окно закрыто")
        self.assertTrue(palette.isVisible())
        self.assertIs(self.app.focusWidget(), palette.input)

        actions.windows = [(31, "Third Notepad", 10, True), (32, "Fourth Notepad", 10, True)]
        self._type(controller, "closeall notepad")
        second = self._results(controller)[0]
        self.assertEqual(second.kind, ResultKind.WINDOW)
        self._enter(controller)
        self.assertEqual(actions.closed, [21, 31, 32])
        self.assertEqual(palette.input.text(), "")
        self.assertEqual(palette._status.text(), "Закрытие окон отправлено")
        self.assertTrue(palette.isVisible())

    def test_close_not_found_shows_message_and_keeps_query(self) -> None:
        actions = FakeWindowActions(foreground=999, windows=[(21, "Notepad", 10)])
        controller, actions = self._make(actions=actions)
        palette = controller.palette
        self._type(controller, "close Firefox")
        self._enter(controller)
        self.assertEqual(actions.closed, [])
        self.assertEqual(self._notice(controller), "Окно с заголовком «Firefox» не найдено")
        self.assertTrue(palette.isVisible())
        self.assertEqual(palette.input.text(), "close Firefox")

    def test_autostart_on_off_status_through_palette(self) -> None:
        registry = FakeWinregRegistry()
        patcher = registry.patch()
        patcher.start()
        self.addCleanup(patcher.stop)
        autostart = make_autostart()
        controller, actions = self._make(
            actions=FakeWindowActions(foreground=888),
            providers=[AutostartProvider(autostart)],
        )
        palette = controller.palette
        self._type(controller, "autostart")
        status = self._results(controller)[0]
        self.assertEqual(status.kind, ResultKind.AUTOSTART)
        self.assertEqual(status.title, "Автозапуск выключен")
        self._enter(controller)
        self.assertFalse(autostart.is_enabled())
        self.assertEqual(palette._status.text(), "Автозапуск выключен")

        self._type(controller, "autostart on")
        self._enter(controller)
        self.assertTrue(autostart.is_enabled())
        self.assertEqual(
            registry.values,
            {RUN_VALUE_NAME: (autostart.command, registry.REG_SZ)},
        )
        self.assertEqual(len(registry.create_calls), 1)
        self.assertEqual(palette._status.text(), "Автозапуск включён")
        self.assertTrue(palette.isVisible())
        self._type(controller, "autostart on")
        self._enter(controller)
        self.assertEqual(len(registry.set_calls), 2)
        self.assertEqual(len(registry.values), 1)
        self.assertEqual(registry.values[RUN_VALUE_NAME], (autostart.command, registry.REG_SZ))

        self._type(controller, "autostart off")
        self._enter(controller)
        self.assertFalse(autostart.is_enabled())
        self.assertEqual(palette._status.text(), "Автозапуск выключен")
        self._type(controller, "autostart off")
        self._enter(controller)
        self.assertEqual(len(registry.delete_calls), 2)
        self.assertEqual(registry.values, {})
        self.assertEqual(registry.handles, set())

    def test_window_command_cancels_pending_autostart_autohide(self) -> None:
        registry = FakeWinregRegistry()
        patcher = registry.patch()
        patcher.start()
        self.addCleanup(patcher.stop)
        autostart = make_autostart()
        actions = FakeWindowActions(foreground=777)
        actions.valid.add(777)
        controller, actions = self._make(
            actions=actions,
            providers=[AutostartProvider(autostart)],
        )
        palette = controller.palette
        self._type(controller, "autostart on")
        self._enter(controller)
        self.assertTrue(autostart.is_enabled())
        self.assertEqual(registry.values[RUN_VALUE_NAME], (autostart.command, registry.REG_SZ))
        self.assertTrue(palette._auto_hide_timer.isActive())
        self._type(controller, "cls")
        self._enter(controller)
        self.assertEqual(actions.closed, [777])
        self.assertFalse(palette._auto_hide_timer.isActive())
        QTest.qWait(1000)
        self.app.processEvents()
        self.assertTrue(palette.isVisible())
        self.assertEqual(palette.input.text(), "")
        self.assertIs(self.app.focusWidget(), palette.input)

    def test_autostart_failure_shows_exact_error_without_generic_prefix(self) -> None:
        registry = FakeWinregRegistry()
        registry.fail_write = True
        patcher = registry.patch()
        patcher.start()
        self.addCleanup(patcher.stop)
        autostart = make_autostart()
        controller, _actions = self._make(providers=[AutostartProvider(autostart)])
        palette = controller.palette
        self._type(controller, "autostart on")
        self._enter(controller)
        self.assertEqual(
            self._notice(controller),
            "Не удалось включить автозапуск: нет доступа",
        )
        self.assertNotIn("Не удалось выполнить", self._notice(controller))
        self.assertTrue(palette.isVisible())
        self.assertFalse(autostart.is_enabled())


if __name__ == "__main__":
    unittest.main()

