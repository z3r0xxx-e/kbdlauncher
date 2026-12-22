"""Тесты Этапа 3a: калькулятор, URL, Google fallback, реальные команды."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.commands import build_default_registry
from app.controller import KbdLauncherController
from config import AppConfig
from core.commands import CommandContext, CommandRegistry
from core.search import ResultKind, SearchService
from core.web_actions import CalculatorProvider, ClipboardActions, GoogleFallbackProvider, UrlProvider


class Stage3aCoreTests(unittest.TestCase):
    def test_calculator_returns_result_and_copies(self) -> None:
        copied: list[str] = []
        provider = CalculatorProvider(ClipboardActions(copy_text=copied.append))
        service = SearchService(CommandRegistry(), providers=[provider])

        results = service.search("2+2*3")

        self.assertTrue(results)
        self.assertEqual(results[0].kind, ResultKind.CALCULATOR)
        self.assertEqual(results[0].title, "= 8")
        self.assertEqual(list(provider.search("2+")), [])
        self.assertEqual(list(provider.search("привет")), [])

        # Выполнение команды должно копировать значение.
        results[0].command.execute(mock.Mock())
        self.assertEqual(copied, ["8"])

    def test_calculator_priority_over_url(self) -> None:
        # Выражение не должно трактоваться как URL; калькулятор должен быть первым.
        service = SearchService(CommandRegistry(), providers=[CalculatorProvider(ClipboardActions(copy_text=lambda _t: None)), UrlProvider()])
        results = service.search("2+2*3")
        self.assertEqual(results[0].kind, ResultKind.CALCULATOR)

    def test_url_provider_detects_domain_and_normalizes(self) -> None:
        provider = UrlProvider()
        service = SearchService(CommandRegistry(), providers=[provider])

        results = service.search("github.com")

        self.assertTrue(results)
        self.assertEqual(results[0].kind, ResultKind.URL)
        self.assertEqual(results[0].title, "Открыть https://github.com")
        with mock.patch("core.web_actions.webbrowser.open") as open_mock:
            results[0].command.execute(mock.Mock())
        open_mock.assert_called_once_with("https://github.com")

    def test_url_provider_keeps_https(self) -> None:
        provider = UrlProvider()
        results = SearchService(CommandRegistry(), providers=[provider]).search("https://ya.ru")
        self.assertEqual(results[0].title, "Открыть https://ya.ru")

    def test_google_fallback_is_last_when_real_result_exists(self) -> None:
        """Fallback может быть последним, но не должен быть первым при реальном результате."""
        service = SearchService(CommandRegistry(), providers=[UrlProvider()])
        results = service.search("github.com")
        self.assertEqual(results[0].kind, ResultKind.URL)
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)
        self.assertEqual(results[-1].title, "Найти в Google: github.com")

        empty = SearchService(CommandRegistry(), providers=[]).search("абракадабра")
        self.assertTrue(empty)
        self.assertEqual(empty[0].kind, ResultKind.GOOGLE)
        self.assertEqual(empty[0].title, "Найти в Google: абракадабра")
        with mock.patch("core.search.webbrowser.open") as open_mock:
            empty[0].command.execute(CommandContext(query=empty[0].query))
        open_mock.assert_called_once()
        self.assertIn("google.com/search", open_mock.call_args.args[0])
        self.assertIn("q=%D0%B0%D0%B1%D1%80%D0%B0%D0%BA%D0%B0%D0%B4%D0%B0%D0%B1%D1%80%D0%B0", open_mock.call_args.args[0])

    def test_google_command_strips_alias_prefix(self) -> None:
        registry = build_default_registry()
        # Реестр ищет через search(); отдельного find() нет.
        matches = registry.search("g")
        self.assertTrue(matches)
        cmd = matches[0].command
        with mock.patch("app.commands.webbrowser.open") as open_mock:
            cmd.execute(mock.Mock(query="g нейросети"))
        self.assertIn("q=%D0%BD%D0%B5%D0%B9%D1%80%D0%BE%D1%81%D0%B5%D1%82%D0%B8", open_mock.call_args.args[0])
        self.assertNotIn("q=g+", open_mock.call_args.args[0])

    def test_real_commands_have_no_stub_text(self) -> None:
        # Не запускаем реальные действия; проверяем, что имена/алиасы сохранены.
        registry = build_default_registry()
        for query in ("проводник", "терминал", "гугл"):
            self.assertTrue(registry.search(query), query)
        # В командах больше нет консольных заглушек: не должно быть print(...).
        from app import commands as commands_module
        source = Path(commands_module.__file__).read_text(encoding="utf-8")
        self.assertNotIn("print(", source)


class Stage3aUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _make_controller(self):
        config = AppConfig(hotkey="ctrl+alt+space", project_folder=".")
        return KbdLauncherController(self.app, config, CommandRegistry(), providers=[])

    def test_calculator_enter_copies_and_shows_status(self) -> None:
        copied: list[str] = []
        config = AppConfig(hotkey="ctrl+alt+space", project_folder=".")
        provider = CalculatorProvider(ClipboardActions(copy_text=copied.append))
        controller = KbdLauncherController(self.app, config, CommandRegistry(), providers=[provider])
        try:
            controller.start(show_on_start=True)
            self.app.processEvents()
            controller.palette.input.setText("2+2*3")
            self.app.processEvents()
            # Активируем первый результат (калькулятор)
            from PySide6.QtTest import QTest
            from PySide6.QtCore import Qt
            QTest.keyClick(controller.palette.input, Qt.Key.Key_Return)
            self.app.processEvents()
            self.assertEqual(copied, ["8"])
            self.assertTrue(controller.palette._status.isVisible())
            self.assertIn("8", controller.palette._status.text())
        finally:
            controller.shutdown()

    def test_url_enter_opens_browser(self) -> None:
        config = AppConfig(hotkey="ctrl+alt+space", project_folder=".")
        controller = KbdLauncherController(self.app, config, CommandRegistry(), providers=[UrlProvider()])
        try:
            controller.start(show_on_start=True)
            self.app.processEvents()
            controller.palette.input.setText("github.com")
            self.app.processEvents()
            from PySide6.QtTest import QTest
            from PySide6.QtCore import Qt
            with mock.patch("core.web_actions.webbrowser.open") as open_mock:
                QTest.keyClick(controller.palette.input, Qt.Key.Key_Return)
                self.app.processEvents()
            open_mock.assert_called_once_with("https://github.com")
        finally:
            controller.shutdown()

    def test_google_fallback_enter_opens_browser(self) -> None:
        config = AppConfig(hotkey="ctrl+alt+space", project_folder=".")
        controller = KbdLauncherController(self.app, config, CommandRegistry(), providers=[])
        try:
            controller.start(show_on_start=True)
            self.app.processEvents()
            controller.palette.input.setText("абракадабра")
            self.app.processEvents()
            from PySide6.QtTest import QTest
            from PySide6.QtCore import Qt
            with mock.patch("core.search.webbrowser.open") as open_mock:
                QTest.keyClick(controller.palette.input, Qt.Key.Key_Return)
                self.app.processEvents()
            open_mock.assert_called_once()
            self.assertIn("google.com/search", open_mock.call_args.args[0])
        finally:
            controller.shutdown()


if __name__ == "__main__":
    unittest.main()
