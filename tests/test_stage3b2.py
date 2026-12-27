"""Тесты Этапа 3b-2: история текстового буфера обмена."""

from __future__ import annotations

import os
import unittest
import uuid
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.clipboard_watcher import ClipboardWatcher
from app.controller import KbdLauncherController
from app.stage2 import create_stage2_services
from config import AppConfig
from core.clipboard_history import (
    CLIPBOARD_PREVIEW_LENGTH,
    MAX_CLIPBOARD_ENTRY_LENGTH,
    ClipboardHistory,
    ClipboardProvider,
    ClipboardRequest,
    clipboard_preview,
    parse_clipboard_query,
)
from core.commands import Command, CommandContext, CommandRegistry
from core.indexer import IndexLocations
from core.search import ResultKind, SearchResult, SearchService, sort_results
from core.web_actions import ClipboardActions

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES = TESTS_DIR / "fixtures" / "stage2"


def _noop(_ctx) -> None:
    return None


class FakeClipboard(QObject):
    """Мок QClipboard: тот же сигнал dataChanged и mimeData(), но без системы."""

    dataChanged = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._mime: QMimeData | None = QMimeData()
        self.copies: list[str] = []

    def mimeData(self) -> QMimeData | None:
        return self._mime

    def setText(self, text: str) -> None:
        mime = QMimeData()
        mime.setText(text)
        self._mime = mime
        self.copies.append(text)
        self.dataChanged.emit()

    def set_mime(self, mime: QMimeData | None) -> None:
        self._mime = mime
        self.dataChanged.emit()

    def text(self) -> str:
        return self._mime.text() if self._mime is not None else ""


class ClipboardPreviewTests(unittest.TestCase):
    def test_newlines_become_spaces(self) -> None:
        self.assertEqual(clipboard_preview("раз\nдва\r\nтри\rчетыре"), "раз два три четыре")
        self.assertEqual(clipboard_preview("одна строка"), "одна строка")

    def test_long_text_is_cut_at_60_with_ellipsis(self) -> None:
        exactly = "а" * CLIPBOARD_PREVIEW_LENGTH
        self.assertEqual(clipboard_preview(exactly), exactly)
        self.assertEqual(len(clipboard_preview(exactly)), 60)
        self.assertNotIn("…", clipboard_preview(exactly))

        longer = "б" * (CLIPBOARD_PREVIEW_LENGTH + 1)
        preview = clipboard_preview(longer)
        self.assertEqual(preview, "б" * 60 + "…")
        self.assertEqual(len(preview), 61)

    def test_newlines_are_replaced_before_cutting(self) -> None:
        text = "Первая строка\nВторая строка " + "хвост" * 30
        preview = clipboard_preview(text)
        self.assertNotIn("\n", preview)
        self.assertTrue(preview.startswith("Первая строка Вторая строка "))
        self.assertTrue(preview.endswith("…"))
        self.assertEqual(len(preview), 61)


