"""Сборка команд приложения.

Реестра не знает про Qt/UI — только про доменные команды.
Stage 3a: старые заглушки заменены реальными действиями.
"""

from __future__ import annotations

import os
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus

from app.system_actions import SystemActions
from core.commands import Command, CommandContext, CommandRegistry


def _open_google(query: str) -> None:
    q = (query or "").strip()
    lowered = q.lower()
    # Если запрос пустой или это сам алиас команды — открыть главную Google.
    if not lowered or lowered in {"поиск в google", "google", "гугл", "g", "найти в google"}:
        webbrowser.open("https://www.google.com/")
        return
    # Поддержка явного алиаса: "g нейросети" -> ищем "нейросети".
    for prefix in ("google ", "гугл ", "g "):
        if lowered.startswith(prefix):
            q = q[len(prefix):].strip()
            break
    if not q:
        webbrowser.open("https://www.google.com/")
        return
    webbrowser.open("https://www.google.com/search?q=" + quote_plus(q))


def build_default_registry(actions: SystemActions | None = None) -> CommandRegistry:
    """Создаёт реестр с реальными базовыми командами (без печати в консоль)."""

    acts = actions or SystemActions()
    registry = CommandRegistry()
    registry.register(
        Command(
            name="Открыть проводник",
            aliases=("explorer", "проводник"),
            description="Открыть Проводник (домашняя папка)",
            handler=lambda _ctx: acts.open_path(Path.home()),
        )
    )
    registry.register(
        Command(
            name="Открыть терминал",
            aliases=("terminal", "cmd", "терминал", "консоль"),
            description="Открыть терминал в домашней папке",
            handler=lambda ctx: acts.open_terminal(
                Path.home(),
                shell=getattr(ctx.config, "terminal_shell", "cmd"),
            ),
        )
    )
    registry.register(
        Command(
            name="Поиск в Google",
            aliases=("гугл", "google", "g"),
            description="Открыть Google в браузере",
            handler=lambda ctx: _open_google(ctx.query),
        )
    )
    return registry
