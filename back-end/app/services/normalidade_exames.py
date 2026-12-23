"""
Normalidade e alteração de exames de laboratório.

Lê no markdown do OCR o resultado de cada parâmetro (glicose, HbA1c, hemoglobina,
plaquetas...) e a faixa de referência impressa pelo laboratório no mesmo laudo. O
resultado é só informativo: não muda status, faltantes, confiança nem
validation_status. A tela da checagem mostra os valores numa coluna da Comparação
Detalhada.

A faixa é a do laudo, por decisão da Saúde na reunião de 28/10/2026: os médicos da
BR MED seguem o que o laboratório considera normal ou alterado, sem cadastrar
faixa e sem contraprova da BR MED. O critério de conduta é outra etapa. Sem faixa
legível, a situação é `sem_referencia`: o valor aparece e nada é classificado.

Roda sobre o markdown local e não chama API: o resultado de exame é dado de
saúde e não sai daqui. Nada deste módulo loga valor nem trecho do documento.

Como a leitura acha o valor (cada regra veio de um erro visto nos laudos reais
da cópia de produção de 23/10/2026):

- procura cada nome do parâmetro e olha o texto logo depois dele, até 160
  caracteres ou até o próximo nome de analito, o que vier antes. Sem o corte, a
  "Hemoglobina" do hemograma herdava o g/dL do CHCM da linha de baixo;
- datas saem antes: "GLICEMIA 15/10/2026" na lista do ASO não é resultado;
- o valor precisa vir com a unidade do parâmetro ("182 mg/dL"), e o número não
  pode ser o fim de uma faixa ("70 a 99 mg/dL") nem vir depois de comparação
  ("maior ou igual a 126 / 200 mg/dL"), que é texto de referência;
- leucócitos e plaquetas aceitam número com separador de milhar ("6.890",
  "148.000") ou seguido de unidade por mm³/µL. Sem isso, o "CRM 1639" e o ano
  "2003" de uma citação viravam plaquetas. Contagem por mL é do exame de urina
  e não vale. "233 mil" vira 233.000, mas "150.600 mil/mm³" fica 150.600: o
  laboratório escreveu "mil" sobrando;
- valor fora do possível para o parâmetro (HbA1c 69 %, creatinina urinária 139
  mg/dL) é leitura errada, não resultado alterado, e é descartado;
- vale a primeira ocorrência com valor. Ocorrência sem valor (o nome na lista
  do ASO, no título do laudo) passa para a próxima.
"""
from __future__ import annotations

import math
import os
import re
import unicodedata
from bisect import bisect_right
from datetime import date
from dataclasses import dataclass, replace
from typing import Any, Iterable, NamedTuple, Optional

# O mesmo arquivo roda em três lugares e precisa ficar idêntico nos três (09/12/2026): a checagem e a tela do médico
# (app/services/normalidade_exames.py), as features da conduta (app/services/conduta/leitores/normalidade_exames.py) e
# o extrator da tabela de treino (pipeline/features/normalidade_exames.py, fora do pacote `app`). Fora do back-end não
# há localização no PDF.
try:
    from app.services import layout_ocr
    from app.services.conduta.leitores import paciente as _paciente
except ModuleNotFoundError as _erro:
    if not (_erro.name or "").startswith("app"):
        raise
    import paciente as _paciente  # noqa: E402
    layout_ocr = None

# Desliga a leitura sem deploy de código: NORMALIDADE_EXAMES=false.
HABILITADA = os.getenv("NORMALIDADE_EXAMES", "true").strip().lower() not in ("0", "false", "nao", "no")

NORMAL = "normal"
ACIMA = "acima"
ABAIXO = "abaixo"
# Qualitativo fora do normal (VDRL reagente): não tem lado.
ALTERADO = "alterado"
# Parâmetro do exame sem valor legível no PDF.
SEM_RESULTADO = "sem_resultado"
# Valor lido, mas sem faixa do laboratório em que se possa confiar.
SEM_REFERENCIA = "sem_referencia"
# O documento não diz o sexo e o valor é normal pela faixa de um sexo e fora da do outro ("Confira o sexo"): não
# entra como alterado; o revisor, que sabe quem é o paciente, decide (opção escolhida em 15/12/2026).
DEPENDE_SEXO = "depende_sexo"

JANELA = 160


@dataclass(frozen=True)
class Parametro:
    chave: str
    nome: str
    unidade: str
    # Como o nome aparece no laudo, já normalizado (sem acento, maiúsculo).
    nomes: tuple[str, ...]
    # Onde o mínimo e o máximo impressos podem estar. Não é critério clínico: é a
    # conferência de que o número lido é a faixa deste parâmetro de adulto, e não
    # a de outro analito ou a de recém-nascido que o OCR deixou por perto.
    ref_min: Optional[tuple[float, float]] = None
    ref_max: Optional[tuple[float, float]] = None
    # Regex da unidade aceita logo depois do número, no texto normalizado.
    unidade_rx: str = ""
    # Contagem por mm³: aceita número sem unidade se tiver milhar ou "mil".
    milhar: bool = False
    # Resultado em texto (reagente / não reagente), sem faixa numérica.
    qualitativo: bool = False
    normal_texto: str = ""
    # Palavra logo depois do nome que mostra que é outro analito
    # ("HEMOGLOBINA GLICADA" não é a hemoglobina do hemograma).
    exclui: tuple[str, ...] = ()
    # Palavra logo antes do nome com o mesmo efeito ("CONCENTRACAO HEMOGLOBINA"
    # é o CHCM).
    exclui_antes: tuple[str, ...] = ()
    # Faixa do possível. Fora dela, a leitura pegou outro número.
    plausivel: tuple[float, float] = (0, float("inf"))
    # Só aparece na tela quando foi lido. Cada laboratório imprime um pedaço do
    # hemograma e do painel toxicológico; sem isso o modal se enche de "Não lido".
    opcional: bool = False
    # O laudo imprime a faixa do percentual e a da contagem uma depois da outra
    # ("40 a 75 %  1.440 a 9.000 /mm³"): pula a faixa que não é deste parâmetro em
    # vez de desistir na primeira. Só no diferencial do leucograma.
    faixa_entre_outras: bool = False
    # Qualitativo: quantas palavras podem ficar entre o nome e o resultado. Sem o
    # limite, "MACONHA" numa ficha clínica pegava o "FATOR RH POSITIVO" de baixo.
    alcance: Optional[int] = None
    # A referência é só o limite de baixo (HDL: abaixo de 40 é o alterado).
    piso: bool = False
    # A referência é a tabela por classe, e o normal vai até o fim da última classe
    # antes do limítrofe (LDL: ótimo + desejável).
    teto_da_tabela: bool = False
    # Resultado descrito na linha do laudo, mostrado como está escrito (Romberg: "Negativo", "Negativo em
    # acompanhamento externo para HAS"; 15/12/2026). Lido por `_ler_linha`, não pela janela depois do nome.
    linha: bool = False
    # Leitor próprio do parâmetro (`_LEITORES`), fora da janela depois do nome: Anti-HBs (número ou reagente) e fezes
    # (o achado escrito no laudo); 21/12/2026.
    leitor: str = ""
    # Sem número lido, o resultado em texto que é normal (Anti-HBs "Reagente" = protegido).
    normal_sem_numero: tuple[str, ...] = ()
    # O resultado pode vir com sinal ("<0.02 ng/mL", "Superior a 1000,0"): lido logo depois do nome (21/12/2026).
    sinal: bool = False
    # Resultado sem normal e alterado (tipagem sanguínea): lido, é sempre normal (21/12/2026).
    sempre_normal: bool = False


# v35: unidade deformada pelo OCR ao lado do valor (auditoria de 02/12, ~430 valores não lidos): "MGID.", "MGIDL",
# "MNG/DL", "MGDL", "M G/DL", "M9/DL", "MG/DI"; e "UL"/"UIL" sem a barra ("TGO RESULTADO 38 UL VALOR DE REFERENCIA").
# "MG/DLINFERIOR" (unidade colada na palavra seguinte) vale; "MG DIA" (dose de remédio) não. "M/DL": o G sumiu.
_MG_DL = r"M\s?[GN9]{0,2}\s?(?:/|I)\s?D(?:\s?[L1I]|(?![A-Z]))|M\s?[GN9]{1,2}D[L1](?![A-Z])"
# "43,6 UI/ML" (Laboratório C. Lima, TGP, 23/12/2026): a referência do mesmo laudo está em U/L.
_U_L = r"U\s?I?\s?/\s?(?:L|1(?!\d)|I\b|ML\b)|UI?L\b"

# Indicador biológico sem número que é normal: abaixo do que o método detecta.
_NORMAL_SEM_NUMERO_IBE = ("Indetectável", "Não detectado", "Abaixo do limite", "Inferior a")

PARAMETROS: dict[str, Parametro] = {p.chave: p for p in (
    Parametro("glicemia", "Glicose em jejum", "mg/dL",
              ("GLICEMIA DE JEJUM", "GLICEMIA EM JEJUM", "GLICOSE DE JEJUM", "GLICOSE EM JEJUM", "GLICEMIA", "GLICOSE"),
              (40, 100), (80, 140), unidade_rx=_MG_DL, plausivel=(20, 1000),
              exclui=("MEDIA", "ESTIMADA", "ESTIMAD", "POS", "NA URINA", "URINA", "1 HORA", "2 HORAS")),
    Parametro("hba1c", "Hemoglobina glicada (HbA1c)", "%",
              # "HB SA1C - forma estável" (laboratório do RJ) e "Hb Ale" (A1c lido pelo scanner): 27/11.
              ("HEMOGLOBINA GLICADA", "HEMOGLOBINA GLICOSILADA", "HBA1C", "HB A1C", "HB ALC", "HBALC", "HB SA1C", "SA1C", "HB ALE", "A1C"),
              (3, 5), (5, 7.5), unidade_rx=r"%", plausivel=(3, 20)),
    Parametro("colesterol", "Colesterol total", "mg/dL",
              ("COLESTEROL TOTAL", "COLESTROL TOTAL", "COLESTEROLTOTAL"),
              (0, 150), (150, 240), unidade_rx=_MG_DL, plausivel=(50, 1000),
              # v34: "VALORES DE COLESTEROL TOTAL 310 MG/DL EM ADULTOS OU 230 MG/DL EM CRIANCAS" é a nota (02/12).
              exclui_antes=("VALORES DE",)),
    Parametro("hdl", "Colesterol HDL", "mg/dL",
              ("COLESTEROL HDL", "COLESTEROL-HDL", "HDL COLESTEROL", "HDL-COLESTEROL", "HDL"),
              (35, 55), None, unidade_rx=_MG_DL, plausivel=(5, 200), piso=True,
              exclui_antes=("NAO", "NAO-")),
    Parametro("ldl", "Colesterol LDL", "mg/dL",
              ("COLESTEROL LDL", "COLESTEROL-LDL", "LDL COLESTEROL", "LDL-COLESTEROL", "LDL"),
              None, (99, 160), unidade_rx=_MG_DL, plausivel=(5, 600), teto_da_tabela=True),
    # VLDL (18/12/2026): era só fronteira do LDL. Referência quase sempre só o teto ("inferior a 30 mg/dL"); o
    # "colesterol não-HDL" e o "LDL" não são ele (o "V" precisa estar colado ou separado por hífen/espaço).
    Parametro("vldl", "Colesterol VLDL", "mg/dL",
              ("COLESTEROL VLDL", "COLESTEROL-VLDL", "VLDL COLESTEROL", "VLDL-COLESTEROL", "VLDL"),
              (0, 10), (20, 45), unidade_rx=_MG_DL, plausivel=(2, 400), opcional=True),
    Parametro("triglic", "Triglicerídeos", "mg/dL",
              ("TRIGLICERIDEOS", "TRIGLICERIDES", "TRIGLICERIDIOS", "TRIGLICERIDEO", "TRIGLICERIDOS", "TRIGLICERLDEOS"),
              (0, 100), (100, 200), unidade_rx=_MG_DL, plausivel=(10, 5000)),
    Parametro("creatinina", "Creatinina", "mg/dL",
              ("CREATININA",),
              (0.3, 1.1), (0.8, 1.7), unidade_rx=_MG_DL, plausivel=(0.1, 20),
              exclui=("NA URINA", "URINARIA", "CLEARANCE")),
    Parametro("ureia", "Ureia", "mg/dL",
              ("UREIA",),
              (5, 30), (30, 80), unidade_rx=_MG_DL, plausivel=(2, 400),
              exclui=("NA URINA", "URINARIA")),
    Parametro("tgo", "TGO (AST)", "U/L",
              ("ASPARTATO AMINOTRANSFERASE", "TRANSAMINASE GLUTAMICA OXALACETICA", "TRANSAMINASE OXALACETICA", "TGO", "AST"),
              (0, 20), (20, 70), unidade_rx=_U_L, plausivel=(1, 5000)),
    Parametro("tgp", "TGP (ALT)", "U/L",
              ("ALANINA AMINOTRANSFERASE", "TRANSAMINASE GLUTAMICA PIRUVICA", "TRANSAMINASE PIRUVICA", "TGP", "ALT"),
              (0, 20), (20, 70), unidade_rx=_U_L, plausivel=(1, 5000)),
    Parametro("ggt", "Gama GT", "U/L",
              ("GAMA GLUTAMIL TRANSFERASE", "GAMA-GLUTAMIL TRANSFERASE", "GAMA GLUTAMILTRANSFERASE", "GAMA-GLUTAMILTRANSFERASE",
               "GAMA-GLUTAMIL", "GAMA GLUTAMIL", "GAMA-GT", "GAMA GT", "GGT"),
              (0, 20), (25, 90), unidade_rx=_U_L, plausivel=(1, 5000)),
    Parametro("hemoglobina", "Hemoglobina", "g/dL",
              ("HEMOGLOBINAS", "HEMOGLOBINA"),
              (10, 15.5), (14, 20),
              unidade_rx=r"G\s+G\s?/\s?D[L1I]|G\s?/\s?D[L1I]|G\s?%|G\s+DL\b|Q\s?/\s?DL|BL\s+DL\b", plausivel=(3, 25),
              exclui=("GLICADA", "GLICOSILADA", "CORPUSCULAR", "VARIANTE", "FETAL", "A1C"), exclui_antes=("CONCENTRACAO", "CONC.")),
    Parametro("leucocitos", "Leucócitos", "/mm³",
              # v35: "LEUCOMETRIA GLOBAL 6.600 /MM3" e "CONTAGEM GLOBAL 5840 VL.REF. 4400 A 12000" (auditoria de 02/12).
              ("LEUCOCITOS", "GLOBULOS BRANCOS", "LEUCOMETRIA GLOBAL", "LEUCOMETRIA", "CONTAGEM GLOBAL"),
              (2500, 6000), (8000, 14000), milhar=True, plausivel=(500, 200000), exclui=("ESPECIFICA",)),
    Parametro("plaquetas", "Plaquetas", "/mm³",
              ("PLAQUETAS",),
              (100000, 200000), (300000, 600000), milhar=True, plausivel=(5000, 2000000)),
    # Reticulócitos (18/12/2026): o percentual e a contagem absoluta. "Resultado percentual/quantitativo" só aparecem no
    # laudo deles (das 95 ocorrências em out–dez, 2 sem "reticulócitos" nos 600 caracteres antes). A absoluta nem todo
    # laboratório imprime. "VALOR ABSOLUTO", "QUANTITATIVO" e "ABSOLUTO" soltos ficam de fora: o leucograma usa "valor
    # absoluto" no cabeçalho do diferencial e há "beta-HCG quantitativo". Medido em out–dez: percentual em 505 dos 548
    # laudos com "%" (o resto é OCR ilegível, como "0,0 %", ou "/L"), absoluto em 127 dos 268 que o imprimem.
    Parametro("reticulocitos", "Reticulócitos", "%",
              ("PERCENTUAL DE RETICULOCITOS", "RESULTADO PERCENTUAL", "RETICULOCITOS CONTAGEM", "RETICULOCITOS",
               "RETICULOCITOS - CONTAGEM"),
              (0.1, 1.0), (1.0, 3.0), unidade_rx=r"%", plausivel=(0.05, 15),
              exclui=("ABSOLUT", "QUANTITATIV", "CORRIGID", "PRODUCAO", "HEMOGLOBINA")),
    Parametro("reticulocitos_abs", "Reticulócitos (absoluto)", "/mm³",
              ("RESULTADO QUANTITATIVO", "RESULTADO ABSOLUTO", "RETICULOCITOS ABSOLUTOS", "RETICULOCITOS ABSOLUTO",
               "CONTAGEM ABSOLUTA DE RETICULOCITOS", "VALOR ABSOLUTO DE RETICULOCITOS", "RETICULOCITOS VALOR ABSOLUTO"),
              (10000, 60000), (40000, 200000), milhar=True, plausivel=(2000, 500000), opcional=True),
    Parametro("vdrl", "VDRL", "",
              ("VDRL",),
              qualitativo=True, normal_texto="Não reagente"),
    # --- 07/12 (STC-1234): exames que o médico usa para encaminhar e a tabela não tinha. Só no treino por ora. ---
    # TSH: o OCR troca o "µ" de µUI/mL por "p" ou o perde ("PUI/ML", "UI/ML"); faixa de adulto (a de recém-nascido,
    # "0 a 3 dias: 1,10 a 15,70", cai fora da conferência e é pulada).
    Parametro("tsh", "TSH", "µUI/mL",
              ("TSH ULTRA SENSIVEL", "TSH ULTRASSENSIVEL", "HORMONIO TIREOESTIMULANTE", "HORMONIO TIREO ESTIMULANTE",
               "TIREOTROFINA", "TSH"),
              # "ULU/ML": o "µIU/mL" lido como "ulU/mL" (Lab. da Bahia, 21/12/2026).
              (0.1, 1.0), (2.5, 6.5), unidade_rx=r"(?:MICRO\s?)?[PMU]?\s?U\s?[IL1]\s?U?\s?/\s?M?\s?[L1I]", plausivel=(0.005, 100),
              sinal=True),
    # PSA total (15/12/2026, Checagem): não era lido. "PSA LIVRE" e a relação livre/total são outro resultado.
    Parametro("psa", "PSA total", "ng/mL",
              ("ANTIGENO PROSTATICO ESPECIFICO TOTAL", "ANTIGENO PROSTATICO ESPECIFICO", "PSA TOTAL", "PSA"),
              (0, 0.5), (2.0, 10.0), unidade_rx=r"N\s?G\s?/\s?M\s?[L1I]", plausivel=(0, 500),
              exclui=("LIVRE", "RELACAO", "/"), sinal=True),
    # Romberg (15/12/2026): o resultado como o laudo escreve, da linha do teste.
    Parametro("romberg", "Romberg", "", ("ROMBERG",), qualitativo=True, normal_texto="Negativo", linha=True),
    # Bilirrubina total: "BILIRRUBINA TOTAL E FRACOES" é o título do bloco; o valor vem na linha "Bilirrubina total".
    Parametro("bilirrubina", "Bilirrubina total", "mg/dL",
              ("BILIRRUBINA TOTAL", "BILIRRUBINAS TOTAIS", "BILIRRUBINAS TOTAL"),
              (0, 0.5), (0.8, 1.6), unidade_rx=_MG_DL, plausivel=(0.05, 30), exclui=("E FRACOES", "E FRACAO")),
    Parametro("fosfatase_alcalina", "Fosfatase alcalina", "U/L",
              ("FOSFATASE ALCALINA",),
              (20, 85), (90, 320), unidade_rx=_U_L, plausivel=(5, 3000)),
    Parametro("sangue_oculto", "Sangue oculto nas fezes", "",
              ("PESQUISA DE SANGUE OCULTO NAS FEZES", "SANGUE OCULTO NAS FEZES", "PESQUISA DE SANGUE OCULTO", "SANGUE OCULTO"),
              qualitativo=True, normal_texto="Negativo", alcance=12),
    # --- 21/12/2026 (Checagem): sorologias de hepatite e exames de fezes, que não eram lidos. ---
    Parametro("hbsag", "HBsAg", "",
              ("HBSAG", "HBS AG", "ANTIGENO AUSTRALIA", "ANTIGENO DE SUPERFICIE DO VIRUS DA HEPATITE B",
               "ANTIGENO DE SUPERFICIE DA HEPATITE B"),
              qualitativo=True, normal_texto="Não reagente"),
    # "HCV Hepatite "C", Anti" (Med Bretas). "HCV - RNA" da nota é a biologia molecular, outro exame.
    Parametro("anti_hcv", "Anti-HCV", "",
              ("ANTICORPOS ANTI-HCV", "ANTICORPOS ANTI HCV", "ANTI-HCV", "ANTI HCV", "HCV HEPATITE C",
               "ANTICORPOS CONTRA O VIRUS DA HEPATITE C"),
              qualitativo=True, normal_texto="Não reagente", exclui=("- RNA", "RNA")),
    # Número em mUI/mL (= UI/L) com a proteção a partir de 10, ou só "Reagente" (protegido) / "Não reagente".
    Parametro("anti_hbs", "Anti-HBs", "mUI/mL",
              ("ANTICORPOS ANTI-HBS", "ANTICORPOS ANTI HBS", "ANTI-HBS", "ANTI HBS",
               "ANTICORPO CONTRA ANTIGENO DE SUPERFICIE"),
              leitor="anti_hbs", normal_sem_numero=("Reagente",), plausivel=(0, 100000)),
    # Fezes: o resultado é o achado escrito ("Cistos de Endolimax nana", "Cultura negativa"); o "Negativo" que vem
    # depois dele é a referência (Med Bretas, 21/12/2026).
    Parametro("coprocultura", "Coprocultura", "", ("COPROCULTURA", "CULTURA DE FEZES", "CULTURA DAS FEZES"),
              qualitativo=True, normal_texto="Negativo", leitor="fezes"),
    Parametro("parasitologico", "Parasitológico de fezes", "",
              ("PARASITOLOGICO DE FEZES", "PROTOPARASITOLOGICO DE FEZES", "EXAME PARASITOLOGICO", "PROTOPARASITOLOGICO",
               "PARASITOLOGICO"),
              qualitativo=True, normal_texto="Negativo", leitor="fezes"),
    # Tipagem sanguínea (21/12/2026): o grupo ABO e o fator Rh do laudo do laboratório, lidos por `_ler_tipagem`. A ficha
    # do ASO também os traz ("Tipagem Sanguínea / Blood Typing: A"), mas não vale como laudo.
    Parametro("tipagem", "Tipagem sanguínea", "",
              ("GRUPO SANGUINEO", "TIPO SANGUINEO", "TIPAGEM SANGUINEA", "FATOR RH"),
              leitor="tipagem", sempre_normal=True),
    # Ácido úrico (21/12/2026): número em mg/dL, como a creatinina. "Cristais de ácido úrico" da urina não tem unidade.
    Parametro("acido_urico", "Ácido úrico", "mg/dL",
              ("ACIDO URICO",),
              (1.5, 4.5), (5, 9), unidade_rx=_MG_DL, plausivel=(0.5, 25), exclui=("NA URINA", "URINARIO", "URINARIA")),
    # --- Indicadores biológicos da NR-7 (21/12/2026). Resultado e referência (o IBE/EE) com a unidade que o laboratório
    # imprime: g, mg, µg por g de creatinina, por L, por dL, ou %. Lidos por `_ler_ibe`. ---
    *(Parametro(chave, nome, "", nomes, leitor="ibe", normal_sem_numero=_NORMAL_SEM_NUMERO_IBE) for chave, nome, nomes in (
        ("ibe_ttma", "Ácido trans,trans-mucônico",
         ("ACIDO TRANS-TRANS MUCONICO", "ACIDO TRANS-TRANSMUCONICO", "ACIDO TRANS TRANS MUCONICO", "ACIDO TRANS TRANSMUCONICO",
          "ACIDO TRANS,TRANS-MUCONICO", "ACIDO TRANS, TRANS-MUCONICO", "ACIDO TRANS,TRANS MUCONICO", "ACIDO TRANS-MUCONICO",
          "ACIDO TRANSMUCONICO", "ACIDO TT-MUCONICO", "ACIDO T,T-MUCONICO", "ACIDO TRANS TRANS-MUCONICO")),
        ("ibe_metil_hipurico", "Ácido metil-hipúrico",
         ("ACIDO METIL HIPURICO", "ACIDO METILHIPURICO", "ACIDO METIL-HIPURICO", "ACIDOS METIL HIPURICOS",
          "ACIDOS METILHIPURICOS", "ACIDOS METIL-HIPURICOS")),
        ("ibe_hipurico", "Ácido hipúrico", ("ACIDO HIPURICO",)),
        ("ibe_hexanodiona", "2,5-hexanodiona",
         ("2,5 HEXANODIONA", "2.5 HEXANODIONA", "2,5-HEXANODIONA", "2.5-HEXANODIONA", "2-5 HEXANODIONA", "HEXANODIONA")),
        ("ibe_mandelico", "Ácido mandélico", ("ACIDO MANDELICO",)),
        ("ibe_fenilglioxilico", "Ácido fenilglioxílico",
         ("ACIDO FENILGLIOXILICO", "ACIDO FENIL-GLIOXILICO", "ACIDO FENIL GLIOXILICO")),
        ("ibe_etanol", "Etanol", ("ETANOL URINARIO", "ETANOL NA URINA", "ETANOL", "ALCOOL ETILICO", "DOSAGEM DE ALCOOL")),
        ("ibe_orto_cresol", "Orto-cresol", ("ORTO-CRESOL", "ORTO CRESOL", "ORTOCRESOL", "O-CRESOL")),
        ("ibe_tolueno", "Tolueno", ("TOLUENO URINARIO", "TOLUENO NA URINA", "TOLUENO")),
        ("ibe_spma", "Ácido S-fenilmercaptúrico",
         ("ACIDO S-FENILMERCAPTURICO", "ACIDO S-FENIL MERCAPTURICO", "ACIDO S FENILMERCAPTURICO", "ACIDO FENILMERCAPTURICO",
          "ACIDO FENIL-MERCAPTURICO", "ACIDO FENIL MERCAPTURICO", "SPMA")),
        ("ibe_cromo", "Cromo", ("CROMO URINARIO", "CROMO NA URINA", "CROMO")),
        ("ibe_cadmio", "Cádmio", ("CADMIO URINARIO", "CADMIO NA URINA", "CADMIO")),
        ("ibe_ala", "Ácido delta-aminolevulínico",
         ("ACIDO DELTA AMINOLEVULINICO", "ACIDO DELTA-AMINOLEVULINICO", "ACIDO DELTA AMINO LEVULINICO", "ACIDO DELTAMINOLEVULINICO", "ALA-U", "ALA U")),
        ("ibe_chumbo", "Chumbo", ("CHUMBO SANGUINEO", "CHUMBO NO SANGUE", "CHUMBO SERICO", "CHUMBO")),
        ("ibe_tricloroacetico", "Ácido tricloroacético", ("ACIDO TRICLOROACETICO", "ACIDO TRICLORO-ACETICO")),
        ("ibe_carboxi_hb", "Carboxi-hemoglobina",
         ("CARBOXIHEMOGLOBINA", "CARBOXI-HEMOGLOBINA", "CARBOXI HEMOGLOBINA", "CARBOXIEMOGLOBINA")),
        ("ibe_acetona", "Acetona", ("ACETONA URINARIA", "ACETONA NA URINA", "ACETONA")),
        ("ibe_metanol", "Metanol", ("METANOL URINARIO", "METANOL NA URINA", "METANOL")),
        ("ibe_manganes", "Manganês", ("MANGANES",)),
        ("ibe_aluminio", "Alumínio", ("ALUMINIO",)),
    )),
    # --- Resto do hemograma. Opcionais: só entram na tela quando lidos. ---
    Parametro("eritrocitos", "Eritrócitos", "milhões/mm³",
              ("ERITROCITOS", "HEMACIAS", "GLOBULOS VERMELHOS"),
              (3.5, 5.0), (4.8, 6.6), plausivel=(1, 9), opcional=True,
              # "milhões/mm³", "x10⁶/µL", "T/L". Sem unidade de milhão não vale:
              # é a hemácia do sedimento urinário ("3 /campo", "5.000 /mL").
              unidade_rx=r"MILH\w*|MI\s?/|X\s?10\s?\^?\s?6|10\s?\^?\s?6|T\s?/\s?L\b|M\s?/\s?UL",
              exclui=("NA URINA", "POR CAMPO", "/CAMPO")),
    Parametro("hematocrito", "Hematócrito", "%",
              ("HEMATOCRITO",),
              (33, 46), (43, 56), unidade_rx=r"%", plausivel=(10, 75), opcional=True),
    Parametro("vcm", "VCM", "fL",
              ("VCM", "VOLUME CORPUSCULAR MEDIO"),
              # Teto até 105: "83 a 103 fL" (BioAnálise, IKM) ficava sem referência (10/12/2026).
              (76, 88), (94, 105), plausivel=(40, 150), opcional=True,
              # "fL" ou "µm³" (o µ cai na normalização e sobra "M3").
              unidade_rx=r"F\s?L\b|U?\s?M\s?3\b|FENTOLITROS?\b"),
    Parametro("hcm", "HCM", "pg",
              ("HCM", "HEMOGLOBINA CORPUSCULAR MEDIA"),
              (23, 29), (31, 37), unidade_rx=r"P\s?G\b|PICOGRAMAS?\b", plausivel=(10, 50), opcional=True,
              exclui_antes=("CONCENTRACAO", "CONCENTRACAO DE", "CONC.", "CONC. DE")),
    Parametro("chcm", "CHCM", "g/dL",
              ("CHCM", "CONCENTRACAO DE HEMOGLOBINA CORPUSCULAR MEDIA", "CONCENTRACAO HEMOGLOBINA CORPUSCULAR MEDIA"),
              (30, 34), (34, 38), unidade_rx=r"G\s?/\s?DL|G\s?%|%", plausivel=(20, 45), opcional=True),
    Parametro("rdw", "RDW", "%",
              ("RDW", "RDW-CV"),
              (10, 13), (14, 17), unidade_rx=r"%", plausivel=(5, 40), opcional=True,
              exclui=("-SD", "SD")),
    *(
        p
        for chave, nome, nomes, exclui, pct, conta in (
            ("bastonetes", "Bastonetes", ("BASTONETES", "BASTOES", "NEUTROFILOS EM BASTAO"), (),
             ((0, 1), (2, 11)), ((0, 100), (300, 1100))),
            ("segmentados", "Segmentados", ("SEGMENTADOS", "NEUTROFILOS SEGMENTADOS"), (),
             ((35, 55), (60, 80)), ((1000, 2600), (5500, 9500))),
            ("neutrofilos", "Neutrófilos", ("NEUTROFILOS",), ("SEGMENTADOS", "BASTONETES", "EM BASTAO"),
             ((35, 55), (60, 80)), ((1000, 2600), (5500, 9500))),
            ("eosinofilos", "Eosinófilos", ("EOSINOFILOS",), (),
             ((0, 2), (4, 8)), ((0, 100), (300, 800))),
            ("basofilos", "Basófilos", ("BASOFILOS",), (),
             ((0, 1), (1, 3)), ((0, 50), (100, 300))),
            ("linfocitos", "Linfócitos", ("LINFOCITOS",), ("ATIPICOS", "REATIVOS"),
             ((15, 30), (40, 55)), ((500, 1600), (2500, 5500))),
            ("monocitos", "Monócitos", ("MONOCITOS",), (),
             ((1, 4), (8, 14)), ((0, 500), (600, 1500))),
        )
        # O diferencial vem em percentual e em contagem, cada um com a sua faixa.
        for p in (
            Parametro(chave, nome, "%", nomes, *pct, unidade_rx=r"%", plausivel=(0, 100),
                      exclui=exclui, opcional=True, faixa_entre_outras=True),
            Parametro(f"{chave}_abs", nome, "/mm³", nomes, *conta, plausivel=(0, 100000),
                      # "316 /MM'" é o "/mm³" com o expoente lido como apóstrofo (23/12/2026).
                      unidade_rx=r"/?\s?MM\s?3|/\s?UL\b|/\s?CMM|CELS?\s?/\s?MM\s?3|/\s?MM\b",
                      exclui=exclui, opcional=True, faixa_entre_outras=True),
        )
    ),
    Parametro("vpm", "VPM", "fL",
              ("VPM", "VOLUME PLAQUETARIO MEDIO", "VOLUME MEDIO PLAQUETARIO"),
              (6, 8.5), (10, 13), unidade_rx=r"F\s?L\b|U?\s?M\s?3\b|FENTOLITROS?\b", plausivel=(4, 20), opcional=True),
    # --- Triagem toxicológica: uma linha por substância, resultado em texto. ---
    *(
        # Até três palavras entre a substância e o resultado: "COCAINA E METABOLITOS
        # POSITIVO", "BENZODIAZEPINICOS BZO NEGATIVO".
        Parametro(chave, nome, "", nomes, qualitativo=True, normal_texto="Negativo", opcional=True, alcance=3)
        for chave, nome, nomes in (
            ("tox_anfetaminas", "Anfetaminas", ("ANFETAMINAS", "ANFETAMINA", "AMPHETAMINES", "AMPHETAMINE")),
            ("tox_metanfetamina", "Metanfetamina", ("METANFETAMINAS", "METANFETAMINA", "METHAMPHETAMINE")),
            ("tox_mdma", "Ecstasy (MDMA)", ("ECSTASY MDMA", "ECSTASY", "MDMA", "METILENODIOXIMETANFETAMINA")),
            ("tox_barbituricos", "Barbitúricos", ("BARBITURICOS", "BARBITURICO")),
            ("tox_benzodiazepinicos", "Benzodiazepínicos", ("BENZODIAZEPINICOS", "BENZODIAZEPINICO", "BENZODIAZEPINAS")),
            ("tox_cocaina", "Cocaína", ("COCAINA", "BENZOILECGONINA")),
            ("tox_maconha", "Maconha (THC)",
             ("MACONHA", "TETRAHIDROCANABINOL", "TETRA-HIDROCANABINOL", "CANABINOIDES", "CANABINOIDE", "CANABINOIS",
              "THC")),
            ("tox_fenciclidina", "Fenciclidina", ("FENCICLIDINA",)),
            ("tox_opiaceos", "Opiáceos", ("OPIACEOS", "OPIACEO", "OPIOIDES")),
            ("tox_morfina", "Morfina", ("MORFINA",)),
            ("tox_metadona", "Metadona", ("METADONA",)),
            ("tox_triciclicos", "Antidepressivos tricíclicos", ("ANTIDEPRESSIVOS TRICICLICOS", "TRICICLICOS")),
        )
    ),
)}

