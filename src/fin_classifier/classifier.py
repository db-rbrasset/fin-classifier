from __future__ import annotations

import logging
import math
from functools import lru_cache
from typing import TYPE_CHECKING, Any, ClassVar

from .conditions import DESCRIPTION, AlwaysTrue, Amount, Condition, Text, TransactionView
from .models import ClassificationResult, Transaction
from .parser import parse_condition

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from .conditions import Matcher, Normalizer

logger = logging.getLogger(__name__)

FALLBACK_PRIORITY = 999
DEFAULT_FALLBACK_NAME = "nao_classificado"


class Rule:
    """
    Representa uma regra de classificação.

    Uma regra combina uma ou mais condições que determinam se uma
    transação deve ser classificada em determinada categoria.

    Args:
        condition: Condição da regra (``None`` = sempre verdadeira).
        name: Nome da regra (retornado em ``ClassificationResult.rule_name``).
        priority: Menor valor = avaliada primeiro.
        meta: Dados arbitrários devolvidos intactos em ``ClassificationResult.meta``.
        category: Categoria retornada; padrão = ``name``.

    Em subclasses de ``BaseClassifier``, ``name``/``category``/``priority`` são
    preenchidos automaticamente a partir do nome do atributo e da ordem de definição.

    """

    def __init__(
        self,
        condition: Condition | None = None,
        *,
        name: str | None = None,
        priority: int | None = None,
        meta: Mapping[str, Any] | None = None,
        category: str | None = None,
    ):
        self.condition: Condition = condition if condition is not None else AlwaysTrue()
        self.name: str | None = name
        self.category: str | None = category if category is not None else name
        self.priority: int | None = priority
        self.meta: dict[str, Any] | None = dict(meta) if meta is not None else None
        self._validated = False

    def matches(self, transaction: Transaction) -> bool:
        """Verifica se a transação atende à condição da regra"""
        try:
            return self.condition.matches(transaction)
        except Exception:
            # Loga o erro mas não quebra o fluxo
            logger.exception("Erro ao avaliar regra %s", self.name or self.category)
            return False

    def describe(self) -> str:
        """Retorna descrição legível da regra"""
        return f"Rule(category={self.category}, priority={self.priority}, condition={self.condition.describe()})"

    def validate(self) -> None:
        """Valida que a regra está propriamente configurada"""
        if self.category is None:
            msg = "Regra deve ter uma categoria definida"
            raise ValueError(msg)
        if self.priority is None:
            msg = "Regra deve ter uma prioridade definida"
            raise ValueError(msg)
        self._validated = True

    def __repr__(self) -> str:
        name = f"name={self.name!r}, " if self.name is not None and self.name != self.category else ""
        return f"Rule({name}category={self.category!r}, priority={self.priority})"


# ===== METACLASS =====


class ClassifierMeta(type):
    """
    Metaclass que:
    1. Identifica atributos que são Rules (prefixo __)
    2. Extrai nome da categoria do nome do atributo
    3. Atribui prioridade baseada na ordem de definição
    4. Cria lista ordenada de regras
    """

    def __new__(mcs, name: str, bases: tuple[type, ...], namespace: dict[str, Any], **_: Any) -> ClassifierMeta:
        rules: list[Rule] = []

        # Itera sobre atributos da classe
        for attr_name, attr_value in list(namespace.items()):
            # Identifica Rules com prefixo __
            if isinstance(attr_value, Rule) and attr_name.startswith("_" + name + "__"):
                # Extrai nome limpo (remove name mangling)
                clean_name = attr_name.split("__", 1)[1]

                # Configura a regra
                attr_value.category = clean_name
                if attr_value.name is None:
                    attr_value.name = clean_name
                attr_value.priority = len(rules)
                attr_value.validate()

                rules.append(attr_value)

        # Adiciona lista de regras ordenadas ao namespace
        namespace["_rules"] = rules

        # Cria a classe
        return super().__new__(mcs, name, bases, namespace)


# ===== BASE CLASSIFIER (API declarativa original) =====


