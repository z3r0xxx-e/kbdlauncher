"""Системные действия Этапа 3b: блокировка, сон, перезагрузка, выключение.

Все вызовы изолированы в PowerActions, чтобы в тестах подменять их без
настоящей блокировки экрана или перезагрузки компьютера.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass

from core.commands import Command
from core.matching import normalize
from core.search import ResultKind, SearchResult


class PowerActions:
    """Обёртка над системными вызовами Windows; ошибки — RuntimeError с текстом."""

    def lock(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("блокировка экрана доступна только в Windows")
        try:
            locked = bool(ctypes.windll.user32.LockWorkStation())
        except (AttributeError, OSError) as exc:
            raise RuntimeError(f"не удалось вызвать LockWorkStation: {exc}") from exc
        if not locked:
            raise RuntimeError("Windows отклонил блокировку экрана")

    def sleep(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("спящий режим доступен только в Windows")
        try:
            # SetSuspendState(0, 1, 0) — спящий режим, без гибернации.
            suspended = bool(ctypes.windll.powrprof.SetSuspendState(0, 1, 0))
        except (AttributeError, OSError) as exc:
            raise RuntimeError(f"не удалось вызвать SetSuspendState: {exc}") from exc
        if not suspended:
            raise RuntimeError("Windows отклонил переход в спящий режим")

    def restart(self) -> None:
        self._shutdown("/r", "перезагрузка")

    def shutdown(self) -> None:
        self._shutdown("/s", "выключение")

    @staticmethod
    def _shutdown(flag: str, action: str) -> None:
        if sys.platform != "win32":
            raise RuntimeError(f"{action} доступна только в Windows")
        try:
            completed = subprocess.run(
                ["shutdown", flag, "/t", "0"],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            raise RuntimeError(f"не удалось запустить shutdown: {exc}") from exc
        if completed.returncode != 0:
            details = (completed.stderr or completed.stdout or "").strip()
            raise RuntimeError(details or f"shutdown вернул код {completed.returncode}")


@dataclass(frozen=True, slots=True)
class SystemCommandSpec:
    """Описание одной системной команды: имена, подсказка и действие."""

    key: str
    title: str
    aliases: tuple[str, ...]
    prompt: str
    action: Callable[[PowerActions], None]

    def names(self) -> set[str]:
        return {normalize(self.key), *(normalize(alias) for alias in self.aliases)}


SYSTEM_COMMANDS: tuple[SystemCommandSpec, ...] = (
    SystemCommandSpec(
        key="lock",
        title="Заблокировать компьютер",
        aliases=("блок", "заблокировать"),
        prompt="Заблокировать компьютер? Введите y для подтверждения, Esc — отмена",
        action=lambda actions: actions.lock(),
    ),
    SystemCommandSpec(
        key="sleep",
        title="Спящий режим",
        aliases=("сон", "спать"),
        prompt="Перевести компьютер в спящий режим? Введите y для подтверждения, Esc — отмена",
        action=lambda actions: actions.sleep(),
    ),
    SystemCommandSpec(
        key="restart",
        title="Перезагрузить компьютер",
        aliases=("перезагрузка", "перезагрузить"),
        prompt="Перезагрузить компьютер? Введите y для подтверждения, Esc — отмена",
        action=lambda actions: actions.restart(),
    ),
    SystemCommandSpec(
        key="shutdown",
        title="Выключить компьютер",
        aliases=("выключить", "выключение"),
        prompt="Выключить компьютер? Введите y для подтверждения, Esc — отмена",
        action=lambda actions: actions.shutdown(),
    ),
)


class SystemCommandProvider:
    """Даёт системные команды только при точном совпадении имени или алиаса.

    Иначе "sh" или "ch" fuzzy-матчились бы на shutdown и засоряли выдачу.
    """

    def __init__(self, actions: PowerActions | None = None) -> None:
        self._actions = actions if actions is not None else PowerActions()

    def search(self, query: str) -> list[SearchResult]:
        cleaned = normalize(query)
        if not cleaned:
            return []
        for spec in SYSTEM_COMMANDS:
            if cleaned not in spec.names():
                continue
            command = Command(
                name=spec.title,
                aliases=(spec.key, *spec.aliases),
                description=spec.prompt,
                handler=lambda _ctx, spec=spec: spec.action(self._actions),
            )
            return [
                SearchResult(
                    title=spec.title,
                    description=spec.prompt,
                    kind=ResultKind.SYSTEM,
                    score=1000.0,
                    exact=True,
                    command=command,
                    query=query,
                )
            ]
        return []
