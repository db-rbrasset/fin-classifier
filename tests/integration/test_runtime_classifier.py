"""
Testes de integração do Classifier (regras em tempo de execução / tabela do Excel).
"""

import math
import time

import pytest

from fin_classifier import (
    Amount,
    Classifier,
    Condition,
    Field,
    Rule,
    Text,
    Transaction,
    normalizar_ptbr,
)

REGRAS = [
    {"prioridade": 2, "padrao": "Pagamento de Juros de RF", "sentido": "C", "tipo": "juros",
     "natureza": "evento_ativo", "identifica_por": "op_interno"},
    {"prioridade": 4, "padrao": "CUPOM -", "sentido": "C", "tipo": "juros",
     "natureza": "evento_ativo", "identifica_por": "codigo_cetip"},
    {"prioridade": 6, "padrao": "OPERAÇÃO Balcão B3 DEB", "sentido": "C", "tipo": "evento_a_confirmar",
     "natureza": "evento_ativo", "identifica_por": "valor"},
    {"prioridade": 13, "padrao": "VENDA- CRI", "sentido": "C", "tipo": "venda_ativo",
     "natureza": "compra_venda", "identifica_por": "nenhum"},
    {"prioridade": 30, "padrao": "TAXA CETIP", "sentido": math.nan, "tipo": "tarifa_cetip",
     "natureza": "taxa", "identifica_por": "nenhum"},
]  # fmt: skip


@pytest.fixture
def clf() -> Classifier:
    return Classifier.from_records(REGRAS, normalizer=normalizar_ptbr)


@pytest.mark.integration
class TestClassifierRuntime:
    def test_brief_api(self):
        rules = [
            Rule(
                Text.contains("pagamento de juros de rf") & Amount.positive(),
                name="juros_rf",
                priority=2,
                meta={"tipo": "juros", "natureza": "evento_ativo", "identifica_por": "op_interno"},
            ),
        ]
        clf = Classifier(rules, normalizer=normalizar_ptbr, fallback=Rule(name="nao_classificado"))
        res = clf.classify(Transaction("PAGAMENTO DE JUROS DE RF Op: K123456", 10.0))
        assert (res.rule_name, res.priority, res.category) == ("juros_rf", 2, "juros_rf")
        assert res.meta == {"tipo": "juros", "natureza": "evento_ativo", "identifica_por": "op_interno"}
        assert not res.is_fallback

        res = clf.classify(Transaction("outra coisa", 10.0))
        assert res.rule_name == "nao_classificado"
        assert res.meta is None
        assert res.is_fallback

    def test_priority_order_not_list_order(self):
        rules = [
            Rule(Text.contains("a"), name="baixa", priority=10),
            Rule(Text.contains("a"), name="alta", priority=1),
        ]
        assert Classifier(rules).classify(Transaction("a", 1)).rule_name == "alta"

    def test_ties_and_missing_priority_keep_list_order(self):
        rules = [
            Rule(Text.contains("a"), name="sem_prioridade"),
            Rule(Text.contains("a"), name="p5_primeira", priority=5),
            Rule(Text.contains("a"), name="p5_segunda", priority=5),
        ]
        clf = Classifier(rules)
        assert [r.name for r in clf.rules] == ["p5_primeira", "p5_segunda", "sem_prioridade"]

    def test_fallback_meta(self):
        clf = Classifier([], fallback=Rule(name="outros", meta={"natureza": "ignorar"}))
        res = clf.classify(Transaction("x", 1))
        assert res.meta == {"natureza": "ignorar"}
        assert res.priority == 999

    def test_meta_is_a_copy(self):
        meta = {"tipo": "juros"}
        clf = Classifier([Rule(name="r", meta=meta)])
        res = clf.classify(Transaction("x", 1))
        res.meta["tipo"] = "alterado"
        assert clf.classify(Transaction("x", 1)).meta == {"tipo": "juros"}
        meta["tipo"] = "alterado"
        assert clf.classify(Transaction("x", 1)).meta == {"tipo": "juros"}

    def test_normalizer_applied_to_text_and_terms(self):
        clf = Classifier([Rule(Text.contains("Amortização"), name="amort")], normalizer=normalizar_ptbr)
        assert clf.classify(Transaction("AMORTIZAÃ§Ã£O - 123", 1)).rule_name == "amort"
        assert clf.classify(Transaction("AMORTIZAÃ?Ã?O", 1)).rule_name == "amort"

    def test_without_normalizer_mojibake_does_not_match(self):
        clf = Classifier([Rule(Text.contains("Amortização"), name="amort")])
        assert clf.classify(Transaction("AMORTIZAÃ§Ã£O - 123", 1)).is_fallback

    def test_field_conditions_in_classifier(self):
        rules = [
            Rule(Field("fundo").equals("FUNDO1", "FUNDO2") & Text.contains("cupom"), name="fundo"),
            Rule(Text.contains("cupom"), name="outros_fundos"),
        ]
        clf = Classifier(rules, normalizer=normalizar_ptbr)
        assert clf.classify(Transaction("CUPOM -", 1, fundo="fundo2")).rule_name == "fundo"
        assert clf.classify(Transaction("CUPOM -", 1, fundo="FII9")).rule_name == "outros_fundos"

    def test_rule_error_is_treated_as_no_match(self):
        class Boom(Condition):
            def matches(self, transaction):
                raise RuntimeError

            def describe(self):
                return "boom"

        clf = Classifier([Rule(Boom(), name="boom"), Rule(name="ok")])
        assert clf.classify(Transaction("x", 1)).rule_name == "ok"

    def test_matching_rules(self, clf):
        rules = clf.matching_rules(Transaction("CUPOM - TAXA CETIP", 1))
        assert [r.priority for r in rules] == [4, 30]

    def test_to_dict(self, clf):
        d = clf.classify(Transaction("cupom - 99X1234567", 1)).to_dict()
        assert d["natureza"] == "evento_ativo"
        assert d["rule_name"] == "CUPOM -"
        assert d["category"] == "juros"


