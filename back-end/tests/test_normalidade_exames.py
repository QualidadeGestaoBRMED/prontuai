"""Normalidade e alteração de exames: leitura do valor no laudo, faixas e rotas.

Os textos imitam o markdown do OCR dos laudos reais (layout e ruído); valores,
nomes e CRMs são fictícios.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:

    PYTHONPATH=back-end pytest back-end/tests/test_normalidade_exames.py -q --noconftest
"""
import importlib
import re
import sys
import types
from datetime import datetime

import pytest
from starlette.requests import Request

from app.models.normalidade import AjusteFaixa
from app.models.user import User, UserRole
from app.services import layout_ocr, normalidade_exames as ne


def lido(markdown, chave):
    leitura = ne.ler_valores(markdown).get(chave)
    return leitura.valor if leitura and leitura.valor is not None else (leitura.valor_texto if leitura else None)


# ---------------------------------------------------------------------------
# Leitura do valor
# ---------------------------------------------------------------------------

def test_hba1c_no_layout_em_linhas_separadas():
    md = """## HEMOGLOBINA GLICADA

Valor de referência
Hb Alc:
8,9 %
Normal: Menor que 5,7%
Pré-diabetes: 5,7% a 6,4%
Hb Ala:
0,4 %
"""
    assert lido(md, "hba1c") == 8.9


def test_glicose_com_resultado_antes_da_faixa():
    md = """## GLICOSE DE JEJUM

Valor de referência
Resultado:
69 mg/dL
Glicemia em jejum:
Normal
70 a 99 mg/dL
"""
    assert lido(md, "glicemia") == 69


def test_reticulocitos_percentual_e_quantitativo():
    # Como o Textract entrega o laudo de reticulócitos do laboratório (valores fictícios).
    md = """Reticulócitos
Data de Coleta
23/11/2026 07:31
Material biológico: Sangue total (EDTA)
Método: Azul de Cresil Brilhante
Valores Referenciais
Resultado percentual
0,6 %
Percentual : 0,5 a 1,5 %
Resultado quantitativo
30.180 /mm³
Quantitativo: 25.000 a 75.000/mm3
Glicose em Jejum
"""
    leituras = ne.ler_valores(md)
    assert (leituras["reticulocitos"].valor, leituras["reticulocitos"].faixa.minimo,
            leituras["reticulocitos"].faixa.maximo) == (0.6, 0.5, 1.5)
    assert (leituras["reticulocitos_abs"].valor, leituras["reticulocitos_abs"].faixa.minimo,
            leituras["reticulocitos_abs"].faixa.maximo) == (30180, 25000, 75000)
    assert ne.parametros_do_exame("RETICULÓCITOS") == ("reticulocitos", "reticulocitos_abs")


def test_reticulocitos_contagem_em_linhas_e_nome_no_aso_sem_valor():
    md = """## ATESTADO DE SAÚDE OCUPACIONAL
Exames: HEMOGRAMA COMPLETO, RETICULÓCITOS 23/11/2026, GLICOSE
CONTAGEM DE RETICULOCITOS
Material: Sangue total
Método: Azul de cresil brilhante
Percentual de reticulócitos:
2,40 %
Valor de referência percentual:
0,5 a 2,0 %
"""
    leituras = ne.ler_valores(md)
    assert leituras["reticulocitos"].valor == 2.4
    assert "reticulocitos_abs" not in leituras


def test_vldl_com_teto_e_ldl_vizinho_intacto():
    # Laudo de lipídios como no PDF escaneado do laboratório (valores fictícios).
    md = """COLESTEROL LDL
Método: Enzimático (Calculado) Material: Soro
Resultado: 93,4 mg/dL
Valores de Referência:
Inferior a 150 mg/dL
Nota: Cálculo realizado utilizando a Fórmula de Martin.
COLESTEROL VLDL
Método: Enzimático (Calculado) Material: Soro
Resultado: 52,1 mg/dL
Valores de Referência:
Inferior a 30 mg/dL
"""
    leituras = ne.ler_valores(md)
    assert leituras["ldl"].valor == 93.4
    assert (leituras["vldl"].valor, leituras["vldl"].faixa.maximo) == (52.1, 30)
    assert ne.parametros_do_exame("VLDL") == ("vldl",)
    assert "vldl" in ne.parametros_do_exame("LIPIDOGRAMA (PERFIL LIPÍDICO)")


def test_vldl_sem_referencia_definida():
    md = """VLDL 17 mg/dL
Não há valores de referência definidos para este exame.
"""
    leituras = ne.ler_valores(md)
    assert leituras["vldl"].valor == 17 and leituras["vldl"].faixa is None


def test_data_da_lista_do_aso_nao_e_resultado():
    md = "## Procedimentos realizados\n## GLICEMIA DE JEJUM 15/10/2026\n## HEMOGRAMA COMPLETO COM PLAQUETAS 15/10/2026\n"
    assert ne.ler_valores(md) == {}


def test_glicemia_estimada_da_hba1c_nao_vira_glicemia():
    md = "## HEMOGLOBINA GLICADA\nHbA1c: 9,1 %\nGlicemia estimada média:\n214 mg/dL\n"
    assert lido(md, "glicemia") is None
    assert lido(md, "hba1c") == 9.1


def test_frase_de_referencia_nao_e_resultado():
    # O OCR quebra a nota do laboratório e deixa "200 mg/dL" sozinho na linha.
    md = "A Diretriz SBD recomenda utilizar a glicemia de jejum maior ou igual a 126\n200 mg/dL. Se somente um exame"
    assert lido(md, "glicemia") is None


def test_fim_de_faixa_nao_e_resultado():
    assert lido("GLICOSE\nValor de referência: 70 a 99 mg/dL\n", "glicemia") is None


def test_hemoglobina_nao_pega_glicada_nem_chcm():
    md = (
        "HEMOGLOBINA GLICADA 6,1 %\n"
        "CONCENTRACAO HEMOGLOBINA C.H.G.M 33,60 G/DL 31,0 A 35,0 G/DL\n"
        "HEMOGLOBINA 14,2 G/DL 13,0 A 17,0 G/DL\n"
    )
    assert lido(md, "hemoglobina") == 14.2


def test_numero_colado_em_unidade_nao_e_resultado():
    # Tabela embaralhada: o "3" de "MILHOES/MM3" vinha seguido do "G/DL". O 14,2 logo depois do nome é a
    # hemoglobina (leitor unificado com o do treino, 09/12/2026); a faixa colada nele é a dos eritrócitos e não vale.
    md = "HEMOGLOBINA 14,2 4,70 A 6,00 MILHOES/MM3 G/DL HEMATOCRITO 42,8 %"
    assert lido(md, "hemoglobina") == 14.2
    assert ne.ler_valores(md)["hemoglobina"].faixa is None


def test_plaquetas_formatos():
    assert lido("Plaquetas 148.000 /mm³ 150.000 a 450.000 /mm³", "plaquetas") == 148000
    assert lido("PLAQUETAS 233 MIL/MM3 150 A 450 MIL/MM3", "plaquetas") == 233000
    # "mil" sobrando depois do milhar: o laboratório quis dizer 150.600.
    assert lido("PLAQUETAS 150.600 MIL/MM3 150 A 450 MIL/MM3", "plaquetas") == 150600


def test_plaquetas_nao_pega_crm_nem_ano():
    assert lido("HEMOGRAMA COMPLETO COM PLAQUETAS DRA. FULANA MEDICA CRM 52.0123237-1", "plaquetas") is None
    assert lido("CONTAGEM DE PLAQUETAS FONTES GREER, J. 2003. WINTROBE S CLINICAL", "plaquetas") is None


def test_leucocitos_da_urina_nao_valem():
    md = (
        "SEDIMENTO QUANTITATIVO LEUCOCITOS 57.700 /ML INFERIOR A 25.000 /ML\n"
        "## LEUCOGRAMA\nLEUCOCITOS 6.890 4.000 A 10.000\n"
    )
    assert lido(md, "leucocitos") == 6890


def test_leucocitos_sem_milhar_com_unidade():
    assert lido("LEUCOCITOS 10600 MM 3 4.000 A 12.000 MM 3", "leucocitos") == 10600


def test_valor_impossivel_e_descartado():
    md = "HEMOGLOBINA GLICADA NA MESMA AMOSTRA. BETA LIPOPROTEINA 56,9 38,6A 69.4 %"
    assert lido(md, "hba1c") is None


def test_vdrl_qualitativo():
    assert lido("## VDRL SORO\nValor de referência\nResultado: Positivo 1/4 Negativo", "vdrl") == "Positivo 1/4"
    assert lido("VDRL Valor de referência: Não reagente Resultado: Reagente 1/2", "vdrl") == "Reagente 1/2"
    assert lido("VDRL\nResultado:\nNão reagente", "vdrl") == "Não reagente"


# ---------------------------------------------------------------------------
# Exame do BRNET → parâmetros
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("exame,esperado", [
    ("HEMOGRAMA COMPLETO COM PLAQUETAS", ne._HEMOGRAMA),
    ("TRIAGEM TOXICOLÓGICO", ne._TOXICOLOGICO),
    ("EXAME TOXICOLÓGICO DE LARGA JANELA", ne._TOXICOLOGICO),
    ("GLICEMIA DE JEJUM", ("glicemia",)),
    ("GLICOSE", ("glicemia",)),
    ("HEMOGLOBINA GLICADA", ("hba1c",)),
    ("LIPIDOGRAMA (PERFIL LIPÍDICO)", ("colesterol", "hdl", "ldl", "vldl", "triglic")),
    ("COLESTEROL TOTAL E FRAÇÕES", ("colesterol", "hdl", "ldl", "vldl", "triglic")),
    ("COLESTEROL HDL", ("hdl",)),
    ("COLESTEROL LDL", ("ldl",)),
    ("COLESTEROL NÃO HDL", ()),
    ("COLESTEROL VLDL", ("vldl",)),
    ("COLESTEROL TOTAL", ("colesterol",)),
    ("TRIGLICERÍDEOS", ("triglic",)),
    ("CREATININA SÉRICA", ("creatinina",)),
    ("URÉIA", ("ureia",)),
    ("TGO (AST)", ("tgo",)),
    ("TGP (ALT)", ("tgp",)),
    ("GGT (GAMA-GT)", ("ggt",)),
    ("VDRL", ("vdrl",)),
    ("CARBOXI-HEMOGLOBINA", ("ibe_carboxi_hb",)),
    ("AUDIOMETRIA TONAL", ()),
    ("CLÍNICO OCUPACIONAL", ()),
])
def test_parametros_do_exame(exame, esperado):
    assert ne.parametros_do_exame(exame) == esperado


# ---------------------------------------------------------------------------
# Avaliação do documento
# ---------------------------------------------------------------------------

LAUDO = """## Procedimentos realizados
## GLICEMIA DE JEJUM 15/10/2026
## HEMOGRAMA COMPLETO COM PLAQUETAS 15/10/2026
## AUDIOMETRIA TONAL 15/10/2026

## GLICOSE DE JEJUM
Resultado: 182 mg/dL   Valor de referência: 70 a 99 mg/dL

## HEMOGRAMA
HEMOGLOBINA 11,2 g/dL 12,0 a 15,5
LEUCOCITOS 6.000 /mm³ 4.000 a 10.000
"""
TABELA = [
    {"exame": "GLICEMIA DE JEJUM", "status": "encontrado"},
    {"exame": "HEMOGRAMA COMPLETO COM PLAQUETAS", "status": "encontrado"},
    {"exame": "AUDIOMETRIA TONAL", "status": "encontrado"},
    {"exame": "CREATININA", "status": "faltante"},
]


def test_avaliar_documento():
    itens = ne.avaliar_documento(LAUDO, TABELA)
    # Audiometria não tem valor; creatinina faltou e não tem laudo para ler.
    assert [i["exame"] for i in itens] == ["GLICEMIA DE JEJUM", "HEMOGRAMA COMPLETO COM PLAQUETAS"]
    glic = itens[0]["parametros"][0]
    assert (glic["valor"], glic["situacao"], glic["referencia"]) == (182, ne.ACIMA, "70 a 99 mg/dL")
    hemo = {p["chave"]: p for p in itens[1]["parametros"]}
    assert hemo["hemoglobina"]["situacao"] == ne.ABAIXO
    assert hemo["leucocitos"]["situacao"] == ne.NORMAL
    assert hemo["plaquetas"]["situacao"] == ne.SEM_RESULTADO


def test_sem_brnet_le_pelos_exames_do_pdf():
    # Expedição fechada: sem Comparação Detalhada, os exames vêm do OCR.
    exames_ocr = ["GLICEMIA DE JEJUM", "GLICOSE", "HEMOGRAMA", "AUDIOMETRIA TONAL", "CID"]
    itens = ne.avaliar_pelo_documento(LAUDO, exames_ocr)
    # GLICOSE repete a glicemia e não vira item; audiometria e CID não têm valor.
    assert [i["exame"] for i in itens] == ["GLICEMIA DE JEJUM", "HEMOGRAMA"]
    glic = itens[0]["parametros"][0]
    assert (glic["valor"], glic["situacao"]) == (182, ne.ACIMA)
    hemo = {p["chave"]: p["situacao"] for p in itens[1]["parametros"]}
    assert hemo == {"hemoglobina": ne.ABAIXO, "leucocitos": ne.NORMAL, "plaquetas": ne.SEM_RESULTADO}


