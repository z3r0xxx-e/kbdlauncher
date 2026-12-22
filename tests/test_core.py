from __future__ import annotations

import io
import json
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path

from app.commands import build_default_registry
from config import AppConfig, ConfigError, load_config, load_or_create_config, save_config
from core.commands import Command, CommandContext, CommandRegistry
from core.matching import match_text, normalize
from core.search import ResultKind, SearchResult, SearchService, sort_results


def _dummy_handler(_context: CommandContext) -> None:
    pass


def _new_config_path() -> Path:
    """Уникальный файл рядом с тестами (без временных каталогов)."""

    return Path(__file__).resolve().parent / f"_tmp_config_{uuid.uuid4().hex}.json"


class ConfigTests(unittest.TestCase):
    def _make_config_path(self) -> Path:
        path = _new_config_path()
        self.addCleanup(path.unlink, missing_ok=True)
        self.addCleanup(path.with_name(f".{path.name}.tmp").unlink, missing_ok=True)
        return path

    def test_load_or_create_writes_all_defaults(self) -> None:
        path = self._make_config_path()

        config = load_or_create_config(path)

        self.assertEqual(config, AppConfig())
        self.assertTrue(path.is_file())
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            raw,
            {
                "hotkey": "ctrl+space",
                "theme": "dark",
                "folders_to_index": [],
                "project_folder": "",
                "clipboard_limit": 10,
            },
        )
        self.assertEqual(load_config(path), config)

    def test_partial_config_uses_defaults_for_missing_fields(self) -> None:
        path = self._make_config_path()
        path.write_text(
            json.dumps({"hotkey": " ctrl+alt+k ", "folders_to_index": ["C:/work"]}),
            encoding="utf-8",
        )

        config = load_config(path)

        self.assertEqual(config.hotkey, "ctrl+alt+k")
        self.assertEqual(config.folders_to_index, ["C:/work"])
        self.assertEqual(config.theme, "dark")
        self.assertEqual(config.project_folder, "")
        self.assertEqual(config.clipboard_limit, 10)

    def test_save_roundtrip(self) -> None:
        path = self._make_config_path()
        original = AppConfig(hotkey="ctrl+alt+l", folders_to_index=["D:/docs"])
        save_config(original, path)
        self.assertEqual(load_config(path), original)

    def test_invalid_configs_raise_clear_error(self) -> None:
        invalid_payloads = [
            "{broken json",
            "[]",
            json.dumps({"hotkey": "   "}),
            json.dumps({"theme": "light"}),
            json.dumps({"folders_to_index": "C:/work"}),
            json.dumps({"folders_to_index": [1]}),
            json.dumps({"project_folder": 42}),
            json.dumps({"clipboard_limit": 0}),
            json.dumps({"clipboard_limit": True}),
        ]
        path = self._make_config_path()
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                path.write_text(payload, encoding="utf-8")
                with self.assertRaises(ConfigError):
                    load_config(path)


class MatchingTests(unittest.TestCase):
    def test_normalize_is_case_and_yo_insensitive(self) -> None:
        self.assertEqual(normalize("  ЁЖ   Ёлка "), "еж елка")

    def test_exact_prefix_substring_and_fuzzy(self) -> None:
        exact = match_text("открыть проводник", "Открыть проводник")
        self.assertIsNotNone(exact)
        self.assertTrue(exact.exact)
        self.assertEqual(exact.score, 1000.0)

        prefix = match_text("откр", "Открыть проводник")
        self.assertIsNotNone(prefix)
        self.assertFalse(prefix.exact)
        self.assertGreaterEqual(prefix.score, 850.0)

        substring = match_text("провод", "Открыть проводник")
        self.assertIsNotNone(substring)
        self.assertFalse(substring.exact)
        self.assertGreaterEqual(substring.score, 600.0)

        fuzzy = match_text("откпр", "Открыть проводник")
        self.assertIsNotNone(fuzzy)
        self.assertFalse(fuzzy.exact)
        self.assertLess(fuzzy.score, 600.0)

    def test_no_match_and_empty_query(self) -> None:
        self.assertIsNone(match_text("zzz", "Открыть проводник"))
        self.assertIsNone(match_text("", "Открыть проводник"))
        self.assertIsNone(match_text("провод", "Открыть терминал"))


