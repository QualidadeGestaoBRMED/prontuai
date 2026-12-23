"""Carga 038 das regras de exame (23/12/2026): o laudo do toxicológico capilar prova o exame.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:
  PYTHONPATH=back-end back-end/.venv/bin/python -m pytest \
      back-end/tests/test_regras_exames_carga_038.py -q --noconftest
"""
import pytest

from app.services import laudo_evidencia, regras_identificacao as ri

ASO = " MEDICO RESPONSAVEL PELO PCMSO TOXICOLOGICO CAPILAR 10 12 2026 "
CAPILAR = ("ORIGEM DA COLETA CABELO JANELA DE DETECCAO 90 DIAS ANFETAMINA 0 2 NG MG NAO DETECTADO COCAINA 0 5 NG MG "
           "NAO DETECTADO MACONHA THC 0 05 NG MG NAO DETECTADO MORFINA 0 2 NG MG NAO DETECTADO ")
CUSTODIA = ("CADEIA DE CUSTODIA COMPRIMENTO DO SEGMENTO DE PELO COLETADO JANELA DE DETECCAO 180 DIAS DROGAS ANALISADAS "
            "ANFETAMINA COCAINA BENZOILECGONINA MACONHA THC MORFINA ")
URINA = ("MATERIAL URINA COCAINA NEGATIVO 300 NG ML CANABINOIDES THC NEGATIVO 50 NG ML ANFETAMINA NEGATIVO 1000 NG ML "
         "OPIACEOS NEGATIVO 300 NG ML BENZOILECGONINA NEGATIVO ")


@pytest.fixture(autouse=True)
def _regras_com_cargas():
    ri.fixar(ri.regras_com_cargas())
    yield
    ri.fixar()


def test_laudo_do_capilar_prova_o_exame():
    assert laudo_evidencia.evidencia_de_faltante("TOXICOLOGICO CAPILAR", ASO + CAPILAR)


@pytest.mark.parametrize("texto", ["", CUSTODIA, URINA, CUSTODIA + URINA])
def test_urina_e_cadeia_de_custodia_nao_provam_o_capilar(texto):
    assert laudo_evidencia.evidencia_de_faltante("TOXICOLOGICO CAPILAR", ASO + texto) is None


def test_o_toxicologico_de_urina_segue_na_regra_dele():
    assert laudo_evidencia.evidencia_de_faltante("TOXICOLOGICO", ASO + URINA)
