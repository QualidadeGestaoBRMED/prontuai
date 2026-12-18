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
