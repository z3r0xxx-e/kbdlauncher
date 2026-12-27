from __future__ import annotations

import io
import os
import threading
import time
import unittest
import uuid
from pathlib import Path

# Как и старые UI-тесты, работаем без реального рабочего стола.

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtCore import QObject, Qt, Slot
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from app.commands import build_default_registry
    from app.controller import KbdLauncherController
    from app.hotkey import GlobalHotkey
    from app.index_manager import IndexManager
    from app.stage2 import create_stage2_services
    from config import AppConfig
    from core.commands import CommandRegistry
    from core.index import IndexItemKind, IndexSnapshot, IndexedItem, load_index_cache, save_index_cache
    from core.index_search import IndexSearchProvider, QuickFolderProvider, TerminalProvider
    from core.indexer import IndexLocations, available_quick_folders, build_index
    from core.search import ResultKind, SearchService
    from ui.palette import PaletteWindow

    HAS_QT = True
except ImportError:
    HAS_QT = False

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES = TESTS_DIR / "fixtures" / "stage2"


def fixture_locations(*, with_project: bool = True) -> IndexLocations:
    return IndexLocations(
        start_menu=(
            FIXTURES / "start_menu_user" / "Programs",
            FIXTURES / "start_menu_common" / "Programs",
        ),
        desktop=FIXTURES / "desktop",
        downloads=FIXTURES / "downloads",
        documents=FIXTURES / "documents",
        project_folder=FIXTURES / "project" if with_project else None,
        home=FIXTURES / "project",
    )


class FakeActions:
    def __init__(self) -> None:
        self.opened: list[Path] = []
        self.revealed: list[Path] = []
        self.terminals: list[tuple[Path, str]] = []

    def open_path(self, path) -> None:
        self.opened.append(Path(path))

    def reveal_file(self, path) -> None:
        self.revealed.append(Path(path))

    def open_terminal(self, directory, shell: str = "cmd") -> None:
        self.terminals.append((Path(directory), shell))


class FakeKeyboard:
    def __init__(self) -> None:
        self.callback = None
        self.removed: list[object] = []

    def add_hotkey(self, hotkey: str, callback):
        self.callback = callback
        return 1

    def remove_hotkey(self, handle) -> None:
        self.removed.append(handle)


class _SnapshotReceiver(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.received: list[IndexSnapshot] = []

    @Slot(object)
    def on_updated(self, snapshot: object) -> None:
        self.received.append(snapshot)  # type: ignore[arg-type]


def _wait_until(predicate, timeout_ms: int = 4000) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000.0
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(10)
    return bool(predicate())


@unittest.skipUnless(HAS_QT, "Для UI-тестов установите PySide6")
class QtTestCase(unittest.TestCase):
    app: QApplication

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["kbdlauncher-stage2-tests"])


class IndexManagerTests(QtTestCase):
    def setUp(self) -> None:
        self.cache_path = TESTS_DIR / f"_tmp_index_ui_{uuid.uuid4().hex}.json"
        self.addCleanup(self.cache_path.unlink, missing_ok=True)
        self.addCleanup(
            self.cache_path.with_name(f".{self.cache_path.name}.tmp").unlink,
            missing_ok=True,
        )

    def test_cache_is_emitted_immediately_and_background_scan_runs_once(self) -> None:
        cached = IndexSnapshot(
            (IndexedItem("Cached App", r"C:\Menu\Cached.lnk", IndexItemKind.PROGRAM),),
            "2026-12-21T18:00:00+00:00",
        )
        fresh = IndexSnapshot(
            (IndexedItem("Fresh App", r"C:\Menu\Fresh.lnk", IndexItemKind.PROGRAM),),
            "2026-12-21T19:00:00+00:00",
        )
        save_index_cache(cached, self.cache_path)

        started = threading.Event()
        release = threading.Event()
        calls: list[int] = []

        def scanner(locations: IndexLocations) -> IndexSnapshot:
            calls.append(1)
            started.set()
            release.wait(5)
            return fresh

        manager = IndexManager(self.cache_path, IndexLocations(home=FIXTURES), scanner=scanner)
        receiver = _SnapshotReceiver()
        manager.updated.connect(receiver.on_updated)
        self.addCleanup(manager.stop)
        self.addCleanup(release.set)

        manager.start()
        # Кэш отдан синхронно, не дожидаясь фонового сканирования.
        self.assertEqual(receiver.received, [cached])
        self.assertTrue(started.wait(2))
        QTest.qWait(20)
        self.assertEqual(receiver.received, [cached])

        release.set()
        self.assertTrue(_wait_until(lambda: len(receiver.received) == 2))
        self.assertEqual(receiver.received, [cached, fresh])
        self.assertEqual(load_index_cache(self.cache_path), fresh)
        self.assertEqual(len(calls), 1)

        manager.start()  # повторный start не должен запускать второе сканирование
        QTest.qWait(30)
        self.assertEqual(len(calls), 1)

    def test_no_cache_waits_for_background_snapshot(self) -> None:
        fresh = IndexSnapshot(
            (IndexedItem("Only App", r"C:\Menu\Only.lnk", IndexItemKind.PROGRAM),)
        )
        manager = IndexManager(
            self.cache_path, IndexLocations(home=FIXTURES), scanner=lambda _locations: fresh
        )
        self.addCleanup(manager.stop)
        receiver = _SnapshotReceiver()
        manager.updated.connect(receiver.on_updated)
        manager.start()
        self.assertTrue(_wait_until(lambda: receiver.received == [fresh]))
        self.assertEqual(load_index_cache(self.cache_path), fresh)


