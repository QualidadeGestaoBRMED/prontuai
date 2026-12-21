"""Leitor do RX de tórax (leitores/qual_rx.py): o formulário OIT como o OCR entrega (09/12/2026).

Medido nos 10.706 documentos aprovados de 09/10 a 08/12: dos 1.316 RX de tórax sem conclusão, 510 passam a normal e
8 a alterado. Ver o cabeçalho de cada regra em qual_rx.py.
"""
import pytest

from app.services.conduta import conduta_sugerida  # noqa: F401 — põe leitores/ no sys.path

import qual_rx  # noqa: E402

TITULO = "RADIOGRAFIA DE TORAX PADRAO OIT\nLEITURA OIT\n1A QUALIDADE TECNICA: 1 2 3 4\n"
FIM = (
    "\n3A ALGUMA ANORMALIDADE PLEURAL CONSISTENTE COM PNEUMOCONIOSE: SIM NAO\n"
    "4A OUTRAS ANORMALIDADES? NAO SIM\n4B SIMBOLOS: AA AT AX BU CA\n"
)


def _rx(meio: str, fim: str = FIM) -> dict:
    r = qual_rx.ler(TITULO + meio + fim)
    return {"oit": r["rx_torax_oit"], "conclusao": r["rx_torax"]}


@pytest.mark.parametrize("b1, esperado", [
    # X sem parênteses, antes da opção
    ("1B RADIOGRAFIA NORMAL: X SIM (FINALIZAR A LEITURA) NAO (PASSE P/ A SECAO 2)", "normal"),
    ("1B RADIOGRAFIA NORMAL: SIM (FINALIZAR A LEITURA) X NAO (PASSE P/ A SECAO 2)", "alterado"),
    # parêntese perdido pelo OCR
    ("1B RADIOGRAFIA NORMAL: X ) SIM ( ) NAO", "normal"),
    # caixa antes da opção e caixa depois da opção
    ("1B RADIOGRAFIA NORMAL: ( ) SIM (X) NAO", "alterado"),
    ("1B RADIOGRAFIA NORMAL SIM (X) NAO ( )", "normal"),
    # caixa sem marca: não decide
    ("1B RADIOGRAFIA NORMAL: SIM ( NAO", "ilegivel"),
])
def test_marca_da_1b(b1, esperado):
    assert _rx(b1 + "\n2A ALGUMA ANORMALIDADE DE PARENQUIMA CONSISTENTE COM PNEUMOCONIOSE: ( ) SIM (X) NAO")["oit"] == esperado


def test_a_marca_da_2a_nao_responde_pela_1b():
    # "(X SIM" perdeu o parêntese de fechamento; o "(X) NAO" que vem depois é a resposta da 2A.
    meio = "1B RADIOGRAFIA NORMAL: (X SIM NAO ALGUMA ANORMALIDADE DE PARENQUIMA CONSISTENTE COM PNEUMOCONIOSE ( ) SIM (X) NAO"
    assert _rx(meio) == {"oit": "normal", "conclusao": "normal"}


@pytest.mark.parametrize("r2a, esperado", [
    # formulário que marca depois da opção ("1X 2 3 4", "SIM NAO X"): o X do "SIM X NAO" é do SIM
    ("SIM NAO X", "normal"),
    # formulário que marca antes da opção: o X do "SIM X NAO" é do NAO
    ("SIM X NAO", "alterado"),
])
def test_sim_x_nao_decide_pela_convencao_da_2a(r2a, esperado):
    meio = ("1B RADIOGRAFIA NORMAL: SIM X NAO COMENTARIO:\n"
            f"2A ALGUMA ANORMALIDADE DE PARENQUIMA CONSISTENTE COM PNEUMOCONIOSE: {r2a}\n2B PEQUENAS OPACIDADES:")
    assert _rx(meio)["oit"] == esperado


def test_sim_x_nao_sem_2a_fica_ilegivel():
    assert _rx("1B RADIOGRAFIA NORMAL: SIM X NAO COMENTARIO:\n2B PEQUENAS OPACIDADES:")["oit"] == "ilegivel"


def test_conclusao_escrita_no_fim_do_formulario():
    fim = FIM + "4C COMENTARIOS: NENHUM COMENTARIO ADICIONADO.\nCONCLUSAO:\n## DENTRO DA NORMALIDADE.\nDR [NOME]\n"
    assert _rx("1B RADIOGRAFIA NORMAL: SIM NAO\n", fim) == {"oit": "normal", "conclusao": "normal"}


def test_conclusao_de_outro_exame_nao_vale_para_o_rx():
    # Sem a seção 4 do formulário, a conclusão normal de outro laudo não responde pelo RX.
    texto = (TITULO + "1B RADIOGRAFIA NORMAL: SIM NAO\n2B PEQUENAS OPACIDADES:\n"
             + "ELETROENCEFALOGRAMA\nCONCLUSAO: SEM ALTERACOES NESTE EXAME.\n")
    assert qual_rx.ler(texto)["rx_torax_oit"] == "ilegivel"


