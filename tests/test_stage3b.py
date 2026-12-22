"""Тесты Этапа 3b: системные действия с подтверждением и таймер."""

from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.controller import KbdLauncherController
from app.timer import CountdownTimer
from config import AppConfig
from core.commands import Command, CommandContext, CommandRegistry
from core.duration import duration_message, format_clock, format_human, parse_duration
from core.power import SYSTEM_COMMANDS, SystemCommandProvider
from core.search import ResultKind, SearchService
from core.timer_command import TimerProvider, TimerRequest, parse_timer_query

BASE_TOOLTIP = "KbdLauncher · ctrl+alt+shift+f11"


class FakePower:
    """Записывает вызовы вместо реальной блокировки/перезагрузки."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def lock(self) -> None:
        self.calls.append("lock")

    def sleep(self) -> None:
        self.calls.append("sleep")

    def restart(self) -> None:
        self.calls.append("restart")

    def shutdown(self) -> None:
        self.calls.append("shutdown")


class FailingPower(FakePower):
    def restart(self) -> None:
        self.calls.append("restart")
        raise RuntimeError("тестовая ошибка shutdown")


class FakeClock:
    """Ручные часы: тесты не ждут реальные минуты."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeTimer:
    """Минимальная замена CountdownTimer для тестов провайдера."""

    def __init__(self) -> None:
        self.active = False
        self.remaining: str | None = None
        self.started: list[int] = []
        self.cancel_count = 0

    @property
    def is_active(self) -> bool:
        return self.active

    def remaining_text(self) -> str | None:
        return self.remaining

    def start(self, seconds: int) -> None:
        self.started.append(seconds)
        self.active = True
        self.remaining = format_clock(seconds)

    def cancel(self) -> None:
        self.cancel_count += 1
        self.active = False
        self.remaining = None


class DurationTests(unittest.TestCase):
    def test_parse_duration_units(self) -> None:
        self.assertEqual(parse_duration("25"), 25 * 60)
        self.assertEqual(parse_duration("90s"), 90)
        self.assertEqual(parse_duration("5m"), 300)
        self.assertEqual(parse_duration("1h"), 3600)
        self.assertEqual(parse_duration("1H"), 3600)
        self.assertIsNone(parse_duration("0"))
        self.assertIsNone(parse_duration("25x"))
        self.assertIsNone(parse_duration(""))

    def test_format_helpers(self) -> None:
        self.assertEqual(format_clock(1499), "24:59")
        self.assertEqual(format_clock(3600), "1:00:00")
        self.assertEqual(format_human(1500), "25 мин")
        self.assertEqual(format_human(90), "90 сек")
        self.assertEqual(format_human(3600), "1 ч")

    def test_duration_message(self) -> None:
        self.assertEqual(duration_message(1500), "25 минут истекло")
        self.assertEqual(duration_message(10), "10 секунд истекло")
        self.assertEqual(duration_message(60), "1 минута истекло")


class SystemCommandTests(unittest.TestCase):
    def test_only_exact_names_or_aliases_match(self) -> None:
        provider = SystemCommandProvider(FakePower())
        for query in (
            "restart",
            "RESTART",
            "перезагрузка",
            "lock",
            "блок",
            "sleep",
            "сон",
            "shutdown",
            "выключить",
        ):
            self.assertEqual(len(provider.search(query)), 1, query)
        # Короткие префиксы не должны засорять выдачу системными командами.
        for query in ("sh", "ch", "res", "lo", "выкл"):
            self.assertEqual(provider.search(query), [], query)

    def test_each_command_calls_its_action(self) -> None:
        power = FakePower()
        provider = SystemCommandProvider(power)
        for spec in SYSTEM_COMMANDS:
            results = provider.search(spec.key)
            self.assertEqual(len(results), 1, spec.key)
            self.assertEqual(results[0].kind, ResultKind.SYSTEM)
            results[0].command.execute(CommandContext())
        self.assertEqual(power.calls, [spec.key for spec in SYSTEM_COMMANDS])

    def test_system_priority_above_exact_program(self) -> None:
        registry = CommandRegistry()
        registry.register(
            Command(name="lock", aliases=(), description="программа", handler=lambda _ctx: None)
        )
        service = SearchService(registry, [SystemCommandProvider(FakePower())])
        results = service.search("lock")
        self.assertEqual(results[0].kind, ResultKind.SYSTEM)
        self.assertEqual(results[1].kind, ResultKind.PROGRAM)
        self.assertTrue(results[1].exact)
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)

    def test_short_prefix_does_not_show_system(self) -> None:
        service = SearchService(CommandRegistry(), [SystemCommandProvider(FakePower())])
        self.assertNotIn(ResultKind.SYSTEM, [result.kind for result in service.search("sh")])