class BaseClassifier(metaclass=ClassifierMeta):
    """
    Classe base para definir classificadores de transações.

    Para criar um classificador:
    1. Herde desta classe
    2. Defina regras como atributos privados (__nome_da_categoria)
    3. Use operadores &, |, ~ para compor condições

    Para regras criadas em tempo de execução (ex.: tabela do Excel), use ``Classifier``.

    Example:
        class MeuClassificador(BaseClassifier):
            __salario = Rule(
                Text.any_of("salario", "vencimento") & Amount.positive()
            )
            __despesa = Rule(
                Text.contains("custo") & Amount.negative()
            )

    """

    _rules: ClassVar[list[Rule]] = []

    @classmethod
    def classify(cls, transaction: Transaction) -> ClassificationResult:
        """
        Classifica uma transação baseada nas regras definidas.

        Args:
            transaction: Transação a ser classificada

        Returns:
            ClassificationResult com a categoria e metadados

        Raises:
            ValueError: Se não houver regras definidas

        """
        if not cls._rules:
            msg = f"{cls.__name__} não possui regras definidas"
            raise ValueError(msg)

        # Itera pelas regras em ordem de prioridade
        for rule in cls._rules:
            if rule.matches(transaction):
                return ClassificationResult(
                    category=rule.category,  # type: ignore[arg-type]
                    priority=rule.priority,  # type: ignore[arg-type]
                    rule_name=rule.category,  # type: ignore[arg-type]
                    matched_conditions=[rule.condition.describe()],
                    meta=dict(rule.meta) if rule.meta is not None else None,
                )

        # Fallback (não deveria acontecer se houver regra com AlwaysTrue)
        return ClassificationResult(
            category="não_classificado",
            priority=FALLBACK_PRIORITY,
            rule_name="fallback",
            confidence=0.0,
            is_fallback=True,
        )

    @classmethod
    def classify_batch(cls, transactions: list[Transaction]) -> list[ClassificationResult]:
        """Classifica múltiplas transações"""
        return [cls.classify(trans) for trans in transactions]

    @classmethod
    def get_rules(cls) -> list[Rule]:
        """Retorna lista de regras definidas"""
        return cls._rules.copy()

    @classmethod
    def describe_rules(cls) -> str:
        """Retorna descrição legível de todas as regras"""
        lines = [f"\n{cls.__name__} - Regras de Classificação:\n"]
        lines.append("=" * 80)

        for rule in cls._rules:
            lines.append(f"\nPrioridade {rule.priority}: {rule.category}")
            lines.append(f"  Condição: {rule.condition.describe()}")

        lines.append("\n" + "=" * 80)
        return "\n".join(lines)


# ===== CLASSIFIER (regras em tempo de execução) =====


class _CompiledRule:
    __slots__ = ("category", "description", "matcher", "meta", "name", "priority", "rule")

    def __init__(self, rule: Rule, name: str, priority: int, matcher: Matcher) -> None:
        self.rule = rule
        self.name = name
        self.category = rule.category if rule.category is not None else name
        self.priority = priority
        self.meta = rule.meta
        self.matcher = matcher
        self.description = rule.condition.describe()


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and not value.strip()


def _clean(value: Any) -> Any:
    """Células vazias do Excel/pandas (NaN, "") viram None; strings perdem espaços nas pontas."""
    if _is_blank(value):
        return None
    return value.strip() if isinstance(value, str) else value


_CREDIT = {"C", "CREDITO", "CRÉDITO", "CREDIT", "+"}
_DEBIT = {"D", "DEBITO", "DÉBITO", "DEBIT", "-"}


