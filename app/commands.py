"""Стартовый набор команд Этапа 1 — только консольные заглушки."""

from __future__ import annotations

from core.commands import Command, CommandContext, CommandRegistry


def _stub_handler(command_name: str):
    """Создаёт обработчик-заглушку: он лишь печатает сообщение в консоль."""

    def handle(context: CommandContext) -> None:
        print(
            f"[KbdLauncher] «{command_name}» — заглушка Этапа 1: "
            "действие пока не реализовано.",
            flush=True,
        )

    return handle


def build_default_registry() -> CommandRegistry:
    """Регистрирует три команды-заглушки в заданном порядке."""

    registry = CommandRegistry()
    registry.register(
        Command(
            name="Открыть проводник",
            aliases=("explorer", "проводник", "файлы"),
            description="Заглушка · открыть Проводник",
            handler=_stub_handler("Открыть проводник"),
        )
    )
    registry.register(
        Command(
            name="Открыть терминал",
            aliases=("terminal", "терминал", "консоль", "cmd", "powershell"),
            description="Заглушка · открыть терминал",
            handler=_stub_handler("Открыть терминал"),
        )
    )
    registry.register(
        Command(
            name="Поиск в Google",
            aliases=("google", "гугл", "поиск"),
            description="Заглушка · выполнить поиск в Google",
            handler=_stub_handler("Поиск в Google"),
        )
    )
    return registry

