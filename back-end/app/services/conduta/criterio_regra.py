"""
Critério estruturado das regras de conduta por empresa (tela Administração › Regras de conduta, 09/12/2026).

Antes, a "Referência" era digitada ("ACIMA DE 350 mg/dL") e a comparação usava outra coisa: a `condicao` (migração
023), traduzida uma vez a partir do texto e invisível na tela. Editar a referência não mudava a comparação, e a regra
criada na tela nascia sem condição. Agora o critério é montado por seleção (campo, operador, valor) sobre este
catálogo, e a referência é o texto gerado a partir dele: o que o médico lê é o que o ProntuAI compara.

Formato da condição: o de `condicao_regra.py`. A tela monta sempre "grupos ligados por E, condições de cada grupo
ligadas por OU", que cobre as 148 condições da carga 023 (inclusive as 5 compostas).

- CAMPOS: o que o critério pode ler, com nome, unidade e, nos campos de texto, os valores possíveis. Só features que
  já vão ao ml-exams (e os `calc.*` de condicao_regra); nada do paciente.
- texto(condicao): a referência gerada ("PA sistólica a partir de 150 mmHg OU PA diastólica a partir de 100 mmHg").
- validar(condicao): campo do catálogo, operador do tipo dele e valor permitido; senão CriterioInvalido.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from app.services.conduta import condicao_regra

CriterioInvalido = condicao_regra.CondicaoInvalida

_SIM = [["sim", "presente"]]
_ACIMA_ABAIXO = [["acima", "acima da faixa do laudo"], ["abaixo", "abaixo da faixa do laudo"]]


def _n(id_: str, nome: str, grupo: str, unidade: str = "", snellen: bool = False) -> dict:
    return {"id": id_, "nome": nome, "grupo": grupo, "tipo": "numero", "unidade": unidade, "snellen": snellen}


def _l(id_: str, nome: str, grupo: str, valores: list) -> dict:
    return {"id": id_, "nome": nome, "grupo": grupo, "tipo": "lista", "valores": valores}


_LAB_VALOR = [
    ("glicemia__valor", "Glicemia", "mg/dL"), ("hba1c__valor", "Hemoglobina glicada", "%"),
    ("colesterol__valor", "Colesterol total", "mg/dL"), ("triglic__valor", "Triglicerídeos", "mg/dL"),
    ("ldl__valor", "LDL", "mg/dL"), ("hdl__valor", "HDL", "mg/dL"), ("creatinina__valor", "Creatinina", "mg/dL"),
    ("hemoglobina__valor", "Hemoglobina", "g/dL"), ("hematocrito__valor", "Hematócrito", "%"),
    ("eritrocitos__valor", "Eritrócitos", "milhões/mm³"), ("calc.leucocitos", "Leucócitos", "/mm³"),
    ("calc.plaquetas", "Plaquetas", "/mm³"), ("tgo__valor", "TGO", "U/L"), ("tgp__valor", "TGP", "U/L"),
    ("ggt__valor", "GGT", "U/L"),
]
_LAB_STATUS = [
    ("glicemia", "Glicemia"), ("hba1c", "Hemoglobina glicada"), ("colesterol", "Colesterol total"),
    ("triglic", "Triglicerídeos"), ("creatinina", "Creatinina"), ("hemoglobina", "Hemoglobina"),
    ("leucocitos", "Leucócitos"), ("plaquetas", "Plaquetas"), ("tgo", "TGO"), ("tgp", "TGP"), ("ggt", "GGT"),
]
_TOX = ["anfetaminas", "barbituricos", "benzodiazepinicos", "cocaina", "fenciclidina", "maconha", "mdma", "metadona",
        "metanfetamina", "morfina", "opiaceos", "triciclicos"]
_ACHADOS_ECG = {
    "arritmia_outra": "outra arritmia", "arritmia_sinusal": "arritmia sinusal", "bloqueio_av": "bloqueio AV",
    "bloqueio_ramo_direito": "bloqueio de ramo direito", "bloqueio_ramo_esquerdo": "bloqueio de ramo esquerdo",
    "bradicardia": "bradicardia", "desvio_eixo": "desvio de eixo", "disturbio_conducao": "distúrbio de condução",
    "extrassistole": "extrassístole", "fibrilacao_flutter": "fibrilação ou flutter", "hemibloqueio": "hemibloqueio",
    "isquemia_area_inativa": "isquemia ou área inativa", "pre_excitacao": "pré-excitação",
    "qt_longo": "QT longo", "repolarizacao": "alteração da repolarização", "sobrecarga": "sobrecarga",
    "taquicardia": "taquicardia",
}
_ACHADOS_RX_COLUNA = {
    "alteracao_curvatura": "alteração de curvatura", "anomalia_transicao": "anomalia de transição",
    "degenerativa": "alteração degenerativa", "discopatia": "discopatia", "escoliose": "escoliose",
    "espondilolistese": "listese (espondilolistese)", "fratura": "fratura", "osteofitos": "osteófitos",
    "schmorl_esclerose": "nódulo de Schmorl ou esclerose",
}
_ACHADOS_RX_TORAX = {
    "alteracao_ossea": "alteração óssea", "aorta": "alteração da aorta", "atelectasia": "atelectasia",
    "bronquite_bronquiectasia": "bronquite ou bronquiectasia", "cardiomegalia": "cardiomegalia", "derrame": "derrame",
    "enfisema": "enfisema", "espessamento_pleural": "espessamento pleural", "granuloma": "granuloma",
    "nodulo": "nódulo", "opacidade": "opacidade", "sequela_fibrose": "sequela ou fibrose",
}
_FICHA = {
    "ficha_cirurgia_ha_menos_de_4_meses": "Cirurgia há menos de 4 meses", "ficha_uso_drogas": "Uso de drogas",
    "ficha_etilismo": "Etilismo", "ficha_tabagismo": "Tabagismo", "ficha_exame_romberg_positivo": "Romberg positivo",
    "ficha_exame_sinais_uso_substancia": "Sinais de uso de substância", "ficha_afastamento_inss": "Afastamento pelo INSS",
    "ficha_acidente_trabalho": "Acidente de trabalho",
}
_DOENCAS = ["anemia", "cancer", "cardiopatia", "cronica", "diabetes", "diabetes_insulinodependente", "dislipidemia",
            "epilepsia_convulsao", "fobia_altura_ou_confinamento", "gestacao", "hernia", "hipertensao",
            "insuficiencia_renal_cronica", "labirintite_vertigem", "lactante", "neurologica", "obesidade",
            "respiratoria", "tireoide", "transtorno_psiquiatrico", "visao_monocular"]
_NOME_DOENCA = {"cancer": "câncer", "cronica": "doença crônica", "diabetes_insulinodependente": "diabetes insulinodependente",
                "epilepsia_convulsao": "epilepsia ou convulsão", "fobia_altura_ou_confinamento": "fobia de altura ou confinamento",
                "gestacao": "gestação", "hernia": "hérnia", "hipertensao": "hipertensão",
                "insuficiencia_renal_cronica": "insuficiência renal crônica", "labirintite_vertigem": "labirintite ou vertigem",
                "neurologica": "doença neurológica", "respiratoria": "doença respiratória", "tireoide": "doença da tireoide",
                "transtorno_psiquiatrico": "transtorno psiquiátrico", "visao_monocular": "visão monocular"}
_MEDICAMENTOS = {"anti_hipertensivo": "anti-hipertensivo", "antiagregante": "antiagregante", "anticoagulante": "anticoagulante",
                 "anticonvulsivante": "anticonvulsivante", "antidiabetico_oral": "antidiabético oral",
                 "hipolipemiante": "hipolipemiante", "imunossupressor_quimioterapico": "imunossupressor ou quimioterápico",
                 "insulina": "insulina", "levotiroxina": "levotiroxina", "opioide": "opioide", "psicotropico": "psicotrópico",
                 "sedativo_benzodiazepinico": "sedativo ou benzodiazepínico"}

CAMPOS: list[dict] = [
    _n("ficha_pa_sistolica", "PA sistólica", "Sinais vitais e medidas", "mmHg"),
    _n("ficha_pa_diastolica", "PA diastólica", "Sinais vitais e medidas", "mmHg"),
    _n("calc.imc", "IMC", "Sinais vitais e medidas", "kg/m²"),
    _n("ficha_peso", "Peso", "Sinais vitais e medidas", "kg"),
    _n("ficha_circ_abdominal", "Circunferência abdominal", "Sinais vitais e medidas", "cm"),
    *[_n(i, n, "Laboratório: valor", u) for i, n, u in _LAB_VALOR],
    *[{**_l(f"{k}__status", f"{n} (pela faixa do laudo)", "Laboratório: pela faixa do laudo", _ACIMA_ABAIXO), "curto": n}
      for k, n in _LAB_STATUS],
    *[_l(f"tox_{k}__status", f"Toxicológico: {k}", "Toxicológico", [["alterado", "positivo"]]) for k in _TOX],
    _n("calc.av_pior_olho", "Acuidade visual, pior olho", "Acuidade visual", snellen=True),
    _n("calc.av_melhor_olho", "Acuidade visual, melhor olho", "Acuidade visual", snellen=True),
    _l("senso_cromatico__conclusao", "Senso cromático", "Acuidade visual", [["alterado", "alterado"]]),
    _l("audiometria__tipo", "Audiometria: tipo de perda", "Audiometria",
       [["pair", "PAIR"], ["neurossensorial_outra", "neurossensorial"], ["condutiva", "condutiva"], ["mista", "mista"]]),
    _l("audiometria__grau", "Audiometria: grau", "Audiometria",
       [["leve", "leve"], ["moderada", "moderado"], ["severa", "severo"], ["profunda", "profundo"]]),
    _l("audiometria__lado", "Audiometria: lado", "Audiometria", [["bilateral", "bilateral"], ["od", "orelha direita"], ["oe", "orelha esquerda"]]),
    _l("audiometria__agravamento", "Audiometria: agravamento", "Audiometria", [["sim", "sim"]]),
    _l("espirometria__padrao", "Espirometria: padrão", "Espirometria",
       [["obstrutivo", "obstrutivo"], ["restritivo", "restritivo"], ["misto", "misto"]]),
    _l("espirometria__grau", "Espirometria: grau", "Espirometria", [["leve", "leve"], ["moderado", "moderado"], ["grave", "grave"]]),
    *[_l(f"ecg_achado_{k}", f"ECG: {n}", "Achados do ECG", _SIM) for k, n in _ACHADOS_ECG.items()],
    _l("teste_ergometrico__conclusao", "Teste ergométrico: conclusão", "Teste ergométrico",
       [["isquemia", "isquemia"], ["arritmia", "arritmia"], ["ineficaz", "ineficaz"], ["alterado_outro", "outra alteração"]]),
    _l("teste_ergometrico__resposta_pressorica", "Teste ergométrico: resposta pressórica", "Teste ergométrico",
       [["hipertensiva", "hipertensiva"], ["hipotensiva", "hipotensiva"]]),
    _l("eeg__conclusao", "EEG: conclusão", "EEG", [["alterado", "alterado"]]),
    _l("eeg__tipo", "EEG: tipo", "EEG", [["epileptiforme", "epileptiforme"], ["lentificacao", "lentificação"], ["inespecifico", "inespecífico"]]),
    *[_l(f"rx_coluna_achado_{k}", f"RX de coluna: {n}", "Achados do RX de coluna", _SIM) for k, n in _ACHADOS_RX_COLUNA.items()],
    *[_l(f"rx_torax_achado_{k}", f"RX de tórax: {n}", "Achados do RX de tórax", _SIM) for k, n in _ACHADOS_RX_TORAX.items()],
    _l("avaliacao_odontologica__resultado", "Avaliação odontológica", "Avaliações",
       [["inapto", "inapto"], ["apto_com_restricao", "apto com restrição"]]),
    _l("avaliacao_psicologica__resultado", "Avaliação psicológica", "Avaliações",
       [["desfavoravel", "desfavorável"], ["favoravel_com_ressalva", "favorável com ressalva"]]),
    _l("avaliacao_psicossocial__resultado", "Avaliação psicossocial", "Avaliações",
       [["desfavoravel", "desfavorável"], ["favoravel_com_ressalva", "favorável com ressalva"]]),
    *[_l(f"ficha_doenca_{k}", f"Ficha: {_NOME_DOENCA.get(k, k.replace('_', ' '))}", "Ficha médica", [["sim", "sim"]])
      for k in _DOENCAS],
    *[_l(f"ficha_medicamento_{k}", f"Ficha: usa {n}", "Ficha médica", [["sim", "sim"]]) for k, n in _MEDICAMENTOS.items()],
    *[_l(k, f"Ficha: {n.lower()}", "Ficha médica", [["sim", "sim"]]) for k, n in _FICHA.items()],
]
POR_ID: dict[str, dict] = {c["id"]: c for c in CAMPOS}

OPERADORES = {"numero": [[">", "acima de"], [">=", "a partir de"], ["<", "abaixo de"], ["<=", "até"]],
              "lista": [["==", "é"], ["!=", "não é"]]}
_NOME_OP = dict(OPERADORES["numero"] + OPERADORES["lista"])


# ---------------------------------------------------------------------------
# Texto gerado
# ---------------------------------------------------------------------------

def _numero(valor: Any) -> str:
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return f"{valor:,}".replace(",", "X").replace(".", ",").replace("X", ".") if isinstance(valor, (int, float)) else str(valor)


def _valor(campo: dict, valor: Any) -> str:
    if campo.get("snellen"):
        return f"20/{_numero(valor)}"
    return _numero(valor) + (f" {campo['unidade']}" if campo.get("unidade") else "")


def _folha(f: dict) -> str:
    campo = POR_ID.get(f["campo"]) or {"nome": f["campo"], "tipo": "numero"}
    op, valor = f["op"], f["valor"]
    if campo["tipo"] == "lista":
        nomes = dict(campo["valores"])
        valores = valor if isinstance(valor, list) else [valor]
        lidos = " ou ".join(nomes.get(v, str(v)) for v in valores)
        if [v for v, _ in campo["valores"]] == ["sim"]:
            return campo["nome"] if op != "!=" else f"{campo['nome']}: não"
        if campo.get("curto"):  # "TGO acima da faixa do laudo"
            return f"{campo['curto']} {'não ' if op == '!=' else ''}{lidos}"
        return f"{campo['nome']} {'não é' if op == '!=' else 'é'} {lidos}"
    return f"{campo['nome']} {_NOME_OP.get(op, op)} {_valor(campo, valor)}"


def _entre(partes: list) -> Optional[str]:
    """Duas folhas do mesmo campo, ">= a" e "<= b": "Glicemia entre 100 e 150 mg/dL"."""
    if len(partes) != 2 or not all("campo" in p for p in partes) or partes[0]["campo"] != partes[1]["campo"]:
        return None
    ops = {p["op"]: p["valor"] for p in partes}
    if set(ops) != {">=", "<="}:
        return None
    campo = POR_ID.get(partes[0]["campo"])
    if not campo or campo["tipo"] != "numero":
        return None
    return f"{campo['nome']} entre {_valor({**campo, 'unidade': ''}, ops['>='])} e {_valor(campo, ops['<='])}"


def texto(condicao: Optional[dict], _dentro: bool = False) -> str:
    if not condicao:
        return ""
    if "campo" in condicao:
        return _folha(condicao)
    chave = "todas" if "todas" in condicao else "qualquer"
    partes = condicao[chave]
    if chave == "todas":
        # "entre": as duas folhas do mesmo campo viram um pedaço só, onde estiverem no "todas".
        usadas: set[int] = set()
        pedacos = []
        for i, p in enumerate(partes):
            if i in usadas:
                continue
            par = next((j for j in range(i + 1, len(partes)) if j not in usadas and _entre([p, partes[j]])), None)
            if par is not None:
                usadas.add(par)
                pedacos.append(_entre([p, partes[par]]))
            else:
                pedacos.append(texto(p, True))
    else:
        # "Padrão é obstrutivo ou misto": o mesmo campo de texto com "é" em várias linhas do OU vira um pedaço só,
        # como a tela escreve (criterio-editor.tsx, textoGrupos).
        if (len(partes) > 1 and all("campo" in p and p["op"] == "==" for p in partes)
                and len({p["campo"] for p in partes}) == 1 and POR_ID.get(partes[0]["campo"], {}).get("tipo") == "lista"):
            return _folha({"campo": partes[0]["campo"], "op": "em", "valor": [p["valor"] for p in partes]})
        pedacos = [texto(p, True) for p in partes]
    juntado = (" E " if chave == "todas" else " OU ").join(pedacos)
    return f"({juntado})" if _dentro and len(pedacos) > 1 else juntado


# ---------------------------------------------------------------------------
# Validação
# ---------------------------------------------------------------------------

def _validar_folha(f: dict) -> None:
    campo = POR_ID.get(f.get("campo"))
    if campo is None:
        raise CriterioInvalido(f"Campo fora do catálogo: {f.get('campo')}")
    op, valor = f.get("op"), f.get("valor")
    if campo["tipo"] == "numero":
        if op not in dict(OPERADORES["numero"]):
            raise CriterioInvalido(f"Operador {op} não vale para {campo['nome']}")
        if isinstance(valor, bool) or not isinstance(valor, (int, float)):
            raise CriterioInvalido(f"{campo['nome']} precisa de um número")
        return
    permitidos = {v for v, _ in campo["valores"]}
    valores = valor if op == "em" else [valor]
    if op not in ("==", "!=", "em") or not isinstance(valores, list) or not valores:
        raise CriterioInvalido(f"Operador {op} não vale para {campo['nome']}")
    fora = [v for v in valores if v not in permitidos]
    if fora:
        raise CriterioInvalido(f"Valor {fora[0]} não vale para {campo['nome']}")


def validar(condicao: Any) -> Optional[dict]:
    """A condição como vai ao banco, ou None (regra sem critério). CriterioInvalido se não fecha."""
    if condicao is None:
        return None
    condicao_regra.validar(condicao)

    def folhas(c: dict) -> list[dict]:
        if "campo" in c:
            return [c]
        return [f for s in c.get("todas", c.get("qualquer", [])) for f in folhas(s)]

    for f in folhas(condicao):
        _validar_folha(f)
    return json.loads(json.dumps(condicao))


# ---------------------------------------------------------------------------
# Regra manual: o achado que ela cobre (regras_manuais[].campos do contrato v6)
# ---------------------------------------------------------------------------

_FEATURES_POR_EXAME = Path(__file__).resolve().parent / "features_por_exame.json"
_EXAMES_DE_LAUDO = {"audiometria": "Audiometria", "ecg": "Eletrocardiograma", "rx_coluna": "RX de coluna",
                    "rx_torax": "RX de tórax", "espirometria": "Espirometria", "acuidade_visual": "Acuidade visual",
                    "teste_ergometrico": "Teste ergométrico", "eeg": "EEG", "avaliacao_odontologica": "Avaliação odontológica",
                    "avaliacao_psicologica": "Avaliação psicológica", "avaliacao_psicossocial": "Avaliação psicossocial"}


@lru_cache(maxsize=1)
def features_validas() -> frozenset[str]:
    grupos = json.loads(_FEATURES_POR_EXAME.read_text(encoding="utf-8"))["grupos"]
    return frozenset(f for fs in grupos.values() for f in fs) | frozenset(c["id"] for c in CAMPOS if not c["id"].startswith("calc."))


@lru_cache(maxsize=1)
def achados_manuais() -> list[dict]:
    """Opções da regra manual: o exame de laudo inteiro ou um achado dele, com as features que o ml-exams lê."""
    grupos = json.loads(_FEATURES_POR_EXAME.read_text(encoding="utf-8"))["grupos"]
    saida = [{"id": f"exame:{k}", "nome": f"{n} (exame inteiro)", "campos": list(grupos[k])}
             for k, n in _EXAMES_DE_LAUDO.items() if k in grupos]
    saida += [{"id": c["id"], "nome": c["nome"], "campos": [c["id"]]} for c in CAMPOS
              if c["tipo"] == "lista" and c["grupo"] not in ("Laboratório: pela faixa do laudo", "Toxicológico")
              and c["id"] in features_validas()]
    return saida


def validar_campos_manuais(campos: Any) -> Optional[list[str]]:
    """None = pelo nome do exame (como antes); [] = só alerta, sem campo; senão features que existem."""
    if campos is None:
        return None
    if not isinstance(campos, list) or not all(isinstance(c, str) for c in campos):
        raise CriterioInvalido("campos_manuais precisa ser uma lista de campos")
    fora = [c for c in campos if c not in features_validas()]
    if fora:
        raise CriterioInvalido(f"Campo desconhecido: {fora[0]}")
    return list(dict.fromkeys(campos))


# As atividades críticas que a extração lê (montar_features.ATIVIDADES), com o nome da tela.
ATIVIDADES = [["nr_10", "NR-10 (eletricidade)"], ["nr_30", "NR-30 (aquaviário)"], ["nr_33", "NR-33 (espaço confinado)"],
              ["nr_35", "NR-35 (altura)"], ["nr_37", "NR-37 (plataforma)"], ["condutor_ab", "Condutor A/B"],
              ["condutor_cde", "Condutor C/D/E"], ["operador_equipamento_pesado", "Operador de equipamento pesado"]]


def validar_atividades(valor: Any) -> Optional[list[str]]:
    """None ou lista vazia = qualquer atividade."""
    if valor is None:
        return None
    if not isinstance(valor, list):
        raise CriterioInvalido("atividades precisa ser uma lista")
    validas = [a for a, _ in ATIVIDADES]
    fora = [a for a in valor if a not in validas]
    if fora:
        raise CriterioInvalido(f"Atividade desconhecida: {fora[0]}")
    return [a for a in validas if a in valor] or None


def catalogo() -> dict:
    """O que a tela precisa para montar o critério, sem nada do paciente."""
    return {"campos": CAMPOS, "operadores": OPERADORES, "atividades": ATIVIDADES, "achados_manuais": achados_manuais()}
