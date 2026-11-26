"""
Testes de Transaction com campos extras, Field(...), Text(field=...) e Text.matches.
"""

import math
import re
from datetime import date

import pytest

from fin_classifier import Field, Text, Transaction


@pytest.mark.unit
class TestTransactionContext:
    def test_extra_fields(self):
        t = Transaction("x", 1, fundo="FUNDO2", fonte="ambas")
        assert t.context == {"fundo": "FUNDO2", "fonte": "ambas"}
        assert t.fundo == "FUNDO2"
        assert t.get("fonte") == "ambas"
        assert t.get("inexistente") is None

    def test_missing_attribute_raises(self):
        with pytest.raises(AttributeError):
            _ = Transaction("x", 1).fundo

    def test_none_description_becomes_empty(self):
        assert Transaction(None, 1).description == ""

    def test_get_text_handles_none_and_nan(self):
        t = Transaction("x", 1, a=None, b=math.nan, c=123)
        assert t.get_text("a") == ""
        assert t.get_text("b") == ""
        assert t.get_text("c") == "123"

    def test_equality(self):
        assert Transaction("x", 1, fundo="A") == Transaction("x", 1.0, fundo="A")
        assert Transaction("x", 1, fundo="A") != Transaction("x", 1, fundo="B")

    def test_numpy_like_amount(self):
        class Float64(float):
            pass

        assert Transaction("x", Float64(2.5)).amount == 2.5

    def test_bool_amount_rejected(self):
        with pytest.raises(TypeError):
            Transaction("x", True)  # type: ignore[arg-type]


@pytest.mark.unit
class TestFieldConditions:
    def test_equals_case_insensitive(self):
        cond = Field("fundo").equals("FUNDO1", "fundo2")
        assert cond.matches(Transaction("x", 1, fundo="Fundo2"))
        assert not cond.matches(Transaction("x", 1, fundo="FUNDO3"))
        assert not cond.matches(Transaction("x", 1))

    def test_any_of_alias(self):
        cond = Field("fonte").any_of("ambas", "agrupado")
        assert cond.matches(Transaction("x", 1, fonte="ambas"))

    def test_equals_non_string(self):
        cond = Field("n").equals(1, 2)
        assert cond.matches(Transaction("x", 1, n=2))
        assert not cond.matches(Transaction("x", 1, n="2"))

    def test_compare_dates(self):
        cond = Field("dt").between(date(2026, 1, 1), date(2026, 6, 30))
        assert cond.matches(Transaction("x", 1, dt=date(2026, 6, 15)))
        assert not cond.matches(Transaction("x", 1, dt=date(2026, 7, 1)))
        assert not cond.matches(Transaction("x", 1, dt=None))
        assert not cond.matches(Transaction("x", 1, dt="texto"))  # tipos incomparáveis → False

    def test_is_null(self):
        cond = Field("desc_extrato").is_null()
        assert cond.matches(Transaction("x", 1))
        assert cond.matches(Transaction("x", 1, desc_extrato="  "))
        assert cond.matches(Transaction("x", 1, desc_extrato=math.nan))
        assert not cond.matches(Transaction("x", 1, desc_extrato="CUPOM"))

    def test_field_contains(self):
        cond = Field("desc_extrato").contains("cupom")
        assert cond.matches(Transaction("outro", 1, desc_extrato="CUPOM - X"))
        assert not cond.matches(Transaction("CUPOM", 1, desc_extrato=None))

    def test_text_with_field(self):
        cond = Text.contains("eventos", field="desc_demonstrativo")
        assert cond.matches(Transaction("x", 1, desc_demonstrativo="EVENTOS DE RENDA FIXA"))
        assert "desc_demonstrativo" in cond.describe()


@pytest.mark.unit
class TestTextMatches:
    def test_default_ignorecase(self):
        assert Text.matches(r"^pix\b").matches(Transaction("PIX recebido", 1))

    def test_flags(self):
        assert not Text.matches(r"^pix", flags=0).matches(Transaction("PIX", 1))

    def test_precompiled_pattern(self):
        assert Text.matches(re.compile(r"\d{2}[A-Z]\d{7}")).matches(Transaction("CUPOM 99X1234567", 1))

    def test_invalid_regex_raises_at_construction(self):
        with pytest.raises(re.error):
            Text.matches("(")
