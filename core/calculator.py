"""Безопасный калькулятор для Этапа 3a.

Поддерживаются только арифметические выражения из цифр, пробелов и символов
+ - * / % ( ) .  Вычисление идёт через ast, без eval/exec.
"""

from __future__ import annotations

import ast
import operator
from typing import Union

_Number = Union[int, float]

# Разрешённые бинарные операции.
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

# Разрешённые унарные операции.
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_ALLOWED_CHARS = set("0123456789+-*/%()., \t")


def looks_like_expression(query: str) -> bool:
    """Быстрая эвристика: строка похожа на арифметическое выражение."""

    text = query.strip()
    if not text:
        return False
    if any(ch not in _ALLOWED_CHARS for ch in text):
        return False
    # Должна быть хотя бы одна цифра и хотя бы один оператор/скобка,
    # иначе "42" тоже считалось бы калькулятором (это не очень полезно).
    has_digit = any(ch.isdigit() for ch in text)
    has_op = any(ch in "+-*/%()" for ch in text)
    return has_digit and has_op


def _eval_node(node: ast.AST) -> _Number:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    # Python < 3.8 совместимость не нужна (проект на 3.14), но узел Num
    # на всякий случай не встречается.
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        op = node.op
        # Защита от слишком больших степеней/чисел.
        if isinstance(op, ast.Pow):
            if isinstance(right, (int, float)) and abs(right) > 100:
                raise ValueError("слишком большая степень")
            result = _BIN_OPS[type(op)](left, right)
        else:
            result = _BIN_OPS[type(op)](left, right)
        _check_number(result)
        return result
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        value = _eval_node(node.operand)
        result = _UNARY_OPS[type(node.op)](value)
        _check_number(result)
        return result
    raise ValueError("неподдерживаемое выражение")


def _check_number(value: _Number) -> None:
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("некорректный результат")
        # Ограничение на слишком большие числа.
        if abs(value) > 1e15:
            raise ValueError("слишком большой результат")
    elif isinstance(value, int):
        if abs(value) > 10**15:
            raise ValueError("слишком большой результат")


def format_result(value: _Number) -> str:
    """Форматирует число для отображения: без лишнего .0."""

    if isinstance(value, float):
        if value.is_integer() and abs(value) <= 10**15:
            return str(int(value))
        # Убираем шум плавающей точки, но сохраняем значимые цифры.
        text = format(value, ".12g")
        return text
    return str(value)


def safe_calculate(query: str) -> str | None:
    """Возвращает строку результата или None, если выражение некорректно."""

    text = query.strip().replace(",", ".")
    if not looks_like_expression(text):
        return None
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        return None
    try:
        value = _eval_node(tree)
    except Exception:
        return None
    try:
        return format_result(value)
    except Exception:
        return None
