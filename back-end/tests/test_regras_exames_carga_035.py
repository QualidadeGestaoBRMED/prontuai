"""Carga 035 das regras de exame (23/12/2026): etanol na urina, triglicérides e lipidograma por fração.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:
  PYTHONPATH=back-end back-end/.venv/bin/python -m pytest \
      back-end/tests/test_regras_exames_carga_035.py -q --noconftest
"""
import pytest

from app.services import laudo_evidencia, regras_identificacao as ri


@pytest.fixture(autouse=True)
def _regras_com_cargas():
    ri.fixar(ri.regras_com_cargas())
    yield
    ri.fixar()


def _prova(exame: str, texto: str) -> bool:
    return laudo_evidencia.evidencia_de_faltante(exame, f" {texto} ") is not None


def test_etanol_com_o_material_partido_pelo_ocr():
    assert _prova("ETANOL URINARIO", "ETANOL MATERI AL URI NA COLETADO EM 02 12 2026 RESUL TADO 1 0 MG L")


def test_etanol_no_soro_nao_prova_o_urinario():
    assert not _prova("ETANOL URINARIO", "ETANOL MATERIAL SORO COLETADO EM 02 12 2026 RESULTADO 1 0 MG L")


def test_triglicerides_com_resultado():
    assert _prova("TRIGLICERIDEOS", "TRIGLICERIDES DATA DE COLETA 09 12 2026 MATERIAL BIOLOGICO SORO RESULTADO 148 MG DL")


def test_triglicerideos_so_citado_nao_prova():
    assert not _prova("TRIGLICERIDEOS", "TRIGLICERIDEOS 09 12 2026 ESPIROMETRIA 09 12 2026")


def test_lipidograma_exige_tres_componentes_com_resultado():
    cabecalho = "DATA E HORA DE COLETA 11 12 2026 08 52 DATA E HORA DE LIBERACAO 11 12 2026 14 42 MATERIAL BIOLOGICO SORO METODO ENZIMATICO VALOR DE REFERENCIA RESULTADO"
    total, hdl, trig = (f"{n} {cabecalho} 56 5 MG DL COLETA PROPRIA" for n in ("COLESTEROL TOTAL", "COLESTEROL HDL", "TRIGLICERIDEOS"))
    assert _prova("LIPIDOGRAMA", f"{trig} {total} {hdl}")
    assert not _prova("LIPIDOGRAMA", f"{total} {hdl}")