class ClipboardHistoryTests(unittest.TestCase):
    def test_newest_first_and_limit(self) -> None:
        history = ClipboardHistory(limit=3)
        self.assertTrue(history.add("один"))
        self.assertTrue(history.add("два"))
        self.assertTrue(history.add("три"))
        self.assertTrue(history.add("четыре"))
        self.assertEqual(history.entries, ("четыре", "три", "два"))
        self.assertEqual(len(history), 3)
        self.assertEqual(history.limit, 3)
        self.assertNotIn("один", history.entries)

    def test_default_limit_is_ten(self) -> None:
        history = ClipboardHistory()
        self.assertEqual(history.limit, 10)
        for index in range(15):
            history.add(f"запись {index}")
        self.assertEqual(len(history), 10)
        self.assertEqual(history.entries[0], "запись 14")
        self.assertEqual(history.entries[-1], "запись 5")

    def test_duplicate_top_is_ignored_and_old_duplicate_moves_up(self) -> None:
        history = ClipboardHistory(limit=5)
        history.add("а")
        history.add("б")
        history.add("в")
        self.assertEqual(history.entries, ("в", "б", "а"))

        # Повтор верхней записи ничего не меняет (лишние dataChanged не растят историю).
        self.assertFalse(history.add("в"))
        self.assertEqual(history.entries, ("в", "б", "а"))
        self.assertEqual(len(history), 3)

        # Повтор более старой записи поднимает её наверх без дубликата.
        self.assertTrue(history.add("а"))
        self.assertEqual(history.entries, ("а", "в", "б"))
        self.assertEqual(len(history), 3)
        self.assertEqual(history.entries.count("а"), 1)

    def test_empty_text_is_ignored(self) -> None:
        history = ClipboardHistory()
        self.assertFalse(history.add(""))
        self.assertEqual(len(history), 0)

    def test_long_entry_is_truncated_to_10000_chars(self) -> None:
        self.assertEqual(MAX_CLIPBOARD_ENTRY_LENGTH, 10_000)
        text = "a" * 9_999 + "b" * 500
        history = ClipboardHistory()
        self.assertTrue(history.add(text))
        self.assertEqual(len(history.entries[0]), 10_000)
        self.assertEqual(history.entries[0], text[:10_000])
        # В лимит попали 9 999 букв "a" и только первая "b".
        self.assertEqual(history.entries[0].count("b"), 1)
        self.assertTrue(history.entries[0].endswith("b"))

        # Разные хвосты за пределами лимита дают одинаковую сохранённую запись.
        self.assertFalse(history.add(text[:10_000] + "другой хвост"))
        self.assertEqual(len(history), 1)

    def test_custom_max_length_and_empty_after_truncation(self) -> None:
        history = ClipboardHistory(limit=2, max_entry_length=4)
        self.assertTrue(history.add("abcdef"))
        self.assertEqual(history.entries, ("abcd",))
        self.assertFalse(history.add(""))
        # Обрезка применяется и в маленьком хранилище, и для пробельных строк.
        small = ClipboardHistory(limit=2, max_entry_length=2)
        self.assertTrue(small.add("xyz"))
        self.assertEqual(small.entries, ("xy",))

    def test_filter_is_case_insensitive_and_keeps_order(self) -> None:
        history = ClipboardHistory(limit=10)
        history.add("Список дел")
        history.add("Отчёт за Март")
        history.add("отчёт за апрель")
        history.add("Письмо ёжику")
        self.assertEqual(
            history.search("отчёт"),
            ("отчёт за апрель", "Отчёт за Март"),
        )
        self.assertEqual(history.search("ОТЧЕТ"), ("отчёт за апрель", "Отчёт за Март"))
        self.assertEqual(history.search("ДЕЛ"), ("Список дел",))
        self.assertEqual(history.search("ежик"), ("Письмо ёжику",))
        self.assertEqual(history.search(""), history.entries)
        self.assertEqual(history.search("   "), history.entries)
        self.assertEqual(history.search("нет такого"), ())

    def test_filter_matches_words_across_newlines(self) -> None:
        history = ClipboardHistory()
        history.add("первая строка\nвторая строка")
        self.assertEqual(history.search("строка вторая"), ("первая строка\nвторая строка",))

    def test_clear_and_reuse(self) -> None:
        history = ClipboardHistory(limit=2)
        history.add("а")
        history.add("б")
        history.clear()
        self.assertEqual(len(history), 0)
        self.assertEqual(history.entries, ())
        self.assertTrue(history.add("в"))
        history.add("в")  # после очистки тот же текст снова сохраняется
        self.assertEqual(history.entries, ("в",))

    def test_invalid_limits_raise(self) -> None:
        for limit in (0, -1, True):
            with self.assertRaises(ValueError):
                ClipboardHistory(limit=limit)
        for length in (0, -5, True):
            with self.assertRaises(ValueError):
                ClipboardHistory(max_entry_length=length)


class ClipboardQueryTests(unittest.TestCase):
    def test_list_aliases_and_case(self) -> None:
        for query in ("cb", "CB", " cb ", "clip", "CLIP", "буфер", "БУФЕР", "Буфер"):
            self.assertEqual(parse_clipboard_query(query), ClipboardRequest("list"), query)

    def test_filter_argument_is_preserved(self) -> None:
        self.assertEqual(parse_clipboard_query("cb привет"), ClipboardRequest("filter", "привет"))
        self.assertEqual(parse_clipboard_query("  clip   Два Слова "), ClipboardRequest("filter", "Два Слова"))
        self.assertEqual(parse_clipboard_query("буфер письмо"), ClipboardRequest("filter", "письмо"))
        self.assertEqual(parse_clipboard_query("cb clear me"), ClipboardRequest("filter", "clear me"))

    def test_clear_word_is_case_insensitive(self) -> None:
        for query in ("cb clear", "CB CLEAR", "clip Clear", "буфер clear", "cb   clear   "):
            self.assertEqual(parse_clipboard_query(query), ClipboardRequest("clear"), query)

    def test_non_command_queries_return_none(self) -> None:
        for query in ("", "   ", "c", "cl", "cli", "clipb", "cbx", "cb-1", "буфе", "буферок", "clear", "кб"):
            self.assertIsNone(parse_clipboard_query(query), query)


