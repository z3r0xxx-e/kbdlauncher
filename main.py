"""Точка входа KbdLauncher (Этап 1)."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from pathlib import Path
from typing import Sequence

from config import DEFAULT_CONFIG_PATH, ConfigError, load_or_create_config


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KbdLauncher — клавиатурный лаунчер для Windows 11")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        metavar="PATH",
        help="путь к JSON-конфигу (по умолчанию config.json рядом с main.py)",
    )
    parser.add_argument(
        "--hidden",
        action="store_true",
        help="запуститься только в трее, не показывая палитру сразу",
    )
    return parser.parse_args(argv)


def _configure_console() -> None:
    """Не даём консольным сообщениям с кириллицей падать из-за кодировки терминала."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                # Явный UTF-8 делает кириллицу читаемой и в Windows Terminal, и в pipe.
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: Sequence[str] | None = None) -> int:
    _configure_console()
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    config_path = args.config.expanduser() if args.config is not None else DEFAULT_CONFIG_PATH
    try:
        config = load_or_create_config(config_path)
    except ConfigError as exc:
        print(f"KbdLauncher: ошибка конфигурации: {exc}", file=sys.stderr)
        return 2

    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication

        from app.commands import build_default_registry
        from app.controller import KbdLauncherController
        from app.stage2 import create_stage2_services
        from core.web_actions import ClipboardActions
        from ui.icons import make_app_icon
    except ImportError as exc:
        print(
            "KbdLauncher: не удалось импортировать зависимости "
            f"({exc}). Установите их: python -m pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1

    qt_app = QApplication([sys.argv[0]])
    qt_app.setApplicationName("KbdLauncher")
    qt_app.setApplicationDisplayName("KbdLauncher")
    qt_app.setStyle("Fusion")
    qt_app.setWindowIcon(make_app_icon())
    # Палитра может быть скрыта: приложение живёт в трее, пока пользователь не выберет «Выход».
    qt_app.setQuitOnLastWindowClosed(False)

    def _copy_to_clipboard(text: str) -> None:
        clipboard = qt_app.clipboard()
        if clipboard is not None:
            clipboard.setText(text)

    stage2 = create_stage2_services(
        config,
        config_path.expanduser().resolve().parent,
        clipboard_actions=ClipboardActions(copy_text=_copy_to_clipboard),
    )
    logger = logging.getLogger(__name__)
    logger.info("Кэш индекса: %s", stage2.index_manager.cache_path)
    controller = KbdLauncherController(
        qt_app,
        config,
        build_default_registry(),
        providers=stage2.providers,
        index_manager=stage2.index_manager,
        index_provider=stage2.index_provider,
        timer=stage2.timer,
        clipboard_history=stage2.clipboard_history,
    )
    controller.start(show_on_start=not args.hidden)

    # Позволяем остановить приложение из терминала клавишами Ctrl+C / SIGTERM.
    def request_quit(*_args: object) -> None:
        qt_app.quit()

    for signal_name in ("SIGINT", "SIGTERM"):
        signal_value = getattr(signal, signal_name, None)
        if signal_value is not None:
            signal.signal(signal_value, request_quit)

    # Qt-цикл не отдаёт управление Python, пока в нём не произойдёт событие.
    # Этот служебный таймер нужен только для доставки Ctrl+C, а не для функций лаунчера.
    signal_pump = QTimer()
    signal_pump.timeout.connect(lambda: None)
    signal_pump.start(250)

    try:
        return qt_app.exec()
    finally:
        controller.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