def test_sem_brnet_valor_lido_fora_da_lista_do_ocr_nao_se_perde():
    # O OCR não listou exame nenhum, mas os valores estão no laudo.
    itens = ne.avaliar_pelo_documento(LAUDO, [])
    por_exame = {i["exame"]: i["parametros"] for i in itens}
    assert set(por_exame) == {"Glicose em jejum", "Hemoglobina", "Leucócitos"}
    assert por_exame["Glicose em jejum"][0]["situacao"] == ne.ACIMA
    assert por_exame["Hemoglobina"][0]["situacao"] == ne.ABAIXO


def test_sem_brnet_e_sem_valor_lido_fica_vazio():
    assert ne.avaliar_pelo_documento("## AUDIOMETRIA TONAL\nSem alterações", ["AUDIOMETRIA TONAL"]) == []


def test_texto_faixa():
    assert ne.texto_faixa("hba1c", ne.FaixaLaudo(None, 5.6)) == "até 5,6 %"
    assert ne.texto_faixa("colesterol", ne.FaixaLaudo(None, 190, True)) == "abaixo de 190 mg/dL"
    assert ne.texto_faixa("plaquetas", ne.FaixaLaudo(150000, 450000)) == "150.000 a 450.000 /mm³"
    assert ne.texto_faixa("glicemia", None) == "faixa não identificada no laudo"
    assert ne.texto_faixa("vdrl", None) == "Não reagente"


# Layout do laboratório que trouxe o caso (DB Diagnósticos, nov/2026): a faixa vem
# depois de repetir o nome do exame, o diferencial traz percentual e contagem com
# uma faixa cada, e o toxicológico é uma substância por linha.
LAUDO_DB = """## GLICOSE DE JEJUM

Valor de referência
Resultado:
89 mg/dL
Glicemia em jejum:
Normal
70 a 99 mg/dL
Diagnóstico de Diabetes Mellitus tipo 2:
Normal Inferior a 100 mg/dL
Pré-diabetes mellitus...: 100 a 125 mg/dL

## HEMOGRAMA COMPLETO

## SÉRIE VERMELHA

Valores de Referência

## ERITRÓCITOS

5,04 milhões/mm³
4,10 a 5,60 milhões/mm³

## HEMOGLOBINA

15,4 g/dL
12,5 a 17,0 g/dL

## VCM

89,9 µm³
80,0 a 99,9 µm³

## HCM

30,5 pg
23,8 a 33,4 pg

## LEUCÓCITOS

7.600 /mm³
3.600 a 12.000 /mm³

## SEGMENTADOS

32 %
2.432 /mm³
40 a 75
1.440 a 9.000 /mm³

## BASÓFILOS

2%
152 /mm³
0 2 %
o a 240 /mm³

## LINFÓCITOS

56 %
4.256 /mm³
20 a 45 %
720 a 5.400 /mm³

## SÉRIE PLAQUETÁRIA

Valor de referência
Plaquetas: 224.000 /mm³
150.000 a 450.000 /mm³

## VPM:

## 9,6 fL

Masculino:
7,4 a 11,4 fL
Feminino:
7,9 a 10,8 fL

Sexo: Masculino

## TRIAGEM TOXICOLÓGICA

Valor de referência
Anfetaminas:
Negativo
Negativo
Cocaína:
Positivo
Negativo
Maconha - Tetrahidrocanabinol: Negativo
Negativo
Metanfetamina:
Negativo
Negativo
"""


def test_faixa_depois_de_repetir_o_nome_do_exame():
    glic = leitura(LAUDO_DB, "glicemia")
    assert (glic.valor, glic.faixa, ne.classificar(glic)) == (89, ne.FaixaLaudo(70, 99), ne.NORMAL)


@pytest.mark.parametrize("chave,valor,faixa,situacao", [
    ("eritrocitos", 5.04, (4.1, 5.6), ne.NORMAL),
    ("hemoglobina", 15.4, (12.5, 17), ne.NORMAL),
    ("vcm", 89.9, (80, 99.9), ne.NORMAL),
    ("hcm", 30.5, (23.8, 33.4), ne.NORMAL),
    ("leucocitos", 7600, (3600, 12000), ne.NORMAL),
    # Percentual e contagem, cada um com a sua faixa, uma depois da outra.
    ("segmentados", 32, (40, 75), ne.ABAIXO),
    ("segmentados_abs", 2432, (1440, 9000), ne.NORMAL),
    ("linfocitos", 56, (20, 45), ne.ACIMA),
    ("linfocitos_abs", 4256, (720, 5400), ne.NORMAL),
    # "0 2 %" sem conector e "o a 240" com a letra no lugar do zero.
    ("basofilos", 2, (0, 2), ne.NORMAL),
    ("basofilos_abs", 152, (0, 240), ne.NORMAL),
    ("plaquetas", 224000, (150000, 450000), ne.NORMAL),
    # Faixa por sexo, com o sexo impresso no laudo.
    ("vpm", 9.6, (7.4, 11.4), ne.NORMAL),
])
def test_hemograma_completo(chave, valor, faixa, situacao):
    lida = leitura(LAUDO_DB, chave)
    assert (lida.valor, (lida.faixa.minimo, lida.faixa.maximo), ne.classificar(lida)) == (valor, faixa, situacao)


def test_hemoglobina_corpuscular_media_nao_e_a_hemoglobina():
    md = "HEMOGLOBINA CORPUSCULAR MEDIA 30,5 pg 26 a 34 pg\nCONCENTRACAO DE HEMOGLOBINA CORPUSCULAR MEDIA 33 g/dL 32 a 36"
    assert lido(md, "hemoglobina") is None
    assert lido(md, "hcm") == 30.5
    assert lido(md, "chcm") == 33


def test_hemacias_do_sedimento_urinario_nao_sao_eritrocitos():
    assert lido("HEMACIAS 3 /campo\nHEMACIAS 5.000 /mL", "eritrocitos") is None


def test_toxicologico_por_substancia():
    leituras = ne.ler_valores(LAUDO_DB)
    # Vale a primeira palavra (o resultado); a segunda é a referência.
    assert leituras["tox_anfetaminas"].valor_texto == "Negativo"
    assert ne.classificar(leituras["tox_cocaina"]) == ne.ALTERADO
    assert leituras["tox_maconha"].valor_texto == "Negativo"
    # "METANFETAMINA" não é lida como anfetamina.
    assert leituras["tox_metanfetamina"].valor_texto == "Negativo"
    assert ne.texto_faixa("tox_cocaina", leituras["tox_cocaina"].faixa) == "Negativo"
    assert lido("Cocaína: Não detectado", "tox_cocaina") == "Não detectado"
    assert ne.classificar(ne.ler_valores("Cocaína: Não detectado")["tox_cocaina"]) == ne.NORMAL


def test_toxicologico_nao_le_resultado_de_outro_campo():
    # Ficha clínica: o "POSITIVO" é do fator RH, longe da palavra "maconha".
    assert lido("Uso de maconha\nTipagem sanguínea A B AB O Fator RH positivo negativo", "tox_maconha") is None
    # Exame de cabelo: "não foi detectado" não é "detectado".
    assert lido("MORFINA 0.2 ng/mg\nResultado final: não foi detectado o uso de substâncias", "tox_morfina") is None
    # Dentro do alcance: "COCAINA E METABOLITOS POSITIVO".
    assert lido("Cocaína e metabólitos Positivo Sem observações", "tox_cocaina") == "Positivo"


def test_faixa_estendida_nao_troca_faixa_ja_lida():
    md = ("COLESTEROL TOTAL Resultado 155 mg/dL Valor de referência com ou sem jejum inferior a 190 mg/dL "
          "Nota: valores de colesterol total iguais ou superiores a 310 mg/dL em adultos")
    assert leitura(md, "colesterol").faixa == ne.FaixaLaudo(None, 190, True)


def test_opcional_so_aparece_quando_lido():
    tabela = [
        {"exame": "HEMOGRAMA COMPLETO", "status": "encontrado"},
        {"exame": "TRIAGEM TOXICOLÓGICO", "status": "encontrado"},
    ]
    hemo, tox = ne.avaliar_documento(LAUDO_DB, tabela)
    chaves = [p["chave"] for p in hemo["parametros"]]
    # Ordem do laudo; o que o laboratório não imprimiu (RDW, monócitos) não aparece.
    assert chaves[:4] == ["eritrocitos", "hemoglobina", "vcm", "hcm"]
    assert "rdw" not in chaves and "monocitos" not in chaves
    assert [p["nome"] for p in tox["parametros"]] == ["Anfetaminas", "Metanfetamina", "Cocaína", "Maconha (THC)"]
    # Hemograma sem nada lido: os três obrigatórios como "Não lido".
    hemo, tox = ne.avaliar_documento("## HEMOGRAMA\n## TRIAGEM TOXICOLOGICA", tabela)
    assert [p["chave"] for p in hemo["parametros"]] == ["hemoglobina", "leucocitos", "plaquetas"]
    # Toxicológico sem substância lida: uma linha "Não lido", não "Não se aplica".
    assert [(p["nome"], p["situacao"]) for p in tox["parametros"]] == [("Resultado", ne.SEM_RESULTADO)]


# ---------------------------------------------------------------------------
# Faixa impressa no laudo. Os textos vêm de formatos vistos na cópia de produção
# de 03/11/2026; valores e nomes são fictícios.
# ---------------------------------------------------------------------------

def leitura(markdown, chave):
    return ne.ler_valores(markdown)[chave]


@pytest.mark.parametrize("markdown,chave,faixa,situacao", [
    ("GLICOSE 88 mg/dL VALOR DE REFERENCIA 60,0 99,0 MG/DL", "glicemia", (60, 99, False), ne.NORMAL),
    ("HEMOGLOBINA 12,7 g/dL 13,0 a 17,5 g/dL", "hemoglobina", (13, 17.5, False), ne.ABAIXO),
    ("PLAQUETAS 148.000 /mm³ 140.000 a 400.000 /mm³", "plaquetas", (140000, 400000, False), ne.NORMAL),
    ("PLAQUETAS 201.000 MIL/MM3 150 A 400 METODO AUTOMACAO", "plaquetas", (150000, 400000, False), ne.NORMAL),
    # O OCR trocou o ponto do milhar por espaço ("3.500" virou "3 500").
    ("LEUCOCITOS GLOBAL 4.800 CELS. /MM3 3 500 A 10.500 CELS/MM3 BASOFILOS 0,0 %", "leucocitos", (3500, 10500, False), ne.NORMAL),
    ("PLAQUETAS 241.000 /MM3 150 000 A 450 000 /MM3", "plaquetas", (150000, 450000, False), ne.NORMAL),
    # Par sem conector continua sendo par, e não um número só.
    ("PLAQUETAS 233.000 MIL/MM 150 450 MPV 13,3", "plaquetas", (150000, 450000, False), ne.NORMAL),
    # O "3" de MM3 não se junta ao número seguinte.
    ("PLAQUETAS 233.000 MIL/MM3 150 A 450 MIL/MM3", "plaquetas", (150000, 450000, False), ne.NORMAL),
    # O laboratório vale mesmo quando difere da faixa mais comum.
    ("PLAQUETAS 487.000 /mm³ 140.000 a 500.000 /mm³", "plaquetas", (140000, 500000, False), ne.NORMAL),
    ("TGP 56 U/L ATE 55 U/L", "tgp", (None, 55, False), ne.ACIMA),
    # "Inferior a 190": o próprio 190 está fora.
    ("COLESTEROL TOTAL 190 mg/dL ADULTOS ACIMA DE 20 ANOS INFERIOR A 190 MG/DL CRIANCAS INFERIOR A 170",
     "colesterol", (None, 190, True), ne.ACIMA),
    # A classe normal vem antes das outras da tabela.
    ("GLICOSE 99 mg/dL VALORES DE REFERENCIA NORMAL INFERIOR A 100 PRE-DIABETIS MELLITUS DE 100 A 125",
     "glicemia", (None, 100, True), ne.NORMAL),
    ("TRIGLICERIDEOS 89 mg/dL ADULTOS ACIMA DE 20 ANOS COM JEJUM INFERIOR A 150 MG/DL SEM JEJUM INFERIOR A 175",
     "triglic", (None, 150, True), ne.NORMAL),
])
def test_faixa_impressa_no_laudo(markdown, chave, faixa, situacao):
    lida = leitura(markdown, chave)
    assert lida.faixa == faixa
    assert ne.classificar(lida) == situacao


@pytest.mark.parametrize("markdown,chave", [
    # Sem faixa nenhuma.
    ("GLICOSE 86 mg/dL", "glicemia"),
    # Hemácias logo depois da hemoglobina: faixa de outro analito.
    ("HEMOGLOBINA 15,30 g/dL 4,50 a 5,50 10 6/L", "hemoglobina"),
    # Só faixa de recém-nascido à vista.
    ("GLICOSE 97 mg/dL CORDAO UMBILICAL 45,0 A 96,0 PREMATURO 20,0 A 60,0", "glicemia"),
    # Idade não é faixa.
    ("TRIGLICERIDEOS 80 mg/dL VALOR DE REFERENCIA CRIANCAS 0 A 9 ANOS < 75MG/DL", "triglic"),
    ("LEUCOCITOS 5.840 /MM3 4 A 120 ANOS 3.600 A 12.000 MM3", "leucocitos"),
    # Zero à esquerda não é milhar: "0 500" é a contagem do basófilo vizinho.
    ("LEUCOCITOS 6.900 /MM3 0 500 /MM3 BASTONETES", "leucocitos"),
    # Duas colunas sem rótulo.
    ("HEMOGLOBINA 12,7 g/dL 13,0 a 17,5 12,0 a 16,0", "hemoglobina"),
    # Meta de tratamento não é faixa de normalidade.
    ("HEMOGLOBINA GLICADA 6,4 % DIAGNOSTICO ACIMA DE 6,5 META TERAPEUTICA MENOR QUE 7,0%", "hba1c"),
    ("HEMOGLOBINA GLICADA 5,9 % PACIENTES DM1 OU DM2 MENOR QUE 7,0%", "hba1c"),
    # Hora da coleta não é faixa.
    ("TGO 50 U/L DATA HORA 06 51 20 RESULTADO 27 U/L", "tgo"),
])
def test_na_duvida_nao_classifica(markdown, chave):
    lida = leitura(markdown, chave)
    assert lida.faixa is None
    assert ne.classificar(lida) == ne.SEM_REFERENCIA