# Ordem do laudo, para o hemograma aparecer na tela como o laboratório imprime.
_HEMOGRAMA = (
    "eritrocitos", "hemoglobina", "hematocrito", "vcm", "hcm", "chcm", "rdw", "leucocitos",
    "bastonetes", "bastonetes_abs", "segmentados", "segmentados_abs", "neutrofilos", "neutrofilos_abs",
    "eosinofilos", "eosinofilos_abs", "basofilos", "basofilos_abs", "linfocitos", "linfocitos_abs",
    "monocitos", "monocitos_abs", "plaquetas", "vpm",
)
_TOXICOLOGICO = tuple(k for k in PARAMETROS if k.startswith("tox_"))

# Nomes que encerram a janela de um parâmetro: o próximo analito do laudo. Inclui
# os próprios parâmetros e os vizinhos que têm número com a mesma unidade (CHCM
# em g/dL, HDL em mg/dL, glicose média estimada da HbA1c).
_FRONTEIRA_EXTRA = (
    "ERITROCITOS", "HEMACIAS", "HEMATOCRITO", "VCM", "HCM", "CHCM", "RDW", "VPM", "PLAQUETOCRITO",
    "NEUTROFILOS", "SEGMENTADOS", "BASTONETES", "LINFOCITOS", "MONOCITOS", "EOSINOFILOS", "BASOFILOS",
    "HDL", "LDL", "NAO HDL", "LIPIDEOS TOTAIS", "GLICEMIA ESTIMADA", "GLICOSE MEDIA", "HB A1A", "HB A1B", "HB ALA", "HB ALB",
    "CONCENTRACAO DE HEMOGLOBINA", "MIELOCITOS", "METAMIELOCITOS", "PROMIELOCITOS", "BLASTOS",
    # Outros analitos que aparecem no mesmo laudo, com mg/dL ou U/L.
    "BILIRRUBINA", "FOSFATASE", "ACIDO URICO", "ACIDO", "SODIO", "POTASSIO", "CALCIO", "MAGNESIO", "FERRO", "FERRITINA",
    "ALBUMINA", "PROTEINAS", "AMILASE", "LIPASE", "CPK", "CREATINOFOSFOQUINASE", "TSH", "T4", "PSA", "INSULINA",
    "CORTISOL", "VITAMINA", "LIPOPROTEINA", "ZINCO", "CHUMBO", "COLINESTERASE", "MICROALBUMINURIA", "HEMACIAS NA URINA",
    # Cabeçalho do aparelho de ECG ("C. HDL (MG/DL) 0 / IMC 32 (MG/DL)"): o HDL saía 32, que é o IMC (23/12/2026).
    "IMC",
)

# Exame do BRNET → parâmetros. Casa contra o nome normalizado; a ordem importa
# (hemoglobina glicada antes de hemograma, carboxi-hemoglobina fora de tudo).
_EXAME_PARAMETROS: tuple[tuple[re.Pattern, tuple[str, ...]], ...] = (
    (re.compile(r"CARBOXI"), ("ibe_carboxi_hb",)),
    # Indicadores biológicos da NR-7 (21/12/2026), antes da creatinina e do álcool do toxicológico.
    (re.compile(r"MUCONIC"), ("ibe_ttma",)),
    (re.compile(r"\bMETIL ?HIPURIC"), ("ibe_metil_hipurico",)),
    (re.compile(r"\bHIPURIC"), ("ibe_hipurico",)),
    (re.compile(r"HEXANODIONA"), ("ibe_hexanodiona",)),
    (re.compile(r"\bMANDELIC.*GLIOXIL|GLIOXIL.*MANDELIC"), ("ibe_mandelico", "ibe_fenilglioxilico")),
    (re.compile(r"\bMANDELIC"), ("ibe_mandelico",)),
    (re.compile(r"GLIOXIL"), ("ibe_fenilglioxilico",)),
    (re.compile(r"\bETANOL\b|\bALCOOL ETILICO\b|\bALCOOLEMIA\b"), ("ibe_etanol",)),
    (re.compile(r"\bCRESOL"), ("ibe_orto_cresol",)),
    (re.compile(r"\bTOLUENO\b"), ("ibe_tolueno",)),
    (re.compile(r"MERCAPTUR"), ("ibe_spma",)),
    (re.compile(r"\bCROMO\b"), ("ibe_cromo",)),
    (re.compile(r"\bCADMIO\b"), ("ibe_cadmio",)),
    (re.compile(r"AMINOLEVUL"), ("ibe_ala",)),
    (re.compile(r"\bCHUMBO\b"), ("ibe_chumbo",)),
    (re.compile(r"TRICLORO ?ACET"), ("ibe_tricloroacetico",)),
    (re.compile(r"\bACETONA\b"), ("ibe_acetona",)),
    (re.compile(r"\bMETANOL\b"), ("ibe_metanol",)),
    (re.compile(r"\bMANGANES\b"), ("ibe_manganes",)),
    (re.compile(r"\bALUMINIO\b"), ("ibe_aluminio",)),
    (re.compile(r"\bACIDO URICO\b"), ("acido_urico",)),
    (re.compile(r"\bHEMOGLOBINA GLICADA\b|\bHBA1C\b"), ("hba1c",)),
    (re.compile(r"\bHEMOGRAMA\b"), _HEMOGRAMA),
    # "AVALIAÇÃO LABORATORIAL" é a triagem toxicológica do kit (45 de 47 documentos de out–dez; 21/12/2026).
    (re.compile(r"\bTOXICOLOG|\bAVALIACAO LABORATORIAL\b"), _TOXICOLOGICO),
    (re.compile(r"\bLIPIDOGRAMA\b|\bPERFIL LIPIDICO\b|\bCOLESTEROL TOTAL E FRACOES\b"),
     ("colesterol", "hdl", "ldl", "vldl", "triglic")),
    (re.compile(r"\bVLDL\b"), ("vldl",)),
    (re.compile(r"(?<!NAO )\bHDL\b"), ("hdl",)),
    (re.compile(r"(?<!V)\bLDL\b"), ("ldl",)),
    (re.compile(r"\bCOLESTEROL TOTAL\b"), ("colesterol",)),
    (re.compile(r"\bTRIGLICER"), ("triglic",)),
    (re.compile(r"\bCURVA\b|\bTOLERANCIA\b"), ()),
    (re.compile(r"\bGLICEMIA\b|\bGLICOSE\b"), ("glicemia",)),
    (re.compile(r"\bCREATININA\b"), ("creatinina",)),
    (re.compile(r"\bUREIA\b"), ("ureia",)),
    (re.compile(r"\bTGO\b|\bASPARTATO\b"), ("tgo",)),
    (re.compile(r"\bTGP\b|\bALANINA\b"), ("tgp",)),
    (re.compile(r"\bGGT\b|\bGAMA\s?-?\s?GT\b|\bGAMA GLUTAMIL"), ("ggt",)),
    (re.compile(r"\bVDRL\b"), ("vdrl",)),
    (re.compile(r"\bTSH\b|TIREOESTIMULANTE"), ("tsh",)),
    (re.compile(r"\bPSA\b(?!\s*LIVRE)|PROSTATICO ESPECIFICO(?!\s*LIVRE)"), ("psa",)),
    (re.compile(r"\bROMBERG\b"), ("romberg",)),
    (re.compile(r"\bBILIRRUBINA"), ("bilirrubina",)),
    (re.compile(r"\bFOSFATASE ALCALINA\b"), ("fosfatase_alcalina",)),
    (re.compile(r"\bSANGUE OCULTO\b"), ("sangue_oculto",)),
    (re.compile(r"\bTIPAGEM SANGUINEA\b|\bGRUPO SANGUINEO\b|\bTIPO SANGUINEO\b|\bFATOR RH\b"), ("tipagem",)),
    (re.compile(r"\bPLAQUETAS\b"), ("plaquetas",)),
    (re.compile(r"\bRETICULOCIT"), ("reticulocitos", "reticulocitos_abs")),
    (re.compile(r"\bANTI ?HBS\b|ANTICORPO\w* CONTRA (?:O )?ANTIGENO DE SUPERFICIE"), ("anti_hbs",)),
    (re.compile(r"\bHBS ?AG\b|ANTIGENO DE SUPERFICIE|ANTIGENO AUSTRALIA"), ("hbsag",)),
    (re.compile(r"\bANTI ?HCV\b|\bHEPATITE C\b"), ("anti_hcv",)),
    (re.compile(r"\bCOPROCULTURA\b|\bCULTURA D[AE]S? FEZES\b"), ("coprocultura",)),
    (re.compile(r"\bPARASITOLOG|\bPROTOPARASITOLOG|\bEPF\b"), ("parasitologico",)),
)

_DATA = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b")
# Hora com segundos ("05:13:28 8,0 U/L"): o "28" parecia faixa e o resultado era descartado. Portado do back-end.
_HORA = re.compile(r"\b\d{1,2}:\d{2}:\d{2}\b")
# O número não pode ser pedaço de outro token: nem cauda ("MM3" de
# "MILHOES/MM3") nem começo ("52.012" de "CRM 52.0123237-1").
# "3.651,7/mm³": milhar com ponto e decimal com vírgula (contagem absoluta do leucograma; Textract, 24/11).
_NUMERO = r"(?<![A-Z0-9/.,])(\d{1,3}(?:\.\d{3})+,\d+|\d{1,3}(?:\.\d{3})+|\d+(?:[.,]\d+)?)(?![0-9]|[.,][0-9])"
_MILHAR = re.compile(r"\d{1,3}(?:\.\d{3})+")
# Unidade de contagem no sangue. "/ML" (por mililitro) é do sedimento urinário.
# "/PL" e "/PI" são o "/µL" lido pelo OCR; "253000 L 150000 A 450000" perdeu a barra (pente fino do Breno, 01/12).
_UNIDADE_CONTAGEM = re.compile(r"\s*(?:/?\s?MM\s?3|/\s?MM\b|/\s?UL|/\s?L\b|/\s?CMM|/\s?P[LI]\b|L\b(?=\s+\d))")
# Palavra imediatamente antes do número que o torna texto de referência.
_ANTES_REFERENCIA = {
    "A", "ATE", "DE", "QUE", "E", "MAIOR", "MENOR", "IGUAL", "INFERIOR", "SUPERIOR", "ACIMA", "ABAIXO",
    "ENTRE", "<", ">", "<=", ">=", "-",
    # Nome da classe na tabela de diagnóstico ("DIABETICO 126 MG/DL" com o ">" perdido): a glicemia ia 126 com o laudo
    # dizendo 98 e 138 mais adiante (09/12/2026).
    "DIABETICO", "DIABETICOS", "DIABETES",
    # "ATE" lido pelo OCR ("HOMENS AT6 60,0 U/L"): GGT 60/43 e TGP 41 saíam da referência (auditoria do Breno, 27/11).
    "AT6", "AT", "AID", "ATB", "AT8",
    # "Menor que" lido pelo scanner como "Manor qua" (unicodoc-8558911, 27/11).
    "QUA",
}
# Comparação um pouco antes do número: "estão acima de [...] 800 mg/dL" é nota
# do laboratório, com o OCR embaralhando a ordem das palavras.
_COMPARACAO_PERTO = {"ACIMA", "ABAIXO", "MAIOR", "MENOR", "SUPERIOR", "INFERIOR", "IGUAL", "ATE", "ENTRE", "QUANDO"}
# "DETECTADO" sozinho fica de fora: "NAO FOI DETECTADO O USO" virava positivo.
# "Negativa"/"Positiva" (a pesquisa): sangue oculto do Sabin, que não era lido (15/12/2026). Sai como "Negativo"/"Positivo",
# o texto que a tela e o montar_features já conhecem.
_QUALITATIVO = re.compile(r"\b(NAO REAGENTE|NAO-REAGENTE|NEGATIVO|NEGATIVA|REAGENTE|POSITIVO|POSITIVA|NAO DETECTADO)\b"
                          r"(\s+\d+/\d+)?")
_TEXTO_QUALITATIVO = {
    "NAO REAGENTE": "Não reagente", "NEGATIVO": "Negativo", "NEGATIVA": "Negativo", "REAGENTE": "Reagente",
    "POSITIVO": "Positivo", "POSITIVA": "Positivo", "NAO DETECTADO": "Não detectado",
}
_QUALITATIVO_NORMAL = ("Não reagente", "Negativo", "Não detectado")


# Letras que o OCR troca por outro alfabeto ("нь Alc", "응" no lugar de "%"): portado do back-end (27/11).
_CONFUNDIVEIS = str.maketrans({
    "н": "H", "Н": "H", "ь": "B", "Ь": "B", "в": "B", "В": "B", "а": "A", "А": "A", "е": "E", "Е": "E",
    "к": "K", "К": "K", "м": "M", "М": "M", "о": "O", "О": "O", "р": "P", "Р": "P", "с": "C", "С": "C",
    "т": "T", "Т": "T", "х": "X", "Х": "X", "응": "%",
})


def normalizar(texto: str) -> str:
    """Sem acento, maiúsculo, espaço simples. Mantém dígitos, vírgula, ponto, "%",
    "/", "-" e "<>" (fazem parte de valor, unidade e faixa)."""
    texto = (texto or "").translate(_CONFUNDIVEIS)
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().upper()
    texto = texto.replace("³", "3")
    return re.sub(r"[^A-Z0-9,.%/<>\-]+", " ", texto).strip()


def _numero(texto: str) -> float:
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d+", texto):
        return float(texto.replace(".", "").replace(",", "."))
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", texto):
        return float(texto.replace(".", ""))
    return float(texto.replace(",", "."))


def _regex_nomes(nomes: Iterable[str]) -> str:
    alts = sorted({n for n in nomes}, key=len, reverse=True)
    return "|".join(re.escape(n).replace(r"\ ", r"\s+") for n in alts)


# Nome colado em letra, número ou hífen de palavra ("NAO-HDL", "HDL-COLESTEROL") não vale. Hífen solto, de marcador de
# lista, vale: "-COLESTEROL TOTAL.:174 MG/DL" e "COLESTEROL -HDL 42,0" ficavam sem leitura (auditoria do LDL, 27/11).
_ANTES_DO_NOME = r"(?<![A-Z0-9])(?<![A-Z0-9]-)"


def _compilar(p: Parametro) -> re.Pattern:
    exclui = "".join(f"(?!\\s*{re.escape(e)})" for e in p.exclui)
    return re.compile(rf"{_ANTES_DO_NOME}(?:{_regex_nomes(p.nomes)})(?![A-Z0-9]){exclui}")


_RX_NOME = {k: _compilar(p) for k, p in PARAMETROS.items()}
_RX_FRONTEIRA = re.compile(
    rf"{_ANTES_DO_NOME}(?:{_regex_nomes([n for p in PARAMETROS.values() for n in p.nomes] + list(_FRONTEIRA_EXTRA))})(?![A-Z0-9])"
)


def _palavra_antes(texto: str, fim: int) -> str:
    m = re.search(r"(\S+)\s*$", texto[:fim])
    return m.group(1).rstrip(":") if m else ""


def _referencia_antes(jan: str, inicio: int) -> bool:
    antes = _palavra_antes(jan, inicio)
    # Ícone do laudo lido como "0" entre o nome e o resultado ("CREATININA ○ 1,11 MG/DL 0,70 A 1,30"): o zero solto
    # logo depois do nome não é início de faixa (auditoria de exames sem dado, 27/11).
    if antes == "0" and len(jan[:inicio].split()) == 1:
        return False
    # Número antes ("100 - 200") é faixa; pontuação sozinha não é número: "COLESTEROL TOTAL. 260 mg/dl" (Labore, que
    # imprime o nome seguido de pontilhado) perdia colesterol, HDL e triglicerídeos (unicodoc-8513620, 27/11).
    # Hífen solto só é faixa quando vem depois de um número ("70 - 99"); "PIRUVICA - 7 U/L" e "GLICADA - 5,4%" são o
    # resultado depois do nome (OCR novo, 30/11).
    if antes == "-" and not re.fullmatch(r"[\d.,]*\d[\d.,]*", (jan[:inicio].split()[-2:-1] or [""])[0]):
        return bool(_COMPARACAO_PERTO.intersection(jan[:inicio].split()[-3:]))
    if re.fullmatch(r"[\d.,]+", antes) and re.search(r"\d", antes):
        anteriores = jan[:inicio].split()
        # Número do conselho ("CRM 52 13,2 G/DL") e fim de faixa de outra coluna ("12,0 A 16,0 13,2") não abrem
        # faixa (hemoglobina, 09/12).
        if len(anteriores) >= 2 and re.match(r"CR[MFB]\b", anteriores[-2]):
            return False
        if len(anteriores) >= 3 and anteriores[-2] in ("A", "ATE") and re.fullmatch(r"\d+(?:[.,]\d+)?", anteriores[-3]):
            return False
        return True
    if antes in _ANTES_REFERENCIA:
        return True
    # v35: fim de faixa colada no início ("200-239 MG/DL LIMITROFE", tabela de categorias do colesterol).
    if re.fullmatch(r"[\d.,]*\d-", antes):
        return True
    # Pontuação solta logo depois de um número é decimal quebrado pelo OCR: "HB A1C . 4 , 7 %" não é 7.
    if antes and re.fullmatch(r"[.,]+", antes):
        anteriores = jan[:inicio].split()[-2:-1]
        if anteriores and re.fullmatch(r"[\d.,]*\d[\d.,]*", anteriores[0]):
            return True
    return bool(_COMPARACAO_PERTO.intersection(jan[:inicio].split()[-3:]))


_RX_UNIDADE_SEM_BARRA = re.compile(r"(?<=\d )(?:MG|G) DL\b")  # "0.70 MG DL" (OCR comeu a barra), mesmo comprimento
# v34: expoente da unidade grudado no número ("ERITROCITOS 4,9310 6/L" = 4,93 × 10⁶/L): o leitor gravava 4,931
# (38 documentos na tabela v33, auditoria de 02/12). Vira "4,93 106/L", que a unidade "10 6" aceita.
_RX_EXPOENTE_GRUDADO = re.compile(r"(?<![\d.,])(\d[.,]\d{1,2})10 ?(?=[6⁶]\s?/)")
_RX_EXPOENTE_GRUDADO_ESPACO = re.compile(r"(?<![\d.,])(\d[.,]\d{1,2})10 (?=[6⁶]\s?/)")
# v34: nota do laboratório depois da unidade ("VALORES DE COLESTEROL TOTAL 310 MG/DL EM ADULTOS OU 230 MG/DL EM
# CRIANCAS", hipercolesterolemia familiar): o 310 ia para 24 documentos.
_RX_NOTA_DEPOIS = re.compile(r"\s*[.,]?\s*EM (?:ADULTOS|CRIANCAS|CRIANGAS|CNANGAS)\b")  # "PARA ADULTOS" é o cabeçalho da referência
# v34: critério diagnóstico da SBD ("GLICEMIA DE JEJUM MAIOR OU IGUAL A 126 MG/DL, A[O ACASO] 200 MG/DL"), com o
# "ao acaso" ilegível no OCR: o 200 virava a glicemia (5 documentos).
_RX_CRITERIO_SBD = re.compile(r"MAIOR OU IGUAL A \d+\s*MG\s?/\s?DL\s*,\s*A\b[^\d]{0,20}$")


def _valor_numerico(p: Parametro, jan: str) -> Optional[tuple[float, str, int, int]]:
    """(valor, como exibir, início e fim do número na janela)."""
    lo, hi = p.plausivel
    jan = _RX_UNIDADE_SEM_BARRA.sub(lambda u: u.group(0).replace(" ", "/"), jan)
    if p.chave == "eritrocitos":
        jan = _RX_EXPOENTE_GRUDADO.sub(r"\1 10", jan)
    # HbA1c com um decimal logo depois do nome e o "%" lido como 8 ("HB A1C 4,9 8" e "HB A1C 4,98" no laudo
    # DB Diagnósticos, que imprime "4,9 %"): conferido no PDF em 27/11 (8048992, 8197264, 8688305).
    if p.chave == "hba1c":
        # Também sem o "%": "HB A1C 5,4 NORMAL MENOR QUE 5,7%" (o resultado vem colado no nome e a referência depois).
        # v35 passo 2: também "HBA1C 5,1 PRE-DIABETES DE 5,7 A 6,4%", "HB A1C 5,40 MATERIAL", "A1C 5,3 MG/DL RISCO".
        m = re.match(r"\s*[:.]?\s*(\d{1,2},\d[0-79]?)(?:\s?8(?![\d.,%])|(?=\s+(?:MG/DL\s+)?(?:NORMAL|NOTMAL|VALOR|VR\b|V\.R|VIDE"
                     r"|PRE-?\s?DIABET|MATERIAL|RISCO|METODO|HEMOGLOBINA|GLICOSE MEDIA)))", jan)
        if m and lo <= _numero(m.group(1)) <= hi:
            return _numero(m.group(1)), m.group(1), m.start(1), m.end(1)
        # Só o número na janela, que o próximo analito encerrou: "HEMOGLOBINA GLICADA (A1C): 5,5 / GLICEMIA MÉDIA
        # ESTIMADA: 111,2 mg/dL" (unicodoc-8972163, 01/12).
        m = re.fullmatch(r"\s*[:.]?\s*(\d{1,2},\d)\s*", jan)
        if m and len(jan) < JANELA and lo <= _numero(m.group(1)) <= hi:
            return _numero(m.group(1)), m.group(1), m.start(1), m.end(1)
    if p.milhar:
        m = re.search(rf"{_NUMERO}(\s*(?:MIL\b|X\s?10\s?\^?\s?3|X\s?10E3))?", jan)
        pulou_cem = False
        # "LEUCOCITOS 100 % 6.780 /L": o 100 % é o percentual do total; a contagem vem depois (pente fino, 01/12).
        if m and m.group(1) == "100" and (cont := re.match(rf"\s*%?\s*(?={_NUMERO})", jan[m.end():])):
            ini = m.end() + cont.end()
            m2 = re.compile(rf"{_NUMERO}(\s*(?:MIL\b|X\s?10\s?\^?\s?3|X\s?10E3))?").search(jan, ini)
            if m2 and m2.start() == ini and _MILHAR.fullmatch(m2.group(1)):
                m, pulou_cem = m2, True
        if not m or (not pulou_cem and _referencia_antes(jan, m.start())):
            return None
        texto = m.group(1)
        valor = _numero(texto)
        depois = jan[m.end(1):]
        # "/ML" é urina; "2.000 A 7.000" é a faixa do neutrófilo numa tabela
        # embaralhada, não a contagem.
        if re.match(r"\s*/\s?ML\b", depois) or re.match(r"\s*(?:A|ATE|-)\s*\d", depois):
            return None
        if m.group(2) and not _MILHAR.fullmatch(texto) and valor < 1000:
            valor *= 1000
            texto = _fmt(valor)
        elif not (_MILHAR.fullmatch(texto) or _UNIDADE_CONTAGEM.match(depois)):
            # v33: contagem sem separador e sem unidade, com a faixa logo depois ("LEUCOCITOS 5910 4000 A 11000/ MM3").
            return _valor_pela_faixa_livre(p, jan, m) or _contagem_em_mil(p, jan, m)
        if lo <= valor <= hi:
            return valor, texto, m.start(1), m.end(1)
        return _contagem_em_mil(p, jan, m)
    for m in re.finditer(rf"{_NUMERO}\s*(?:{p.unidade_rx})", jan):
        if _referencia_antes(jan, m.start()):
            continue
        # Número que abre uma faixa ("PRE-DIABETES 5,7% A 6,4%") é a referência, não o resultado: com o resultado
        # ilegível, a HbA1c ficava 5,7 em 432 documentos (auditoria do Breno, 27/11).
        # Só faixa com a unidade dos dois lados: "35 U/L ATE 40 U/L" é resultado seguido da referência, e
        # "188 MG/DL A 2 ANOS" é a tabela por idade que vem depois.
        if re.match(rf"\s*A\s+\d+(?:[.,]\d+)?\s*(?:{p.unidade_rx})", jan[m.end():]):
            continue
        if _RX_NOTA_DEPOIS.match(jan, m.end()) or _RX_CRITERIO_SBD.search(jan[:m.start()]):
            continue
        valor = _numero(m.group(1))
        return (valor, m.group(1), m.start(1), m.end(1)) if lo <= valor <= hi else None
    achado = _valor_pela_faixa(p, jan)
    return achado if achado is not None else _valor_colado(p, jan)


_RX_FAIXA_MIL: Optional[re.Pattern] = None


def _contagem_em_mil(p: Parametro, jan: str, m: re.Match) -> Optional[tuple[float, str, int, int]]:
    """v35 passo 2: contagem em milhar sem "MIL" escrito, com a faixa na mesma escala logo depois: "LEUCOCITOS 5,29 4,5
    11,0 ... MIL/MM3", "PLAQUETAS 320 MM3 140 A 400.000", "PLAQUETAS 256/MM3 150 - 450", e "189,000" (milhar com
    vírgula do OCR). Só vale se a faixa estiver no lugar certo do parâmetro e o valor na escala dela."""
    global _RX_FAIXA_MIL
    if _RX_FAIXA_MIL is None:
        _RX_FAIXA_MIL = re.compile(rf"\s*(?:[^\s\d]\S{{0,8}}\s+)?{_NUM_REF}\s*(?:A|ATE|-)?\s*{_NUM_REF}")
    texto = m.group(1); lo, hi = p.plausivel
    barra = re.fullmatch(r"(\d{1,3})\.(\d{3})\d", texto)  # "8.5307MM3": a "/" de "/MM3" lida como 7
    valor = (float(barra.group(1) + barra.group(2)) if barra else float(texto.replace(",", "")) if re.fullmatch(r"\d{1,3},\d{3}", texto)
             else _numero(texto) * 1000)
    f = _RX_FAIXA_MIL.match(jan, m.end(1))
    if not lo <= valor <= hi or not f:
        return None
    a, b = _numero(f.group(1)), _numero(f.group(2))
    for fa, fb in ((1000, 1000), (1000, 1), (1, 1)):
        x, y = a * fa, b * fb
        if x < y and _no_lugar_certo(p, x, y) and x / 1.5 <= valor <= y * 1.5:
            return valor, _fmt(valor), m.start(1), m.end(1)
    return None


# v35: valor colado no nome (ou no "RESULTADO") com a unidade ilegível e a referência logo depois: "GLICOSE 72 TP/5W DE
# REFERENCIA ADULTOS 65 A 99" ("TP/5" é o "mg/dL" de algumas fontes no RapidOCR), "TGO RESULTADO 34 T/ HOMEM 01 A 07
# DIAS - 26 A 98 U/L", "COLESTEROL TOTAL 155 < 200 200-239" (tabela de categorias). Auditoria de 02/12: ~450 valores
# não lidos. Só o primeiro número, só pontuação antes, no máximo um token de lixo até a marca de referência, e na escala
# dos números da referência.
_RX_COLADO = re.compile(
    r"\s*[:.\-]?\s*(\d+(?:[.,]\d+)?)(?![\d.,]*\d)"
    r"\s*(?:(?![\d.,]+\s)\S{1,7}\s+)?"
    r"(?=(?:VALOR|VALORES|V\.?\s?R\.?|VR\b|DE REFERENCIA|REFERENCIA|DESEJAVEL|NORMAL|HOME[MN]S?|MULHER(?:ES)?|ADULTOS?|"
    r"ATE\b|INFERIOR|SUPERIOR|MENOR|MAIOR|[<>]\s?=?\s?\d|\d+(?:[.,]\d+)?\s*(?:A|-|ATE)\s*\d))")
_RX_NUM_IDADE = re.compile(r"(\d+(?:[.,]\d+)?)(?!\s*(?:ANOS?|DIAS?|MES(?:ES)?|HORAS?|H\b|SEMANAS?))")


def _valor_colado(p: Parametro, jan: str) -> Optional[tuple[float, str, int, int]]:
    if p.milhar or p.qualitativo or p.chave.endswith("_abs"):
        return None
    m = _RX_COLADO.match(jan)
    # Diferencial em colunas ("MONOCITOS 68 474/MM3" é 6 % com o "%" lido como 8; "MONOCITOS 3,4 139 ATE 12 300 A
    # 1.200" tem o absoluto depois): só o percentual com casa decimal.
    if m and p.chave in _DIFERENCIAL and not re.search(r"[.,]", m.group(1)):
        return None
    if not m or re.match(r"\s*(?:A|ATE|-)\s*\d", jan[m.end(1):]):
        return None
    # "BILIRRUBINA TOTAL: 1 DIA: ATE 5,1 MG/DL" (tabela de recém-nascido): o número seguido de dia, mês ou ano é a
    # idade da linha da tabela, não o resultado (staging, 11/12/2026: bilirrubina de 1 mg/dL lida da referência).
    if re.match(r"\s*(?:ANOS?|DIAS?|MES(?:ES)?|HORAS?|SEMANAS?)\b", jan[m.end(1):]):
        return None
    # "BASTONETES 08 0/MM3": o "%" lido como 8 depois do zero. E o "%" de verdade em parâmetro que não é percentual é
    # outro exame ("HEMOGLOBINA ... RESULTADO 5,3 %" é a glicada).
    # Creatinina inteira ("CREATININA 1 VALOR DE REFERENCIA") é chamada de nota, não resultado.
    if (p.chave == "creatinina" and not re.search(r"[.,]", m.group(1))) or re.fullmatch(r"0\d", m.group(1)) or (p.unidade != "%" and re.match(r"\s*%(?![A-Z])", jan[m.end(1):])):
        return None
    valor = _numero(m.group(1))
    lo, hi = p.plausivel
    refs = [_numero(n) for n in _RX_NUM_IDADE.findall(jan[m.end(1):m.end(1) + 80]) if n not in (".", ",")]
    refs = [r for r in refs if r > 0]
    if not lo <= valor <= hi or not refs or not min(refs) / 5 <= valor <= max(refs) * 5:
        return None
    return valor, m.group(1), m.start(1), m.end(1)


# O RapidOCR perde ou troca a unidade ao lado do valor ("CHCM.. 33,3 / 31,5 a 35,5 %", "HCM 28,6 bd 27,0 a 32,0 pg"):
# na comparação com o Textract (23/11, 197 documentos de produção) 82 documentos perdiam algum valor por isso. A unidade
# vem então da faixa de referência logo depois do número, que precisa estar no lugar certo para o parâmetro.
_RX_FAIXA_COM_UNIDADE = r"\s*(?:\S{{1,4}}\s+)?{num}\s*(?:A|ATE|-)\s*{num}\s*(?:{uni})"


def _valor_pela_faixa(p: Parametro, jan: str) -> Optional[tuple[float, str, int, int]]:
    lo, hi = p.plausivel
    m = next((x for x in re.finditer(_NUMERO, jan) if not _referencia_antes(jan, x.start())), None)
    if not m:
        return None
    faixa = re.match(_RX_FAIXA_COM_UNIDADE.format(num=_NUM_REF, uni=p.unidade_rx), jan[m.end():m.end() + 70])
    if not faixa:
        return _valor_pela_faixa_livre(p, jan, m)
    a, b = _numero(faixa.group(1)), _numero(faixa.group(2))
    valor = _numero(m.group(1))
    # O número tem de ser da ordem da faixa: "basófilos 35 / 0 a 2 %" é o valor de outra linha da tabela embaralhada.
    if not (a < b and _no_lugar_certo(p, a, b) and lo <= valor <= hi and a / 2 <= valor <= b * 2):
        return None
    return valor, m.group(1), m.start(1), m.end(1)


# v33 (pente fino do Breno, 02/12): a unidade quebrada pelo OCR fica entre o valor e a faixa, e a faixa vem com a
# unidade no meio ou sem unidade: "HEMOGLOBINA 14,9 P/5 12,0 G/DL A 17,5 G/DL", "HEMOGLOBINA 16,6 TP/6 13,0 A 16,5",
# "LEUCOCITOS POR MM3 6330 ADULTOS 3.500 - 10.000". Vale no texto do RapidOCR e no do Textract. Só entra quando a
# leitura normal não achou nada, e com trava mais justa que a da faixa com unidade: valor da ordem da faixa e diferente
# dos dois limites. Validação: nos documentos em que a leitura normal acha o valor, esta dá o mesmo valor (v33/validar_livre.py).
_RX_FAIXA_LIVRE: Optional[re.Pattern] = None  # compilada no primeiro uso (_NUM_REF e _UNIDADE_REF vêm abaixo)


def _valor_pela_faixa_livre(p: Parametro, jan: str, m: Optional[re.Match] = None) -> Optional[tuple[float, str, int, int]]:
    lo, hi = p.plausivel
    if m is None:
        m = next((x for x in re.finditer(_NUMERO, jan) if not _referencia_antes(jan, x.start())), None)
    if not m or _referencia_antes(jan, m.start()):
        return None
    # número logo seguido de "A"/"-" é o começo de uma faixa, não o resultado
    if re.match(r"\s*(?:A|ATE|-)\s*\d", jan[m.end():]):
        return None
    global _RX_FAIXA_LIVRE
    if _RX_FAIXA_LIVRE is None:
        _RX_FAIXA_LIVRE = re.compile(rf"\s*(?:[^\s\d]\S{{0,7}}\s+|\S{{1,4}}\s+){{0,2}}{_NUM_REF}{_UNIDADE_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}(?![\d]){_SEM_IDADE}")
    faixa = _RX_FAIXA_LIVRE.match(jan, m.end())
    if not faixa or faixa.end() - m.end() > 70:
        return None
    a, b = _numero(faixa.group(1)), _numero(faixa.group(2))
    valor = _numero(m.group(1))
    if not (a < b and _no_lugar_certo(p, a, b) and lo <= valor <= hi and a / 1.5 <= valor <= b * 1.5
            and valor not in (a, b)):
        return None
    return valor, m.group(1), m.start(1), m.end(1)


class FaixaLaudo(NamedTuple):
    minimo: Optional[float]
    maximo: Optional[float]
    # "Inferior a 190": o próprio 190 já está fora.
    teto_exclusivo: bool = False


