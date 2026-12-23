"""Exame que o BRNET não pediu: só aparece, como extra, se estiver de fato no PDF (23/12/2026).

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:
  PYTHONPATH=back-end back-end/.venv/bin/python -m pytest \
      back-end/tests/test_nao_pedidos_sem_laudo.py -q --noconftest
"""
import re
import unicodedata

import pytest

from app.services import laudo_evidencia, regras_identificacao as ri

ASO = (
    "Procedimentos realizados / Performed procedures\nExames complementares\n"
    "Uréia 10/12/2026\nEspirometria 10/12/2026\nAcuidade visual 10/12/2026\nPure tone audiometry\n"
    "Conclusão / Conclusion\nPaciente é considerado APTO\n" + "Texto do ASO sem resultado algum.\n" * 12
)


@pytest.fixture(autouse=True)
def _regras_com_cargas():
    ri.fixar(ri.regras_com_cargas())
    yield
    ri.fixar()


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto)
    texto = "".join(c for c in texto if not unicodedata.combining(c)).upper()
    return re.sub(r"[^A-Z0-9]+", " ", texto).strip()


def tirar(exame, status, markdown, pedido=False):
    comparativo = [{"exame": "CLÍNICO OCUPACIONAL", "status": "encontrado"}, {"exame": exame, "status": status}]
    tirados = laudo_evidencia.tirar_nao_pedidos_sem_laudo(
        comparativo, markdown, normalizar, lambda e: pedido or e == "CLÍNICO OCUPACIONAL")
    assert comparativo[0] == {"exame": "CLÍNICO OCUPACIONAL", "status": "encontrado"}
    return tirados, [i["status"] for i in comparativo[1:]]


@pytest.mark.parametrize("status", ["encontrado", "extra_no_ocr"])
@pytest.mark.parametrize("exame", ["URÉIA", "ESPIROMETRIA", "ACUIDADE VISUAL", "PURE TONE AUDIOMETRY", "EXAME_EXTRA_1"])
def test_so_citado_na_lista_nao_aparece(exame, status):
    assert tirar(exame, status, ASO) == ([exame], [])


@pytest.mark.parametrize("status", ["encontrado", "extra_no_ocr"])
@pytest.mark.parametrize("exame, laudo", [
    ("URÉIA", "URÉIA\nResultado: 32 mg/dL"),
    ("ESPIROMETRIA", "LAUDO DE ESPIROMETRIA\nCVF 4,32 VEF1 3,51"),
    ("ACUIDADE VISUAL", "ATESTADO DE ACUIDADE VISUAL\nOD 20/20 OE 20/20"),
])
def test_com_laudo_no_pdf_aparece_como_extra(exame, laudo, status):
    assert tirar(exame, status, ASO + laudo) == ([], ["extra_no_ocr"])


def test_exame_pedido_nao_e_tocado():
    assert tirar("URÉIA", "encontrado", ASO, pedido=True) == ([], ["encontrado"])


def test_sem_texto_do_pdf_nao_mexe():
    assert tirar("URÉIA", "extra_no_ocr", "") == ([], ["extra_no_ocr"])