@pytest.mark.integration
class TestFromRecords:
    @pytest.mark.parametrize(
        ("desc", "amount", "tipo", "identifica_por"),
        [
            ("Pagamento de Juros de RF Op: K123456", 100.0, "juros", "op_interno"),
            ("CUPOM - 99X1234567", 50.0, "juros", "codigo_cetip"),
            ("OPERAÃ‡ÃƒO BalcÃ£o B3 DEB | EVENTOS DE RENDA FIXA", 123456.78, "evento_a_confirmar", "valor"),
            ("VENDA- CRI ABCD11", 10.0, "venda_ativo", "nenhum"),
            ("Taxa  Cetip", -5.0, "tarifa_cetip", "nenhum"),
            ("TAXA CETIP estorno", 5.0, "tarifa_cetip", "nenhum"),
        ],
    )
    def test_classification(self, clf, desc, amount, tipo, identifica_por):
        res = clf.classify(Transaction(desc, amount))
        assert res.category == tipo
        assert res.meta["identifica_por"] == identifica_por

    def test_direction_is_respected(self, clf):
        assert clf.classify(Transaction("CUPOM - 99X1234567", -50.0)).is_fallback

    def test_meta_has_non_structural_columns(self, clf):
        res = clf.classify(Transaction("TAXA CETIP", -1))
        assert res.meta == {"tipo": "tarifa_cetip", "natureza": "taxa", "identifica_por": "nenhum"}
        assert res.priority == 30

    def test_blank_rows_skipped(self):
        records = [*REGRAS, {"prioridade": None, "padrao": "", "sentido": math.nan, "tipo": None}]
        assert len(Classifier.from_records(records)) == len(REGRAS)

    def test_condicao_column_overrides_padrao(self):
        records = [
            {"prioridade": 1, "padrao": "IGNORADO", "condicao": "contains:COMPRA COM REVENDA & ~contains:LIQUIDACAO",
             "sentido": "C", "tipo": "compromissada"},
            {"prioridade": 2, "padrao": "COMPRA", "condicao": None, "sentido": "", "tipo": "compra"},
        ]  # fmt: skip
        clf = Classifier.from_records(records, normalizer=normalizar_ptbr)
        assert clf.classify(Transaction("Compra com Revenda", 1)).category == "compromissada"
        assert clf.classify(Transaction("Compra com Revenda", -1)).category == "compra"
        assert clf.classify(Transaction("Compra com Revenda liquidação", 1)).category == "compra"

    def test_name_column(self):
        clf = Classifier.from_records([{"nome": "juros_rf", "padrao": "JUROS", "prioridade": 1}])
        assert clf.classify(Transaction("juros", 1)).rule_name == "juros_rf"

    def test_custom_text_field(self):
        clf = Classifier.from_records([{"padrao": "CUPOM", "prioridade": 1}], text_field="desc_extrato")
        assert clf.classify(Transaction("x", 1, desc_extrato="CUPOM")).rule_name == "CUPOM"
        assert clf.classify(Transaction("CUPOM", 1, desc_extrato="x")).is_fallback

    def test_dataframe_like_input(self):
        class FakeFrame:
            def to_dict(self, orient):
                assert orient == "records"
                return REGRAS

        assert len(Classifier.from_records(FakeFrame())) == len(REGRAS)

    @pytest.mark.parametrize(
        ("record", "message"),
        [
            ({"prioridade": 1, "padrao": None, "sentido": "C"}, "padrao"),
            ({"prioridade": 1, "padrao": "X", "sentido": "Z"}, "sentido"),
            ({"prioridade": "abc", "padrao": "X"}, "prioridade"),
            ({"prioridade": 1.5, "padrao": "X"}, "inteira"),
            ({"prioridade": 1, "condicao": "contains:A &"}, "linha 2"),
        ],
    )
    def test_invalid_rows(self, record, message):
        with pytest.raises(ValueError, match=message):
            Classifier.from_records([REGRAS[0], record])


@pytest.mark.integration
@pytest.mark.slow
class TestBatchPerformance:
    def test_15k_x_40_rules(self):
        records = [
            {"prioridade": i, "padrao": f"REGRA NUMERO {i}", "sentido": "C" if i % 2 else "", "tipo": f"t{i}"}
            for i in range(39)
        ]
        records.append({"prioridade": 99, "padrao": "TAXA CETIP", "sentido": "", "tipo": "tarifa"})
        clf = Classifier.from_records(records, normalizer=normalizar_ptbr)
        descs = [f"OPERAÃ‡ÃƒO BalcÃ£o B3 DEB {i % 500} | EVENTOS DE RENDA FIXA" for i in range(14_000)]
        descs += [f"Taxa Cetip {i}" for i in range(1_000)]
        txs = [Transaction(d, 1.0 if i % 3 else -1.0, fundo="FUNDO2") for i, d in enumerate(descs)]

        start = time.perf_counter()
        results = clf.classify_batch(txs)
        elapsed = time.perf_counter() - start

        assert len(results) == 15_000
        assert sum(r.category == "tarifa" for r in results) == 1_000
        # Generoso de propósito (CI lento / Pyodide ~2-5x mais lento que CPython).
        assert elapsed < 5.0