@pytest.mark.parametrize("sexo,faixa,situacao", [("M", (None, 35, True), ne.NORMAL), ("F", (None, 31, True), ne.ACIMA)])
def test_sexo_impresso_escolhe_a_coluna(sexo, faixa, situacao):
    lida = leitura(f"Sexo: {sexo}\nTGO 32 U/L HOMEM INFERIOR A 35 U/L MULHER INFERIOR A 31 U/L", "tgo")
    assert lida.faixa == faixa
    assert ne.classificar(lida) == situacao


@pytest.mark.parametrize("valor,situacao", [(18, ne.NORMAL), (33, ne.DEPENDE_SEXO), (36, ne.ACIMA)])
def test_sem_sexo_no_documento_mostra_as_duas_faixas(valor, situacao):
    # O documento não diz o sexo: as duas faixas na tela. Normal para um sexo e fora da faixa do outro é "Confira o
    # sexo", sem entrar como alterado; fora das duas é alterado (opção escolhida em 15/12/2026).
    lida = leitura(f"TGO {valor} U/L HOMEM INFERIOR A 35 U/L MULHER INFERIOR A 31 U/L", "tgo")
    assert lida.faixas_por_sexo == ((None, 35, True), (None, 31, True))
    assert ne.classificar(lida) == situacao
    assert ne.texto_referencia(lida, "tgo") == "Homens: abaixo de 35 U/L · Mulheres: abaixo de 31 U/L"
    # A conduta recebe a faixa que cobre as duas: o que depende do sexo não conta como alteração lá.
    assert lida.faixa == (None, 35, True)


def test_sem_sexo_faixa_com_minimo_e_maximo():
    md = "HEMACIAS 6,02 MILHOES/MM3 HOMENS: 4,5 A 6,1 MULHERES: 4,0 A 5,4"
    lida = leitura(md, "eritrocitos")
    assert lida.faixa == (4.0, 6.1, False)
    assert ne.classificar(lida) == ne.DEPENDE_SEXO
    assert ne.classificar(leitura(md.replace("6,02", "3,9"), "eritrocitos")) == ne.ABAIXO
    assert ne.classificar(leitura(md.replace("6,02", "4,2"), "eritrocitos")) == ne.DEPENDE_SEXO
    assert ne.classificar(leitura(md.replace("6,02", "5,0"), "eritrocitos")) == ne.NORMAL


def test_revisor_marca_como_normal_o_que_depende_do_sexo():
    lida = ne.corrigir({"tgo": leitura("TGO 33 U/L HOMEM INFERIOR A 35 U/L MULHER INFERIOR A 31 U/L", "tgo")},
                       {"tgo": {"situacao": "normal"}})["tgo"]
    assert ne.classificar(lida) == ne.NORMAL
    assert lida.situacao_lida == ne.DEPENDE_SEXO


@pytest.mark.parametrize("sexo", ["M", None])
@pytest.mark.parametrize("idades", ["12 ANOS - 19 ANOS", "13 ANOS 19 ANOS"])
def test_sexo_da_faixa_de_adolescente_nao_e_do_adulto(sexo, idades):
    # A divisão por sexo é da faixa de 12 a 19 anos; com o sexo conhecido, o leitor dava 9–22 a adulto (15/12/2026).
    md = (f"TGP ALT MATERIAL SORO RESULTADO 47 U/L VALOR DE REFERENCIA 0 1 ANO 6 A 30 U/L 1 ANO - 13 ANOS 9 A 23 U/L "
          f"{idades} FEMININO 8 A 21 U/L MASCULINO 9 A 22 U/L")
    assert ne.ler_valores(md, sexo_paciente=sexo)["tgp"].faixa is None


# Como o Textract entrega o laudo do Sabin: o resultado numa linha e a referência por sexo nas de baixo.
_SABIN_TGO = """## TRANSAMINASE OXALACÉTICA TGO (AST)

Método Cinético UV-IFCC

## Material: SANGUE


## RESULTADO:

{valor}

## U/L

Valor de referência:
Mulheres: até 32 U/L
Homens: até 40 U/L
50
40
"""


def test_sabin_faixa_por_sexo_abaixo_do_resultado():
    lida = leitura(_SABIN_TGO.format(valor=17), "tgo")
    assert lida.valor == 17
    assert ne.texto_referencia(lida, "tgo") == "Homens: até 40 U/L · Mulheres: até 32 U/L"
    assert ne.classificar(lida) == ne.NORMAL
    # Com o sexo impresso no documento, só a dele.
    lida = leitura("Sexo: Masculino\n" + _SABIN_TGO.format(valor=35), "tgo")
    assert (lida.faixa, lida.faixas_por_sexo) == ((None, 40, False), None)
    assert ne.classificar(lida) == ne.NORMAL


@pytest.mark.parametrize("resultado,lido_esperado,situacao", [
    ("Negativa", "Negativo", ne.NORMAL), ("Positiva", "Positivo", ne.ALTERADO)])
def test_sangue_oculto_sabin(resultado, lido_esperado, situacao):
    md = ("## SANGUE OCULTO - PESQUISA\n\nMétodo Anticorpo Monoclonal Anti-Hemoglobina Humana Imunocromatográfico\n"
          f"Material: FEZES\n\n## RESULTADO:\n\n{resultado}\nValor de referência:\nNegativa\n"
          "Coleta de amostra biológica não realizada pela equipe técnica do Laboratório.")
    lida = leitura(md, "sangue_oculto")
    assert lida.valor_texto == lido_esperado
    assert lida.referencia_texto == "Negativo"
    assert ne.classificar(lida) == situacao


def test_referencia_qualitativa_impressa_no_laudo():
    lida = leitura("METADONA :\nNão reagente\nValor de Referência:\n\n## NÃO REAGENTE\n", "tox_metadona")
    assert ne.texto_referencia(lida, "tox_metadona") == "Não reagente"
    # Sem referência impressa, a do parâmetro.
    assert ne.texto_referencia(leitura("VDRL\nResultado:\nNão reagente", "vdrl"), "vdrl") == "Não reagente"


_SABIN_LIPIDES = """## COLESTEROL TOTAL..:207 mg/dL
## TRIGLICERIDEOS....:95 mg/dL
## COLESTEROL HDL....:38 mg/dL
## COLESTEROL LDL....:148 mg/dL
{grafico}
## COLESTEROL NÃO HDL: 166
Valores referenciais ou alvos terapêuticos para adultos > 20 anos
{tabela}
Valores referenciais para crianças e adolescentes
Parâmetro
Em jejum
Sem jejum
Colesterol Total
< 170 mg/dL
< 170 mg/dL
"""
_TABELA_ROTULO_ANTES = """Parâmetro
Em jejum (12 h)
Sem jejum
Categoria de risco
Colesterol Total
< 190 mg/dL
< 190 mg/dL
Triglicérides
< 150 mg/dL
< 175 mg/dL

## HDL-c

> 40 mg/dL
> 40 mg/dL

## LDL-c

< 115 mg/dL
Baixo"""
# O OCR também põe o rótulo depois dos números: o colesterol pegava o 150 do triglicerídeo.
_TABELA_ROTULO_DEPOIS = """Em jejum (12 h)
Sem jejum
Categoria de risco
Parâmetro
< 190 mg/dL
< 190 mg/dL
Colesterol Total
< 150 mg/dL
< 175 mg/dL
Triglicérides
## HDL-c
> 40 mg/dL
> 40 mg/dL
< 115 mg/dL"""


@pytest.mark.parametrize("tabela,hdl,ldl", [(_TABELA_ROTULO_ANTES, (40, None, False), (None, 115, True)),
                                            (_TABELA_ROTULO_DEPOIS, None, None)])
def test_lipidograma_sabin_tabela_longe_do_valor(tabela, hdl, ldl):
    # O gráfico do histórico entre os valores e a tabela: ela fica ~2.000 letras adiante.
    md = _SABIN_LIPIDES.format(grafico="\n".join(f"{100 + i}\n24/09/21 07:00:40" for i in range(80)), tabela=tabela)
    lidas = ne.ler_valores(md)
    assert (lidas["colesterol"].faixa, ne.classificar(lidas["colesterol"])) == ((None, 190, True), ne.ACIMA)
    assert (lidas["triglic"].faixa, ne.classificar(lidas["triglic"])) == ((None, 150, True), ne.NORMAL)
    assert lidas["hdl"].faixa == hdl
    # LDL: meta por risco cardiovascular, sem um normal; 148 passa até da meta do risco baixo (23/12/2026).
    assert lidas["ldl"].faixa == ldl


# ---------------------------------------------------------------------------
# Rotas
# ---------------------------------------------------------------------------

def usuario(role=UserRole.MANAGER):
    return User(id="gestora", email="gestora@grupobrmed.com.br", name="Gestora", role=role, is_active=True)


def requisicao(metodo="PUT"):
    return Request({
        "type": "http", "method": metodo, "scheme": "http", "server": ("testserver", 80),
        "path": "/v1/normalidade/faixas/glicemia", "raw_path": b"/v1/normalidade/faixas/glicemia",
        "query_string": b"", "headers": [(b"user-agent", b"pytest")], "client": ("127.0.0.1", 1234),
    })


class BancoFalso:
    def __init__(self):
        self.ajustes = {}
        self.documento = None
        self.layout = None

    def get_document_layout(self, document_id):
        return self.layout

    def list_faixas_normalidade(self):
        return list(self.ajustes.values())

    def upsert_faixa_normalidade(self, parametro, minimo, maximo, atualizado_por_id, atualizado_por_email, atualizado_por_nome):
        self.ajustes[parametro] = AjusteFaixa(
            parametro=parametro, minimo=minimo, maximo=maximo, atualizado_por_email=atualizado_por_email,
            atualizado_por_nome=atualizado_por_nome, atualizado_em=datetime(2026, 10, 26, 18, 0),
        )
        return self.ajustes[parametro]

    def delete_faixa_normalidade(self, parametro):
        return self.ajustes.pop(parametro, None) is not None

    def get_document_by_id(self, document_id):
        return self.documento


def carregar(monkeypatch, banco):
    # Mesmo truque de test_credenciado_abordagem.py: importar o router carrega
    # `app.api` inteiro, que cria um cliente da OpenAI e abre o banco na importação.
    monkeypatch.setenv("OPENAI_API_KEY", "chave-de-teste")
    import app.core.config as config
    for chave, valor in {"APP_ENV": "test", "JWT_SECRET_KEY": "x" * 40, "DEV_AUTH_BYPASS": False}.items():
        monkeypatch.setattr(config.settings, chave, valor, raising=False)
    falso = types.ModuleType("app.core.database")
    falso.user_db = banco
    monkeypatch.setitem(sys.modules, "app.core.database", falso)
    for nome in ("app.core.auth", "app.api.v1.normalidade"):
        sys.modules.pop(nome, None)
    return importlib.import_module("app.api.v1.normalidade")


def test_lista_parametros_sem_faixa_cadastrada(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso())
    lista = {p.parametro: p for p in rota.listar_parametros(current_user=usuario(UserRole.CHECKER))}
    assert lista["glicemia"].unidade == "mg/dL"
    assert lista["vdrl"].qualitativo and lista["vdrl"].normal_texto == "Não reagente"
    # Cadastrar faixa saiu: a rota de ajuste não existe mais.
    assert not hasattr(rota, "ajustar_faixa")


def test_normalidade_do_documento(monkeypatch):
    banco = BancoFalso()
    banco.documento = types.SimpleNamespace(ocr_markdown=LAUDO, result_payload={"tabela_comparacao": TABELA})
    rota = carregar(monkeypatch, banco)
    resposta = rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.CHECKER))
    assert resposta.habilitada
    assert resposta.itens[0].parametros[0].situacao == "acima"
    assert resposta.itens[0].parametros[0].referencia == "70 a 99 mg/dL"
    assert resposta.itens[1].parametros[0].situacao == "abaixo"


def test_normalidade_do_documento_traz_a_conclusao_dos_laudos_a_parte(monkeypatch):
    # A audiometria da tabela sai em `laudos`, não em `itens`: a tela do médico e a fila seguem só com o laboratório
    # (18/12/2026).
    banco = BancoFalso()
    banco.documento = types.SimpleNamespace(
        ocr_markdown=LAUDO + "\n## AUDIOMETRIA\nAudiômetro calibrado\nLimiares auditivos dentro dos padrões de normalidade\n",
        result_payload={"tabela_comparacao": TABELA})
    rota = carregar(monkeypatch, banco)
    resposta = rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.CHECKER))
    assert "AUDIOMETRIA TONAL" not in [i.exame for i in resposta.itens]
    assert [i.exame for i in resposta.laudos] == ["AUDIOMETRIA TONAL"]
    assert resposta.laudos[0].parametros[0].chave == "laudo_audiometria"
    assert resposta.laudos[0].parametros[0].situacao == "normal"


