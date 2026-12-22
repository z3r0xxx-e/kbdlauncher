"""Сборка сервисов Этапа 2 для main.py и интеграционных тестов."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.index_manager import IndexManager
from app.system_actions import SystemActions
from app.timer import CountdownTimer
from config import AppConfig
from core.index import default_index_cache_path
from core.index_search import IndexSearchProvider, QuickFolderProvider, TerminalProvider
from core.indexer import IndexLocations, available_quick_folders, discover_locations
from core.power import PowerActions, SystemCommandProvider
from core.search import SearchProvider
from core.timer_command import TimerProvider
from core.web_actions import CalculatorProvider, ClipboardActions, UrlProvider


@dataclass(slots=True)
class Stage2Services:
    locations: IndexLocations
    actions: SystemActions
    index_manager: IndexManager
    index_provider: IndexSearchProvider
    timer: CountdownTimer
    providers: tuple[SearchProvider, ...]


def create_stage2_services(
    config: AppConfig,
    config_dir: Path,
    *,
    cache_path: Path | None = None,
    actions: SystemActions | None = None,
    locations: IndexLocations | None = None,
    clipboard_actions: ClipboardActions | None = None,
    timer: CountdownTimer | None = None,
    power_actions: PowerActions | None = None,
) -> Stage2Services:
    """Создаёт фоновый индекс, быстрые папки и команду терминала."""

    resolved_locations = locations or discover_locations(
        config.project_folder, base_dir=config_dir
    )
    resolved_actions = actions or SystemActions()
    resolved_clipboard = clipboard_actions or ClipboardActions(copy_text=lambda _t: None)
    resolved_timer = timer if timer is not None else CountdownTimer()

    index_provider = IndexSearchProvider(resolved_actions)
    quick_provider = QuickFolderProvider(
        resolved_actions, available_quick_folders(resolved_locations)
    )
    terminal_provider = TerminalProvider(
        resolved_actions, resolved_locations, shell=config.terminal_shell
    )
    manager = IndexManager(
        cache_path or default_index_cache_path(),
        resolved_locations,
    )

    return Stage2Services(
        locations=resolved_locations,
        actions=resolved_actions,
        index_manager=manager,
        index_provider=index_provider,
        timer=resolved_timer,
        # Порядок: калькулятор/URL/системные команды/таймер, затем быстрые папки/term, затем индекс.
        providers=(
            CalculatorProvider(resolved_clipboard),
            UrlProvider(),
            SystemCommandProvider(power_actions),
            TimerProvider(resolved_timer),
            quick_provider,
            terminal_provider,
            index_provider,
        ),
    )