class TimerCommandTests(unittest.TestCase):
    def test_parse_queries(self) -> None:
        self.assertEqual(parse_timer_query("t 25"), TimerRequest("start", 1500))
        self.assertEqual(parse_timer_query("timer 90s"), TimerRequest("start", 90))
        self.assertEqual(parse_timer_query("t 5m"), TimerRequest("start", 300))
        self.assertEqual(parse_timer_query("t 1h"), TimerRequest("start", 3600))
        self.assertEqual(parse_timer_query("t"), TimerRequest("status"))
        self.assertEqual(parse_timer_query("t cancel"), TimerRequest("cancel"))
        self.assertEqual(parse_timer_query("t off"), TimerRequest("cancel"))
        self.assertEqual(parse_timer_query("t abc"), TimerRequest("invalid"))
        self.assertIsNone(parse_timer_query("timerx 5"))
        self.assertIsNone(parse_timer_query("2+2"))

    def test_timer_result_is_first_and_starts(self) -> None:
        timer = FakeTimer()
        service = SearchService(CommandRegistry(), [TimerProvider(timer)])
        results = service.search("t 25")
        self.assertEqual(results[0].kind, ResultKind.TIMER)
        self.assertEqual(results[0].title, "Запустить таймер на 25 мин")
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)
        results[0].command.execute(CommandContext())
        self.assertEqual(timer.started, [1500])

    def test_units_in_title(self) -> None:
        timer = FakeTimer()
        service = SearchService(CommandRegistry(), [TimerProvider(timer)])
        self.assertEqual(service.search("t 90s")[0].title, "Запустить таймер на 90 сек")
        self.assertEqual(service.search("t 5m")[0].title, "Запустить таймер на 5 мин")
        self.assertEqual(service.search("t 1h")[0].title, "Запустить таймер на 1 ч")

    def test_status_hint_and_active_timer(self) -> None:
        timer = FakeTimer()
        service = SearchService(CommandRegistry(), [TimerProvider(timer)])
        self.assertEqual(service.search("t")[0].title, "t <минуты> — запустить таймер")
        timer.active = True
        timer.remaining = "24:59"
        self.assertEqual(service.search("t")[0].title, "Осталось: 24:59")

    def test_cancel_result(self) -> None:
        timer = FakeTimer()
        timer.active = True
        timer.remaining = "10:00"
        results = SearchService(CommandRegistry(), [TimerProvider(timer)]).search("t cancel")
        self.assertEqual(results[0].title, "Отменить таймер")
        results[0].command.execute(CommandContext())
        self.assertEqual(timer.cancel_count, 1)

    def test_invalid_duration(self) -> None:
        service = SearchService(CommandRegistry(), [TimerProvider(FakeTimer())])
        self.assertEqual(service.search("t abc")[0].title, "Не понял длительность таймера")


class CountdownTimerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["kbdlauncher-tests"])

    def test_ticks_and_finishes(self) -> None:
        clock = FakeClock()
        timer = CountdownTimer(clock=clock)
        seen: list[str] = []
        done: list[str] = []
        timer.remaining_changed.connect(seen.append)
        timer.finished.connect(done.append)

        timer.start(10)
        self.assertTrue(timer.is_active)
        self.assertEqual(timer.remaining_text(), "00:10")

        clock.now += 3
        timer._on_tick()
        self.assertEqual(timer.remaining_text(), "00:07")

        clock.now += 7
        timer._on_tick()
        self.assertFalse(timer.is_active)
        self.assertEqual(seen[-1], "00:00")
        self.assertEqual(done, ["10 секунд истекло"])

    def test_new_start_replaces_previous(self) -> None:
        clock = FakeClock()
        timer = CountdownTimer(clock=clock)
        timer.start(60)
        clock.now += 30
        timer.start(10)
        self.assertEqual(timer.remaining_seconds(), 10)

    def test_cancel_emits_signal(self) -> None:
        timer = CountdownTimer(clock=FakeClock())
        cancelled: list[bool] = []
        timer.cancelled.connect(lambda: cancelled.append(True))
        timer.start(60)
        timer.cancel()
        self.assertFalse(timer.is_active)
        self.assertEqual(cancelled, [True])
        timer.cancel()  # повторная отмена ничего не эмитит
        self.assertEqual(cancelled, [True])


