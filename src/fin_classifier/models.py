from __future__ import annotations

import math
import numbers
from dataclasses import dataclass, field
from typing import Any

# Campos "nativos" da transação, acessíveis por nome em Field(...) / Text(..., field=...)
_NATIVE_FIELDS = frozenset({"description", "amount", "date"})


class Transaction:
    """
    Representa uma transação (linha de extrato / demonstrativo de caixa).

    Args:
        description: Texto da transação. Pode ser a concatenação de várias
            descrições (ex.: ``desc_extrato + " | " + desc_demonstrativo``).
            ``None`` é aceito e tratado como string vazia.
        amount: Valor (crédito > 0, débito < 0).
        date: Data da transação (opcional, mantido por compatibilidade).
        metadata: Dicionário livre (mantido por compatibilidade).
        **context: Campos extras arbitrários (ex.: ``fundo``, ``dt``, ``fonte``,
            ``desc_extrato``, ``desc_demonstrativo``). Ficam em ``context`` e
            também são acessíveis como atributos (``t.fundo``) e via ``t.get("fundo")``.

    Example:
        Transaction("OPERACAO Balcao B3 DEB | EVENTOS DE RENDA FIXA", 123456.78,
                    fundo="FUNDO2", fonte="ambas", desc_extrato="OPERACAO Balcao B3 DEB")

    """

    __slots__ = ("amount", "context", "date", "description", "metadata")

    description: str
    amount: float
    date: Any
    metadata: dict[str, Any]
    context: dict[str, Any]

    def __init__(
        self,
        description: str | None,
        amount: float,
        date: Any = None,
        metadata: dict[str, Any] | None = None,
        **context: Any,
    ) -> None:
        # Validação em tempo de execução: os dados vêm do Excel/pandas, sem garantia de tipo.
        desc: object = "" if description is None else description
        if not isinstance(desc, str):
            msg = "description deve ser string"
            raise TypeError(msg)
        # numbers.Real cobre int, float e tipos numpy (float64, int64)
        value: object = amount
        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            msg = "amount deve ser numérico"
            raise TypeError(msg)

        self.description = desc
        self.amount = float(value)
        self.date = date
        self.metadata = metadata if metadata is not None else {}
        self.context = context

    def get(self, name: str, default: Any = None) -> Any:
        """
        Retorna o valor de um campo pelo nome.

        Ordem de busca: campos nativos (description, amount, date) → ``context`` → ``metadata``.
        """
        if name in _NATIVE_FIELDS:
            return getattr(self, name)
        if name in self.context:
            return self.context[name]
        return self.metadata.get(name, default)

    def get_text(self, name: str) -> str:
        """Retorna o campo como texto (``None``/NaN viram string vazia)."""
        if name == "description":
            return self.description
        value = self.get(name)
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return ""
        return value if isinstance(value, str) else str(value)

    def __getattr__(self, name: str) -> Any:
        # Só é chamado quando o atributo não existe: expõe os campos de context.
        if name.startswith("__"):
            raise AttributeError(name)
        try:
            return object.__getattribute__(self, "context")[name]
        except (KeyError, AttributeError):
            msg = f"{type(self).__name__!r} não possui o campo {name!r}"
            raise AttributeError(msg) from None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Transaction):
            return NotImplemented
        return (
            self.description == other.description
            and self.amount == other.amount
            and self.date == other.date
            and self.metadata == other.metadata
            and self.context == other.context
        )

    __hash__ = None  # type: ignore[assignment]  # mutável, como o dataclass original

    def __repr__(self) -> str:
        extra = "".join(f", {k}={v!r}" for k, v in self.context.items())
        return f"Transaction(description={self.description!r}, amount={self.amount!r}, date={self.date!r}{extra})"


@dataclass
class ClassificationResult:
    """
    Resultado de uma classificação.

    Attributes:
        category: Categoria atribuída.
        priority: Prioridade da regra que casou.
        rule_name: Nome da regra que casou.
        confidence: 1.0 quando uma regra casou; 0.0 no fallback do ``Classifier``.
        matched_conditions: Descrição da condição que casou.
        meta: Cópia do ``meta`` da regra que casou (ou do fallback). ``None`` se não houver.
        is_fallback: ``True`` quando nenhuma regra casou e o fallback foi usado.

    """

    category: str
    priority: int
    rule_name: str
    confidence: float = 1.0
    matched_conditions: list[str] = field(default_factory=list)
    meta: dict[str, Any] | None = None
    is_fallback: bool = False

    def to_dict(self, *, prefix: str = "") -> dict[str, Any]:
        """
        Achata o resultado em um dict (útil para montar um DataFrame).

        As chaves de ``meta`` são incluídas no mesmo nível, sem sobrescrever
        os campos ``rule_name``/``category``/``priority``/``is_fallback``.
        """
        out: dict[str, Any] = {}
        if self.meta:
            out.update(self.meta)
        out.update(
            {
                "rule_name": self.rule_name,
                "category": self.category,
                "priority": self.priority,
                "is_fallback": self.is_fallback,
            }
        )
        if prefix:
            return {f"{prefix}{k}": v for k, v in out.items()}
        return out

    def __str__(self) -> str:
        return f"{self.category} (prioridade: {self.priority}, regra: {self.rule_name})"
