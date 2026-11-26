"""
Testes da sintaxe textual de condições (parse_condition).
"""

import pytest

from fin_classifier import ConditionSyntaxError, Transaction, parse_condition


def m(expr: str, desc: str, amount: float = 100.0, **ctx) -> bool:
    return parse_condition(expr).matches(Transaction(desc, amount, **ctx))


@pytest.mark.unit
class TestParseCondition:
    def test_brief_example(self):
        expr = "contains:COMPRA COM REVENDA & ~contains:LIQUIDACAO & positive"
        assert m(expr, "COMPRA COM REVENDA TIT PUB")
        assert not m(expr, "COMPRA COM REVENDA LIQUIDACAO")
        assert not m(expr, "COMPRA COM REVENDA", -1)

    def test_precedence_and_binds_tighter_than_or(self):
        expr = "contains:A | contains:B & negative"
        assert m(expr, "A", 10)
        assert not m(expr, "B", 10)
        assert m(expr, "B", -10)

    def test_parentheses(self):
        expr = "(contains:A | contains:B) & negative"
        assert not m(expr, "A", 10)
        assert m(expr, "A", -10)

    def test_multiple_terms(self):
        assert m("contains:CRI,JUROS", "JUROS CRI XPTO")
        assert not m("contains:CRI,JUROS", "CRI XPTO")
        assert m("any:CRI,DEB", "DEB ABC")

    def test_quoted_terms(self):
        assert m('contains:"CUSTO & DESPESA"', "custo & despesa")
        assert m("contains:'A, B'", "x a, b y")

    def test_parentheses_inside_term(self):
        assert m("contains:DEB (EXTRA) & positive", "DEB (EXTRA) JUROS")

    def test_regex(self):
        assert m('regex:"CUPOM\\s*-\\s*\\d{2}[A-Z]"', "cupom - 99X1234567")
        assert m("matches:^PIX", "pix recebido")
        assert not m("matches:^PIX", "recebido pix")

    def test_field_scoped_text(self):
        assert m("contains@desc_extrato:CUPOM", "x", desc_extrato="CUPOM - 1")
        assert not m("contains@desc_extrato:CUPOM", "CUPOM", desc_extrato="outro")

    def test_field_equals(self):
        assert m("field:fonte=ambas,agrupado", "x", fonte="agrupado")
        assert not m("field:fonte=ambas,agrupado", "x", fonte="extrato")

    def test_null(self):
        assert m("null:desc_demonstrativo", "x", desc_demonstrativo=None)
        assert not m("null:desc_demonstrativo", "x", desc_demonstrativo="EVENTOS")

    @pytest.mark.parametrize(
        ("expr", "amount", "expected"),
        [
            ("gt:100", 150, True),
            ("gte:100", 100, True),
            ("lt:100", 100, False),
            ("lte:100.5", 100.5, True),
            ("eq:10.5", 10.5, True),
            ("between:10,20", 15, True),
            ("between:10,20", 25, False),
            ("credit", 1, True),
            ("D", -1, True),
            ("always", -1, True),
        ],
    )
    def test_amount_keywords(self, expr, amount, expected):
        assert m(expr, "x", amount) is expected

    def test_keywords_case_insensitive(self):
        assert m("CONTAINS:abc & POSITIVE", "ABC")

    @pytest.mark.parametrize(
        "expr",
        [
            "",
            "   ",
            "contains",
            "contains:",
            "foo:bar",
            "contains:A &",
            "(contains:A",
            "contains:A)",
            "gt:abc",
            "gt:1,2",
            "positive:1",
            'contains:"abc',
            "regex:(",
            "positive@campo",
            "field:fonte",
        ],
    )
    def test_invalid(self, expr):
        with pytest.raises(ConditionSyntaxError):
            parse_condition(expr)

    def test_error_is_value_error(self):
        with pytest.raises(ValueError, match="desconhecida"):
            parse_condition("foo:bar")
