from pathlib import Path

import pytest
from PyPDF2 import PdfReader, PdfWriter

from reordena import estrategias, pdf
from reordena.paginas import Leitura, Pagina, dividir_markdown, paginacao, tipo_da_pagina

MARKDOWN = """
<!-- pagina 1 -->
<!-- leitura pagina=1 confianca=95.2 palavras=120 baixa=0.03 -->

## AUDIOMETRIA TONAL
Orelha direita

<!-- pagina 2 -->
<!-- leitura pagina=2 confianca=0.0 palavras=0 baixa=0.00 -->


<!-- pagina 3 -->
<!-- leitura pagina=3 confianca=91.0 palavras=300 baixa=0.10 -->

## ATESTADO DE SAÚDE OCUPACIONAL
Exames complementares: Audiometria, Hemograma
Página 1 de 1
"""


def test_dividir_markdown_uma_leitura_por_pagina():
    layout = [[1, 0, 0, 10, 10, []], [3, 5, 5, 10, 10, []]]
    leituras = dividir_markdown(MARKDOWN, layout, total_paginas=4)

    assert [l.numero for l in leituras] == [1, 2, 3, 4]
    assert leituras[0].texto.startswith("## AUDIOMETRIA TONAL")
    assert (leituras[0].confianca, leituras[0].palavras) == (95.2, 120)
    assert leituras[1].texto == "" and leituras[1].palavras == 0
    assert "<!--" not in leituras[2].texto
    assert leituras[3] == Leitura(numero=4)  # não marcada pelo OCR: vazia
    assert [len(l.linhas) for l in leituras] == [1, 0, 1, 0]


def test_tipo_e_paginacao():
    leituras = dividir_markdown(MARKDOWN, [], total_paginas=3)
    assert [tipo_da_pagina(l) for l in leituras] == ["audiometria", "em_branco", "aso"]
    assert paginacao(leituras[2]) == (1, 1)
    assert paginacao(Leitura(1, texto="Pág. 3/2")) is None
    assert paginacao(Leitura(1, texto="Folha 2/3")) == (2, 3)


def test_por_tipo_poe_aso_primeiro_e_branco_no_fim():
    leituras = dividir_markdown(MARKDOWN, [], total_paginas=3)
    paginas = [Pagina.de_leitura(l) for l in leituras]
    sugestoes = {s["nome"]: s["ordem"] for s in estrategias.sugerir(paginas)}

    assert sugestoes["original"] == [1, 2, 3]
    assert sugestoes["por_tipo"] == [3, 1, 2]


@pytest.mark.parametrize("ordem", [[1, 2], [1, 1, 2], [0, 1, 2], [1, 2, 4]])
def test_validar_ordem_recusa_o_que_nao_e_permutacao(ordem):
    with pytest.raises(ValueError):
        estrategias.validar_ordem(ordem, 3)


def test_reordenar_pdf(tmp_path: Path):
    escritor = PdfWriter()
    larguras = [100, 200, 300]  # cada página com largura diferente, para identificá-la
    for largura in larguras:
        escritor.add_blank_page(width=largura, height=100)
    original = tmp_path / "original.pdf"
    with original.open("wb") as f:
        escritor.write(f)

    saida = tmp_path / "saida.pdf"
    saida.write_bytes(pdf.reordenar(original, [3, 1, 2]))

    assert pdf.contar_paginas(saida) == 3
    assert [int(p.mediabox.width) for p in PdfReader(str(saida)).pages] == [300, 100, 200]


def test_aso_primeiro_e_voucher_por_ultimo():
    textos = [
        "## VOUCHER\nExames: ASO periódico, Audiometria",
        "## AUDIOMETRIA TONAL",
        "## ATESTADO DE SAÚDE OCUPACIONAL",
        "## HEMOGRAMA COMPLETO\nHemoglobina 14 g/dL",
    ]
    paginas = [Pagina.de_leitura(Leitura(i, texto=t, palavras=50)) for i, t in enumerate(textos, 1)]
    assert [p.tipo for p in paginas] == ["voucher", "audiometria", "aso", "laboratorio"]
    assert estrategias.por_tipo(paginas) == [3, 2, 4, 1]