class CommandRegistryTests(unittest.TestCase):
    def test_default_registry_contains_three_stubs(self) -> None:
        registry = build_default_registry()
        self.assertEqual(len(registry), 3)
        self.assertEqual(
            [command.name for command in registry.all()],
            ["Открыть проводник", "Открыть терминал", "Поиск в Google"],
        )
        for command in registry.all():
            self.assertTrue(command.description)
            self.assertIsInstance(command.aliases, tuple)

    def test_command_match_supports_name_and_alias(self) -> None:
        explorer = build_default_registry().all()[0]
        self.assertTrue(explorer.match("Открыть проводник").exact)
        self.assertTrue(explorer.match("explorer").exact)
        self.assertIsNotNone(explorer.match("провод"))
        self.assertIsNotNone(explorer.match("откпр"))
        self.assertIsNone(explorer.match("терминал"))

    def test_duplicate_registration_is_rejected_case_insensitively(self) -> None:
        registry = CommandRegistry()
        first = Command("Test", (), "first", _dummy_handler)
        second = Command(" test ", (), "second", _dummy_handler)
        registry.register(first)
        with self.assertRaises(ValueError):
            registry.register(second)
        self.assertTrue(registry.unregister("TEST"))
        self.assertEqual(len(registry), 0)


class SearchServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = build_default_registry()
        self.service = SearchService(self.registry)

    def test_empty_query_lists_all_commands_without_google(self) -> None:
        results = self.service.search("   ")
        self.assertEqual([r.title for r in results], [c.name for c in self.registry.all()])
        self.assertTrue(all(r.kind is ResultKind.PROGRAM for r in results))
        self.assertFalse(any(r.kind is ResultKind.GOOGLE for r in results))

    def test_exact_command_is_first_and_google_is_last(self) -> None:
        results = self.service.search("открыть проводник")
        self.assertEqual(results[0].title, "Открыть проводник")
        self.assertTrue(results[0].exact)
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)
        self.assertIn("открыть проводник", results[-1].title)

    def test_substring_returns_program_then_google_fallback(self) -> None:
        results = self.service.search("открыть")
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)
        self.assertEqual(
            {r.title for r in results[:-1]},
            {"Открыть проводник", "Открыть терминал"},
        )
        self.assertTrue(all(r.kind is ResultKind.PROGRAM for r in results[:-1]))

    def test_fuzzy_match_finds_command(self) -> None:
        results = self.service.search("откпр")
        self.assertEqual(results[0].title, "Открыть проводник")
        self.assertFalse(results[0].exact)
        self.assertEqual(results[-1].kind, ResultKind.GOOGLE)

    def test_alias_exact_match_and_unknown_query_fallback(self) -> None:
        alias_results = self.service.search("  гугл  ")
        self.assertEqual(alias_results[0].title, "Поиск в Google")
        self.assertTrue(alias_results[0].exact)

        unknown = self.service.search("абракадабра")
        self.assertEqual(len(unknown), 1)
        self.assertEqual(unknown[0].kind, ResultKind.GOOGLE)
        self.assertIn("абракадабра", unknown[0].title)

    def test_command_execute_and_google_fallback_execute(self) -> None:
        # Stage 3a: команды реальные (без консольных заглушек). Проверяем, что
        # Google fallback открывает браузер через webbrowser.
        import webbrowser
        opened = []
        original = webbrowser.open
        webbrowser.open = lambda url: opened.append(url) or True
        self.addCleanup(setattr, webbrowser, "open", original)

        results = self.service.search("открыть терминал")
        terminal = results[0]
        google = results[-1]
        self.assertEqual(terminal.title, "Открыть терминал")
        self.assertEqual(google.kind, ResultKind.GOOGLE)

        fallback = self.service.search("нейросети")[0]
        fallback.command.execute(CommandContext(query=fallback.query, config=AppConfig()))
        self.assertTrue(any("google.com/search" in url for url in opened))
        # Stage 3a: запрос корректно percent-кодируется (quote_plus), поэтому
        # проверяем закодированную форму, а не сырую кириллицу в URL.
        from urllib.parse import quote_plus

        self.assertTrue(any(quote_plus("нейросети") in url for url in opened))

    def test_priority_order_puts_exact_then_kinds(self) -> None:
        command = self.registry.all()[0]

        def make(title: str, kind: ResultKind, *, exact: bool = False, score: float = 0.0):
            return SearchResult(title, "", kind, score, exact, command, "q")

        results = sort_results(
            [
                make("google", ResultKind.GOOGLE),
                make("url", ResultKind.URL, score=10),
                make("file", ResultKind.FILE, score=10),
                make("program-low", ResultKind.PROGRAM, score=1),
                make("program-high", ResultKind.PROGRAM, score=500),
                make("exact-file", ResultKind.FILE, exact=True),
                make("calc", ResultKind.CALCULATOR, score=100),
            ]
        )
        self.assertEqual(
            [result.title for result in results],
            ["calc", "exact-file", "program-high", "program-low", "file", "url", "google"],
        )

    def test_future_provider_results_are_merged_and_ranked(self) -> None:
        command = self.registry.all()[0]

        class FakeProvider:
            def search(self, query: str):
                return [SearchResult("example.com", "URL", ResultKind.URL, 900, False, command, query)]

        service = SearchService(self.registry, [FakeProvider()])
        results = service.search("example")
        self.assertEqual([r.kind for r in results], [ResultKind.URL, ResultKind.GOOGLE])


if __name__ == "__main__":
    unittest.main()
