"""Окно-палитра KbdLauncher: ввод, список результатов и клавиатурная навигация."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QKeyEvent, QPainter, QPalette
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.search import ResultKind, SearchResult, SearchService
from ui.icons import icon_for_result
from ui.styles import DARK_STYLE
from ui.window_focus import force_foreground_window

_RESULT_ROLE = Qt.ItemDataRole.UserRole


class _ElidedLabel(QLabel):
    """QLabel, который обрезает длинный текст многоточием и не растягивает окно."""

    def __init__(self, full_text: str, parent: QWidget | None = None) -> None:
        super().__init__(full_text, parent)
        self._full_text = full_text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setToolTip(full_text)

    def sizeHint(self) -> QSize:  # noqa: N802 - имя метода из Qt API
        return QSize(0, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - имя метода из Qt API
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event) -> None:  # noqa: N802 - имя метода из Qt API
        painter = QPainter(self)
        elided = self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, max(0, self.width())
        )
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        alignment = int(self.alignment() | Qt.AlignmentFlag.AlignVCenter)
        painter.drawText(self.rect(), alignment, elided)
        painter.end()


class _ResultRow(QWidget):
    """Содержимое строки QListWidget: иконка-заглушка, название и описание."""

    def __init__(self, result: SearchResult, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("resultRow")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 7, 12, 7)
        layout.setSpacing(12)

        icon_label = QLabel(self)
        icon_label.setFixedSize(36, 36)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setPixmap(
            icon_for_result(result.kind, result.title, result.icon_path).pixmap(36, 36)
        )

        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(1)

        title_label = _ElidedLabel(result.title, self)
        title_label.setObjectName("resultTitle")
        subtitle_label = _ElidedLabel(result.description, self)
        subtitle_label.setObjectName("resultSubtitle")
        text_layout.addWidget(title_label)
        text_layout.addWidget(subtitle_label)

        layout.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(text_layout, 1)

        # Клики должны получать QListWidget (выделение строки), а не дочерние виджеты.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        subtitle_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)


class PaletteWindow(QWidget):
    """Frameless-палитра: показывает результаты и обрабатывает клавиши навигации."""

    result_activated = Signal(object)
    # Ctrl+Enter на файле: контроллер выполнит result.alternate_command (показ в Проводнике).
    alternate_activated = Signal(object)
    visibility_changed = Signal(bool)
    # Подтверждение системной команды: пользователь ввёл текст и нажал Enter.
    confirmation_submitted = Signal(str)
    confirmation_cancelled = Signal()
    # Испускается до show()/activateWindow(), чтобы контроллер успел запомнить
    # окно, которое было на переднем плане до палитры.
    about_to_show = Signal()

    def __init__(
        self,
        search_service: SearchService,
        hotkey: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._search = search_service

        self.setObjectName("paletteRoot")
        self.setWindowTitle("KbdLauncher")
        self.setFixedSize(720, 480)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        # Режим подтверждения: Enter отправляет введённый текст, поиск не обновляется.
        self._confirm_mode = False
        self._default_placeholder = "Введите команду или запрос…"
        self._build_ui(hotkey)
        self.setStyleSheet(DARK_STYLE)
        self._style_placeholder()

        # Плавное появление: анимируем прозрачность всего top-level окна.
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(160)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        # Автоскрытие после статуса — отменяемое: оконные команды и повторный
        # показ палитры не должны скрываться старым отложенным таймером.
        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.setInterval(900)
        self._auto_hide_timer.timeout.connect(self.hide_palette)

        self._refresh_results("")

    def _build_ui(self, hotkey: str) -> None:
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        frame = QFrame(self)
        frame.setObjectName("paletteFrame")
        outer_layout.addWidget(frame)

        body = QVBoxLayout(frame)
        body.setContentsMargins(20, 16, 20, 12)
        body.setSpacing(10)

        header = QHBoxLayout()
        header.setContentsMargins(4, 0, 4, 0)
        brand = QLabel("KbdLauncher", frame)
        brand.setObjectName("brandLabel")
        hotkey_hint = QLabel(hotkey.upper(), frame)
        hotkey_hint.setObjectName("hotkeyHint")
        header.addWidget(brand)
        header.addStretch(1)
        header.addWidget(hotkey_hint)
        body.addLayout(header)

        self._notice = QLabel(frame)
        self._notice.setObjectName("noticeLabel")
        self._notice.setWordWrap(True)
        self._notice.setTextFormat(Qt.TextFormat.PlainText)
        self._notice.hide()
        body.addWidget(self._notice)

        self.input = QLineEdit(frame)
        self.input.setObjectName("queryInput")
        self.input.setPlaceholderText(self._default_placeholder)
        self.input.setMaxLength(500)
        self.input.setAccessibleName("Поисковый запрос")
        self.input.textChanged.connect(self._on_text_changed)
        self.input.installEventFilter(self)
        body.addWidget(self.input)

        # Короткий статус (например, «Скопировано: 8») — отдельная строка под вводом.
        self._status = QLabel(frame)
        self._status.setObjectName("statusLabel")
        self._status.setWordWrap(True)
        self._status.hide()
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._status.hide)
        body.addWidget(self._status)

        self.results = QListWidget(frame)
        self.results.setObjectName("resultsList")
        self.results.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        # Фокус всегда остаётся в поле ввода: стрелки мы обрабатываем eventFilter'ом.
        self.results.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.results.setAccessibleName("Результаты поиска")
        body.addWidget(self.results, 1)

        footer = QLabel(
            "↑ ↓ — выбрать   ·   Enter — открыть   ·   Ctrl+Enter — в Проводнике   ·   Esc — скрыть",
            frame,
        )
        footer.setObjectName("footerLabel")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(footer)

    def _style_placeholder(self) -> None:
        palette = self.input.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#7c859a"))
        self.input.setPalette(palette)

    def _reset_query(self) -> None:
        self.input.blockSignals(True)
        self.input.clear()
        self.input.blockSignals(False)
        self._refresh_results("")

    def clear_query(self) -> None:
        """Очищает поле ввода и возвращает в него фокус, оставляя палитру открытой."""

        self._reset_query()
        self.input.setFocus(Qt.FocusReason.OtherFocusReason)

    def _on_text_changed(self, text: str) -> None:
        if self._confirm_mode:
            # Во время подтверждения список не перестраиваем: важен только ввод y.
            return
        self._refresh_results(text)

    def refresh_results(self) -> None:
        """Перезапускает поиск по текущему запросу (после фонового обновления индекса)."""

        self._refresh_results(self.input.text())

    def _refresh_results(self, query: str) -> None:
        found = self._search.search(query)

        self.results.setUpdatesEnabled(False)
        self.results.clear()
        for result in found:
            item = QListWidgetItem()
            item.setData(_RESULT_ROLE, result)
            item.setToolTip(result.title)
            item.setSizeHint(QSize(0, 60))
            self.results.addItem(item)
            self.results.setItemWidget(item, _ResultRow(result, self.results))
        if self.results.count():
            self.results.setCurrentRow(0)
        self.results.setUpdatesEnabled(True)

    def _center_on_screen(self) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        self.move(
            available.center().x() - self.width() // 2,
            available.center().y() - self.height() // 2,
        )

    def show_notice(self, message: str) -> None:
        """Показывает некритичное предупреждение внутри палитры (например, о хоткее)."""

        self._notice.setText(message)
        self._notice.show()

    def show_status(self, message: str, timeout_ms: int = 1800) -> None:
        """Короткое уведомление (например, «Скопировано: 8»)."""
        self._status.setText(message)
        self._status.show()
        self._status_timer.start(max(300, timeout_ms))

    def begin_confirmation(self, prompt: str) -> None:
        """Переводит палитру в режим подтверждения (системные команды Этапа 3b)."""

        self._confirm_mode = True
        self.input.blockSignals(True)
        self.input.clear()
        self.input.blockSignals(False)
        self.input.setPlaceholderText("y — подтвердить · Esc — отмена")
        self.show_notice(prompt)
        self.results.clear()
        self.input.setFocus()

    def end_confirmation(self) -> None:
        """Возвращает обычный режим поиска и обновляет список."""

        self._exit_confirm_mode()
        self._refresh_results(self.input.text())

    def _exit_confirm_mode(self) -> None:
        if not self._confirm_mode:
            return
        self._confirm_mode = False
        self._notice.hide()
        self.input.setPlaceholderText(self._default_placeholder)

    def show_palette(self) -> None:
        """Показывает палитру по центру экрана с плавным появлением."""

        self._auto_hide_timer.stop()
        if not self.isVisible():
            self.about_to_show.emit()
        self._fade.stop()
        self._exit_confirm_mode()
        self._reset_query()
        self._center_on_screen()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        # Qt.activateWindow() не всегда обходит ограничение Windows для фоновых
        # процессов; без этого ввод с клавиатуры остался бы в прежнем окне.
        if QGuiApplication.platformName() == "windows":
            force_foreground_window(int(self.winId()))
        self.input.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        self._fade.start()

    def hide_palette(self) -> None:
        self._auto_hide_timer.stop()
        self._fade.stop()
        self._exit_confirm_mode()
        self.hide()
        self.setWindowOpacity(1.0)
        self._reset_query()

    def toggle(self) -> None:
        if self.isVisible():
            self.hide_palette()
        else:
            self.show_palette()

    def _move_selection(self, delta: int) -> None:
        count = self.results.count()
        if count == 0:
            return
        current = self.results.currentRow()
        if current < 0:
            new_row = 0 if delta > 0 else count - 1
        else:
            new_row = max(0, min(count - 1, current + delta))
        self.results.setCurrentRow(new_row)
        item = self.results.item(new_row)
        if item is not None:
            self.results.scrollToItem(item)

    def _activate_current(self, *, reveal: bool = False) -> None:
        if self._confirm_mode:
            # В режиме подтверждения Enter отправляет введённый текст контроллеру.
            self.confirmation_submitted.emit(self.input.text())
            return
        item = self.results.currentItem()
        if item is None:
            return
        result = item.data(_RESULT_ROLE)
        if not isinstance(result, SearchResult):
            return
        # Калькулятор/таймер/история буфера: палитра остаётся видимой, чтобы показать статус.
        # Системные команды: палитра остаётся видимой для баннера подтверждения.
        keeps_open = not reveal and result.kind in (
            ResultKind.CALCULATOR,
            ResultKind.TIMER,
            ResultKind.SYSTEM,
            ResultKind.CLIPBOARD,
            ResultKind.WINDOW,
            ResultKind.AUTOSTART,
        )
        if not keeps_open:
            # Скрываемся до execute: будущие действия смогут открыть своё окно поверх.
            self.hide_palette()
        if reveal and result.alternate_command is not None:
            self.alternate_activated.emit(result)
            return
        self.result_activated.emit(result)
        if keeps_open and result.kind not in (ResultKind.SYSTEM, ResultKind.WINDOW):
            # Прячем палитру после короткого показа статуса. Команды закрытия
            # окон не скрывают её: после cls ввод очищен и готов к следующей команде.
            self._auto_hide_timer.start()
        else:
            # Отменяем автоскрытие, оставшееся от предыдущего статуса.
            self._auto_hide_timer.stop()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - имя метода из Qt API
        if watched is self.input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Down:
                self._move_selection(1)
                return True
            if key == Qt.Key.Key_Up:
                self._move_selection(-1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                reveal = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                self._activate_current(reveal=reveal)
                return True
            if key == Qt.Key.Key_Escape:
                if self._confirm_mode:
                    self.confirmation_cancelled.emit()
                else:
                    self.hide_palette()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - имя метода из Qt API
        if event.key() == Qt.Key.Key_Escape:
            if self._confirm_mode:
                self.confirmation_cancelled.emit()
            else:
                self.hide_palette()
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802 - имя метода из Qt API
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def hideEvent(self, event) -> None:  # noqa: N802 - имя метода из Qt API
        super().hideEvent(event)
        self.visibility_changed.emit(False)
