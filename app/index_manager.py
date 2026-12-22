"""Загрузка кэша индекса при старте и фоновое обновление."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from core.index import IndexSnapshot, load_index_cache, save_index_cache
from core.indexer import IndexLocations, build_index

logger = logging.getLogger(__name__)

Scanner = Callable[[IndexLocations], IndexSnapshot]


class IndexManager(QObject):
    """Сначала отдаёт кэш, затем сканирует в фоне и публикует свежий снимок.

    updated несёт IndexSnapshot. Из фонового потока сигнал доставляется в
    GUI-поток через queued-соединение контроллера.
    """

    updated = Signal(object)

    def __init__(
        self,
        cache_path: str | Path,
        locations: IndexLocations,
        *,
        scanner: Scanner = build_index,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._cache_path = Path(cache_path)
        self._locations = locations
        self._scanner = scanner
        self._started = False
        self._stopped = False
        self._thread: threading.Thread | None = None

    @property
    def cache_path(self) -> Path:
        return self._cache_path

    def start(self) -> None:
        """Загружает кэш синхронно (быстро) и запускает одно фоновое сканирование."""

        if self._started:
            return
        self._started = True

        cached = load_index_cache(self._cache_path)
        if cached is not None:
            self.updated.emit(cached)

        self._thread = threading.Thread(
            target=self._refresh_in_background,
            name="KbdLauncher-indexer",
            daemon=True,
        )
        self._thread.start()

    def _refresh_in_background(self) -> None:
        try:
            snapshot = self._scanner(self._locations)
        except Exception:
            logger.exception("Фоновое обновление индекса завершилось ошибкой")
            return

        if self._stopped:
            return

        try:
            save_index_cache(snapshot, self._cache_path)
        except Exception:
            # Даже если диск/права недоступны, свежий индекс в текущем сеансе полезен.
            logger.exception("Не удалось сохранить кэш индекса %s", self._cache_path)

        if self._stopped:
            return
        try:
            self.updated.emit(snapshot)
        except RuntimeError:
            # Объект мог быть удалён во время штатного выхода из приложения.
            logger.debug("IndexManager удалён до публикации обновления")

    def stop(self) -> None:
        """Запрещает публикацию результата после выхода; поток daemon и не блокирует quit."""

        self._stopped = True

