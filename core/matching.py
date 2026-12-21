"""Нормализация строк, поиск по подстроке и простой fuzzy-матчинг."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TextMatch:
    """Результат сравнения запроса со строкой.

    score используется для сортировки внутри одной приоритетной группы,
    exact — признак точного совпадения имени (или алиаса).
    """

    score: float
    exact: bool


def normalize(text: str) -> str:
    """Приводит строку к единому виду: регистр, лишние пробелы, «ё» → «е»."""

    return " ".join(text.casefold().replace("ё", "е").split())


def _fuzzy(query: str, target: str) -> TextMatch | None:
    """Ищет символы запроса в target по порядку (subsequence matching).

    Это намеренно простой алгоритм без внешних библиотек: он не переставляет
    символы и не делает фонетических предположений. Совпадения подряд и
    совпадения с начала слова получают небольшой бонус к score.
    """

    target_pos = 0
    previous_pos = -2
    first_pos = -1
    streak = 0
    score = 0.0

    for char in query:
        pos = target.find(char, target_pos)
        if pos < 0:
            return None

        if first_pos < 0:
            first_pos = pos

        if previous_pos >= 0:
            gap = pos - previous_pos - 1
            if gap == 0:
                streak += 1
                score += 10.0 + min(streak, 5) * 2.0
            else:
                streak = 0
                score -= min(gap, 8) * 1.5

            if pos == 0 or target[pos - 1] in " -_/\\.,":
                score += 12.0

        previous_pos = pos
        target_pos = pos + 1

    # Плотность и близость к началу строки помогают выбрать лучшую цель.
    score += (len(query) / max(len(target), 1)) * 120.0
    score += max(0.0, 20.0 - first_pos)

    # Fuzzy-совпадения всегда ниже подстрочных (они начинаются с 600+).
    return TextMatch(score=max(100.0, min(499.0, 250.0 + score)), exact=False)


def match_text(query: str, target: str) -> TextMatch | None:
    """Сопоставляет запрос со строкой: exact → prefix → substring → fuzzy.

    None означает, что совпадения нет. Пустой запрос не матчится: показ всех
    команд без запроса — ответственность SearchService, а не этого сравнения.
    """

    q = normalize(query)
    t = normalize(target)
    if not q or not t or len(q) > len(t):
        return None

    if q == t:
        return TextMatch(score=1000.0, exact=True)

    if t.startswith(q):
        return TextMatch(score=850.0 + 100.0 * len(q) / len(t), exact=False)

    position = t.find(q)
    if position >= 0:
        score = 650.0 + 100.0 * len(q) / len(t) - min(position, 20) * 1.5
        return TextMatch(score=max(600.0, score), exact=False)

    return _fuzzy(q, t)