class Classifier:
    """
    Classificador com regras definidas em tempo de execução.

    As regras são avaliadas em ordem crescente de ``priority`` (empates mantêm a
    ordem da lista; regras sem prioridade vão para o final, na ordem da lista).
    A primeira que casar vence.

    Args:
        rules: Regras a aplicar.
        normalizer: Função aplicada ao texto da transação **e** aos termos das
            condições antes de comparar (ex.: ``normalizar_ptbr``). O resultado é
            cacheado por string.
        fallback: Regra usada quando nenhuma casa (sua condição é ignorada).
            ``None`` → categoria ``"nao_classificado"`` sem ``meta``.

    Example:
        clf = Classifier(
            [Rule(Text.contains("pagamento de juros de rf") & Amount.positive(),
                  name="juros_rf", priority=2,
                  meta={"tipo": "juros", "natureza": "evento_ativo"})],
            normalizer=normalizar_ptbr,
            fallback=Rule(name="nao_classificado"),
        )
        res = clf.classify(Transaction("Pagamento de Juros de RF", 100.0))
        res.rule_name, res.priority, res.meta

    """

    def __init__(
        self,
        rules: Iterable[Rule],
        *,
        normalizer: Normalizer | None = None,
        fallback: Rule | None = None,
        cache_size: int = 65536,
    ) -> None:
        self._rules: list[Rule] = list(rules)
        self.fallback = fallback
        # Cacheia o normalizador (descrições se repetem muito), a menos que já seja cacheado.
        self._normalizer: Normalizer | None = normalizer
        if normalizer is not None and cache_size and not hasattr(normalizer, "cache_info"):
            self._normalizer = lru_cache(maxsize=cache_size)(normalizer)
        self.normalizer = normalizer

        order = sorted(
            range(len(self._rules)),
            key=lambda i: (self._rules[i].priority is None, self._rules[i].priority or 0, i),
        )
        self._compiled: list[_CompiledRule] = []
        for i in order:
            rule = self._rules[i]
            name = rule.name or rule.category or f"rule_{i}"
            priority = rule.priority if rule.priority is not None else i
            self._compiled.append(_CompiledRule(rule, name, priority, rule.condition.compile(self._normalizer)))

        if fallback is not None:
            fb_name = fallback.name or fallback.category or DEFAULT_FALLBACK_NAME
            fb_category = fallback.category or fb_name
            fb_priority = fallback.priority if fallback.priority is not None else FALLBACK_PRIORITY
            fb_meta = fallback.meta
        else:
            fb_name = fb_category = DEFAULT_FALLBACK_NAME
            fb_priority = FALLBACK_PRIORITY
            fb_meta = None
        self._fb = (fb_name, fb_category, fb_priority, fb_meta)

    # --- construção a partir de tabela ---

    @classmethod
    def from_records(
        cls,
        records: Iterable[Mapping[str, Any]] | Any,
        *,
        normalizer: Normalizer | None = None,
        fallback: Rule | None = None,
        pattern_key: str = "padrao",
        condition_key: str = "condicao",
        direction_key: str = "sentido",
        priority_key: str = "prioridade",
        name_key: str = "nome",
        category_key: str = "tipo",
        text_field: str = DESCRIPTION,
    ) -> Classifier:
        """
        Cria um classificador a partir de linhas de uma tabela (ex.: ``regras_lancamentos``).

        Para cada registro:

        - ``condicao`` preenchida → ``parse_condition(condicao)``; senão
          ``padrao`` → ``Text.contains(padrao)``;
        - ``sentido``: ``C`` → ``Amount.positive()``, ``D`` → ``Amount.negative()``,
          vazio → sem condição de valor (combinado com ``&``);
        - ``prioridade`` → ``priority``;
        - ``nome`` (se existir) → nome da regra; senão o próprio padrão/condição;
        - ``tipo`` (se existir) → ``category``;
        - todas as colunas exceto padrao/condicao/sentido/prioridade/nome → ``meta``
          (células vazias/NaN viram ``None``).

        Linhas totalmente vazias são ignoradas. Aceita ``list[dict]`` ou um
        DataFrame (convertido com ``to_dict("records")``).

        Raises:
            ValueError: linha sem padrão/condição, sentido inválido ou condição mal escrita
                (a mensagem indica o número da linha, contando a partir de 1).

        """
        if hasattr(records, "to_dict") and not isinstance(records, dict):
            records = records.to_dict("records")

        structural = {pattern_key, condition_key, direction_key, priority_key, name_key}
        rules: list[Rule] = []
        for line, record in enumerate(records, start=1):
            if all(_is_blank(v) for v in record.values()):
                continue
            try:
                rules.append(
                    cls._rule_from_record(
                        record,
                        structural=structural,
                        pattern_key=pattern_key,
                        condition_key=condition_key,
                        direction_key=direction_key,
                        priority_key=priority_key,
                        name_key=name_key,
                        category_key=category_key,
                        text_field=text_field,
                    )
                )
            except ValueError as e:
                msg = f"Regra na linha {line} inválida: {e}"
                raise ValueError(msg) from e
        return cls(rules, normalizer=normalizer, fallback=fallback)

    @staticmethod
    def _rule_from_record(
        record: Mapping[str, Any],
        *,
        structural: set[str],
        pattern_key: str,
        condition_key: str,
        direction_key: str,
        priority_key: str,
        name_key: str,
        category_key: str,
        text_field: str,
    ) -> Rule:
        expr = _clean(record.get(condition_key))
        pattern = _clean(record.get(pattern_key))
        condition: Condition
        if expr is not None:
            condition = parse_condition(str(expr))
            label = str(expr)
        elif pattern is not None:
            condition = Text.contains(str(pattern), field=text_field)
            label = str(pattern)
        else:
            msg = f"preencha '{pattern_key}' ou '{condition_key}'"
            raise ValueError(msg)

        direction = _clean(record.get(direction_key))
        if direction is not None:
            d = str(direction).upper()
            if d in _CREDIT:
                condition &= Amount.positive()
            elif d in _DEBIT:
                condition &= Amount.negative()
            else:
                msg = f"'{direction_key}' deve ser C, D ou vazio, recebeu {direction!r}"
                raise ValueError(msg)

        raw_priority = _clean(record.get(priority_key))
        priority: int | None = None
        if raw_priority is not None:
            try:
                as_float = float(raw_priority)
            except (TypeError, ValueError):
                msg = f"'{priority_key}' deve ser numérica, recebeu {raw_priority!r}"
                raise ValueError(msg) from None
            if not as_float.is_integer():
                msg = f"'{priority_key}' deve ser inteira, recebeu {raw_priority!r}"
                raise ValueError(msg)
            priority = int(as_float)

        meta = {k: _clean(v) for k, v in record.items() if k not in structural}
        name = _clean(record.get(name_key))
        category = meta.get(category_key)
        return Rule(
            condition,
            name=str(name) if name is not None else label,
            priority=priority,
            meta=meta,
            category=str(category) if category is not None else None,
        )

    # --- classificação ---

    def _fallback_result(self) -> ClassificationResult:
        name, category, priority, meta = self._fb
        return ClassificationResult(
            category=category,
            priority=priority,
            rule_name=name,
            confidence=0.0,
            meta=dict(meta) if meta is not None else None,
            is_fallback=True,
        )

    def _classify_view(self, view: TransactionView) -> ClassificationResult:
        for r in self._compiled:
            try:
                ok = r.matcher(view)
            except Exception:
                logger.exception("Erro ao avaliar regra %s", r.name)
                ok = False
            if ok:
                return ClassificationResult(
                    category=r.category,
                    priority=r.priority,
                    rule_name=r.name,
                    matched_conditions=[r.description],
                    meta=dict(r.meta) if r.meta is not None else None,
                )
        return self._fallback_result()

    def classify(self, transaction: Transaction) -> ClassificationResult:
        """Classifica uma transação (primeira regra que casar vence)."""
        return self._classify_view(TransactionView(transaction, self._normalizer))

    def classify_batch(self, transactions: Iterable[Transaction]) -> list[ClassificationResult]:
        """Classifica várias transações."""
        norm = self._normalizer
        classify_view = self._classify_view
        return [classify_view(TransactionView(t, norm)) for t in transactions]

    def matching_rules(self, transaction: Transaction) -> list[Rule]:
        """
        Todas as regras que casam com a transação, em ordem de prioridade.
        Útil para depurar conflitos entre regras da tabela.
        """
        view = TransactionView(transaction, self._normalizer)
        return [r.rule for r in self._compiled if r.matcher(view)]

    # --- inspeção ---

    @property
    def rules(self) -> list[Rule]:
        """Regras na ordem em que são avaliadas."""
        return [r.rule for r in self._compiled]

    def get_rules(self) -> list[Rule]:
        return self.rules

    def describe_rules(self) -> str:
        """Retorna descrição legível de todas as regras, na ordem de avaliação."""
        lines = ["\nClassifier - Regras de Classificação:\n", "=" * 80]
        for r in self._compiled:
            lines.append(f"\nPrioridade {r.priority}: {r.name} [{r.category}]")
            lines.append(f"  Condição: {r.description}")
        name, _, priority, _ = self._fb
        lines.append(f"\nFallback (prioridade {priority}): {name}")
        lines.append("\n" + "=" * 80)
        return "\n".join(lines)

    def __len__(self) -> int:
        return len(self._compiled)

    def __repr__(self) -> str:
        return f"Classifier({len(self._compiled)} regras, normalizer={getattr(self.normalizer, '__name__', None)})"
