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


# Glicemia: formatos de laboratório medidos em 09/12/2026 (772 glicemias lidas ficavam sem referência).
def _glic(depois, idade=40):
    lida = leitor.ler_valores("GLICOSE\nRESULTADO: 88 mg/dL\n" + depois, idade_paciente=idade)["glicemia"]
    return (lida.faixa.minimo, lida.faixa.maximo, lida.faixa.teto_exclusivo) if lida.faixa else None


def test_glicemia_duas_classes_sem_rotulo_vale_a_primeira():
    assert _glic("70,0 A 99 MG/DL\n100 A 126 MG/DL\nSUGERIMOS CURVA GLICEMICA") == (70.0, 99.0, False)


def test_glicemia_rotulo_normal_depois_da_faixa():
    assert _glic("65,0 A 99,0 MG/DL NORMAL\n100,0 A 125,0 MG/DL ALTERADO INVESTIGAR\n> 126,0 MG/DL SUGERE DIABETES") \
        == (65.0, 99.0, False)


def test_glicemia_normal_na_tabela_de_diagnostico():
    assert _glic("VALOR DE REFERENCIA GLICEMIA EM JEJUM NORMAL 70 A 99 MG/DL DIAGNOSTICO DE DIABETES\n"
                 "NORMAL INFERIOR A 100 MG/DL PRE-DIABETES 100 A 125 MG/DL")[:2] == (70.0, 99.0)


def test_glicemia_jejum_e_sem_jejum():
    assert _glic("EM JEJUM 65 A 99 MG/DL\nSEM JEJUM 70 A 140 MG/DL") == (65.0, 99.0, False)


def test_glicemia_so_pre_diabetes_impresso():
    assert _glic("GLICEMIA DE JEJUM ENTRE 100 MG/DL E 125 MG/DL CONDICAO ANTERIORMENTE DENOMINADA GLICEMIA DE "
                 "JEJUM ALTERADA, HOJE PRE-DIABETES.") == (None, 100.0, True)


def test_glicemia_adulto_e_acima_de_60():
    tabela = ("CRIANCA 60,0 A 100,0\nADULTO 70,0 A 105,0\n> 60 ANOS 80,0 A 115,0\n> 70 ANOS 83,0 A 110,0\n"
              "COMENTARIO SEGUNDO OS CRITERIOS")
    assert _glic(tabela, 40)[:2] == (70.0, 105.0)
    assert _glic(tabela, 64)[:2] == (80.0, 115.0)
    assert _glic(tabela, 75)[:2] == (83.0, 110.0)


def test_glicemia_idade_em_meses():
    assert _glic("VALORES DE REFERENCIA SUPERIOR A 1 MES 70 A 99 MG/DL RESULTADOS ANTERIORES 93 MG/DL")[:2] == (70.0, 99.0)


def test_glicemia_so_adultos_ao_lado_de_criancas():
    assert _glic("VALORES DE REFERENCIA ADULTOS 74-106 MG/DL CRIANCAS 60-100 MG/DL NEONATOS 1 DIA 40-60 MG/DL")[:2] \
        == (74.0, 106.0)
    assert _glic("VALORES DE REFERENCIA CRIANCAS 60 100 MG/DL ADULTOS 74 100 MG/DL >60 ANOS 82 115 MG/DL", 64)[:2] \
        == (82.0, 115.0)


def test_glicemia_faixa_antes_do_valor():
    lida = leitor.ler_valores("GLICEMIA, DOSAGEM MATERIAL SORO VALORES DE REFERENCIA DE 70,0 A 100,0 MG/DL "
                              "RESULTADO 85,7 MG/DL NAS 24 HORAS APOS INGESTAO DE ALCOOL", idade_paciente=40)["glicemia"]
    assert (lida.valor, lida.faixa.minimo, lida.faixa.maximo) == (85.7, 70.0, 100.0)


def test_glicemia_125_do_pre_diabetes_nao_e_o_resultado():
    lida = leitor.ler_valores("VALOR DE REFERENCIA 94 MG/DL GLICEMIA DE JEJUM ENTRE 100 MG/DL E GLICOSE 125 MG/DL "
                              "CONDICAO ANTERIORMENTE DENOMINADA GLICEMIA DE JEJUM ALTERADA, HOJE PRE-DIABETES.",
                              idade_paciente=40)["glicemia"]
    assert (lida.valor, lida.faixa.maximo, lida.faixa.teto_exclusivo) == (94.0, 100.0, True)


def test_glicemia_classe_diabetico_nao_e_o_resultado():
    lida = leitor.ler_valores("GLICOSE VALOR DE REFERENCIA NORMAL 65 A 99 MG/DL PRE-DIABETICO 100 A 125 MG/DL "
                              "DIABETICO 126 MG/DL O DIAGNOSTICO DE DIABETES MELLITUS DEVE SEMPRE SER CONFIRMADO PELA "
                              "REPETICAO DO TESTE RESULTADO 138 MG/DL EM OUTRO DIA", idade_paciente=40)["glicemia"]
    assert (lida.valor, lida.faixa.minimo, lida.faixa.maximo) == (138.0, 65.0, 99.0)


def test_glicemia_faixa_seguida_do_historico():
    assert _glic("70 A 99 MG/DL DATA VALOR 94 97 80 88 92 LAUDO CONFERIDO")[:2] == (70.0, 99.0)


def test_glicemia_escala_em_grafico():
    assert _glic("<50 50 70 70 100 100 126 126 600 >600 GLICEMIA MG/DL HIPOGLICEMIA <50 VALORES DE GLICEMIA ENTRE "
                 "70 E 100 MG/DL ENCONTRAM-SE DENTRO DOS INTERVALOS CONSIDERADOS NORMAIS") == (70.0, 100.0, True)


def test_media_estimada_da_hba1c_nao_e_glicemia():
    assert "glicemia" not in leitor.ler_valores("HBA1C 5,4 % GLICEMIA ESTIMAD MEDIA 108 MG/DL", idade_paciente=40)


def test_linha_de_crianca_nao_atrapalha_tabela_por_sexo():
    md = ("Sexo: Masculino\nERITROCITOS 5,5 MILHOES/MM3 CRIANCAS 0 A 3 ANOS 3,0 6,0 MILHOES/MM MASCULINO 3 A 120 ANOS "
          "4,1 A 5,6 MILHOES/MM FEMININO 3 A 120 ANOS 3,6 A 5,3 MILHOES/MM")
    lida = leitor.ler_valores(md, idade_paciente=40).get("eritrocitos")
    assert lida and (lida.faixa.minimo, lida.faixa.maximo) == (4.1, 5.6)
