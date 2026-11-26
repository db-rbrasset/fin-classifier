"""
Condições de matching e seus combinadores lógicos.

Cada condição pode ser avaliada de dois jeitos:

- ``condition.matches(transaction)``: avaliação avulsa, sem normalizador
  (comportamento original da biblioteca).
- ``condition.compile(normalizer)``: devolve uma função ``(TransactionView) -> bool``
  com os termos já pré-normalizados. É o caminho usado pelo ``Classifier``:
  os termos são preparados uma vez e o texto de cada transação é normalizado
  uma única vez por campo (cache em ``TransactionView``).
"""

from __future__ import annotations

import math
import operator
import re
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from .models import Transaction

    Normalizer = Callable[[str], str]
    Matcher = Callable[["TransactionView"], bool]

DESCRIPTION = "description"


# ===== VIEW (cache de texto normalizado por transação) =====


class TransactionView:
    """
    Envolve uma ``Transaction`` durante a classificação e guarda o texto
    normalizado de cada campo, para que seja calculado uma única vez
    independentemente de quantas regras o consultem.
    """

    __slots__ = ("_cache", "_normalizer", "transaction")

    def __init__(self, transaction: Transaction, normalizer: Normalizer | None = None) -> None:
        self.transaction = transaction
        self._normalizer = normalizer
        self._cache: dict[tuple[str, bool], str] = {}

    def text(self, field: str = DESCRIPTION, fold: bool = True) -> str:
        """Texto do campo, normalizado (e em minúsculas se ``fold``)."""
        key = (field, fold)
        try:
            return self._cache[key]
        except KeyError:
            pass
        if fold:
            s = self.text(field, fold=False).lower()
        else:
            s = self.transaction.get_text(field)
            if self._normalizer is not None:
                s = self._normalizer(s)
        self._cache[key] = s
        return s

    def get(self, field: str) -> Any:
        return self.transaction.get(field)


def _prepare_term(term: str, normalizer: Normalizer | None, fold: bool) -> str:
    """Aplica ao termo da condição o mesmo tratamento aplicado ao texto."""
    if normalizer is not None:
        term = normalizer(term)
    return term.lower() if fold else term