def test_normalidade_do_documento_do_medico_sem_expedicao_em_aberto(monkeypatch):
    # Enviado pelo médico na Conduta Médica, sem expedição em aberto: tabela vazia, lê pelos exames do PDF.
    banco = BancoFalso()
    banco.documento = types.SimpleNamespace(
        ocr_markdown=LAUDO,
        exams_ocr=["GLICEMIA DE JEJUM", "HEMOGRAMA"],
        origem="medico",
        result_payload={"error_code": "NO_OPEN_EXAM_ORDER", "tabela_comparacao": []},
    )
    rota = carregar(monkeypatch, banco)
    resposta = rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.MEDICO))
    assert resposta.origem == "documento"
    assert [i.exame for i in resposta.itens] == ["GLICEMIA DE JEJUM", "HEMOGRAMA"]
    assert resposta.itens[0].parametros[0].situacao == "acima"


def test_normalidade_do_envio_de_clinica_sem_expedicao_nao_le_o_pdf(monkeypatch):
    # Envio de clínica rejeitado por "Expedição em aberto não encontrada": na Checagem fica só o aviso (15/12/2026).
    banco = BancoFalso()
    banco.documento = types.SimpleNamespace(
        ocr_markdown=LAUDO,
        exams_ocr=["GLICEMIA DE JEJUM", "HEMOGRAMA"],
        origem=None,
        result_payload={"error_code": "NO_OPEN_EXAM_ORDER", "tabela_comparacao": []},
    )
    rota = carregar(monkeypatch, banco)
    resposta = rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.CHECKER))
    assert resposta.origem == "brnet"
    assert resposta.itens == []


def test_normalidade_do_documento_com_brnet_diz_a_origem(monkeypatch):
    banco = BancoFalso()
    banco.documento = types.SimpleNamespace(ocr_markdown=LAUDO, result_payload={"tabela_comparacao": TABELA})
    rota = carregar(monkeypatch, banco)
    assert rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.CHECKER)).origem == "brnet"


def test_sender_nao_le_normalidade(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso())
    assert UserRole.SENDER not in rota._LEITORES


# ── onde o valor está no PDF ───────────────────────────────────────────────

def _layout_de(markdown, pagina=1):
    """Layout sintético, como o do OCR: uma entrada por linha com conteúdo, uma
    linha a cada 0,02 da página, e cada caractere com 0,01 de largura."""
    linhas = []
    for bruta in markdown.split("\n"):
        texto = bruta.strip()
        if not texto or texto.startswith("<!--"):
            continue
        texto = texto[3:] if texto.startswith("## ") else texto
        palavras = [[100 * m.start(), 100 * len(m.group())] for m in re.finditer(r"\S+", texto)]
        linhas.append([pagina, 0, 200 * len(linhas), 100 * len(texto), 150, palavras])
    return {"versao": 1, "linhas": linhas}


def _caixa(c):
    return tuple(round(c[k], 2) for k in ("x", "y", "w"))


def test_texto_normalizado_por_linha_e_igual_ao_do_documento_inteiro():
    markdown = "<!-- pagina 1 -->\n## GLICEMIA 15/10/2026\n\nResultado: 182 mg/dL\n15/10/2026\nFIM"
    norm, inicios = ne._texto_normalizado(markdown)
    assert norm == re.sub(r" {2,}", " ", ne._DATA.sub(" ", ne.normalizar(markdown))).strip()
    # Cada linha com conteúdo começa onde o índice diz; a de data some.
    assert [norm[a:].split()[0] for a, _ in inicios] == ["<", "GLICEMIA", "RESULTADO", "FIM"]


def test_valor_lido_vem_com_a_posicao_do_valor_e_do_nome():
    linhas = layout_ocr.alinhar(LAUDO, _layout_de(LAUDO))
    glicose, hemograma = ne.avaliar_documento(LAUDO, TABELA, linhas=linhas)
    loc = glicose["parametros"][0]["localizacao"]
    assert loc["pagina"] == 1
    valor, nome = loc["caixas"]
    # "182 mg/dL" na linha "Resultado: 182 mg/dL ...", e o nome no título do laudo
    # (a lista do ASO, sem valor, não conta).
    assert _caixa(valor) == (0.11, 0.10, 0.09)
    assert _caixa(nome) == (0.0, 0.08, 0.16)
    # Valor e nome na mesma linha: "HEMOGLOBINA 11,2 g/dL".
    valor, nome = hemograma["parametros"][0]["localizacao"]["caixas"]
    assert _caixa(valor) == (0.12, 0.14, 0.09)
    assert _caixa(nome) == (0.0, 0.14, 0.11)
    # Contagem com a unidade de contagem: "6.000 /mm³".
    assert _caixa(hemograma["parametros"][1]["localizacao"]["caixas"][0]) == (0.11, 0.16, 0.10)
    # Plaquetas não foi lida: sem valor, sem posição.
    assert hemograma["parametros"][2]["localizacao"] is None


def test_sem_layout_nao_ha_posicao():
    glicose = ne.avaliar_documento(LAUDO, TABELA)[0]["parametros"][0]
    assert glicose["valor"] == 182 and glicose["localizacao"] is None


def test_trecho_na_linha_usa_a_mesma_ocorrencia_da_leitura():
    linha = layout_ocr.LinhaPosicionada("99 Glicose 99mg/dL", 1, (0, 0, 1800, 100))
    assert ne._trecho_na_linha(linha, ["99"], "") == (0, 2)
    # Segunda ocorrência, colada na unidade.
    assert ne._trecho_na_linha(linha, ["99"], "99 GLICOSE") == (11, 18)


def test_trecho_na_linha_nao_confunde_numero_com_data_ou_outro_numero():
    linha = layout_ocr.LinhaPosicionada("22/10/2026 220 22 mg/dL", 1, (0, 0, 2300, 100))
    assert ne._trecho_na_linha(linha, ["22"], "") == (15, 17)


def test_normalidade_do_documento_com_layout(monkeypatch):
    banco = BancoFalso()
    banco.documento = types.SimpleNamespace(ocr_markdown=LAUDO, result_payload={"tabela_comparacao": TABELA})
    banco.layout = _layout_de(LAUDO)
    rota = carregar(monkeypatch, banco)
    resposta = rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.CHECKER))
    loc = resposta.itens[0].parametros[0].localizacao
    assert loc.pagina == 1 and len(loc.caixas) == 2


# Lipidograma com a faixa por idade (Souza Fidelis, nov/2026): o bloco de adulto
# vem escrito pela idade, longe do valor, e cada exame tem com e sem jejum.
LIPIDOGRAMA = """## COLESTEROL TOTAL

Material: Sangue
Resultado: 132 mg/dL
Valores de Referência:
0 a 2 anos: Não existe valores de referência
estabelecidos para esta faixa etária.
2 a 19 anos:
Com jejum: Inferior a 170 mg/dL
Sem jejum: Inferior a 170 mg/dL
Superior a 19 anos:
Com jejum: Inferior a 190 mg/dL
Sem jejum: Inferior a 190 mg/dL

## COLESTEROL HDL

Resultado: 38 mg/dL
Valor de Referência: Baixo...: : menor que 40 mg/dL
Desejável: maior ou igual a 60 mg/dL
Aceitável: de 41 a 59 mg/dL

## COLESTEROL LDL

Resultado: 135 mg/dL
Valor de Referência: Ótimo.....: : menor que 100 mg/dL
Desejável. de 100 a 129 mg/dL
Limitrofe. : de 130 a 159 mg/dL
Alto......: : de 160 a 189 mg/dL
Triglicérides
Resultado: 160 mg/dL
Valores de Referência:
0 a 9 anos:
Com jejum: Inferior a 75 mg/dL
Sem jejum: Inferior a 85 mg/dL
10 a 19 anos:
Com jejum: Inferior a 90 mg/dL
Sem jejum: Inferior a 100 mg/dL
Superior a 19 anos:
Com jejum: Inferior a 150 mg/dL
Sem jejum: Inferior a 175 mg/dL
"""


@pytest.mark.parametrize("chave,valor,referencia,situacao", [
    ("colesterol", 132, "abaixo de 190 mg/dL", ne.NORMAL),
    # Abaixo do "Baixo: menor que 40"; o "maior ou igual a 60" é a classe de cima.
    ("hdl", 38, "a partir de 40 mg/dL", ne.ABAIXO),
    # Ótimo e desejável vão até 129; 130 em diante é limítrofe.
    ("ldl", 135, "até 129 mg/dL", ne.ACIMA),
    # Com jejum (150), não sem jejum (175).
    ("triglic", 160, "abaixo de 150 mg/dL", ne.ACIMA),
])
def test_lipidograma_com_faixa_por_idade(chave, valor, referencia, situacao):
    lida = leitura(LIPIDOGRAMA, chave)
    assert (lida.valor, ne.texto_faixa(chave, lida.faixa), ne.classificar(lida)) == (valor, referencia, situacao)


def test_faixa_por_idade_sem_bloco_de_adulto_continua_sem_referencia():
    md = "TRIGLICERIDES Resultado: 71 mg/dL Valores de Referência: 0 a 9 anos: Inferior a 75 mg/dL 10 a 19 anos: Inferior a 90 mg/dL"
    assert leitura(md, "triglic").faixa is None


def test_ldl_por_risco_cardiovascular_fica_sem_referencia():
    md = "COLESTEROL LDL 87 mg/dL < 130 < 130 Baixo < 100 < 100 Intermediário < 70 < 70 Alto"
    assert leitura(md, "ldl").faixa is None


def test_hdl_pelo_sexo_do_laudo():
    md = "Sexo: Feminino\nHDL COLESTEROL 42 mg/dL Valor de referência: Homens > 40 mg/dL Mulheres > 45 mg/dL"
    lida = leitura(md, "hdl")
    assert (lida.faixa, ne.classificar(lida)) == (ne.FaixaLaudo(45, None), ne.ABAIXO)


def test_colesterol_nao_hdl_nao_e_o_hdl():
    assert lido("COLESTEROL NAO HDL 154 mg/dL", "hdl") is None


# ---------------------------------------------------------------------------
# Auditoria da tabela de treino da conduta (27/11): textos do OCR em que o
# leitor perdia o resultado ou pegava a referência. Conferidos no PDF.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("md, chave, esperado", [
    # Nome seguido de pontilhado: o ponto solto não é número de faixa.
    ("COLESTEROL TOTAL.\n260 mg/dl", "colesterol", 260),
    ("TRIGLICERIDEOS.\n80 mg/dl", "triglic", 80),
    ("HEMACIAS... 4,72 MILHOES/MM3 4,70 A 6,00 MILHOES/MM3", "eritrocitos", 4.72),
    # "mg/dl" com o l lido como 1.
    ("COLESTEROL HDL.\n65 mg/d1", "hdl", 65),
    # Nome longo das transaminases.
    ("TRANSAMINASE GLUTAMICA OXALACETICA\n26 U/L", "tgo", 26),
    ("TRANSAMINASE GLUTAMICA PIRUVICA\n21 U/L", "tgp", 21),
    # Hífen solto antes do nome.
    ("-COLESTEROL TOTAL.:174 MG/DL", "colesterol", 174),
    ("COLESTEROL -HDL\n42,0 mg/dL", "hdl", 42),
    # HbA1c com o "%" lido como 8, ou sem unidade antes da referência.
    ("Hb A1c:\n4,9 8\nNormal: Menor que 5,7%\nPré-diabetes: 5,7% a 6,4%", "hba1c", 4.9),
    ("Hb Alc:\n4,98\nNormal: Menor que 5,7%", "hba1c", 4.9),
    ("HB A1C 5,4 NORMAL MENOR QUE 5,7% PRE-DIABETES 5,7% A 6,4%", "hba1c", 5.4),
    # Textract: letras trocadas por outro alfabeto e "%" lido como "응".
    ("нь Alc:\n4,8\nNormal: Menor que 5,7%", "hba1c", 4.8),
    ("HBA1C\n:\n4,5\n응", "hba1c", 4.5),
    # Hora da coleta com segundos logo antes do resultado.
    ("GAMA GLUTAMIL TRANSFERASE\nData de recebimento:\n25/07/2025 05:13:28\n8,0 U/L\nHomens até 60,0 U/L", "ggt", 8),
])
def test_auditoria_conduta_resultado_lido(md, chave, esperado):
    assert lido(md, chave) == pytest.approx(esperado)


@pytest.mark.parametrize("md, chave", [
    # Sem o resultado no texto, a referência não vira resultado.
    ("HEMOGLOBINA GLICADA\nNormal: Menor que 5,7%\nPré-diabetes: 5,7% a 6,4%", "hba1c"),
    # "ATÉ" lido como AT6/AID: o limite da referência não é o resultado.
    ("GAMA GLUTAMILTRANSFERASE\nHOMENS AT6 60,0 U/L MULHERES ATE 43,0 U/L", "ggt"),
    ("ALANINA AMINOTRANSFERASE\nMULHERES ATE 31,0 U/L HOMENS AID 41,0 U/L", "tgp"),
    # O hífen colado continua fora.
    ("COLESTEROL NAO-HDL 131 mg/dL", "hdl"),
])
def test_auditoria_conduta_referencia_nao_e_resultado(md, chave):
    assert lido(md, chave) is None


def test_auditoria_conduta_decimal_quebrado_nao_vira_inteiro():
    assert lido("HB A1C . 4 , 7 % VR NORMAL MENOR QUE 5,7%", "hba1c") != 7


