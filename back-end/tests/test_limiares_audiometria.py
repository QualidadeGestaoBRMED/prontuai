"""Limiares tonais da audiometria lidos no texto do OCR (`limiares_audiometria`).

Os textos imitam o markdown do Textract dos laudos reais (um número por linha); os valores são fictícios.

    PYTHONPATH=back-end pytest back-end/tests/test_limiares_audiometria.py -q --noconftest
"""
from app.services import limiares_audiometria as la
from app.services.layout_ocr import LinhaPosicionada

SOC = """Audiometria Tonal Ocupacional
Limiares Tonais Orelha Direita
kHz
25.
50.
1
2
3
4
6
8

## V.A.

20
20
20
15
15
20
20
15

## V.O.

Limiares auditivos dentro dos padrões de normalidade
Limiares Tonais Orelha Esquerda
kHz
25.
50.
1
2
3
4
6
8

## V.A.

20
15
10
10
15
40
55
45

## V.O.
"""

TABELA_HZ = """Audiometria - Valores
125
250
500
750
1000
1500
2000
3000
4000
6000
8000
Dir
Aérea
15
10
10
10
10
35
40
50
Óssea
35
Esq
Aérea
15
10
10
15
25
20
20
20
"""


def test_soc_liga_cada_valor_a_frequencia():
    od, oe = la.ler(SOC)
    assert od.lado == "OD" and oe.lado == "OE"
    assert od.frequencias == [0.25, 0.5, 1, 2, 3, 4, 6, 8]
    assert od.valores == [20, 20, 20, 15, 15, 20, 20, 15]
    assert not od.alterado
    assert oe.alterado and oe.pior == 55
    assert oe.acima() == [(4, 40), (6, 55), (8, 45)]


def test_linha_unica_como_no_pdf_de_texto():
    md = "Limiares Tonais - Orelha Direita\nkHz .25 .50 1 2 3 4 6 8\nV.A. 25 15 5 10 0 0 0 0\n"
    (od,) = la.ler(md)
    assert od.lado == "OD" and od.frequencias[0] == 0.25 and od.valores[0] == 25


def test_mais_frequencias_que_valores_sem_layout_fica_sem_frequencia():
    od, oe = la.ler(TABELA_HZ)
    assert (od.lado, oe.lado) == ("OD", "OE")
    assert od.frequencias is None
    assert od.alterado and od.pior == 50
    assert not oe.alterado


def test_sete_valores_pela_posicao_na_pagina():
    # SOC sem a 0,25 kHz: o valor fica ~0,4 coluna à esquerda da frequência dele (medido em f6985069, 18/12/2026).
    linhas_md = ["Limiares Tonais Orelha Direita", "kHz", "25.", "50.", "1", "2", "3", "4", "6", "8", "", "## V.A.", "",
                 "15", "10", "10", "10", "15", "10", "40"]
    xf = [2369, 3316, 4265, 5209, 6153, 7101, 8051, 8996]
    xv = [2924, 3871, 4820, 5765, 6712, 7657, 8604]
    layout = [LinhaPosicionada(texto=linhas_md[i], pagina=4, caixa=(x - 50, 3776, 100, 76), linha_markdown=i)
              for i, x in zip(range(2, 10), xf)]
    layout += [LinhaPosicionada(texto=linhas_md[i], pagina=4, caixa=(x - 50, 3896, 100, 76), linha_markdown=i)
               for i, x in zip(range(13, 20), xv)]
    (od,) = la.ler("\n".join(linhas_md), layout)
    assert od.frequencias == [0.5, 1, 2, 3, 4, 6, 8]
    assert od.acima() == [(8, 40)]
    # Sem o layout, sete valores para oito frequências não se ligam.
    assert la.ler("\n".join(linhas_md))[0].frequencias is None


def test_sem_cabecalho_de_frequencias_nao_e_limiar():
    assert la.ler("OD\n20\n20\n25\n30\n20\n20\n20\n") == []


def test_numeros_que_nao_sao_db_ficam_de_fora():
    # Fora de -10..120 ou não múltiplo de 5: não é a tabela de limiares.
    md = "kHz .25 .50 1 2 3 4 6 8\nV.A.\n12\n17\n20\n20\n20\n20\n20\n20\n"
    assert la.ler(md) == []


def test_mesma_orelha_repetida_em_duas_paginas_conta_uma_vez():
    tabelas = la.ler(SOC + "\n" + SOC)
    assert [t.lado for t in tabelas] == ["OD", "OE"]


# Salud: os dois gráficos lado a lado, com o eixo de dB de cada um intercalado, e as tabelas de via aérea embaixo,
# OD à esquerda e OE à direita, cada uma só com o rótulo "dB". O "ÓSSEA AÉREA" girado cai no meio do cabeçalho.
SALUD = """Exame Audiométrico
## OUVIDO DIREITO

## OUVIDO ESQUERDO

0,125
0,25
0,5
1
2
3
4
6
8
(kHz)

## dB

## dB

-10
-10
0
0
10
10
20
20
30
30
Nível de Audição em Decibéis (dB)
kHz
0,25
0,5
1
2
3
4
6
8
kHz
0,25
0,5

## ÓSSEA AÉREA

1
2
3
4
6
8

## dB

15
10
5
10
10
20
5
10

## dB

10
5
10
5
-5
10
5
40
kHz
0,5
1
2
3
4
kHz
0,5
1
2
3
4

## dB

## NDG

Meatoscopia: Sem Obstrução"""