class PaletteStage2Tests(QtTestCase):
    def setUp(self) -> None:
        self.actions = FakeActions()
        self.file_path = FIXTURES / "desktop" / "Report.txt"
        self.snapshot = IndexSnapshot(
            (
                IndexedItem(
                    "Report.txt",
                    str(self.file_path),
                    IndexItemKind.FILE,
                    str(self.file_path),
                    "desktop",
                ),
            )
        )
        self.provider = IndexSearchProvider(self.actions, self.snapshot)
        self.service = SearchService(CommandRegistry(), [self.provider])
        self.window = PaletteWindow(self.service, hotkey="ctrl+space")
        self.window._fade.setDuration(1)

    def tearDown(self) -> None:
        self.window.hide_palette()
        self.window.deleteLater()
        self.app.processEvents()

    def _prepare(self) -> None:
        self.window.show_palette()
        self.app.processEvents()
        self.window.input.setText("Report.txt")
        self.app.processEvents()
        self.assertEqual(self.window.results.currentRow(), 0)

    def test_ctrl_enter_emits_alternate_action_for_file(self) -> None:
        normal: list[object] = []
        alternate: list[object] = []
        self.window.result_activated.connect(normal.append)
        self.window.alternate_activated.connect(alternate.append)
        self._prepare()

        QTest.keyClick(
            self.window.input,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.ControlModifier,
        )
        self.app.processEvents()

        self.assertFalse(self.window.isVisible())
        self.assertEqual(normal, [])
        self.assertEqual(len(alternate), 1)
        self.assertEqual(alternate[0].title, "Report.txt")
        self.assertIsNotNone(alternate[0].alternate_command)
        self.assertEqual(self.window.input.text(), "")

    def test_plain_enter_still_emits_normal_action(self) -> None:
        normal: list[object] = []
        alternate: list[object] = []
        self.window.result_activated.connect(normal.append)
        self.window.alternate_activated.connect(alternate.append)
        self._prepare()

        QTest.keyClick(self.window.input, Qt.Key.Key_Return)
        self.app.processEvents()

        self.assertFalse(self.window.isVisible())
        self.assertEqual(len(normal), 1)
        self.assertEqual(alternate, [])

    def test_refresh_results_shows_new_index_snapshot(self) -> None:
        self.provider.set_snapshot(IndexSnapshot())
        self.window.show_palette()
        self.app.processEvents()
        self.window.input.setText("Report.txt")
        self.app.processEvents()
        self.assertEqual(self.window.results.count(), 1)
        self.assertEqual(self.window.results.item(0).data(Qt.ItemDataRole.UserRole).kind, ResultKind.GOOGLE)

        self.provider.set_snapshot(self.snapshot)
        self.window.refresh_results()
        self.app.processEvents()

        self.assertEqual(self.window.results.count(), 2)
        first = self.window.results.item(0).data(Qt.ItemDataRole.UserRole)
        self.assertEqual(first.title, "Report.txt")
        self.assertEqual(first.kind, ResultKind.FILE)

    def test_ctrl_enter_on_result_without_alternate_falls_back_to_enter(self) -> None:
        folder = IndexedItem(
            "Projects",
            str(FIXTURES / "desktop" / "Projects"),
            IndexItemKind.FOLDER,
        )
        self.provider.set_snapshot(IndexSnapshot((folder,)))
        emitted: list[object] = []
        self.window.result_activated.connect(emitted.append)
        self.window.show_palette()
        self.app.processEvents()
        self.window.input.setText("Projects")
        self.app.processEvents()

        QTest.keyClick(
            self.window.input,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.ControlModifier,
        )
        self.app.processEvents()
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0].title, "Projects")


