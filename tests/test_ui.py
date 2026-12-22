from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

# UI-тесты должны быть безоконными и не зависеть от рабочего стола.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel

    from app.commands import build_default_registry
    from app.controller import KbdLauncherController
    from app.hotkey import GlobalHotkey, HotkeyRegistrationError
    from config import AppConfig
    from core.commands import CommandContext
    from core.search import ResultKind, SearchService
    from ui.palette import PaletteWindow
    from ui.tray import TrayIcon

    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, "Для UI-тестов установите PySide6")
class QtTestCase(unittest.TestCase):
    app: QApplication

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["kbdlauncher-tests"])


class PaletteWindowTests(QtTestCase):
    def setUp(self) -> None:
        self.window = PaletteWindow(SearchService(build_default_registry()), hotkey="ctrl+space")
        self.window._fade.setDuration(1)

    def tearDown(self) -> None:
        self.window.hide_palette()
        self.window.deleteLater()
        self.app.processEvents()

    def _show(self) -> None:
        self.window.show_palette()
        self.app.processEvents()

    def _result_at(self, row: int):
        return self.window.results.item(row).data(Qt.ItemDataRole.UserRole)

    def test_show_escape_and_toggle(self) -> None:
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.window.results.count(), 3)

        self._show()
        self.assertTrue(self.window.isVisible())

        QTest.keyClick(self.window.input, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertFalse(self.window.isVisible())

        self.window.toggle()
        self.app.processEvents()
        self.assertTrue(self.window.isVisible())
        self.window.toggle()
        self.app.processEvents()
        self.assertFalse(self.window.isVisible())

    def test_typing_updates_list_and_arrows_move_selection(self) -> None:
        self._show()
        self.window.input.setText("открыть")
        self.app.processEvents()
        self.assertEqual(self.window.results.count(), 3)
        self.assertEqual(self._result_at(0).kind, ResultKind.PROGRAM)
        self.assertEqual(self._result_at(2).kind, ResultKind.GOOGLE)
        self.assertEqual(self.window.results.currentRow(), 0)

        QTest.keyClick(self.window.input, Qt.Key.Key_Down)
        self.assertEqual(self.window.results.currentRow(), 1)
        QTest.keyClick(self.window.input, Qt.Key.Key_Down)
        self.assertEqual(self.window.results.currentRow(), 2)
        QTest.keyClick(self.window.input, Qt.Key.Key_Down)
        self.assertEqual(self.window.results.currentRow(), 2, "список не должен уходить за последнюю строку")
        QTest.keyClick(self.window.input, Qt.Key.Key_Up)
        self.assertEqual(self.window.results.currentRow(), 1)
        QTest.keyClick(self.window.input, Qt.Key.Key_Up)
        self.assertEqual(self.window.results.currentRow(), 0)
        QTest.keyClick(self.window.input, Qt.Key.Key_Up)
        self.assertEqual(self.window.results.currentRow(), 0)

    def test_enter_hides_palette_and_emits_selected_stub(self) -> None:
        emitted = []
        self.window.result_activated.connect(emitted.append)
        self._show()
        self.window.input.setText("терминал")
        self.app.processEvents()
        self.assertEqual(self._result_at(0).title, "Открыть терминал")

        QTest.keyClick(self.window.input, Qt.Key.Key_Return)
        self.app.processEvents()

        self.assertFalse(self.window.isVisible())
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0].title, "Открыть терминал")
        self.assertEqual(self.window.input.text(), "")

        # Stage 3a: команда «Открыть терминал» теперь реальная (заглушки убраны).
        # Проверяем вызов действия, не запуская настоящий терминал.
        with mock.patch("app.system_actions.SystemActions.open_terminal") as open_terminal:
            emitted[0].command.execute(
                CommandContext(query=emitted[0].query, config=AppConfig())
            )
        open_terminal.assert_called_once()
        self.assertEqual(open_terminal.call_args.args[0], Path.home())

    def test_fuzzy_and_google_fallback_are_visible(self) -> None:
        self._show()
        self.window.input.setText("откпр")
        self.app.processEvents()
        self.assertEqual(self._result_at(0).title, "Открыть проводник")
        self.assertFalse(self._result_at(0).exact)
        self.assertEqual(self._result_at(1).kind, ResultKind.GOOGLE)

        self.window.input.setText("абракадабра")
        self.app.processEvents()
        self.assertEqual(self.window.results.count(), 1)
        self.assertEqual(self._result_at(0).kind, ResultKind.GOOGLE)