@pytest.mark.parametrize("md, chave, esperado", [
    # Nomes da HbA1c do laboratório do RJ e do scanner; "Manor qua" (Menor que) é referência.
    ("HEMOGLOBINA GLICADA\nHb SA1c - Forma estável 8,0 %", "hba1c", 8.0),
    ("HEMOGLOBINA GLICADA\nNormal: Manor qua 5,7%\nHb Ale: 4,8 %\nPre-diabetes: 5,7% a 6,4%", "hba1c", 4.8),
    # Ícone do laudo lido como "0" entre o nome e o resultado.
    ("CREATININA 0 1,11 MG/DL 0,70 A 1,30 MG/DL", "creatinina", 1.11),
    ("GLICOSE 0 95 MG/DL 70 A 99 MG/DL", "glicemia", 95),
])
def test_auditoria_conduta_v23(md, chave, esperado):
    assert lido(md, chave) == pytest.approx(esperado)


def test_zero_de_faixa_continua_referencia():
    # "0 A 5" é faixa, não ícone: o valor de verdade vem depois.
    assert lido("BASTONETES 2 % 0 A 5 %", "bastonetes") == pytest.approx(2)


# Correção do valor lido pelo revisor na Checagem (10/12/2026).

class BancoComCorrecoes(BancoFalso):
    def __init__(self):
        super().__init__()
        self.correcoes = {}
        self.gravadas = []

    def correcoes_normalidade(self, document_id):
        return {k: dict(v) for k, v in self.correcoes.items()}

    def gravar_correcao_normalidade(self, document_id, parametro, campos, valor_lido, user_id, user_email):
        self.gravadas.append((parametro, campos, valor_lido))
        atual = self.correcoes.setdefault(parametro, {"valor": None, "situacao": None})
        atual.update(campos)
        if atual["valor"] is None and atual["situacao"] is None:
            self.correcoes.pop(parametro)


def _requisicao():
    return Request({"type": "http", "method": "PUT", "path": "/", "headers": [], "query_string": b""})


def _documento_em_checagem():
    return types.SimpleNamespace(id="doc-1", ocr_markdown=LAUDO, result_payload={"tabela_comparacao": TABELA},
                                 validation_status="pending", reviewed_by=None)


def test_revisor_corrige_o_valor_e_a_leitura_passa_a_usar_ele(monkeypatch):
    banco = BancoComCorrecoes()
    banco.documento = _documento_em_checagem()
    rota = carregar(monkeypatch, banco)
    from app.models.normalidade import CorrecaoValor

    pedido = _requisicao()
    rota.corrigir_valor("doc-1", CorrecaoValor(parametro="glicemia", valor=92), pedido,
                        current_user=usuario(UserRole.CHECKER))
    assert banco.gravadas == [("glicemia", {"valor": 92}, "182")]
    assert pedido.state.audit["action"] == "normalidade.correcao"
    assert "valor" not in pedido.state.audit["metadata"]  # o valor é dado de saúde: fica fora da trilha
    glicemia = rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.CHECKER)).itens[0].parametros[0]
    assert (glicemia.valor, glicemia.valor_lido, glicemia.situacao) == (92, "182", "normal")

    rota.corrigir_valor("doc-1", CorrecaoValor(parametro="glicemia", valor=None), _requisicao(),
                        current_user=usuario(UserRole.CHECKER))
    glicemia = rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.CHECKER)).itens[0].parametros[0]
    assert (glicemia.valor, glicemia.valor_lido, glicemia.situacao) == (182, None, "acima")


@pytest.mark.parametrize("parametro,valor,trecho", [
    ("glicemia", 5000, "fora do possível"),   # erro de digitação
    ("vdrl", 1, "Só valor numérico"),          # qualitativo
    ("creatinina", 1.0, "não tem valor lido"),  # sem leitura no documento
    ("nao_existe", 1, "Correção inválida"),
])
def test_correcao_recusada(monkeypatch, parametro, valor, trecho):
    from fastapi import HTTPException
    from app.models.normalidade import CorrecaoValor

    banco = BancoComCorrecoes()
    banco.documento = _documento_em_checagem()
    rota = carregar(monkeypatch, banco)
    with pytest.raises(HTTPException) as erro:
        rota.corrigir_valor("doc-1", CorrecaoValor(parametro=parametro, valor=valor), _requisicao(),
                            current_user=usuario(UserRole.CHECKER))
    assert erro.value.status_code == 422 and trecho in erro.value.detail
    assert banco.gravadas == []


def test_revisor_ajusta_o_alterado_para_normal_e_desfaz(monkeypatch):
    from app.models.normalidade import CorrecaoValor

    banco = BancoComCorrecoes()
    banco.documento = _documento_em_checagem()
    rota = carregar(monkeypatch, banco)
    rota.corrigir_valor("doc-1", CorrecaoValor(parametro="glicemia", situacao="normal"), _requisicao(),
                        current_user=usuario(UserRole.CHECKER))
    assert banco.gravadas == [("glicemia", {"situacao": "normal"}, None)]
    glicemia = rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.CHECKER)).itens[0].parametros[0]
    # O valor fica o lido; a situação é a do revisor, e a de antes fica guardada.
    assert (glicemia.valor, glicemia.situacao, glicemia.situacao_lida, glicemia.valor_lido) == (182, "normal", "acima", None)

    # Corrigir o valor depois não desfaz o ajuste; desfazer o ajuste mantém o valor corrigido.
    rota.corrigir_valor("doc-1", CorrecaoValor(parametro="glicemia", valor=150), _requisicao(),
                        current_user=usuario(UserRole.CHECKER))
    assert banco.correcoes["glicemia"] == {"valor": 150, "situacao": "normal"}
    rota.corrigir_valor("doc-1", CorrecaoValor(parametro="glicemia", situacao=None), _requisicao(),
                        current_user=usuario(UserRole.CHECKER))
    glicemia = rota.normalidade_do_documento("doc-1", current_user=usuario(UserRole.CHECKER)).itens[0].parametros[0]
    assert (glicemia.valor, glicemia.situacao, glicemia.situacao_lida) == (150, "acima", None)


_BILIRRUBINAS_EM_BLOCO = """## BILIRRUBINAS

Amostra: Soro
Método: Colorimétrico Ácido Diazo
Resultado:
Direta..: 0,10 mg/dL
Indireta: 0,20 mg/dL
Total...: {total} mg/dL
Valores de Referência:
Recém-nascidos
Bilirrubina Direta: até 0,4 mg/dL
Bilirrubina Total: 1 dia: até 5,1 mg/dL
1 a 2 dias: até 7,2 mg/dL
3 a 5 dias: até 10,3 mg/dL
Crianças, Adolescentes e Adultos
Bilirrubina Direta: até 0,4 mg/dL
Bilirrubina Total: até 1,2 mg/dL
"""


@pytest.mark.parametrize("total, valor, situacao", [("0,30", 0.3, "normal"), ("1,50", 1.5, "acima")])
def test_bilirrubinas_em_bloco_le_o_total_e_nao_a_idade_da_referencia(total, valor, situacao):
    """Staging, 11/12/2026: "Bilirrubina Total: 1 dia: até 5,1" virava resultado de 1 mg/dL. O resultado é o "Total"
    do bloco "Bilirrubinas", e a faixa é a de adulto da tabela."""
    leitura = ne.ler_valores(_BILIRRUBINAS_EM_BLOCO.format(total=total))["bilirrubina"]

    assert leitura.valor == valor
    assert leitura.faixa.maximo == 1.2
    assert ne.classificar(leitura) == situacao


def test_numero_seguido_de_idade_nao_e_resultado():
    markdown = "## BILIRRUBINAS\nValores de Referência:\nBilirrubina Total: 1 dia: até 5,1 mg/dL\n"

    assert "bilirrubina" not in ne.ler_valores(markdown)


# Hemograma do Sabin: colunas "Adultos | Crianças" e as plaquetas em "x 10³/mm³", com o rótulo às vezes depois do valor.
_SABIN_PLAQUETAS_ROTULO_ANTES = (
    "Série Plaquetária\nValores de Referência\nResultados\nAdultos\nCrianças\n\n## PLAQUETAS\n\n193\nx 10³/mm3\n130\na\n450"
    "\n\n## X\n\n10³/mm3\n140 a 500 x 10³/mm3\n\n## VMP\n\n10,2 fl\n6,8 a 12,6\n"
)
_SABIN_PLAQUETAS_ROTULO_DEPOIS = (
    "Série Plaquetária\nResultados\nAdultos\nCrianças\n263\nX 10³/mm3\n130 a 450 X 10³/mm3\n140 a 500\nX 10³/mm3"
    "\n\n## PLAQUETAS\n\n\n## VMP\n\n10,4 fl\n6,8 a 12,6\n"
)


@pytest.mark.parametrize("markdown, valor", [(_SABIN_PLAQUETAS_ROTULO_ANTES, 193000), (_SABIN_PLAQUETAS_ROTULO_DEPOIS, 263000)])
def test_plaquetas_sabin_coluna_do_adulto(markdown, valor):
    lida = ne.ler_valores(markdown)["plaquetas"]

    assert lida.valor == valor
    assert lida.faixa == (130000, 450000, False)


def test_leucocitos_sabin_coluna_do_adulto_depois_do_percentual():
    markdown = ("LEUCOGRAMA VALORES DE REFERENCIA RESULTADO ADULTOS CRIANCAS MENORES DE 8 ANOS % /MM3 % /MM3 % /MM3\n"
                "LEUCOCITOS 6.230 100 3.600 A 11.000 100 4.000 A 14.000\nBASTONETES 0 0 0-5 0 A 550 0-6 0 A 450\n")

    assert ne.ler_valores(markdown)["leucocitos"].faixa == (3600, 11000, False)


def test_colunas_crianca_antes_do_adulto_nao_escolhe():
    # Só o cabeçalho com o adulto primeiro diz qual intervalo é o do adulto.
    markdown = "RESULTADOS CRIANCAS ADULTOS\nPLAQUETAS 193 X 103/MM3 140 A 500 X 103/MM3 130 A 450 X 103/MM3\nVMP 10,2 FL\n"

    assert ne.ler_valores(markdown)["plaquetas"].faixa is None


# Eritrograma do Sabin com a linha embaralhada pelo OCR: as colunas de mulheres, crianças e acima de 70 anos antes do
# rótulo, só a de homens depois do valor. A de homens valia para qualquer um (15/12/2026).
_ERITROGRAMA_EMBARALHADO = (
    "ERITROGRAMA RESULTADOS HOMENS MULHERES CRIANCAS ACIMA DE 70 ANOS HEMACIAS 6,02 MILHOES/MM3 4,50 A 6,10 4,00 A 5,40 "
    "4,07 A 5,37 3,90 A 5,36 12,0 A 15,8 10,5 A 14,0 11,5 A 15,1 HEMOGLOBINA {valor} G/DL 13,0 A 16,5 HEMATOCRITO 49,7 %"
)


@pytest.mark.parametrize("sexo,faixa", [("M", (13.0, 16.5, False)), ("F", (12.0, 15.8, False))])
def test_colunas_embaralhadas_pelo_ocr(sexo, faixa):
    assert ne.ler_valores(_ERITROGRAMA_EMBARALHADO.format(valor="16,8"), sexo_paciente=sexo)["hemoglobina"].faixa == faixa


def test_colunas_embaralhadas_sem_sexo():
    lida = ne.ler_valores(_ERITROGRAMA_EMBARALHADO.format(valor="16,0"))["hemoglobina"]
    assert ne.texto_referencia(lida, "hemoglobina") == "Homens: 13 a 16,5 g/dL · Mulheres: 12 a 15,8 g/dL"
    assert ne.classificar(lida) == ne.DEPENDE_SEXO


# ── casos da Checagem de 15/12/2026 ───────────────────────────────────────────

def test_colesterol_com_a_referencia_com_jejum_antes_do_resultado():
    md = ("Valor (es) de Referência:\n\n## COLESTEROL TOTAL\n\nCom Jejum: < 190,0 mg/dL.\nSem Jejum: < 190,0 mg/dL.\n"
          "Material: Soro\nMétodo: Automatizado\nResultados Anteriores\n"
          "Resultado: 200 mg/dL Data: 06/02/2026 Hora: 08:15:15\n\n## RESULTADO:\n\n207 mg/dL\n")
    leitura = ne.ler_valores(md)["colesterol"]
    assert (leitura.valor_texto, ne.texto_referencia(leitura, "colesterol"), ne.classificar(leitura)) == \
        ("207", "abaixo de 190 mg/dL", ne.ACIMA)


def test_psa_com_a_referencia_entre_o_titulo_e_o_resultado():
    md = ("## Antígeno Prostático Específico Total\nRESULTADO\nINTERVALO DE REFERÊNCIA\nInferior a 4,00 ng/mL\n"
          "PSA Total\n1,34 ng/mL\n")
    leitura = ne.ler_valores(md)["psa"]
    assert (leitura.valor_texto, ne.texto_referencia(leitura, "psa"), ne.classificar(leitura)) == \
        ("1,34", "abaixo de 4 ng/mL", ne.NORMAL)


def test_psa_livre_nao_e_o_total():
    assert "psa" not in ne.ler_valores("## PSA LIVRE\nRESULTADO: 0,30 ng/mL\nValor de referência: inferior a 1,0 ng/mL\n")
    assert ne.parametros_do_exame("PSA LIVRE") == ()
    assert ne.parametros_do_exame("PSA TOTAL") == ("psa",)


