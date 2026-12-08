"""Features 2026-12-01.19: laboratório feito sem valor lido diz por quê (tabela mista v.29).

`sem_resultado` dos parâmetros de laboratório vira `nao_lido` (o laudo está no texto, o leitor não tirou o valor) ou
`nao_anexado` (o parâmetro só aparece na lista do ASO, no pedido ou na carta). Exame que não é de laboratório continua
com `sem_resultado`. Mudou a regra no treino (conduta_treino/ocr_lote/v29/motivo.py): mude aqui junto.
"""
import pytest

from app.services.conduta import conduta_sugerida as cs

import motivo_sem_resultado as motivo  # noqa: E402 — leitores/ entra no sys.path pelo conduta_sugerida

SO_LISTA = "ASO\nExames realizados: GLICEMIA DE JEJUM - 19/01/2026\nConclusão: apto\n"
LAUDO_ILEGIVEL = "ASO\nGLICEMIA DE JEJUM\nMaterial: soro  Método: enzimático\nResultado: ilegível\n"


@pytest.fixture(autouse=True)
def sem_openai(monkeypatch):
    monkeypatch.setattr(cs, "_ficha_plana", lambda entrada, valores_conhecidos=(): {"fonte": "sem_ficha"})


def test_versao_das_features_e_a_19():
    assert cs.VERSAO_FEATURES == "2026-12-01.19"


@pytest.mark.parametrize("md, esperado", [(SO_LISTA, "nao_anexado"), (LAUDO_ILEGIVEL, "nao_lido")])
def test_sem_resultado_vira_o_motivo(md, esperado):
    linha = cs.features_do_documento(md, "2026-01-20", ["GLICEMIA DE JEJUM"], [])
    assert linha["versao_features"] == "2026-12-01.19"
    assert linha["glicemia__realizado"] == "sim" and linha["glicemia__valor"] is None
    assert linha["glicemia__status"] == esperado


def test_so_mexe_no_sem_resultado_do_laboratorio():
    linha = {"glicemia__status": "normal", "colesterol__status": "ausente", "hba1c__status": "sem_resultado",
             "audiometria__resultado": "sem_resultado"}
    motivo.aplicar(linha, SO_LISTA)
    assert linha == {"glicemia__status": "normal", "colesterol__status": "ausente", "hba1c__status": "nao_anexado",
                     "audiometria__resultado": "sem_resultado"}


def test_lista_do_aso_e_creatinina_da_urina_nao_sao_laudo():
    norm = lambda md: motivo.ne._texto_normalizado(md)[0]  # noqa: E731
    assert not motivo.laudo_presente(norm("CREATININA - 19/01/2026\n"), "creatinina")
    assert not motivo.laudo_presente(norm("CREATININA\nMaterial: urina\nResultado: 120 mg/dL\n"), "creatinina")
    assert motivo.laudo_presente(norm("CREATININA\nResultado: ### mg/dL\n"), "creatinina")