class Stage3bUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["kbdlauncher-tests"])

    def _make(self, *, power=None, timeout: int = 5000):
        power = power if power is not None else FakePower()
        clock = FakeClock()
        timer = CountdownTimer(clock=clock)
        config = AppConfig(hotkey="ctrl+alt+shift+f11", project_folder=".")
        controller = KbdLauncherController(
            self.app,
            config,
            CommandRegistry(),
            providers=[SystemCommandProvider(power), TimerProvider(timer)],
            timer=timer,
            confirmation_timeout_ms=timeout,
        )
        self.addCleanup(controller.shutdown)
        controller.start(show_on_start=True)
        self.app.processEvents()
        return controller, power, timer, clock

    def _submit(self, controller, text: str) -> None:
        controller.palette.input.setText(text)
        self.app.processEvents()
        QTest.keyClick(controller.palette.input, Qt.Key.Key_Return)
        self.app.processEvents()

    def _confirm(self, controller, text: str = "y") -> None:
        QTest.keyClicks(controller.palette.input, text)
        QTest.keyClick(controller.palette.input, Qt.Key.Key_Return)
        self.app.processEvents()

    def test_restart_asks_confirmation_and_executes_on_y(self) -> None:
        controller, power, _, _ = self._make()
        self._submit(controller, "restart")
        self.assertEqual(power.calls, [])
        self.assertTrue(controller.palette.isVisible())
        self.assertIn("Перезагрузить компьютер?", controller.palette._notice.text())
        self.assertTrue(controller.palette._notice.isVisible())
        self.assertEqual(controller.palette.input.text(), "")

        self._confirm(controller, "y")
        self.assertEqual(power.calls, ["restart"])
        self.assertFalse(controller.palette.isVisible())

    def test_other_input_cancels_without_executing(self) -> None:
        controller, power, _, _ = self._make()
        self._submit(controller, "shutdown")
        self._confirm(controller, "n")
        self.assertEqual(power.calls, [])
        self.assertFalse(controller.palette.isVisible())

    def test_escape_cancels_without_executing(self) -> None:
        controller, power, _, _ = self._make()
        self._submit(controller, "sleep")
        QTest.keyClick(controller.palette.input, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertEqual(power.calls, [])
        self.assertFalse(controller.palette.isVisible())

    def test_confirmation_times_out(self) -> None:
        controller, power, _, _ = self._make(timeout=50)
        self._submit(controller, "lock")
        QTest.qWait(200)
        self.assertEqual(power.calls, [])
        self.assertFalse(controller.palette.isVisible())

    def test_lock_executes_on_y(self) -> None:
        controller, power, _, _ = self._make()
        self._submit(controller, "блок")
        self.assertIn("Заблокировать компьютер?", controller.palette._notice.text())
        self._confirm(controller, "y")
        self.assertEqual(power.calls, ["lock"])

    def test_failure_shows_message_in_palette(self) -> None:
        controller, power, _, _ = self._make(power=FailingPower())
        self._submit(controller, "restart")
        self._confirm(controller, "y")
        self.assertEqual(power.calls, ["restart"])
        self.assertTrue(controller.palette.isVisible())
        self.assertIn("Не удалось выполнить", controller.palette._notice.text())

    def test_timer_start_sets_tooltip_and_counts_down(self) -> None:
        controller, _, timer, clock = self._make()
        self._submit(controller, "t 25")
        self.assertTrue(timer.is_active)
        self.assertEqual(controller._tray.tooltip, "Таймер: 25:00")
        self.assertIn("Таймер запущен", controller.palette._status.text())

        clock.now += 1
        timer._on_tick()
        self.assertEqual(controller._tray.tooltip, "Таймер: 24:59")

    def test_timer_status_query_shows_remaining(self) -> None:
        controller, _, timer, clock = self._make()
        timer.start(1500)
        clock.now += 1
        timer._on_tick()
        controller.palette.input.setText("t")
        self.app.processEvents()
        item = controller.palette.results.item(0)
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole).title, "Осталось: 24:59")

    def test_timer_hint_when_inactive(self) -> None:
        controller, _, _, _ = self._make()
        controller.palette.input.setText("t")
        self.app.processEvents()
        item = controller.palette.results.item(0)
        self.assertEqual(
            item.data(Qt.ItemDataRole.UserRole).title, "t <минуты> — запустить таймер"
        )

    def test_timer_cancel_resets_tooltip(self) -> None:
        controller, _, timer, _ = self._make()
        timer.start(1500)
        self.assertEqual(controller._tray.tooltip, "Таймер: 25:00")
        self._submit(controller, "t cancel")
        self.assertFalse(timer.is_active)
        self.assertEqual(controller._tray.tooltip, BASE_TOOLTIP)

    def test_timer_finish_notifies_and_beeps(self) -> None:
        controller, _, timer, clock = self._make()
        with mock.patch.object(controller._tray, "notify", return_value=True) as notify, mock.patch.object(
            controller, "_beep"
        ) as beep:
            timer.start(60)
            clock.now += 60
            timer._on_tick()
            self.app.processEvents()

        notify.assert_called_once_with("Таймер", "1 минута истекло")
        beep.assert_called_once()
        self.assertEqual(controller._tray.tooltip, BASE_TOOLTIP)


if __name__ == "__main__":
    unittest.main()