@pytest.mark.parametrize("idade, referencia", [(42, "abaixo de 2,5 ng/mL"), (65, "abaixo de 4 ng/mL")])
def test_psa_pela_idade_ate_60_anos(idade, referencia):
    md = ("PSA TOTAL - ANTIGENO PROSTATICO ESPECIFICO\nVALORES DE REFERENCIA RESULTADO 0,86 NG/ML\n"
          "HOMENS ATE 60 ANOS INFERIOR A 2,50 NG/ML ACIMA DE 60 ANOS INFERIOR A 4,00 NG/ML\n")
    leitura = ne.ler_valores(md, sexo_paciente="M", idade_paciente=idade)["psa"]
    assert ne.texto_referencia(leitura, "psa") == referencia


def test_ldl_com_a_meta_por_risco_mostra_a_tabela_sem_classificar():
    md = ("## COLESTEROL LDL\nRESULTADO: 52,6 mg/dL\nCATEGORIA DE RISCO COM JEJUM SEM JEJUM\n"
          "< 115 < 115 BAIXO\n< 100 < 100 INTERMEDIARIO\n< 70 < 70 ALTO\n< 50 < 50 MUITO ALTO\n< 40 < 40 EXTREMO\n")
    leitura = ne.ler_valores(md)["ldl"]
    assert ne.classificar(leitura) == ne.SEM_REFERENCIA
    assert ne.texto_referencia(leitura, "ldl") == \
        "meta por risco: baixo < 115; intermediário < 100; alto < 70; muito alto < 50; extremo < 40 mg/dL"


@pytest.mark.parametrize("linha, valor, situacao", [
    ("Teste de Romberg negativo.", "Negativo", ne.NORMAL),
    ("Observações da Ficha Médica: ROMBERG- NEGATIVO", "NEGATIVO", ne.NORMAL),
    ("Observações da Ficha Médica: Romberg negativo Em acompanhamento externo para HAS",
     "Negativo Em acompanhamento externo para HAS", ne.NORMAL),
    ("Romberg: positivo à direita", "Positivo à direita", ne.ALTERADO),
])
def test_romberg_traz_o_que_esta_na_linha(linha, valor, situacao):
    leitura = ne.ler_valores(f"## Exame físico\n{linha}\n")["romberg"]
    assert (leitura.valor_texto, ne.classificar(leitura)) == (valor, situacao)


def test_romberg_na_linha_seguinte_ao_rotulo():
    leitura = ne.ler_valores("Prova de Romberg Simples:\nNegativo\n")["romberg"]
    assert leitura.valor_texto == "Negativo"


def test_romberg_so_na_lista_ou_opcao_vazia_nao_tem_valor():
    md = ("## ROMBERG 10/12/2026\n() Romberg Positivo\n() Romberg Negativo\n"
          "Realizar Normal O teste de Romberg. Alterado — Observações:\n")
    assert "romberg" not in ne.ler_valores(md)
    assert ne.parametros_do_exame("ROMBERG") == ("romberg",)


_CENTROLAB_TGP = """## ALANINA AMINOTRANSFERASE TGP
Método
Resultado:
## 70 U/L
Ultravioleta
Valor de Referência
Homens
Mulheres
1 a 30 dias
## 20 a 54 U/L
## 21 a 54 U/L
12 a 15 anos
## 24 a 59 U/L
## 19 a 44 U/L
adultos
## < 45 U/L
## < 34 U/L
Resultados anteriores:
"""

_CENTROLAB_GGT = """## GAMA GT
Resultado: 26 U/L
Método IFCC-Cinético
Valor de Referência Mulheres Homens
1 dia a 6 Meses 15 a 132 U/L 12 a 122 U/L
13 a 18 anos 4 a 24 U/L 2 a 42 U/L
dultos < 38 U/L < 55 U/L
Resultados anteriores:
"""


@pytest.mark.parametrize("sexo, teto", [("M", 45.0), ("F", 34.0)])
def test_tabela_centrolab_coluna_do_sexo_na_linha_de_adulto(sexo, teto):
    """Centrolab (18/12/2026): cabeçalho "Homens Mulheres" no alto e uma linha por idade; TGP ficava sem faixa."""
    l = ne.ler_valores(_CENTROLAB_TGP, sexo, 54)["tgp"]
    assert (l.valor, l.faixa.minimo, l.faixa.maximo) == (70.0, None, teto)


def test_tabela_centrolab_mulheres_primeiro_e_adulto_sem_a():
    """GGT com "Mulheres Homens" e o "A" de "Adultos" perdido no OCR: homem ficava com o < 38 das mulheres."""
    assert ne.ler_valores(_CENTROLAB_GGT, "M", 54)["ggt"].faixa.maximo == 55.0
    assert ne.ler_valores(_CENTROLAB_GGT, "F", 54)["ggt"].faixa.maximo == 38.0


# --- 21/12/2026: TSH, PSA com sinal, hepatites e fezes ---

def test_tsh_unidade_lida_como_ulu():
    texto = ("TSH Ultra sensível\n0,99 ulU/mL\nVide abaixo\nIntervalo de referência:\nAdultos\n: De 0,35 a 4,94 µUI/mL\n"
             "Crianças:\nDe 2 a 12 anos : De 0,70 a 6,55 µUI/mL\n")
    l = ne.ler_valores(texto)["tsh"]
    assert (l.valor, l.faixa.minimo, l.faixa.maximo) == (0.99, 0.35, 4.94)


def test_psa_abaixo_do_limite_de_deteccao():
    texto = ("PSA total\n<0.02 ng/mL\nVide abaixo\nIntervalo de referência:\nHomens : Até 4,0 ng/mL\n"
             "Mulheres Menor que 0,50 ng/mL\nLimite de detecção: <0,02\n")
    l = ne.ler_valores(texto, "M", 58)["psa"]
    assert l.valor_texto == "< 0,02" and l.valor < 0.02
    assert ne.classificar(l) == ne.NORMAL


_MED_BRETAS_SOROLOGIAS = """HBsAg Antigeno Australia Hepatite "B"
Material biológico: Soro TB Amar
Método: Enzima Imunoensaio.
Valores de Referência
Resultado:
Não Reagente
Não Reagente: Ausência de antígeno
Reagente: Presença do antígeno
HCV Hepatite "C", Anti
Material biológico: Soro TB Amar
Valores de Referência
Resultado:
Não Reagente
Não reagente.: ausência de anticorpos
Biologia Molecular (HCV - RNA).
HBs Hepatite "B" (Anti HBS)
Material biológico: Soro
Valores de Referência
Resultado:
Superior a 1000,0
## mUI/mL
Inferior a 10 mUI/mIL: Indica ausência de proteção
Superior ou Igual 10 mUI/mL: Indica proteção
"""


def test_sorologias_de_hepatite_med_bretas():
    l = ne.ler_valores(_MED_BRETAS_SOROLOGIAS)
    assert (l["hbsag"].valor_texto, l["anti_hcv"].valor_texto) == ("Não reagente", "Não reagente")
    hbs = l["anti_hbs"]
    assert (hbs.valor_texto, hbs.faixa.minimo, ne.classificar(hbs)) == ("> 1000,0", 10.0, ne.NORMAL)


@pytest.mark.parametrize("texto, esperado, situacao", [
    ("ANTICORPOS ANTI-HBS\nMÉTODO ELETROQUIMIOLUMINESCÊNCIA\nRESULTADO < 2,00 UI/L NÃO REAGENTE\nVALOR DE REFERÊNCIA\n"
     "NÃO REAGENTE MENOR QUE 10,00 UI/L\nREAGENTE MAIOR OU IGUAL A 10,00 UI/L\n", "< 2,00", ne.ABAIXO),
    ("HEPATITE B - ANTI-HBS\nVALOR DE REFERENCIA\nLEITURA 602,66 MUI/ML\nNAO REAGENTE INFERIOR A 10,00 MUI/ML\n"
     "REAGENTE SUPERIOR OU IGUAL A 10,00 MUI/ML\nRESULTADO REAGENTE\n", "602,66", ne.NORMAL),
    ("HEPATITE B - ANTI HBS\nVALORES REFERENCIAIS\nRESULTADO: REAGENTE\n", "Reagente", ne.NORMAL),
    ("HEPATITE B - ANTI HBS\nRESULTADO: NÃO REAGENTE\n", "Não reagente", ne.ALTERADO),
    ("ANTI-HBS\nMATERIAL SORO\nRESULTADO 46,40 UI/L\nVALORES DE REFERENCIA\nNAO REAGENTE INFERIOR A 10,0 UI/L\n", "46,40",
     ne.NORMAL),
    ("ANTI-HBS RESULTADO 101.1 MUI ML VALOR DE REFERENCIA NAO REAGENTE INFERIOR A 10,00 MUI/ML\n", "101.1", ne.NORMAL),
])
def test_anti_hbs_numero_ou_reagente(texto, esperado, situacao):
    l = ne.ler_valores(texto)["anti_hbs"]
    assert (l.valor_texto, ne.classificar(l)) == (esperado, situacao)


def test_parasitologico_achado_antes_da_referencia():
    """Med Bretas (21/12/2026): o OCR põe "Cistos de Endolimax nana" e depois o "Negativo" da referência."""
    texto = ("EPF Parasitológico de Fezes\nMaterial biológico: Fezes\nMétodo: Hoffman, Baerman, Willis & Faust,\n"
             "Resultado:\nValores de Referência\nCistos de Endolimax nana\nNegativo\nLiberado Eletronicamente por\n")
    l = ne.ler_valores(texto)["parasitologico"]
    assert (l.valor_texto, ne.classificar(l)) == ("Cistos de Endolimax nana", ne.ALTERADO)


@pytest.mark.parametrize("texto", [
    "PARASITOLOGICO DE FEZES\nMATERIAL FEZES\nRESULTADO NAO FORAM OBSERVADOS CISTOS E/OU TROFOZOITOS DE PROTOZOARIOS.\n"
    "NAO FORAM OBSERVADOS LARVAS E/OU OVOS DE HELMINTOS.\n",
    "PARASITOLOGICO\nVALOR DE REFERENCIA RESULTADO NEGATIVO NEGATIVO\nCONSIDERAR RESULTADOS NEGATIVOS COMO A NAO "
    "VISUALIZACAO DE OVOS OU LARVAS DE HELMINTOS, CISTOS E TROFOZOITOS DE PROTOZOARIOS NA AMOSTRA.\n",
    "PARASITOLOGICO DE FEZES\nMATERIAL FEZES\nPROTOZOARIOS NEGATIVO\nHELMINTOS NEGATIVO\n",
    "PARASITOLOGICO DE FEZES\nRESULTADO EXAME MICROSCOPICO DAS FEZES\nPROTOZOARIOS NAO FORAM VISTOS.\n",
    "PARASITOLOGICO DE FEZES NEGATIVO PARA OVOS, CISTOS E LARVAS NA AMOSTRA ANALISADA.\nMATERIAL FEZES METODO HPJ\n",
])
def test_parasitologico_negativo(texto):
    l = ne.ler_valores(texto)["parasitologico"]
    assert (l.valor_texto, ne.classificar(l)) == ("Negativo", ne.NORMAL)


def test_coprocultura_negativa_e_lista_do_aso_nao_conta():
    texto = ("Exames: COPROCULTURA PARASITOLOGICO DE FEZES ROMBERG NEGATIVO\n"
             "Cultura de Fezes (Coprocultura)\nMaterial biológico: Fezes\nConclusão:\nValores de Referência\n"
             "Cultura Negativa\nCultura Negativa\n")
    l = ne.ler_valores(texto)["coprocultura"]
    assert (l.valor_texto, ne.classificar(l)) == ("Negativo", ne.NORMAL)
    assert l.valor_em[0] > texto.upper().index("CULTURA DE FEZES") - 5


@pytest.mark.parametrize("exame, chaves", [
    ("AVALIAÇÃO LABORATORIAL", ne._TOXICOLOGICO), ("HEPATITE B ANTI-HBS", ("anti_hbs",)), ("HBSAG", ("hbsag",)),
    ("HEPATITE C- ANTI HCV", ("anti_hcv",)), ("COPROCULTURA", ("coprocultura",)),
    ("PARASITOLÓGICO DE FEZES", ("parasitologico",)), ("PESQUISA DE SANGUE OCULTO NAS FEZES", ("sangue_oculto",)),
])
def test_exames_novos_do_brnet(exame, chaves):
    assert ne.parametros_do_exame(exame) == chaves


@pytest.mark.parametrize("texto", [
    "COPROCULTURA\nMETODO\nRESULTADO\nAUSENCIA DE PATOGENOS\nCULTIVO EM MEIOS ESPECIFICOS\n",
    "COPROCULTURA NEGATIVO PESQUISA DE SALMONELLA SP NEGATIVO PESQUISA DE SHIGELLA BOYDII NEGATIVO\nMATERIAL FEZES\n",
])
def test_coprocultura_negativa_por_extenso(texto):
    assert ne.ler_valores(texto)["coprocultura"].valor_texto == "Negativo"


# --- Ácido úrico e indicadores biológicos da NR-7 (21/12/2026) ------------------------------------------------------

def test_acido_urico_com_faixa_por_sexo():
    texto = ("ÁCIDO ÚRICO\nMaterial: Soro\nResultado: 8,8 mg/dL\nValores de referência:\n"
             "Masculino: 3,7 a 7,8 mg/dL\nFeminino: 2,8 a 6,5 mg/dL\n")
    l = ne.ler_valores(texto, sexo_paciente="M")["acido_urico"]
    assert (l.valor, ne.classificar(l)) == (8.8, ne.ACIMA)
    assert "acido_urico" not in ne.ler_valores("ÁCIDO ÚRICO NA URINA\nResultado: 600 mg/24h\n")


