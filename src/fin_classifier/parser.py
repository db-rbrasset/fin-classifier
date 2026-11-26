r"""
Sintaxe textual para escrever condições em uma única célula do Excel.

Exemplo::

    contains:COMPRA COM REVENDA & ~contains:LIQUIDACAO & positive

vira ``Text.contains("COMPRA COM REVENDA") & ~Text.contains("LIQUIDACAO") & Amount.positive()``.

Gramática
---------
- Operadores: ``&`` (E), ``|`` (OU), ``~`` (NÃO) e parênteses. Precedência: ``~`` > ``&`` > ``|``.
- Átomo: ``palavra[@campo][:argumentos]``.
- Argumentos separados por vírgula. Use aspas (``"..."`` ou ``'...'``) quando o
  termo tiver ``&``, ``|``, vírgula ou parênteses desbalanceados.
- ``@campo`` escolhe o campo testado (padrão: ``description``),
  ex.: ``contains@desc_extrato:CUPOM``.

Palavras-chave (sem diferenciar maiúsculas/minúsculas)
------------------------------------------------------
Texto:  ``contains`` (todos os termos), ``any`` / ``any_of`` (qualquer termo),
        ``starts`` / ``starts_with``, ``ends`` / ``ends_with``, ``equals``,
        ``regex`` / ``matches`` (o argumento inteiro é o padrão; use aspas se tiver ``|``).
Valor:  ``positive`` / ``credit`` / ``C``, ``negative`` / ``debit`` / ``D``,
        ``gt``, ``gte``, ``lt``, ``lte``, ``eq``, ``between:min,max``
        (decimais com ponto: ``gt:1000.50``).
Campo:  ``field:nome=v1,v2`` (igual a algum valor), ``null:nome`` (campo vazio).
Outros: ``always`` / ``true``.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .conditions import DESCRIPTION, AlwaysTrue, Amount, Condition, Field, Text

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["ConditionSyntaxError", "parse_condition"]


class ConditionSyntaxError(ValueError):
    """Erro de sintaxe em uma condição textual."""

    def __init__(self, message: str, expr: str, pos: int) -> None:
        pointer = " " * pos + "^"
        super().__init__(f"{message} (posição {pos})\n  {expr}\n  {pointer}")
        self.expr = expr
        self.pos = pos


_KEYWORD_RE = re.compile(r"[A-Za-z_]+")
_FIELD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _to_float(raw: str, keyword: str) -> float:
    try:
        return float(raw.replace("_", ""))
    except ValueError:
        msg = f"'{keyword}' espera um número (use ponto como separador decimal), recebeu {raw!r}"
        raise ValueError(msg) from None


def _one(args: list[str], keyword: str) -> str:
    if len(args) != 1:
        msg = f"'{keyword}' espera exatamente 1 argumento, recebeu {len(args)}"
        raise ValueError(msg)
    return args[0]


def _none(args: list[str], keyword: str) -> None:
    if args:
        msg = f"'{keyword}' não aceita argumentos"
        raise ValueError(msg)


def _text_builders() -> dict[str, Callable[..., Condition]]:
    return {
        "contains": Text.contains,
        "any": Text.any_of,
        "any_of": Text.any_of,
        "starts": Text.starts_with,
        "starts_with": Text.starts_with,
        "ends": Text.ends_with,
        "ends_with": Text.ends_with,
        "equals": Text.equals,
    }


_TEXT = _text_builders()
_AMOUNT_1 = {"gt": Amount.gt, "gte": Amount.gte, "lt": Amount.lt, "lte": Amount.lte, "eq": Amount.eq}
_POSITIVE = {"positive", "credit", "credito", "c"}
_NEGATIVE = {"negative", "debit", "debito", "d"}
_REGEX = {"regex", "matches"}


class _Parser:
    def __init__(self, expr: str) -> None:
        self.expr = expr
        self.pos = 0

    # --- utilitários ---
    def error(self, message: str, pos: int | None = None) -> ConditionSyntaxError:
        return ConditionSyntaxError(message, self.expr, self.pos if pos is None else pos)

    def skip_ws(self) -> None:
        while self.pos < len(self.expr) and self.expr[self.pos].isspace():
            self.pos += 1

    def peek(self) -> str:
        self.skip_ws()
        return self.expr[self.pos] if self.pos < len(self.expr) else ""

    # --- gramática ---
    def parse(self) -> Condition:
        if not self.expr.strip():
            raise self.error("condição vazia", 0)
        cond = self.parse_or()
        if self.peek():
            raise self.error(f"caractere inesperado {self.peek()!r}")
        return cond

    def parse_or(self) -> Condition:
        cond = self.parse_and()
        while self.peek() == "|":
            self.pos += 1
            cond = cond | self.parse_and()
        return cond

    def parse_and(self) -> Condition:
        cond = self.parse_unary()
        while self.peek() == "&":
            self.pos += 1
            cond = cond & self.parse_unary()
        return cond

    def parse_unary(self) -> Condition:
        ch = self.peek()
        if ch == "~":
            self.pos += 1
            return ~self.parse_unary()
        if ch == "(":
            self.pos += 1
            cond = self.parse_or()
            if self.peek() != ")":
                raise self.error("')' esperado")
            self.pos += 1
            return cond
        return self.parse_atom()

    def parse_atom(self) -> Condition:
        start = self.pos
        m = _KEYWORD_RE.match(self.expr, self.pos)
        if not m:
            raise self.error("palavra-chave esperada (ex.: contains, positive)")
        keyword = m.group(0).lower()
        self.pos = m.end()

        field = DESCRIPTION
        if self.pos < len(self.expr) and self.expr[self.pos] == "@":
            fm = _FIELD_RE.match(self.expr, self.pos + 1)
            if not fm:
                raise self.error("nome de campo esperado após '@'", self.pos + 1)
            field = fm.group(0)
            self.pos = fm.end()

        raw_args: str | None = None
        self.skip_ws()
        if self.pos < len(self.expr) and self.expr[self.pos] == ":":
            self.pos += 1
            raw_args = self.read_raw_args()

        try:
            return self.build(keyword, field, raw_args)
        except ConditionSyntaxError:
            raise
        except ValueError as e:
            raise self.error(str(e), start) from None

    def read_raw_args(self) -> str:
        """Lê até o próximo &, | ou ) de nível superior (fora de aspas/parênteses)."""
        depth = 0
        quote = ""
        start = self.pos
        while self.pos < len(self.expr):
            ch = self.expr[self.pos]
            if quote:
                if ch == quote:
                    quote = ""
            elif ch in "\"'":
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    break
                depth -= 1
            elif ch in "&|" and depth == 0:
                break
            self.pos += 1
        if quote:
            raise self.error("aspas não fechadas", start)
        return self.expr[start : self.pos]

    # --- construção ---
    @staticmethod
    def split_args(raw: str) -> list[str]:
        args: list[str] = []
        buf: list[str] = []
        quote = ""
        quoted = False
        for ch in raw:
            if quote:
                if ch == quote:
                    quote = ""
                else:
                    buf.append(ch)
            elif ch in "\"'":
                quote = ch
                quoted = True
            elif ch == ",":
                args.append("".join(buf) if quoted else "".join(buf).strip())
                buf, quoted = [], False
            else:
                buf.append(ch)
        last = "".join(buf) if quoted else "".join(buf).strip()
        if last or quoted or args:
            args.append(last)
        return args

    @staticmethod
    def unquote(raw: str) -> str:
        s = raw.strip()
        if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":  # noqa: PLR2004
            return s[1:-1]
        return s

    def build(self, keyword: str, field: str, raw_args: str | None) -> Condition:  # noqa: PLR0911, PLR0912
        if keyword in _REGEX:
            if raw_args is None or not raw_args.strip():
                msg = f"'{keyword}' exige um padrão"
                raise ValueError(msg)
            try:
                return Text.matches(self.unquote(raw_args), field=field)
            except re.error as e:
                msg = f"regex inválido: {e}"
                raise ValueError(msg) from None

        args = self.split_args(raw_args) if raw_args is not None else []

        if keyword in _TEXT:
            if not args or any(a == "" for a in args):
                msg = f"'{keyword}' exige pelo menos um termo não vazio"
                raise ValueError(msg)
            return _TEXT[keyword](*args, field=field)

        if field != DESCRIPTION:
            msg = f"'@campo' só é aceito em condições de texto, não em '{keyword}'"
            raise ValueError(msg)

        if keyword in _POSITIVE:
            _none(args, keyword)
            return Amount.positive()
        if keyword in _NEGATIVE:
            _none(args, keyword)
            return Amount.negative()
        if keyword in _AMOUNT_1:
            return _AMOUNT_1[keyword](_to_float(_one(args, keyword), keyword))
        if keyword == "between":
            if len(args) != 2:  # noqa: PLR2004
                msg = "'between' espera 2 argumentos: between:min,max"
                raise ValueError(msg)
            return Amount.between(_to_float(args[0], keyword), _to_float(args[1], keyword))
        if keyword in {"always", "true"}:
            _none(args, keyword)
            return AlwaysTrue()
        if keyword == "field":
            return self.build_field(args)
        if keyword == "null":
            return Field(_one(args, keyword)).is_null()

        msg = f"palavra-chave desconhecida: {keyword!r}"
        raise ValueError(msg)

    @staticmethod
    def build_field(args: list[str]) -> Condition:
        if not args or "=" not in args[0]:
            msg = "'field' espera field:nome=valor1,valor2"
            raise ValueError(msg)
        name, first = args[0].split("=", 1)
        name = name.strip()
        values = [first.strip(), *args[1:]]
        if not name or any(v == "" for v in values):
            msg = "'field' espera field:nome=valor1,valor2 (sem valores vazios)"
            raise ValueError(msg)
        return Field(name).equals(*values)


def parse_condition(expr: str) -> Condition:
    """
    Converte uma condição textual em ``Condition``.

    Example:
        >>> parse_condition("contains:COMPRA COM REVENDA & ~contains:LIQUIDACAO & positive").describe()
        '((text contains all: "COMPRA COM REVENDA" AND NOT (text contains all: "LIQUIDACAO")) AND amount > 0 (positive))'

    Raises:
        ConditionSyntaxError: se a expressão for inválida (mensagem indica a posição).

    """
    return _Parser(expr).parse()
