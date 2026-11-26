# Fin Classifier

Motor de classificação inteligente de linhas de extrato bancário com suporte a PyOdide.

## Descrição

`fin-classifier` é uma biblioteca Python que fornece um sistema flexível e extensível para classificar transações bancárias, encontradas usualmente em extratos bancários e demonstrativos de caixa, baseado em regras customizáveis. Pode ser usado para categorizar linhas de extratos de forma automática e inteligente.

### Características

- **Baseado em Regras**: Defina regras de classificação usando uma DSL intuitiva
- **Regras em tempo de execução**: monte o classificador a partir de uma tabela (ex.: tabela do Excel) com `Classifier.from_records`
- **Operadores Lógicos**: Combine condições com AND (&), OR (|) e NOT (~)
- **Condições Flexíveis**: texto, regex, valor e campos arbitrários da transação (`fundo`, `dt`, `fonte`...)
- **Normalização pt-BR**: corrige acentos quebrados (`AMORTIZAÃ§Ã£O`), remove acentos, padroniza caixa e espaços
- **Extração de códigos**: código CETIP/B3 e código de operação interna
- **Sem Dependências**: Python puro, compatível com PyOdide / xlwings Lite
- **Type-safe**: Desenvolvido com type hints completos

## Instalação

O nome de distribuição é `fin-classifier` e o nome de import é **`fin_classifier`**.

### Do PyPI

```bash
pip install fin-classifier
```

### Do repositório

```bash
pip install git+https://github.com/tpougy/fin-classifier.git
```

### Com dependências de desenvolvimento

```bash
pip install fin-classifier[dev]
```

### xlwings Lite / Pyodide

Adicione ao `requirements.txt` do xlwings Lite (o pacote é Python puro, instalado via `micropip`):

```text
fin-classifier
```

ou a URL de um wheel `fin_classifier-<versão>-py3-none-any.whl`.

## Uso Rápido

### Regras em tempo de execução (`Classifier`)

```python
from fin_classifier import Amount, Classifier, Rule, Text, Transaction, normalizar_ptbr

rules = [
    Rule(
        Text.contains("pagamento de juros de rf") & Amount.positive(),
        name="juros_rf",
        priority=2,
        meta={"tipo": "juros", "natureza": "evento_ativo", "identifica_por": "op_interno"},
    ),
    Rule(Text.contains("TAXA CETIP"), name="tarifa_cetip", priority=30, meta={"natureza": "taxa"}),
]

clf = Classifier(rules, normalizer=normalizar_ptbr, fallback=Rule(name="nao_classificado"))

res = clf.classify(Transaction("PAGAMENTO DE JUROS DE RF Op: K123456", 1500.0, fundo="FUNDO2"))
res.rule_name    # "juros_rf"
res.priority     # 2
res.meta         # {"tipo": "juros", "natureza": "evento_ativo", "identifica_por": "op_interno"}
res.is_fallback  # False
```

- As regras são avaliadas em ordem crescente de `priority`; **a primeira que casar vence**.
  Empates mantêm a ordem da lista; regras sem `priority` vão para o final.
- `meta` é devolvido intacto (uma cópia) no resultado, então não é preciso buscar nada de novo pelo nome da regra.
- Sem regra que case, usa-se o `fallback` (sua condição é ignorada): `is_fallback=True`,
  `confidence=0.0`, `meta` = `meta` do fallback (ou `None`). Sem `fallback`, a categoria é `"nao_classificado"`.
- Uma regra que lança exceção ao ser avaliada é tratada como "não casou" (o erro é registrado via `logging`).

### A partir de uma tabela (`Classifier.from_records`)

Pensado para a tabela `regras_lancamentos` do Excel:

| prioridade | padrao                   | sentido | tipo               | natureza     | identifica_por |
| ---------- | ------------------------ | ------- | ------------------ | ------------ | -------------- |
| 2          | Pagamento de Juros de RF | C       | juros              | evento_ativo | op_interno     |
| 4          | CUPOM -                  | C       | juros              | evento_ativo | codigo_cetip   |
| 6          | OPERAÇÃO Balcão B3 DEB   | C       | evento_a_confirmar | evento_ativo | valor          |
| 30         | TAXA CETIP               |         | tarifa_cetip       | taxa         | nenhum         |