def _tipo(texto: str) -> str:
    return tipo_da_pagina(Leitura(1, texto=texto, palavras=50))


# Casos medidos nos documentos de dezembro/2026 (STC-1347); textos sintéticos.
LAB_RODAPE_PSICOLOGICO = (
    "Sistema Nacional de Acreditação\nCentral de Atendimento\nwww.lab.com.br\n## LABORATÓRIO\n"
    + "linha\n" * 10
    + "## HEMOGRAMA\nHemácias 5,33 x10⁶/mm³\n"
    "Os resultados de laboratório sofrem influência de estados fisiológicos, psicológicos, uso de medicamentos"
)
LAB_RODAPE_TOXICOLOGICO = (
    "saiba mais\nDB DIAGNÓSTICOS\nPaciente: FULANO\n" + "linha\n" * 10
    + "Material: SORO\nValores de referência: 70 a 99\nR.T. Unidade Toxicológico Dr. Fulano"
)
LAB_SEM_ANALITO_DA_LISTA = (
    "CLÍNICA EXEMPLO\nPaciente: FULANO\n" + "linha\n" * 10
    + "HEPATITE C - ANTICORPOS\nMétodo: QUIMIOLUMINESCÊNCIA\nMaterial: SORO\nValores de referência: NÃO REAGENTE"
)
TOXICOLOGICO_DE_LABORATORIO = (
    "LABORATÓRIO EXEMPLO\nPaciente: FULANO\n" + "linha\n" * 10
    + "EXAME TOXICOLÓGICO - JANELA DE DETECÇÃO 90 DIAS\nCocaína: negativo\nMaconha (THC): negativo\nAnfetaminas: negativo"
)
EMAIL_QUE_CITA_ASO = (
    "atendimento@clinica.com\nDe:\nAgendamento <agenda@exemplo.com>\nEnviado em:\n1 de dezembro de 2026\n"
    "Para:\natendimento@clinica.com\nAssunto: Agendamento\n"
    "Você deverá imprimir o KIT (ASO e ficha médica) que serão utilizados durante o atendimento. Audiometria."
)


@pytest.mark.parametrize(
    "texto, esperado",
    [
        (LAB_RODAPE_PSICOLOGICO, "laboratorio"),
        (LAB_RODAPE_TOXICOLOGICO, "laboratorio"),
        (LAB_SEM_ANALITO_DA_LISTA, "laboratorio"),
        (TOXICOLOGICO_DE_LABORATORIO, "toxicologico"),
        (EMAIL_QUE_CITA_ASO, "outro"),
        ("BR MED\nComprovante de Recebimento de ASO\nADMISSIONAL\nRecebi a via do atestado", "outro"),
        ("ASO - ASSESSORIA EM SAÚDE OCUPACIONAL\nAUDIOMETRIA OCUPACIONAL\nOrelha direita", "audiometria"),
        ("ital\nASO ATESTADO DE SAÚDE OCUPACIOHAL\nNome: FULANO", "aso"),  # erro de OCR no fim da palavra
        ("VIX\nCódigo\n## ASO\nFM.COP.MED/001\nApto", "aso"),  # sigla como título da linha
        ("## ATESTADO DE SAÚDE OCUPACIONAL\nExames: Toxicológico, Cocaína, Maconha, Anfetamina", "aso"),
    ],
)
def test_tipo_dos_casos_de_dezembro(texto, esperado):
    assert _tipo(texto) == esperado


def test_fora_do_topo_vale_o_termo_mais_acima_e_nao_a_ordem_da_lista():
    # "psicológico" vem antes de "laboratorio" na lista, mas está no rodapé.
    texto = "Cabeçalho\n" * 12 + "GLICOSE 98 mg/dL\n" + "linha\n" * 30 + "estados psicológicos"
    assert _tipo(texto) == "laboratorio"
