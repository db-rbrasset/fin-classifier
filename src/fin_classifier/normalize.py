"""
Normalização de texto para descrições de extratos em pt-BR.

Descrições reais chegam sujas: acentos quebrados (UTF-8 lido como Latin-1/CP1252,
ex.: ``AMORTIZAÃ§Ã£O``), caixa misturada e espaços duplicados. ``normalizar_ptbr``
resolve isso e devolve um texto canônico (sem acento, maiúsculo, espaços simples).
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

__all__ = ["fix_mojibake", "normalizar_ptbr", "normalize_ptbr", "strip_accents"]

_ACCENTED = "áàâãäéèêëíìîïóòôõöúùûüçñÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑºª°"


def _build_mojibake_table() -> dict[str, str]:
    table: dict[str, str] = {}
    for ch in _ACCENTED:
        raw = ch.encode("utf-8")
        for enc in ("cp1252", "latin-1"):
            try:
                bad = raw.decode(enc)
            except UnicodeDecodeError:
                continue
            table.setdefault(bad, ch)
    # Bytes perdidos na conversão aparecem como "?" (ou U+FFFD). Casos comuns:
    for lost in ("?", "�"):
        table[f"Ã{lost}Ã{lost}O"] = "ÇÃO"  # AMORTIZAÃ?Ã?O -> AMORTIZAÇÃO
        table[f"Ã{lost}Ã{lost}ES"] = "ÇÕES"  # LIQUIDAÃ?Ã?ES -> LIQUIDAÇÕES
        table[f"Ã{lost}"] = "Ê"  # DEBÃ?NTURE -> DEBÊNTURE (palpite mais comum)
    table["Â\xa0"] = " "  # NBSP mal decodificado
    return table


_MOJIBAKE_TABLE = _build_mojibake_table()
# Chaves mais longas primeiro, para "Ã?Ã?O" ganhar de "Ã?".
_MOJIBAKE_RE = re.compile("|".join(re.escape(k) for k in sorted(_MOJIBAKE_TABLE, key=len, reverse=True)))
_WS_RE = re.compile(r"\s+")


def fix_mojibake(text: str) -> str:
    """
    Corrige texto UTF-8 que foi lido como Latin-1/CP1252.

    Primeiro tenta a reversão exata (``encode("latin-1"/"cp1252").decode("utf-8")``);
    se falhar (texto misto ou com bytes perdidos), substitui as sequências conhecidas.

    Example:
        >>> fix_mojibake("AMORTIZAÃ§Ã£O")
        'AMORTIZAçãO'

    """
    if "Ã" not in text and "Â" not in text:
        return text
    for enc in ("latin-1", "cp1252"):
        try:
            return text.encode(enc).decode("utf-8")
        except UnicodeError:
            continue
    return _MOJIBAKE_RE.sub(lambda m: _MOJIBAKE_TABLE[m.group(0)], text)


def strip_accents(text: str) -> str:
    """Remove acentos (NFKD + descarte de marcas combinantes)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


@lru_cache(maxsize=65536)
def normalizar_ptbr(text: str) -> str:
    """
    Normalizador pronto para descrições em pt-BR.

    1. corrige mojibake (``AMORTIZAÃ§Ã£O`` → ``AMORTIZAÇÃO``);
    2. remove acentos;
    3. converte para maiúsculas, colapsa espaços e faz ``strip``.

    O resultado é cacheado (descrições de extrato se repetem muito).

    Example:
        >>> normalizar_ptbr("  Amortização   DEBÃ?NTURE ")
        'AMORTIZACAO DEBENTURE'

    """
    if not text:
        return ""
    text = strip_accents(fix_mojibake(text)).upper()
    return _WS_RE.sub(" ", text).strip()


normalize_ptbr = normalizar_ptbr
