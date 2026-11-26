"""
Extração de códigos de ativos a partir do texto da transação.

Usado depois da classificação, para identificar QUAL ativo pagou:

- código CETIP/B3 (``99X1234567``, ``ABCD11``, ``WXYZ11``);
- código de operação interno (``Op: K123456``, ``Op: L654321``);
- comparação dos tokens do texto com um conjunto de códigos conhecidos.

Todas as funções trabalham em maiúsculas e corrigem mojibake/acentos
(via ``normalizar_ptbr``), então podem receber o texto bruto.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .normalize import normalizar_ptbr

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = [
    "CETIP_CODE_PATTERN",
    "OP_CODE_PATTERN",
    "TOKEN_SPLIT_PATTERN",
    "extract_cetip_codes",
    "extract_op_codes",
    "find_known_codes",
    "tokenize",
]

# 6 a 12 alfanuméricos com pelo menos uma letra e um dígito.
CETIP_CODE_PATTERN = re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{6,12}\b")
# Código de operação interna, ex.: OP: K123456
OP_CODE_PATTERN = re.compile(r"\bOP:\s*([KL]?\d+)\b")
TOKEN_SPLIT_PATTERN = re.compile(r"[\s\[\]|:;,()]+")


def _dedup(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))


def extract_op_codes(text: str | None) -> list[str]:
    """
    Extrai códigos de operação interna (``OP: K123456`` → ``K123456``).

    Retorna a lista sem duplicatas, na ordem em que aparecem.
    """
    if not text:
        return []
    return _dedup(OP_CODE_PATTERN.findall(normalizar_ptbr(text)))


def extract_cetip_codes(text: str | None, *, exclude_op_codes: bool = True) -> list[str]:
    """
    Extrai candidatos a código CETIP/B3 (6 a 12 alfanuméricos com letra e dígito).

    Args:
        text: Texto da transação (bruto ou normalizado).
        exclude_op_codes: Se ``True`` (padrão), descarta tokens que são códigos
            de operação interna (``OP: K123456``), que têm o mesmo formato.

    Example:
        >>> extract_cetip_codes("CUPOM - 99X1234567 | Op: K123456")
        ['99X1234567']

    """
    if not text:
        return []
    norm = normalizar_ptbr(text)
    codes = CETIP_CODE_PATTERN.findall(norm)
    if exclude_op_codes:
        ops = set(OP_CODE_PATTERN.findall(norm))
        codes = [c for c in codes if c not in ops]
    return _dedup(codes)


def tokenize(text: str | None) -> list[str]:
    """
    Quebra o texto normalizado em tokens, separando por espaços e ``[]|:;,()``.

    Example:
        >>> tokenize("VENDA- CRI [ABCD11] | Op: K123456")
        ['VENDA-', 'CRI', 'ABCD11', 'OP', 'K123456']

    """
    if not text:
        return []
    return [t for t in TOKEN_SPLIT_PATTERN.split(normalizar_ptbr(text)) if t]


def find_known_codes(text: str | None, known_codes: Iterable[str]) -> list[str]:
    """
    Retorna os tokens do texto que pertencem a ``known_codes`` (comparação em maiúsculas).

    Para lotes grandes, passe um ``set``/``frozenset`` já em maiúsculas
    para evitar reconstruí-lo a cada chamada.

    Example:
        >>> find_known_codes("PGTO JUROS WXYZ11 / ABCD11", {"ABCD11", "XPTO11"})
        ['ABCD11']

    """
    if not text:
        return []
    known = (
        known_codes if isinstance(known_codes, (set, frozenset)) else {str(c).strip().upper() for c in known_codes}
    )
    return _dedup(t for t in tokenize(text) if t in known)