_NUM_REF = r"(\d{1,3}(?:\.\d{3})+|\d+(?:[.,]\d+)?)"
_UNIDADE_REF = r"(?:\s*(?:MG\s?/\s?DL|G\s?/\s?DL|U\s?/\s?L|%|/?\s?MM\s?3|/\s?UL|MIL(?:\s?/\s?MM\s?3)?))?"
_SEM_IDADE = r"(?!\s*(?:ANO|ANOS|MES|MESES|DIA|DIAS)\b)"
_RX_INTERVALO = re.compile(rf"(?<![A-Z\d.,/]){_NUM_REF}{_UNIDADE_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}(?![\d]){_SEM_IDADE}")
# Tabela em que o OCR comeu o conector: "60,0 99,0 MG/DL".
_RX_PAR = re.compile(rf"(?<![A-Z\d.,/]){_NUM_REF}\s+{_NUM_REF}(?![\d.,/]){_SEM_IDADE}")
_RX_TETO = re.compile(
    # (?![\d.,]\d): o número inteiro, senão "ATE 60 ANOS" virava teto 6 (PSA por idade, 15/12/2026).
    rf"(INFERIOR OU IGUAL(?: A)?|MENOR OU IGUAL(?: A)?|<\s?=|ATE(?: A)?|ALE)\s*{_NUM_REF}(?![\d.,]?\d){_SEM_IDADE}"  # "ALE" = ATE no OCR
    rf"|(INFERIO[RT] A|MENOR QUE|MENOR DE|ABAIXO DE|<)\s*{_NUM_REF}(?![\d.,]?\d){_SEM_IDADE}"
)
# Daqui em diante são as outras classes da tabela, não a de quem está normal.
_RX_OUTRA_CLASSE = re.compile(
    r"\b(?:PRE.?DIABET\w*|DIABET\w*|LIMITROFE|ALTO|ELEVADO|RISCO|TOLERANCIA|DIAGNOSTICO|META|CONTROLE|ANTERIOR|ANTERIORES|PACIENTES?|DM1|DM2|DATA HORA|RESULTADO)\b"
)
_RX_NAO_ADULTO = re.compile(
    r"\b(?:CRIANCAS?|ADOLESCENTES?|RECEM|NEONATOS?|PREMATUROS?|CORDAO|LACTENTES?|INFANTIL)\b"
    r"|\b\d+\s*(?:ANO|ANOS|MES|MESES|DIA|DIAS)\b|\b\d+[AM]\d+[MD]"
)
# "MAS." e "FEM." abreviados na tabela por sexo; "MAS" sem ponto é a conjunção e só conta antes de número ("MAS 13,0
# A 17,0", hemoglobina 09/12). v35: "HOMEN." e "FERN." do OCR.
_RX_HOMEM = re.compile(r"\b(?:HOMEM|HOMENS|HOMEN|HONEM|HAMENS|MASCULINO)\b|\bMASC?\.|\bMASC(?=\s+(?:MAIS|ACIMA|\d))"
                       r"|\bMASC?\b(?=\s*\d)")
_RX_MULHER = re.compile(r"\b(?:MULHER|MULHERES|MUIHER|MUIHERES|MULHARES|FEMININO)\b|\bFE(?:M|RN)\.|\bFEM\b(?=\s*\d)")
# "Sexo: M", "Gênero / Genre: Masculino". "Para pacientes DO sexo feminino, anotar DUM" (ficha) não é o sexo.
_RX_SEXO = re.compile(r"(?<!PACIENTES DO )(?<!PACIENTE DO )\b(?:SEXO|GENERO(?:\s*/\s*GENRE)?|GENRE|GENDER)\s*[:/]?\s*(MASCULINO|FEMININO|MALE|FEMALE|M|F)\b"
                      # "SEXO F M X": as opções do formulário, não a resposta (23/12/2026).
                      r"(?!\W+(?:MASCULINO|FEMININO|M|F)\b)")
_RX_ADULTO = re.compile(r"\bADU[LI]TOS?\b(?:\s+(?:ACIMA|MAIOR(?:ES)?)\s+DE\s+\d+\s+ANOS)?"
                        # v35: "SUPERIOR A 1 MES 70 A 99", "MAIOR QUE 1 ANO ATE 41": vale para todo adulto.
                        r"|\b(?:SUPERIOR|ACIMA|MAIOR(?:ES)?|MAICR|MAIS)\s+(?:A|DE|QUE)\s+(?:1[0-2]?|[2-9])\s+(?:MES(?:ES)?|ANOS?)\b(?!\W{0,3}(?:A|ATE|E)\s+\d+\s*(?:MES|ANO))")
# Faixa etária de adulto escrita pela idade: "Superior a 19 anos", "Acima de 18
# anos", ">= 20 anos", "20 anos ou mais".
_RX_IDADE_ADULTA = re.compile(
    r"\b(?:SUPERIOR|SUPERFOR|SUPERLOR|ACIMA|MAIOR(?:ES)?|A PARTIR)\s+(?:A|DE|QUE)\s*(?:1[89]|20)\s+[AE]NOS\b"
    r"|(?:>\s?=?)\s*(?:DE\s+)?(?:1[89]|20)\s+[AE]NOS\b"
    r"|\b(?:1[89]|20)\s+ANOS\s+(?:OU MAIS|OU MAIOR|EM DIANTE)\b"
)
_RX_TABELA_DE_RISCO = re.compile(r"\b(?:RISCO|INTERMEDIARIO|META|METAS|CATEGORIA)\b")
_RX_COM_JEJUM = re.compile(r"\bCOM JEJUM\b")
_RX_SEM_JEJUM = re.compile(r"\bSEM JEJUM\b")
# Limite de baixo do HDL. Os dois sentidos dizem o mesmo número: "menor que 40" é
# o baixo, "maior que 40" é o desejável.
_RX_PISO = re.compile(
    rf"(MAIOR OU IGUAL A|MAIOR QUE|MAIOR DE|SUPERIOR A|ACIMA DE|>\s?=|>|MENOR QUE|MENOR DE|INFERIOR A|<\s?=|<)"
    rf"\s*{_NUM_REF}{_SEM_IDADE}"
)


def _sexo_do_documento(norm: str) -> Optional[str]:
    """Sexo impresso no laudo. Fica no processo: não vai para log nem para fora."""
    m = _RX_SEXO.search(norm)
    if not m:
        return None
    return {"MALE": "M", "FEMALE": "F"}.get(m.group(1), m.group(1)[0])


def _no_lugar_certo(p: Parametro, minimo: Optional[float], maximo: Optional[float]) -> bool:
    if minimo is not None and not (p.ref_min and p.ref_min[0] <= minimo <= p.ref_min[1]):
        return False
    return maximo is None or bool(p.ref_max and p.ref_max[0] <= maximo <= p.ref_max[1])


def _intervalo(p: Parametro, m: re.Match) -> Optional[FaixaLaudo]:
    a, b = _numero(m.group(1)), _numero(m.group(2))
    # "150 A 400" ao lado de "MIL/MM3" é 150.000 a 400.000.
    for escala in (1, 1000) if p.milhar else (1,):
        if a < b and _no_lugar_certo(p, a * escala, b * escala):
            return FaixaLaudo(a * escala, b * escala)
    # "140 A 400.000 /MM3": só o máximo com o milhar escrito (pente fino do Breno, 01/12).
    if p.milhar and a < 1000 <= b and _no_lugar_certo(p, a * 1000, b):
        return FaixaLaudo(a * 1000, b)
    return None


# Milhar que o OCR gravou com espaço no lugar do ponto: "3 500 A 10.500". Só nas
# contagens (`milhar`), sem zero à esquerda, sem letra colada antes (o "3" de
# "MM3 150 A 450" não é milhar) e com o grupo de três dígitos fechado.
# A conferência de `ref_min`/`ref_max` continua barrando o que não for faixa.
_RX_MILHAR_COM_ESPACO = re.compile(r"(?<![A-Z\d.,/])([1-9]\d{0,2}) (\d{3})(?![\d.,])")


# Tabela em que cada linha diz o sexo e a idade, embaralhada pelo OCR (09/12/2026, creatinina de um laudo da Modec):
# "MULHERES : 0,66 A 1,09 ... HOMENS ATE 50 ANOS 0,84 A 1,25 MG/DL MULHERES MAIORES DE 18 ANOS: 51 ML/MIN ...
# HOMENS ACIMA DE 50 ANOS 0,81 A 1,44". A leitura pelo "adulto" pegava o "maiores de 18 anos" das mulheres e caía na
# faixa de acima de 50 para um homem de 43: 1,32 saía normal e a regra da empresa para creatinina acima não disparava.
# Também a tabela só por idade ("DE 18 A 59 ANOS: 74 A 100 MG/DL ACIMA DE 60 ANOS: 75 A 121"), que ficava sem faixa.
_RX_ROTULO_IDADE = re.compile(
    r"(?:\b(?P<sexo>HOMEM|HOMENS|MASCULINO|MULHER|MULHERES|FEMININO)\b\s*[:\-]?\s*)?"
    r"(?:\bDE\s+)?(?:(?<![\d,.])(?P<de>\d{1,3})\s*(?:A|ATE)\s*(?P<ate>\d{1,3})\s*(?P<u1>ANOS|MES(?:ES)?)"
    r"|(?:\b(?:ATE|ABAIXO DE|MENOR(?:ES)? (?:DE|QUE))|<\s?=?)\s*(?P<teto>\d{1,3})\s*(?P<u2>ANOS|MES(?:ES)?)"
    r"|(?:\b(?:ACIMA DE|SUPERIOR A|MAIOR(?:ES)? (?:DE|QUE))|>\s?=?)\s*(?P<piso>\d{1,3})\s*(?P<u3>ANOS|MES(?:ES)?)"
    r"|(?<![\d,.])(?P<desde>\d{1,3})\s*(?P<u4>ANOS|MES(?:ES)?) (?:E|OU) (?:ACIMA|MAIS)"
    r"|\b(?P<adulto>ADULTOS?)(?!\s*\(?\s*(?:HOMENS?|MULHER(?:ES)?|MASCULINO|FEMININO)))"
    r"\b(?:\s+DE\s+IDADE)?\s*[:\-.]?\s*")
_RX_IDOSO = re.compile(r"\b(?:IDOSOS?|GERIATRIC\w*|TERCEIRA IDADE)\b")
_RX_FAIXA_DA_LINHA = re.compile(rf"{_NUM_REF}{_UNIDADE_REF}(?:\s*(?:A\.?|ATE|-[\s-]*)\s*|\s+){_NUM_REF}(?![\d])")


def _linha_vale(m: re.Match, idade: float, inclusivo: bool = False) -> tuple[bool, float]:
    """Se a linha da tabela vale para a idade do paciente, e a idade em que ela começa (a mais alta é a mais específica)."""
    unidade = m.group("u1") or m.group("u2") or m.group("u3") or m.group("u4") or "ANOS"
    divisor = 12 if unidade.startswith("MES") else 1
    if m.group("adulto"):
        return idade >= 18, 18
    if m.group("de"):
        desde = int(m.group("de")) / divisor
        return desde <= idade <= int(m.group("ate")) / divisor, desde
    # "Até" inclui o limite; "<", "menor" e "abaixo", não. Com `inclusivo`, a idade em anos completos (50 = entre 50 e
    # 51) cabe no "> 50 anos": só quando a leitura estrita não deixa linha nenhuma ("HOMENS < 50 ANOS: 19 A 44 / HOMENS
    # > 50 ANOS: 18 A 55" para quem tem 50; ureia, 10/12/2026). "ADULTO 70 A 105 > 60 ANOS 80 A 115" continua dando a
    # do adulto a quem tem 60: na dúvida, a faixa mais estreita.
    completos = inclusivo and float(idade).is_integer()
    if m.group("teto"):
        teto = int(m.group("teto")) / divisor
        estrito = bool(re.search(r"<(?!\s?=)|MENOR|ABAIXO", m.group(0)))
        return (idade < teto if estrito else idade <= teto), 0
    if m.group("desde"):
        desde = int(m.group("desde")) / divisor
        return idade >= desde, desde
    desde = int(m.group("piso")) / divisor
    return (idade >= desde if completos else idade > desde), desde


def _faixa_por_sexo_e_idade(p: Parametro, texto: str, sexo: Optional[str],
                            idade: Optional[float]) -> Optional[FaixaLaudo]:
    """
    Numa tabela em que cada linha traz o rótulo da idade (e às vezes o do sexo)
    seguido da faixa, a faixa da linha que bate com o paciente. Toda dúvida vira
    None e a leitura de sempre decide: sem idade do paciente, linhas com e sem
    sexo misturadas, tabela só por idade dentro de um bloco de sexo, ou duas
    linhas que batem com faixas diferentes.
    """
    if idade is None:
        return None
    linhas = [(m, r) for m in _RX_ROTULO_IDADE.finditer(texto) if (r := _RX_FAIXA_DA_LINHA.match(texto, m.end()))]
    # "150.000 A 450.000/MM EM ADULTOS 140.000 A 500.000/MM EM CRIANCAS": o "em adultos" é rótulo da faixa de trás; a
    # faixa colada depois dele é a de crianças (plaquetas, AMSPEC, 10/12/2026).
    linhas = [(m, r) for m, r in linhas if not (m.group("adulto") and re.search(
        rf"{_NUM_REF}{_UNIDADE_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}[^\d]{{0,12}}?\b(?:EM|PARA|P/)\s*$", texto[:m.start()]))]
    # Só "ADULTOS" ao lado de crianças e recém-nascidos ("ADULTOS 74-106 MG/DL CRIANCAS 60-100 MG/DL"): a leitura de
    # sempre vê duas faixas sem rótulo de sexo e desiste; aqui vale a linha do adulto. Linha de idoso sem a idade escrita
    # deixa a dúvida para quem tem 60 ou mais.
    if not linhas or (idade >= 60 and _RX_IDOSO.search(texto)):
        return None
    inclusivo = not any(_linha_vale(m, idade)[0] for m, _ in linhas)
    linhas = [(m, r) for m, r in linhas if _linha_vale(m, idade, inclusivo)[0]]
    if not linhas:
        return None
    com_sexo = [bool(m.group("sexo")) for m, _ in linhas if not m.group("adulto")]
    if any(com_sexo) and not all(com_sexo):
        return None
    if not any(com_sexo) and (_RX_HOMEM.search(texto) or _RX_MULHER.search(texto)):
        return None  # "MASCULINO 15 a 16 anos ... > 19 anos": a idade é de um bloco de sexo, leitura de sempre
    if any(com_sexo) and sexo is None:
        return None
    # Linhas que valem para o paciente, pela idade em que começam: "ADULTO 70 A 105 > 60 ANOS 80 A 115" dá as duas a
    # quem tem 64, e vale a mais específica (> 60). Empate com faixas diferentes é dúvida: None.
    validas: dict[float, set] = {}
    for m, r in linhas:
        if m.group("sexo") and ("F" if m.group("sexo").startswith(("MUL", "FEM")) else "M") != sexo:
            continue
        dentro, desde = _linha_vale(m, idade, inclusivo)
        faixa = _intervalo(p, r) if dentro else None
        if faixa is not None:
            validas.setdefault(desde, set()).add(faixa)
    if not validas:
        return None
    faixas = validas[max(validas)]
    return faixas.pop() if len(faixas) == 1 else None


# Glicemia sem a faixa normal escrita do jeito de sempre (09/12/2026: 772 de 3.410 glicemias lidas ficavam sem
# referência, entre elas 175 e 259 mg/dL). Só quando nada mais foi lido; cada forma é a impressa pelo laboratório:
#   "EM JEJUM 65 A 99 MG/DL SEM JEJUM 70 A 140"          → a de jejum (o ASO colhe em jejum);
#   "NORMAL 70 A 99 MG/DL" / "NORMAL INFERIOR A 100"      → a linha do normal na tabela de diagnóstico;
#   "70,0 A 99 MG/DL 100 A 126 MG/DL" (sem rótulo)       → duas classes encostadas: a primeira é a normal;
#   "ENTRE 100 MG/DL E 125 MG/DL ... PRE-DIABETES"        → só o pré-diabetes impresso: normal é abaixo de 100.
_RX_GLIC_JEJUM = re.compile(rf"(?<!SEM )\b(?:EM|COM) JEJUM\W{{0,4}}{_NUM_REF}{_UNIDADE_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}(?![\d])")
_RX_GLIC_NORMAL = re.compile(rf"\bNORMAL\W{{0,4}}(?:DE\s+)?{_NUM_REF}{_UNIDADE_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}(?![\d])")
_RX_GLIC_NORMAL_TETO = re.compile(rf"\bNORMAL\W{{0,4}}(?:INFERIOR A|MENOR (?:QUE|DE)|ABAIXO DE|<)\s*{_NUM_REF}(?![\d])")
_RX_GLIC_CLASSES = re.compile(rf"^\W*(?:MG\s?/\s?DL\W*)?{_NUM_REF}(?:\s*(?:A|-)\s*|\s+){_NUM_REF}\s*MG\s?/\s?DL\W*(?:NORMAL\W*)?"
                              rf"{_NUM_REF}\s*(?:A|-)\s*\d")
_RX_GLIC_PRE_DIABETES = re.compile(r"(?:ENTRE\s*)?\b100\s*(?:MG\s?/\s?DL)?\s*(?:E|A|-|ATE)\s*12[56]\b.{0,160}?PRE-?\s?DIABE"
                                   r"|\bENTRE\s*100\s*MG\s?/\s?DL\s*E\b.{0,60}?\b12[56]\s*MG\s?/\s?DL.{0,160}?PRE-?\s?DIABE"
                                   r"|PRE-?\s?DIABE\w*\W{0,25}100\s*(?:MG\s?/\s?DL)?\s*(?:E|A|-|ATE)\s*12[56]\b")


# "65,0 A 99,0 MG/DL NORMAL 100,0 A 125,0 MG/DL ALTERADO": o rótulo vem DEPOIS da faixa, e "NORMAL 100 A 125" lido
# pela frente dava o pré-diabetes como normal (18 glicemias normais saíam abaixo na medição de 09/12).
_RX_GLIC_NORMAL_DEPOIS = re.compile(rf"{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}\s*(?:MG\s?/\s?DL)?\W{{0,3}}NORMAL\b"
                                    rf"|{_NUM_REF}\s+{_NUM_REF}\s*MG\s?/\s?DL\W{{0,3}}NORMAL\b")
# "VALOR DE REFERENCIA DE 60 A 99 MG/DL", "VL.REF. 60,0 A 100,0", "HOMENS E NAO GESTANTES DE 70 A 99" (que vale também
# para a mulher), "VALOR DE REFERENCIA 70 - - 99": o rótulo encosta na faixa. A leitura de sempre cortava no
# "RESULTADOS ANTERIORES" ou no "RESULTADO" que vem antes, ou desistia pelo "HOMENS".
_RX_GLIC_REFERENCIA = re.compile(
    rf"(?:\b(?:VALOR(?:ES)?\s*(?:DE\s+)?REFERENCI\w*|VL\.?\s?REF\.?)\W{{0,4}}(?:VR\s+(?:[A-Z]{{2}}\s+)?)?"
    rf"(?:HOMENS E NAO GESTANTES\W*)?(?:NORMAL\W*)?"
    rf"|\bHOMENS E NAO GESTANTES\W*)(?:DE\s+)?{_NUM_REF}\s*(?:A|ATE|IN|-[\s-]*)\s*{_NUM_REF}\s*MG")
# "DE 60 A 99 MG/DL" logo depois do valor, com o hemograma embaralhado em seguida ("SERIE VERMELHA HOMENS MULHERES").
_RX_GLIC_DE_A = re.compile(rf"^\W*(?:MG\s?/\s?DL\W*)?DE\s+{_NUM_REF}\s*(?:A|ATE)\s*{_NUM_REF}\s*MG\s?/\s?DL")
# A faixa logo depois do valor e, em seguida, o histórico do paciente: "70 A 99 MG/DL DATA VALOR 94 97 80" e
# "RESULTADOS ANTERIORES 70 A 99 MG/DL 77 MG/DL". A leitura de sempre via ali duas faixas e desistia.
_RX_GLIC_FAIXA_E_HISTORICO = re.compile(
    rf"^\W*(?:MG\s?/\s?DL\W*)?(?:{_NUM_REF}\s*(?:A|ATE)\s*{_NUM_REF}\s*MG\s?/\s?DL\W*DATA\W*VALOR\b"
    rf"|RESULTADOS? ANTERIOR\w*\W*{_NUM_REF}\s*(?:A|ATE)\s*{_NUM_REF}\s*MG\s?/\s?DL)")
# Decimal quebrado pelo OCR: "70, 0 A 99,0 MG/DL" e "70, A 99,0 MG/DL" (a leitura de sempre pegava "0 A 99").
_RX_GLIC_DECIMAL_QUEBRADO = re.compile(r"^\W*(?:MG\s?/\s?DL\W*)?(\d{2,3}),\s?\d?\s*A\s*(\d{2,3}(?:,\d)?)\s*MG\s?/\s?DL")
# Escala em gráfico ("<50 50 70 70 100 100 126 126 600 >600") com o texto do laboratório dizendo onde está o normal.
_RX_GLIC_GRAFICO = re.compile(
    r"<\s?50\s+50\s*-?\s*70\s+70\b.{0,400}?VALORES DE GLICEMIA ENTRE\s*"
    r"(?:70 E 100 MG\s?/\s?DL ENCONTRAM-SE DENTRO|100 E 126 MG\s?/\s?DL INDICAM ELEVACAO)")


_RX_GLIC_REF_JEJUM = re.compile(rf"\bREFERENCIA\W{{0,4}}(?:DE\s+|EM\s+)?JEJUM\W{{0,4}}{_NUM_REF}\s*(?:A|ATE|-)?\s*{_NUM_REF}(?![\d])")
# Faixa impressa entre o nome e o valor: "VALORES DE REFERENCIA ... DE 70,0 A 100,0 MG/DL RESULTADO 85,7" e
# "CRIANCAS E ADULTOS 65 A 99 MG/DL 90,8". Só a que encosta no valor, e sem linha de criança no meio.
_RX_GLIC_FAIXA_ANTES = re.compile(
    rf"\b(?:REFERENCIA\w*|ADULTOS?)\b(?:(?!CRIANCA|RECEM|NEONAT|PREMATUR|CORDAO).){{0,80}}?(?:\bDE\s+)?"
    rf"{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}\s*(?:MG\s?/\s?DL)?\W*(?:RESULTADO\W*)?$")
_RX_GLIC_NORMAL_ANTES = re.compile(rf"\bREFERENCIA\W{{0,4}}NORMAL\W{{0,4}}{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}\s*MG")


class _Grupos:
    def __init__(self, m: Optional[re.Match] = None):
        self._g = [g for g in m.groups() if g is not None] if m else []

    @classmethod
    def de(cls, *grupos: str) -> "_Grupos":
        g = cls()
        g._g = list(grupos)
        return g

    def group(self, i: int) -> str:
        return self._g[i - 1]


def _faixa_glicemia_antes(p: Parametro, texto: str) -> Optional[FaixaLaudo]:
    for rx in (_RX_GLIC_FAIXA_ANTES, _RX_GLIC_NORMAL_ANTES):
        m = rx.search(texto)
        if m and (faixa := _intervalo(p, m)) is not None:
            return faixa
    return None


# "VALOR DE REFERENCIA 94 MG/DL GLICEMIA DE JEJUM ENTRE 100 MG/DL E GLICOSE 125 MG/DL CONDICAO ANTERIORMENTE": o OCR
# embaralhou a coluna e o 125 do pré-diabetes cai logo depois de "GLICOSE"; o resultado é o 94. Em 20 laudos de um
# laboratório o valor ia como 125 (09/12/2026). Sem achar o resultado de verdade, não há leitura.
_RX_GLIC_FIM_DA_FAIXA = re.compile(r"\bENTRE\s*100\s*MG\s?/\s?DL\s*E\s*$")
_RX_GLIC_VALOR_ANTES_DA_FAIXA = re.compile(
    r"(?<![\d.,])(\d{2,3}(?:[.,]\d+)?)\s*MG\s?/\s?DL\s*GLICEMIA DE JEJUM ENTRE\s*100\s*MG\s?/\s?DL\s*E\s*$")


_RX_GLIC_RESULTADO_ROTULADO = re.compile(r"\bRESULTADO\W{0,3}(\d{2,3}(?:[.,]\d+)?)\s*MG\s?/\s?D[L1]")


def _valor_glicemia_rotulado(p: Parametro, jan: str):
    m = _RX_GLIC_RESULTADO_ROTULADO.search(jan)
    if not m or not (p.plausivel[0] <= _numero(m.group(1)) <= p.plausivel[1]):
        return None
    return _numero(m.group(1)), m.group(1), m.start(1), m.end(1)


def _valor_glicemia_embaralhado(p: Parametro, norm: str, inicio_nome: int, ini: int, achado):
    valor, _, _, _ = achado
    desde = max(0, inicio_nome - 120)
    antes = norm[desde:inicio_nome]
    if valor not in (125, 126) or not _RX_GLIC_FIM_DA_FAIXA.search(antes):
        return achado
    real = _RX_GLIC_VALOR_ANTES_DA_FAIXA.search(antes)
    if not real or not (p.plausivel[0] <= _numero(real.group(1)) <= p.plausivel[1]):
        return None
    return _numero(real.group(1)), real.group(1), desde + real.start(1) - ini, desde + real.end(1) - ini


def _faixa_glicemia(p: Parametro, texto: str) -> Optional[FaixaLaudo]:
    for rx in (_RX_GLIC_NORMAL_DEPOIS, _RX_GLIC_JEJUM, _RX_GLIC_REF_JEJUM, _RX_GLIC_NORMAL):
        m = rx.search(texto)
        if m and (faixa := _intervalo(p, _Grupos(m))) is not None:
            return faixa
    for rx in (_RX_GLIC_FAIXA_E_HISTORICO, _RX_GLIC_DECIMAL_QUEBRADO, _RX_GLIC_DE_A):
        m = rx.match(texto)
        if m and (faixa := _intervalo(p, _Grupos(m))) is not None:
            return faixa
    m = _RX_GLIC_REFERENCIA.search(texto[:200])
    if m and (faixa := _intervalo(p, m)) is not None:
        return faixa
    if _RX_GLIC_GRAFICO.search(texto):
        return FaixaLaudo(70.0, 100.0, True)
    m = _RX_GLIC_NORMAL_TETO.search(texto)
    if m and _no_lugar_certo(p, None, _numero(m.group(1))):
        return FaixaLaudo(None, _numero(m.group(1)), True)
    m = _RX_GLIC_CLASSES.match(texto)
    if m and 0 <= _numero(m.group(3)) - _numero(m.group(2)) <= 2 and (faixa := _intervalo(p, m)) is not None:
        return faixa
    if _RX_GLIC_PRE_DIABETES.search(texto):
        return FaixaLaudo(None, 100.0, True)
    return None


def _faixa_no_texto(p: Parametro, depois: str, sexo: Optional[str]) -> Optional[FaixaLaudo]:
    """
    A faixa de adulto impressa logo depois do resultado, ou None. Errar aqui marca
    como alterado quem está normal, então toda dúvida vira None: faixa por idade
    sem adulto, coluna de homem e mulher sem saber o sexo, dois intervalos sem
    rótulo, número fora do lugar deste parâmetro.
    """
    # Tabela de duas colunas de idade intercaladas ("2 A 19 ANOS CATEGORIA ACIMA DE 20 ANOS CATEGORIA ABAIXO DE 150
    # DESEJAVEL ABAIXO DE 200 DESEJAVEL ..."): a ordem do texto não diz de que coluna é cada faixa. Desiste.
    if len(re.findall(r"\bCATEGORIA\b", depois[:300])) >= 2:
        return None
    texto = depois[:170]
    adulto = _RX_ADULTO.search(texto)
    if adulto:
        # Rótulo depois da faixa ("150.000 A 450.000/MM EM ADULTOS 140.000 A 500.000/MM EM CRIANCAS"): a faixa do
        # adulto é a que vem antes do "em adultos"; depois dele vem a de crianças (plaquetas, AMSPEC, 10/12/2026).
        colada = re.search(rf"({_NUM_REF}{_UNIDADE_REF}\s*(?:A|ATE|-)\s*{_NUM_REF})[^\d]{{0,12}}?\b(?:EM|PARA|P/)\s*$",
                           texto[:adulto.start()])
        if colada:
            faixa = _faixa_recortada(p, colada.group(1), sexo, True)
            if faixa is not None:
                return faixa
        texto = texto[adulto.end():]
    faixa = _faixa_recortada(p, texto, sexo, adulto is not None)
    if faixa is not None:
        return faixa
    # Tabela por idade sem a palavra "adulto": "0 a 2 anos ... 2 a 19 anos ...
    # Superior a 19 anos: Com jejum: Inferior a 190". Fica longe do valor, por isso
    # a busca vai mais adiante; e só roda quando a leitura acima não achou nada.
    etaria = _RX_IDADE_ADULTA.search(depois[:600])
    if not etaria:
        return None
    texto = depois[etaria.end():etaria.end() + 170]
    # Com e sem jejum lado a lado: vale a de jejum, como é colhido o kit do ASO.
    jejum = _RX_COM_JEJUM.search(texto)
    if jejum:
        sem = _RX_SEM_JEJUM.search(texto, jejum.end())
        texto = texto[jejum.end():sem.start() if sem else len(texto)]
    return _faixa_recortada(p, texto, sexo, True)


_RX_FAIXA_ETARIA_NO_SEXO = re.compile(r"\b\d{1,2} A \d{1,2} ANOS")
_RX_ADULTO_NO_SEXO = re.compile(r"(?:>=?|ACIMA DE|SUPERIOR A|MAIOR(?:ES)? (?:DE|QUE)|A PARTIR DE) ?(?:1[89]|2[01]) ANOS|ADULTOS?")


# "12 ANOS - 19 ANOS", "13 A 19 ANOS" e "13 ANOS 19 ANOS" (o OCR perdeu o traço).
_RX_IDADE_JOVEM = re.compile(r"\b\d{1,2}\s*(?:ANOS?\W{0,4}(?:(?:-|A|ATE)\W{0,4})?|(?:-|A|ATE)\W{0,4})1?\d\s*ANOS?\b")
# Encosta no rótulo de sexo; ou no do outro sexo, com a faixa dele no meio ("... FEMININO 8 A 21 U/L MASCULINO").
# "5 A 10 ANOS 3 A 22 U/L MULHERES 7 A 50 U/L HOMENS 11 A 50 U/L": a idade tem a faixa dela, e o sexo é do adulto.
_RX_SEXO_DE_FAIXA_JOVEM = re.compile(
    _RX_IDADE_JOVEM.pattern + r"\W*(?:(?:HOMEM|HOMENS|MASCULINO|MULHER|MULHERES|FEMININO)\W*"
    r"\d+(?:[.,]\d+)?\s*(?:A|ATE|-)\s*\d+(?:[.,]\d+)?[^\d]{0,12}?)?\W*$"
)


def _sexo_de_faixa_jovem(antes: str) -> bool:
    """O rótulo de sexo é de uma faixa etária de criança ou adolescente: "12 ANOS - 19 ANOS FEMININO 12 A 24 U/L
    MASCULINO 13 A 32 U/L 19 ANOS E ACIMA ..." (15/12/2026). A do adulto vem depois; com o sexo conhecido, o leitor dava
    13–32 a adulto. `antes`: até 60 letras antes do rótulo."""
    return bool(_RX_SEXO_DE_FAIXA_JOVEM.search(antes))


def _faixa_recortada(p: Parametro, texto: str, sexo: Optional[str], adulto: bool) -> Optional[FaixaLaudo]:
    homem, mulher = _RX_HOMEM.search(texto), _RX_MULHER.search(texto)
    if homem or mulher:
        # "PLAQUETAS 205.000 150.000 A 450.000 /MM3 VPM 10,0 FL MASCULINO 7,4 A 11,4": a faixa deste parâmetro vem antes
        # do rótulo de sexo, e entre os dois há outro número (o rótulo é do parâmetro seguinte). Pente fino, 01/12.
        rotulo = min(x.start() for x in (homem, mulher) if x)
        pre = texto[:rotulo]
        primeira = min((m for m in (rx.search(pre) for rx in (_RX_INTERVALO, _RX_TETO)) if m), key=lambda c: c.start(), default=None)
        entre = pre[primeira.end():] if primeira is not None else ""
        # Só sem tabela por idade, e com um número de OUTRA unidade entre a faixa e o rótulo ("11,9 FL").
        unidades = [u for u in re.findall(r"\d(?:[.,]\d+)?\s*([A-Z%][A-Z/%]*)", entre)]
        # v35 passo 2: contagem (plaquetas, leucócitos) não tem faixa por sexo; o rótulo logo depois é do VPM
        # ("150.000 A 450.000 /MM3 MASCULINO VPM 9,5 FL 7,4 A 11,4").
        if (primeira is not None and not _RX_NAO_ADULTO.search(pre)
                and (p.milhar or any(not re.fullmatch(p.unidade_rx or r"(?!)", u) for u in unidades))):
            antes = _faixa_recortada(p, pre, None, adulto)
            if antes is not None:
                return antes
        # Divisão por sexo de uma faixa etária de criança ou adolescente ("12 ANOS - 19 ANOS FEMININO 12 A 24 U/L
        # MASCULINO 13 A 32 U/L 19 ANOS E ACIMA ..."): não é a do adulto, que vem depois (15/12/2026).
        if _sexo_de_faixa_jovem(texto[max(0, rotulo - 60):rotulo]):
            return None
        proprio, outro = (homem, mulher) if sexo == "M" else (mulher, homem) if sexo == "F" else (None, None)
        if not proprio:
            return None
        fim = outro.start() if outro and outro.start() > proprio.start() else len(texto)
        texto = texto[proprio.end():fim]
        # Faixas por idade dentro do sexo ("MASCULINO 15 a 16 anos 0,65-1,04 / 17 a 19 anos 0,69-1,10 / > 19 anos
        # 0,70-1,30"): vale a de adulto. Sem faixa de adulto, None. Antes pegava a primeira (15–16 anos) e marcava
        # creatinina de adulto como acima (lista do Breno, 23/11).
        # A faixa colada no rótulo do sexo já é a de adulto ("HOMEM 61 A 232 U/L CRIANCA ATE 15 ANOS < 488 U/L DE 15 A 17
        # ANOS < 366 U/L"): as idades depois dela são das crianças (23/12/2026).
        colada_no_sexo = p.unidade_rx and re.match(rf"\W*{_NUM_REF}\s*(?:A|ATE|-)?\s*{_NUM_REF}\s*(?:{p.unidade_rx})\W*CRIANCAS?\b", texto)
        if _RX_FAIXA_ETARIA_NO_SEXO.search(texto) and not colada_no_sexo:
            adulta = _RX_ADULTO_NO_SEXO.search(texto)
            if not adulta:
                return None
            texto = texto[adulta.end():]
    # Meta por risco cardiovascular ("< 130 Baixo, < 100 Intermediário"): o alvo
    # depende do paciente, não há um normal do laboratório.
    if p.teto_da_tabela and _RX_TABELA_DE_RISCO.search(texto):
        return None
    classe = _RX_OUTRA_CLASSE.search(texto)
    if classe:
        texto = texto[:classe.start()]
    if p.piso:
        return _piso(p, texto, adulto)
    if p.teto_da_tabela:
        return _teto_da_tabela(p, texto, adulto)

    rxs = (_RX_INTERVALO, _RX_TETO, _RX_PAR)
    if p.faixa_entre_outras:
        candidatos = sorted((m for rx in rxs for m in rx.finditer(texto)), key=lambda c: c.start())
    else:
        # Só a primeira faixa do texto: se não for deste parâmetro, desiste.
        primeiras = [m for m in (rx.search(texto) for rx in rxs) if m]
        candidatos = [min(primeiras, key=lambda c: c.start())] if primeiras else []
    for m in candidatos:
        faixa = _faixa_do_candidato(p, texto, m, adulto)
        if faixa is not None:
            return faixa
    return None


