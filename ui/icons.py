"""Программно нарисованные иконки-заглушки (без бинарных ассетов)."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPixmap

from core.search import ResultKind

_SIZES = (16, 24, 32, 40, 48, 64, 96, 128)
_ICON_CACHE: dict[tuple[ResultKind, str], QIcon] = {}

_KIND_COLORS: dict[ResultKind, tuple[str, str]] = {
    ResultKind.PROGRAM: ("#6C8CFF", "#3F5FD8"),
    ResultKind.FILE: ("#E2B25A", "#B37A28"),
    ResultKind.URL: ("#37BFB0", "#1B8880"),
    ResultKind.GOOGLE: ("#58A6FF", "#3475D6"),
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


def icon_for_result(kind: ResultKind, title: str) -> QIcon:
    """Возвращает кешированную иконку-заглушку для строки результата."""

    if kind is ResultKind.GOOGLE:
        glyph = "G"
    else:
        glyph = next((char.upper() for char in title.strip() if char.isalnum()), "?")
    key = (kind, glyph)
    cached = _ICON_CACHE.get(key)
    if cached is None:
        top, bottom = _KIND_COLORS[kind]
        cached = _badge_icon(glyph, top, bottom)
        _ICON_CACHE[key] = cached
    return cached