def test_comentario_do_radiologista_com_achado():
    fim = FIM + "4C COMENTARIOS GRANULOMA CALCIFICADO NO LOBO SUPERIOR ESQUERDO\nDATA DA LEITURA: 17/11/2026\n"
    assert _rx("1B RADIOGRAFIA NORMAL COMENTARIO: SIM (FINALIZAR LEITURA) NAO (PASSE PARA A SECAO 2)\n", fim)["oit"] == "alterado"


def test_resumo_escrito_pelos_criterios_da_oit():
    texto = ("LAUDO RADIOGRAFICO SEGUNDO OS CRITERIOS DA OIT\nTORAX OIT\n1. QUALIDADE: ADEQUADA\n"
             "2. PARENQUIMA PULMONAR: CATEGORIA 0 AUSENCIA DE PROFUSAO.\n3. ALTERACOES DE PLEURA: - AUSENTES\n"
             "4. OUTRAS ALTERACOES: AUSENTES.\n")
    assert qual_rx.ler(texto)["rx_torax_oit"] == "normal"


def test_laudo_da_coluna_na_mesma_linha_nao_entra_no_torax():
    texto = ("RX DIGITAL DO TORAX (1 INCIDENCIA) TRANSPARENCIA PULMONAR NORMAL. SEIOS COSTOFRENICOS LIVRES. "
             "AREA CARDIACA E AORTA NORMAIS. RX DIGITAL DA COLUNA LOMBOSSACRA (2 INCIDENCIAS) "
             "OSTEOFITOS MARGINAIS DIFUSOS NOS CORPOS LOMBARES.\nDR [NOME] CRM 0000\n")
    r = qual_rx.ler(texto)
    assert r["rx_torax_laudo"] == "descritivo" and r["rx_torax_achados"] == "" and r["rx_torax"] == "normal"


# --- Marca da 1B perdida por formato (21/12/2026): conferidos na imagem de 30 PDFs de 15/11 a 15/12 ----------------

@pytest.mark.parametrize("b1, esperado", [
    # "RADIOLOGIA NORMAL" no lugar de "RADIOGRAFIA NORMAL"
    ("1B RADIOLOGIA NORMAL: 1 2 3 4 COMENTARIO: X SIM (FINALIZAR A LEITURA) NAO (PASSE PARA A SECAO 2)", "normal"),
    # caixa entre a opção e a instrução dela
    ("1B RADIOGRAFIA NORMAL 1(X ),2( ),3( ),4() COMENTARIO: SIM ( X )(FINALIZAR A LEITURA) NAO ( (PASSE PARA A SECAO 2)",
     "normal"),
    ("1B RADIOGRAFIA NORMAL COMENTARIO: SIM ( ) (FINALIZAR A LEITURA) NAO (X) (PASSE PARA A SECAO 2)", "alterado"),
])
def test_marca_da_1b_em_outros_formatos(b1, esperado):
    assert _rx(b1 + "\n2A ALGUMA ANORMALIDADE DE PARENQUIMA CONSISTENTE COM PNEUMOCONIOSE:")["oit"] == esperado


OIT_2022 = (
    "FOLHA DE LEITURA RADIOLOGICA - CLASSIFICACAO INTERNACIONAL DE RADIOGRAFIAS DE PNEUMOCONIOSE - OIT 2022\n"
    "1 QUALIDADE TECNICA:\n## X\n1 2 3 4\n"
    "## 2A\n## ALGUMA ANORMALIDADE DE PARENQUIMA\n## CONSISTENTE COM PNEUMOCONIOSE:\n"
    "SIM (complete 2B e 2C)\n## X\nNÃO (passe para a seção 3)\n## 2B\n## PEQUENAS OPACIDADES:\n"
    "## 3A\n## ALGUMA ANORMALIDADE PLEURAL\n## CONSISTENTE COM PNEUMOCONIOSE:\n"
    "SIM (complete 3B, 3C e 3D)\n## X\nNÃO (passe para a seção 4)\n## 3B\n## PLACAS PLEURAIS:\n"
    "## 4A\n## OUTRAS ANORMALIDADES:\n{r4a}\n## 4B\nSÍMBOLOS (VIDE LEGENDA NO VERSO):\naa at ax bu ca\n"
)


@pytest.mark.parametrize("r4a, esperado", [
    ("SIM (complete 4B)\n## X\nNÃO (finalizar a leitura)", "normal"),
    ("## X\nSIM (complete 4B)\nNÃO (finalizar a leitura)", "alterado"),
    # 4A sem marca: não decide
    ("SIM (complete 4B)\nNÃO (finalizar a leitura)", "ilegivel"),
])
def test_oit_2022_sem_a_1b_decide_pelas_secoes(r4a, esperado):
    """O modelo OIT 2022 não tem a 1B; o X do NAO das seções 2A, 3A e 4A vem no OCR."""
    r = qual_rx.ler(OIT_2022.format(r4a=r4a))
    assert r["rx_torax_oit"] == esperado
