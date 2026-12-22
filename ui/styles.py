"""Тёмная тема палитры. Полупрозрачность задаётся через rgba-фон."""

DARK_STYLE = """
QWidget#paletteRoot {
    background: transparent;
}
QFrame#paletteFrame {
    background-color: rgba(15, 18, 27, 93%);
    border: 1px solid rgba(255, 255, 255, 12%);
    border-radius: 20px;
}
QLabel#brandLabel {
    color: #f4f6fb;
    font-size: 14px;
    font-weight: 600;
}
QLabel#hotkeyHint {
    color: rgba(205, 216, 242, 55%);
    font-size: 11px;
    font-weight: 600;
}
QLineEdit#queryInput {
    background-color: rgba(255, 255, 255, 7%);
    border: 1px solid rgba(255, 255, 255, 11%);
    border-radius: 12px;
    padding: 13px 15px;
    color: #f6f8ff;
    font-size: 18px;
    selection-background-color: rgba(91, 124, 250, 60%);
    selection-color: #ffffff;
}
QLineEdit#queryInput:focus {
    background-color: rgba(255, 255, 255, 9%);
    border: 1px solid rgba(111, 145, 255, 70%);
}
QListWidget#resultsList {
    background: transparent;
    border: none;
    outline: 0;
    color: #eef2fb;
}
QListWidget#resultsList::item {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 12px;
    margin: 2px 0px;
    padding: 0px;
}
QListWidget#resultsList::item:selected {
    background-color: rgba(91, 124, 250, 20%);
    border: 1px solid rgba(125, 155, 255, 55%);
}
QListWidget#resultsList::item:hover:!selected {
    background-color: rgba(255, 255, 255, 4%);
}
QWidget#resultRow {
    background: transparent;
}
QLabel#resultTitle {
    background: transparent;
    color: #f2f5fc;
    font-size: 15px;
    font-weight: 600;
}
QLabel#resultSubtitle {
    background: transparent;
    color: rgba(194, 204, 229, 58%);
    font-size: 12px;
}
QLabel#noticeLabel {
    background-color: rgba(255, 181, 71, 12%);
    border: 1px solid rgba(255, 181, 71, 40%);
    border-radius: 10px;
    padding: 9px 12px;
    color: #ffdca8;
    font-size: 12px;
}
QLabel#statusLabel {
    background-color: rgba(90, 200, 140, 12%);
    border: 1px solid rgba(90, 200, 140, 38%);
    border-radius: 10px;
    padding: 8px 12px;
    color: #a8f0c6;
    font-size: 12px;
}
QLabel#footerLabel {
    color: rgba(194, 204, 229, 42%);
    font-size: 11px;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px 0px;
}
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 18%);
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
"""