class ControllerStage2Tests(QtTestCase):
    def setUp(self) -> None:
        self.locations = fixture_locations()
        self.config = AppConfig(project_folder=str(self.locations.project_folder))
        self.snapshot = build_index(self.locations)
        self.cache_path = TESTS_DIR / f"_tmp_index_ctrl_{uuid.uuid4().hex}.json"
        self.addCleanup(self.cache_path.unlink, missing_ok=True)
        self.addCleanup(
            self.cache_path.with_name(f".{self.cache_path.name}.tmp").unlink,
            missing_ok=True,
        )
        save_index_cache(self.snapshot, self.cache_path)

        self.actions = FakeActions()
        self.fake_keyboard = FakeKeyboard()
        self.manager = IndexManager(
            self.cache_path, self.locations, scanner=lambda _locations: self.snapshot
        )
        self.index_provider = IndexSearchProvider(self.actions)
        providers = (
            QuickFolderProvider(self.actions, available_quick_folders(self.locations)),
            TerminalProvider(self.actions, self.locations, shell=self.config.terminal_shell),
            self.index_provider,
        )
        self.controller = KbdLauncherController(
            self.app,
            self.config,
            build_default_registry(),
            hotkey=GlobalHotkey(backend=self.fake_keyboard),
            providers=providers,
            index_manager=self.manager,
            index_provider=self.index_provider,
        )
        self.addCleanup(self.controller.shutdown)
        self.addCleanup(self.controller.deleteLater)
        self.controller.start(show_on_start=False)
        # Кэш уже отдан в IndexSearchProvider; фоновый поток для этого теста не нужен.
        self.manager.stop()
        self.app.processEvents()

    def _submit(self, query: str, modifier=Qt.KeyboardModifier.NoModifier) -> None:
        self.fake_keyboard.callback()
        self.app.processEvents()
        self.assertTrue(self.controller.palette.isVisible())
        self.controller.palette.input.setText(query)
        self.app.processEvents()
        QTest.keyClick(self.controller.palette.input, Qt.Key.Key_Return, modifier)
        self.app.processEvents()
        self.assertFalse(self.controller.palette.isVisible())

    def test_enter_program_file_aliases_and_terminal(self) -> None:
        self._submit("Test Editor")
        self.assertEqual(
            self.actions.opened[-1],
            FIXTURES / "start_menu_user" / "Programs" / "Test Editor.lnk",
        )

        opened_before = len(self.actions.opened)
        self._submit("Report.txt", Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.actions.revealed[-1], FIXTURES / "desktop" / "Report.txt")
        self.assertEqual(len(self.actions.opened), opened_before)

        expected_aliases = {
            "dl": FIXTURES / "downloads",
            "docs": FIXTURES / "documents",
            "desk": FIXTURES / "desktop",
            "proj": FIXTURES / "project",
        }
        for alias, folder in expected_aliases.items():
            with self.subTest(alias=alias):
                self._submit(alias)
                self.assertEqual(self.actions.opened[-1], folder)

        project = (FIXTURES / "project").resolve()
        self._submit(f"term {project}")
        self.assertEqual(self.actions.terminals[-1], (project, "cmd"))

    def test_expected_program_result_is_first_before_enter(self) -> None:
        self.fake_keyboard.callback()
        self.app.processEvents()
        self.controller.palette.input.setText("Test Editor")
        self.app.processEvents()
        first = self.controller.palette.results.item(0).data(Qt.ItemDataRole.UserRole)
        self.assertEqual(first.title, "Test Editor")
        self.assertEqual(first.kind, ResultKind.PROGRAM)
        self.assertTrue(first.exact)


class Stage2FactoryTests(QtTestCase):
    def test_factory_assembles_three_providers_and_manager(self) -> None:
        cache_path = TESTS_DIR / f"_tmp_index_factory_{uuid.uuid4().hex}.json"
        self.addCleanup(cache_path.unlink, missing_ok=True)
        services = create_stage2_services(
            AppConfig(project_folder=str(FIXTURES / "project")),
            TESTS_DIR,
            cache_path=cache_path,
            actions=FakeActions(),
            locations=fixture_locations(),
        )
        self.addCleanup(services.index_manager.stop)
        self.assertEqual(services.index_manager.cache_path, cache_path)
        # Stage 3a добавил калькулятор и URL, Stage 3b — системные команды, таймер
        # и историю буфера обмена, Stage 3c — закрытие окон и автозапуск.
        self.assertEqual(len(services.providers), 10)
        self.assertIs(services.providers[-1], services.index_provider)


if __name__ == "__main__":
    unittest.main()