def _piso(p: Parametro, texto: str, adulto: bool) -> Optional[FaixaLaudo]:
    """
    HDL: o laudo diz onde começa o baixo ("Baixo: menor que 40", "Desejável: maior
    que 40"). Vale o primeiro limite no lugar do mínimo deste parâmetro; "maior ou
    igual a 60" é a classe de cima e fica fora pelo `ref_min`.
    """
    for m in _RX_PISO.finditer(texto):
        if not adulto and _RX_NAO_ADULTO.search(texto[:m.start()]):
            return None
        minimo = _numero(m.group(2))
        if p.ref_min and p.ref_min[0] <= minimo <= p.ref_min[1]:
            return FaixaLaudo(minimo, None)
    # Faixa em intervalo ("HOMEM 33 A 55 MG/DL"): o começo é o piso; o fim não é alteração no HDL (pente fino, 01/12).
    m = _RX_INTERVALO.match(re.sub(rf"^\W*(?:{p.unidade_rx})?[ :.\-]*", "", texto))
    if m:
        minimo = _numero(m.group(1))
        if p.ref_min and p.ref_min[0] <= minimo <= p.ref_min[1]:
            return FaixaLaudo(minimo, None)
    return None


def _teto_da_tabela(p: Parametro, texto: str, adulto: bool) -> Optional[FaixaLaudo]:
    """
    LDL: tabela por classe ("Ótimo: menor que 100 / Desejável: de 100 a 129 /
    Limítrofe: ..."). `_RX_OUTRA_CLASSE` já cortou do limítrofe em diante; o maior
    teto que sobrou é o fim do que o laboratório considera bom. A tabela por risco
    cardiovascular ("Baixo risco: < 130 / Alto risco: < 70") depende do paciente e
    é cortada antes de achar número.
    """
    melhor: Optional[FaixaLaudo] = None
    for rx in (_RX_INTERVALO, _RX_TETO):
        for m in rx.finditer(texto):
            if not adulto and _RX_NAO_ADULTO.search(texto[:m.start()]):
                return None
            if m.re is _RX_TETO:
                exclusivo = m.group(3) is not None
                faixa = FaixaLaudo(None, _numero(m.group(4) if exclusivo else m.group(2)), exclusivo)
            else:
                faixa = FaixaLaudo(None, _numero(m.group(2)))
            if _no_lugar_certo(p, None, faixa.maximo) and (melhor is None or faixa.maximo > melhor.maximo):
                melhor = faixa
    return melhor


def _faixa_do_candidato(p: Parametro, texto: str, m: re.Match, adulto: bool) -> Optional[FaixaLaudo]:
    if not adulto and _RX_NAO_ADULTO.search(texto[:m.start()]):
        return None
    if m.re is _RX_TETO:
        exclusivo = m.group(3) is not None
        maximo = _numero(m.group(4) if exclusivo else m.group(2))
        return FaixaLaudo(None, maximo, exclusivo) if _no_lugar_certo(p, None, maximo) else None
    faixa = _intervalo(p, m)
    if faixa is None:
        return None
    # "13,0 A 17,5 12,0 A 16,0": duas colunas sem rótulo, uma de cada sexo.
    resto = texto[m.end():m.end() + 25]
    for rx in (_RX_INTERVALO, _RX_PAR):
        vizinho = rx.search(resto)
        if vizinho and (segunda := _intervalo(p, vizinho)) and segunda != faixa:
            return None
    return faixa


_RX_ZERO_LIDO_COMO_O = re.compile(r"(?<![A-Z0-9.,/])O(?=\s+(?:A|ATE)\s+\d)")


# Rótulo que abre a faixa do normal: "Normal: inferior a 5,7 %", "Não diabéticos 4 a 6 %", "Valor de referência
# Homens 0,90 a 1,3 ... Resultado 1,0 ... Mulheres", "Desejável: < 190". Pente fino do Breno (01/12): 6.225 valores com a
# faixa impressa que a leitura junto do valor não pegava (tabela longe do valor, faixa antes do resultado).
_RX_ROTULO_NORMAL = re.compile(
    r"\b(?:NORMAL|NAO DIABETICOS?|DESEJAVEL|OTIMO|RECOMENDADO|IDEAL|VALOR(?:ES)? (?:DE )?REFERENCIA(?:L|IS)?|INTERVALO DE REFERENCIA|"
    # "Com Jejum: < 190,0 mg/dL / Sem Jejum: < 190,0 mg/dL" entre o nome e o "RESULTADO" (lipídios; 15/12/2026).
    r"COM JEJUM|"
    r"VALOR(?:ES)? NORMA(?:L|IS)|V\.?R\.?|HOMENS?|MULHER(?:ES)?|MASCULINO|FEMININO)\b"
)
# Tabela com as classes no cabeçalho e os números na linha de baixo:
# "EXAME MG/DL NORMAL PRE-DIABETES DIABETES --- GLICOSE EM JEJUM < 100 100 A 125 > OU 126".
_RX_CABECALHO_CLASSES = re.compile(r"\bNORMAL\W+PRE.?DIABET\w*\W+DIABET\w*")


def _faixa_rotulada(p: Parametro, norm: str, nome_fim: int, valor_ini: int, valor_fim: int,
                    fim: int, sexo: Optional[str]) -> Optional[FaixaLaudo]:
    """Faixa pelo rótulo do normal, do nome do parâmetro até o próximo parâmetro (sem o próprio valor)."""
    trecho = norm[nome_fim:valor_ini] + " RESULTADO " + norm[valor_fim:fim]
    trecho = _RX_ZERO_LIDO_COMO_O.sub("0", trecho)
    cab = _RX_CABECALHO_CLASSES.search(trecho)
    if cab:
        resto = re.sub(r"[-=_]{3,}", " ", trecho[cab.end():cab.end() + 200])
        for m in sorted((m for rx in (_RX_TETO, _RX_INTERVALO) for m in rx.finditer(resto)), key=lambda c: c.start()):
            faixa = _faixa_do_candidato(p, resto, m, True)
            if faixa is not None:
                return faixa
            break
    for r in _RX_ROTULO_NORMAL.finditer(trecho):
        rot = r.group()
        sexo_rot = bool(_RX_HOMEM.fullmatch(rot) or _RX_MULHER.fullmatch(rot))
        # Rótulo DEPOIS da faixa ("65,0 A 99,0 MG/DL NORMAL 100,0 A 125,0 ALTERADO", "MENOR QUE 100 MG/DL DESEJAVEL
        # 100 A 129 LIMITROFE"): a faixa que vem depois é da classe seguinte. Triglicerídeos, 53 documentos, 01/12.
        antes = re.search(
            r"(?:\d\s*(?:A|ATE|-)\s*|(?:MENOR|MAIOR|INFERIOR|SUPERIOR|ABAIXO|ACIMA)\s*(?:QUE|A|DE)?\s*|[<>]=?\s*)"
            r"\d+(?:[.,]\d+)?\s*(?:%|MG\s?/\s?D[L1]|G\s?/\s?DL|U\s?/\s?L|/\s?MM3?|/\s?UL)?\s*$",
            trecho[max(0, r.start() - 40):r.start()])
        # ... a não ser que essa faixa de antes tenha o seu próprio rótulo na frente ("RISCO AUMENTADO 5,7 A 6,4% NORMAL
        # INFERIOR A 5,7%"): aí os rótulos vêm antes das faixas e este vale.
        if not sexo_rot and antes:
            ini_antes = max(0, r.start() - 40) + antes.start()
            if not re.search(r"\b(?:RISCO|PRE.?DIABET\w*|DIABET\w*|LIMITROFE|ALTERAD[OA]|ELEVADO|ALTO|TOLERAVEL|INTOLERANCIA)\b",
                             trecho[max(0, ini_antes - 45):ini_antes]):
                continue
        # Tabela por idade antes do rótulo ("02 A 19 ANOS ... DESEJAVEL"): a faixa por idade é de _faixa_por_idade.
        if not sexo_rot and _RX_NAO_ADULTO.search(trecho[:r.start()]):
            continue
        # O rótulo de sexo só vale com o sexo conhecido e quando é o do paciente.
        if _RX_HOMEM.fullmatch(rot) or _RX_MULHER.fullmatch(rot):
            if sexo is None or (sexo == "M") != bool(_RX_HOMEM.fullmatch(rot)):
                continue
            if _sexo_de_faixa_jovem(trecho[max(0, r.start() - 60):r.start()]):
                continue
            sub = rot + " " + trecho[r.end():r.end() + 200]
        else:
            sub = trecho[r.end():r.end() + 120]
        # Sem "adulto" presumido: faixa de criança ou por idade antes do número derruba a leitura.
        faixa = _faixa_recortada(p, sub, sexo, False)
        if faixa is not None:
            return faixa
    return None


def _faixa_pela_unidade(p: Parametro, texto: str) -> Optional[FaixaLaudo]:
    """
    Hemograma em colunas: valores primeiro, faixas depois, na mesma ordem ("HEMOGLOBINA 15,6 G/DL 47,8 % 40,0 A 50,0 %
    13,0 A 17,0 G/DL"). Vale a ÚNICA faixa com a unidade deste parâmetro que cabe no lugar dele; com rótulo de sexo,
    duas faixas possíveis ou uma faixa irmã sem unidade colada, None. Pente fino do Breno, 01/12.
    """
    # Tabela por idade ou por classe (desejável/limítrofe) não é a "coluna das faixas" do hemograma: fica de fora.
    if (not p.unidade_rx or p.milhar or _RX_HOMEM.search(texto) or _RX_MULHER.search(texto)
            or _RX_NAO_ADULTO.search(texto) or re.search(r"\b(?:DESEJAVEL|OTIMO|LIMITROFE|ALTERAD[OA])\b", texto)):
        return None
    achadas = set()
    for m in re.finditer(rf"(?<![A-Z\d.,/]){_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}\s*(?:{p.unidade_rx})", texto):
        faixa = _intervalo(p, m)
        if faixa is None:
            continue
        # "PRE-DIABETES 100 A 125 MG/DL", "LIMITROFE 150 A 199": é outra classe da tabela, não o normal. Desiste em vez
        # de pular: pular deixava a de pré-diabetes como a única (glicemia 100–125, 10 documentos, 01/12).
        if _RX_OUTRA_CLASSE.search(texto[max(0, m.start() - 40):m.start()]):
            return None
        if _RX_NAO_ADULTO.search(texto[max(0, m.start() - 30):m.start()]):
            return None
        vizinho = _RX_INTERVALO.search(texto[m.end():m.end() + 25])
        if vizinho and _intervalo(p, vizinho):
            return None
        achadas.add(faixa)
    return achadas.pop() if len(achadas) == 1 else None


_RX_FAIXA_ETARIA = re.compile(
    r"(?:(?P<de>\d{1,3})\s*(?:ANOS\s*)?A\s*(?P<ate>\d{1,3})\s*ANOS|(?:SUPERIOR A|ACIMA DE|MAIOR(?:ES)? (?:DE|QUE)|>\s?=?)\s*(?P<acima>\d{1,3})\s*ANOS"
    # "HOMENS ATE 60 ANOS INFERIOR A 2,50 NG/ML ACIMA DE 60 ANOS INFERIOR A 4,00" (PSA, 15/12/2026).
    r"|(?:\bATE|\bABAIXO DE|\bMENOR(?:ES)? (?:DE|QUE)|<\s?=?)\s*(?P<teto_idade>\d{1,3})\s*ANOS"
    r"|(?P<desde>\d{1,3})\s*ANOS OU MAIS|(?P<adultos>\bADULTOS?\b))\s*[:\-]?\s*(?:(?:COM|EM) JEJUM\s*:?\s*)?"
)


def _faixa_por_idade(p: Parametro, texto: str, sexo: Optional[str], idade: Optional[float]) -> Optional[FaixaLaudo]:
    """Tabela por faixa etária ("18 A 60 ANOS 13 A 43 MG/DL 61 A 90 ANOS 17 A 49"): vale a da idade do paciente,
    com a faixa logo depois do rótulo da idade. Com rótulo de sexo, só dentro do bloco do sexo do paciente."""
    if idade is None or idade < 18:
        return None
    # "ADULTO FEM. INFERIOR OU IGUAL A 32 U/L MAS. INFERIOR OU IGUAL 40 U/L": a faixa de adulto vem depois das faixas por
    # idade, já separada por sexo (pente fino do Breno, 01/12).
    adulto = re.search(r"\bADULTOS?\b(?=\W{0,3}(?:FEM|FERN|MAS|HOM|MUL))", texto)
    if adulto:
        return _faixa_recortada(p, texto[adulto.end():adulto.end() + 160], sexo, True)
    tabela = _faixa_tabela_sexo_idade(p, texto, sexo, idade)
    if tabela is not None:
        return tabela
    homem, mulher = _RX_HOMEM.search(texto), _RX_MULHER.search(texto)
    if homem or mulher:
        proprio, outro = (homem, mulher) if sexo == "M" else (mulher, homem) if sexo == "F" else (None, None)
        if not proprio:
            return None
        fim = outro.start() if outro and outro.start() > proprio.start() else len(texto)
        texto = texto[proprio.end():fim]
    for m in _RX_FAIXA_ETARIA.finditer(texto):
        if not _idade_na_linha(m, idade, texto):
            continue
        return _faixa_da_celula(p, texto[m.end():])
    return None


def _idade_na_linha(m: re.Match, idade: float, texto: str) -> bool:
    """A linha de `_RX_FAIXA_ETARIA` em `texto` vale para a idade do paciente."""
    if m.group("adultos"):
        # "150.000 A 450.000/MM EM ADULTOS 140.000 A ...": rótulo da faixa de trás (plaquetas, AMSPEC, 10/12/2026).
        return not re.search(rf"{_NUM_REF}{_UNIDADE_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}[^\d]{{0,12}}?\b(?:EM|PARA|P/)\s*$",
                             texto[:m.start()])
    if m.group("de"):
        return int(m.group("de")) <= idade <= int(m.group("ate"))
    if m.group("teto_idade"):
        return idade <= int(m.group("teto_idade"))
    return idade > int(m.group("acima")) if m.group("acima") else idade >= int(m.group("desde"))


def _faixa_da_celula(p: Parametro, texto: str) -> Optional[FaixaLaudo]:
    """A faixa no começo de `texto`: "13 A 43 MG/DL" ou um teto ("< 45 U/L", "ATE 40")."""
    r = re.match(rf"{_NUM_REF}{_UNIDADE_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}(?![\d])", texto)
    if r:
        return _intervalo(p, r)
    t = _RX_TETO.match(texto)
    if t:
        exclusivo = t.group(3) is not None
        maximo = _numero(t.group(4) if exclusivo else t.group(2))
        return FaixaLaudo(None, maximo, exclusivo) if _no_lugar_certo(p, None, maximo) else None
    return None


def _faixa_tabela_sexo_idade(p: Parametro, texto: str, sexo: Optional[str], idade: float) -> Optional[FaixaLaudo]:
    """Tabela com uma coluna por sexo e uma linha por idade, o cabeçalho "HOMENS MULHERES" no alto (Centrolab, TGO e
    TGP; 18/12/2026): "HOMENS MULHERES 1 A 30 DIAS 20 A 54 U/L 21 A 54 U/L ... ADULTOS < 45 U/L < 34 U/L". O recorte
    por rótulo de sexo de `_faixa_por_idade` ficava com o nada entre "HOMENS" e "MULHERES". Vale a coluna do sexo na
    linha da idade, com as duas células cabendo no parâmetro."""
    cab = _RX_CABECALHO_SEXO.search(texto)
    if cab is None or sexo not in ("M", "F"):
        return None
    # "DULTOS": o OCR comeu o "A" da linha de adulto (Centrolab).
    resto = re.sub(r"(?<![A-Z])DULTOS?\b", "ADULTOS", texto[cab.end():])
    celula = (rf"(?:{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}|(?:<\s?=?|INFERIOR A|MENOR QUE|ATE)\s*{_NUM_REF})"
              rf"(?![\d.,]?\d)(?:\s*(?:{p.unidade_rx}))?")
    for m in _RX_FAIXA_ETARIA.finditer(resto):
        if not _idade_na_linha(m, idade, resto):
            continue
        linha = re.match(rf"\W*(?P<c1>{celula})\W*(?P<c2>{celula})", resto[m.end():])
        if not linha:
            return None
        primeira = (sexo == "M") == bool(cab.group("hm"))
        propria, outra = (linha.group("c1"), linha.group("c2")) if primeira else (linha.group("c2"), linha.group("c1"))
        faixa = _faixa_da_celula(p, propria)
        return faixa if faixa is not None and _faixa_da_celula(p, outra) is not None else None
    return None


# v35: HbA1c com a tabela de risco/diagnóstico ("NORMAL MENORQUE 5,7% PRE-DIABETES 5,7% A 6,4%", "RISCO ... ALVO % < 5,7"):
# o normal impresso é "< 5,7 %" (111 linhas do pente sem faixa, 02/12). Só quando nada mais foi lido.
_RX_HBA1C_NORMAL = re.compile(r"(?:<|MENOR\s?QUE|MENOR DE|INFERIOR A)\s*5[,.]7\b"  # o "baixo risco" / normal
                              r"|PRE-?\s?DIABET\w*\W{0,3}(?:DE\s*)?5[,.]7\s*%?\s*(?:A|-|ATE)\s*6[,.]4")  # normal = abaixo do pré-diabetes


# v35 passo 2: a linha de adulto de uma tabela por idade, quando escrita sem o formato que _faixa_por_idade entende:
#   "... INFERIOR A 150 MG/DL PARA ADULTOS MAIORES QUE 20 ANOS" (rótulo depois da faixa),
#   "2A - 19A COM JEJUM <170 ... 19A COM JEJUM <190" (o ">" do adulto perdido),
#   "FEMININO / 17A11M29D ATE 32 U/L MASCULINO / 17A11M29D ATE 40 U/L" (idade em anos-meses-dias).
_RX_TETO_PARA_ADULTO = re.compile(r"(?:<|INFERIOR A|MENOR QUE)\s*(\d+(?:[.,]\d+)?)\s*\S{0,6}\s*(?:PARA\s*)?ADULTOS?\b")
_RX_19A = re.compile(r"(?<!-\s)(?<!-)\b(?:1[89]|20)A\s+COM JEJUM\s*(?:<|INFERIOR A|MENOR QUE)\s*(\d+(?:[.,]\d+)?)")
_RX_AMD_SEXO = re.compile(r"(FEMININO|MASCULINO)\W{0,4}>?\s*1[7-9]A\d{1,2}M\d{1,2}D\W{0,3}(?:ATE|A1A|ALE)\s*(\d+(?:[.,]\d+)?)")
_RX_AMD = re.compile(r">\s*1[7-9]A\d{1,2}M\d{1,2}D\W{0,3}(?:ATE|A1A|ALE)\s*(\d+(?:[.,]\d+)?)")
# Tabela de bilirrubinas com direta e total por faixa etária: "CRIANCAS, ADOLESCENTES E ADULTOS BILIRRUBINA DIRETA ATE 0,4
# MG/DL BILIRRUBINA TOTAL ATE 1,2 MG/DL" (staging, 11/12/2026).
_RX_BILIRRUBINA_TOTAL_ADULTO = re.compile(
    r"\bADULTOS?\b(?:(?!BILIRRUBINA TOTAL|RECEM).){0,80}?BILIRRUBINA TOTAL\W{0,4}(?:ATE|<|INFERIOR A|MENOR QUE)\s*(\d+(?:[.,]\d+)?)")


def _faixa_linha_adulto(p: Parametro, texto: str, sexo: Optional[str]) -> Optional[FaixaLaudo]:
    cands = []
    for rx in (_RX_TETO_PARA_ADULTO, _RX_19A, _RX_AMD) + ((_RX_BILIRRUBINA_TOTAL_ADULTO,) if p.chave == "bilirrubina" else ()):
        m = rx.search(texto)
        if m:
            cands.append(_numero(m.group(1)))
    for m in _RX_AMD_SEXO.finditer(texto):
        if sexo and m.group(1)[0] == sexo:
            cands.append(_numero(m.group(2)))
    for teto in cands:
        if _no_lugar_certo(p, None, teto):
            return FaixaLaudo(None, teto)
    return None


# A tabela da SBD: a referência diagnóstica e, depois dela, a meta de quem já trata diabetes, por idade.
_RX_HBA1C_META = re.compile(r"\bMETAS?\b|\bIDOSOS?\b|\bCONTROLE (?:ADEQUADO|GLICEMICO)\b")


# "HB A1C 5,6 % VIDE ABAIXO": a referência fica depois do cabeçalho da página seguinte (DNA, Salvador, 22/12/2026).
_RX_HBA1C_VIDE = re.compile(r"\bVIDE (?:ABAIXO|NOTA|OBS\w*|INTERPRETACAO|TABELA)\b")
_JANELA_HBA1C_VIDE = 2500


def _faixa_hba1c(depois: str) -> Optional[FaixaLaudo]:
    """O corte de 5,7% perto do valor ou, quando o laudo manda ver adiante, na página seguinte: aí só ao lado de
    "diabetes", para não pegar a faixa de outro exame."""
    if _RX_HBA1C_NORMAL.search(depois[:300]):
        return FaixaLaudo(None, 5.7, True)
    if _RX_HBA1C_VIDE.search(depois[:60]):
        for m in _RX_HBA1C_NORMAL.finditer(depois):
            if "DIABET" in depois[max(0, m.start() - 80):m.end() + 80]:
                return FaixaLaudo(None, 5.7, True)
    return None


def _faixa_do_laudo(p: Parametro, depois: str, sexo: Optional[str]) -> Optional[FaixaLaudo]:
    """
    A faixa do laudo. O milhar com espaço só entra quando a leitura normal não achou
    nada: assim ele não muda faixa que já era lida ("150 450" sem conector é um par,
    e juntar viraria 150.450).
    """
    if p.chave == "hba1c":
        # O "ADULTOS MENOR QUE 7,0%" da meta terapêutica vencia o "NORMAL MENOR QUE 5,7%" impresso antes dela: 46 de 308
        # laudos desde 03/12, com 5,7% a 6,7% saindo normal (22/12/2026).
        depois = _RX_HBA1C_META.split(depois, maxsplit=1)[0]
    # O OCR lê o zero do começo da faixa como a letra O: "o a 240 /mm³".
    depois = _RX_ZERO_LIDO_COMO_O.sub("0", depois)
    # v35: "8700 MM 3 4.000 A 12.000": o "3" solto virava o par "3 4.000" e a faixa era descartada (mesmo comprimento).
    depois = re.sub(r"\bMM 3(?![\d.,])", "MM3 ", depois)
    faixa = _faixa_no_texto(p, depois, sexo)
    if faixa is None and p.milhar:
        corrigido = _RX_MILHAR_COM_ESPACO.sub(r"\1.\2", depois[:170])
        if corrigido != depois[:170]:
            faixa = _faixa_no_texto(p, corrigido, sexo)
    return faixa


# Cabeçalho de colunas "Adultos | Crianças" do hemograma (Sabin, 15/12/2026): "ADULTOS CRIANCAS PLAQUETAS 193 X 103/MM3
# 130 A 450 X 103/MM3 140 A 500 X 103/MM3" e "ADULTOS CRIANCAS MENORES DE 8 ANOS ... LEUCOCITOS 6.230 100 3.600 A 11.000
# 100 4.000 A 14.000". Dois intervalos sem rótulo, e a leitura de sempre desiste. O último cabeçalho antes do nome tem de
# pôr o adulto primeiro, e os dois intervalos têm de caber neste parâmetro: aí o primeiro é o do adulto.
_RX_COLUNAS_ADULTO_CRIANCA = re.compile(r"\bADULTOS?\W+CRIANCAS?\b")
_RX_COLUNA_NAO_ADULTO = re.compile(r"\b(?:CRIANCAS?|RECEM|NEONAT|LACTENTES?)\b")
_RX_INTERVALO_COLUNA = re.compile(rf"{_NUM_REF}\s*(?:A|ATE)\s*{_NUM_REF}(?![\d.,])")


def _faixa_coluna_adulto(p: Parametro, antes: str, depois: str) -> Optional[FaixaLaudo]:
    cabecalho = list(_RX_COLUNAS_ADULTO_CRIANCA.finditer(antes))
    if not cabecalho or _RX_COLUNA_NAO_ADULTO.search(antes, cabecalho[-1].end()):
        return None
    faixas = [_intervalo(p, _Grupos.de(i.group(1), i.group(2))) for i in _RX_INTERVALO_COLUNA.finditer(depois[:120])]
    if len(faixas) < 2 or faixas[0] is None or faixas[1] is None:
        return None
    return faixas[0]


def _valor_unidade_antes(p: Parametro, jan: str) -> Optional[tuple[float, str, int, int]]:
    if p.milhar:
        return None
    m = re.match(rf"\W*(?:EM\s+)?(?:{p.unidade_rx})\W*{_NUMERO}", jan)
    # "HEMOGLOBINA G/DL 36,0 A 54,0": a faixa de outra linha, não o resultado.
    if not m or re.match(r"\s*(?:A|ATE|-)\s*\d", jan[m.end():]):
        return None
    valor = _numero(m.group(1))
    return (valor, m.group(1), m.start(1), m.end(1)) if p.plausivel[0] <= valor <= p.plausivel[1] else None


# "ILOMEM" é o HOMEM do OCR, e entre os dois rótulos pode vir lixo sem número ("ILOMEM لم، MULHER", AMSPEC, 10/12/2026).
_HOMEM_CAB = r"(?:HOMEM|HOMENS|ILOMEM|MASCULINO)"
_MULHER_CAB = r"(?:MULHER|MULHERES|FEMININO)"
_RX_CABECALHO_SEXO = re.compile(rf"\b(?:(?P<hm>{_HOMEM_CAB}\b[^\d]{{1,15}}?\b{_MULHER_CAB})"
                                rf"|(?P<mh>{_MULHER_CAB}\b[^\d]{{1,15}}?\b{_HOMEM_CAB}))\b")


def _faixa_colunas_sexo(p: Parametro, antes: str, depois: str, sexo: Optional[str], entre: str = "") -> Optional[FaixaLaudo]:
    """Duas faixas sem rótulo com o cabeçalho da tabela dizendo a ordem dos sexos: logo depois do valor, com o
    cabeçalho antes do nome ("HOMEM MULHER ... HEMOGLOBINA 13,9 G/DL 13,0 A 17,0 12,0 A 15,0"), ou entre o nome e o
    valor, com as faixas depois do cabeçalho ("GAMA GT MULHERES HOMENS 5-39 U/L 7-58 U/L ... RESULTADO 44 U/L"; 09/12)."""
    if sexo is None:
        return None
    par = rf"{_NUM_REF}(?:\s*(?:A|ATE|-)\s*|\s+){_NUM_REF}"
    # A unidade pode vir composta ("MILHOES/MM3") ou só o "MM" que sobra do OCR entre as duas faixas (10/12/2026).
    un = rf"(?:(?:(?:{p.unidade_rx})(?:\s*/\s*(?:MM\s?3|MM|UL|L)\b)?|MM3?\b)\W*)"
    dois = rf"{par}\W*{un}?{par}(?![\d])"
    cab = None
    for cab in _RX_CABECALHO_SEXO.finditer(entre):
        pass
    if cab is not None:
        m = re.search(rf"(?<![\d.,]){dois}", entre[cab.end():cab.end() + 80])
    else:
        for cab in _RX_CABECALHO_SEXO.finditer(antes):
            pass
        if cab is None:
            return None
        m = re.match(rf"\W*{un}?{dois}", depois)
    if not m:
        return None
    primeiro = (sexo == "M") == bool(cab.group("hm"))
    a, b = (m.group(1), m.group(2)) if primeiro else (m.group(3), m.group(4))
    faixa = _intervalo(p, _Grupos.de(a, b))
    outra = _intervalo(p, _Grupos.de(*((m.group(3), m.group(4)) if primeiro else (m.group(1), m.group(2)))))
    return faixa if faixa is not None and outra is not None else None


# Colunas além das dos sexos no cabeçalho do eritrograma ("HOMENS MULHERES CRIANCAS ACIMA DE 70 ANOS", Sabin).
_RX_COLUNA_EXTRA = re.compile(r"\b(?:CRIANCAS?|ACIMA DE \d+ ANOS|IDOSOS?|RECEM NASCIDOS?)\b")


def _faixa_colunas_embaralhadas(p: Parametro, antes: str, depois: str, sexo: str) -> Optional[FaixaLaudo]:
    """A linha da tabela embaralhada pelo OCR (Sabin, 15/12/2026): as outras colunas antes do rótulo e só a primeira
    depois do valor, "HOMENS MULHERES CRIANCAS ACIMA DE 70 ANOS ... 12,0 A 15,8 10,5 A 14,0 11,5 A 15,1 HEMOGLOBINA
    16,8 G/DL 13,0 A 16,5". O leitor dava a faixa de homens a qualquer um. Só quando o cabeçalho diz quantas colunas
    são, uma faixa vem depois do valor e as que faltam estão logo antes do rótulo, todas cabendo no parâmetro, e a
    faixa encostada antes delas (de outra linha) não cabe."""
    cab = None
    for cab in _RX_CABECALHO_SEXO.finditer(antes):
        pass
    if cab is None:
        return None
    colunas = 2 + len(_RX_COLUNA_EXTRA.findall(antes[cab.end():cab.end() + 60]))
    par = rf"{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}"
    un = rf"(?:(?:(?:{p.unidade_rx})(?:\s*/\s*(?:MM\s?3|MM|UL|L)\b)?|MM3?\b)\W*)"
    depois_valor = re.match(rf"\W*{un}?{par}(?![\d.,])(?!\W*{un}?\d)", depois)
    if not depois_valor:
        return None
    pares = list(re.finditer(rf"(?<![\d.,]){par}(?=\W*{un}?(?:{par}|\W*$))", antes[cab.end():]))
    if len(pares) < colunas - 1 or not re.fullmatch(rf"\W*{un}?", antes[cab.end() + pares[-1].end():]):
        return None
    run = pares[-(colunas - 1):]
    faixas = [_intervalo(p, _Grupos.de(depois_valor.group(1), depois_valor.group(2)))]
    faixas += [_intervalo(p, _Grupos.de(f.group(1), f.group(2))) for f in run]
    if any(f is None for f in faixas):
        return None
    if len(pares) >= colunas:
        anterior = pares[-colunas]
        if (_intervalo(p, _Grupos.de(anterior.group(1), anterior.group(2))) is not None
                and re.fullmatch(rf"\W*{un}?", antes[cab.end() + anterior.end():cab.end() + run[0].start()])):
            return None
    homem, mulher = (faixas[0], faixas[1]) if cab.group("hm") else (faixas[1], faixas[0])
    return homem if sexo == "M" else mulher


_RX_ROTULO_REFERENCIA = re.compile(r"\bREFERENCI\w*\W{0,6}")


def _referencia_qualitativa(trecho: str) -> Optional[str]:
    """A resposta logo depois do rótulo de referência ("VALOR DE REFERENCIA: NEGATIVA"), ou None."""
    for r in _RX_ROTULO_REFERENCIA.finditer(trecho):
        m = _QUALITATIVO.match(trecho, r.end())
        if m:
            return _TEXTO_QUALITATIVO[m.group(1).replace("-", " ")]
    return None


def _valor_qualitativo(jan: str, alcance: Optional[int] = None) -> Optional[tuple[str, int, int]]:
    """(como exibir, início e fim do resultado na janela)."""
    # Quando a janela tem "RESULTADO", a resposta vem depois dele; antes pode
    # estar a faixa ("Valor de referência: Não reagente").
    pos = jan.find("RESULTADO")
    m = _QUALITATIVO.search(jan, pos if pos >= 0 else 0)
    if not m and pos > 0:
        # v36: "VDRL NAO REAGENTE NAO REAGENTE ... RESULTADO CONFERIDO E LIBERADO": o "resultado" é o da conferência e a
        # resposta veio colada no nome, antes dele.
        m0 = _QUALITATIVO.search(jan)
        m = m0 if m0 and len(jan[:m0.start()].split()) <= 2 else None
    if not m:
        return None
    if alcance is not None and len(jan[:m.start()].split()) > alcance:
        return None
    titulo = (m.group(2) or "").strip()
    texto = _TEXTO_QUALITATIVO[m.group(1).replace("-", " ")]
    return f"{texto} {titulo}".strip(), m.start(), m.end()


@dataclass
class Leitura:
    chave: str
    nome: str
    unidade: str
    valor: Optional[float]
    valor_texto: str
    # Onde o nome do parâmetro e o valor estão no texto normalizado, para achar
    # o trecho no PDF (`localizar_leitura`). Fim exclusivo.
    nome_em: tuple[int, int] = (0, 0)
    valor_em: tuple[int, int] = (0, 0)
    faixa: Optional[FaixaLaudo] = None
    # Corrigido pelo revisor na Checagem (`corrigir`): o texto que o ProntuAI tinha lido. None = valor do laudo.
    valor_lido: Optional[str] = None
    # Ajustado pelo revisor na Checagem ("normal"): vale no lugar da situação pela faixa; `situacao_lida` guarda a de
    # antes do ajuste ("acima"). None = situação pela faixa do laudo.
    situacao_corrigida: Optional[str] = None
    situacao_lida: Optional[str] = None
    # Resultado em texto: a referência impressa no laudo ("Valor de referência: Negativa"). None = não impressa perto do
    # resultado; a tela mostra o `normal_texto` do parâmetro.
    referencia_texto: Optional[str] = None
    # (homem, mulher): o laudo separa a faixa por sexo e o documento não diz o sexo. A `faixa` cobre as duas
    # (`_faixa_dos_dois_sexos`); a tela mostra as duas e `classificar` dá DEPENDE_SEXO no meio.
    faixas_por_sexo: Optional[tuple[FaixaLaudo, FaixaLaudo]] = None


