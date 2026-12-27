"""Программно нарисованные иконки-заглушки (без бинарных ассетов)."""

from __future__ import annotations

from PySide6.QtCore import QFileInfo, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QFileIconProvider

from core.search import ResultKind

_SIZES = (16, 24, 32, 40, 48, 64, 96, 128)
_ICON_CACHE: dict[tuple[ResultKind, str, str | None], QIcon] = {}
_FILE_ICON_CACHE: dict[str, QIcon | None] = {}
_FILE_ICON_PROVIDER: QFileIconProvider | None = None

_KIND_COLORS: dict[ResultKind, tuple[str, str]] = {
    ResultKind.CALCULATOR: ("#7BD88F", "#3C9E58"),
    ResultKind.SYSTEM: ("#F0796F", "#C2433C"),
    ResultKind.TIMER: ("#8FB8FF", "#4F7BD8"),
    ResultKind.CLIPBOARD: ("#C9A7FF", "#7A5BD0"),
    ResultKind.PROGRAM: ("#6C8CFF", "#3F5FD8"),
    ResultKind.FILE: ("#E2B25A", "#B37A28"),
    ResultKind.URL: ("#37BFB0", "#1B8880"),
    ResultKind.GOOGLE: ("#58A6FF", "#3475D6"),
    ResultKind.WINDOW: ("#F0A35E", "#C56B24"),
    ResultKind.AUTOSTART: ("#7FD1C8", "#2F8F86"),
}


def _paint_badge(pixmap: QPixmap, glyph: str, top: str, bottom: str) -> None:
    """Рисует цветной скруглённый бейдж с буквой — иконку-заглушку."""

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    rect = QRectF(1.0, 1.0, pixmap.width() - 2.0, pixmap.height() - 2.0)
    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    gradient.setColorAt(0.0, QColor(top))
    gradient.setColorAt(1.0, QColor(bottom))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(gradient))
    radius = max(3.0, rect.width() * 0.27)
    painter.drawRoundedRect(rect, radius, radius)

    font = QFont("Segoe UI")
    font.setWeight(QFont.Weight.DemiBold)
    font.setPixelSize(max(8, int(rect.height() * 0.56)))
    painter.setFont(font)
    painter.setPen(QColor("#FFFFFF"))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()


def _badge_icon(glyph: str, top: str, bottom: str, sizes: tuple[int, ...] = _SIZES) -> QIcon:
    icon = QIcon()
    for size in sizes:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        _paint_badge(pixmap, glyph, top, bottom)
        icon.addPixmap(pixmap)
    return icon


def make_app_icon() -> QIcon:
    """Иконка приложения и трея: белая K на синем бейдже."""

    return _badge_icon("K", "#7B97FF", "#3957D0")


def _shell_icon(icon_path: str) -> QIcon | None:
    """Пытается получить настоящую иконку файла/ярлыка через оболочку Windows."""

    global _FILE_ICON_PROVIDER
    if icon_path in _FILE_ICON_CACHE:
        return _FILE_ICON_CACHE[icon_path]

    icon: QIcon | None = None
    try:
        file_info = QFileInfo(icon_path)
        if file_info.exists():
            if _FILE_ICON_PROVIDER is None:
                _FILE_ICON_PROVIDER = QFileIconProvider()
            candidate = _FILE_ICON_PROVIDER.icon(file_info)
            if not candidate.isNull():
                icon = candidate
    except Exception:  # noqa: BLE001 - сбой оболочки не должен ломать палитру
        icon = None

    _FILE_ICON_CACHE[icon_path] = icon
    return icon


def icon_for_result(kind: ResultKind, title: str, icon_path: str | None = None) -> QIcon:
    """Возвращает иконку файла либо цветную иконку-заглушку по типу результата."""

    if kind is ResultKind.GOOGLE:
        glyph = "G"
    elif kind is ResultKind.CALCULATOR:
        glyph = "="
    elif kind is ResultKind.SYSTEM:
        glyph = "!"
    elif kind is ResultKind.TIMER:
        glyph = "T"
    elif kind is ResultKind.CLIPBOARD:
        glyph = "C"
    elif kind is ResultKind.WINDOW:
        glyph = "W"
    elif kind is ResultKind.AUTOSTART:
        glyph = "A"
    else:
        glyph = next((char.upper() for char in title.strip() if char.isalnum()), "?")
    key = (kind, glyph, icon_path)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    if icon_path:
        shell_icon = _shell_icon(icon_path)
        if shell_icon is not None:
            _ICON_CACHE[key] = shell_icon
            return shell_icon

    top, bottom = _KIND_COLORS[kind]
    placeholder = _badge_icon(glyph, top, bottom)
    _ICON_CACHE[key] = placeholder
    return placeholder
