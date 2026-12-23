"""Carga 037 das regras de exame (23/12/2026): a espirometria só vale com o laudo no PDF.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:
  PYTHONPATH=back-end back-end/.venv/bin/python -m pytest \
      back-end/tests/test_regras_exames_carga_037.py -q --noconftest
"""
import pytest

from app.services import laudo_evidencia, regras_identificacao as ri

ASO = " ESPIROMETRIA 10 11 2026 SPIROMETRY CP COR PULMONALE "


@pytest.fixture(autouse=True)
def _regras_com_cargas():
    ri.fixar(ri.regras_com_cargas())
    yield
    ri.fixar()


@pytest.mark.parametrize("laudo", [
    "EXAME ESPIROMETRIA INDICE ESPIROMETRICOS DENTRO DOS PADROES DE NORMALIDADE",
    "PROVA DE FUNCAO PULMONAR",
    "RESULTADOS DE TESTE DE FUNCOES PULMONARES",
    "PULMONARY FUNCTION REPORT",
    "EXAME ESPIROMETRIA DATA DE EMISSAO DO LAUDO 07 12 2026 SOLICITANTE NULL NORMAL",
    "DISTURBIO VENTILATORIO RESTRITIVO LEVE",
    "CVF 4 32 VEF1 3 51",
])
def test_laudo_de_espirometria_e_reconhecido(laudo):
    assert laudo_evidencia.falta_laudo("ESPIROMETRIA", f"{ASO}{laudo} ") is None


@pytest.mark.parametrize("texto", [
    "",
    "SENDO DETECTADO NO EXAME COMPLEMENTAR DE ESPIROMETRIA REALIZADO EM QUE POSSUO UMA ALTERACAO RESPIRATORIA",
    "ANAMNESE PARA ESPIROMETRIA",
    "04 EXAMES ACUIDADE VISUAL ESPIROMETRIA AUDIOMETRIA TONAL",
])
def test_so_a_citacao_nao_vale_como_laudo(texto):
    assert laudo_evidencia.falta_laudo("ESPIROMETRIA", f"{ASO}{texto} ") == "ESPIROMETRIA"