_SIGLA_PONTUADA = re.compile(r"(?<![A-Z0-9.])(?:[A-Z]\.){2,}[A-Z]?\.?(?![A-Z0-9])")


_RX_SIGLA_BILIRRUBINA = re.compile(r"\bB[DIT]-(?=BILIRRUBINA)")
_RX_IDADE_MAIS = re.compile(r"(?i)\b(1[89]|20)\s+anos\s*\+")
_RX_ANTERIORES = re.compile(r"(?i)resultados?\s+anteriores?")
_RX_RESULTADO_DATADO = re.compile(r"(?i)\bresultado\s*:?\s*[<>]?\s*\d[\d.,]*.{0,25}?\bdata\s*:?\s*\d{1,2}/\d{1,2}/\d{2,4}")


def _texto_normalizado(markdown: str) -> tuple[str, list[tuple[int, int]]]:
    """
    O markdown normalizado numa linha só, como a leitura procura, e onde cada
    linha do markdown começa nele: [(início no texto, índice da linha)].

    Normaliza linha a linha e junta com espaço. Dá o mesmo texto que normalizar
    o markdown inteiro de uma vez — conferido nos 3.000 documentos mais recentes
    da cópia de produção de 23/10/2026, sem nenhuma diferença —, mas sabendo de
    que linha veio cada posição. É o que liga a leitura à caixa da linha no PDF.
    """
    linhas: list[tuple[str, int]] = []
    anteriores_ate = -1
    brutas = (markdown or "").split("\n")
    for indice, linha in enumerate(brutas):
        # "Resultados Anteriores" com "Resultado: 101 mg/dL Data: 19/12/2025" antes do "RESULTADO: 95 mg/dL" atual
        # (vistoria de 09/12/2026): o valor antigo era lido como o do exame (glicemia 101 com atual 95, GGT 75 com
        # atual 139). A linha do resultado anterior sai da leitura; as outras mantêm o índice.
        if _RX_ANTERIORES.search(linha):
            anteriores_ate = indice + 15
            # Só o título, com "Resultado: X Data: ..." logo abaixo: deixá-lo faria o "RESULTADO" atual parecer do
            # histórico. Em outro formato ("Resultados Anteriores:" seguido só dos números) o título fica: é ele que
            # separa o resultado atual, que vem antes, dos antigos.
            if (re.fullmatch(r"[\s#*:]*resultados?\s+anteriores?[\s#*:]*", linha, re.I)
                    and any(_RX_RESULTADO_DATADO.search(x) for x in brutas[indice + 1:indice + 7])):
                continue
        elif indice <= anteriores_ate and _RX_RESULTADO_DATADO.search(linha):
            continue
        # "19 anos +: 10 a 49 U/L": o "+" some na normalização, e sem ele a linha parece de quem tem 19 (23/12/2026).
        linha = _RX_IDADE_MAIS.sub(r"\1 anos ou mais ", linha)
        # Rótulo com pontilhado ("HEMOGLOBINA..... 13,2", "V.C.M...... 94,4"): sem isto o valor não é lido
        # (619 documentos do Unicodoc, laboratório Qualimetra; 23/11).
        trecho = re.sub(r" {2,}", " ", re.sub(r"(?:\s*\.){2,}\s*:?", " ", _DATA.sub(" ", normalizar(_HORA.sub(" ", linha))))).strip()
        # Sigla com ponto entre as letras ("V.C.M.", "R.D.W.", "C.H.C.M."): o Textract escreve assim em alguns
        # laboratórios e o nome não casava (24/11).
        trecho = _SIGLA_PONTUADA.sub(lambda m: m.group(0).replace(".", ""), trecho)
        # "BD-Bilirrubina Total : 0,50 mg/dL": a sigla colada escondia o nome (23/12/2026).
        trecho = _RX_SIGLA_BILIRRUBINA.sub("", trecho)
        if trecho:
            linhas.append((trecho, indice))
    partes: list[str] = []
    inicios: list[tuple[int, int]] = []
    tamanho = 0
    for trecho, indice in _hemograma_rotulo_depois_do_valor(linhas):
        if partes:
            tamanho += 1  # o espaço que junta as linhas
        inicios.append((tamanho, indice))
        partes.append(trecho)
        tamanho += len(trecho)
    return " ".join(partes), inicios


# Hemograma com o rótulo DEPOIS do valor (teste da conduta por empresa, 09/12/2026; 16 documentos sem hemoglobina
# lida em 1.095 com "Hemoglobina:" sozinho na linha):
#   "16.1" / "G/DL" / "13,0 A 17,0" / "12,0 A 15,0" / "HEMOGLOBINA" / "48.2 %" / ... / "HEMATOCRITO"
# O rótulo sem o próprio valor logo depois, com o valor e a unidade dele nas linhas numéricas logo antes, volta para
# antes do valor. Cada linha mantém o índice dela no markdown (a caixa no PDF continua a da linha certa). E o OCR
# parte o decimal ("14, 81 /DL", "4, 81 MILHOES"): junta de novo; "/DL" logo depois de "HEMOGLOBINA" é g/dL.
_ROTULO_HEMOGRAMA = {
    "HEMACIAS": r"MILH|/MM3|X ?10", "ERITROCITOS": r"MILH|/MM3|X ?10", "HEMOGLOBINA": r"G ?/ ?DL",
    "HEMATOCRITO": r"%", "VCM": r"\bFL\b", "HCM": r"\bPG\b", "LEUCOCITOS": r"/ ?MM3",
    # "245" / "X 103/MM3" / "130 A 450 X 103/MM3" / "140 A 500" / "X 103/MM3" / "PLAQUETAS" (Sabin, 15/12/2026).
    # Só com a notação "x 10³/mm³": com "/mm3" solto o rótulo puxava o teto da faixa de outros laboratórios.
    "PLAQUETAS": r"X ?10\S*/ ?MM3",
}
_PLAUSIVEL_ROTULO = {"HEMOGLOBINA": (3, 25), "HEMATOCRITO": (10, 75), "VCM": (50, 150), "HCM": (10, 50),
                     "LEUCOCITOS": (500, 200000), "PLAQUETAS": (5, 2000000)}
_LINHA_NUMERICA = re.compile(r"^[<>]?\s*\d|^(?:G ?/ ?DL|%|FL|PG|MILHOES ?/ ?MM3|/ ?MM3|X ?10\S*/ ?MM3)$")
_FAIXA_NA_LINHA = re.compile(r"\d\s*(?:A|ATE|-)\s*\d")
_DECIMAL_PARTIDO = re.compile(r"^(\d{1,2}), (\d{1,2})(?=\s*(?:G\b|G ?/|/|MILH|%|FL|PG|$))")


def _valor_com_unidade(linhas: list[tuple[str, int]], j: int, rotulo: str) -> bool:
    texto = linhas[j][0]
    # Dois números na linha é faixa, mesmo sem o "a" ("4.000 10.000 /MM3").
    if not re.match(r"^[<>]?\s*\d", texto) or _FAIXA_NA_LINHA.search(texto) or len(re.findall(r"\d[\d.,]*", re.sub(r"MM3|X ?10\S*", " ", texto))) > 1:
        return False
    seguinte = linhas[j + 1][0] if j + 1 < len(linhas) else ""
    unidade = _ROTULO_HEMOGRAMA[rotulo]
    if not (re.search(unidade, texto) or (re.fullmatch(r"[<>]?\s*[\d.,]+", texto) and re.match(unidade, seguinte))):
        return False
    faixa = _PLAUSIVEL_ROTULO.get(rotulo)
    if faixa:
        numero = re.match(r"[<>]?\s*(\d[\d.,]*)", texto).group(1)
        valor = (float(re.sub(r"[.,]", "", numero)) if rotulo in ("LEUCOCITOS", "PLAQUETAS")
                 else float(numero.replace(",", ".")))
        if not faixa[0] <= valor <= faixa[1]:
            return False
    return True


def _hemograma_rotulo_depois_do_valor(linhas: list[tuple[str, int]]) -> list[tuple[str, int]]:
    if not any(t in _ROTULO_HEMOGRAMA for t, _ in linhas):
        return linhas
    linhas = [(_DECIMAL_PARTIDO.sub(r"\1,\2", t), i) for t, i in linhas]
    k = 0
    while k < len(linhas):
        rotulo = linhas[k][0]
        if rotulo not in _ROTULO_HEMOGRAMA:
            k += 1
            continue
        if rotulo == "HEMOGLOBINA" and k + 1 < len(linhas):
            t, i = linhas[k + 1]
            linhas[k + 1] = (re.sub(r"^([\d.,]+)\s*/ ?DL\b", r"\1 G/DL", t), i)
        # O valor logo depois do rótulo (até o próximo texto): é o layout de sempre, não mexe. Número puro logo depois
        # também ("LEUCOCITOS" / "13.050" / "100"), salvo quando a linha seguinte é a unidade de outro parâmetro
        # ("HEMACIAS" / "16.1" / "G/DL": o 16.1 é a hemoglobina, do bloco de baixo).
        if k + 1 < len(linhas) and re.fullmatch(r"[<>]?\s*[\d.,]+", linhas[k + 1][0]):
            seguinte = linhas[k + 2][0] if k + 2 < len(linhas) else ""
            unidade_solta = re.fullmatch(r"G ?/ ?DL|%|FL|PG|MILHOES ?/ ?MM3|/ ?MM3", seguinte)
            if not unidade_solta or re.match(_ROTULO_HEMOGRAMA[rotulo], seguinte):
                k += 1
                continue
        depois = k + 1
        while depois < len(linhas) and _LINHA_NUMERICA.match(linhas[depois][0]):
            if _valor_com_unidade(linhas, depois, rotulo):
                break
            depois += 1
        else:
            depois = None
        if depois is not None and depois < len(linhas) and _LINHA_NUMERICA.match(linhas[depois][0]):
            k += 1
            continue
        # Linhas numéricas logo antes do rótulo: a mais próxima com o valor e a unidade dele recebe o rótulo na frente.
        j = k - 1
        alvo = None
        while j >= 0 and _LINHA_NUMERICA.match(linhas[j][0]):
            if _valor_com_unidade(linhas, j, rotulo):
                alvo = j
                break
            j -= 1
        if alvo is not None:
            linhas.insert(alvo, linhas.pop(k))
        k += 1
    return linhas


_DIFERENCIAL = {f"{n}{s}" for n in ("bastonetes", "segmentados", "neutrofilos", "eosinofilos", "basofilos", "linfocitos",
                                     "monocitos") for s in ("", "_abs")}


# "Resultado" do bloco do laboratório (não "Resultados anteriores" nem "resultado da audiometria").
_RX_RESULTADO = re.compile(r"\bRESULTADO\b(?!\s+(?:ANTERIOR|DA|DO|DE|FINAL|EM)\b)[\s.:]*")
_JANELA_RESULTADO = 700
# Histórico ao lado do resultado ("RESULTADOS ANTERIORES 148 MG/DL 72 MG/DL"): o triglicerídeo saía com o valor
# de meses antes (unicodoc-8972163, 01/12).
_RX_HISTORICO = re.compile(r"\bRESULTADOS? ANTERIOR(?:ES)?\b|\bHISTORICO\b")
# v34: creatinina do exame toxicológico (urina, controle de diluição: "NEGATIVO CREATININA 13,5 MG/DL [...] DETECCAO DE
# DROGAS", faixa "50,0 A 300,0 MG/DL"): ia para a creatinina do sangue (10 documentos com valor > 5 na tabela v33).
_RX_CONTEXTO_TOXICOLOGICO = re.compile(
    r"\bDROGAS\b|TOXICOLOG|\bCOCAINA\b|ANFETAMIN|CANABINO|\bMACONHA\b|BENZOILECGONINA|\bNG\s?/\s?ML\b|ADULTERA")


def _sem_historico(jan: str) -> str:
    h = _RX_HISTORICO.search(jan)
    return jan[:h.start()] if h else jan


# Nome partido pela coluna do resultado: "TRANSAMINASE 18 U/L INFERIOR OU IGUAL 40 U/L OXALACETICA - TGO" (laboratório
# de Duque de Caxias, pente fino do Breno, 01/12). Troca os dois pedaços de lugar, com o mesmo tamanho de texto.
# Laudo que dá o título "Bilirrubinas" e lista "Direta / Indireta / Total" sem repetir o nome: "BILIRRUBINAS AMOSTRA
# SORO ... RESULTADO DIRETA.. 0,10 MG/DL INDIRETA 0,20 MG/DL TOTAL... 0,30 MG/DL VALORES DE REFERENCIA". O nome
# "Bilirrubina total" só aparece na referência ("1 dia: até 5,1"). O rótulo "Total" vale como o nome, só antes da
# referência do bloco (staging, 11/12/2026).
_RX_BILIRRUBINAS_TOTAL = re.compile(
    r"(?<![A-Z0-9])BILIRRUBINAS(?![A-Z0-9])(?:(?!REFERENCIA|BILIRRUBINA)[^#]){0,250}?(?<![A-Z0-9])(TOTAL\W{0,6})(?=\d)")


class _NomeNoBloco:
    """O rótulo "Total" do bloco no lugar do nome do parâmetro: mesma interface usada do `re.Match` em `_ler`."""

    def __init__(self, m: re.Match):
        self._a, self._b = m.span(1)

    def start(self) -> int:
        return self._a

    def end(self) -> int:
        return self._b

    def span(self) -> tuple[int, int]:
        return self._a, self._b


def _nomes_no_texto(chave: str, norm: str) -> list:
    achados = list(_RX_NOME[chave].finditer(norm))
    if chave == "bilirrubina":
        achados += [_NomeNoBloco(m) for m in _RX_BILIRRUBINAS_TOTAL.finditer(norm)]
        achados.sort(key=lambda m: m.start())
    return achados


_RX_TRANSAMINASE_PARTIDA = re.compile(r"\bTRANSAMINASE (\d[^A-Z]{0,12}U\s?/\s?L\b.{0,45}?) (OXALACETICA|PIRUVICA)\b")


# "CONTAGEM DE 196.000/L 150.000 A 450.000 /L PLAQUETAS": o mesmo laboratório parte o nome das plaquetas em volta do
# resultado (pente fino do Breno, 01/12). Mesmo tamanho de texto.
_RX_PLAQUETAS_PARTIDA = re.compile(r"\bCONTAGEM DE ((?:0 )?\d{1,3}(?:\.\d{3})+\s*/\s*[A-Z]{0,2}\b.{0,40}?) PLAQUETAS\b")


def _faixa_dos_dois_sexos(homem: FaixaLaudo, mulher: FaixaLaudo) -> FaixaLaudo:
    """A faixa que cobre as duas do laudo, para quando o documento não diz o sexo: fora dela o valor é alterado para
    qualquer sexo. Dentro dela e fora da faixa de um dos sexos, `classificar` dá DEPENDE_SEXO. É a faixa que a conduta
    recebe (`ref_min`/`ref_max`): o que depende do sexo não entra como alteração (15/12/2026)."""
    minimo = None if homem.minimo is None or mulher.minimo is None else min(homem.minimo, mulher.minimo)
    if homem.maximo is None or mulher.maximo is None:
        return FaixaLaudo(minimo, None, False)
    teto = max((homem, mulher), key=lambda f: (f.maximo, not f.teto_exclusivo))
    return FaixaLaudo(minimo, teto.maximo, teto.teto_exclusivo)


def _ler(markdown: str, sexo_paciente: Optional[str] = None, idade_paciente: Optional[float] = None,
         data_documento: Optional[str] = None, linhas: Optional[list] = None,
         correcoes: Optional[dict[str, Any]] = None,
         ) -> tuple[dict[str, Leitura], str, list[tuple[int, int]]]:
    # A idade escolhe a faixa nas tabelas por idade (_faixa_por_sexo_e_idade, _faixa_por_idade). Sem ela, a do próprio
    # documento: nascimento contra a data do documento (ou hoje), senão a idade impressa.
    if idade_paciente is None:
        idade_paciente = _paciente.idade(markdown or "", data_documento or date.today().isoformat())[0]
    leituras, norm, inicios = _ler_texto(markdown, sexo_paciente, idade_paciente, linhas)
    if sexo_paciente not in ("M", "F") and not _sexo_do_documento(norm):
        # O documento não diz o sexo (ASO da BR MED, ficha e Sabin sem o campo, 15/12/2026) e o laudo separa a faixa
        # por sexo ("Mulheres: até 32 U/L / Homens: até 40 U/L"): a faixa ficava "não identificada" em TGO, TGP, GGT,
        # creatinina e no eritrograma. Lê de novo como homem e como mulher e fica com as duas.
        como_homem = _ler_texto(markdown, "M", idade_paciente, linhas)[0]
        como_mulher = _ler_texto(markdown, "F", idade_paciente, linhas)[0]
        for chave, lida in leituras.items():
            h, m = como_homem.get(chave), como_mulher.get(chave)
            if (h is None or m is None or h.faixa is None or m.faixa is None
                    or (h.valor_em, m.valor_em) != (lida.valor_em, lida.valor_em)):
                continue
            if h.faixa == m.faixa:
                if lida.faixa is None:
                    leituras[chave] = replace(lida, faixa=h.faixa)
            elif lida.faixa is None or lida.faixa in (h.faixa, m.faixa):
                # Também quando a leitura sem sexo pegou a faixa de um deles (a primeira coluna, por exemplo).
                leituras[chave] = replace(lida, faixa=_faixa_dos_dois_sexos(h.faixa, m.faixa),
                                          faixas_por_sexo=(h.faixa, m.faixa))
    return corrigir(leituras, correcoes), norm, inicios


# Tabela de referência do lipidograma longe dos valores (Sabin: na página do "Colesterol não HDL", ~2.000 letras depois
# do colesterol total; 15/12/2026): "VALORES REFERENCIAIS OU ALVOS TERAPEUTICOS PARA ADULTOS > 20 ANOS PARAMETRO EM JEJUM
# (12 H) SEM JEJUM ... COLESTEROL TOTAL < 190 MG/DL < 190 MG/DL TRIGLICERIDES < 150 MG/DL < 175 MG/DL HDL-C > 40 MG/DL".
# LDL e não HDL ficam de fora: lá é meta por risco cardiovascular, não há um normal (ver `_teto_da_tabela`).
_RX_TABELA_LIPIDES = re.compile(r"\bVALORES (?:DE )?REFERENCI\w*(?: OU ALVOS TERAPEUTICOS)? PARA ADULTOS\b")
_RX_TABELA_LIPIDES_FIM = re.compile(r"\bCRIANCAS\b|\bADOLESCENTES\b")
# Cada linha com as duas colunas (em jejum, sem jejum). O OCR põe o rótulo antes dos números ou depois deles ("< 190
# MG/DL < 190 MG/DL COLESTEROL TOTAL < 150 MG/DL ..."); lido do jeito errado, o colesterol pegava o 150 do
# triglicerídeo.
_ROTULO_LIPIDES = {"colesterol": r"\bCOLESTEROL TOTAL\b", "triglic": r"\bTRIGLICERID\w*", "hdl": r"\bHDL(?:-?C)?\b"}
_SINAL_LIPIDES = {"colesterol": "<", "triglic": "<", "hdl": ">"}
_PAR_LIPIDES = r"{s}\s*{n}\s*MG\s?/\s?DL\s*{s}\s*{n}\s*MG\s?/\s?DL"
_RX_LINHA_LIPIDES = {
    k: (re.compile(rf"{rot}\W{{0,4}}" + _PAR_LIPIDES.format(s=_SINAL_LIPIDES[k], n=_NUM_REF)),
        re.compile(_PAR_LIPIDES.format(s=_SINAL_LIPIDES[k], n=_NUM_REF) + rf"\W{{0,4}}{rot}"))
    for k, rot in _ROTULO_LIPIDES.items()
}
_RX_ROTULO_LIPIDES = re.compile("|".join(_ROTULO_LIPIDES.values()))
_RX_LIMITE_LIPIDES = re.compile(rf"[<>]\s*{_NUM_REF}\s*MG\s?/\s?DL")  # não o "> 20 ANOS" do cabeçalho
_DISTANCIA_TABELA_LIPIDES = 4000


def _faixa_tabela_lipides(p: Parametro, norm: str, depois_de: int) -> Optional[FaixaLaudo]:
    """A faixa de adulto em jejum na tabela de referência do lipidograma que vem depois do valor, ou None."""
    cab = _RX_TABELA_LIPIDES.search(norm, depois_de, depois_de + _DISTANCIA_TABELA_LIPIDES)
    if not cab:
        return None
    fim = _RX_TABELA_LIPIDES_FIM.search(norm, cab.end(), cab.end() + 900)
    tabela = norm[cab.end():fim.start() if fim else cab.end() + 900]
    # A primeira coluna tem de ser a de jejum ("EM JEJUM (12 H) SEM JEJUM"), como é colhido o kit do ASO.
    em, sem = re.search(r"(?<!SEM )\bEM JEJUM\b", tabela[:120]), re.search(r"\bSEM JEJUM\b", tabela[:120])
    if sem and (not em or sem.start() < em.start()):
        return None
    rotulo, numero = _RX_ROTULO_LIPIDES.search(tabela), _RX_LIMITE_LIPIDES.search(tabela)
    if not rotulo or not numero:
        return None
    rotulo_antes, rotulo_depois = _RX_LINHA_LIPIDES[p.chave]
    m = (rotulo_antes if rotulo.start() < numero.start() else rotulo_depois).search(tabela)
    if not m:
        return None
    limite = _numero(m.group(1))
    if p.piso:
        return FaixaLaudo(limite, None) if p.ref_min and p.ref_min[0] <= limite <= p.ref_min[1] else None
    return FaixaLaudo(None, limite, True) if _no_lugar_certo(p, None, limite) else None


_RX_HORA = re.compile(r"\b\d{1,2} \d{2}(?: \d{2})? (?:BRT|BRST|HRS?|H)\b")


def _faixa_no_cabecalho(p: Parametro, norm: str, inicio: int) -> Optional[FaixaLaudo]:
    """A referência impressa à direita do nome, um pouco acima dele, que o OCR entrega antes do nome, logo depois do
    cabeçalho da tabela: "RESULTADO INTERVALO DE REFERENCIA 7 A 52 U/L TRANSAMINASE PIRUVICA - TGP 21 U/L" (DASA,
    21/12/2026: TGP e GGT ficavam sem a faixa ou com a do horário da assinatura). Só com o cabeçalho colado e a unidade
    do exame: a faixa solta antes do nome costuma ser a do exame anterior ("GLICOSE 90 MG/DL VALOR DE REFERENCIA 70 A
    99 MG/DL UREIA 30")."""
    antes = norm[max(0, inicio - 90):inicio]
    m = re.search(rf"\bRESULTADOS?\W+(?:INTERVALO|VALOR(?:ES)?) DE REFERENCIA\W+{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}"
                  rf"\s*(?:{p.unidade_rx})(?P<meio>[^\d]{{0,45}})$", antes) if p.unidade_rx else None
    # Entre a faixa e o nome achado, só outro nome do mesmo exame ("7 A 52 U/L TRANSAMINASE PIRUVICA - TGP").
    if not m or (m.group("meio").strip(" -:/()") and not _RX_NOME[p.chave].search(m.group("meio"))):
        return None
    return _intervalo(p, _Grupos.de(m.group(1), m.group(2)))


# ---------------------------------------------------------------------------
# Faixa impressa fora do lugar de sempre (bateria de 30 documentos, 23/12/2026)
# ---------------------------------------------------------------------------
# Dos 63 valores sem referência, mais da metade tinha a faixa no laudo, e quatro alterações ficavam escondidas (TGP 56
# contra 10 a 49, HDL 35, colesterol 199, linfócitos 3.404). Só rodam quando todas as leituras acima não acharam nada,
# e cada uma exige o desenho inteiro da linha, não só um número por perto.
_PAR_SOLTO = rf"{_NUM_REF}(?:\s*(?:A|ATE|-[\s-]*)\s*|\s+){_NUM_REF}(?![\d])"
_CELULA_SINAL = (rf"(?:(?:INFERIOR|SUPERIOR) A|(?:MENOR|MAIOR) QUE|ABAIXO DE|ACIMA DE|ATE|[<>]\s?=?)\s*{_NUM_REF}"
                 rf"|{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}")
_RX_ROTULO_SEXO_FIM = re.compile(r"\b(?:(MASCULINO|HOMEM|HOMENS)|FEMININO|MULHER|MULHERES)\W*$")


def _unidade_solta(p: Parametro) -> str:
    return rf"(?:(?:{p.unidade_rx})\W*)"


def _celula_de_adulto(p: Parametro, texto: str) -> Optional[FaixaLaudo]:
    return _piso(p, texto, True) if p.piso else _faixa_da_celula(p, texto)


def _faixa_adulto_antes(p: Parametro, antes: str, depois: str) -> Optional[FaixaLaudo]:
    """Referência em duas linhas com o nome e o resultado no meio, na altura entre as duas: "ADULTOS ACIMA DE 20 ANOS
    INFERIOR A 190 MG/DL COLESTEROL TOTAL 199 MG/DL CRIANCAS E ADOLESCENTES. INFERIOR A 170". A linha das crianças logo
    depois do valor é o que prova que a dos adultos, logo antes do nome, é deste exame."""
    un = _unidade_solta(p)
    if not re.match(rf"\W*{un}?CRIANCAS?\b", depois):
        return None
    m = re.search(rf"\bADULTOS?\b(?:\s+(?:ACIMA|MAIORES) DE \d+ ANOS)?\W*(?:COM (?:OU SEM )?JEJUM\W*)?(?P<celula>{_CELULA_SINAL})"
                  rf"\s*{un}?(?:SEM JEJUM\W*(?:{_CELULA_SINAL})\s*{un}?)?$", antes[-150:])
    return _celula_de_adulto(p, m.group("celula")) if m else None


def _valor_e_faixa_antes(p: Parametro, antes: str, depois: str) -> Optional[tuple[float, str, int, int, FaixaLaudo]]:
    """O resultado e a faixa do adulto na linha de cima do nome: "1,11 MG/DL ADULTO 0,60 A 1,30 MG/DL CREATININA CRIANCA
    0 A 1 SEMANA ...". (valor, como exibir, distâncias do começo e do fim do número até o nome, faixa.)"""
    if not re.match(r"\W*CRIANCAS?\b", depois):
        return None
    un = _unidade_solta(p)
    m = re.search(rf"{_NUMERO}\s*{un}ADULTOS?\W*(?P<celula>{_CELULA_SINAL})\s*{un}?$", antes)
    if not m or _referencia_antes(antes, m.start(1)):
        return None
    valor, faixa = _numero(m.group(1)), _celula_de_adulto(p, m.group("celula"))
    if faixa is None or not p.plausivel[0] <= valor <= p.plausivel[1]:
        return None
    return valor, m.group(1), len(antes) - m.start(1), len(antes) - m.end(1), faixa


def _faixa_entre_nome_e_resultado(p: Parametro, antes: str, entre: str) -> Optional[FaixaLaudo]:
    """A tabela da referência entre o nome e o "RESULTADO": a linha dos adultos encostada nele ("UREIA ... 1 A 13 ANOS 8 A
    36 METODO AUTOMATIZADO ADULTOS 15 A 45 RESULTADO 36") ou a única faixa, com o cabeçalho encostado no nome ("VALORES DE
    REFERENCIA RETICULOCITOS 0,2% A 2,0% MATERIAL ... RESULTADO 0,8")."""
    un = _unidade_solta(p)
    m = re.search(rf"\bADULTOS?\W*(?P<celula>{_CELULA_SINAL})\s*{un}?RESULTADO\W*$", entre)
    if m:
        return _celula_de_adulto(p, m.group("celula"))
    if p.piso or not re.search(r"\bRESULTADO\W*$", entre) or not re.search(r"\bREFERENCIA\W*$", antes) \
            or _RX_NAO_ADULTO.search(entre) or _RX_HOMEM.search(entre) or _RX_MULHER.search(entre):
        return None
    m = re.match(rf"\W*{_NUM_REF}\s*{un}?A\s*{_NUM_REF}\s*(?:{p.unidade_rx})", entre)
    return _intervalo(p, _Grupos.de(m.group(1), m.group(2))) if m else None


def _faixa_sexo_em_volta_do_resultado(p: Parametro, entre: str, depois: str, sexo: Optional[str]) -> Optional[FaixaLaudo]:
    """O resultado na altura entre as duas linhas do sexo: "TGP HOMEM. INFERIOR A 45 U/L RESULTADO 27 U/L MULHER INFERIOR A
    34 U/L"."""
    un = _unidade_solta(p)
    homem = re.match(rf"\W*(?:HOMEM|HOMENS|MASCULINO)\W*(?P<celula>{_CELULA_SINAL})\s*{un}?RESULTADO\W*$", entre)
    mulher = re.match(rf"\W*{un}?(?:MULHER|MULHERES|FEMININO)\W*(?P<celula>{_CELULA_SINAL})\s*{un}", depois)
    if not homem or not mulher or sexo not in ("M", "F"):
        return None
    return _celula_de_adulto(p, (homem if sexo == "M" else mulher).group("celula"))


def _faixa_na_linha_de_baixo(p: Parametro, norm: str, nome_fim: int, valor_ini: int, valor_fim: int,
                             nomes_em: list[tuple[int, int]], sexo: Optional[str]) -> Optional[FaixaLaudo]:
    """Hemograma com a coluna da referência meia linha abaixo: a faixa sai depois do nome seguinte e antes do valor dele
    ("LINFOCITOS 37 % 3.404 /MM3 20.0 40.0 LINFOCITOS ATIPICOS 900 - 2.900 0 %", "HEMOGLOBINA 14,10 G/DL HEMATOCRITO 13,0 A
    17,0 12,0 A 15,0 43,80 %"). No laudo que imprime nome, faixa e valor nessa ordem, a faixa depois do próprio nome cabe
    neste exame, e aí a de baixo é do outro."""
    if p.chave not in _HEMOGRAMA:
        return None
    un = _unidade_solta(p)
    propria = re.search(_PAR_SOLTO, norm[nome_fim:valor_ini])
    if propria and _intervalo(p, _Grupos.de(propria.group(1), propria.group(2))):
        return None
    seguinte = next((s for s in nomes_em if s[0] >= valor_fim), None)
    if seguinte is None or not re.fullmatch(rf"\W*{un}?(?:{_PAR_SOLTO}\W*%?\W*)?", norm[valor_fim:seguinte[0]]):
        return None
    m = re.match(rf"\W*(?:A?TIPICOS\W*)?{_PAR_SOLTO}(?:\W+{_PAR_SOLTO})?\W+[\dO]+(?:[.,]\d+)?\s*(?:%|G\s?/\s?DL|FL\b|PG\b)",
                 norm[seguinte[1]:seguinte[1] + 70])
    if not m:
        return None
    primeira = _intervalo(p, _Grupos.de(m.group(1), m.group(2)))
    if m.group(3) is None:
        return primeira
    segunda = _intervalo(p, _Grupos.de(m.group(3), m.group(4)))
    cab = None
    for cab in _RX_CABECALHO_SEXO.finditer(norm, max(0, nome_fim - 800), nome_fim):
        pass
    if primeira is None or segunda is None or cab is None or sexo is None:
        return None
    return primeira if (sexo == "M") == bool(cab.group("hm")) else segunda


def _faixa_da_contagem_depois_do_percentual(p: Parametro, depois: str) -> Optional[FaixaLaudo]:
    """"0 /MM3 0 2% 0 200/MM3": as duas faixas sem o hífen, a do percentual e a da contagem com a unidade colada."""
    if not p.chave.endswith("_abs"):
        return None
    m = re.match(rf"\W*{_unidade_solta(p)}?{_NUM_REF}\s+{_NUM_REF}\s*%\W*{_NUM_REF}\s+{_NUM_REF}\s*(?:{p.unidade_rx})", depois)
    if m:
        return _intervalo(p, _Grupos.de(m.group(3), m.group(4)))
    # "[0 - 2%] [0 - 200/MM3]" lido "0 2% 200/MM3": o basófilo sempre parte do zero, então só o teto basta. Nos outros o
    # número solto não prova nada (no mesmo laudo o monócito "0 - 800" saiu "300").
    if p.chave != "basofilos_abs":
        return None
    m = re.match(rf"\W*{_unidade_solta(p)}?0\s*-?\s*[1-3]\s*%\W*{_NUM_REF}\s*(?:{p.unidade_rx})", depois)
    return _intervalo(p, _Grupos.de("0", m.group(1))) if m else None


def _faixa_zero_a_zero(p: Parametro, valor: float, depois: str) -> Optional[FaixaLaudo]:
    """"BASTONETES 0,0 % 0 /MM3 0,0 % - 0,0 CELS/MM3": o esperado é nenhum, e o resultado é nenhum."""
    if p.chave not in ("bastonetes", "bastonetes_abs") or valor != 0:
        return None
    zero = r"0(?:[.,]0+)?(?![\d.,])"
    # Entre o percentual e a faixa vem a contagem dele, que também tem de ser zero.
    return FaixaLaudo(0.0, 0.0) if re.match(rf"\s*%?\W*(?:(?:{zero}\s*/?\s?)?MM\s?3\W*)?{zero}\s*%?\s*(?:-|A)\s*{zero}", depois) else None


def _faixa_sexo_antes_do_nome(p: Parametro, antes: str, depois: str, sexo: Optional[str]) -> Optional[FaixaLaudo]:
    """O rótulo do primeiro sexo na linha de cima do nome: "MASCULINO VPM 10,2 FL 7,4 A 11,4 FL FEMININO 7,9 A 10,8 FL"."""
    rotulo = _RX_ROTULO_SEXO_FIM.search(antes)
    if not rotulo or sexo not in ("M", "F"):
        return None
    outro = r"(?:FEMININO|MULHER|MULHERES)" if rotulo.group(1) else r"(?:MASCULINO|HOMEM|HOMENS)"
    par = rf"{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}"
    m = re.match(rf"\W*{_unidade_solta(p)}?{par}\W*{_unidade_solta(p)}?{outro}\W*{par}", depois)
    if not m:
        return None
    faixas = [_intervalo(p, _Grupos.de(m.group(i), m.group(i + 1))) for i in (1, 3)]
    if None in faixas:
        return None
    return faixas[0] if (sexo == "M") == bool(rotulo.group(1)) else faixas[1]


