"""Leucograma em tabela lido pela posição na página (10/12/2026).

Caso real da staging (73bb7159, Modec): o Textract despeja as células da tabela "% | /mm³ | ref. % | ref. /mm³"
fora de ordem, e a leitura pelo texto casava o eosinófilo absoluto (81,75 /mm³) com a faixa do percentual (2-5 %),
dando "acima". A geometria abaixo reproduz a dele (página inclinada, rótulo depois dos números, faixa partida em
células), com valores e sem nada do paciente.
"""
from app.services import layout_ocr, normalidade_exames as ne

# (rótulo, %, /mm³, células da faixa do %, células da faixa do /mm³)
_TABELA = [
    ("Bastões:", "0,10", "5,45", ["0-5"], ["0-400"]),
    ("Segmentados:", "43,40", "2365,30", ["50-62"], ["3.000", "-", "5.800"]),
    ("Eosinófilos:", "1,50", "81,75", ["2-5"], ["50.", "500"]),
    ("Basófilos:", "0,10", "5,5", ["0-1"], ["0-", "100"]),
    ("Linfócitos:", "48,20", "2626,90", ["20-35"], ["1.000", ",", "3.000"]),
    ("Monócitos:", "6,70", "365,15", ["3-8"], ["300", "900"]),
]
_X = {"rotulo": 475, "pct": 3540, "abs": 4760, "ref_pct": 6715, "ref_abs": 7810}
_INCLINACAO = -0.011


def _caixa(x: int, y: int, largura: int = 300) -> tuple[int, int, int, int]:
    return x, round(y + _INCLINACAO * (x - _X["rotulo"])), largura, 100


def _documento(com_leucocitos: bool = True) -> tuple[str, dict]:
    celulas: list[tuple[str, tuple[int, int, int, int]]] = []
    if com_leucocitos:
        celulas += [("Valores Encontrados", _caixa(3510, 4017, 1591)), ("Valores Referenciais", _caixa(6565, 3980, 1579)),
                    ("Leucócitos por mm3:", _caixa(_X["rotulo"], 4342, 1587)), ("5450", _caixa(_X["pct"], 4342, 369)),
                    ("Adultos: 3.500 10.000", _caixa(6574, 4342, 1761))]
    for i, (rotulo, pct, abs_, ref_pct, ref_abs) in enumerate(_TABELA):
        y = 4886 + 130 * i
        # Ordem do Textract: números e faixas antes do rótulo, o absoluto colado na faixa do percentual.
        celulas.append((abs_, _caixa(_X["abs"], y)))
        celulas += [(t, _caixa(_X["ref_pct"] + 200 * k, y)) for k, t in enumerate(ref_pct)]
        celulas.append((rotulo, _caixa(_X["rotulo"], y, 900)))
        celulas.append((pct, _caixa(_X["pct"], y)))
        celulas += [(t, _caixa(_X["ref_abs"] + 220 * k, y)) for k, t in enumerate(ref_abs)]
    markdown = "## HEMOGRAMA COMPLETO\n" + "\n".join(t for t, _ in celulas)
    layout = {"versao": layout_ocr.VERSAO,
              "linhas": [[1, 100, 100, 2000, 120]] + [[1, *c] for _, c in celulas]}
    return markdown, layout


def _situacao(leituras: dict, chave: str) -> tuple:
    l = leituras[chave]
    return l.valor, (l.faixa.minimo, l.faixa.maximo), ne.classificar(l)


def test_cada_valor_com_a_faixa_da_coluna_dele():
    markdown, layout = _documento()
    linhas = layout_ocr.alinhar(markdown, layout)
    assert linhas is not None
    leituras = ne.ler_valores(markdown, linhas=linhas)
    assert _situacao(leituras, "eosinofilos") == (1.5, (2, 5), ne.ABAIXO)
    assert _situacao(leituras, "eosinofilos_abs") == (81.75, (50, 500), ne.NORMAL)
    assert _situacao(leituras, "bastonetes_abs") == (5.45, (0, 400), ne.NORMAL)
    assert _situacao(leituras, "segmentados_abs") == (2365.3, (3000, 5800), ne.ABAIXO)
    assert _situacao(leituras, "linfocitos") == (48.2, (20, 35), ne.ACIMA)
    assert _situacao(leituras, "linfocitos_abs") == (2626.9, (1000, 3000), ne.NORMAL)
    assert _situacao(leituras, "leucocitos") == (5450, (3500, 10000), ne.NORMAL)


def test_a_localizacao_aponta_para_a_celula_lida():
    markdown, layout = _documento()
    leituras, norm, _ = ne._ler(markdown, linhas=layout_ocr.alinhar(markdown, layout))
    l = leituras["eosinofilos_abs"]
    assert ne.normalizar(norm[l.nome_em[0]:l.nome_em[1]]).startswith("EOSINOFILOS")
    assert norm[l.valor_em[0]:l.valor_em[1]].strip() == "81,75"


def test_tabela_que_nao_fecha_fica_com_a_leitura_pelo_texto():
    markdown, layout = _documento(com_leucocitos=False)
    # Linfócitos 98,20 %: a coluna do percentual passa de 100 e a tabela não é lida pela posição.
    markdown = markdown.replace("48,20", "98,20")
    pelo_texto = ne.ler_valores(markdown)
    pela_posicao = ne.ler_valores(markdown, linhas=layout_ocr.alinhar(markdown, layout))
    assert pela_posicao.keys() == pelo_texto.keys()
    assert all(pela_posicao[k] == pelo_texto[k] for k in pelo_texto)


def test_sem_layout_nada_muda():
    markdown, _ = _documento()
    assert ne.ler_valores(markdown, linhas=None) == ne.ler_valores(markdown)


def test_valor_sai_sem_a_unidade_da_celula():
    # Laboratório que imprime a unidade na célula do percentual ("6 %"): a tela acrescenta a unidade, e o valor
    # saía "6 % %" (staging bb9cf21a, 10/12/2026).
    markdown, layout = _documento()
    markdown = markdown.replace("\n1,50\n", "\n1,50 %\n")
    leituras = ne.ler_valores(markdown, linhas=layout_ocr.alinhar(markdown, layout))
    assert leituras["eosinofilos"].valor_texto == "1,50"
    assert leituras["eosinofilos"].valor == 1.5