```python
records = df_regras.to_dict("records")   # ou o próprio DataFrame
clf = Classifier.from_records(records, normalizer=normalizar_ptbr, fallback=Rule(name="nao_classificado"))
```

Mapeamento de cada linha:

| coluna       | vira                                                                            |
| ------------ | ------------------------------------------------------------------------------- |
| `condicao`   | se preenchida: `parse_condition(condicao)` (ver [sintaxe](#sintaxe-textual-de-condições)) |
| `padrao`     | senão: `Text.contains(padrao)` (o texto inteiro é um único termo)               |
| `sentido`    | `C` → `& Amount.positive()`, `D` → `& Amount.negative()`, vazio → sem condição de valor |
| `prioridade` | `priority` (aceita `2.0` vindo do pandas)                                       |
| `nome`       | nome da regra (opcional; padrão: o próprio padrão/condição)                     |
| `tipo`       | `category` do resultado (opcional)                                              |
| demais       | vão para `meta` (inclusive `tipo`). Células vazias/NaN viram `None`             |

Linhas totalmente vazias são ignoradas. Linhas inválidas (sem padrão/condição, `sentido` diferente de C/D,
prioridade não numérica, condição mal escrita) geram `ValueError` com o número da linha.
Os nomes das colunas podem ser trocados (`pattern_key=`, `direction_key=`, `priority_key=`, `condition_key=`,
`name_key=`, `category_key=`), assim como o campo de texto testado pelo `padrao` (`text_field=`).

### Classificação em lote

```python
def juntar(*partes):  # ignora None/NaN vindos do pandas
    return " | ".join(p for p in partes if isinstance(p, str) and p.strip())

txs = [
    Transaction(
        juntar(r.desc_extrato, r.desc_demonstrativo),
        r.valor,
        fundo=r.fundo, dt=r.dt, fonte=r.fonte,
        desc_extrato=r.desc_extrato, desc_demonstrativo=r.desc_demonstrativo,
    )
    for r in df.itertuples()
]
resultados = clf.classify_batch(txs)
df_res = pd.DataFrame([r.to_dict() for r in resultados])   # colunas do meta + rule_name, category, priority, is_fallback
```

Desempenho: os termos das regras são normalizados uma vez na construção do `Classifier`; o texto de cada
transação é normalizado uma única vez por campo (e o normalizador é cacheado por string). Referência:
~0,2 s para 15 mil lançamentos × 40 regras no CPython (pior caso, nenhuma regra casando).

### Depurando conflitos entre regras

```python
clf.matching_rules(tx)    # todas as regras que casam, em ordem de prioridade
print(clf.describe_rules())
```

## Normalização de texto (pt-BR)

`normalizer` é aplicado **ao texto da transação e aos termos das condições** antes da comparação.

```python
from fin_classifier import normalizar_ptbr

normalizar_ptbr("AMORTIZAÃ§Ã£O - 123")   # "AMORTIZACAO - 123"
normalizar_ptbr("DEBÃ?NTURE")            # "DEBENTURE"
normalizar_ptbr("  Pagamento   de juros ") # "PAGAMENTO DE JUROS"
```

Passos: (1) corrige mojibake: tenta `encode("latin-1"/"cp1252").decode("utf-8")` e, se falhar,
substitui as sequências conhecidas (`Ã§→ç`, `Ã£→ã`, `Ã?Ã?O→ÇÃO`, `Ã?→Ê`...); (2) remove acentos;
(3) maiúsculas, espaços colapsados e `strip`. Também disponíveis: `fix_mojibake`, `strip_accents`.

Com o normalizador, `Text.contains("Amortização")` casa com `AMORTIZAÃ§Ã£O - 123`.

> Termos são normalizados com `strip`: espaços nas pontas de um padrão (`"CRI "`) são descartados.
> Para fronteira de palavra, use regex (`Text.matches(r"\bCRI\b")`).

## Condições de Texto

Todas são case-insensitive por padrão e aceitam `field=` para testar um campo específico
(padrão: `description`), ex.: `Text.contains("CUPOM", field="desc_extrato")`.

### `Text.contains(*terms, case_sensitive=False, field="description")`

Verifica se o texto contém TODOS os termos (AND lógico).

```python
condition = Text.contains("banco", "brasil")
# Matches: "Banco do Brasil"
# Not matches: "Banco Itau"
```

### `Text.any_of(*terms, case_sensitive=False, field="description")`

Verifica se o texto contém QUALQUER um dos termos (OR lógico).

```python
condition = Text.any_of("cri", "deb", "lci")
```

### `Text.starts_with(...)`, `Text.ends_with(...)`, `Text.equals(...)`

Começa com / termina com / é exatamente igual a algum dos termos.

### `Text.matches(pattern, flags=re.IGNORECASE, field="description")`

Busca por regex (`re.search`). Com normalizador, roda sobre o texto **normalizado**
(maiúsculo, sem acento); o padrão não é normalizado, então escreva-o sem acentos.

```python
condition = Text.matches(r"\bCUPOM\s*-\s*\d{2}[A-Z]\d{7}\b")
```

## Condições de Campo

`Transaction` aceita campos extras arbitrários (`Transaction(description, amount, **context)`),
acessíveis por `t.context`, `t.get("fundo")` ou `t.fundo`.

```python
from fin_classifier import Field

Field("fundo").equals("FUNDO1", "FUNDO2")      # strings comparadas após normalização
Field("fonte").any_of("ambas", "agrupado")     # sinônimo de equals
Field("desc_extrato").contains("CUPOM")        # = Text.contains("CUPOM", field="desc_extrato")
Field("desc_extrato").matches(r"^CUPOM")
Field("desc_demonstrativo").is_null()          # ausente, None, NaN ou em branco
Field("dt").between(date(2026, 1, 1), date(2026, 6, 30))   # também gt/gte/lt/lte
```

## Condições de Valor

```python
Amount.gt(100); Amount.lt(100); Amount.gte(100); Amount.lte(100)
Amount.eq(100, tolerance=0.01)
Amount.between(100, 1000)
Amount.positive()   # > 0 (crédito)
Amount.negative()   # < 0 (débito)
```

## Operadores Lógicos

```python
# AND (&)
condition = Text.contains("banco") & Amount.positive()

# OR (|)
condition = Text.contains("banco") | Text.contains("caixa")

# NOT (~)
condition = ~Text.contains("custodia")

# Composição complexa
condition = (
    (Text.any_of("cri", "deb") | Text.contains("tesouro"))
    & Amount.positive()
    & ~Text.contains("provisao")
)
```

## Sintaxe textual de condições

Para escrever uma condição complexa em uma única célula (coluna `condicao` da tabela):

```python
from fin_classifier import parse_condition

parse_condition("contains:COMPRA COM REVENDA & ~contains:LIQUIDACAO & positive")
# == Text.contains("COMPRA COM REVENDA") & ~Text.contains("LIQUIDACAO") & Amount.positive()
```

- Operadores `&`, `|`, `~` e parênteses (precedência: `~` > `&` > `|`).
- Átomo: `palavra[@campo][:argumentos]`. Argumentos separados por vírgula; use aspas quando o termo
  tiver `&`, `|`, vírgula ou parênteses desbalanceados: `contains:"CUSTO & DESPESA"`.
- Palavras-chave (sem diferenciar maiúsculas/minúsculas):

| palavra-chave                                       | equivale a                          |
| --------------------------------------------------- | ----------------------------------- |
| `contains:A,B`                                      | `Text.contains("A", "B")`           |
| `any:A,B` / `any_of:`                               | `Text.any_of(...)`                  |
| `starts:` / `starts_with:`, `ends:` / `ends_with:`, `equals:` | `Text.starts_with(...)` etc. |
| `regex:"..."` / `matches:`                          | `Text.matches(...)` (o argumento inteiro é o padrão; use aspas se tiver `\|`) |
| `contains@desc_extrato:CUPOM`                       | `Text.contains("CUPOM", field="desc_extrato")` |
| `positive` / `credit` / `C`, `negative` / `debit` / `D` | `Amount.positive()` / `Amount.negative()` |
| `gt:1000.50`, `gte:`, `lt:`, `lte:`, `eq:`, `between:10,20` | `Amount.*` (decimal com ponto) |
| `field:fonte=ambas,agrupado`                        | `Field("fonte").equals("ambas", "agrupado")` |
| `null:desc_extrato`                                 | `Field("desc_extrato").is_null()`   |
| `always` / `true`                                   | sempre verdadeiro                   |

Erros geram `ConditionSyntaxError` (subclasse de `ValueError`) indicando a posição.

## Extração de códigos de ativos

```python
from fin_classifier import extract_cetip_codes, extract_op_codes, find_known_codes, tokenize

extract_cetip_codes("CUPOM - 99X1234567 | Op: K123456")   # ["99X1234567"]  (exclui códigos de operação)
extract_op_codes("PGTO JUROS Op: K123456")                # ["K123456"]
tokenize("VENDA- CRI [ABCD11] | Op: K123456")             # ["VENDA-", "CRI", "ABCD11", "OP", "K123456"]
find_known_codes("PGTO ABCD11 / WXYZ11", {"ABCD11"})      # ["ABCD11"]
```

- CETIP: 6 a 12 alfanuméricos com pelo menos uma letra e um dígito.
- Operação interna: `OP:\s*([KL]?\d+)`.
- Tokens: texto normalizado quebrado em `[\s\[\]|:;,()]+`.

## API declarativa (`BaseClassifier`)

A API original continua funcionando:

```python
from fin_classifier import BaseClassifier, Rule, Text, Amount, Transaction

class MinhaClassificacao(BaseClassifier):
    """Defina um classificador herdando de BaseClassifier"""

    # Regra 1: Rendimentos
    __salario = Rule(Text.contains("salario") & Amount.positive())

    # Regra 2: Despesas
    __despesa = Rule(Text.contains("despesa", "custo") & Amount.negative())

    # Regra fallback (deve ser a última)
    __outros = Rule()

trans = Transaction("Salário Mensal", 5000.00)
resultado = MinhaClassificacao.classify(trans)
print(resultado)  # salario (prioridade: 0, regra: salario)

MinhaClassificacao.classify_batch([...])
MinhaClassificacao.get_rules()
print(MinhaClassificacao.describe_rules())
```

## Compatibilidade e mudanças (0.2.0)

- **Nome de import**: o pacote é `fin_classifier` (o README antigo usava `extrato_classifier`, que nunca existiu).
  O `src/__init__.py` foi removido; os testes importam `fin_classifier` (via `pythonpath = src` no `pytest.ini`).
- **Python ≥ 3.11** (antes ≥ 3.12).
- `Transaction` deixou de ser um `dataclass` (mesma assinatura posicional `description, amount, date, metadata`,
  agora com `**context`). `description=None` vira `""`; `amount` é convertido para `float` e aceita tipos numpy.
  `bool` não é mais aceito como `amount`.
- `ClassificationResult` ganhou `meta`, `is_fallback` e `to_dict()`.
- `Rule` ganhou os parâmetros nomeados `name`, `priority`, `meta` e `category`.
- Erros ao avaliar uma regra são registrados com `logging` (antes: `print`).
- Condições customizadas que só implementam `matches()` continuam funcionando; para aproveitar o
  normalizador e o cache, implemente `compile(normalizer)`.

## Estrutura do Projeto

```
fin-classifier/
├── src/
│   └── fin_classifier/
│       ├── __init__.py
│       ├── classifier.py      # Rule, BaseClassifier e Classifier
│       ├── conditions.py      # Condições de texto, valor e campo
│       ├── models.py          # Transaction e ClassificationResult
│       ├── normalize.py       # normalizar_ptbr, fix_mojibake, strip_accents
│       ├── parser.py          # parse_condition (sintaxe textual)
│       └── extract.py         # códigos CETIP / operação interna
├── tests/
│   ├── conftest.py           # Fixtures compartilhadas
│   ├── unit/                 # Testes unitários
│   └── integration/          # Testes de integração
├── pyproject.toml
├── pytest.ini
└── README.md
```

## Desenvolvimento

### Instalar dependências de desenvolvimento

```bash
uv sync
```

### Executar testes

```bash
uv run pytest                    # Todos os testes
uv run pytest -m unit            # Apenas unitários
uv run pytest -m integration     # Apenas integração
uv run pytest -m "not slow"      # Sem o teste de desempenho
uv run pytest -n auto            # Paralelo (xdist)
```

### Lint e tipos

```bash
uvx ruff check src
uvx mypy src/fin_classifier
```

## Licença

MIT

## Contato

- Autor: Thomaz Pougy
- Email: thomazpougy@gmail.com