def _faixa_adulto_depois_dos_menores(p: Parametro, trecho: str) -> Optional[FaixaLaudo]:
    """A linha dos adultos sozinha no fim das tabelas de menores de cada sexo: "MASCULINO 1 A 30 DIAS ... FEMININO ... 16 A
    18 ANOS 47 A 119 U/L ADULTOS 30 A 120 U/L" (fosfatase alcalina)."""
    if len(re.findall(r"\bADULTOS?\b", trecho)) != 1:
        return None
    # "DE 13 A 18 ANOS DE 0,42 A 5,23 MICROUI/ML ADULTOS DE 0,35 A 4,94 MICROUI/ML GESTANTES ..." (TSH do Hermes Pardini).
    m = re.search(rf"\b1[5-9]\s*ANOS\W*(?:DE\s+)?{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}\s*{_unidade_solta(p)}?ADULTOS?\W*(?:DE\s+)?"
                  rf"{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}\s*(?:{p.unidade_rx})", trecho)
    return _intervalo(p, _Grupos.de(m.group(3), m.group(4))) if m else None


def _faixa_com_sinal_perdido(p: Parametro, depois: str) -> Optional[FaixaLaudo]:
    """"REFERENCIA 150 DESEJAVEL 150 200 LIMITROFE": o OCR comeu o "<", e o limítrofe começar onde o desejável acaba prova
    que o número é o teto."""
    if p.chave not in ("colesterol", "triglic"):
        return None
    m = re.match(rf"\W*{_unidade_solta(p)}?(?:VALOR(?:ES)? DE )?REFERENCIA\W*{_NUM_REF}\W*{_unidade_solta(p)}?DESEJAVEL\W*"
                 rf"{_NUM_REF}(?:\s*(?:A|-)\s*|\s+){_NUM_REF}\W*{_unidade_solta(p)}?LIMITROFE", depois)
    if not m or not 0 <= _numero(m.group(2)) - _numero(m.group(1)) <= 1:
        return None
    teto = _numero(m.group(1))
    return FaixaLaudo(None, teto, True) if _no_lugar_certo(p, None, teto) else None


def _faixa_idade_abreviada(p: Parametro, depois: str, idade: Optional[float]) -> Optional[FaixaLaudo]:
    """"1,59 UI/ML 16A 61A 0,40 4,30 UI/ML": a linha "16a - 61a: 0,40 - 4,30" logo depois do resultado."""
    m = re.match(rf"\W*{_unidade_solta(p)}?(\d{{1,2}})A\W+(\d{{2,3}})A\W+{_PAR_SOLTO}\s*(?:{p.unidade_rx})", depois)
    if not m or idade is None or not int(m.group(1)) <= idade <= int(m.group(2)):
        return None
    return _intervalo(p, _Grupos.de(m.group(3), m.group(4)))


# "VALORES REFERENCIAIS DESEJAVEIS COLESTEROL TOTAL COM OU SEM JEJUM INFERIOR A 190 MG/DL COLESTEROL HDL ... TRIGLICERIDES
# COM JEJUM INFERIOR A 150MG/DL ... PARA CRIANCAS E ADOLESCENTES": a tabela depois de todos os resultados do lipidograma.
_RX_LISTA_LIPIDES = re.compile(r"\bVALORES (?:DE )?REFERENCI\w*(?: DESEJAVEIS)?(?: PARA ADULTOS(?: ACIMA DE \d+ ANOS)?)?\W*"
                               r"(?=COLESTEROL TOTAL\W*(?:COM\b|INFERIOR|MENOR|<|ATE\b))")


def _faixa_lista_lipides(p: Parametro, norm: str, depois_de: int) -> Optional[FaixaLaudo]:
    cab = _RX_LISTA_LIPIDES.search(norm, depois_de, depois_de + 700)
    if not cab:
        return None
    fim = _RX_TABELA_LIPIDES_FIM.search(norm, cab.end(), cab.end() + 700)
    tabela = norm[cab.end():fim.start() if fim else cab.end() + 700]
    m = re.search(rf"(?:{_ROTULO_LIPIDES[p.chave]})\W*(?:COM (?:OU SEM )?JEJUM\W*)?(?P<celula>{_CELULA_SINAL})", tabela)
    if m is None:
        # "... PARA CRIANCAS E ADOLESCENTES ... TRIGLICERIDES ADULTOS MAIORES DE 20 ANOS MENOR QUE 150 MG/DL".
        m = re.compile(rf"(?:{_ROTULO_LIPIDES[p.chave]})\W*ADULTOS?(?: (?:MAIORES|ACIMA) DE \d+ ANOS)?\W*(?P<celula>{_CELULA_SINAL})"
                       ).search(norm, cab.end(), cab.end() + 900)
    return _celula_de_adulto(p, m.group("celula")) if m else None


def _ler_texto(markdown: str, sexo_paciente: Optional[str], idade_paciente: Optional[float],
               linhas: Optional[list]) -> tuple[dict[str, Leitura], str, list[tuple[int, int]]]:
    norm, inicios = _texto_normalizado(markdown)
    # v34: "4,50 A 5,5010 6/L" -> "4,50 A 5,50 106/L" (expoente grudado também na faixa), mesmo comprimento.
    norm = _RX_EXPOENTE_GRUDADO_ESPACO.sub(r"\1 10", norm)
    # v35 passo 2: "HB SA1C - FORMA ESTAVEL5,2 %": o valor colado no nome (mesmo comprimento).
    norm = re.sub(r"(FORMA ESTAVE)L(?=\d)", r"\1 ", norm)
    norm = _RX_TRANSAMINASE_PARTIDA.sub(lambda m: f"TRANSAMINASE {m.group(2)} {m.group(1)}", norm)
    # O "0" solto antes do número é o ícone do laudo lido pelo OCR: vira espaço (mesmo tamanho).
    norm = _RX_PLAQUETAS_PARTIDA.sub(lambda m: "CONTAGEM DE PLAQUETAS " + re.sub(r"^0 ", "  ", m.group(1)), norm)
    # Horário da assinatura eletrônica ("ASSINADO ... (18/12/2026 - 12:43 BRT)" vira "12 43 BRT"): não é número do
    # laudo. Lido como faixa "12 a 43", dava ao TGP uma referência que o laudo não tem (DASA, 21/12/2026).
    norm = _RX_HORA.sub(lambda m: " " * len(m.group()), norm)
    # O número do conselho não é resultado: "HEMOGRAMA COMPLETO COM PLAQUETAS 21/12/2026 ... CRM-PA 22.785" dava
    # 22.785 plaquetas a um ASO sem hemograma nenhum (22/12/2026). Vira espaço, com o mesmo comprimento.
    norm = _RX_NUMERO_CONSELHO.sub(lambda m: m.group(1) + " " * len(m.group(2)), norm)
    # "RESULTADO 4, 4 MCG/L": o OCR separou o decimal, e o cromo de 4,4 saía 4 (22/12/2026). Mesmo comprimento.
    norm = _RX_DECIMAL_SEPARADO.sub(r"\1 \2,\3", norm)
    # O conector da faixa lido torto: "32,0 AL 36,0%" e "150.000 . 400.000" (23/12/2026). Mesmo comprimento.
    norm = re.sub(r"(?<=\d )AL(?= \d)", "A ", norm)
    norm = re.sub(r"(?<=\d{3}\.000 )\.(?= \d{3}\.000\b)", "-", norm)
    # "26,0 - - 34,0" é uma faixa; em "0 7 - - 0 A 735" os traços separam duas.
    norm = re.sub(r"(?<=\d )- -(?= \d)(?! [\d.,]+ (?:A|-) )", "-  ", norm)
    norm = re.sub(r"(?<= \d,\d\d )3(?= \d,\d\d MG/DL)", "A", norm)  # "MASCULINO 0,70 3 1,30 MG/DL"
    nomes_em = [m.span() for m in _RX_FRONTEIRA.finditer(norm)]
    fronteiras = [a for a, _ in nomes_em]

    def em_pilha_de_rotulos(inicio: int) -> bool:
        """Nome logo depois de 2+ outros nomes de exame sem número no meio ("EOSINOFILOS / BASOFILOS / LINFOCITOS /
        MONOCITOS" e só depois os valores, fora de ordem): o OCR separou rótulos e valores em colunas e o número
        que vem depois não é deste exame. Laudo do Unicodoc, 23/11: 628 monócitos = 0% e monócitos absolutos com o
        total de leucócitos. Fora da conta do ProntuAI até ser levado para lá (ver normalidade_correcoes.diff)."""
        seguidos, fim, vistos = 0, inicio, set()
        for a, b in reversed([s for s in nomes_em if s[1] <= inicio]):
            meio = norm[b:fim]
            if len(meio.strip(" :/-#")) > 3 or re.search(r"\d", meio):
                break
            fim = a
            if norm[a:b] in vistos:
                continue
            vistos.add(norm[a:b])
            seguidos += 1
            if seguidos >= 2:
                return True
        return False
    # Sem o sexo impresso no laudo, vale o do cadastro do paciente: "Homens até 40 U/L / Mulheres até 32 U/L" ficava
    # sem faixa (pente fino do Breno, 01/12).
    sexo = _sexo_do_documento(norm) or (sexo_paciente if sexo_paciente in ("M", "F") else None)
    # Que parâmetro de verdade começa em cada fronteira (respeitando `exclui`): vazio = rótulo que não é resultado.
    donos = {f: {k for k in PARAMETROS if _RX_NOME[k].match(norm, f)} for f in fronteiras}
    leituras: dict[str, Leitura] = {}
    for chave, p in PARAMETROS.items():
        if p.linha or p.leitor:
            continue
        anterior_fim: Optional[int] = None
        for m in _nomes_no_texto(chave, norm):
            fim_anterior, anterior_fim = anterior_fim, m.end()
            if p.exclui_antes and norm[max(0, m.start() - 20):m.start()].rstrip().endswith(p.exclui_antes):
                continue
            if chave == "creatinina" and _RX_CONTEXTO_TOXICOLOGICO.search(norm, max(0, m.start() - 250), m.end() + 150):
                continue
            # Só no leucograma diferencial: na série vermelha ("ERITROCITOS HEMOGLOBINA HEMATOCRITO 5,30 15,6 45,7 %")
            # os valores vêm na ordem e a unidade acerta a leitura (conferido em 23/11).
            # Na pilha, só vale o percentual colado no nome ("EOSINOFILOS BASOFILOS LINFOCITOS 26,4 % MONOCITOS 6,1 %").
            if chave in _DIFERENCIAL and em_pilha_de_rotulos(m.start()) and not (
                    not chave.endswith("_abs") and re.match(r"\s*[:\-]?\s*\d+(?:[.,]\d+)?\s*%", norm[m.end():])):
                continue
            ini = m.end()
            proxima = next((f for f in fronteiras if f >= ini), len(norm))
            jan = _sem_historico(norm[ini:min(ini + JANELA, proxima)])
            # Contagem em milhar com outro rótulo colado ("PLAQUETAS VPM 152.000/MM3 13,2"): o número em milhar é
            # inconfundível, então a janela passa por cima do rótulo vizinho sem número (24/11).
            if p.milhar and not re.search(r"\d", jan) and not p.qualitativo:
                jan = norm[ini:ini + JANELA]
            if p.qualitativo:
                achado = _valor_qualitativo(jan, p.alcance)
                if not achado:
                    # v36: "VDRL QUANTITATIVO DATA DA COLETA ... MATERIAL - SANGUE METODO FLOCULACAO RESULTADO AMOSTRA NAO
                    # REAGENTE": a resposta logo depois do "RESULTADO", além dos 160 caracteres da janela.
                    ext = norm[ini:min(ini + _JANELA_RESULTADO, proxima)]
                    for r in _RX_RESULTADO.finditer(ext):
                        a2 = _valor_qualitativo(ext[r.end():r.end() + 60], 3)
                        if a2:
                            achado = (a2[0], a2[1] + r.end(), a2[2] + r.end())
                            break
                if achado:
                    texto, a, b = achado
                    # A referência vem depois do resultado (Sabin: "RESULTADO: NEGATIVA VALOR DE REFERENCIA: NEGATIVA")
                    # ou antes dele ("Valor de referência: Não reagente ... Resultado: Não reagente"); 15/12/2026.
                    limite = next((f for f in fronteiras if f >= ini + b), len(norm))
                    referencia = (_referencia_qualitativa(norm[ini + b:min(limite, ini + b + 120)])
                                  or _referencia_qualitativa(norm[ini:ini + a]))
                    leituras[chave] = Leitura(chave, p.nome, p.unidade, None, texto, m.span(), (ini + a, ini + b),
                                              referencia_texto=referencia)
                    break
                continue
            achado = _valor_com_sinal(p, jan) if p.sinal else None
            achado = achado or _valor_numerico(p, jan)
            if achado and chave == "glicemia":
                achado = _valor_glicemia_embaralhado(p, norm, m.start(), ini, achado)
            if not achado and chave == "glicemia":
                jan = norm[ini:min(ini + 400, proxima)]
                achado = _valor_glicemia_rotulado(p, jan)
            if not achado and not p.milhar:
                # Laboratório que imprime "Valor Referencial / Liberado por: DR... / Material / Método" entre o nome e o
                # "Resultado...": o valor ficava além dos 160 caracteres da janela (unicodoc-8972163, 01/12).
                ext = norm[ini:min(ini + _JANELA_RESULTADO, proxima)]
                # "RESULTADOS ANTERIORES RESULTADO 18 U/L DATA 08/03/2022 ... RESULTADO 36 U/L": o primeiro é o
                # histórico (GGT do mesmo laboratório, 15 documentos; 09/12).
                r = next((x for x in _RX_RESULTADO.finditer(ext)
                          if not re.search(r"ANTERIOR(?:ES)?\W*$", ext[max(0, x.start() - 16):x.start()])), None)
                if r:
                    achado = _valor_numerico(p, _sem_historico(ext[r.end():r.end() + JANELA]))
                    if achado:
                        achado = (achado[0], achado[1], achado[2] + r.end(), achado[3] + r.end())
            if not achado:
                achado = _valor_unidade_antes(p, jan)
            if not achado and chave not in leituras and p.unidade_rx and not p.milhar and (
                    v := _valor_e_faixa_antes(p, norm[max(0, m.start() - 90):m.start()], norm[ini:ini + 20])):
                leituras[chave] = Leitura(chave, p.nome, p.unidade, v[0], v[1], m.span(),
                                          (m.start() - v[2], m.start() - v[3]), v[4])
                break
            if achado and chave in _DIFERENCIAL:
                # Coluna deslocada uma linha ("BASOFILOS 2.232 /MM3 1.500 A 4.000/MM3 LINFOCITOS"): a faixa colada no
                # valor não é a deste parâmetro, então o valor também não é. Basófilo absoluto de 2.232 entrava acima
                # em 34 documentos (unificação, 09/12).
                colada = re.match(rf"\W*(?:(?:{p.unidade_rx})\W*)?{_NUM_REF}\s*(?:A|ATE|-)\s*{_NUM_REF}(?![\d])(?!\s*%)",
                                  norm[ini + achado[3]:ini + achado[3] + 60])
                if colada:
                    a_col, b_col = _numero(colada.group(1)), _numero(colada.group(2))
                    # Só quando o valor cabe nela: o par valor–faixa é de outra linha. A faixa do percentual logo
                    # depois do absoluto ("1.554 /MM3 20 A 45 %") não derruba a leitura.
                    # E acima do maior teto possível do parâmetro: "0 /MM3 0 A 1" (faixa do percentual sem o "%") e
                    # "211 /UL 140 A 330" (faixa própria fora da régua) continuam lidos.
                    if (a_col < b_col and a_col <= achado[0] <= b_col and not _no_lugar_certo(p, a_col, b_col)
                            and p.ref_max and achado[0] > p.ref_max[1]):
                        achado = None
            if achado:
                valor, texto, a, b = achado
                fim_valor = ini + b
                seguinte = next((f for f in fronteiras if f >= fim_valor), len(norm))
                faixa = (_faixa_no_cabecalho(p, norm, m.start())
                         or _faixa_do_laudo(p, norm[fim_valor:seguinte], sexo))
                if faixa is None:
                    # O mesmo analito de novo logo depois do valor não encerra a
                    # faixa: "89 mg/dL  Glicemia em jejum: Normal 70 a 99 mg/dL".
                    # Só quando a leitura normal não achou nada, para não trocar
                    # faixa já lida pela nota que vem depois ("... em adultos").
                    estendida = next(
                        (f for f in fronteiras if f >= fim_valor and not _RX_NOME[chave].match(norm, f)), len(norm)
                    )
                    if estendida != seguinte:
                        faixa = _faixa_do_laudo(p, norm[fim_valor:estendida], sexo)
                # Até o próximo PARÂMETRO de outro nome, no máximo 700 caracteres. "GLICOSE MÉDIA ESTIMADA" e
                # "HEMOGLOBINA GLICADA" (nome da própria HbA1c) não encerram: a faixa da HbA1c vem depois deles.
                outro = next((f for f in fronteiras if f >= fim_valor and donos.get(f) and chave not in donos[f]), len(norm))
                trecho = norm[fim_valor:min(outro, fim_valor + 700)]
                # A linha da tabela com o sexo e a idade do paciente vale mais que a faixa lida acima (que pega o
                # primeiro "adulto" ou "maiores de 18"). "10 A 19 ANOS MASCULINO 15 A 43 / SUPERIOR A 19 ANOS 17 A 48"
                # dava 15–43 a adulto (ureia, 01/12).
                if faixa is not None and sexo in ("M", "F"):
                    faixa = _faixa_colunas_embaralhadas(p, norm[max(0, m.start() - 800):m.start()],
                                                        norm[fim_valor:seguinte], sexo) or faixa
                pela_idade = _faixa_por_sexo_e_idade(p, trecho, sexo, idade_paciente)
                if pela_idade is None:
                    pela_idade = _faixa_por_idade(p, trecho, sexo, idade_paciente)
                if chave == "hba1c" and pela_idade is not None and (faixa is not None or (pela_idade.maximo or 0) >= 6.5):
                    # "META TERAPEUTICA: ADULTOS MENOR QUE 7,0% IDOSO SAUDAVEL MENOR QUE 7,5%" é a meta de quem já trata
                    # diabetes, não a referência: um 5,7% ("NORMAL MENOR QUE 5,7%") saía normal (22/12/2026).
                    pela_idade = None
                if pela_idade is not None:
                    faixa = pela_idade
                if faixa is None:
                    faixa = _faixa_colunas_sexo(p, norm[max(0, m.start() - 800):m.start()], norm[fim_valor:seguinte],
                                                sexo, norm[m.end():ini + a])
                if faixa is None and p.milhar:
                    # Contagem com a faixa do adulto antes do nome, como o OCR juntou ("ADULTOS 3.500 10.000
                    # LEUCOCITOS POR MM3 7.900", AMSPEC, 10/12/2026): só encostada no nome.
                    antes = re.search(rf"\bADULTOS?\W*{_NUM_REF}\s*(?:A|ATE|-)?\s*{_NUM_REF}\W*$",
                                      norm[max(0, m.start() - 60):m.start()])
                    if antes:
                        faixa = _intervalo(p, _Grupos.de(antes.group(1), antes.group(2)))
                if faixa is None and p.milhar:
                    faixa = _faixa_coluna_adulto(p, norm[max(0, m.start() - 160):m.start()], norm[fim_valor:outro])
                if faixa is None and chave == "glicemia":
                    faixa = _faixa_glicemia(p, trecho)
                if faixa is None and chave == "glicemia" and a > 0:
                    faixa = _faixa_glicemia_antes(p, jan[:a])
                if faixa is None:
                    faixa = _faixa_rotulada(p, norm, m.end(), ini + a, fim_valor, min(outro, fim_valor + 700), sexo)
                if faixa is None and fim_anterior is not None and 0 <= m.start() - fim_anterior <= 250 \
                        and not any(donos.get(f) and chave not in donos[f] for f in fronteiras
                                    if fim_anterior <= f < m.start()):
                    # O nome no cabeçalho, a referência e o nome de novo com o valor ("ANTIGENO PROSTATICO ESPECIFICO
                    # TOTAL RESULTADO INTERVALO DE REFERENCIA INFERIOR A 4,00 NG/ML PSA TOTAL 1,34 NG/ML"; 15/12/2026).
                    faixa = _faixa_rotulada(p, norm, fim_anterior, m.start(), m.start(), m.start(), sexo)
                if faixa is None:
                    # No leucograma diferencial, só até o próximo parâmetro: todas as linhas têm /MM3 e %, e a faixa
                    # 400 letras adiante é a do monócito ou a dos segmentados (eosinófilo de 53 com a faixa do monócito,
                    # 90 a 800; unificação, 09/12). Na série vermelha a unidade (G/DL, PG, FL) acha a faixa certa
                    # depois do nome seguinte, na coluna deslocada.
                    faixa = _faixa_pela_unidade(
                        p, norm[fim_valor:min(outro, fim_valor + 400) if chave in _DIFERENCIAL else fim_valor + 400])
                if faixa is None and chave == "hba1c":
                    faixa = _faixa_hba1c(norm[fim_valor:fim_valor + _JANELA_HBA1C_VIDE])
                if faixa is None and not p.teto_da_tabela and not p.piso:
                    faixa = _faixa_linha_adulto(p, trecho, sexo)
                if faixa is None and p.unidade_rx and not p.teto_da_tabela:
                    antes_nome, depois_valor = norm[max(0, m.start() - 160):m.start()], norm[fim_valor:fim_valor + 200]
                    faixa = (_faixa_adulto_antes(p, antes_nome, depois_valor)
                             or _faixa_entre_nome_e_resultado(p, antes_nome, norm[m.end():ini + a])
                             or _faixa_sexo_em_volta_do_resultado(p, norm[m.end():ini + a], depois_valor, sexo)
                             or _faixa_da_contagem_depois_do_percentual(p, depois_valor)
                             or _faixa_zero_a_zero(p, valor, depois_valor)
                             or _faixa_na_linha_de_baixo(p, norm, m.end(), ini + a, fim_valor, nomes_em, sexo)
                             or _faixa_sexo_antes_do_nome(p, antes_nome, depois_valor, sexo)
                             or _faixa_adulto_depois_dos_menores(p, trecho)
                             or _faixa_com_sinal_perdido(p, depois_valor)
                             or _faixa_idade_abreviada(p, depois_valor, idade_paciente))
                leitura = Leitura(chave, p.nome, p.unidade, valor, texto, m.span(), (ini + a, fim_valor), faixa)
                # Fica a primeira ocorrência COM faixa. A primeira com valor pode ser o laudo médico citando o
                # exame ("observa-se creatinina 1,4 mg/dL"), sem faixa, antes do laudo do laboratório.
                if chave not in leituras:
                    leituras[chave] = leitura
                elif leituras[chave].faixa is None and faixa is not None:
                    leituras[chave] = leitura
                if faixa is not None:
                    break
    for chave in _RX_LINHA_LIPIDES:
        lida = leituras.get(chave)
        if lida is not None and lida.valor is not None and lida.faixa is None:
            faixa = (_faixa_tabela_lipides(PARAMETROS[chave], norm, lida.valor_em[1])
                     or _faixa_lista_lipides(PARAMETROS[chave], norm, lida.valor_em[1]))
            if faixa is not None:
                leituras[chave] = replace(lida, faixa=faixa)
    # Dois exames lado a lado ("HDL COLESTEROL 60 MG/DL ... ACIDO URICO 4,5 ... TABELA DE REFERENCIA HDL COLESTEROL"): o
    # da outra coluna encerrava a busca antes da tabela do próprio exame (DASA, 22/12/2026).
    for chave, lida in list(leituras.items()):
        if lida.valor is None or lida.faixa is not None or lida.referencia_texto is not None or PARAMETROS[chave].leitor:
            continue
        depois = lida.valor_em[1]
        t = re.search(rf"\bTABELA DE REFERENCIA\W+(?:D[AEO]\W+)?{_RX_NOME[chave].pattern}", norm[depois:depois + 900])
        if t:
            fim_titulo = depois + t.end()
            fim = next((f for f in fronteiras if f >= fim_titulo and not _RX_NOME[chave].match(norm, f)), len(norm))
            faixa = _faixa_do_laudo(PARAMETROS[chave], norm[fim_titulo:min(fim, fim_titulo + 300)],
                                    sexo_paciente)
            if faixa is not None:
                leituras[chave] = replace(lida, faixa=faixa)
    lida = leituras.get("ldl")
    if lida is not None and lida.faixa is None and lida.referencia_texto is None:
        metas = _metas_ldl_por_risco(norm[lida.valor_em[1]:lida.valor_em[1] + 500])
        if metas:
            leituras["ldl"] = replace(lida, referencia_texto=metas)
        folgada = _meta_ldl_mais_folgada(norm, *lida.nome_em, lida.valor_em[1])
        if folgada is not None and lida.valor is not None and lida.valor >= folgada:
            leituras["ldl"] = replace(lida, faixa=FaixaLaudo(None, folgada, teto_exclusivo=True),
                                      referencia_texto=metas or f"meta do risco baixo: < {_fmt(folgada)} mg/dL")
    for chave, p in PARAMETROS.items():
        if p.linha and (lida := _ler_linha(p, markdown, inicios)) is not None:
            leituras[chave] = lida
        if p.leitor and (lida := _LEITORES[p.leitor](p, norm, fronteiras)) is not None:
            leituras[chave] = lida
    # O leucograma em tabela lido pela posição vale mais que o lido pelo texto (só quando a tabela fecha).
    for chave, pela_posicao in _diferencial_pelo_layout(linhas or [], norm, inicios).items():
        pelo_texto = leituras.get(chave)
        # Mesmo valor e sem faixa pela posição ("Leucócitos 6.400" com a faixa fora da linha da tabela): fica a do texto.
        if pela_posicao.faixa is None and pelo_texto is not None and pelo_texto.valor == pela_posicao.valor:
            continue
        leituras[chave] = pela_posicao
    return _diferencial_coerente(leituras), norm, inicios


# Meta do LDL por categoria de risco ("< 115 < 115 BAIXO < 100 < 100 INTERMEDIARIO ... < 40 < 40 EXTREMO", com e sem
# jejum). Não há faixa normal única: a meta depende do risco do paciente, então o LDL continua sem classificação e a
# tela mostra a tabela (15/12/2026). A exceção é o que passa até da meta do risco baixo, a mais folgada: está acima em
# qualquer categoria (23/12/2026).
_RX_META_LDL = re.compile(r"<\s*(\d+)\s*(?:<\s*\d+\s*)?(?:MG\s?/\s?DL\s*)?(MUITO ALTO|BAIXO|INTERMEDIARIO|ALTO|EXTREMO)\b")
_NOME_RISCO = {"BAIXO": "baixo", "INTERMEDIARIO": "intermediário", "ALTO": "alto", "MUITO ALTO": "muito alto",
               "EXTREMO": "extremo"}


_RX_META_RISCO_BAIXO = re.compile(
    r"\bBAIXO(?: RISCO)?(?: CARDIOVASCULAR)?\W*(?:INFERIOR A|MENOR QUE|<)\s*(\d{3})\b|<\s*(\d{3})\s*(?:<\s*\d+\s*)?(?:MG\s?/\s?DL\s*)?BAIXO\b")
# A meta do LDL no risco baixo é 115 ou 130; a do colesterol não HDL, impressa ao lado, é 145 ou 160.
_META_LDL_BAIXO = (100, 130)


def _meta_ldl_mais_folgada(norm: str, nome_ini: int, nome_fim: int, valor_fim: int) -> Optional[float]:
    """O limite do LDL no risco baixo, na tabela logo acima do nome ("RISCO BAIXO INFERIOR A 130 MG/DL INTERMEDIARIO
    INFERIOR A 100 MG/DL LDL COLESTEROL 142 MG/DL") ou depois do resultado."""
    antes = re.search(r"\bRISCO\W+BAIXO\b.{0,30}\bINTERMEDIARIO\b.{0,30}$", norm[max(0, nome_ini - 90):nome_ini])
    for trecho in ((antes.group(0),) if antes else ()) + (norm[nome_fim:valor_fim + 1300],):
        if not re.search(r"\bRISCO\b", trecho):
            continue
        for m in _RX_META_RISCO_BAIXO.finditer(trecho):
            meta = float(m.group(1) or m.group(2))
            if _META_LDL_BAIXO[0] <= meta <= _META_LDL_BAIXO[1]:
                return meta
    return None


def _metas_ldl_por_risco(trecho: str) -> Optional[str]:
    if not re.search(r"\bRISCO\b", trecho):
        return None
    metas: dict[str, str] = {}
    for m in _RX_META_LDL.finditer(trecho):
        metas.setdefault(m.group(2), m.group(1))
    if len(metas) < 3:
        return None
    return "meta por risco: " + "; ".join(f"{_NOME_RISCO[k]} < {v}" for k, v in metas.items()) + " mg/dL"


# ---------------------------------------------------------------------------
# Resultado com sinal, Anti-HBs e fezes (21/12/2026)
# ---------------------------------------------------------------------------
_RX_SINAL = r"(<=?|>=?|INFERIOR A|SUPERIOR A|MENOR (?:DO )?QUE|MAIOR (?:DO )?QUE)"
_ABAIXO_DE = ("<", "INFERIOR", "MENOR")


def _sinalizado(sinal: str, texto: str) -> tuple[float, str]:
    """"<" 0.02 → (logo abaixo de 0,02, "< 0,02"): o valor fica do lado certo do limite ("< 10" no Anti-HBs não é 10)."""
    n = _numero(texto) if not re.fullmatch(r"\d+\.\d{1,2}", texto) else float(texto)
    abaixo = sinal.startswith(_ABAIXO_DE)
    exibir = re.sub(r"\.(?=\d{1,2}$)", ",", texto)
    return math.nextafter(n, -math.inf if abaixo else math.inf), f"{'<' if abaixo else '>'} {exibir}"


def _valor_com_sinal(p: Parametro, jan: str) -> Optional[tuple[float, str, int, int]]:
    """O resultado com sinal logo depois do nome ("PSA TOTAL <0.02 NG/ML VIDE ABAIXO"). Só colado no nome (ou no
    "RESULTADO"), com a unidade: o "< 4,0 ng/mL" mais adiante é a referência."""
    m = re.match(rf"\W{{0,3}}(?:RESULTADO\W{{0,3}})?{_RX_SINAL}\s*{_NUMERO}\s*(?:{p.unidade_rx})", jan)
    if not m:
        return None
    valor, texto = _sinalizado(m.group(1), m.group(2))
    lo, hi = p.plausivel
    return (valor, texto, m.start(1), m.end(2)) if lo <= valor <= hi else None


def _bloco(p: Parametro, norm: str, ini: int, fronteiras: list[int], tamanho: int) -> str:
    """Do fim do nome até o próximo exame de outro nome (ou `tamanho` caracteres)."""
    rx = _RX_NOME[p.chave]
    fim = next((f for f in fronteiras if f >= ini and not rx.match(norm, f)), len(norm))
    return norm[ini:min(fim, ini + tamanho)]


_UI_POR_ML = r"M?\s?U\s?[IL1]\s?/?\s?(?:M\s?[IL1]{1,2}\b|L\b)"  # "MUI ML": a barra some no OCR
_RX_ANTI_HBS_VALOR = re.compile(rf"(?:{_RX_SINAL}\s*)?{_NUMERO}\W{{0,4}}(?:{_UI_POR_ML})")
# O que vem antes do número da referência ("NAO REAGENTE INFERIOR A 10", "IGUAIS OU SUPERIORES A 10 UI/L").
_RX_ANTES_DA_REFERENCIA = re.compile(r"(?:REAGENTE|REFERENCI\w*|IGUA(?:L|IS)(?: A)?|SUPERIORES A|PARTIR DE|\bDE|\bATE|ENTRE"
                                     r"|PROTECAO|INDICA\w*)\W*$")
# Só o corte do "Não reagente" também vale ("NAO REAGENTE INFERIOR A 10,0 UI/L": de 10 para cima é reagente).
_RX_ANTI_HBS_PISO = re.compile(rf"(?:(?:SUPERIOR|MAIOR)(?:ES)? OU IGUA(?:L|IS)(?: A)?|IGUA(?:L|IS) OU SUPERIOR(?:ES)? A"
                               rf"|A PARTIR DE|>=|NAO REAGENTE\W*(?:INFERIOR A|MENOR QUE|<))\s*{_NUM_REF}")


# "NAO REAGENTE 10 UI/L REAGENTE 10 UI/L": os sinais sumiram, mas o mesmo número dos dois lados é o corte (23/12/2026).
_RX_ANTI_HBS_CORTE = re.compile(rf"\bNAO REAGENTE\W*{_NUM_REF}\s*(?:{_UI_POR_ML})\W*REAGENTE\W*(?=\1\b)")


def _ler_anti_hbs(p: Parametro, norm: str, fronteiras: list[int]) -> Optional[Leitura]:
    """O título em mUI/mL (ou UI/L, a mesma escala) e a proteção a partir de 10 escrita no laudo; sem número, o
    "Reagente" / "Não reagente" depois do "RESULTADO". Fica a primeira ocorrência com número e faixa."""
    melhor: Optional[Leitura] = None
    for m in _nomes_no_texto(p.chave, norm):
        ini = m.end()
        bloco = _bloco(p, norm, ini, fronteiras, 700)
        piso = _RX_ANTI_HBS_PISO.search(bloco) or _RX_ANTI_HBS_CORTE.search(bloco)
        faixa = None
        if piso and 1 <= _numero(piso.group(1)) <= 100:
            faixa = FaixaLaudo(_numero(piso.group(1)), None)
        leitura = None
        for v in _RX_ANTI_HBS_VALOR.finditer(bloco):
            antes = bloco[max(0, v.start() - 30):v.start()]
            if _RX_ANTES_DA_REFERENCIA.search(antes) or (v.group(1) and _RX_ANTES_DA_REFERENCIA.search(antes.rstrip())):
                continue
            if v.group(1):
                valor, texto = _sinalizado(v.group(1), v.group(2))
            else:
                valor, texto = _numero(v.group(2)), v.group(2)
            leitura = Leitura(p.chave, p.nome, p.unidade, valor, texto, m.span(), (ini + v.start(), ini + v.end(2)), faixa)
            break
        if leitura is None:
            r = _RX_RESULTADO.search(bloco)
            q = _QUALITATIVO.match(bloco, r.end() + len(re.match(r"\W*", bloco[r.end():]).group(0))) if r else None
            if q:
                texto = _TEXTO_QUALITATIVO[q.group(1).replace("-", " ")]
                leitura = Leitura(p.chave, p.nome, p.unidade, None, texto, m.span(), (ini + q.start(1), ini + q.end(1)),
                                  faixa)
        if leitura is None:
            continue
        if leitura.valor is not None and faixa is not None:
            return leitura
        melhor = melhor or leitura
    return melhor


