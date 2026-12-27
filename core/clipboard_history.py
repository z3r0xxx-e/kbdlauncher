"""История текстового буфера обмена (Этап 3b-2).

Хранилище намеренно только в оперативной памяти: на диск ничего не пишется,
поэтому после перезапуска приложения история пуста.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.commands import Command, CommandHandler
from core.matching import normalize
from core.search import ResultKind, SearchProvider, SearchResult
from core.web_actions import ClipboardActions

DEFAULT_CLIPBOARD_LIMIT = 10
# Запись длиннее этого лимита обрезается ровно до 10 000 символов: одна
# гигантская вставка не должна занимать память целиком.
MAX_CLIPBOARD_ENTRY_LENGTH = 10_000
# Превью в палитре: первые 60 символов, для длинных текстов добавляется «…».
CLIPBOARD_PREVIEW_LENGTH = 60
CLIPBOARD_PREFIXES = ("cb", "clip", "буфер")
_CLIPBOARD_CLEAR_WORD = "clear"
_ENTRY_DESCRIPTION = "Enter — скопировать обратно в буфер обмена"


def clipboard_preview(text: str, limit: int = CLIPBOARD_PREVIEW_LENGTH) -> str:
    """Однострочное превью для палитры.

    Переводы строк заменяются пробелами. Если результат длиннее limit
    символов, возвращаются первые limit символов и «…».
    """

    if limit <= 0:
        return ""
    line = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    if len(line) > limit:
        return line[:limit] + "…"
    return line


class ClipboardHistory:
    """Последние N текстов: новые сверху, дубликаты поднимаются наверх."""

    def __init__(
        self,
        limit: int = DEFAULT_CLIPBOARD_LIMIT,
        *,
        max_entry_length: int = MAX_CLIPBOARD_ENTRY_LENGTH,
    ) -> None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("clipboard_limit должен быть положительным целым числом")
        if (
            isinstance(max_entry_length, bool)
            or not isinstance(max_entry_length, int)
            or max_entry_length <= 0
        ):
            raise ValueError("max_entry_length должен быть положительным целым числом")
        self._limit = limit
        self._max_entry_length = max_entry_length
        self._entries: list[str] = []

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def max_entry_length(self) -> int:
        return self._max_entry_length

    @property
    def entries(self) -> tuple[str, ...]:
        """Снимок истории: элементы от новых к старым."""

        return tuple(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def add(self, text: str) -> bool:
        """Добавляет текст наверх и возвращает True, если история изменилась.

        Текст длиннее max_entry_length обрезается. Пустая строка игнорируется.
        Повтор верхней записи ничего не меняет; совпадение с более старой
        записью поднимает её наверх без создания дубликата.
        """

        if not isinstance(text, str):
            raise TypeError("история буфера хранит только строки")
        entry = text[: self._max_entry_length]
        if not entry:
            return False
        if self._entries and self._entries[0] == entry:
            return False
        if entry in self._entries:
            self._entries.remove(entry)
        self._entries.insert(0, entry)
        del self._entries[self._limit :]
        return True

    def search(self, substring: str = "") -> tuple[str, ...]:
        """Записи, содержащие подстроку без учёта регистра; порядок — новые сверху.

        Сравнение идёт через normalize: регистр, повторные пробелы/переводы строк
        и «ё»/«е» не мешают найти запись, которую пользователь видит в превью.
        """

        needle = normalize(substring)
        if not needle:
            return self.entries
        return tuple(entry for entry in self._entries if needle in normalize(entry))

    def clear(self) -> None:
        """Очищает историю (сам буфер обмена при этом не меняется)."""

        self._entries.clear()


@dataclass(frozen=True, slots=True)
class ClipboardRequest:
    """Разобранный запрос: list ('cb'), filter ('cb текст') или clear ('cb clear')."""

    kind: str
    argument: str = ""


def parse_clipboard_query(query: str) -> ClipboardRequest | None:
    """Возвращает запрос истории буфера или None, если это не 'cb'-команда."""

    parts = query.strip().split(maxsplit=1)
    if not parts:
        return None
    head = parts[0].casefold().replace("ё", "е")
    if head not in CLIPBOARD_PREFIXES:
        return None
    argument = parts[1].strip() if len(parts) > 1 else ""
    if not argument:
        return ClipboardRequest("list")
    if argument.casefold() == _CLIPBOARD_CLEAR_WORD:
        return ClipboardRequest("clear")
    return ClipboardRequest("filter", argument)


class ClipboardProvider(SearchProvider):
    """Команда 'cb' (алиасы 'clip', 'буфер') для истории буфера обмена."""

    def __init__(self, history: ClipboardHistory, clipboard: ClipboardActions) -> None:
        self._history = history
        self._clipboard = clipboard

    def search(self, query: str) -> list[SearchResult]:
        request = parse_clipboard_query(query)
        if request is None:
            return []
        if request.kind == "clear":
            return [self._clear_result(query)]

        if request.kind == "filter":
            entries = self._history.search(request.argument)
        else:
            entries = self._history.entries

        if not entries:
            return [self._empty_result(query, request)]
        return [self._entry_result(text, index, query) for index, text in enumerate(entries)]

    def _make_result(
        self,
        *,
        title: str,
        description: str,
        score: float,
        query: str,
        handler: CommandHandler,
        command_name: str | None = None,
        status_message: str | None = None,
    ) -> SearchResult:
        command = Command(
            name=command_name or title,
            aliases=(),
            description=description,
            handler=handler,
        )
        return SearchResult(
            title=title,
            description=description,
            kind=ResultKind.CLIPBOARD,
            score=score,
            exact=False,
            command=command,
            query=query,
            status_message=status_message,
        )

    def _entry_result(self, text: str, index: int, query: str) -> SearchResult:
        preview = clipboard_preview(text)

        def _copy(_ctx, value: str = text) -> None:
            self._clipboard.copy(value)

        # У Command имя не может состоять из одних пробелов; превью может
        # начинаться с пробела/перевода строки, поэтому имя строим отдельно.
        command_name = f"cb: {preview.strip() or 'пробелы'}"
        return self._make_result(
            title=preview,
            description=_ENTRY_DESCRIPTION,
            score=1000.0 - index,
            query=query,
            handler=_copy,
            command_name=command_name,
            status_message=f"Скопировано: {preview}",
        )

    def _clear_result(self, query: str) -> SearchResult:
        was_empty = not self._history
        if was_empty:
            description = "В истории буфера пока нет записей"
            status = "История буфера уже пуста"
        else:
            description = "Удалить все записи из истории (буфер обмена не очищается)"
            status = "История буфера очищена"

        def _clear(_ctx) -> None:
            self._history.clear()

        return self._make_result(
            title="Очистить историю буфера",
            description=description,
            score=1000.0,
            query=query,
            handler=_clear,
            status_message=status,
        )

    def _empty_result(self, query: str, request: ClipboardRequest) -> SearchResult:
        if request.kind == "filter" and len(self._history) > 0:
            title = f"Ничего не найдено в истории: {request.argument}"
            description = "Попробуйте другую подстроку или очистите историю: cb clear"
            status = "Совпадений в истории буфера нет"
        else:
            title = "История буфера пуста"
            description = "Скопируйте текст в любом приложении — он появится здесь автоматически"
            status = title

        def _noop(_ctx) -> None:
            return None

        return self._make_result(
            title=title,
            description=description,
            score=900.0,
            query=query,
            handler=_noop,
            status_message=status,
        )
