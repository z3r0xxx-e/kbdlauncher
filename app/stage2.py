"""Сборка сервисов Этапа 2 для main.py и интеграционных тестов."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.index_manager import IndexManager
from app.system_actions import SystemActions
from app.timer import CountdownTimer
from core.autostart import AutostartActions, AutostartProvider
from config import AppConfig
from core.clipboard_history import ClipboardHistory, ClipboardProvider
from core.index import default_index_cache_path
from core.index_search import IndexSearchProvider, QuickFolderProvider, TerminalProvider
from core.indexer import IndexLocations, available_quick_folders, discover_locations
from core.power import PowerActions, SystemCommandProvider
from core.search import SearchProvider
from core.timer_command import TimerProvider
from core.web_actions import CalculatorProvider, ClipboardActions, UrlProvider
from core.window_actions import (
    WindowActions,
    WindowActionsLike,
    WindowCommandProvider,
    WindowContext,
)


@dataclass(slots=True)
class Stage2Services:
    locations: IndexLocations
    actions: SystemActions
    index_manager: IndexManager
    index_provider: IndexSearchProvider
    timer: CountdownTimer
    clipboard_history: ClipboardHistory
    window_actions: WindowActionsLike
    window_context: WindowContext
    autostart_actions: AutostartActions
    providers: tuple[SearchProvider, ...]


def create_stage2_services(
    config: AppConfig,
    config_dir: Path,
    *,
    cache_path: Path | None = None,
    actions: SystemActions | None = None,
    locations: IndexLocations | None = None,
    clipboard_actions: ClipboardActions | None = None,
    clipboard_history: ClipboardHistory | None = None,
    timer: CountdownTimer | None = None,
    power_actions: PowerActions | None = None,
    window_actions: WindowActionsLike | None = None,
    window_context: WindowContext | None = None,
    autostart_actions: AutostartActions | None = None,
) -> Stage2Services:
    """Создаёт фоновый индекс, быстрые папки и команду терминала."""

    resolved_locations = locations or discover_locations(
        config.project_folder, base_dir=config_dir
    )
    resolved_actions = actions or SystemActions()
    resolved_clipboard = clipboard_actions or ClipboardActions(copy_text=lambda _t: None)
    resolved_history = (
        clipboard_history
        if clipboard_history is not None
        else ClipboardHistory(limit=config.clipboard_limit)
    )
    resolved_timer = timer if timer is not None else CountdownTimer()
    resolved_window_actions = (
        window_actions if window_actions is not None else WindowActions()
    )
    resolved_window_context = (
        window_context if window_context is not None else WindowContext()
    )
    resolved_autostart_actions = (
        autostart_actions if autostart_actions is not None else AutostartActions()
    )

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
        clipboard_history=resolved_history,
        window_actions=resolved_window_actions,
        window_context=resolved_window_context,
        autostart_actions=resolved_autostart_actions,
        # Порядок: калькулятор/URL/системные команды/таймер/история буфера,
        # закрытие окон/автозапуск, затем быстрые папки/term, затем индекс.
        providers=(
            CalculatorProvider(resolved_clipboard),
            UrlProvider(),
            SystemCommandProvider(power_actions),
            TimerProvider(resolved_timer),
            ClipboardProvider(resolved_history, resolved_clipboard),
            WindowCommandProvider(resolved_window_actions, resolved_window_context),
            AutostartProvider(resolved_autostart_actions),
            quick_provider,
            terminal_provider,
            index_provider,
        ),
    )