# Parasita pelo gênero: o laudo escreve o achado ("Cistos de Endolimax nana", "Ovos de Ascaris lumbricoides").
_GENEROS_PARASITA = (r"ENDOLIMAX|ENTAMOEBA|GIARDIA|IODAMOEBA|BLASTOCYSTIS|ASCARIS|TRICHURIS|ANCILOSTOM\w*|ANCYLOSTOM\w*"
                     r"|NECATOR|STRONGYLOIDES|ENTEROBIUS|SCHISTOSOMA|TAENIA|HYMENOLEPIS|CHILOMASTIX|CRYPTOSPORIDIUM"
                     r"|C?Y?ISOSPORA|BALANTIDIUM|DIENTAMOEBA|TRICHOMONAS|FASCIOLA")
_RX_ACHADO_PARASITA = re.compile(rf"(?:\b(?:CISTOS?|OVOS?|LARVAS?|TROFOZOITOS?|OOCISTOS?)\s+(?:DE\s+)?)?\b(?:{_GENEROS_PARASITA})\b"
                                 r"(?:\s+(?!SP\b|SPP\b|NEGATIV|POSITIV|AUSENTE|NAO\b|LIBERADO|NOTA\b|METODO|MATERIAL)[A-Z]{3,})?")
_RX_ACHADO_BACTERIA = re.compile(r"\bCULTURA POSITIVA\b|(?<!NAO )\bHOUVE (?:CRESCIMENTO|DESENVOLVIMENTO) DE (?!MICRO)"
                                 r"|\b(?:SALMONELLA|SHIGELLA|ESCHERICHIA COLI|E\.? ?COLI|CAMPYLOBACTER|YERSINIA|VIBRIO"
                                 r"|AEROMONAS|PLESIOMONAS)\b[^.]{0,30}?\b(?:ISOLAD\w*|POSITIV[OA]|PRESENTE)\b"
                                 r"|\bISOLAD[OA]S?\W+(?:SALMONELLA|SHIGELLA|ESCHERICHIA|E\.? ?COLI|CAMPYLOBACTER|YERSINIA)")
# Negação ou texto de método antes do achado, na mesma frase: "NÃO FORAM OBSERVADOS", "PESQUISA DE", "INDICADOS PARA".
_RX_NEGA_ACHADO = re.compile(r"\bNAO\b|AUSENCIA|PESQUISA|PESQUISAD|DETECTA|INDICAD|SENSIBILIDADE|VISUALIZACAO|FALSO")
_RX_FEZES_NEGATIVO = re.compile(
    r"\bCULTURA NEGATIVA\b|\bNEGATIV[OA]\b|\bNAO (?:HOUVE|FORAM|SE)\W+(?:\w+\W+){0,2}?(?:CRESCIMENTO|DESENVOLVIMENTO|OBSERVAD"
    r"|ENCONTRAD|VISUALIZAD|VIST|ISOLAD|DETECTAD)\w*[^.]{0,90}|\bAUSENCIA DE (?:CRESCIMENTO|OVOS|CISTOS|PARASIT|HELMINT|PROTOZO"
    r"|BACTERIAS?|PATOGENOS|ENTEROPATOGENOS|MICRO ?-?ORGANISMOS)[^.]{0,60}|\b(?:PROTOZOARIOS|HELMINTOS|LARVAS) AUSENTES?\b")
# Atestado do médico: "os resultados dos exames de coprocultura e parasitológico de fezes não apresentaram nenhum dos
# patógenos da tabela abaixo: ... Giardia lamblia ..." virava "alterado" com a lista do que não foi achado (23/12/2026).
_RX_NENHUM_DA_LISTA = re.compile(r"\bNAO (?:APRESENT|FORAM|FOI|HOUVE|CONST)\w*\W+(?:\w+\W+){0,3}?NENHUM\w*\W+(?:DOS\W+|DAS\W+)?"
                                 r"(?:PATOGENO|PARASIT|MICRO|AGENTE|GERME|BACTERIA|ORGANISMO)")
# O bloco tem de ser do laboratório (a lista de exames do ASO não tem nada disso).
_RX_CONTEXTO_LAB = re.compile(r"RESULTADO|METODO|MATERIAL|CONCLUSAO|AMOSTRA|MICRO ?-?ORGANISMO|PROTOZOARIOS|HELMINTOS"
                              r"|REFERENCIA|ISOLADO")


def _texto_do_achado(t: str) -> str:
    """"CISTOS DE ENDOLIMAX NANA" → "Cistos de Endolimax nana"."""
    palavras = t.lower().split()
    saida = [w.capitalize() if re.fullmatch(_GENEROS_PARASITA, w.upper()) else w for w in palavras]
    texto = " ".join(saida)
    return texto[:1].upper() + texto[1:]


def _achados_fezes(p: Parametro, bloco: str) -> list[re.Match]:
    rx = _RX_ACHADO_PARASITA if p.chave == "parasitologico" else _RX_ACHADO_BACTERIA
    out = []
    for a in rx.finditer(bloco):
        frase = bloco[max(0, a.start() - 60):a.start()].rsplit(".", 1)[-1]
        if _RX_NEGA_ACHADO.search(frase):
            continue
        # "GIARDIA LAMBLIA NEGATIVO" (pesquisa por espécie) é negativo; "CISTOS DE ... NEGATIVO" é achado e referência.
        if (p.chave == "parasitologico" and not re.match(r"CISTO|OVO|LARVA|TROFO|OOCISTO", a.group(0))
                and re.match(r"\W*(?:NEGATIV|AUSENTE)", bloco[a.end():])):
            continue
        out.append(a)
    return out


def _ler_fezes(p: Parametro, norm: str, fronteiras: list[int]) -> Optional[Leitura]:
    """Coprocultura e parasitológico: o achado escrito no laudo é alterado; sem achado, o negativo escrito. Com mais de
    um laudo no documento, vale o alterado (liberar errado é pior que revisar)."""
    negativo: Optional[Leitura] = None
    for m in _nomes_no_texto(p.chave, norm):
        ini = m.end()
        bloco = _bloco(p, norm, ini, fronteiras, 450)
        achados = [] if _RX_NENHUM_DA_LISTA.search(norm, max(0, m.start() - 300), ini + 200) else _achados_fezes(p, bloco)
        if achados:
            textos = list(dict.fromkeys(_texto_do_achado(a.group(0)) for a in achados))
            a = achados[0]
            return Leitura(p.chave, p.nome, p.unidade, None, "; ".join(textos[:2]), m.span(),
                           (ini + a.start(), ini + a.end()), referencia_texto=_referencia_qualitativa(bloco))
        if negativo is None:
            n = _RX_FEZES_NEGATIVO.search(bloco)
            # O contexto pode vir depois ("COPROCULTURA NEGATIVO PESQUISA DE SALMONELLA SP NEGATIVO ... MATERIAL FEZES").
            if n and _RX_CONTEXTO_LAB.search(bloco):
                negativo = Leitura(p.chave, p.nome, p.unidade, None, "Negativo", m.span(), (ini + n.start(), ini + n.end()),
                                   referencia_texto=_referencia_qualitativa(bloco))
    return negativo


# ---------------------------------------------------------------------------
# Indicadores biológicos da NR-7 (21/12/2026)
# ---------------------------------------------------------------------------
# A unidade como o laboratório imprime: g, mg, µg por g de creatinina, por L, por dL (ou 100 mL); a carboxi-hemoglobina
# em %. O "µ" some na normalização ("100 G/G" é µg) e a barra some no OCR ("MG G DE CREATININA").
_RX_UNIDADE_IBE = r"(?:(MC|M|U|N)?\s?G\s?/?\s?(G\b|L\b|DL\b|100\s?ML\b)(\s?(?:DE\s)?CREAT\w*)?|(%))"
_PREFIXO_IBE = {"": 1.0, "M": 1e-3, "U": 1e-6, "MC": 1e-6, "N": 1e-9}
_NOME_PREFIXO_IBE = {"": "g", "M": "mg", "U": "µg", "MC": "µg", "N": "ng"}
# Indicadores medidos em µg: "G" sem prefixo neles é o µg que a normalização tirou.
_IBE_EM_MICROGRAMA = {"ibe_ttma", "ibe_spma", "ibe_cromo", "ibe_cadmio", "ibe_chumbo", "ibe_manganes", "ibe_aluminio"}
_RX_IBE_VALOR = re.compile(rf"(?:{_RX_SINAL}\s*)?{_NUMERO}\s*{_RX_UNIDADE_IBE}")
_RX_IBE_SEM_NUMERO = re.compile(r"\bINDETECTAVE\w*|\bNAO DETECTA\w*|\b(?:INFERIOR|ABAIXO) (?:AO|DO) LIMITE DE (?:DETECCAO|QUANTIFICACAO)")
# O número logo depois destas palavras é a referência, não o resultado. "Cromo urinário pós-jornada 0,39 µg/L" é o
# resultado: só o "final de jornada (FJ)" da referência conta.
_RX_IBE_ANTES_DA_REFERENCIA = re.compile(r"(?:REFERENCI\w*|IBE\W{0,3}[ES][EC]|\bATE|EXPOSI\w*O\b[^:]{0,40}|FINAL D[AE] JORNADA[^:]{0,20}"
                                         r"|\(FJ\)|\(AJ\)|LIMITE[^:]{0,40}|NAO EXPOSTOS?|EPNE|MAXIMO|PERMITIDO|IBMP"
                                         r"|\bVALOR(?:ES)?(?: DE)?|INFERIOR OU IGUAL A|A PARTIR DE|\bINF\.? A)\W*$"
                                         # "ATE 1,5 5 G/G": o OCR repetiu o algarismo da referência.
                                         r"|(?:\bATE|INFERIOR A|<)\s*[\d.,]+\s*$")
# Resultado sem unidade logo depois do nome ("ACIDO HIPURICO PRE-JORNADA INFERIOR A 0,05 METODO HPLC"): a unidade é a
# da referência.
_RX_IBE_VALOR_SEM_UNIDADE = re.compile(rf"^\W{{0,3}}(?:(?:PRE|POS)\W?JORNADA|URINARIO|NA URINA|RESULTADO)?\W{{0,3}}"
                                       rf"(?:{_RX_SINAL}\s*)?{_NUMERO}(?!\s*(?:[\d/%]|(?:MC|[MUN])?\s?G(?:\b|\s?/|G\b|L\b|DL\b)))")
# Cabeçalho das colunas ("RESULTADO VALORES DE REFERENCIA 0,56 G/G"): o número logo depois é o resultado.
_RX_IBE_CABECALHO = re.compile(r"RESULTADOS?\W+(?:VALOR(?:ES)?\W+DE\W+)?REFERENCI\w*\W*$")
_TETO_IBE = r"(ATE|INFERIOR OU IGUAL A|INFERIOR A|INF\.? A|MENOR (?:OU IGUAL )?(?:A|QUE)|<=?|MAXIMO DE)"
# "NR-7 0,30" e "NR-7, 2020" no caminho até o número da referência.
# O limite de detecção do método ("sensibilidade analítica 0,12 g/L") nunca é a referência.
_LACUNA_IBE = r"(?:NR\W?7(?:\W{1,3}\d{4})?|(?!RESULTADO|LIMITE|SENSIBILIDADE|DETEC)[^0-9<])"
# A referência rotulada: o IBE/EE ("Valor do IBE/EE: até 1,5 g/g de creatinina", "Exposição ao xileno: até 1,5",
# "IBE/EE, final de jornada (FJ) 1,50 g/g"), ou o "valor de referência"/"negativo"/"não expostos". O número depois de
# "RESULTADO" nunca é a referência (layout em colunas: "VALOR DE REFERENCIA RESULTADO 5,2 MG/L NEGATIVO INFERIOR A 10").
_RX_IBE_REFERENCIA = re.compile(
    rf"(IBE\W{{0,3}}EE|EXPOSICAO\W+(?:A|AO|AOS|AS)\W+[A-Z-]+|EXPOSICAO OCUPACIONAL|FINAL DE JORNADA"
    rf"|VALOR(?:\(?ES\)?)? DE REFERENCIA|REFERENCIA|NAO EXPOSTOS?|\bNEGATIVO)"
    rf"{_LACUNA_IBE}{{0,60}}?{_TETO_IBE}?\W{{0,3}}{_NUM_REF}\s*{_RX_UNIDADE_IBE}")
_IBE_PREFERIDA = ("IBE", "EXPOSICAO", "FINAL")
# A referência logo depois do resultado, sem rótulo e às vezes sem unidade ("839 G/G DE CREATININA ATE 750 G/G",
# "0,56 G/G DE CREATININA ATE 1,50 EXPOSICAO AO TOLUENO", "< 0,10 G/G IBE/EE 1,50"): a unidade é a do resultado.
_RX_IBE_TETO_LOGO_DEPOIS = re.compile(rf"^{_LACUNA_IBE}{{0,40}}?(?:{_TETO_IBE}|(IBE\W{{0,3}}[ES][EC]))\W{{0,4}}{_NUM_REF}"
                                      rf"(?:\s*{_RX_UNIDADE_IBE})?")
# O agente citado na referência de outro indicador ("ACIDO DELTA AMINOLEVULINICO ... EXPOSICAO A CHUMBO E SEUS COMPOSTOS
# INORGANICOS: INFERIOR A 10,0 MG/G") não é o nome do exame: a referência do ALA-U saía como resultado do chumbo no
# sangue, 7 documentos desde 15/11 (22/12/2026).
_RX_IBE_NOME_NA_REFERENCIA = re.compile(r"\bEXPOSICAO\W+(?:OCUPACIONAL\W+)?(?:A|AO|AOS|AS)\W+(?:O\W+)?$")
# "PESSOAS EXPOSTAS A TOLUENO ... VALOR DO IBE/EE ATE 0,30 MG/G": o agente também não encerra o bloco (23/12/2026).
_RX_EXPOSTO_AO_AGENTE = re.compile(r"\bEXPOST[AO]S?\W+(?:OCUPACIONALMENTE\W+)?(?:A|AO|AOS|AS)\W+(?:O\W+)?$"
                                   r"|" + _RX_IBE_NOME_NA_REFERENCIA.pattern)
# "VALOR DE REFERENCIA 4,5 MG/G IBE/SC EXPOSICAO A CHUMBO 10 MG/G": com a referência já impressa, vale ela, a mais rígida.
# O "<" fica de fora: em "VALORES DE REFERENCIA < 0,10 MG/G CREATININA PESSOAS EXPOSTAS A TOLUENO" ele é do resultado.
_RX_IBE_REFERENCIA_JA_LIDA = re.compile(rf"\bREFERENCIA[ :.-]*(?:ATE|(?:INFERIOR|MENOR) (?:A|QUE))?\s*{_NUM_REF}")
_RX_NUMERO_CONSELHO = re.compile(r"\b((?:CRM|CRF|CRBM|CRBIO|COREN|CRO|CRP|RQE)\b[ ./-]{0,3}(?:[A-Z]{2}\b[ ./-]{0,3})?)(\d[\d.]{2,9})(?![\d,])")
_RX_DECIMAL_SEPARADO = re.compile(r"\b(RESULTADO\W{1,4})(\d{1,3}), (\d{1,2})(?=\s*(?:MC?G|U?G|NG|MG|%)\b)")
_RX_IBE_SEM_REFERENCIA = re.compile(r"NAO ESTABELECE\w* (?:VALOR|IBE)")


def _unidade_ibe(m: re.Match, g: int, chave: str) -> tuple[str, str, bool]:
    """(prefixo, denominador, por creatinina) dos grupos da unidade a partir de `g`; % = ("%", "%", False)."""
    if m.group(g + 3):
        return "%", "%", False
    den = re.sub(r"\s", "", m.group(g + 1))
    pre = m.group(g) or ("U" if chave in _IBE_EM_MICROGRAMA else "")
    return pre, "DL" if den == "100ML" else den, bool(m.group(g + 2)) or den == "G"


def _texto_unidade_ibe(pre: str, den: str, creat: bool) -> str:
    if pre == "%":
        return "%"
    return f"{_NOME_PREFIXO_IBE[pre]}/{'g de creatinina' if creat or den == 'G' else den.lower()}"


def _fator_ibe(un: tuple, un_ref: tuple) -> Optional[float]:
    """Quanto multiplicar o resultado para ficar na unidade da referência; None quando não se comparam (g/L contra g/g
    de creatinina). Sem prefixo num lado e µ no outro é o "µ" que a normalização tirou; contra mg, o sem prefixo é g."""
    (pre, den, _), (pre_ref, den_ref, _) = un, un_ref
    if {den, den_ref} == {"L", "DL"} and "%" not in (pre, pre_ref):
        # Etanol "0,1 g/L" contra "menor que 10 mg/dL" (23/12/2026). Sem prefixo contra µ pode ser o "µ" perdido.
        if pre != pre_ref and "" in (pre, pre_ref) and {pre, pre_ref} & {"U", "MC"}:
            return None
        return round(_PREFIXO_IBE[pre] / _PREFIXO_IBE[pre_ref] * (10 if den == "DL" else 0.1), 9)
    if den != den_ref:
        return None
    if pre == pre_ref or "%" in (pre, pre_ref) or ("" in (pre, pre_ref) and {pre, pre_ref} & {"U", "MC"}):
        return 1.0
    return _PREFIXO_IBE[pre] / _PREFIXO_IBE[pre_ref]


def _referencia_ibe(p: Parametro, bloco: str, depois: int, un: tuple) -> Optional[tuple[float, bool, tuple, bool]]:
    """(limite, teto exclusivo, unidade, é o IBE/EE): o IBE/EE rotulado, senão o teto logo depois do resultado, senão
    o valor de referência rotulado."""
    def da(m: re.Match, g_teto: int, g_num: int, g_un: int, ibe: bool) -> Optional[tuple]:
        limite = _numero(m.group(g_num))
        if not limite > 0:
            return None
        teto = m.group(g_teto) or ""
        exclusivo = bool(teto) and teto != "ATE" and "IGUAL" not in teto
        unidade = _unidade_ibe(m, g_un, p.chave) if m.group(g_un + 1) or m.group(g_un + 3) else un
        return limite, exclusivo, unidade, ibe
    rotuladas = list(_RX_IBE_REFERENCIA.finditer(bloco))
    for r in rotuladas:
        if r.group(1).startswith(_IBE_PREFERIDA) and (achada := da(r, 2, 3, 4, True)):
            return achada
    if (t := _RX_IBE_TETO_LOGO_DEPOIS.search(bloco[depois:])) and (achada := da(t, 1, 3, 4, bool(t.group(2)))):
        return achada
    for r in rotuladas:
        if r.start(3) >= depois - 1 or r.end() < depois - 40:
            if (achada := da(r, 2, 3, 4, False)):
                return achada
    return None


def _fim_do_bloco_ibe(p: Parametro, norm: str, ini: int, fronteiras: list[int]) -> int:
    """O próximo exame depois do nome. A "CREATININA" da unidade ("g/g de creatinina") não encerra o bloco."""
    rx = _RX_NOME[p.chave]
    for f in fronteiras:
        if f >= ini and not rx.match(norm, f) and not norm.startswith("CREATIN", f) \
                and not (_RX_EXPOSTO_AO_AGENTE.search(norm[max(ini, f - 30):f])
                         and not _RX_IBE_REFERENCIA_JA_LIDA.search(norm, ini, f)):
            return min(f, ini + 900)
    return min(len(norm), ini + 900)


def _ler_ibe(p: Parametro, norm: str, fronteiras: list[int]) -> Optional[Leitura]:
    """O resultado (número, "Inferior a 0,10", "Indetectável") e a referência impressa (o IBE/EE), na unidade da
    referência. Fica a primeira ocorrência com referência."""
    melhor: Optional[Leitura] = None
    for m in _nomes_no_texto(p.chave, norm):
        if _RX_IBE_NOME_NA_REFERENCIA.search(norm[max(0, m.start() - 30):m.start()]):
            continue
        ini = m.end()
        bloco = norm[ini:_fim_do_bloco_ibe(p, norm, ini, fronteiras)]
        leitura = None
        sem_numero = _RX_IBE_SEM_NUMERO.search(bloco[:250])
        if (s := _RX_IBE_VALOR_SEM_UNIDADE.match(bloco)) and (ref := _referencia_ibe(p, bloco, s.end(), ("", "", False))) \
                and ref[2][1]:
            limite, exclusivo, un_ref, ibe = ref
            valor, texto = _sinalizado(s.group(1), s.group(2)) if s.group(1) else (_numero(s.group(2)), s.group(2))
            ref_texto = f"{'IBE/EE: ' if ibe else ''}{'abaixo de' if exclusivo else 'até'} {_fmt(limite)} {_texto_unidade_ibe(*un_ref)}"
            return Leitura(p.chave, p.nome, "", valor, f"{texto} {_texto_unidade_ibe(*un_ref)}", m.span(),
                           (ini + s.start(2), ini + s.end(2)), FaixaLaudo(None, limite, teto_exclusivo=exclusivo),
                           referencia_texto=ref_texto)
        for v in _RX_IBE_VALOR.finditer(bloco):
            if sem_numero and sem_numero.start() < v.start():
                break  # "INDETECTAVEL G/G ... EXPOSICAO A XILENOS INFERIOR A 1,50": o número é a referência
            antes = bloco[max(0, v.start() - 45):v.start()]
            if _RX_IBE_ANTES_DA_REFERENCIA.search(antes) and not _RX_IBE_CABECALHO.search(antes):
                continue
            un = _unidade_ibe(v, 3, p.chave)
            if v.group(1):
                valor, texto = _sinalizado(v.group(1), v.group(2))
            else:
                valor, texto = _numero(v.group(2)), v.group(2)
            abaixo = bool(v.group(1)) and v.group(1).startswith(_ABAIXO_DE)
            faixa, ref_texto = None, None
            ref = _referencia_ibe(p, bloco, v.end(), un)
            if ref:
                limite, exclusivo, un_ref, ibe = ref
                ref_texto = (f"{'IBE/EE: ' if ibe else ''}{'abaixo de' if exclusivo else 'até'} {_fmt(limite)} "
                             f"{_texto_unidade_ibe(*un_ref)}")
                fator = _fator_ibe(un, un_ref)
                if fator is None:
                    # Unidades que não se comparam: o abaixo do limite do método segue normal; o número fica sem faixa.
                    if abaixo:
                        texto = f"Inferior a {texto[2:]}"
                    else:
                        ref_texto += " (unidade diferente da do resultado)"
                        valor = valor
                    leitura = Leitura(p.chave, p.nome, "", None if abaixo else valor,
                                      f"{texto} {_texto_unidade_ibe(*un)}", m.span(), (ini + v.start(), ini + v.end(2)),
                                      None, referencia_texto=ref_texto)
                    break
                if fator != 1.0:
                    valor *= fator
                    texto = f"{texto[:2] if v.group(1) else ''}{_fmt(_numero(v.group(2)) * fator)}"
                un = un_ref
                faixa = FaixaLaudo(None, limite, teto_exclusivo=exclusivo)
                if abaixo and valor >= limite:
                    # "< 1,0 g/g" contra 240 mg/g: abaixo de um número maior que o limite não diz de que lado está.
                    faixa, ref_texto = None, f"{ref_texto} (o resultado só diz que é menor que {texto[2:]})"
            elif _RX_IBE_SEM_REFERENCIA.search(bloco):
                ref_texto = "A NR-7 não estabelece IBE/EE para esta amostra"
            leitura = Leitura(p.chave, p.nome, "", valor, f"{texto} {_texto_unidade_ibe(*un)}", m.span(),
                              (ini + v.start(), ini + v.end(2)), faixa, referencia_texto=ref_texto)
            break
        if leitura is None and (n := sem_numero):
            texto = ("Indetectável" if "DETECTAVE" in n.group(0) else "Não detectado" if "NAO" in n.group(0)
                     else "Abaixo do limite do método")
            ref = _referencia_ibe(p, bloco, n.end(), ("", "", False))
            ref_texto = (f"{'IBE/EE: ' if ref[3] else ''}{'abaixo de' if ref[1] else 'até'} {_fmt(ref[0])} "
                         f"{_texto_unidade_ibe(*ref[2])}") if ref and ref[2][1] else None
            leitura = Leitura(p.chave, p.nome, "", None, texto, m.span(), (ini + n.start(), ini + n.end()), None,
                              referencia_texto=ref_texto)
        if leitura is None:
            continue
        if leitura.faixa is not None or leitura.valor is None:
            return leitura
        melhor = melhor or leitura
    return melhor


# Tipagem sanguínea no laudo do laboratório: "GRUPO SANGUINEO ABO TIPO A FATOR RH POSITIVO", "GRUPO ABO O FATOR RH
# POSITIVO", "TIPO SANGUINEO 0 FATOR RH POSITIVO", "GRUPO SANGUINEO B FATOR RHOD POSITIVO", "FATOR RH ANTI-D POSITIVO".
# A letra do grupo não é o artigo da frase seguinte ("TIPO SANGUINEO A INTERPRETACAO DOS RESULTADOS").
_PALAVRA_DEPOIS_DO_GRUPO = (r"(?!\s+(?:INTERPRETACAO|DE|DO|DA|DOS|DAS|E|QUE|PARA|SER|SEU|SUA|AMOSTRA|PACIENTE|CONCLUSAO"
                            r"|ANALISE|EXAME)\b)")
_RX_TIPAGEM_GRUPO = re.compile(
    r"(?:\b(?:GRUPO|TIPO) SANGUINEO(?:\W+ABO)?|\b(?:GRUPO|SISTEMA)\W+ABO)\W+(?:(?:RESULTADO|TIPO)\W+){0,2}(AB|A|B|O|0)(?![A-Z0-9])"
    + _PALAVRA_DEPOIS_DO_GRUPO)
_RX_TIPAGEM_RH = re.compile(
    r"\bFATOR\W+(?:RH ?(?:O ?D|D)?|D)\W+(?:\(?D\)?\W+)?(?:ANTI\W?D\W+)?(?:RESULTADO\W+)?(POSITIVO|NEGATIVO)\b"
    r"|\bRH\W*(?:\(D\)|D\b)?\W*(POSITIVO|NEGATIVO)\b")
# Opções do formulário impressas lado a lado ("FATOR RH POSITIVO NEGATIVO"): não é resultado.
_RX_TIPAGEM_OPCOES = re.compile(r"\W+(?:POSITIVO|NEGATIVO)\b")
_RX_TIPAGEM_D_FRACO = re.compile(r"\b(?:D FRACO|DU)\W+(?:RESULTADO\W+)?(POSITIVO|NEGATIVO)\b")
# O laudo do laboratório (a ficha do ASO não diz nada disso).
_RX_TIPAGEM_LAB = re.compile(r"AGLUTINA|\bMETODO\b|\bMATERIAL\b|\bEDTA\b|SANGUE TOTAL|HEMATOLOG|IMUNO ?HEMATO|\bANTI\W?D\b"
                             r"|MONOCLONA|\bGEL\b")


# Grupo e fator juntos depois do título ("GRUPO SANGUINEO E FATOR RH B- NEGATIVO", "... RH 0 POSITIVO").
_RX_TIPAGEM_JUNTOS = re.compile(r"\b(?:GRUPO|TIPAGEM) SANGUINE[OA]\W+(?:ABO\W+)?E\W+(?:FATOR\W+)?RH\W+(AB|A|B|O|0)\W{0,3}"
                                r"(POSITIVO|NEGATIVO)\b"
                                # Colunas trocadas pelo OCR: "METODO SISTEMA O AGLUTINACAO ABO FATOR POSITIVO RH".
                                r"|\bSISTEMA\W+(AB|A|B|O|0)\W+AGLUTINACAO\W+ABO\W+FATOR\W+(POSITIVO|NEGATIVO)\W+RH\b")
# A letra logo antes do fator: "RESULTADO O FATOR RH D RESULTADO POSITIVO", "RESULTADO ABO A FATOR RH", "GRUPO O FATOR RH".
_RX_TIPAGEM_GRUPO_ANTES_DO_RH = re.compile(r"(?:\bRESULTADO(?:\W+ABO)?|\bGRUPO)\W+(AB|A|B|O|0)(?=\W+FATOR\W+RH\b)")
# Título e, mais adiante na mesma seção, "RESULTADO A" / "RESULTADO POSITIVO" (método e material no meio).
_RX_TIPAGEM_TITULO_GRUPO = re.compile(r"\b(?:GRUPO|TIPO) SANGUINEO\b|\b(?:GRUPO|SISTEMA)\W+ABO\b")
_RX_TIPAGEM_TITULO_RH = re.compile(r"\bFATOR\W+RH\b")
_RX_RESULTADO_GRUPO = re.compile(r"\bRESULTADO\W+(AB|A|B|O|0)(?![A-Z0-9])" + _PALAVRA_DEPOIS_DO_GRUPO)
_RX_RESULTADO_RH = re.compile(r"\bRESULTADO\W+(POSITIVO|NEGATIVO)\b")


def _ler_tipagem(p: Parametro, norm: str, fronteiras: list[int]) -> Optional[Leitura]:
    """O grupo ABO e o fator Rh do laudo do laboratório ("A Positivo"). O fator vem até 250 caracteres depois do grupo
    (ou 150 antes); Rh negativo leva junto o D fraco, quando o laudo traz o resultado dele."""
    def do_laboratorio(a: int, b: int) -> bool:
        return bool(_RX_TIPAGEM_LAB.search(norm, max(0, a - 250), min(len(norm), b + 250)))

    def depois_do_titulo(titulo: re.Pattern, resultado: re.Pattern) -> list[tuple[int, int, str]]:
        achados = []
        for t in titulo.finditer(norm):
            r = resultado.search(norm, t.end(), min(len(norm), t.end() + 180))
            if r and not _RX_TIPAGEM_OPCOES.match(norm, r.end()):
                achados.append((r.start(1), r.end(1), r.group(1)))
        return achados

    def leitura(inicio: int, valor_em: tuple[int, int], texto: str) -> Leitura:
        return Leitura(p.chave, p.nome, p.unidade, None, texto, (inicio, inicio + 1), valor_em,
                       referencia_texto="Sem faixa de normalidade")

    def com_d_fraco(rh: str, fim: int) -> str:
        rh = rh.capitalize()
        if rh == "Negativo" and (d := _RX_TIPAGEM_D_FRACO.search(norm[fim:fim + 150])):
            rh += f" (D fraco {d.group(1).lower()})"
        return rh

    for j in _RX_TIPAGEM_JUNTOS.finditer(norm):
        if do_laboratorio(j.start(), j.end()):
            letra, rh = (j.group(1), j.group(2)) if j.group(1) else (j.group(3), j.group(4))
            return leitura(j.start(), (j.start(), j.end()), f"{letra.replace('0', 'O')} {com_d_fraco(rh, j.end())}")
    grupos = [(g.start(1), g.end(1), g.group(1))
              for rx in (_RX_TIPAGEM_GRUPO, _RX_TIPAGEM_GRUPO_ANTES_DO_RH) for g in rx.finditer(norm)]
    grupos = sorted(set(grupos + depois_do_titulo(_RX_TIPAGEM_TITULO_GRUPO, _RX_RESULTADO_GRUPO)))
    grupos = [g for g in grupos if do_laboratorio(g[0], g[1])]
    fatores = [(r.start(1) if r.group(1) else r.start(2), r.end(), r.group(1) or r.group(2))
               for r in _RX_TIPAGEM_RH.finditer(norm) if not _RX_TIPAGEM_OPCOES.match(norm, r.end())]
    fatores = sorted(set(fatores + depois_do_titulo(_RX_TIPAGEM_TITULO_RH, _RX_RESULTADO_RH)))
    for a, b, rh in fatores:
        if not do_laboratorio(a, b):
            continue
        grupo = next((g for g in reversed(grupos) if a - 250 <= g[1] <= a), None) or next(
            (g for g in grupos if b <= g[0] <= b + 150), None)
        rh = com_d_fraco(rh, b)
        texto = f"{grupo[2].replace('0', 'O')} {rh}" if grupo else f"Rh {rh.lower()}"
        return leitura(min(a, grupo[0]) if grupo else a, (a, b), texto)
    if grupos:
        a, b, letra = grupos[0]
        return leitura(a, (a, b), f"Grupo {letra.replace('0', 'O')}")
    return None


_LEITORES = {"anti_hbs": _ler_anti_hbs, "fezes": _ler_fezes, "ibe": _ler_ibe, "tipagem": _ler_tipagem}


# Resultado escrito na linha do teste: "Teste de Romberg negativo.", "ROMBERG- NEGATIVO", "Observações da Ficha Médica:
# Romberg negativo Em acompanhamento externo para HAS". O que vem depois da palavra do resultado fica, como está escrito.
_RX_RESULTADO_LINHA = re.compile(r"(?i)\b(negativ[oa]|positiv[oa]|normal|alterad[oa]|sem altera[cç](?:[aã]o|[oõ]es))\b")
_RX_OPCAO_VAZIA = re.compile(r"^\W*(?:\(\s*\)|\[\s*\])")