def _layout_salud() -> list[LinhaPosicionada]:
    """As linhas da Salud com a posição: os títulos e a tabela da OD à esquerda, os da OE à direita."""
    linhas_md = SALUD.split("\n")
    layout = []
    blocos_db = [i for i, l in enumerate(linhas_md) if l == "## dB"]
    od_db, oe_db = blocos_db[2], blocos_db[3]
    for i, texto in enumerate(linhas_md):
        if not texto:
            continue
        if "DIREITO" in texto:
            x = 1500
        elif "ESQUERDO" in texto:
            x = 6800
        elif od_db < i < oe_db:
            x = 800 + 400 * (i - od_db)
        elif i > oe_db:
            x = 5800 + 400 * (i - oe_db)
        else:
            x = 500
        layout.append(LinhaPosicionada(texto=texto, pagina=5, caixa=(x - 50, 100 * i, 100, 80), linha_markdown=i))
    return layout


def test_salud_orelha_pela_posicao_e_eixo_de_fora():
    tabelas = la.ler(SALUD, _layout_salud())
    assert [(t.lado, t.valores, t.frequencias) for t in tabelas] == [
        ("OD", [15, 10, 5, 10, 10, 20, 5, 10], [0.25, 0.5, 1, 2, 3, 4, 6, 8]),
        ("OE", [10, 5, 10, 5, -5, 10, 5, 40], [0.25, 0.5, 1, 2, 3, 4, 6, 8]),
    ]
    assert tabelas[1].acima() == [(8, 40)]


def test_salud_sem_layout_fica_sem_orelha():
    assert [(t.lado, t.valores[:2]) for t in la.ler(SALUD)] == [(None, [15, 10]), (None, [10, 5])]


def test_eixo_do_audiograma_nao_e_limiar():
    assert la._eh_eixo([-10, -10, 0, 0, 10, 10, 20, 20, 30, 30])
    assert la._eh_eixo([-10, 0, 10, 20, 30, 40])
    assert not la._eh_eixo([-10, -5, 0, 0, 10, 10])
    assert not la._eh_eixo([10, 10, 20, 20, 30, 30])


# Títulos das duas orelhas na mesma faixa, acima de duas tabelas lado a lado: o último título acima da tabela da
# esquerda é o "Orelha Esquerda", e a OD saía como OE.
LADO_A_LADO = """Medição Orelha Direita Meatoscopia
Medição Orelha Esquerda Meatoscopia
Frequência (Hz)
250
500
1K
2k
3k
4k
6k
8k
Via Aérea
20
10
15
10
10
15
15
30"""


def test_titulos_lado_a_lado_decidem_pela_posicao():
    linhas_md = LADO_A_LADO.split("\n")
    # Títulos em x 400 (OD) e 5000 (OE) na mesma altura; frequências e valores da tabela da esquerda de 1000 a 3400.
    xs = {0: 400, 1: 5000, 2: 400, 11: 400}
    layout = [LinhaPosicionada(texto=t, pagina=5, caixa=(xs.get(i, 1000 + 300 * ((i - 3) % 9)), 2480 if i < 2 else 2800 + i,
                                                       100, 80), linha_markdown=i)
              for i, t in enumerate(linhas_md)]
    assert [t.lado for t in la.ler(LADO_A_LADO)] == ["OE"]
    assert [t.lado for t in la.ler(LADO_A_LADO, layout)] == ["OD"]


def test_grade_com_o_valor_embaixo_do_rotulo():
    # Cisviver (22/12/2026): o OCR separa os números dos rótulos e só a posição os liga.
    hz = ["250", "500", "1000", "2000", "3000", "4000", "6000", "8000"]
    texto, linhas = [], []

    def linha(t, x, y):
        texto.append(t)
        linhas.append(LinhaPosicionada(texto=t, pagina=9, caixa=(x, y, 300, 60), linha_markdown=len(texto) - 1))

    for lado, y in (("OD", 3000), ("OE", 3600)):
        for n, f in enumerate(hz):
            linha(f"{lado} {f}" + (" VA" if n < 2 else ""), 1000 + 600 * n, y)
        for n in range(2, 8):
            linha("VA", 1000 + 600 * n, y + 100)
    valores = {3000: [15, 15, 15, 15, 10, 10, 15, 25], 3600: [15, 20, 10, 10, 5, 20, 55, 30]}
    for y, vs in valores.items():
        for n, v in enumerate(vs):
            linha(str(v), 1000 + 600 * n, y + (100 if n < 2 else 200))
    od, oe = la.ler("\n".join(texto), linhas)
    assert (od.lado, od.valores, od.alterado) == ("OD", valores[3000], False)
    assert (oe.lado, oe.acima()) == ("OE", [(6, 55), (8, 30)])
    assert la.ler("\n".join(texto)) == []
