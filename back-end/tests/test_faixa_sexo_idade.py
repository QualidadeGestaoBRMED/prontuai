"""Faixa de referência pela linha de sexo e idade do paciente (09/12/2026).

Laudo real de creatinina (Modec), com a ordem embaralhada pelo OCR e sem dados do paciente: o homem de 43 anos tem
faixa 0,84 a 1,25, e 1,32 é acima. A leitura antiga pegava a de "acima de 50 anos" (0,81 a 1,44) e dava normal, e a
regra da empresa para creatinina acima não disparava.
"""
from app.services import normalidade_exames as tela
from app.services.conduta import conduta_sugerida as cs  # põe a pasta dos leitores no sys.path

import normalidade_exames as leitor  # noqa: E402

CREATININA = """## CREATININA

Material: Soro

## VALORES DE REFERÊNCIA:

Método
Jaffé sem desproteinização
Creatinina:
RFGe pela fórmula CKD-EPI 2021
Neonato
0,50 a 1,20 mg/dL
Crianças menores de 1 ano
0,40 a 0,70 mg/dL

## RESULTADO:

{valor}
mg/dL
Crianças entre 1 e 12 anos:
0,50 a 1,20 mg/dL
Mulheres
:
0,66 a 1,09 mg/dL
RITMO DE FILTRAÇÃO GLOMERULAR ESTIMADO
Homens até 50 anos
0,84 a 1,25 mg/dL
Mulheres maiores de 18 anos:
51
mL/min/1,73 m²
Homens acima de 50 anos
0,81 a 1,44 mg/dL
Homens maiores de 18 anos
69
mL/min/1,73 m²
"""
GLICOSE = """## GLICOSE
Material: Soro
Resultado: {valor} mg/dL
Valores de referência:
De 1 a 17 anos: 50 a 100 mg/dL
De 18 a 59 anos: 74 a 100 mg/dL
Acima de 60 anos: 75 a 121 mg/dL
"""


def _faixa(modulo, texto, idade, chave):
    lida = modulo.ler_valores(texto, idade_paciente=idade)[chave]
    return (lida.faixa.minimo, lida.faixa.maximo) if lida.faixa else None


def test_creatinina_homem_43_anos_usa_a_faixa_ate_50():
    texto = "Sexo: Masculino\n" + CREATININA.format(valor="1,32")
    for modulo in (leitor, tela):
        assert _faixa(modulo, texto, 43, "creatinina") == (0.84, 1.25)


def test_creatinina_homem_60_anos_usa_a_faixa_acima_de_50():
    texto = "Sexo: Masculino\n" + CREATININA.format(valor="1,32")
    assert _faixa(leitor, texto, 60, "creatinina") == (0.81, 1.44)


def test_creatinina_mulher_nao_pega_linha_de_homem():
    texto = "Sexo: Feminino\n" + CREATININA.format(valor="1,32")
    assert _faixa(leitor, texto, 43, "creatinina") != (0.84, 1.25)


def test_sem_idade_fica_a_leitura_de_sempre():
    texto = "Sexo: Masculino\n" + CREATININA.format(valor="1,32")
    assert leitor._faixa_por_sexo_e_idade(leitor.PARAMETROS["creatinina"], leitor.normalizar(texto), "M", None) is None


def test_glicose_por_idade():
    for idade, faixa in ((43, (74.0, 100.0)), (65, (75.0, 121.0))):
        assert _faixa(leitor, GLICOSE.format(valor="99"), idade, "glicemia") == faixa


def test_creatinina_acima_vira_feature_acima_e_dispara_a_regra():
    texto = "Sexo: Masculino\nIdade: 43 anos\n" + CREATININA.format(valor="1,32")
    f = cs.features_do_documento(texto, "2026-12-01", [], [])
    assert f["creatinina__status"] == "acima" and (f["creatinina__ref_min"], f["creatinina__ref_max"]) == (0.84, 1.25)