@pytest.mark.parametrize("exame, chaves", [
    ("ÁCIDO ÚRICO", ("acido_urico",)), ("ÁCIDO TRANS-TRANS-MUCÔNICO", ("ibe_ttma",)),
    ("ÁCIDO METIL-HIPÚRICO", ("ibe_metil_hipurico",)), ("ÁCIDO HIPÚRICO", ("ibe_hipurico",)),
    ("ÁCIDO MANDÉLICO + ÁCIDO FENILGLIOXÍLICO", ("ibe_mandelico", "ibe_fenilglioxilico")),
    ("2,5 HEXANODIONA", ("ibe_hexanodiona",)), ("DOSAGEM DE ÁLCOOL ETÍLICO", ("ibe_etanol",)),
    ("CARBOXIHEMOGLOBINA", ("ibe_carboxi_hb",)), ("CHUMBO NO SANGUE", ("ibe_chumbo",)),
])
def test_indicadores_biologicos_do_brnet(exame, chaves):
    assert ne.parametros_do_exame(exame) == chaves


@pytest.mark.parametrize("texto, chave, valor_texto, referencia, situacao", [
    # O IBE/EE rotulado, depois do resultado.
    ("ÁCIDO METIL HIPÚRICO\nMaterial: Urina\nResultado: < 0,03 g/g de creatinina\n"
     "Valor do IBE/EE: até 1,5 g/g de creatinina\n",
     "ibe_metil_hipurico", "< 0,03 g/g de creatinina", "IBE/EE: até 1,5 g/g de creatinina", ne.NORMAL),
    # O µ some na normalização: "135 G/G" é µg/g.
    ("ÁCIDO TRANS, TRANS-MUCÔNICO\nResultado: 135 µg/g de creatinina\nIBE/EE: até 750 µg/g de creatinina\n",
     "ibe_ttma", "135 µg/g de creatinina", "IBE/EE: até 750 µg/g de creatinina", ne.NORMAL),
    # Layout em colunas: o número depois de "RESULTADO" é o resultado, não a referência.
    ("ORTO-CRESOL EM URINA\nVALOR DE REFERÊNCIA RESULTADO 0,40 MG/G DE CREATININA IBE/EE 0,30 MG/G CREATININA\n",
     "ibe_orto_cresol", "0,40 mg/g de creatinina", "IBE/EE: até 0,3 mg/g de creatinina", ne.ACIMA),
    # Teto logo depois do resultado, sem rótulo.
    ("ÁCIDO HIPÚRICO 0,73 G/G DE CREATININA ATÉ 1,5 G/G DE CREATININA IBMP ATÉ 2,5 G/G DE CREATININA\n",
     "ibe_hipurico", "0,73 g/g de creatinina", "até 1,5 g/g de creatinina", ne.NORMAL),
    # Indetectável antes do número da referência.
    ("ÁCIDO METIL HIPÚRICO INDETECTÁVEL G/G CREATININA EXPOSIÇÃO A XILENOS INFERIOR A 1,50 G/G CREATININA\n",
     "ibe_metil_hipurico", "Indetectável", "IBE/EE: abaixo de 1,5 g/g de creatinina", ne.NORMAL),
    # Etanol: "negativo inferior a 10" é a referência.
    ("ETANOL URINA RECENTE\nRESULTADO 220,0 MG/L\nVALOR DE REFERÊNCIA NEGATIVO INFERIOR A 10,0 MG/L\n",
     "ibe_etanol", "220,0 mg/l", "abaixo de 10 mg/l", ne.ACIMA),
    ("CARBOXIHEMOGLOBINA\nResultado: 5,0 %\nIBE/EE: inferior a 3,5 %\n",
     "ibe_carboxi_hb", "5,0 %", "IBE/EE: abaixo de 3,5 %", ne.ACIMA),
])
def test_indicador_biologico(texto, chave, valor_texto, referencia, situacao):
    l = ne.ler_valores(texto)[chave]
    assert (l.valor_texto, ne.texto_referencia(l, l.chave), ne.classificar(l)) == (valor_texto, referencia, situacao)


def test_indicador_biologico_prefixos_diferentes():
    """"< 1,0 g/g" contra o IBE de 240 mg/g: menor que um número acima do limite não diz de que lado está."""
    l = ne.ler_valores("ÁCIDO FENILGLIOXÍLICO\nResultado: < 1,0 g/g de creatinina\n"
                       "IBE/EE: até 240 mg/g de creatinina\n")["ibe_fenilglioxilico"]
    assert l.faixa is None and "só diz que é menor que" in ne.texto_referencia(l, l.chave)
    l = ne.ler_valores("ÁCIDO HIPÚRICO\nResultado: 450 mg/g de creatinina\n"
                       "IBE/EE: até 1,5 g/g de creatinina\n")["ibe_hipurico"]
    assert (l.valor, ne.classificar(l)) == (0.45, ne.NORMAL)


def test_indicador_biologico_sem_ibe_na_nr7():
    l = ne.ler_valores("ÁCIDO HIPÚRICO\nResultado: 0,14 g/g de creatinina\n"
                       "A NR-7 não estabelece IBE/EE para esta amostra.\n")["ibe_hipurico"]
    assert (ne.texto_referencia(l, l.chave), ne.classificar(l)) == ("A NR-7 não estabelece IBE/EE para esta amostra",
                                                          ne.SEM_REFERENCIA)


# Laboratório que imprime a referência à direita do nome, um pouco acima dele (o OCR a entrega antes do nome), e a
# assinatura eletrônica com o horário entre um exame e outro (21/12/2026). Nomes fictícios.
_HEPATICO_REFERENCIA_ACIMA = """RESULTADO
INTERVALO DE REFERÊNCIA
Transaminase oxalacética TGO
18 U/L
13 a 39 U/L
(Aspartato amino transferase)
Alteração do Intervalo de Referência a partir de 16/11/2026.
Assinado eletronicamente por FULANA DE TAL (18/12/2026 - 12:43 BRT)
RESULTADO
INTERVALO DE REFERÊNCIA
7 a 52 U/L
Transaminase pirúvica - TGP
21 U/L
(Alanina amino transferase)
Alteração do Intervalo de Referência a partir de 16/11/2026.
Assinado eletronicamente por FULANA DE TAL (18/12/2026 - 12:43 BRT)
RESULTADO
INTERVALO DE REFERÊNCIA
9 a 64 U/L
Gama-Glutamil Transferase
18 U/L
(Material:Soro)
Alteração do Intervalo de Referência a partir de 16/11/2026.
Assinado eletronicamente por FULANA DE TAL (18/12/2026 - 13:19 BRT)
"""


@pytest.mark.parametrize("chave,valor,referencia", [
    ("tgo", 18, "13 a 39 U/L"),
    ("tgp", 21, "7 a 52 U/L"),
    ("ggt", 18, "9 a 64 U/L"),
])
def test_referencia_acima_do_nome_e_horario_da_assinatura(chave, valor, referencia):
    lida = ne.ler_valores(_HEPATICO_REFERENCIA_ACIMA)[chave]
    assert (lida.valor, ne.texto_referencia(lida, chave), ne.classificar(lida)) == (valor, referencia, ne.NORMAL)


def test_faixa_antes_do_nome_sem_o_cabecalho_nao_vale():
    # A faixa solta antes do nome é a do exame anterior.
    md = "GLICOSE 90 mg/dL\n70 a 99 mg/dL\nGama GT 18 U/L\n"
    assert ne.ler_valores(md)["ggt"].faixa is None


# ---------------------------------------------------------------------------
# Tipagem sanguínea (21/12/2026): grupo ABO e fator Rh do laudo do laboratório, sempre normal.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("markdown,esperado", [
    ("## GRUPO SANGUÍNEO (ABO)\n## RESULTADO:\n## A\n## Metodo: AGLUTINACAO\n## Material: SANGUE EDTA\n"
     "## FATOR RH\n## FATOR RH:\n## POSITIVO\n## Metodo: AGLUTINAÇÃO", "A Positivo"),
    ("GRUPO SANGUÍNEO ABO E FATOR RH\nRESULTADO\nGRUPO ABO: TIPO O\nFATOR RH: POSITIVO\nMATERIAL: SANGUE TOTAL",
     "O Positivo"),
    ("TIPO SANGUÍNEO: 0\nFATOR RH: NEGATIVO\nPESQUISA DE D FRACO: NEGATIVO\nMétodo: Aglutinação",
     "O Negativo (D fraco negativo)"),
    ("GRUPO SANGUÍNEO E FATOR RH\nMaterial: Sangue EDTA\nMétodo: Aglutinação\nGRUPO SANGUÍNEO E FATOR RH: B- NEGATIVO",
     "B Negativo"),
    ("GRUPO SANGUINEO E FATOR RH MATERIAL SANGUE TOTAL EDTA GRUPO SANGUINEO B FATOR RHOD NEGATIVO\nD FRACO: POSITIVO",
     "B Negativo (D fraco positivo)"),
    ("Método Sistema O Aglutinação ABO Fator Positivo RH", "O Positivo"),
    ("Material: Sangue Método: Aglutinação em coluna\nResultado: AB\nFATOR RH (D)\nResultado: POSITIVO", "AB Positivo"),
])
def test_tipagem_do_laboratorio(markdown, esperado):
    lida = ne.ler_valores(markdown)["tipagem"]
    assert (lida.valor_texto, ne.classificar(lida), ne.texto_referencia(lida, "tipagem")) == (
        esperado, ne.NORMAL, "Sem faixa de normalidade")


@pytest.mark.parametrize("markdown", [
    # A ficha do ASO não é o laudo.
    "Tipagem Sanguínea / Blood Typing: A\nFator RH / RH Factor: Positivo\n2. TIPO DE EXAME / EXAM TYPE",
    # Opções do formulário, sem a marcada.
    "TIPAGEM SANGUÍNEA ( ) A ( ) B ( ) AB ( ) O FATOR RH ( ) POSITIVO ( ) NEGATIVO",
    # A letra é o artigo da frase seguinte.
    "GRUPO SANGUÍNEO ABO E FATOR RH\nA interpretação dos resultados deste exame é ato médico. Material: sangue",
])
def test_tipagem_fora_do_laudo_nao_e_lida(markdown):
    assert "tipagem" not in ne.ler_valores(markdown)


def test_exame_do_brnet_da_tipagem():
    assert ne.parametros_do_exame("TIPAGEM SANGUÍNEA / FATOR RH") == ("tipagem",)


def test_chumbo_nao_pega_a_referencia_do_ala_u():
    """"EXPOSIÇÃO A CHUMBO E SEUS COMPOSTOS: INFERIOR A 10,0 mg/g" é a referência do ALA-U (22/12/2026)."""
    md = """ACIDO DELTA AMINO LEVULINICO (URINA AMOST. UNICA)
Resultado 2,3 mg/g creatinina
Valor de Referência:
EXPOSIÇÃO A CHUMBO E SEUS COMPOSTOS INORGÂNICOS:
INFERIOR A 10,0 mg/g creatinina

## CHUMBO (SANGUE)

Material: Sangue
Resultado: 7,0 mcg/dL
Valor de referência:
EXPOSIÇÃO A CHUMBO E SEUS COMPOSTOS INORGÂNICOS: INFERIOR A 60,0 mcg/dL
"""
    lida = ne.ler_valores(md)["ibe_chumbo"]
    assert lida.valor == 7.0
    assert lida.faixa.maximo == 60.0


def test_hdl_com_acido_urico_na_coluna_ao_lado():
    """O exame da outra coluna não encerra a busca antes da tabela de referência do próprio HDL (22/12/2026)."""
    md = """HDL Colesterol
58 mg/dL
(Vide Intervalo de Referência Abaixo)
Ácido Úrico
4,7 mg/dL
2.3 6,6 mg/dL
(Material:Soro)
Tabela de Referência HDL Colesterol
Referência bibliográfica:
Com jejum: Superior a 40 mg/dL
"""
    lida = ne.ler_valores(md)["hdl"]
    assert (lida.valor, lida.faixa.minimo) == (58.0, 40.0)


def test_decimal_separado_pelo_ocr_depois_do_resultado():
    """"Resultado : 6, 2 mcg/L" é 6,2, não 6 (22/12/2026)."""
    md = """CROMO (URINA AMOSTRA UNICA/RECENTE)
Resultado : 6, 2 mcg/L
Valor de referência: IBE/EE: INFERIOR A 25,0 mcg/L
"""
    assert ne.ler_valores(md)["ibe_cromo"].valor == 6.2


def test_crm_do_medico_nao_vira_plaquetas():
    """ASO sem hemograma: o número do CRM logo depois da lista de exames não é resultado (22/12/2026)."""
    md = """HEMOGRAMA COMPLETO COM PLAQUETAS 10/12/2026
Dra. FULANA DE TAL
CRM-PA 12.345
"""
    lida = ne.ler_valores(md).get("plaquetas")
    assert lida is None or lida.valor is None


def test_hba1c_meta_terapeutica_nao_e_referencia():
    """A meta de quem trata diabetes ("Adultos menor que 7,0%") não troca a referência diagnóstica (22/12/2026)."""
    md = """HEMOGLOBINA GLICADA
Hb A1c
:
5,8 %
Normal: Menor que 5,7%
Pré-diabetes: 5,7 a 6,4%
Diabetes: Maior ou igual a 6,5%
Meta terapêutica:
Adultos menor que 7,0%
Idoso Saudável menor que 7,5%
"""
    lida = ne.ler_valores(md, "M", 40)["hba1c"]
    assert (lida.valor, lida.faixa.maximo) == (5.8, 5.7)