def _ler_linha(p: Parametro, markdown: str, inicios: list[tuple[int, int]]) -> Optional[Leitura]:
    """O primeiro resultado escrito na mesma linha do nome do parâmetro (ou na linha seguinte, quando a do nome
    termina em dois-pontos). Opção de formulário não marcada ("() Romberg Positivo") não é resultado."""
    nome = re.compile(r"(?i)\b" + r"\b|\b".join(re.escape(n) for n in p.nomes) + r"\b")
    brutas = (markdown or "").split("\n")
    posicao = {indice: inicio for inicio, indice in inicios}
    for indice, linha in enumerate(brutas):
        m = nome.search(linha)
        if not m or _RX_OPCAO_VAZIA.match(linha) or _opcoes_do_formulario(linha):
            continue
        resto, alvo = linha[m.end():], indice
        r = _RX_RESULTADO_LINHA.search(resto)
        if r and r.start() > 25:
            r = None
        if r is None and resto.strip().endswith(":"):
            seguinte = next((i for i in range(indice + 1, min(indice + 3, len(brutas))) if brutas[i].strip()), None)
            if seguinte is not None:
                r = _RX_RESULTADO_LINHA.match(brutas[seguinte].strip(" #*-:"))
                resto, alvo = brutas[seguinte].strip(" #*-:"), seguinte
        if r is None:
            continue
        texto = re.sub(r"\s+", " ", resto[r.start():]).strip(" .;,")[:120]
        texto = texto[:1].upper() + texto[1:]
        inicio = posicao.get(alvo, 0)
        return Leitura(p.chave, p.nome, p.unidade, None, texto, (inicio, inicio + 1), (inicio, inicio + 1))
    return None


def _opcoes_do_formulario(linha: str) -> bool:
    """As duas opções impressas na linha ("Realizar Normal O teste de Romberg. Alterado — Observações"): a marcada
    não sobrevive ao OCR, então a linha não diz o resultado."""
    situacoes = {_situacao_da_linha(r.group(1)) for r in _RX_RESULTADO_LINHA.finditer(linha)}
    return {NORMAL, ALTERADO} <= situacoes


def _situacao_da_linha(texto: str) -> str:
    t = normalizar(texto)
    if re.match(r"(NEGATIV|NORMAL|SEM ALTERAC)", t):
        return NORMAL
    if re.match(r"(POSITIV|ALTERAD)", t):
        return ALTERADO
    return SEM_REFERENCIA


def _percentual_com_digito_a_mais(leituras: dict[str, Leitura], total: float) -> dict[str, Leitura]:
    """"MONOCITOS 18% 256 /MM3" num laudo de 3.200 leucócitos que diz 8%: o OCR pôs um dígito na frente, e o monócito saía
    "acima" (23/12/2026). Só com três provas juntas: os percentuais passam de 100, a contagem dá o outro número, que é o
    final do lido, e com ele a soma fecha em 100."""
    saida = dict(leituras)
    nomes = [n for n in ("bastonetes", "segmentados", "eosinofilos", "basofilos", "linfocitos", "monocitos")
             if n in saida and saida[n].valor is not None]
    soma = sum(saida[n].valor for n in nomes)
    if len(nomes) < 5 or soma < 103:
        return saida
    for nome in nomes:
        pct, ab = saida[nome], saida.get(f"{nome}_abs")
        if ab is None or ab.valor is None or not re.fullmatch(r"\d{2}(?:[.,]\d+)?", pct.valor_texto):
            continue
        certo = _numero(pct.valor_texto[1:])
        if abs(ab.valor * 100 / total - certo) <= 0.6 and abs(soma - pct.valor + certo - 100) <= 1:
            saida[nome] = replace(pct, valor=certo, valor_texto=pct.valor_texto[1:])
            break
    return saida


def _diferencial_coerente(leituras: dict[str, Leitura]) -> dict[str, Leitura]:
    """O absoluto do leucograma tem de bater com percentual × leucócitos (10/12/2026). O OCR perde o começo do número
    ("Segmentados 61% 291 /mm³" no laudo que diz 4.291, com 7.035 leucócitos), e o 291 aparecia "abaixo" de 2.475.
    Absoluto que é o final do valor calculado: é dígito perdido, vale o calculado. Que vezes mil bate com a conta: é
    milhar com vírgula. Incoerente de outro jeito: sai, em vez de mostrar uma alteração que o laudo não tem."""
    total = leituras.get("leucocitos")
    if total is None or not total.valor:
        return leituras
    saida = _percentual_com_digito_a_mais(leituras, total.valor)
    for nome in ("bastonetes", "segmentados", "neutrofilos", "eosinofilos", "basofilos", "linfocitos", "monocitos"):
        pct, ab = saida.get(nome), saida.get(f"{nome}_abs")
        if pct is None or ab is None or pct.valor is None or ab.valor is None or not (0 < pct.valor <= 100):
            continue
        esperado = pct.valor * total.valor / 100
        if abs(ab.valor - esperado) <= max(0.25 * esperado, 60):
            continue
        calculado, lido = str(int(round(esperado))), str(int(round(ab.valor)))
        if abs(ab.valor * 1000 - esperado) <= 0.05 * esperado:
            # Milhar com vírgula ("2,304" = 2.304): o leitor entendia decimal e dava "abaixo".
            saida[f"{nome}_abs"] = replace(ab, valor=float(int(round(ab.valor * 1000))),
                                           valor_texto=f"{int(round(ab.valor * 1000)):,}".replace(",", "."))
        elif ab.valor >= 1 and len(calculado) > len(lido) and calculado.endswith(lido):
            saida[f"{nome}_abs"] = replace(ab, valor=float(int(round(esperado))),
                                           valor_texto=f"{int(round(esperado)):,}".replace(",", "."))
        else:
            del saida[f"{nome}_abs"]
    return saida


# ---------------------------------------------------------------------------
# Leucograma pela posição na página (10/12/2026)
# ---------------------------------------------------------------------------
# Tabela "% | /mm³ | ref. % | ref. /mm³" levemente inclinada: o Textract despeja as células fora de ordem ("Bastões:"
# depois dos números dele; "Eosinófilos:" seguido de 81,75 /mm³ e da faixa do percentual, 2-5). A leitura pelo texto
# casava o eosinófilo absoluto (81,75) com a faixa do percentual e dava "acima" (Modec, staging 73bb7159). Com o layout
# do OCR, cada célula vai para a linha da tabela pela altura, descontada a inclinação da página, e as colunas saem pela
# posição. Só vale quando a tabela fecha: a coluna do percentual soma perto de 100 e a do absoluto é proporcional a ela
# (o total de leucócitos). Senão, fica a leitura pelo texto. Sem layout (treino, OCR local), nada muda.
_RX_ROTULO_DIFERENCIAL = re.compile(
    r"^(BASTONETES|BASTOES|NEUTROFILOS EM BASTAO|NEUTROFILOS SEGMENTADOS|SEGMENTADOS|NEUTROFILOS|EOSINOFILOS"
    r"|BASOFILOS|LINFOCITOS TIPICOS|LINFOCITOS|MONOCITOS)\W*$")
_CHAVE_DO_ROTULO = {"BASTONETES": "bastonetes", "BASTOES": "bastonetes", "NEUTROFILOS EM BASTAO": "bastonetes",
                    "NEUTROFILOS SEGMENTADOS": "segmentados", "SEGMENTADOS": "segmentados",
                    "NEUTROFILOS": "neutrofilos", "EOSINOFILOS": "eosinofilos", "BASOFILOS": "basofilos",
                    "LINFOCITOS TIPICOS": "linfocitos", "LINFOCITOS": "linfocitos", "MONOCITOS": "monocitos"}
_RX_ROTULO_LEUCOCITOS = re.compile(r"^(?:LEUCOCITOS|GLOBULOS BRANCOS|LEUCOMETRIA(?: GLOBAL)?)\b(?:[^0-9]|MM3)*$")
# Célula da tabela: só número, faixa, unidade e separador ("2365,30", "0-400", "0 A 400 /MM3", "3.000", "-", "50.").
_RX_UNIDADE_CELULA = re.compile(r"/?\s?MM\s?3\b|/\s?UL\b|CELS?\b|%")
_RX_CELULA = re.compile(r"^[<>]?(?:[\d\s.,\-]|\bA\b|\bATE\b)*\d(?:[\d\s.,\-]|\bA\b|\bATE\b)*$|^[\-,.]$")
_RX_CELULA_ADULTO = re.compile(r"^ADU[LI]TOS?\W+(.*\d.*)$")


def _numeros_da_celula(texto: str) -> list[float]:
    """"3.000" é milhar; "2365,30" e "0,10" são decimais; "50." é o 50 com o traço lido como ponto."""
    out = []
    for t in re.findall(r"\d[\d.,]*", _RX_UNIDADE_CELULA.sub(" ", texto)):
        t = t.rstrip(".,")
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", t):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", ".")
            if t.count(".") > 1:
                return []
        out.append(float(t))
    return out


def _diferencial_pelo_layout(linhas: list, norm: str, inicios: list[tuple[int, int]]) -> dict[str, "Leitura"]:
    if not linhas:
        return {}
    # Onde cada linha do markdown está no texto normalizado (o nome e o valor, para a localização no PDF).
    ordenados = sorted(inicios)
    trecho: dict[int, tuple[int, int]] = {}
    for k, (ini, indice) in enumerate(ordenados):
        fim = ordenados[k + 1][0] - 1 if k + 1 < len(ordenados) else len(norm)
        trecho[indice] = (ini, fim)
    por_pagina: dict[int, list] = {}
    for l in linhas:
        if getattr(l, "linha_markdown", -1) in trecho:
            por_pagina.setdefault(l.pagina, []).append(l)
    for pagina, todas in por_pagina.items():
        rotulos = []
        for l in todas:
            m = _RX_ROTULO_DIFERENCIAL.match(normalizar(l.texto).strip())
            if m:
                rotulos.append((_CHAVE_DO_ROTULO[m.group(1)], l))
        if len({c for c, _ in rotulos}) < 4:
            continue
        rotulos.sort(key=lambda r: r[1].caixa[1])
        centros = [l.caixa[1] + l.caixa[3] / 2 for _, l in rotulos]
        passos = sorted(b - a for a, b in zip(centros, centros[1:]))
        passo = passos[len(passos) // 2]
        if passo <= 0 or passos[-1] > 3 * passo:
            continue  # rótulos espalhados: não é uma tabela
        leuco = next((l for l in todas if _RX_ROTULO_LEUCOCITOS.match(normalizar(l.texto).strip())
                      and centros[0] - 6 * passo <= l.caixa[1] + l.caixa[3] / 2 < centros[0]), None)
        linhas_tab = rotulos + ([("leucocitos", leuco)] if leuco else [])
        y_rot = [l.caixa[1] + l.caixa[3] / 2 for _, l in linhas_tab]
        x0 = sorted(l.caixa[0] + l.caixa[2] / 2 for _, l in rotulos)[len(rotulos) // 2]
        borda = max(l.caixa[0] + l.caixa[2] for _, l in linhas_tab)
        celulas = []
        for l in todas:
            t = normalizar(l.texto).strip()
            adulto = _RX_CELULA_ADULTO.match(t)
            if not (_RX_CELULA.match(_RX_UNIDADE_CELULA.sub(" ", t).strip()) or adulto) or l.caixa[0] < borda:
                continue
            yc = l.caixa[1] + l.caixa[3] / 2
            if min(y_rot) - passo <= yc <= max(y_rot) + passo:
                celulas.append((l, t, adulto))
        if not celulas:
            continue
        # Duas faixas por linha (adulto e criança): vale a do título "Adultos", pela posição dele.
        titulos = [(normalizar(l.texto), l.caixa[0]) for l in todas if min(y_rot) - 6 * passo <= l.caixa[1] < min(y_rot)]
        x_adulto = min((x for t, x in titulos if re.search(r"\bADU[LI]TOS?\b", t)), default=None)
        x_crianca = min((x for t, x in titulos if re.search(r"\bCRIANCAS?\b|\bINFANT", t)), default=None)
        adulto_primeiro = None if x_adulto is None or x_crianca is None else x_adulto < x_crianca

        def custo(incl: float) -> float:
            return sum(min(min(abs(l.caixa[1] + l.caixa[3] / 2 - incl * (l.caixa[0] + l.caixa[2] / 2 - x0) - y)
                               for y in y_rot), passo / 2) for l, _, _ in celulas)
        inclinacao = min((k / 2000 for k in range(-60, 61)), key=lambda i: (custo(i), abs(i)))
        por_linha: dict[int, list] = {}
        for l, t, adulto in celulas:
            y = l.caixa[1] + l.caixa[3] / 2 - inclinacao * (l.caixa[0] + l.caixa[2] / 2 - x0)
            j = min(range(len(y_rot)), key=lambda k: abs(y - y_rot[k]))
            if abs(y - y_rot[j]) < 0.35 * passo:
                por_linha.setdefault(j, []).append((l, t, adulto))
        # Cada linha: os dois primeiros números são os valores (na ordem das colunas); os quatro seguintes, as faixas.
        tabela: dict[str, dict] = {}
        for j, (chave, rot) in enumerate(linhas_tab):
            cel = sorted(por_linha.get(j, []), key=lambda c: c[0].caixa[0])
            if chave == "leucocitos":
                valor = next((c for c in cel if not c[2] and len(_numeros_da_celula(c[1])) == 1), None)
                faixa = next((_numeros_da_celula(c[2].group(1)) for c in cel if c[2]), [])
                if not faixa:
                    # Sem "Adultos:" na célula: a faixa da contagem ("3.600 a 11.000"), a de adulto quando há duas.
                    pares = [n for c in cel if not c[2] and len(n := _numeros_da_celula(c[1])) == 2 and n[1] > 100]
                    if len(pares) == 1 or (len(pares) == 2 and adulto_primeiro is not None):
                        faixa = pares[0] if len(pares) == 1 or adulto_primeiro else pares[1]
                if valor:
                    tabela[chave] = {"rot": rot, "cel": [valor[0]], "valores": _numeros_da_celula(valor[1]),
                                     "faixas": [faixa] if len(faixa) == 2 else []}
                continue
            if any(c[2] for c in cel):
                continue
            nums = [(c[0], n) for c in cel for n in _numeros_da_celula(c[1])]
            # Valor é a célula com um número só; a faixa pode vir partida em células ("3.000" "-" "5.800").
            valores = [(c[0], _numeros_da_celula(c[1])[0]) for c in cel if len(_numeros_da_celula(c[1])) == 1][:2]
            if len(valores) < 2:
                continue
            usadas = {id(v[0]) for v in valores}
            resto = [n for c, n in nums if id(c) not in usadas]
            if len(resto) == 8 and adulto_primeiro is not None:
                resto = resto[:4] if adulto_primeiro else resto[4:]
            elif len(resto) != 4:
                continue
            tabela[chave] = {"rot": rot, "cel": [v[0] for v in valores], "valores": [v[1] for v in valores],
                             "faixas": [resto[:2], resto[2:]]}
        dif = {k: v for k, v in tabela.items() if k != "leucocitos"}
        if len(dif) < 4:
            continue
        # O neutrófilo total é bastão + segmentado: com os três, fica fora da soma.
        soma_de = [k for k in dif if not (k == "neutrofilos" and {"bastonetes", "segmentados"} & dif.keys())]
        col_pct = next((c for c in (0, 1) if 97 <= sum(dif[k]["valores"][c] for k in soma_de) <= 103), None)
        if col_pct is None:
            continue
        col_abs = 1 - col_pct
        razoes = sorted(dif[k]["valores"][col_abs] / dif[k]["valores"][col_pct]
                        for k in soma_de if dif[k]["valores"][col_pct] >= 1)
        if not razoes:
            continue
        razao = razoes[len(razoes) // 2]
        if any(abs(r - razao) > 0.15 * razao for r in razoes):
            continue
        if razao * 100 < 500:
            # Total de leucócitos abaixo de 500 não existe: é o milhar com vírgula ("4,130" = 4.130, "0,000"). Só
            # quando todas as contagens têm esse formato; senão a tabela não é lida pela posição.
            if not all(re.fullmatch(r"\d{1,3}[.,]\d{3}", d["cel"][col_abs].texto.strip()) for d in dif.values()):
                continue
            for d in dif.values():
                d["valores"][col_abs] = round(d["valores"][col_abs] * 1000)
            if "leucocitos" in tabela and re.fullmatch(r"\d{1,3}[.,]\d{3}", tabela["leucocitos"]["cel"][0].texto.strip()):
                tabela["leucocitos"]["valores"][0] = round(tabela["leucocitos"]["valores"][0] * 1000)
            razao *= 1000
        # Ordem das faixas: a do percentual cabe em 100 e a da contagem passa dele. Decide pela tabela toda (o
        # basófilo "0-1 | 0-100" não diz sozinho); há laboratório com a da contagem primeiro.
        votos = [(f[0][1] <= 100 < f[1][1]) - (f[1][1] <= 100 < f[0][1]) for f in (d["faixas"] for d in dif.values()) if f]
        if sum(votos) == 0:
            continue
        faixa_pct = 0 if sum(votos) > 0 else 1
        out: dict[str, Leitura] = {}

        def leitura(chave: str, rot, cel, valor: float, faixa: list[float]) -> Optional[Leitura]:
            p = PARAMETROS[chave]
            ok = len(faixa) == 2 and faixa[0] <= faixa[1] and (p.unidade != "%" or faixa[1] <= 100)
            # Só o número: a célula pode trazer a unidade junto ("6 %"), e a tela acrescenta a unidade (10/12/2026).
            numero = re.search(r"\d[\d.,]*", cel.texto)
            texto = numero.group(0).rstrip(".,") if numero else cel.texto.strip()
            return Leitura(chave, p.nome, p.unidade, valor, texto, trecho[rot.linha_markdown],
                           trecho[cel.linha_markdown], FaixaLaudo(faixa[0], faixa[1]) if ok else None)

        for chave, d in dif.items():
            faixas = d["faixas"]
            out[chave] = leitura(chave, d["rot"], d["cel"][col_pct], d["valores"][col_pct], faixas[faixa_pct])
            out[f"{chave}_abs"] = leitura(f"{chave}_abs", d["rot"], d["cel"][col_abs], d["valores"][col_abs],
                                          faixas[1 - faixa_pct])
        total = tabela.get("leucocitos")
        if total and abs(total["valores"][0] - razao * 100) <= 0.03 * razao * 100:
            out["leucocitos"] = leitura("leucocitos", total["rot"], total["cel"][0], total["valores"][0],
                                        total["faixas"][0] if total["faixas"] else [])
        return out
    return {}


def ler_valores(markdown: str, sexo_paciente: Optional[str] = None, idade_paciente: Optional[float] = None,
                data_documento: Optional[str] = None, linhas: Optional[list] = None,
                correcoes: Optional[dict[str, Any]] = None) -> dict[str, Leitura]:
    """O primeiro resultado legível de cada parâmetro no documento. Com `linhas` (layout do OCR pareado com este
    markdown, `layout_ocr.alinhar`), o leucograma em tabela é lido pela posição; com `correcoes`, vale o valor que o
    revisor corrigiu (`corrigir`)."""
    return _ler(markdown, sexo_paciente, idade_paciente, data_documento, linhas, correcoes)[0]


def _texto_do_valor(valor: float) -> str:
    """5450.0 → "5450"; 1.5 → "1,5" (como o laudo escreve)."""
    return f"{valor:g}".replace(".", ",") if abs(valor) < 1e15 else str(valor)


def corrigir(leituras: dict[str, Leitura], correcoes: Optional[dict[str, Any]]) -> dict[str, Leitura]:
    """O que o revisor corrigiu na Checagem, no lugar do lido (10/12/2026). Cada correção é o valor (número) ou
    {"valor": número ou None, "situacao": "normal" ou None}.

    - Valor: só em parâmetro numérico com valor lido. A faixa continua a do laudo e a situação sai dela; a posição no
      PDF continua a do valor lido, para o atalho até ele. Sem leitura não há faixa a comparar.
    - Situação "normal": o revisor diz que o alterado lido está normal (inclusive qualitativo, "Reagente"); vale no
      lugar da situação pela faixa, que fica em `situacao_lida`."""
    if not correcoes:
        return leituras
    saida = dict(leituras)
    for chave, correcao in correcoes.items():
        lida = saida.get(chave)
        p = PARAMETROS.get(chave)
        if lida is None or p is None:
            continue
        valor, situacao = (correcao.get("valor"), correcao.get("situacao")) if isinstance(correcao, dict) \
            else (correcao, None)
        if valor is not None and not p.qualitativo:
            lida = replace(lida, valor=float(valor), valor_texto=_texto_do_valor(float(valor)),
                           valor_lido=lida.valor_lido or lida.valor_texto)
        if situacao == NORMAL:
            lida = replace(lida, situacao_lida=classificar(replace(lida, situacao_corrigida=None)),
                           situacao_corrigida=NORMAL)
        saida[chave] = lida
    return saida


# ---------------------------------------------------------------------------
# Onde a leitura está no PDF
# ---------------------------------------------------------------------------

def _pedacos(texto: str) -> list[tuple[str, int, int]]:
    """As palavras de uma linha original já normalizadas, cada uma com o trecho
    (início, fim) de onde veio no texto original."""
    pedacos = []
    for m in re.finditer(r"\S+", texto):
        for parte in normalizar(m.group()).split():
            pedacos.append((parte.rstrip(".,:;"), m.start(), m.end()))
    return pedacos


def _casa(pedaco: str, alvo: str, primeiro: bool) -> bool:
    """O pedaço é o alvo. O primeiro do trecho aceita a unidade colada ("96MG/DL"),
    nunca outro número ("960") nem data ("22/10/2026")."""
    pedaco, alvo = pedaco.rstrip(".,:;"), alvo.rstrip(".,:;")
    if not alvo:
        return False
    if pedaco == alvo:
        return True
    return primeiro and pedaco.startswith(alvo) and (pedaco[len(alvo)].isalpha() or pedaco[len(alvo)] == "%")


def _trecho_na_linha(
    linha: layout_ocr.LinhaPosicionada, alvo: list[str], antes: str
) -> Optional[tuple[int, int]]:
    """
    Onde a sequência `alvo` (palavras normalizadas) está no texto original da
    linha. Se aparece mais de uma vez, vale a mesma ocorrência que a leitura
    usou: `antes` é o texto normalizado da linha até a posição lida, e conta
    quantas vezes o alvo já tinha aparecido.
    """
    if not alvo:
        return None
    pedacos = _pedacos(linha.texto)
    n = len(alvo)
    achados = [
        i for i in range(len(pedacos) - n + 1)
        if all(_casa(pedacos[i + j][0], alvo[j], j == 0) for j in range(n))
    ]
    if not achados:
        return None
    anteriores = sum(1 for t in antes.split() if _casa(t, alvo[0], True))
    i = achados[min(anteriores, len(achados) - 1)]
    return pedacos[i][1], pedacos[i + n - 1][2]


def _unidade_depois(p: Parametro, linha: layout_ocr.LinhaPosicionada, fim: int) -> int:
    """Estende o trecho do valor até a unidade, quando ela vem logo depois
    ("96" + "mg/dL"), para o destaque mostrar o resultado inteiro."""
    m = re.match(r"\s+(\S+)", linha.texto[fim:])
    if not m:
        return fim
    seguinte = normalizar(m.group(1))
    # Contagem: "/mm³", "céls/mm³", "mil/mm³", "mil".
    unidade = r"\S*/\S+|MIL|MM3" if p.milhar else p.unidade_rx
    if unidade and re.fullmatch(rf"(?:{unidade})[.,;]?", seguinte):
        return fim + m.end()
    return fim


def localizar_leitura(
    leitura: Leitura,
    norm: str,
    inicios: list[tuple[int, int]],
    linhas: dict[int, layout_ocr.LinhaPosicionada],
) -> Optional[dict[str, Any]]:
    """
    Página e caixas da leitura no PDF: o valor (com a unidade) e o nome do
    parâmetro, quando estão na mesma página. Sem caixa para a linha do valor
    (documento sem layout), None.
    """
    posicoes = [a for a, _ in inicios]

    def caixa(span: tuple[int, int], com_unidade: bool):
        k = bisect_right(posicoes, span[0]) - 1
        if k < 0:
            return None
        inicio_linha, indice = inicios[k]
        linha = linhas.get(indice)
        if linha is None:
            return None
        trecho = _trecho_na_linha(linha, norm[span[0]:span[1]].split(), norm[inicio_linha:span[0]])
        if trecho is None:
            # Não achou as palavras na linha original: destaca a linha inteira.
            return linha, linha.caixa
        a, b = trecho
        if com_unidade:
            b = _unidade_depois(PARAMETROS[leitura.chave], linha, b)
        return linha, layout_ocr.caixa_do_trecho(linha, a, b)

    valor = caixa(leitura.valor_em, True)
    if valor is None:
        return None
    linha_valor, caixa_valor = valor
    caixas = [layout_ocr.caixa_json(caixa_valor)]
    nome = caixa(leitura.nome_em, False)
    if nome is not None and nome[0].pagina == linha_valor.pagina and nome[1] != caixa_valor:
        caixas.append(layout_ocr.caixa_json(nome[1]))
    return {"pagina": linha_valor.pagina, "caixas": caixas}


# ---------------------------------------------------------------------------
# Classificação
# ---------------------------------------------------------------------------

def _fmt(n: Optional[float]) -> str:
    if n is None:
        return ""
    if n >= 1000:
        return f"{n:,.0f}".replace(",", ".")
    return (f"{n:.2f}".rstrip("0").rstrip(".")).replace(".", ",")


def texto_referencia(leitura: Optional[Leitura], chave: str) -> str:
    """A referência como a tela mostra: a do laudo no resultado em texto, as duas faixas quando o laudo separa por
    sexo e o documento não diz o sexo."""
    if leitura is not None and leitura.faixas_por_sexo and leitura.faixa is not None:
        homem, mulher = leitura.faixas_por_sexo
        return f"Homens: {texto_faixa(chave, homem)} · Mulheres: {texto_faixa(chave, mulher)}"
    if leitura is not None and leitura.referencia_texto and (PARAMETROS[chave].qualitativo or leitura.faixa is None
                                                              or chave == "ldl"
                                                              or PARAMETROS[chave].leitor == "ibe"):
        # Também o LDL com a meta por risco no lugar da faixa (`_metas_ldl_por_risco`).
        return leitura.referencia_texto
    return texto_faixa(chave, leitura.faixa if leitura else None)


def texto_faixa(chave: str, faixa: Optional[FaixaLaudo]) -> str:
    p = PARAMETROS[chave]
    if p.qualitativo:
        return p.normal_texto
    if faixa is None:
        return "faixa não identificada no laudo"
    un = f" {p.unidade}" if p.unidade else ""
    if faixa.minimo is not None and faixa.maximo is not None:
        return f"{_fmt(faixa.minimo)} a {_fmt(faixa.maximo)}{un}"
    if faixa.maximo is None:
        return f"a partir de {_fmt(faixa.minimo)}{un}"
    return f"{'abaixo de' if faixa.teto_exclusivo else 'até'} {_fmt(faixa.maximo)}{un}"


def classificar(leitura: Leitura) -> str:
    if leitura.situacao_corrigida:
        return leitura.situacao_corrigida
    p = PARAMETROS[leitura.chave]
    if p.sempre_normal:
        return NORMAL
    if p.linha:
        return _situacao_da_linha(leitura.valor_texto)
    if p.qualitativo:
        return NORMAL if leitura.valor_texto.startswith(_QUALITATIVO_NORMAL) else ALTERADO
    if leitura.valor is None and p.normal_sem_numero:
        return NORMAL if leitura.valor_texto.startswith(p.normal_sem_numero) else ALTERADO
    if leitura.faixas_por_sexo:
        homem, mulher = (classificar(replace(leitura, faixa=f, faixas_por_sexo=None)) for f in leitura.faixas_por_sexo)
        return homem if homem == mulher else DEPENDE_SEXO
    faixa = leitura.faixa
    if faixa is None:
        return SEM_REFERENCIA
    if faixa.maximo is not None and (leitura.valor > faixa.maximo or (faixa.teto_exclusivo and leitura.valor == faixa.maximo)):
        return ACIMA
    if faixa.minimo is not None and leitura.valor < faixa.minimo:
        return ABAIXO
    return NORMAL


def parametros_do_exame(exame: str) -> tuple[str, ...]:
    """Parâmetros que o exame do BRNET traz. Vazio = exame sem valor numérico
    (clínico, audiometria, raio-X) ou fora da lista."""
    nome = normalizar(exame).replace("-", " ")
    for rx, chaves in _EXAME_PARAMETROS:
        if rx.search(nome):
            return chaves
    return ()


def _parametros_lidos(
    chaves: tuple[str, ...],
    leituras: dict[str, Leitura],
    norm: str,
    inicios: list[tuple[int, int]],
    por_indice: dict[int, layout_ocr.LinhaPosicionada],
) -> list[dict[str, Any]]:
    """Os parâmetros de um exame com o valor lido e a situação de cada um."""
    parametros = []
    for k in chaves:
        p = PARAMETROS[k]
        lida = leituras.get(k)
        if lida is None and p.opcional:
            continue
        parametros.append({
            "chave": k,
            "nome": p.nome,
            "unidade": p.unidade,
            "valor": lida.valor if lida else None,
            "valor_texto": lida.valor_texto if lida else None,
            "valor_lido": lida.valor_lido if lida else None,
            "situacao_lida": lida.situacao_lida if lida else None,
            "referencia": texto_referencia(lida, k),
            "situacao": classificar(lida) if lida else SEM_RESULTADO,
            "localizacao": localizar_leitura(lida, norm, inicios, por_indice) if lida and por_indice else None,
        })
    if not parametros:
        # Exame só de opcionais (toxicológico) sem nada lido: uma linha avisando,
        # para não parecer exame sem resultado a ler ("Não se aplica").
        p = PARAMETROS[chaves[0]]
        parametros.append({
            "chave": f"{chaves[0]}_sem_leitura", "nome": "Resultado", "unidade": "", "valor": None,
            "valor_texto": None, "referencia": p.normal_texto, "situacao": SEM_RESULTADO, "localizacao": None,
        })
    return parametros


def avaliar_documento(
    markdown: str,
    tabela_comparacao: Iterable[dict[str, Any]],
    linhas: Optional[list[layout_ocr.LinhaPosicionada]] = None,
    correcoes: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """
    Para cada exame da Comparação Detalhada que tem parâmetro numérico, o valor
    lido de cada parâmetro e a situação. Exame faltante fica de fora: não há laudo
    para ler. A ordem é a da tabela.

    Com `linhas` (o layout do OCR já pareado com o markdown, ver `layout_ocr`),
    cada valor lido leva também `localizacao`: a página e as caixas do valor e
    do nome do parâmetro, para a checagem levar até ele no PDF.
    """
    leituras, norm, inicios = _ler(markdown or "", linhas=linhas, correcoes=correcoes)
    por_indice = {l.linha_markdown: l for l in linhas or []}
    itens = []
    for item in tabela_comparacao or []:
        if not isinstance(item, dict) or item.get("status") not in ("encontrado", "parcialmente_encontrado"):
            continue
        chaves = parametros_do_exame(item.get("exame") or "")
        if not chaves:
            continue
        itens.append({
            "exame": item.get("exame"),
            "parametros": _parametros_lidos(chaves, leituras, norm, inicios, por_indice),
        })
    return itens


def avaliar_faltantes(
    markdown: str,
    tabela_comparacao: Iterable[dict[str, Any]],
    linhas: Optional[list[layout_ocr.LinhaPosicionada]] = None,
    correcoes: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """
    Os exames que a Comparação deu como faltantes e que têm algum parâmetro com
    valor lido no laudo, com os parâmetros como em `avaliar_documento`. É a prova
    de `faltantes_encontrados`: o nome não casou, mas o resultado está no PDF.
    """
    faltantes = [i.get("exame") for i in tabela_comparacao or []
                 if isinstance(i, dict) and i.get("status") == "faltante" and i.get("exame")]
    if not faltantes:
        return []
    leituras, norm, inicios = _ler(markdown or "", linhas=linhas, correcoes=correcoes)
    por_indice = {l.linha_markdown: l for l in linhas or []}
    itens = []
    for exame in faltantes:
        chaves = parametros_do_exame(exame)
        if any(k in leituras for k in chaves):
            itens.append({"exame": exame, "parametros": _parametros_lidos(chaves, leituras, norm, inicios, por_indice)})
    return itens


def avaliar_pelo_documento(
    markdown: str,
    exames_do_pdf: Iterable[str],
    linhas: Optional[list[layout_ocr.LinhaPosicionada]] = None,
    correcoes: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """
    A mesma leitura sem a Comparação Detalhada: para o documento em que a
    consulta ao BRNET não trouxe exames (expedição já fechada, pedido não
    encontrado, BRNET fora do ar). Sem isso, o valor alterado estava no PDF e a
    checagem não mostrava nada.

    Os exames são os que o OCR achou no próprio PDF (`exams_ocr`). Cada
    parâmetro aparece uma vez só, no primeiro exame que o traz: "GLICEMIA DE
    JEJUM" e "GLICOSE" no mesmo documento são uma leitura só. Um valor lido
    cujo exame o OCR não listou entra com o nome do próprio parâmetro, para não
    se perder. Parâmetro sem valor lido nessa sobra fica de fora: aqui não há
    exame previsto que justifique o "Não lido".
    """
    leituras, norm, inicios = _ler(markdown or "", linhas=linhas, correcoes=correcoes)
    por_indice = {l.linha_markdown: l for l in linhas or []}
    itens = []
    vistos: set[str] = set()
    for exame in exames_do_pdf or []:
        if not isinstance(exame, str) or not exame.strip():
            continue
        chaves = tuple(k for k in parametros_do_exame(exame) if k not in vistos)
        if not chaves:
            continue
        vistos.update(chaves)
        itens.append({
            "exame": exame,
            "parametros": _parametros_lidos(chaves, leituras, norm, inicios, por_indice),
        })
    for k in PARAMETROS:
        if k in vistos or k not in leituras:
            continue
        itens.append({
            "exame": PARAMETROS[k].nome,
            "parametros": _parametros_lidos((k,), leituras, norm, inicios, por_indice),
        })
    return itens


def avaliar(
    markdown: str,
    tabela_comparacao: Iterable[dict[str, Any]],
    exames_do_pdf: Iterable[str],
    linhas: Optional[list[layout_ocr.LinhaPosicionada]] = None,
    correcoes: Optional[dict[str, Any]] = None,
) -> tuple[list[dict[str, Any]], str]:
    """
    A leitura do documento e de onde vieram os exames: `"brnet"` (Comparação
    Detalhada) ou, sem ela, `"documento"` (exames achados no próprio PDF). É a
    regra única para a checagem, a tela do médico e a alteração da conduta.
    """
    tabela = list(tabela_comparacao or [])
    if tabela:
        return avaliar_documento(markdown, tabela, linhas, correcoes), "brnet"
    return avaliar_pelo_documento(markdown, exames_do_pdf, linhas, correcoes), "documento"
