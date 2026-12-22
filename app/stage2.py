"""Сборка сервисов Этапа 2 для main.py и интеграционных тестов."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.index_manager import IndexManager
from app.system_actions import SystemActions
from config import AppConfig
from core.index import default_index_cache_path
from core.index_search import IndexSearchProvider, QuickFolderProvider, TerminalProvider
from core.indexer import IndexLocations, available_quick_folders, discover_locations
from core.search import SearchProvider


@dataclass(slots=True)
class Stage2Services:
    locations: IndexLocations
    actions: SystemActions
    index_manager: IndexManager
    index_provider: IndexSearchProvider
    providers: tuple[SearchProvider, ...]


def create_stage2_services(
    config: AppConfig,
    config_dir: Path,
    *,
    cache_path: Path | None = None,
    actions: SystemActions | None = None,
    locations: IndexLocations | None = None,
) -> Stage2Services:
    """Создаёт фоновый индекс, быстрые папки и команду терминала."""

    resolved_locations = locations or discover_locations(
        config.project_folder, base_dir=config_dir
    )
    resolved_actions = actions or SystemActions()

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
        # При равном счёте быстрый алиас dl должен идти раньше случайного файла.
        providers=(quick_provider, terminal_provider, index_provider),
    )