def _is_null(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and not value.strip()


# ===== BASE =====


class Condition(ABC):
    """
    Classe base abstrata para condições de matching.
    Suporta operadores & (AND), | (OR) e ~ (NOT) para composição.

    Subclasses devem implementar ``describe`` e ``compile`` (preferível) ou ``matches``.
    """

    def matches(self, transaction: Transaction) -> bool:
        """
        Verifica se a transação atende a condição (sem normalizador).

        Args:
            transaction: Transação a ser verificada

        Returns:
            True se a condição é atendida, False caso contrário

        """
        fn = self.__dict__.get("_plain_matcher")
        if fn is None:
            fn = self.compile(None)
            self.__dict__["_plain_matcher"] = fn
        return fn(TransactionView(transaction))

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:  # noqa: ARG002
        """
        Prepara a condição para avaliação repetida.

        O padrão delega para ``matches`` (para condições customizadas que só
        implementam ``matches``); as condições da biblioteca sobrescrevem este método.
        """
        if type(self).matches is Condition.matches:
            msg = f"{type(self).__name__} deve implementar compile() ou matches()"
            raise NotImplementedError(msg)
        return lambda view: self.matches(view.transaction)

    @abstractmethod
    def describe(self) -> str:
        """
        Retorna uma descrição legível da condição.
        Útil para debugging e logging.
        """
        raise NotImplementedError

    def __and__(self, other: Condition) -> AndCondition:
        """Operador & para combinar condições com AND lógico"""
        checked: object = other  # validação em tempo de execução (o tipo estático não garante)
        if not isinstance(checked, Condition):
            msg = f"Cannot combine Condition with {type(other)}"
            raise TypeError(msg)
        return AndCondition(self, other)

    def __or__(self, other: Condition) -> OrCondition:
        """Operador | para combinar condições com OR lógico"""
        checked: object = other  # validação em tempo de execução (o tipo estático não garante)
        if not isinstance(checked, Condition):
            msg = f"Cannot combine Condition with {type(other)}"
            raise TypeError(msg)
        return OrCondition(self, other)

    def __invert__(self) -> NotCondition:
        """Operador ~ para negação lógica"""
        return NotCondition(self)

    def __repr__(self) -> str:
        return f"<{type(self).__name__}: {self.describe()}>"


# ===== LOGICAL OPERATORS =====


def _flatten(cond: Condition, kind: type[AndCondition | OrCondition]) -> list[Condition]:
    out: list[Condition] = []
    stack = [cond]
    while stack:
        c = stack.pop()
        if type(c) is kind:
            stack.append(c.right)
            stack.append(c.left)
        else:
            out.append(c)
    return out


class AndCondition(Condition):
    """Condição composta que requer ambas subcondições sejam verdadeiras"""

    def __init__(self, left: Condition, right: Condition):
        self.left = left
        self.right = right

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:
        parts = tuple(c.compile(normalizer) for c in _flatten(self, AndCondition))
        if len(parts) == 2:  # noqa: PLR2004
            a, b = parts
            return lambda v: a(v) and b(v)

        def match_all(v: TransactionView) -> bool:
            for p in parts:  # noqa: SIM110 - loop explícito é mais rápido que all(genexpr)
                if not p(v):
                    return False
            return True

        return match_all

    def describe(self) -> str:
        return f"({self.left.describe()} AND {self.right.describe()})"


class OrCondition(Condition):
    """Condição composta que requer pelo menos uma subcondição seja verdadeira"""

    def __init__(self, left: Condition, right: Condition):
        self.left = left
        self.right = right

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:
        parts = tuple(c.compile(normalizer) for c in _flatten(self, OrCondition))
        if len(parts) == 2:  # noqa: PLR2004
            a, b = parts
            return lambda v: a(v) or b(v)

        def match_any(v: TransactionView) -> bool:
            for p in parts:  # noqa: SIM110
                if p(v):
                    return True
            return False

        return match_any

    def describe(self) -> str:
        return f"({self.left.describe()} OR {self.right.describe()})"


class NotCondition(Condition):
    """Condição que inverte o resultado de outra condição"""

    def __init__(self, condition: Condition):
        self.condition = condition

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:
        inner = self.condition.compile(normalizer)
        return lambda v: not inner(v)

    def describe(self) -> str:
        return f"NOT ({self.condition.describe()})"


# ===== TEXT CONDITIONS =====


class TextCondition(Condition):
    """
    Condição base para verificações de texto.
    Case-insensitive por padrão. ``field`` define qual campo da transação é
    testado (padrão: ``description``).
    """

    _label = "text"

    def __init__(self, *terms: str, case_sensitive: bool = False, field: str = DESCRIPTION):
        if not terms:
            msg = "Pelo menos um termo deve ser fornecido"
            raise ValueError(msg)

        self.terms = terms
        self.case_sensitive = case_sensitive
        self.field = field

    def _prepared(self, normalizer: Normalizer | None) -> tuple[str, ...]:
        fold = not self.case_sensitive
        return tuple(_prepare_term(t, normalizer, fold) for t in self.terms)

    def _subject(self) -> str:
        return "text" if self.field == DESCRIPTION else f"field {self.field!r}"

    def _describe_terms(self, joiner: str) -> str:
        return f" {joiner} ".join(f'"{t}"' for t in self.terms)


class TextContainsAll(TextCondition):
    """Verifica se o texto contém TODOS os termos especificados (AND)"""

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:
        terms = self._prepared(normalizer)
        field, fold = self.field, not self.case_sensitive
        if len(terms) == 1:
            term = terms[0]
            return lambda v: term in v.text(field, fold)

        def contains_all(v: TransactionView) -> bool:
            s = v.text(field, fold)
            return all(t in s for t in terms)

        return contains_all

    def describe(self) -> str:
        return f"{self._subject()} contains all: {self._describe_terms('AND')}"


class TextContainsAny(TextCondition):
    """Verifica se o texto contém PELO MENOS UM dos termos especificados (OR)"""

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:
        terms = self._prepared(normalizer)
        field, fold = self.field, not self.case_sensitive

        def contains_any(v: TransactionView) -> bool:
            s = v.text(field, fold)
            return any(t in s for t in terms)

        return contains_any

    def describe(self) -> str:
        return f"{self._subject()} contains any: {self._describe_terms('OR')}"


class TextStartsWith(TextCondition):
    """Verifica se o texto começa com algum dos termos especificados"""

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:
        terms = self._prepared(normalizer)
        field, fold = self.field, not self.case_sensitive
        return lambda v: v.text(field, fold).startswith(terms)

    def describe(self) -> str:
        return f"{self._subject()} starts with: {self._describe_terms('OR')}"


class TextEndsWith(TextCondition):
    """Verifica se o texto termina com algum dos termos especificados"""

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:
        terms = self._prepared(normalizer)
        field, fold = self.field, not self.case_sensitive
        return lambda v: v.text(field, fold).endswith(terms)

    def describe(self) -> str:
        return f"{self._subject()} ends with: {self._describe_terms('OR')}"


class TextEquals(TextCondition):
    """Verifica se o texto é exatamente igual a algum dos termos"""

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:
        terms = frozenset(self._prepared(normalizer))
        field, fold = self.field, not self.case_sensitive
        return lambda v: v.text(field, fold) in terms

    def describe(self) -> str:
        return f"{self._subject()} equals: {self._describe_terms('OR')}"


class TextMatches(Condition):
    """
    Verifica se o texto casa com uma expressão regular (``re.search``).

    Quando o classificador tem normalizador, o regex roda sobre o texto
    **normalizado** (com ``normalizar_ptbr``: maiúsculo, sem acento, mojibake
    corrigido). O padrão em si não é normalizado — escreva-o sem acentos.
    """

    def __init__(self, pattern: str | re.Pattern[str], flags: int = re.IGNORECASE, field: str = DESCRIPTION):
        self.regex = pattern if isinstance(pattern, re.Pattern) else re.compile(pattern, flags)
        self.field = field

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:  # noqa: ARG002
        search = self.regex.search
        field = self.field
        return lambda v: search(v.text(field, fold=False)) is not None

    def describe(self) -> str:
        subject = "text" if self.field == DESCRIPTION else f"field {self.field!r}"
        return f"{subject} matches regex: /{self.regex.pattern}/"


# ===== FIELD CONDITIONS =====


class FieldIn(Condition):
    """Verifica se o valor de um campo é igual a algum dos valores dados"""

    def __init__(self, name: str, *values: Any, case_sensitive: bool = False):
        if not values:
            msg = "Pelo menos um valor deve ser fornecido"
            raise ValueError(msg)
        self.name = name
        self.values = values
        self.case_sensitive = case_sensitive

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:
        fold = not self.case_sensitive
        str_values = frozenset(_prepare_term(v, normalizer, fold) for v in self.values if isinstance(v, str))
        other_values = tuple(v for v in self.values if not isinstance(v, str))
        name = self.name

        def field_in(v: TransactionView) -> bool:
            value = v.get(name)
            if isinstance(value, str):
                return v.text(name, fold) in str_values
            return any(value == o for o in other_values)

        return field_in

    def describe(self) -> str:
        values = " OR ".join(repr(v) for v in self.values)
        return f"field {self.name!r} equals: {values}"


class FieldIsNull(Condition):
    """Verifica se o campo está vazio (ausente, None, NaN ou string em branco)"""

    def __init__(self, name: str):
        self.name = name

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:  # noqa: ARG002
        name = self.name
        return lambda v: _is_null(v.get(name))

    def describe(self) -> str:
        return f"field {self.name!r} is null"


class FieldCompare(Condition):
    """Compara o valor de um campo (data, número...) com um valor fixo"""

    def __init__(self, name: str, value: Any, op: Callable[[Any, Any], bool], op_name: str):
        self.name = name
        self.value = value
        self.op = op
        self.op_name = op_name

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:  # noqa: ARG002
        name, value, op = self.name, self.value, self.op

        def compare(v: TransactionView) -> bool:
            current = v.get(name)
            if _is_null(current):
                return False
            try:
                return bool(op(current, value))
            except TypeError:
                return False

        return compare

    def describe(self) -> str:
        return f"field {self.name!r} {self.op_name} {self.value!r}"


# ===== AMOUNT CONDITIONS =====


class AmountCondition(Condition):
    """Condição base para verificações de valor"""

    def __init__(self, value: float, op: Callable[[float, float], bool], op_name: str):
        self.value = value
        self.op = op
        self.op_name = op_name

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:  # noqa: ARG002
        op, value = self.op, self.value
        return lambda v: op(v.transaction.amount, value)

    def describe(self) -> str:
        return f"amount {self.op_name} {self.value}"


class AmountGreaterThan(AmountCondition):
    """Verifica se o valor é maior que o especificado"""

    def __init__(self, value: float):
        super().__init__(value, operator.gt, ">")


class AmountLessThan(AmountCondition):
    """Verifica se o valor é menor que o especificado"""

    def __init__(self, value: float):
        super().__init__(value, operator.lt, "<")


class AmountGreaterOrEqual(AmountCondition):
    """Verifica se o valor é maior ou igual ao especificado"""

    def __init__(self, value: float):
        super().__init__(value, operator.ge, ">=")


class AmountLessOrEqual(AmountCondition):
    """Verifica se o valor é menor ou igual ao especificado"""

    def __init__(self, value: float):
        super().__init__(value, operator.le, "<=")


class AmountEquals(AmountCondition):
    """Verifica se o valor é exatamente igual ao especificado"""

    def __init__(self, value: float, tolerance: float = 0.01):
        self.tolerance = tolerance
        super().__init__(value, lambda a, b: abs(a - b) < tolerance, "==")

    def describe(self) -> str:
        return f"amount == {self.value} (±{self.tolerance})"


class AmountBetween(Condition):
    """Verifica se o valor está entre dois valores (inclusive)"""

    def __init__(self, min_value: float, max_value: float):
        if min_value > max_value:
            msg = "min_value deve ser menor ou igual a max_value"
            raise ValueError(msg)
        self.min_value = min_value
        self.max_value = max_value

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:  # noqa: ARG002
        lo, hi = self.min_value, self.max_value
        return lambda v: lo <= v.transaction.amount <= hi

    def describe(self) -> str:
        return f"amount between {self.min_value} and {self.max_value}"


class AmountPositive(Condition):
    """Verifica se o valor é positivo"""

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:  # noqa: ARG002
        return lambda v: v.transaction.amount > 0

    def describe(self) -> str:
        return "amount > 0 (positive)"


class AmountNegative(Condition):
    """Verifica se o valor é negativo"""

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:  # noqa: ARG002
        return lambda v: v.transaction.amount < 0

    def describe(self) -> str:
        return "amount < 0 (negative)"


# ===== ALWAYS TRUE CONDITION =====


class AlwaysTrue(Condition):
    """Condição que sempre retorna True - útil para fallback"""

    def compile(self, normalizer: Normalizer | None = None) -> Matcher:  # noqa: ARG002
        return lambda _v: True

    def describe(self) -> str:
        return "always true (fallback)"


# ===== NAMESPACES (DSL) =====


class Text:
    """
    Namespace para condições de texto.

    Todas aceitam ``field=`` para testar um campo específico da transação
    (ex.: ``field="desc_extrato"``) em vez de ``description``.
    """

    @staticmethod
    def contains(*terms: str, case_sensitive: bool = False, field: str = DESCRIPTION) -> TextContainsAll:
        """
        Verifica se o texto contém TODOS os termos (AND lógico).

        Example:
            Text.contains("banco", "brasil")  # Ambos devem estar presentes

        """
        return TextContainsAll(*terms, case_sensitive=case_sensitive, field=field)

    @staticmethod
    def any_of(*terms: str, case_sensitive: bool = False, field: str = DESCRIPTION) -> TextContainsAny:
        """
        Verifica se o texto contém QUALQUER um dos termos (OR lógico).

        Example:
            Text.any_of("cri", "deb", "lci")  # Qualquer um deve estar presente

        """
        return TextContainsAny(*terms, case_sensitive=case_sensitive, field=field)

    @staticmethod
    def starts_with(*terms: str, case_sensitive: bool = False, field: str = DESCRIPTION) -> TextStartsWith:
        """Verifica se o texto começa com algum dos termos"""
        return TextStartsWith(*terms, case_sensitive=case_sensitive, field=field)

    @staticmethod
    def ends_with(*terms: str, case_sensitive: bool = False, field: str = DESCRIPTION) -> TextEndsWith:
        """Verifica se o texto termina com algum dos termos"""
        return TextEndsWith(*terms, case_sensitive=case_sensitive, field=field)

    @staticmethod
    def equals(*terms: str, case_sensitive: bool = False, field: str = DESCRIPTION) -> TextEquals:
        """Verifica se o texto é exatamente igual a algum dos termos"""
        return TextEquals(*terms, case_sensitive=case_sensitive, field=field)

    @staticmethod
    def matches(pattern: str | re.Pattern[str], flags: int = re.IGNORECASE, field: str = DESCRIPTION) -> TextMatches:
        r"""
        Verifica se o texto casa com o regex (``re.search``).

        Example:
            Text.matches(r"\bCUPOM\b.*\b[0-9]{2}[A-Z][0-9]{7}\b")

        """
        return TextMatches(pattern, flags=flags, field=field)


class Amount:
    """Namespace para condições de valor"""

    @staticmethod
    def gt(value: float) -> AmountGreaterThan:
        """Maior que (>)"""
        return AmountGreaterThan(value)

    @staticmethod
    def lt(value: float) -> AmountLessThan:
        """Menor que (<)"""
        return AmountLessThan(value)

    @staticmethod
    def gte(value: float) -> AmountGreaterOrEqual:
        """Maior ou igual (>=)"""
        return AmountGreaterOrEqual(value)

    @staticmethod
    def lte(value: float) -> AmountLessOrEqual:
        """Menor ou igual (<=)"""
        return AmountLessOrEqual(value)

    @staticmethod
    def eq(value: float, tolerance: float = 0.01) -> AmountEquals:
        """Igual (==) com tolerância"""
        return AmountEquals(value, tolerance)

    @staticmethod
    def between(min_value: float, max_value: float) -> AmountBetween:
        """Entre dois valores (inclusivo)"""
        return AmountBetween(min_value, max_value)

    @staticmethod
    def positive() -> AmountPositive:
        """Valor positivo (> 0)"""
        return AmountPositive()

    @staticmethod
    def negative() -> AmountNegative:
        """Valor negativo (< 0)"""
        return AmountNegative()


class Field:
    """
    Condições sobre um campo arbitrário da transação (``context``).

    Example:
        Field("fundo").equals("FUNDO1", "FUNDO2")
        Field("fonte").any_of("ambas", "agrupado")
        Field("desc_extrato").contains("CUPOM")
        Field("dt").gte(date(2026, 1, 1))

    """

    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name = name

    def equals(self, *values: Any, case_sensitive: bool = False) -> FieldIn:
        """Valor igual a algum dos valores (strings comparadas após normalização)."""
        return FieldIn(self.name, *values, case_sensitive=case_sensitive)

    def any_of(self, *values: Any, case_sensitive: bool = False) -> FieldIn:
        """Sinônimo de ``equals``."""
        return FieldIn(self.name, *values, case_sensitive=case_sensitive)

    def contains(self, *terms: str, case_sensitive: bool = False) -> TextContainsAll:
        """Texto do campo contém TODOS os termos."""
        return TextContainsAll(*terms, case_sensitive=case_sensitive, field=self.name)

    def contains_any(self, *terms: str, case_sensitive: bool = False) -> TextContainsAny:
        """Texto do campo contém QUALQUER um dos termos."""
        return TextContainsAny(*terms, case_sensitive=case_sensitive, field=self.name)

    def matches(self, pattern: str | re.Pattern[str], flags: int = re.IGNORECASE) -> TextMatches:
        """Texto do campo casa com o regex."""
        return TextMatches(pattern, flags=flags, field=self.name)

    def is_null(self) -> FieldIsNull:
        """Campo ausente, None, NaN ou string em branco."""
        return FieldIsNull(self.name)

    def gt(self, value: Any) -> FieldCompare:
        return FieldCompare(self.name, value, operator.gt, ">")

    def gte(self, value: Any) -> FieldCompare:
        return FieldCompare(self.name, value, operator.ge, ">=")

    def lt(self, value: Any) -> FieldCompare:
        return FieldCompare(self.name, value, operator.lt, "<")

    def lte(self, value: Any) -> FieldCompare:
        return FieldCompare(self.name, value, operator.le, "<=")

    def between(self, min_value: Any, max_value: Any) -> AndCondition:
        return self.gte(min_value) & self.lte(max_value)