class TrayMenuTests(QtTestCase):
    def test_menu_actions_emit_signals_and_toggle_label(self) -> None:
        tray = TrayIcon("ctrl+space")
        self.addCleanup(tray.deleteLater)
        actions = tray.findChildren(QAction)
        toggle = next(action for action in actions if "палитру" in action.text())
        quit_action = next(action for action in actions if action.text() == "Выход")

        toggles = []
        quits = []
        tray.toggle_requested.connect(lambda: toggles.append(True))
        tray.quit_requested.connect(lambda: quits.append(True))

        toggle.trigger()
        quit_action.trigger()
        self.assertEqual(toggles, [True])
        self.assertEqual(quits, [True])

        tray.set_palette_visible(True)
        self.assertEqual(toggle.text(), "Скрыть палитру")
        tray.set_palette_visible(False)
        self.assertEqual(toggle.text(), "Показать палитру")


class FakeKeyboard:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.hotkey: str | None = None
        self.callback = None
        self.removed: list[object] = []

    def add_hotkey(self, hotkey: str, callback):
        if self.error is not None:
            raise self.error
        self.hotkey = hotkey
        self.callback = callback
        return None  # намеренно «ложный» handle: менеджер обязан помнить флаг регистрации

    def remove_hotkey(self, handle) -> None:
        self.removed.append(handle)


class GlobalHotkeyTests(QtTestCase):
    def test_register_callback_and_unregister(self) -> None:
        fake = FakeKeyboard()
        hotkey = GlobalHotkey(backend=fake)
        fired = []
        hotkey.activated.connect(lambda: fired.append(True))

        hotkey.register("ctrl+space")
        self.assertEqual(fake.hotkey, "ctrl+space")
        self.assertIsNotNone(fake.callback)
        fake.callback()
        self.assertEqual(fired, [True])

        hotkey.unregister()
        hotkey.unregister()
        self.assertEqual(fake.removed, [None])

    def test_registration_failure_is_clear_and_does_not_crash(self) -> None:
        fake = FakeKeyboard(error=ValueError("already registered"))
        hotkey = GlobalHotkey(backend=fake)
        with self.assertRaises(HotkeyRegistrationError) as ctx:
            hotkey.register("ctrl+space")
        message = str(ctx.exception)
        self.assertIn("ctrl+space", message)
        self.assertIn("already registered", message)
        self.assertIn("трея", message)

        with self.assertRaises(HotkeyRegistrationError):
            GlobalHotkey(backend=fake).register("   ")


class ControllerIntegrationTests(QtTestCase):
    def test_registered_hotkey_toggles_palette_and_enter_runs_stub(self) -> None:
        fake = FakeKeyboard()
        hotkey = GlobalHotkey(backend=fake)
        controller = KbdLauncherController(
            self.app, AppConfig(), build_default_registry(), hotkey=hotkey
        )
        self.addCleanup(controller.shutdown)
        self.addCleanup(controller.deleteLater)

        controller.start(show_on_start=False)
        self.assertFalse(controller.palette.isVisible())
        self.assertIsNotNone(fake.callback)

        fake.callback()
        self.app.processEvents()
        self.assertTrue(controller.palette.isVisible())

        fake.callback()
        self.app.processEvents()
        self.assertFalse(controller.palette.isVisible())

        fake.callback()
        self.app.processEvents()
        self.assertTrue(controller.palette.isVisible())
        controller.palette.input.setText("терминал")
        self.app.processEvents()

        # Stage 3a: команда "Открыть терминал" теперь реальная (без заглушки).
        # Проверяем сам факт выполнения команды и скрытие палитры.
        executed = []
        original = controller._execute_command
        def spy(command, query="", *args, **kwargs):
            executed.append((command.name, query))
            # Не запускаем реальный терминал в тесте.
            return None
        controller._execute_command = spy
        try:
            QTest.keyClick(controller.palette.input, Qt.Key.Key_Return)
            self.app.processEvents()
        finally:
            controller._execute_command = original

        self.assertFalse(controller.palette.isVisible())
        self.assertTrue(executed)
        self.assertIn("терминал", executed[0][0].lower())

    def test_hotkey_failure_shows_notice_and_keeps_app_alive(self) -> None:
        fake = FakeKeyboard(error=ValueError("hotkey is busy"))
        controller = KbdLauncherController(
            self.app,
            AppConfig(),
            build_default_registry(),
            hotkey=GlobalHotkey(backend=fake),
        )
        self.addCleanup(controller.shutdown)
        self.addCleanup(controller.deleteLater)

        controller.start(show_on_start=True)
        self.app.processEvents()

        notice = controller.palette.findChild(QLabel, "noticeLabel")
        self.assertIsNotNone(notice)
        self.assertTrue(controller.palette.isVisible())
        self.assertFalse(notice.isHidden())
        self.assertIn("ctrl+space", notice.text())
        self.assertIn("hotkey is busy", notice.text())
        self.assertIn("трея", notice.text())


if __name__ == "__main__":
    unittest.main()