def test_hba1c_com_a_referencia_na_pagina_seguinte():
    # DNA (Salvador, 22/12/2026): "Vide abaixo" e a tabela de risco depois do cabeçalho da página seguinte.
    cabecalho = "LABORATÓRIO VACINAS GENÉTICA\nSolicitante: AUTO PEDIDO\n" * 12
    laudo = "Hemoglobina glicada\nResultado\nValor de Referência\nHb A1c Forma estável\n5,9 %\n{}\n" + cabecalho
    risco = "Risco de desenvolvimento de Diabetes Mellitus\nMenor que 5.7%\n: Baixo risco de diabetes\n"

    def lida(md):
        return ne.avaliar_documento(md, [{"exame": "HEMOGLOBINA GLICADA", "status": "encontrado"}])[0]["parametros"][0]

    assert lida(laudo.format("Vide abaixo") + risco)["situacao"] == "acima"
    # Sem mandar ver adiante, ou sem "diabetes" ao lado, a faixa pode ser de outro exame.
    assert lida(laudo.format("") + risco)["situacao"] == "sem_referencia"
    assert lida(laudo.format("Vide abaixo") + "Ácido úrico\nMulheres: menor que 5,7 mg/dL\n")["situacao"] == "sem_referencia"


# ── Bateria de 30 documentos (23/12/2026): faixa impressa fora do lugar de sempre ──

@pytest.mark.parametrize("chave, sexo, idade, texto, valor, faixa, situacao", [
    # O "+" de "19 anos +" some na normalização.
    ("tgp", "M", 40, "TGP - ALANINA AMINOTRANSFERASE\nMaterial: Soro\nResultado\nValores de referência\n56 U/L\n"
     "Resultados anteriores\n19 anos +: 10 a 49 U/L\n", 56, (10, 49), "acima"),
    ("tgp", "M", 40, "ALANINA AMINOTRANSFERASE - TGP\nResultado: 43,6 UI/mL\nValores de Referência:\n"
     "Homens: inferior a 42,0 U/L\nMulheres: inferior a 32,0 U/L\n", 43.6, (None, 42), "acima"),
    # O adulto na linha de cima do nome, a criança na de baixo do valor.
    ("colesterol", "M", 40, "Adultos (acima de 20 anos): Inferior a 190 mg/dL\nCOLESTEROL TOTAL\n199 mg/dL\n"
     "Crianças e adolescentes: Inferior a 170 mg/dL\n", 199, (None, 190), "acima"),
    ("creatinina", "M", 40, "1,11 mg/dL\nAdulto: 0,60 a 1,30 mg/dL\nCREATININA\nCriança: 0 a 1 semana: 0,60 a 1,30 mg/dL\n",
     1.11, (0.6, 1.3), "normal"),
    # A tabela depois de todos os resultados do lipidograma.
    ("hdl", "F", 40, "LIPIDOGRAMA\nColesterol total: 168 mg/dL\nTriglicérides: 115 mg/dL\nColesterol HDL: 35 mg/dL\n"
     "Colesterol LDL: 110 mg/dL\nValores referenciais desejáveis\nColesterol total\nCom ou sem jejum: inferior a 190 mg/dL\n"
     "Colesterol HDL\nCom ou sem jejum: superior a 40 mg/dL\nTriglicérides\nCom jejum: inferior a 150 mg/dL\n"
     "Para crianças e adolescentes\n", 35, (40, None), "abaixo"),
    ("triglic", "M", 40, "TRIGLICERÍDEOS\n109,0 mg/dL\nReferência: 150 Desejável\n150 200 Limítrofe\n", 109, (None, 150), "normal"),
    ("tsh", "F", 40, "TSH ULTRA SENSIVEL\nResultado: 5,77 microUI/mL\nValores de referência\n"
     "Crianças: de 1 a 23 meses: de 0,62 a 7,55 microUI/mL\nde 13 a 18 anos: de 0,42 a 5,23 microUI/mL\n"
     "Adultos: de 0,35 a 4,94 microUI/mL\nGestantes: primeiro trimestre: de 0,13 a 4,16 microUI/mL\n", 5.77, (0.35, 4.94), "acima"),
    ("ureia", "M", 40, "UREIA\n1 a 13 anos: 8 a 36\nMétodo: Automatizado\nAdultos: 15 a 45\nResultado: 36 mg/dL\n", 36, (15, 45), "normal"),
    # O resultado entre a linha do homem e a da mulher.
    ("tgp", "M", 40, "ALANINA AMINOTRANSFERASE - TGP\nHomem: Inferior a 45 U/L\nResultado: 36 U/L\nMulher: Inferior a 34 U/L\n",
     36, (None, 45), "normal"),
    ("tgp", "F", 40, "ALANINA AMINOTRANSFERASE - TGP\nHomem: Inferior a 45 U/L\nResultado: 36 U/L\nMulher: Inferior a 34 U/L\n",
     36, (None, 34), "acima"),
    ("fosfatase_alcalina", "M", 40, "FOSFATASE ALCALINA\nResultado: 58 U/L\nMulher: 49 a 232 U/L\nHomem: 61 a 232 U/L\n"
     "Criança: até 15 anos: < 488 U/L\nde 15 a 17 anos: < 366 U/L\n", 58, (61, 232), "abaixo"),
])
def test_faixa_impressa_fora_do_lugar(chave, sexo, idade, texto, valor, faixa, situacao):
    lida = ne.ler_valores(texto, sexo, idade)[chave]
    assert (lida.valor, lida.faixa.minimo, lida.faixa.maximo, ne.classificar(lida)) == (valor, *faixa, situacao)


def test_hemograma_com_a_faixa_uma_linha_abaixo():
    md = """HEMOGRAMA COMPLETO
Leucócitos 9.200 /mm3 4.000 - 11.000
Neut. Segmentados 56 % 5.152 /mm3 40.0 - 70.0
Linfócitos Típicos 1.700 8.000
37 % 3.404 /mm3 20.0 - 40.0
Linfócitos Atípicos 900 - 2.900
0 % 0 /mm3 0.0 - 0.0
"""
    lidas = ne.ler_valores(md, "F", 40)
    assert (lidas["linfocitos_abs"].valor, lidas["linfocitos_abs"].faixa.maximo) == (3404, 2900)
    assert ne.classificar(lidas["segmentados_abs"]) == "normal"


@pytest.mark.parametrize("percentual, esperado", [("18", 8), ("8", 8)])
def test_monocito_com_digito_a_mais(percentual, esperado):
    """A contagem (256 de 3.200) e a soma dizem 8%; o OCR pôs um 1 na frente."""
    md = f"""HEMOGRAMA COMPLETO
Leucócitos 3.200 /mm3 3.600 a 12.000 /mm3
Segmentados 39 % 1.248 /mm3 40 a 75 % 1.440 a 9.000 /mm3
Eosinófilos 1 % 32 /mm3 1 a 5 % 36 a 600 /mm3
Basófilos 1 % 32 /mm3 0 a 2 % 0 a 240 /mm3
Linfócitos 51 % 1.632 /mm3 20 a 45 % 720 a 5.400 /mm3
Monócitos {percentual} % 256 /mm3 1 a 12 % 36 a 1.440 /mm3
"""
    lidas = ne.ler_valores(md, "M", 40)
    assert (lidas["monocitos"].valor, lidas["monocitos_abs"].valor) == (esperado, 256)


def test_monocito_alto_de_verdade_continua_alto():
    md = """HEMOGRAMA COMPLETO
Leucócitos 3.200 /mm3 3.600 a 12.000 /mm3
Segmentados 39 % 1.248 /mm3 40 a 75 % 1.440 a 9.000 /mm3
Eosinófilos 1 % 32 /mm3 1 a 5 % 36 a 600 /mm3
Basófilos 1 % 32 /mm3 0 a 2 % 0 a 240 /mm3
Linfócitos 41 % 1.312 /mm3 20 a 45 % 720 a 5.400 /mm3
Monócitos 18 % 576 /mm3 1 a 12 % 36 a 1.440 /mm3
"""
    assert ne.classificar(ne.ler_valores(md, "M", 40)["monocitos"]) == "acima"


def test_sexo_das_opcoes_do_formulario_nao_e_o_do_paciente():
    assert ne._sexo_do_documento("DATA DE NASCIMENTO SEXO F M X PROFISSAO") is None
    assert ne._sexo_do_documento("SEXO F M X PROFISSAO PEDIDO 1 SEXO MASCULINO RG") == "M"


def test_atestado_sem_patogenos_da_lista_e_negativo():
    md = """Atesto que os exames de coprocultura e parasitológico de fezes não apresentaram nenhum dos patógenos da tabela abaixo:
PARASITOLÓGICO DE FEZES
Entamoeba histolytica
Giardia lamblia
"""
    lida = ne.ler_valores(md).get("parasitologico")
    assert lida is None or ne.classificar(lida) == "normal"


def test_ala_com_as_duas_referencias_usa_a_mais_rigida():
    md = """ACIDO DELTA AMINOLEVULINICO
Resultado: 5,2 mg/g de creatinina
Valor de referência: 4,5 mg/g de creatinina
IBE/SC - Exposição a chumbo: 10 mg/g de creatinina
"""
    lida = ne.ler_valores(md)["ibe_ala"]
    assert (lida.faixa.maximo, ne.classificar(lida)) == (4.5, "acima")


def test_orto_cresol_com_o_resultado_depois_do_rotulo_da_referencia():
    md = """ORTO-CRESOL
Resultado
Valores de referência
< 0,10 mg/g creatinina
Pessoas expostas a tolueno
Valor do IBE/EE: até 0,30 mg/g de creatinina
"""
    lida = ne.ler_valores(md)["ibe_orto_cresol"]
    assert (lida.faixa.maximo, ne.classificar(lida)) == (0.3, "normal")


@pytest.mark.parametrize("valor, situacao", [(142, "acima"), (130, "acima"), (122, "sem_referencia")])
@pytest.mark.parametrize("modelo", [
    "COLESTEROL LDL\n{} mg/dL\nValores de meta terapêutica conforme avaliação de risco cardiovascular\n"
    "Categoria de risco:\nBaixo: Inferior a 130 mg/dL\nIntermediário: Inferior a 100 mg/dL\nAlto: Inferior a 70 mg/dL\n",
    "Categoria de risco:\nBaixo: Inferior a 130 mg/dL\nIntermediário: Inferior a 100 mg/dL\nLDL COLESTEROL\n{} mg/dL\n"
    "Alto: Inferior a 70 mg/dL\nCategoria de risco:\nBaixo: Inferior a 160 mg/dL\nCOLESTEROL NAO HDL\n157,00 mg/dL\n",
])
def test_ldl_acima_ate_da_meta_do_risco_baixo(modelo, valor, situacao):
    """Quem passa da meta mais folgada está acima em qualquer categoria; abaixo dela, depende do risco."""
    assert ne.classificar(ne.ler_valores(modelo.format(valor), "M", 40)["ldl"]) == situacao


def test_meta_do_colesterol_nao_hdl_nao_e_a_do_ldl():
    md = "COLESTEROL LDL\n150 mg/dL\nCOLESTEROL NAO HDL\n170 mg/dL\nCategoria de risco:\nBaixo: Inferior a 160 mg/dL\n"
    assert ne.classificar(ne.ler_valores(md, "M", 40)["ldl"]) == "sem_referencia"


def test_bastonetes_zero_com_faixa_zero_a_zero():
    md = """HEMOGRAMA COMPLETO
Leucócitos 9.200 /mm3 4.000 a 10.000 /mm3
Bastonetes {} % {} /mm3 0,0 % - 0,0 cels/mm3
Segmentados 52,0 % 4784 /mm3 40,0 a 70,0 % 1.300 a 6.000 cels/mm3
"""
    lidas = ne.ler_valores(md.format("0,0", "0"), "M", 40)
    assert [ne.classificar(lidas[c]) for c in ("bastonetes", "bastonetes_abs")] == ["normal", "normal"]
    lidas = ne.ler_valores(md.format("2,0", "184"), "M", 40)
    assert ne.classificar(lidas["bastonetes"]) != "normal"


def test_basofilos_sem_o_zero_da_faixa_e_monocitos_com_o_teto_mal_lido():
    md = """HEMOGRAMA COMPLETO
LEUCÓCITOS 5020 /mm3 4 a 120 anos: 3.600 a 12.000 /mm3
BASÓFILOS 0,3 /% 15 /mm3 0 2% 200/mm3
MONÓCITOS 6,3 /% 316 /mm3 2 10% 300/mm3
"""
    lidas = ne.ler_valores(md, "M", 40)
    assert (lidas["basofilos_abs"].valor, lidas["basofilos_abs"].faixa.maximo) == (15, 200)
    assert ne.classificar(lidas["monocitos_abs"]) == "sem_referencia"


@pytest.mark.parametrize("resultado, situacao", [("0,1 g/L", "acima"), ("0,05 g/L", "normal"), ("1,2 g/L", "acima")])
def test_etanol_em_gramas_por_litro_contra_mg_por_dl(resultado, situacao):
    """0,1 g/L são 10 mg/dL, e negativo é menor que 10."""
    md = f"ETANOL - (Alcool)\nMétodo: Imunoenzimático\nResultado: {resultado}\nValor de Referência: Negativo: Menor que 10 mg/dL\n"
    assert ne.classificar(ne.ler_valores(md)["ibe_etanol"]) == situacao
