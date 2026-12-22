from __future__ import annotations

import io
import json
import os
import subprocess
import unittest
import uuid
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from app.system_actions import SystemActions, terminal_command
from config import AppConfig, ConfigError, load_config, save_config
from core.commands import CommandContext, CommandRegistry
from core.index import (
    INDEX_CACHE_VERSION,
    IndexItemKind,
    IndexSnapshot,
    IndexedItem,
    default_index_cache_path,
    load_index_cache,
    save_index_cache,
)
from core.index_search import (
    IndexSearchProvider,
    QuickFolderProvider,
    TerminalProvider,
    parse_terminal_query,
)
from core.indexer import (
    IndexLocations,
    available_quick_folders,
    build_index,
    discover_locations,
    resolve_project_folder,
)
from core.search import ResultKind, SearchService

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

    def open_path(self, path: str | Path) -> None:
        self.opened.append(Path(path))

    def reveal_file(self, path: str | Path) -> None:
        self.revealed.append(Path(path))

    def open_terminal(self, directory: str | Path, shell: str = "cmd") -> None:
        self.terminals.append((Path(directory), shell))


def _new_cache_path() -> Path:
    return TESTS_DIR / f"_tmp_index_{uuid.uuid4().hex}.json"


class IndexCacheTests(unittest.TestCase):
    def _make_path(self) -> Path:
        path = _new_cache_path()
        self.addCleanup(path.unlink, missing_ok=True)
        self.addCleanup(path.with_name(f".{path.name}.tmp").unlink, missing_ok=True)
        return path

    def test_snapshot_roundtrip_through_json_cache(self) -> None:
        snapshot = IndexSnapshot(
            items=(
                IndexedItem("App", r"C:\Menu\App.lnk", IndexItemKind.PROGRAM, r"C:\Menu\App.lnk", "start_menu"),
                IndexedItem("Notes.md", r"C:\Docs\Notes.md", IndexItemKind.FILE, r"C:\Docs\Notes.md", "documents"),
                IndexedItem("Projects", r"C:\Docs\Projects", IndexItemKind.FOLDER, r"C:\Docs\Projects", "documents"),
            ),
            updated_at="2026-12-21T18:00:00+00:00",
        )
        path = self._make_path()

        save_index_cache(snapshot, path)

        self.assertEqual(load_index_cache(path), snapshot)
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(raw["version"], INDEX_CACHE_VERSION)
        self.assertEqual(raw["items"][0]["kind"], "program")
        self.assertEqual(set(raw["items"][0]), {"name", "path", "kind", "icon", "source"})

    def test_missing_and_corrupt_cache_is_ignored(self) -> None:
        path = self._make_path()
        self.assertIsNone(load_index_cache(path))

        path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(load_index_cache(path))

        path.write_text(json.dumps({"version": 999, "items": []}), encoding="utf-8")
        self.assertIsNone(load_index_cache(path))

    def test_bad_item_is_skipped_without_losing_valid_items(self) -> None:
        path = self._make_path()
        path.write_text(
            json.dumps(
                {
                    "version": INDEX_CACHE_VERSION,
                    "items": [
                        {"name": "Good", "path": r"C:\Good.txt", "kind": "file"},
                        {"name": "", "path": r"C:\Bad.txt", "kind": "file"},
                        {"name": "Wrong", "path": r"C:\Wrong.txt", "kind": "unknown"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        snapshot = load_index_cache(path)
        self.assertIsNotNone(snapshot)
        self.assertEqual([item.name for item in snapshot.items], ["Good"])

    def test_default_cache_path_is_in_local_appdata(self) -> None:
        with patch.dict(os.environ, {"LOCALAPPDATA": str(FIXTURES)}):
            expected = FIXTURES / "KbdLauncher" / "index_cache.json"
            self.assertEqual(default_index_cache_path(), expected)


class TerminalShellConfigTests(unittest.TestCase):
    def _make_path(self) -> Path:
        path = TESTS_DIR / f"_tmp_shell_{uuid.uuid4().hex}.json"
        self.addCleanup(path.unlink, missing_ok=True)
        self.addCleanup(path.with_name(f".{path.name}.tmp").unlink, missing_ok=True)
        return path

    def test_optional_terminal_shell_is_read_and_saved(self) -> None:
        path = self._make_path()
        self.assertNotIn("terminal_shell", AppConfig().to_dict())

        save_config(AppConfig(terminal_shell="powershell"), path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(raw["terminal_shell"], "powershell")
        self.assertEqual(load_config(path).terminal_shell, "powershell")

    def test_invalid_terminal_shell_is_rejected(self) -> None:
        path = self._make_path()
        path.write_text(json.dumps({"terminal_shell": "bash"}), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(path)


class IndexerTests(unittest.TestCase):
    def test_start_menu_and_top_level_folders_are_indexed(self) -> None:
        snapshot = build_index(fixture_locations())
        by_name = {item.name: item for item in snapshot.items}
        self.assertEqual(
            set(by_name),
            {
                "Test Editor",
                "Deep Tool",
                "Common App",
                "Report.txt",
                "Projects",
                "archive.zip",
                "Notes.md",
                "Subfolder",
                "README.md",
                "src",
            },
        )
        self.assertEqual(by_name["Test Editor"].kind, IndexItemKind.PROGRAM)
        self.assertEqual(by_name["Deep Tool"].kind, IndexItemKind.PROGRAM)
        self.assertEqual(by_name["Common App"].kind, IndexItemKind.PROGRAM)
        self.assertEqual(by_name["Report.txt"].kind, IndexItemKind.FILE)
        self.assertEqual(by_name["Projects"].kind, IndexItemKind.FOLDER)
        self.assertEqual(by_name["Report.txt"].source, "desktop")
        self.assertEqual(by_name["archive.zip"].source, "downloads")
        self.assertEqual(by_name["Notes.md"].source, "documents")
        self.assertEqual(by_name["README.md"].source, "project_folder")
        self.assertNotIn("keep.txt", by_name)
        self.assertNotIn("nested.md", by_name)
        self.assertNotIn("main.py", by_name)
        self.assertNotIn("desktop.ini", by_name)

        for item in snapshot.items:
            self.assertTrue(Path(item.path).is_absolute())
            self.assertTrue(Path(item.path).exists(), item.path)
            self.assertEqual(item.icon, item.path)
        self.assertTrue(snapshot.updated_at)

    def test_duplicate_roots_do_not_duplicate_items(self) -> None:
        base = fixture_locations()
        locations = IndexLocations(
            desktop=base.desktop,
            downloads=base.desktop,
            documents=None,
            project_folder=base.desktop,
            home=base.home,
        )
        snapshot = build_index(locations)
        self.assertEqual(sorted(item.name for item in snapshot.items), ["Projects", "Report.txt"])

    def test_missing_roots_are_tolerated(self) -> None:
        missing = FIXTURES / "does-not-exist"
        snapshot = build_index(IndexLocations(start_menu=(missing,), desktop=missing, home=FIXTURES))
        self.assertEqual(snapshot.items, ())

    def test_quick_folder_aliases_depend_on_project_folder(self) -> None:
        folders = available_quick_folders(fixture_locations())
        self.assertEqual([(f.alias, f.name) for f in folders], [
            ("dl", "Downloads"),
            ("docs", "Documents"),
            ("desk", "Desktop"),
            ("proj", "Папка проекта"),
        ])
        self.assertEqual(folders[0].path, FIXTURES / "downloads")

        without_project = available_quick_folders(fixture_locations(with_project=False))
        self.assertEqual([f.alias for f in without_project], ["dl", "docs", "desk"])

    def test_relative_project_folder_is_resolved_from_config_dir(self) -> None:
        self.assertEqual(
            resolve_project_folder("fixtures/stage2/project", base_dir=TESTS_DIR),
            (FIXTURES / "project").resolve(),
        )
        self.assertIsNone(resolve_project_folder("   ", base_dir=TESTS_DIR))

    def test_discover_locations_accepts_project_folder_and_home(self) -> None:
        locations = discover_locations("fixtures/stage2/project", base_dir=TESTS_DIR)
        self.assertEqual(locations.project_folder, (FIXTURES / "project").resolve())
        self.assertEqual(locations.home, Path.home())
        self.assertIsInstance(locations.start_menu, tuple)


class IndexSearchProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.locations = fixture_locations()
        self.actions = FakeActions()
        self.provider = IndexSearchProvider(self.actions, build_index(self.locations))
        self.service = SearchService(CommandRegistry(), [self.provider])

    def _ctx(self, result) -> CommandContext:
        return CommandContext(query=result.query, config=AppConfig())

    def test_program_exact_match_is_launched_and_google_is_last(self) -> None:
        results = self.service.search("Test Editor")
        self.assertEqual(results[0].title, "Test Editor")
        self.assertEqual(results[0].kind, ResultKind.PROGRAM)
        self.assertTrue(results[0].exact)
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)

        results[0].command.execute(self._ctx(results[0]))
        self.assertEqual(
            self.actions.opened,
            [FIXTURES / "start_menu_user" / "Programs" / "Test Editor.lnk"],
        )

    def test_file_enter_opens_and_alternate_reveals_in_explorer(self) -> None:
        results = self.service.search("Report.txt")
        file_result = next(result for result in results if result.title == "Report.txt")
        self.assertEqual(file_result.kind, ResultKind.FILE)
        self.assertTrue(file_result.exact)
        self.assertIsNotNone(file_result.alternate_command)
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)

        file_result.command.execute(self._ctx(file_result))
        file_result.alternate_command.execute(self._ctx(file_result))
        expected = FIXTURES / "desktop" / "Report.txt"
        self.assertEqual(self.actions.opened, [expected])
        self.assertEqual(self.actions.revealed, [expected])

    def test_folder_opens_without_reveal_alternate(self) -> None:
        results = self.service.search("Projects")
        folder_result = next(result for result in results if result.title == "Projects")
        self.assertEqual(folder_result.kind, ResultKind.FILE)
        self.assertIsNone(folder_result.alternate_command)
        folder_result.command.execute(self._ctx(folder_result))
        self.assertEqual(self.actions.opened, [FIXTURES / "desktop" / "Projects"])

    def test_program_priority_beats_higher_scoring_file_when_not_exact(self) -> None:
        program = IndexedItem(
            "alpha-launcher",
            str(FIXTURES / "start_menu_user" / "Programs" / "Test Editor.lnk"),
            IndexItemKind.PROGRAM,
        )
        file_item = IndexedItem(
            "alpha.txt",
            str(FIXTURES / "desktop" / "Report.txt"),
            IndexItemKind.FILE,
        )
        provider = IndexSearchProvider(FakeActions(), IndexSnapshot((file_item, program)))
        service = SearchService(CommandRegistry(), [provider])
        results = service.search("alpha")
        self.assertEqual([r.title for r in results[:-1]], ["alpha-launcher", "alpha.txt"])
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)

    def test_exact_file_name_precedes_non_exact_program(self) -> None:
        file_item = IndexedItem(
            "Report.txt",
            str(FIXTURES / "desktop" / "Report.txt"),
            IndexItemKind.FILE,
        )
        program = IndexedItem(
            "Report.txt Editor",
            str(FIXTURES / "start_menu_user" / "Programs" / "Test Editor.lnk"),
            IndexItemKind.PROGRAM,
        )
        provider = IndexSearchProvider(FakeActions(), IndexSnapshot((program, file_item)))
        results = SearchService(CommandRegistry(), [provider]).search("Report.txt")
        self.assertEqual(results[0].title, "Report.txt")
        self.assertTrue(results[0].exact)
        self.assertEqual(results[1].title, "Report.txt Editor")
        self.assertFalse(results[1].exact)

    def test_set_snapshot_changes_search_results(self) -> None:
        new_item = IndexedItem("New App", r"C:\Menu\New App.lnk", IndexItemKind.PROGRAM)
        self.provider.set_snapshot(IndexSnapshot((new_item,)))
        self.assertEqual(self.service.search("New App")[0].title, "New App")
        self.assertNotIn("Test Editor", [r.title for r in self.service.search("Test Editor")])

    def test_unknown_query_has_only_google_fallback(self) -> None:
        results = self.service.search("zzzz-not-found-query")
        self.assertEqual([r.kind for r in results], [ResultKind.GOOGLE])


class QuickFolderProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.locations = fixture_locations()
        self.actions = FakeActions()
        self.provider = QuickFolderProvider(self.actions, available_quick_folders(self.locations))
        self.service = SearchService(CommandRegistry(), [self.provider])

    def test_each_alias_opens_its_folder(self) -> None:
        expected = {
            "dl": FIXTURES / "downloads",
            "docs": FIXTURES / "documents",
            "desk": FIXTURES / "desktop",
            "proj": FIXTURES / "project",
        }
        for alias, folder in expected.items():
            with self.subTest(alias=alias):
                results = self.service.search(alias)
                self.assertEqual(results[0].kind, ResultKind.FILE)
                self.assertTrue(results[0].exact)
                results[0].command.execute(CommandContext(query=alias, config=AppConfig()))
                self.assertEqual(self.actions.opened[-1], folder)

    def test_folder_name_also_matches_alias_result(self) -> None:
        result = self.service.search("Downloads")[0]
        self.assertEqual(result.title, "Downloads")
        self.assertTrue(result.exact)

    def test_proj_alias_is_inactive_without_project_folder(self) -> None:
        locations = fixture_locations(with_project=False)
        provider = QuickFolderProvider(self.actions, available_quick_folders(locations))
        results = SearchService(CommandRegistry(), [provider]).search("proj")
        self.assertEqual([r.kind for r in results], [ResultKind.GOOGLE])


class TerminalProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.locations = fixture_locations()
        self.actions = FakeActions()
        self.provider = TerminalProvider(self.actions, self.locations, shell="cmd")
        self.service = SearchService(CommandRegistry(), [self.provider])

    def _run(self, query: str):
        results = self.service.search(query)
        self.assertEqual(results[0].kind, ResultKind.PROGRAM)
        results[0].command.execute(CommandContext(query=query, config=AppConfig()))
        return results

    def test_parse_terminal_query_forms(self) -> None:
        self.assertEqual(parse_terminal_query(r"term C:\Windows"), r"C:\Windows")
        self.assertEqual(parse_terminal_query(r"> C:\Windows"), r"C:\Windows")
        self.assertEqual(parse_terminal_query("term"), "")
        self.assertEqual(parse_terminal_query(">"), "")
        self.assertEqual(parse_terminal_query("  TERM  C:\\Temp  "), "C:\\Temp")
        self.assertIsNone(parse_terminal_query("terminal"))
        self.assertIsNone(parse_terminal_query("терминал"))
        self.assertIsNone(parse_terminal_query("ordinary query"))

    def test_term_with_explicit_folder_runs_cmd_there(self) -> None:
        project = (FIXTURES / "project").resolve()
        results = self._run(f"term {project}")
        self.assertIn("Терминал", results[0].title)
        self.assertEqual(self.actions.terminals, [(project, "cmd")])
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)

    @unittest.skipUnless(Path("C:/Windows").is_dir(), "Нужен системный каталог Windows")
    def test_acceptance_term_windows_uses_that_working_directory(self) -> None:
        self._run(r"term C:\Windows")
        self.assertEqual(self.actions.terminals, [(Path("C:/Windows").resolve(), "cmd")])

    def test_gt_syntax_accepts_quoted_path(self) -> None:
        project = (FIXTURES / "project").resolve()
        self._run(f'> "{project}"')
        self.assertEqual(self.actions.terminals, [(project, "cmd")])

    def test_term_without_path_uses_project_folder(self) -> None:
        self._run("term")
        self.assertEqual(self.actions.terminals, [((FIXTURES / "project").resolve(), "cmd")])

    def test_term_without_path_and_project_uses_home(self) -> None:
        locations = fixture_locations(with_project=False)
        actions = FakeActions()
        provider = TerminalProvider(actions, locations)
        service = SearchService(CommandRegistry(), [provider])
        service.search("term")[0].command.execute(CommandContext())
        self.assertEqual(actions.terminals, [((FIXTURES / "project").resolve(), "cmd")])

    def test_powershell_shell_from_config_is_passed_to_action(self) -> None:
        provider = TerminalProvider(self.actions, self.locations, shell="powershell")
        service = SearchService(CommandRegistry(), [provider])
        service.search("term")[0].command.execute(CommandContext())
        self.assertEqual(self.actions.terminals, [((FIXTURES / "project").resolve(), "powershell")])

    def test_invalid_folder_shows_error_and_does_not_call_action(self) -> None:
        missing = FIXTURES / "missing-folder"
        results = self.service.search(f"term {missing}")
        self.assertIn("не найдена", results[0].title)
        err = io.StringIO()
        with redirect_stderr(err):
            results[0].command.execute(CommandContext())
        self.assertIn(str(missing), err.getvalue())
        self.assertEqual(self.actions.terminals, [])

    def test_plain_terminal_word_does_not_trigger_provider(self) -> None:
        self.assertEqual([r.kind for r in self.service.search("терминал")], [ResultKind.GOOGLE])


class SystemActionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.actions = SystemActions()
        self.file = FIXTURES / "desktop" / "Report.txt"

    def test_open_path_uses_os_startfile(self) -> None:
        with patch("app.system_actions.os.startfile") as startfile:
            self.actions.open_path(self.file)
        startfile.assert_called_once_with(str(self.file))

    def test_reveal_file_uses_explorer_select_argument(self) -> None:
        with patch("app.system_actions.subprocess.Popen") as popen:
            self.actions.reveal_file(self.file)
        popen.assert_called_once_with(["explorer", f"/select,{self.file}"])

    def test_open_terminal_sets_cwd_and_new_console(self) -> None:
        project = FIXTURES / "project"
        with patch("app.system_actions.subprocess.Popen") as popen:
            self.actions.open_terminal(project, "cmd")
        args, kwargs = popen.call_args
        self.assertEqual(args[0], terminal_command("cmd"))
        self.assertEqual(Path(kwargs["cwd"]), project)
        self.assertEqual(kwargs["creationflags"], getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

        with patch("app.system_actions.subprocess.Popen") as popen:
            self.actions.open_terminal(project, "powershell")
        args, kwargs = popen.call_args
        self.assertIn("-NoExit", args[0])
        self.assertIn("powershell", args[0][0].lower())
        self.assertEqual(Path(kwargs["cwd"]), project)

    def test_open_terminal_checks_directory_before_popen(self) -> None:
        with patch("app.system_actions.subprocess.Popen") as popen:
            with self.assertRaises(FileNotFoundError):
                self.actions.open_terminal(FIXTURES / "missing-folder")
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
