"""Carga 031 das regras de exame (15/12/2026): psicossocial exige laudo e o clique vai ao título do laudo.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:
  PYTHONPATH=back-end back-end/.venv/bin/python -m pytest \
      back-end/tests/test_regras_exames_carga_031.py -q --noconftest
"""
import pytest

from app.services import laudo_evidencia, layout_ocr, regras_identificacao as ri
from app.services.workflow_service import _normalizar_busca


@pytest.fixture(autouse=True)
def _regras_com_cargas():
    ri.fixar(ri.regras_com_cargas())
    yield
    ri.fixar()


def test_carga_so_tem_regras_validas_com_exemplos_que_conferem():
    for nome in ri.CARGAS:
        for registro in ri.ler_carga(nome)["regras"]:
            assert ri.conferir_exemplos(registro) == [], registro["chave"]


def test_carga_nao_muda_a_carga_inicial():
    # O gabarito da 019 (`test_regras_identificacao_regressao`) continua valendo sobre a semente sem cargas.
    chaves_019 = {r["chave"] for r in ri.ler_semente()["regras"]}
    chaves = {r["chave"] for r in ri.regras_com_cargas()}
    assert chaves_019 <= chaves and "marca_laudo.psicossocial" in chaves - chaves_019


ASO = """# ATESTADO DE SAÚDE OCUPACIONAL
## Procedimentos realizados
## CLÍNICO OCUPACIONAL 10/12/2026
## AVALIAÇÃO PSICOSSOCIAL 10/12/2026
Riscos ergonômicos e psicossociais: ausentes.
## Conclusão
Paciente é considerado apto.
"""


def _falta(markdown: str) -> bool:
    return laudo_evidencia.falta_laudo(" AVALIACAO PSICOSSOCIAL ", f" {_normalizar_busca(markdown)} ") is not None


def test_psicossocial_so_na_lista_do_aso_falta():
    assert _falta(ASO)


def test_psicossocial_com_a_anamnese_esta():
    assert not _falta(ASO + "\n## AVALIAÇÃO PSICOSSOCIAL\nAnamnese para Trabalho em Altura e Espaço Confinado\n")


def test_psicossocial_com_o_laudo_do_psicologo_esta():
    assert not _falta(ASO + "\nParecer: apto.\nPsicóloga responsável CRP 06/12345\n")


@pytest.mark.parametrize("exame, linha", [
    ("RADIOGRAFIA DE TORAX PADRAO OIT", "FOLHA DE LEITURA RADIOLOGICA CLASSIFICACAO INTERNACIONAL DE RADIOGRAFIAS DE PNEUMOCONIOSE OIT 2011"),
    ("AVALIACAO PSICOLOGICA", "LAUDO PSICOLOGICO"),
    ("ESPIROMETRIA", "ESPIROMETRIA"),
])
def test_titulo_principal(exame, linha):
    assert any(p.search(f" {linha} ") for p in layout_ocr.titulos_principais_do_exame(f" {exame} "))


@pytest.mark.parametrize("exame, linha", [
    ("RADIOGRAFIA DE TORAX PADRAO OIT", "PEQUENAS OPACIDADES"),
    ("AVALIACAO PSICOLOGICA", "CRP 19 1799"),
    ("ESPIROMETRIA", "FVC"),
])
def test_palavra_de_conteudo_nao_e_titulo_principal(exame, linha):
    assert not any(p.search(f" {linha} ") for p in layout_ocr.titulos_principais_do_exame(f" {exame} "))
    assert any(p.search(f" {linha} ") for p in layout_ocr.titulos_do_exame(f" {exame} "))