class ClipboardProviderTests(unittest.TestCase):
    def _make(self, *, limit: int = 10, entries: tuple[str, ...] = ()):
        history = ClipboardHistory(limit=limit)
        for text in entries:
            history.add(text)
        copied: list[str] = []
        provider = ClipboardProvider(history, ClipboardActions(copy_text=copied.append))
        return provider, history, copied

    def test_only_full_command_is_recognized(self) -> None:
        provider, _, _ = self._make(entries=("текст",))
        for query in ("c", "cl", "cli", "clipb", "cbx", "cb-", "буфе", "буферок"):
            self.assertEqual(list(provider.search(query)), [], query)

    def test_list_is_newest_first_with_previews_and_copy_command(self) -> None:
        long_text = "Начало строки\n" + "я" * 80
        provider, _, copied = self._make(entries=("первая заметка", "вторая заметка", long_text))
        service = SearchService(CommandRegistry(), providers=[provider])
        results = service.search("cb")
        clip = [result for result in results if result.kind is ResultKind.CLIPBOARD]
        self.assertEqual(
            [result.title for result in clip],
            [clipboard_preview(long_text), "вторая заметка", "первая заметка"],
        )
        self.assertNotIn("\n", clip[0].title)
        self.assertEqual(len(clip[0].title), 61)
        self.assertTrue(clip[0].title.endswith("…"))
        self.assertEqual(results[0].kind, ResultKind.CLIPBOARD)
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)
        for result in clip:
            self.assertEqual(result.kind, ResultKind.CLIPBOARD)
            self.assertEqual(result.status_message, f"Скопировано: {result.title}")
            self.assertIn("буфер", result.description.lower())

        clip[-1].command.execute(CommandContext(query=clip[-1].query))
        self.assertEqual(copied, ["первая заметка"])
        # Длинная запись копируется целиком (в пределах лимита хранения), а не превью.
        clip[0].command.execute(CommandContext(query=clip[0].query))
        self.assertEqual(copied[-1], long_text)

    def test_aliases_return_same_history(self) -> None:
        provider, _, _ = self._make(entries=("старое", "новое"))
        for query in ("cb", "clip", "буфер", "БУФЕР"):
            titles = [result.title for result in provider.search(query)]
            self.assertEqual(titles, ["новое", "старое"], query)

    def test_filter_is_case_insensitive_and_copies_full_text(self) -> None:
        long_match = "Отчёт за апрель: " + "подробности " * 12
        provider, _, copied = self._make(entries=("Список дел", "Отчёт за Март", long_match))
        service = SearchService(CommandRegistry(), providers=[provider])
        results = [r for r in service.search("cb ОТЧЁТ") if r.kind is ResultKind.CLIPBOARD]
        self.assertEqual([r.title for r in results], [clipboard_preview(long_match), "Отчёт за Март"])
        results[1].command.execute(CommandContext(query=results[1].query))
        self.assertEqual(copied, ["Отчёт за Март"])
        self.assertEqual(results[1].status_message, "Скопировано: Отчёт за Март")

        only_march = [r for r in service.search("cb МАРТ") if r.kind is ResultKind.CLIPBOARD]
        self.assertEqual([r.title for r in only_march], ["Отчёт за Март"])

    def test_filter_no_matches_returns_hint_without_copy(self) -> None:
        provider, _, copied = self._make(entries=("яблоко", "груша"))
        service = SearchService(CommandRegistry(), providers=[provider])
        results = [r for r in service.search("cb слива") if r.kind is ResultKind.CLIPBOARD]
        self.assertEqual(len(results), 1)
        self.assertIn("Ничего не найдено", results[0].title)
        self.assertIn("слива", results[0].title)
        self.assertEqual(results[0].status_message, "Совпадений в истории буфера нет")
        results[0].command.execute(CommandContext(query=results[0].query))
        self.assertEqual(copied, [])

    def test_empty_history_shows_hint_for_list_and_filter(self) -> None:
        provider, _, copied = self._make()
        service = SearchService(CommandRegistry(), providers=[provider])
        for query in ("cb", "clip", "буфер", "cb что-то"):
            results = service.search(query)
            self.assertEqual(results[0].kind, ResultKind.CLIPBOARD)
            self.assertEqual(results[0].title, "История буфера пуста")
            self.assertIn("Скопируйте текст", results[0].description)
            results[0].command.execute(CommandContext(query=results[0].query))
        self.assertEqual(copied, [])

    def test_clear_command_empties_history_only(self) -> None:
        provider, history, copied = self._make(entries=("один", "два"))
        service = SearchService(CommandRegistry(), providers=[provider])
        results = service.search("cb clear")
        self.assertEqual(results[0].kind, ResultKind.CLIPBOARD)
        self.assertEqual(results[0].title, "Очистить историю буфера")
        self.assertEqual(results[0].status_message, "История буфера очищена")

        results[0].command.execute(CommandContext(query=results[0].query))
        self.assertEqual(len(history), 0)
        self.assertEqual(history.entries, ())
        self.assertEqual(copied, [])
        self.assertEqual(service.search("cb")[0].title, "История буфера пуста")

        again = service.search("cb clear")[0]
        self.assertEqual(again.status_message, "История буфера уже пуста")
        again.command.execute(CommandContext(query=again.query))
        self.assertEqual(len(history), 0)

    def test_limit_is_respected_in_results(self) -> None:
        provider, _, _ = self._make(limit=2, entries=("старое", "среднее", "новое"))
        titles = [result.title for result in provider.search("cb")]
        self.assertEqual(titles, ["новое", "среднее"])

    def test_cb_result_ranks_above_exact_program_and_short_prefixes_do_not_trigger_it(self) -> None:
        provider, _, _ = self._make(entries=("буферная запись",))
        registry = CommandRegistry()
        registry.register(Command(name="cb", aliases=(), description="Программа с именем cb", handler=_noop))
        service = SearchService(registry, providers=[provider])

        results = service.search("cb")
        self.assertEqual(results[0].kind, ResultKind.CLIPBOARD)
        self.assertEqual(results[0].title, "буферная запись")
        program = next(result for result in results if result.title == "cb")
        self.assertEqual(program.kind, ResultKind.PROGRAM)
        self.assertTrue(program.exact)
        self.assertLess(
            [r.title for r in results].index("буферная запись"),
            [r.title for r in results].index("cb"),
        )

        for prefix in ("c", "cl"):
            kinds = [result.kind for result in service.search(prefix)]
            self.assertNotIn(ResultKind.CLIPBOARD, kinds, prefix)

    def test_result_kind_priority_order(self) -> None:
        command = Command(name="x", aliases=(), description="", handler=_noop)

        def make(title: str, kind: ResultKind, *, exact: bool = False, score: float = 0.0):
            return SearchResult(title, "", kind, score, exact, command, "q")

        results = sort_results(
            [
                make("google", ResultKind.GOOGLE),
                make("url", ResultKind.URL, score=5),
                make("file", ResultKind.FILE, score=10),
                make("program", ResultKind.PROGRAM, score=100),
                make("exact-program", ResultKind.PROGRAM, exact=True, score=500),
                make("clipboard", ResultKind.CLIPBOARD, score=800),
                make("timer", ResultKind.TIMER, score=900),
                make("system", ResultKind.SYSTEM, score=1000),
                make("calc", ResultKind.CALCULATOR, score=100),
            ]
        )
        self.assertEqual(
            [result.title for result in results],
            ["calc", "system", "timer", "clipboard", "exact-program", "program", "file", "url", "google"],
        )


class ClipboardWatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["kbdlauncher-tests"])

    def _make(self, *, limit: int = 10):
        clipboard = FakeClipboard()
        history = ClipboardHistory(limit=limit)
        watcher = ClipboardWatcher(clipboard, history)
        self.addCleanup(watcher.stop)
        return clipboard, history, watcher

    def test_subscribes_to_data_changed_and_records_text(self) -> None:
        clipboard, history, watcher = self._make()
        self.assertTrue(watcher.is_listening)
        clipboard.setText("скопировано в другом приложении")
        self.assertEqual(history.entries, ("скопировано в другом приложении",))
        clipboard.setText("второй текст")
        self.assertEqual(history.entries, ("второй текст", "скопировано в другом приложении"))

    def test_repeated_copy_is_not_duplicated(self) -> None:
        clipboard, history, _ = self._make()
        clipboard.setText("а")
        clipboard.setText("б")
        clipboard.setText("а")
        self.assertEqual(history.entries, ("а", "б"))
        clipboard.setText("а")
        self.assertEqual(history.entries, ("а", "б"))

    def test_empty_whitespace_and_non_text_are_ignored(self) -> None:
        clipboard, history, _ = self._make()
        clipboard.setText("живой текст")
        clipboard.setText("")
        clipboard.setText("   \n\t  ")

        # Без text/plain (QMimeData.hasText() == False).
        binary = QMimeData()
        binary.setData("application/octet-stream", b"\x00\x01")
        self.assertFalse(binary.hasText())
        clipboard.set_mime(binary)

        clipboard.set_mime(None)
        self.assertEqual(history.entries, ("живой текст",))

    def test_text_with_linebreaks_is_kept_as_is_but_preview_is_single_line(self) -> None:
        clipboard, history, _ = self._make()
        clipboard.setText("  строка один\nстрока два  ")
        self.assertEqual(history.entries, ("  строка один\nстрока два  ",))
        preview = clipboard_preview(history.entries[0])
        self.assertEqual(preview, "  строка один строка два  ")

    def test_limit_and_long_entry_truncation(self) -> None:
        clipboard, history, _ = self._make(limit=2)
        long_text = "ж" * 12_345
        clipboard.setText("первый")
        clipboard.setText(long_text)
        clipboard.setText("третий")
        self.assertEqual(len(history), 2)
        self.assertEqual(history.entries, ("третий", "ж" * 10_000))

    def test_stop_disconnects_and_is_idempotent(self) -> None:
        clipboard, history, watcher = self._make()
        clipboard.setText("до остановки")
        watcher.stop()
        self.assertFalse(watcher.is_listening)
        watcher.stop()
        clipboard.setText("после остановки")
        self.assertEqual(history.entries, ("до остановки",))

    def test_none_clipboard_does_not_crash(self) -> None:
        history = ClipboardHistory()
        watcher = ClipboardWatcher(None, history)
        self.assertFalse(watcher.is_listening)
        watcher._on_clipboard_changed()
        watcher.stop()
        self.assertEqual(len(history), 0)


class RealQClipboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["kbdlauncher-tests"])

    def test_offscreen_qclipboard_data_changed_updates_history(self) -> None:
        if QGuiApplication.platformName() != "offscreen":
            self.skipTest("интеграция с реальным QClipboard только на изолированном offscreen-плагине")
        clipboard = self.app.clipboard()
        history = ClipboardHistory(limit=3)
        watcher = ClipboardWatcher(clipboard, history)
        marker = "KbdLauncher offscreen clipboard test"
        try:
            clipboard.setText(marker)
            self.app.processEvents()
            self.assertEqual(history.entries, (marker,))
            clipboard.clear()
            self.app.processEvents()
            self.assertEqual(history.entries, (marker,))
        finally:
            watcher.stop()
            clipboard.clear()


class ClipboardFactoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["kbdlauncher-tests"])

    def test_stage2_uses_config_limit_and_shares_history_with_provider(self) -> None:
        # Как и Stage2FactoryTests: только фикстуры и временный файл кэша в tests/,
        # без tempfile.TemporaryDirectory и без запуска фонового индексатора.
        cache_path = TESTS_DIR / f"_tmp_clipboard_factory_{uuid.uuid4().hex}.json"
        self.addCleanup(cache_path.unlink, missing_ok=True)
        locations = IndexLocations(
            start_menu=(
                FIXTURES / "start_menu_user" / "Programs",
                FIXTURES / "start_menu_common" / "Programs",
            ),
            desktop=FIXTURES / "desktop",
            downloads=FIXTURES / "downloads",
            documents=FIXTURES / "documents",
            project_folder=FIXTURES / "project",
            home=FIXTURES / "project",
        )
        copied: list[str] = []
        services = create_stage2_services(
            AppConfig(project_folder=str(FIXTURES / "project"), clipboard_limit=3),
            TESTS_DIR,
            cache_path=cache_path,
            locations=locations,
            clipboard_actions=ClipboardActions(copy_text=copied.append),
        )
        self.addCleanup(services.index_manager.stop)
        self.assertEqual(services.clipboard_history.limit, 3)
        self.assertTrue(any(isinstance(p, ClipboardProvider) for p in services.providers))

        for text in ("один", "два", "три", "четыре"):
            services.clipboard_history.add(text)
        self.assertEqual(services.clipboard_history.entries, ("четыре", "три", "два"))

        service = SearchService(CommandRegistry(), list(services.providers))
        clip = [r for r in service.search("clip") if r.kind is ResultKind.CLIPBOARD]
        self.assertEqual([r.title for r in clip], ["четыре", "три", "два"])
        clip[-1].command.execute(CommandContext(query=clip[-1].query))
        self.assertEqual(copied, ["два"])


class ClipboardUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["kbdlauncher-tests"])

    def _make(self, *, limit: int = 10):
        history = ClipboardHistory(limit=limit)
        clipboard = FakeClipboard()
        config = AppConfig(
            hotkey="ctrl+alt+shift+f12",
            project_folder=".",
            clipboard_limit=limit,
        )
        provider = ClipboardProvider(history, ClipboardActions(copy_text=clipboard.setText))
        controller = KbdLauncherController(
            self.app,
            config,
            CommandRegistry(),
            providers=[provider],
            clipboard=clipboard,
            clipboard_history=history,
        )
        self.addCleanup(controller.shutdown)
        controller.start(show_on_start=True)
        self.app.processEvents()
        return controller, clipboard, history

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

    def _clipboard_results(self, controller) -> list[SearchResult]:
        return [r for r in self._results(controller) if r.kind is ResultKind.CLIPBOARD]

    def test_copied_text_appears_in_cb_list_newest_first(self) -> None:
        controller, clipboard, history = self._make()
        self.assertEqual(history.entries, ())  # при старте история пустая
        clipboard.setText("первая заметка")
        clipboard.setText("вторая заметка")
        self.assertEqual(history.entries, ("вторая заметка", "первая заметка"))

        self._type(controller, "cb")
        results = self._results(controller)
        self.assertEqual(results[0].kind, ResultKind.CLIPBOARD)
        self.assertEqual(
            [r.title for r in self._clipboard_results(controller)],
            ["вторая заметка", "первая заметка"],
        )
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)

    def test_aliases_show_history(self) -> None:
        controller, clipboard, _ = self._make()
        clipboard.setText("через алиас")
        for query in ("clip", "буфер"):
            self._type(controller, query)
            self.assertEqual([r.title for r in self._clipboard_results(controller)], ["через алиас"], query)

    def test_short_prefixes_do_not_show_clipboard_entries(self) -> None:
        controller, clipboard, _ = self._make()
        clipboard.setText("секретная запись")
        for query in ("c", "cl"):
            self._type(controller, query)
            kinds = [r.kind for r in self._results(controller)]
            self.assertNotIn(ResultKind.CLIPBOARD, kinds, query)
            self.assertNotIn("секретная запись", [r.title for r in self._results(controller)])

    def test_preview_in_palette_is_single_line_and_ellipsized(self) -> None:
        controller, clipboard, _ = self._make()
        text = "Первая строка\n" + "ж" * 90
        clipboard.setText(text)
        self._type(controller, "cb")
        item = self._results(controller)[0]
        self.assertEqual(item.kind, ResultKind.CLIPBOARD)
        self.assertEqual(item.title, clipboard_preview(text))
        self.assertEqual(len(item.title), 61)
        self.assertTrue(item.title.startswith("Первая строка "))
        self.assertTrue(item.title.endswith("…"))
        self.assertNotIn("\n", item.title)

    def test_enter_on_entry_copies_full_text_shows_status_and_moves_to_top(self) -> None:
        controller, clipboard, history = self._make()
        clipboard.setText("старый текст")
        clipboard.setText("средний текст")
        clipboard.setText("новый текст")
        self._type(controller, "cb")
        palette = controller.palette
        self.assertEqual(
            [r.title for r in self._clipboard_results(controller)],
            ["новый текст", "средний текст", "старый текст"],
        )
        palette.results.setCurrentRow(2)
        self._enter(controller)

        self.assertEqual(clipboard.copies[-1], "старый текст")
        self.assertEqual(history.entries, ("старый текст", "новый текст", "средний текст"))
        self.assertEqual(len(history), 3)
        status = palette._status
        self.assertTrue(status.isVisible())
        self.assertEqual(status.text(), "Скопировано: старый текст")
        # Палитра не скрывается мгновенно: статус успевает показаться.
        self.assertTrue(palette.isVisible())

        QTest.qWait(1000)
        self.app.processEvents()
        self.assertFalse(palette.isVisible())

    def test_filter_in_palette_and_copy(self) -> None:
        controller, clipboard, history = self._make()
        clipboard.setText("Alpha note")
        clipboard.setText("Beta note")
        clipboard.setText("ALPHABET soup")
        self._type(controller, "cb NOTE")
        clip = self._clipboard_results(controller)
        self.assertEqual([r.title for r in clip], ["Beta note", "Alpha note"])

        self._enter(controller)
        self.assertEqual(clipboard.copies[-1], "Beta note")
        self.assertEqual(controller.palette._status.text(), "Скопировано: Beta note")
        self.assertEqual(history.entries[0], "Beta note")
        self.assertTrue(controller.palette.isVisible())

    def test_filter_without_matches_shows_hint(self) -> None:
        controller, clipboard, _ = self._make()
        clipboard.setText("яблоко")
        copies_before = len(clipboard.copies)
        self._type(controller, "cb груша")
        clip = self._clipboard_results(controller)
        self.assertEqual(len(clip), 1)
        self.assertIn("Ничего не найдено", clip[0].title)
        self.assertIn("груша", clip[0].title)
        self._enter(controller)
        self.assertEqual(len(clipboard.copies), copies_before)
        self.assertTrue(controller.palette.isVisible())

    def test_cb_clear_empties_history_and_does_not_touch_clipboard(self) -> None:
        controller, clipboard, history = self._make()
        clipboard.setText("один")
        clipboard.setText("два")
        self._type(controller, "cb clear")
        first = self._results(controller)[0]
        self.assertEqual(first.kind, ResultKind.CLIPBOARD)
        self.assertEqual(first.title, "Очистить историю буфера")
        self._enter(controller)

        self.assertEqual(len(history), 0)
        self.assertEqual(history.entries, ())
        self.assertEqual(controller.palette._status.text(), "История буфера очищена")
        self.assertTrue(controller.palette.isVisible())
        # Очищена только история в памяти; текущее содержимое буфера осталось.
        self.assertEqual(clipboard.text(), "два")

        self._type(controller, "cb")
        clip = self._clipboard_results(controller)
        self.assertEqual(len(clip), 1)
        self.assertEqual(clip[0].title, "История буфера пуста")
        self.assertTrue(controller.palette.isVisible())

        # Очистка не запоминает "последний текст": повторное копирование того же
        # "два" снова добавляет запись (нет отдельного last_seen, пережившего clear).
        clipboard.setText("два")
        self.assertEqual(history.entries, ("два",))
        # Меняем текст запроса, чтобы палитра переспросила провайдер заново.
        self._type(controller, "clip")
        self.assertEqual([r.title for r in self._clipboard_results(controller)], ["два"])

    def test_limit_from_constructor_history(self) -> None:
        controller, clipboard, history = self._make(limit=2)
        clipboard.setText("первый")
        clipboard.setText("второй")
        clipboard.setText("третий")
        self._type(controller, "cb")
        self.assertEqual(
            [r.title for r in self._clipboard_results(controller)],
            ["третий", "второй"],
        )
        self.assertEqual(history.limit, 2)

    def test_shutdown_unsubscribes_from_clipboard(self) -> None:
        controller, clipboard, history = self._make()
        clipboard.setText("до выхода")
        controller.shutdown()
        clipboard.setText("после выхода")
        self.assertEqual(history.entries, ("до выхода",))

    def test_controller_uses_config_limit_when_history_not_injected(self) -> None:
        clipboard = FakeClipboard()
        controller = KbdLauncherController(
            self.app,
            AppConfig(hotkey="ctrl+alt+shift+f12", project_folder=".", clipboard_limit=4),
            CommandRegistry(),
            providers=[],
            clipboard=clipboard,
        )
        self.addCleanup(controller.shutdown)
        self.assertEqual(controller.clipboard_history.limit, 4)
        for index in range(6):
            clipboard.setText(f"текст {index}")
        self.assertEqual(len(controller.clipboard_history), 4)
        self.assertEqual(controller.clipboard_history.entries[0], "текст 5")


if __name__ == "__main__":
    unittest.main()
