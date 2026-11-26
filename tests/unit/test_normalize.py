"""
Testes do normalizador pt-BR e da extração de códigos.
"""

import pytest

from fin_classifier import (
    extract_cetip_codes,
    extract_op_codes,
    find_known_codes,
    fix_mojibake,
    normalizar_ptbr,
    strip_accents,
    tokenize,
)


@pytest.mark.unit
class TestNormalizarPtbr:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("AMORTIZAÃ§Ã£O - 123", "AMORTIZACAO - 123"),
            ("PREGÃ£O", "PREGAO"),
            ("DEBÃ?NTURE", "DEBENTURE"),
            ("AMORTIZAÃ?Ã?O", "AMORTIZACAO"),
            ("LIQUIDAÃ?Ã?ES", "LIQUIDACOES"),
            ("CrÃ©dito", "CREDITO"),
            ("Amortização", "AMORTIZACAO"),
            ("  juros   de\tRF \n", "JUROS DE RF"),
            ("", ""),
        ],
    )
    def test_cases(self, raw, expected):
        assert normalizar_ptbr(raw) == expected

    def test_mixed_correct_and_broken_text(self):
        """Texto com acento correto E mojibake: cai na tabela de substituição"""
        assert normalizar_ptbr("SÃO PAULO AMORTIZAÃ§Ã£O") == "SAO PAULO AMORTIZACAO"

    def test_fix_mojibake_keeps_clean_text(self):
        assert fix_mojibake("AMORTIZAÇÃO") == "AMORTIZAÇÃO"
        assert fix_mojibake("abc") == "abc"

    def test_strip_accents(self):
        assert strip_accents("ação ê í ü") == "acao e i u"


@pytest.mark.unit
class TestExtract:
    def test_cetip_codes(self):
        text = "CUPOM - 99X1234567 | Op: K123456 ABCD11 wxyz11 DEB 2026"
        assert extract_cetip_codes(text) == ["99X1234567", "ABCD11", "WXYZ11"]

    def test_cetip_codes_can_include_op_codes(self):
        assert "K123456" in extract_cetip_codes("Op: K123456", exclude_op_codes=False)

    def test_cetip_requires_letter_and_digit(self):
        assert extract_cetip_codes("123456 ABCDEF") == []

    def test_op_codes(self):
        assert extract_op_codes("x Op: K123456 / op:L654321 OP: K123456") == ["K123456", "L654321"]

    def test_tokenize(self):
        assert tokenize("VENDA- CRI [ABCD11] | Op: K123456") == ["VENDA-", "CRI", "ABCD11", "OP", "K123456"]

    def test_find_known_codes(self):
        assert find_known_codes("pgto juros (abcd11); WXYZ11", ["ABCD11", "xpto11"]) == ["ABCD11"]

    @pytest.mark.parametrize("fn", [extract_cetip_codes, extract_op_codes, tokenize])
    def test_empty(self, fn):
        assert fn(None) == []
        assert fn("") == []
