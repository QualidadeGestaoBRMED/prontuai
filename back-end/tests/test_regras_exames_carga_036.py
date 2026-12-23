"""Carga 036 das regras de exame (23/12/2026): nomes e formatos de laudo que deixavam o exame "só na lista".

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:
  PYTHONPATH=back-end back-end/.venv/bin/python -m pytest \
      back-end/tests/test_regras_exames_carga_036.py -q --noconftest
"""
import pytest

from app.services import evidencia_laboratorio as ev, laudo_evidencia, regras_identificacao as ri


@pytest.fixture(autouse=True)
def _regras_com_cargas():
    ri.fixar(ri.regras_com_cargas())
    yield
    ri.fixar()


@pytest.mark.parametrize("exame, laudo", [
    ("ÁCIDO TRANS-TRANSMUCÔNICO", "Ácido Trans Mucônico Pré-Jornada\n224,18 \u00b5g/g de creatinina"),
    ("ÁCIDO TRANS-TRANSMUCÔNICO", "ÁCIDO TRASMUCÔNICO\nRESULTADO\nINDETECTAVEL mcg/L"),
    ("HEMOGLOBINA GLICADA", "HEMOGLOBINA GLICOSILADA\nResultado.: 5,7 %"),
    ("ÁCIDO DELTA AMINOLEVULÍNICO", "DOSAGEM ÁCIDO DELTA AMINOL LEVULÍNICO: Inferior a 1,0 mg/g de Creatinina"),
    ("ÁCIDO TRICLOROACETICO", "Ácido Tricloro Acético\n1,1mg/L"),
    ("ZINCO - URINÁRIO", "ZINCO URINA\nMaterial: Urina\nResultado: 94,55 ug/L"),
    ("BILIRRUBINA TOTAL E FRAÇÕES", "Bilirrubinas Total, Direta e Indireta\n1,46 mg/dL"),
])
def test_laudo_com_outro_nome_e_reconhecido(exame, laudo):
    lista = f"## {exame} 10/12/2026\n" + "Texto do ASO sem resultado algum.\n" * 12
    assert ev.avaliar(lista, exame)[0] == ev.SO_LISTA
    assert ev.avaliar(lista + laudo, exame)[0] == ev.COM_RESULTADO


@pytest.mark.parametrize("exame, texto", [
    ("GLICOSE", "RESULTADO VALOR ES DE REFERENCIA 65 MG DL 70 0 A 99 0 MG DL GLICOSE COLETA 16 11 2026"),
    ("VDRL", "REACAO DE V D R L MATERIAL BIOLOGICO SORO METODO FLOCULACAO RESULTADO NAO REAGENTE"),  # já valia na 019
    ("VDRL", "VDRL MATERIAL SORO RESULTADO NAO REAGENTE"),
    ("TSH", "HORMONIO 2 92 UI ML TIREOESTIMULANTE ULTRASSENSIVEL TSH"),
])
def test_resultado_provado_pelo_conteudo(exame, texto):
    assert laudo_evidencia.evidencia_de_faltante(exame, f" {texto} ")
    assert not laudo_evidencia.evidencia_de_faltante(exame, f" {exame} 10 12 2026 CLINICO OCUPACIONAL ")
