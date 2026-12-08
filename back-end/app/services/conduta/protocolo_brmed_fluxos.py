"""
Protocolo BR MED de avaliação médica (versão 08/01/2026) aplicado às features do documento.

Fonte: o artifact "Conduta ASO por Empresa", aba "Empresas com coordenação BR MED", com os 20 achados do botão
"Adicionar exame ou achado". Cada achado tem duas partes:

- `_av_<achado>(respostas, contexto, limites)`: tradução linha a linha do `eval` do artifact, com as mesmas
  perguntas, desfechos, textos, especialidade, orientações e notas. Os números do protocolo vêm dos limites da tela
  (conduta_protocolo_parametros; o padrão é a carga migrations/022_protocolo_brmed.json). Conferida em 08/12/2026 contra 60.000 casos sorteados e
  avaliados pelo JavaScript do próprio artifact (3.000 por achado): desfecho, texto, especialidade, orientações e
  notas iguais em todos.
- `_le_<achado>(features, contexto)`: responde às perguntas do artifact com o que a extração leu. O que a extração
  não lê vira premissa, registrada em `protocolo_premissas` (as mesmas do ml-exams, exam/protocolo_brmed.py):
    * correlação clínica (laboratório, espirometria, RX): sem correlação;
    * sintomas (glicemia e urina do demissional, EAS): assintomático, sem risco de quadro agudo;
    * nexo da audiometria fora do admissional: agravamento aguardando a avaliação de nexo (o protocolo dá apto);
    * quadro de Hb e plaquetas no demissional: agudo (avaliar individualmente);
    * visão de perto: atinge J3; binocular: não informada; tempo de perda visual: não informado;
    * hérnia: não encarcerada e função com esforço físico; tamanho e dor não são lidos (faltam dados);
    * diabetes, insulina, hipertensão e visão monocular: o que a ficha diz; sem ficha, "não".
  Exame normal fecha o achado como apto antes do artifact (o médico não adicionaria o achado).

Desfechos (iguais ao artifact, mais "na"): apto, enc (apto + encaminhamento), avaliar, indef (não previsto),
falta (faltam dados), pend (pendência: ASO retido + encaminhamento), inapto; "na" = o achado não se aplica ao
documento (exame ausente ou sem o valor que o achado exige). O pior achado decide.

Cópia de `exam/protocolo_artifact.py` do ml-exams (conduta_treino/ml-exams-a1), o mesmo código que gerou o gabarito
`protocolo_brmed_variacoes` entregue ao Breno: mude os dois juntos. Aqui ele serve ao contrato v2 do ml-exams
(`particularidades`): o ProntuAI avalia o protocolo e manda só os achados que não liberam. Usado quando o documento
não é de nenhuma empresa com regra própria (empresa_documento.py).
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional

from pathlib import Path

# Padrão dos limites = carga da migração 022 (a mesma da tela): um limite só sai do padrão pelo banco.
_SEMENTE = Path(__file__).resolve().parents[3] / "migrations" / "022_protocolo_brmed.json"
PARAMETROS_PADRAO = {p["chave"]: p["padrao"] for p in json.loads(_SEMENTE.read_text(encoding="utf-8"))["parametros"]}

VERSAO_PROTOCOLO = "BRMED-2026-01-08"

# Gravidade do artifact (SEV), mais "na" para o achado que não se aplica.
SEV = {"na": 0, "apto": 1, "enc": 2, "avaliar": 3, "indef": 3, "falta": 4, "pend": 5, "inapto": 6}
ENCAMINHA = ("enc", "pend", "inapto")
NAO_LIBERA = ("enc", "avaliar", "indef", "falta", "pend", "inapto")

TIPO = {"admissional": "ADM", "periodico": "PER", "demissional": "DEM", "mudanca_risco": "MR",
        "retorno_trabalho": "RT"}  # não informado = periódico (premissa)
ATIVIDADES = {"nr10": "atividade_nr_10", "nr30": "atividade_nr_30", "nr33": "atividade_nr_33",
              "nr35": "atividade_nr_35", "nr37": "atividade_nr_37", "condAB": "atividade_condutor_ab",
              "condCDE": "atividade_condutor_cde", "empilh": "atividade_operador_equipamento_pesado"}

# Exame laboratorial (achado "lab" do artifact). A tela separa a bioquímica do hemograma em dois achados.
LAB_BIOQUIMICA = {
    "colesterol": ("endocrinologia", "clinica_medica", "cardiologia"),
    "hdl": ("endocrinologia", "clinica_medica", "cardiologia"),
    "ldl": ("endocrinologia", "clinica_medica", "cardiologia"),
    "triglic": ("endocrinologia", "clinica_medica", "cardiologia"),
    "creatinina": ("clinica_medica", "nefrologia"),
    "ureia": ("clinica_medica", "nefrologia"),
    "tgo": ("clinica_medica", "gastroenterologia", "hepatologia"),
    "tgp": ("clinica_medica", "gastroenterologia", "hepatologia"),
    "ggt": ("clinica_medica", "gastroenterologia", "hepatologia"),
    "bilirrubina": ("clinica_medica", "gastroenterologia", "hepatologia"),
    "fosfatase_alcalina": ("clinica_medica", "gastroenterologia", "hepatologia"),
    "tsh": ("endocrinologia",),
    "vdrl": ("infectologia", "clinica_medica"),
    "sangue_oculto": ("gastroenterologia", "clinica_medica"),
}
LAB_HEMOGRAMA = ("leucocitos", "eritrocitos", "hematocrito", "vcm", "hcm", "chcm", "rdw", "vpm", "bastonetes",
                 "segmentados", "neutrofilos", "eosinofilos", "basofilos", "linfocitos", "monocitos")

# Achados na ordem do artifact (lab_hemograma é a metade "hemograma" do achado laboratorial).
ACHADOS = ("audio", "ecg", "te", "eeg", "lab", "lab_hemograma", "hb", "plq", "gli", "hba1c", "quim", "pa", "espiro",
           "rxcol", "rxtx", "av", "menst", "imc", "epf", "eas", "hernia")

# Especialidade do artifact → códigos de especialidade do ml-exams. "especialista" depende do achado.
_ESPECIALIDADE = {
    "cardiologista": ("cardiologia",), "neurologista": ("neurologia",), "pneumologista": ("pneumologia",),
    "ortopedista": ("ortopedia",), "oftalmologista": ("oftalmologia",), "otorrinolaringologista": ("otorrinolaringologia",),
    "clínico geral": ("clinica_medica",), "clínico geral ou endocrinologista": ("clinica_medica", "endocrinologia"),
    "clínico geral ou cardiologista": ("clinica_medica", "cardiologia"), "cirurgião": ("cirurgia_geral",),
}
_ESPECIALISTA = {"lab_hemograma": ("clinica_medica", "hematologia"), "hb": ("clinica_medica", "hematologia"),
                 "eas": ("urologia", "nefrologia", "clinica_medica")}


def limites_padrao() -> dict[str, float]:
    """Os limites do protocolo de 08/01/2026 (padrão da tela do ProntuAI e do exam.protocolo_brmed do ml-exams)."""
    return {k: float(v) for k, v in PARAMETROS_PADRAO.items()}


# ---------------------------------------------------------------------------
# Resultado e contexto (R, FALTA e has/isAC do artifact)
# ---------------------------------------------------------------------------

@dataclass
class Resultado:
    res: str
    why: str
    esp: Optional[str] = None
    extras: list[str] = field(default_factory=list)
    notas: list[str] = field(default_factory=list)


def R(res: str, why: str, esp: Optional[str] = None, extras: Iterable[str] = (), notas: Iterable[str] = ()) -> Resultado:
    return Resultado(res, why, esp, list(extras), list(notas))


def FALTA(why: Optional[str] = None) -> Resultado:
    return R("falta", why or "Preencha os campos para ver a conduta.")


@dataclass(frozen=True)
class Contexto:
    tipo: str                      # ADM, PER, MR, RT ou DEM
    ac: frozenset = frozenset()    # atividades críticas da função (chaves de ATIVIDADES)

    def tem(self, *atividades: str) -> bool:
        return any(a in self.ac for a in atividades)

    @property
    def critica(self) -> bool:
        return bool(self.ac)

    @property
    def grupo(self) -> str:
        return "atividade crítica" if self.critica else "NR-7 sem atividades críticas"


def _n(valor: Any) -> Optional[float]:
    """nv() do artifact: vazio ou não numérico = None."""
    if valor is None or valor == "" or isinstance(valor, bool):
        return None
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(numero) else numero


def _js(numero: float) -> str:
    """Número como o artifact imprime num template (9.5, 10)."""
    return str(int(numero)) if float(numero).is_integer() else repr(float(numero))


def _br(numero: float, casas: int = 1) -> str:
    """Número no formato pt-BR (80.000; 5,7)."""
    if float(numero).is_integer():
        return f"{int(numero):,}".replace(",", ".")
    texto = f"{numero:,.{casas}f}".rstrip("0").rstrip(".")
    return texto.replace(",", "§").replace(".", ",").replace("§", ".")


def _br1(numero: float) -> str:
    """Número com uma casa decimal, vírgula (7,0)."""
    return f"{numero:.1f}".replace(".", ",")


# ---------------------------------------------------------------------------
# Os 20 achados do artifact (eval), com os limites da tela
# ---------------------------------------------------------------------------

def _av_audio(a, c: Contexto, p) -> Resultado:
    if c.tipo == "ADM":
        if not a.get("grau"):
            return FALTA()
        if a["grau"] == "nao":
            return R("apto", "Sem perda auditiva.")
        extras = ["Preencher o termo de ciência da perda auditiva"]
        notas = ["Atenção às perdas nas frequências de 500 a 4000 Hz, que abrangem a fala."]
        if not c.critica:
            if not a.get("padrao"):
                return FALTA("Informe o padrão da perda.")
            if a["padrao"] == "atip":
                return R("enc", "Admissional, NR-7 sem atividades críticas, perda atípica.", "otorrinolaringologista",
                         extras, notas)
            return R("apto", "Admissional, NR-7 sem atividades críticas: qualquer perda auditiva é apta.", None,
                     extras, notas)
        if a["grau"] == "sp":
            return R("pend", "Admissional em atividade crítica com perda severa/profunda.", "otorrinolaringologista",
                     extras, notas)
        r = R("apto", "Admissional em atividade crítica com perda leve/moderada.", None, extras, notas)
        if a.get("padrao") == "atip":
            r.notas.append("O protocolo não define conduta para padrão atípico em atividade crítica. "
                           "Considere encaminhar ao otorrino.")
        return r
    if not a.get("perda"):
        return FALTA()
    if a["perda"] == "nao":
        return R("apto", "Sem perda auditiva.")
    if not a.get("comp"):
        return FALTA("Compare com o exame de referência.")
    if a["comp"] == "estavel":
        return R("apto", "Perda estável em relação ao exame de referência.")
    ex = ["Informar o setor de ST da empresa para avaliação de nexo causal"]
    if a.get("nexo") == "ausente":
        return R("enc", "Desencadeamento/agravamento sem nexo ocupacional.", "otorrinolaringologista", ex)
    if a.get("nexo") == "presente":
        return R("apto", "Desencadeamento/agravamento com nexo ocupacional.", None,
                 [*ex, "Recomendar à empresa a emissão da CAT"])
    return R("apto", "Desencadeamento/agravamento. Conduta final depende da avaliação de nexo (ambos os caminhos "
                     "são aptos).", None, ex)


def _av_ecg(a, c, p) -> Resultado:
    n = ["Se alterado, comparar com o ECG anterior, caso haja histórico na BR MED."]
    if not a.get("r"):
        return FALTA()
    if a["r"] == "normal":
        return R("apto", "ECG normal.")
    if a["r"] == "benigno":
        return R("enc", "Arritmia benigna.", "cardiologista", notas=n)
    return R("pend", "Alteração de risco no ECG.", "cardiologista", notas=n)


def _av_te(a, c, p) -> Resultado:
    n = ["Se alterado, comparar com o exame anterior, caso haja histórico na BR MED."]
    if not a.get("r"):
        return FALTA()
    if a["r"] == "normal":
        return R("apto", "Teste ergométrico normal.")
    if a["r"] == "brando":
        return R("enc", "Alteração branda.", "cardiologista", notas=n)
    return R("pend", "Alteração de risco no teste ergométrico.", "cardiologista", notas=n)


def _av_eeg(a, c, p) -> Resultado:
    if not a.get("r"):
        return FALTA()
    return R("apto", "EEG normal.") if a["r"] == "normal" else R("pend", "EEG alterado.", "neurologista")


def _av_lab(a, c, p) -> Resultado:
    if not a.get("faixa"):
        return FALTA()
    if a["faixa"] == "dentro":
        return R("apto", "Dentro da referência.")
    if a["faixa"] == "mais2":
        return R("pend", "Admissional com resultado acima de 2x o valor de referência.", "especialista")
    if not a.get("cor"):
        return FALTA("Informe se há correlação clínica.")
    if a["cor"] == "sim":
        return R("pend", "Alterado com correlação clínica.", "especialista")
    return R("enc", "Alterado sem correlação clínica.", "especialista")


def _av_hb(a, c, p) -> Resultado:
    if c.tipo == "DEM":
        if not a.get("q"):
            return FALTA()
        if a["q"] == "pre":
            return R("apto", "Demissional, anemia pré-existente.")
        return R("avaliar", "Demissional, quadro agudo.", notas=[
            "Em anemias moderadas/severas, considerar condições crônicas (pós-bariátrica, anemia falciforme, "
            "talassemia, doença crônica)."])
    hb = _n(a.get("hb"))
    if hb is None:
        return FALTA("Informe a hemoglobina.")
    m = p["hb.minimo_encaminhar"]
    if c.tipo == "ADM":
        if hb >= m:
            return R("enc", f"Admissional, Hb {_js(hb)} g/dL (≥ {_br(m)}).", "clínico geral")
        return R("pend", f"Admissional, Hb {_js(hb)} g/dL (< {_br(m)}).", "clínico geral")
    if hb >= m:
        return R("enc", f"Hb {_js(hb)} g/dL (≥ {_br(m)}).", "especialista")
    if c.critica:
        return R("pend", f"Hb {_js(hb)} g/dL (< {_br(m)}) em atividade crítica.", "clínico geral")
    return R("enc", f"Hb {_js(hb)} g/dL (< {_br(m)}), NR-7 sem atividades críticas.", "clínico geral")


def _av_plq(a, c, p) -> Resultado:
    if c.tipo == "DEM":
        if not a.get("q"):
            return FALTA()
        if a["q"] == "pre":
            return R("apto", "Demissional, plaquetopenia pré-existente.")
        return R("avaliar", "Demissional, quadro agudo.", notas=[
            "Considerar condições crônicas (hepatopatias, medicações).",
            "Considerar confirmação laboratorial se não houver histórico de alteração."])
    v = _n(a.get("plq"))
    if v is None:
        return FALTA("Informe a contagem de plaquetas.")
    lim = p["plq.minimo_atividade_critica"] if c.critica else p["plq.minimo_geral"]
    if v >= lim:
        return R("enc", f"{_br(v)}/µL (≥ {_br(lim)}, {c.grupo}).", "clínico geral")
    return R("pend", f"{_br(v)}/µL (< {_br(lim)}, {c.grupo}).", "clínico geral")


def _av_gli(a, c, p) -> Resultado:
    if c.tipo == "DEM":
        if not a.get("sint"):
            return FALTA()
        if a["sint"] == "assint":
            return R("apto", "Demissional, paciente assintomático: apto com orientações.",
                     extras=["Orientar o trabalhador"])
        return R("indef", "Demissional sintomático não está previsto no protocolo.")
    v = _n(a.get("v"))
    if v is None or not a.get("dm") or not a.get("ins"):
        return FALTA("Informe glicemia, tratamento e uso de insulina.")
    notas = []
    if a["ins"] == "sim" and c.tem("nr30", "nr37"):
        notas.append("Avaliar com critério a liberação de insulinodependentes para offshore (NR-30/NR-37): várias "
                     "operadoras restringem o embarque.")
    esp = "clínico geral ou endocrinologista"
    if a["ins"] == "sim" and c.tem("nr33", "nr35"):
        return R("inapto", "Insulinodependente: inapto para NR-33 e NR-35.", esp, notas=notas)
    dm = a["dm"] == "sim"
    normal, sem_ac = p["gli.normal_abaixo"], p["gli.sem_ac_encaminhar_abaixo"]
    ac_ate, ac_pend = p["gli.ac_encaminhar_ate"], p["gli.ac_pendencia_acima"]
    g = f"Glicemia {_js(v)} mg/dL"
    if v < normal and not dm:
        return R("apto", f"{g}, dentro da normalidade.", notas=notas)
    if not c.critica:
        if v < sem_ac:
            return R("enc", f"{g} (< {_br(sem_ac)}), NR-7 sem atividades críticas.", esp, notas=notas)
        return R("indef", f"{g} (≥ {_br(sem_ac)}) em NR-7 sem atividades críticas não está prevista no protocolo.",
                 esp, notas=notas)
    if v <= ac_ate:
        return R("enc", f"{g} (≤ {_br(ac_ate)}) em atividade crítica.", esp, notas=notas)
    if dm and v <= ac_pend:
        return R("enc", f"{g} (≤ {_br(ac_pend)}) em tratamento de DM, atividade crítica.", esp, notas=notas)
    if v > ac_pend:
        return R("pend", f"{g} (> {_br(ac_pend)}) em atividade crítica.", esp, notas=notas)
    return R("indef", f"{g} (entre {_br(ac_ate + 1)} e {_br(ac_pend)}) sem tratamento de DM, em atividade crítica, "
                      f"não está prevista no protocolo.", esp, notas=notas)


def _av_hba1c(a, c, p) -> Resultado:
    if c.tipo == "DEM":
        return R("indef", "O protocolo não define conduta de HbA1c no demissional.")
    v = _n(a.get("v"))
    if v is None or not a.get("dm"):
        return FALTA("Informe HbA1c e tratamento.")
    dm, esp = a["dm"] == "sim", "clínico geral ou endocrinologista"
    normal, ctrl, sem_ac = p["hba1c.normal_abaixo"], p["hba1c.controlado_abaixo"], p["hba1c.sem_ac_encaminhar_abaixo"]
    h = f"HbA1c {_js(v)}%"  # o artifact escreve os limites da HbA1c com uma casa (9,0; 7,0)
    if not c.critica:
        if v < normal and not dm:
            return R("apto", f"{h}, normal.")
        if v < sem_ac:
            return R("enc", f"{h} (< {_br1(sem_ac)}), NR-7 sem atividades críticas.", esp)
        return R("indef", f"{h} (≥ {_br1(sem_ac)}) em NR-7 sem AC não está prevista no protocolo.", esp)
    if dm:
        if v < ctrl:
            return R("apto", f"{h} (< {_br1(ctrl)}) em tratamento de DM.")
        return R("pend", f"{h} (≥ {_br1(ctrl)}) em tratamento de DM, atividade crítica.", esp)
    if v < normal:
        return R("apto", f"{h} (< {_br1(normal)}).")
    if v < ctrl:
        return R("enc", f"{h} ({_br1(normal)} a {_br1(ctrl - 0.1)}), atividade crítica.", esp)
    return R("pend", f"{h} (≥ {_br1(ctrl)}) sem tratamento, atividade crítica.", esp)


def _av_quim(a, c, p) -> Resultado:
    if not a.get("r"):
        return FALTA()
    if a["r"] == "abaixo":
        return R("apto", "Abaixo do valor de referência.")
    if a.get("conf") == "conf":
        return R("apto", "Resultado acima do VR confirmado na repetição.", extras=["Comunicar a empresa / SESMT"])
    return R("apto", "Resultado acima do VR.", extras=[
        "Repetir o exame em 30 dias", "Comunicar a empresa / SESMT caso o resultado se confirme"])


def _av_pa(a, c, p) -> Resultado:
    if c.tipo == "DEM":
        return R("apto", "Demissional: qualquer PA é apto com orientações.", extras=["Orientar o trabalhador"])
    s, d = _n(a.get("s")), _n(a.get("d"))
    if s is None or d is None or not a.get("tto"):
        return FALTA("Informe PA e tratamento.")
    tto, esp = a["tto"] == "sim", "clínico geral ou cardiologista"
    ns, nd = p["pa.normal_sistolica"], p["pa.normal_diastolica"]
    acs, acd = p["pa.ac_sistolica"], p["pa.ac_diastolica"]
    gs, gd = p["pa.grave_sistolica"], p["pa.grave_diastolica"]
    pa, grave, ac = f"PA {_js(s)}x{_js(d)} mmHg", f"{_br(gs)}x{_br(gd)}", f"{_br(acs)}x{_br(acd)}"
    if s < ns and d < nd and not tto:
        return R("apto", f"{pa}, dentro da normalidade.")
    abaixo_grave = s < gs and d < gd
    if not c.critica:
        if abaixo_grave:
            return R("enc", f"{pa} (< {grave}), NR-7 sem atividades críticas.", esp)
        return R("indef", f"{pa} (≥ {grave}) em NR-7 sem AC não está prevista no protocolo.", esp)
    if s <= acs and d <= acd:
        return R("enc", f"{pa} (≤ {ac}) em atividade crítica.", esp)
    if tto and abaixo_grave:
        return R("enc", f"{pa} (< {grave}) em tratamento de HAS, atividade crítica.", esp)
    if not abaixo_grave:
        return R("pend", f"{pa} (≥ {grave}) em atividade crítica.", esp)
    return R("indef", f"{pa} sem tratamento, entre {ac} e {grave}, em atividade crítica, não está prevista no "
                      f"protocolo.", esp)


def _av_espiro(a, c, p) -> Resultado:
    if not a.get("g"):
        return FALTA()
    if a["g"] == "normal":
        return R("apto", "Espirometria normal.")
    if not a.get("cor"):
        return FALTA("Informe a correlação com RX e exame clínico.")
    if a["g"] == "lm":
        if a["cor"] == "neg":
            return R("apto", "Alteração leve/moderada sem correlação.")
        return R("indef", "Alteração leve/moderada com correlação positiva não está prevista no protocolo.")
    if a["cor"] == "neg":
        return R("enc", "Alteração grave sem correlação.", "pneumologista",
                 ["Confirmar o entendimento do trabalhador sobre a dinâmica do exame"])
    return R("pend", "Alteração grave com correlação positiva.", "pneumologista")


def _av_rxcol(a, c, p) -> Resultado:
    if not a.get("r"):
        return FALTA()
    if a["r"] == "normal":
        return R("apto", "Imagem normal.")
    n = ["Considerar idade, estado geral, obesidade e inatividade física."]
    if c.tipo == "ADM":
        if a["r"] == "menor":
            return R("apto", "Alterações menores.", notas=n)
        return R("pend", "Discopatia degenerativa considerável.", "ortopedista", notas=n)
    if not a.get("cor"):
        return FALTA("Informe a correlação clínica.")
    if a["cor"] == "neg":
        return R("apto", "Alterada sem correlação clínica.")
    return R("avaliar", "Alterada com correlação clínica.", notas=["Casos duvidosos: considerar exames anteriores."])


def _av_rxtx(a, c, p) -> Resultado:
    if not a.get("r"):
        return FALTA()
    if a["r"] == "normal":
        return R("apto", "Imagem normal.")
    if a["r"] == "grave":
        return R("pend", "Imagem sugestiva de processo agudo, tumor ou sequela importante.", "pneumologista")
    if not a.get("cor"):
        return FALTA("Informe a correlação com o exame físico.")
    if a["cor"] == "neg":
        return R("apto", "Aspecto benigno sem correlação.")
    return R("avaliar", "Aspecto benigno com correlação.", notas=["Casos duvidosos: considerar exames anteriores."])


def _av_av(a, c, p) -> Resultado:
    if not a.get("mono") or not a.get("j3"):
        return FALTA()
    mono = a["mono"] == "sim"
    od, oe, bom = _n(a.get("od")), _n(a.get("oe")), _n(a.get("bom"))
    if (bom is None) if mono else (od is None or oe is None):
        return FALTA("Informe a acuidade (denominador de 20/__).")
    pior = math.inf if mono else max(od, oe)
    melhor = bom if mono else min(od, oe)
    lim, lim_cond = p["av.limite_pior_olho"], p["av.limite_melhor_olho_conducao"]
    ok = (not mono) and pior <= lim and a["j3"] == "sim"
    esp = "oftalmologista"
    if c.tipo == "DEM":
        return R("apto", f"Até 20/{_br(lim)} e J3 bilateral.") if ok else \
            R("enc", f"Inferior a 20/{_br(lim)} e J3 bilateral.", esp)
    res: list[Resultado] = []
    if c.tem("nr33", "nr35"):
        if mono:
            m = _n(a.get("meses"))
            if not c.tem("nr35"):
                res.append(R("pend", "NR-33 com visão monocular.", esp))
            elif m is None:
                res.append(FALTA("Informe há quantos meses houve a perda visual."))
            elif m >= 12:
                res.append(R("apto", f"NR-35, perda visual com {_js(m)} meses de evolução (> 6–12 meses)."))
            elif m >= 6:
                res.append(R("avaliar", f"NR-35, perda visual com {_js(m)} meses (protocolo: liberar após 6–12 meses)."))
            else:
                res.append(R("pend", f"NR-35, perda visual com {_js(m)} meses de evolução.", esp))
        else:
            res.append(R("apto", f"NR-33/35: até 20/{_br(lim)} e J3.") if ok
                       else R("pend", f"NR-33/35: inferior a 20/{_br(lim)} e J3.", esp))
    if c.tem("condAB"):
        if not mono and pior <= lim:
            res.append(R("apto", f"Condutor A/B: até 20/{_br(lim)} bilateral."))
        elif mono and bom <= 30:
            res.append(R("apto", "Condutor A/B: 20/30 em um olho e percepção luminosa no outro."))
        else:
            res.append(R("indef", "Condutor A/B abaixo dos critérios: conduta não definida no protocolo."))
    if c.tem("condCDE", "empilh"):
        b = _n(a.get("bin"))
        if mono:
            res.append(R("pend", "Condutor C/D/E ou operador: visão monocular só permite categorias A/B.", esp))
        elif melhor <= lim_cond and pior <= lim and (b is None or b <= 25):
            res.append(R("apto", f"Condutor C/D/E ou operador: 20/{_br(lim_cond)} em um olho e 20/{_br(lim)} no outro."))
        else:
            res.append(R("pend", f"Condutor C/D/E ou operador: abaixo de 20/{_br(lim_cond)} e 20/{_br(lim)}"
                                 + (" ou binocular pior que 20/25." if b is not None and b > 25 else "."), esp))
    if not res:
        res.append(R("apto", f"NR-7: até 20/{_br(lim)} e J3.") if ok
                   else R("enc", f"NR-7: inferior a 20/{_br(lim)} e J3.", esp))
    res.sort(key=lambda r: -SEV[r.res])  # estável, como o sort do artifact
    w = res[0]
    w.why = " ".join(r.why for r in res)
    w.esp = next((r.esp for r in res if r.esp), None)
    return w


def _av_menst(a, c, p) -> Resultado:
    if c.tipo == "DEM":
        return R("apto", "Demissional: ASO sempre apto.",
                 extras=["Notificar a empresa em caso de gravidez suspeita ou confirmada"])
    if not a.get("risco"):
        return FALTA()
    if a["risco"] == "nao":
        return R("apto", "Função sem risco à gestação: ASO sempre apto.")
    if a.get("conf") == "sim":
        return R("apto", "Gestação confirmada em função de risco.", extras=["Avaliar troca de função"])
    if a.get("conf") == "nao":
        return R("apto", "Gestação não confirmada.")
    return R("apto", "Função de risco: confirmar gestação.", extras=["Confirmar gestação"])


def _av_imc(a, c, p) -> Resultado:
    if c.tipo == "DEM":
        return R("apto", "Demissional: apto independente do peso.")
    peso, alt = _n(a.get("peso")), _n(a.get("alt"))
    if not c.tem("nr30", "nr33", "nr35", "nr37"):
        return R("apto", "Sem NR-30/33/35/37: qualquer peso ou IMC é apto.")
    imc = _n(a.get("imc"))  # extensão: IMC lido da ficha quando falta a altura
    if peso is None or (alt is None and imc is None):
        return FALTA("Informe peso e altura.")
    if alt is not None:
        h = alt / 100 if alt > 3 else alt
        imc = round(peso / h ** 2, 1)
    pi, ii, pa_, ia = p["imc.peso_inapto"], p["imc.imc_inapto"], p["imc.peso_avaliar"], p["imc.imc_avaliar"]
    t = f"Peso {_js(peso)} kg, IMC {_br(imc)} kg/m²"
    n = ["A maioria dos EPI antiqueda suporta até 140 kg, incluindo o peso do próprio dispositivo e dos demais EPI."]
    if peso >= pi or imc >= ii:
        return R("inapto", f"{t} (≥ {_br(pi)} kg e/ou IMC ≥ {_br(ii)}) em NR-30/33/35/37.", notas=n)
    if peso > pa_ or imc > ia:
        return R("avaliar", f"{t} (acima de {_br(pa_)} kg ou IMC {_br(ia)}) em NR-30/33/35/37.", notas=n)
    return R("apto", f"{t} (≤ {_br(pa_)} kg e IMC ≤ {_br(ia)}).", notas=n)


def _av_epf(a, c, p) -> Resultado:
    trat = ["Anexar o receituário para tratamento", "Orientar a repetição do EPF em 4 semanas"]
    if not a.get("r"):
        return FALTA()
    if c.tipo == "DEM":
        if a["r"] == "normal":
            return R("apto", "Exame normal.")
        if not a.get("sint"):
            return FALTA()
        if a["sint"] == "assint":
            return R("enc", "Demissional, alterado, assintomático.", "clínico geral")
        return R("indef", "Demissional sintomático não está previsto no protocolo.")
    if a["r"] == "neg":
        return R("apto", "Exame negativo.")
    if not a.get("manip"):
        return FALTA("Informe se manipula alimentos.")
    if a["manip"] == "nao":
        return R("apto", "Positivo, sem manipulação de alimentos.", extras=trat)
    if not a.get("par"):
        return FALTA("Informe o tipo de parasita.")
    if a["par"] == "pat":
        return R("apto", "Manipulador de alimentos com parasita patogênico.", extras=trat)
    if not a.get("sint"):
        return FALTA()
    if a["sint"] == "assint":
        return R("apto", "Manipulador de alimentos, não patogênico, assintomático.")
    return R("indef", "Manipulador sintomático com parasita não patogênico não está previsto no protocolo.")


def _av_eas(a, c, p) -> Resultado:
    n = ["Em mulheres, correlacionar o EAS alterado com a DUM."]
    if not a.get("r"):
        return FALTA()
    if a["r"] == "normal":
        return R("apto", "EAS normal.")
    if not a.get("sint"):
        return FALTA()
    if c.tipo == "DEM":
        if a["sint"] == "assint":
            return R("apto", "Demissional, assintomático.", notas=n)
        if not a.get("trab"):
            return FALTA()
        if a["trab"] == "normal":
            return R("apto", "Sintomático, trabalhando normalmente.", notas=n)
        return R("pend", "Sintomático em licença/atestado.", "clínico geral", notas=n)
    if a["sint"] == "sint":
        return R("pend", "EAS alterado, sintomático.", "especialista", notas=n)
    if not a.get("risco"):
        return FALTA("Informe se há risco de quadro agudo.")
    if a["risco"] == "sim":
        return R("pend", "Assintomático com risco de quadro agudo.", "clínico geral", notas=n)
    return R("enc", "Assintomático sem risco de quadro agudo.", "especialista", notas=n)


def _av_hernia(a, c, p) -> Resultado:
    if not a.get("enc"):
        return FALTA()
    if a["enc"] == "sim":
        return R("inapto", "Hérnia encarcerada ou estrangulada.", extras=["Encaminhar para unidade de emergência"])
    if not a.get("adm"):
        return FALTA()
    if a["adm"] == "sim":
        return R("apto", "Função administrativa sem esforço físico: a hérnia não interfere na aptidão.")
    if c.tipo != "ADM":
        return R("enc", "Hérnia em exame não admissional.", "cirurgião")
    if not a.get("tam"):
        return FALTA()
    if a["tam"] == "maior":
        return R("inapto", "Admissional, hérnia maior que 2 polpas digitais.")
    if not a.get("dor"):
        return FALTA()
    if a["dor"] == "indolor":
        return R("enc", "Admissional, até 2 polpas, indolor.", "especialista")
    return R("inapto", "Admissional, até 2 polpas, dolorosa à palpação.")


AVALIAR: dict[str, Callable[[Mapping, Contexto, Mapping], Resultado]] = {
    "audio": _av_audio, "ecg": _av_ecg, "te": _av_te, "eeg": _av_eeg, "lab": _av_lab, "lab_hemograma": _av_lab,
    "hb": _av_hb, "plq": _av_plq, "gli": _av_gli, "hba1c": _av_hba1c, "quim": _av_quim, "pa": _av_pa,
    "espiro": _av_espiro, "rxcol": _av_rxcol, "rxtx": _av_rxtx, "av": _av_av, "menst": _av_menst, "imc": _av_imc,
    "epf": _av_epf, "eas": _av_eas, "hernia": _av_hernia,
}


# ---------------------------------------------------------------------------
# Leitura: features do documento → respostas às perguntas do artifact
# ---------------------------------------------------------------------------

@dataclass
class Leitura:
    """`itens`: respostas de cada item do achado (o laboratorial tem um por analito). `direto`: desfecho antes do
    artifact (exame normal). `premissas`: perguntas respondidas por premissa."""
    itens: list[tuple[str, dict]] = field(default_factory=list)
    direto: Optional[Resultado] = None
    premissas: list[str] = field(default_factory=list)


def _txt(f: Mapping, col: str) -> str:
    v = f.get(col)
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    return str(v)


def _sim(f: Mapping, *cols: str) -> bool:
    return any(_txt(f, c) == "sim" for c in cols)


def _informado(f: Mapping, *cols: str) -> bool:
    return any(_txt(f, c) in ("sim", "nao") for c in cols)


def _ficha(f: Mapping, leitura: Leitura, pergunta: str, *cols: str) -> str:
    """Pergunta respondida pela ficha; sem ficha, "não" (premissa)."""
    if not _informado(f, *cols):
        leitura.premissas.append(pergunta)
    return "sim" if _sim(f, *cols) else "nao"


def _normal(why: str = "Exame normal.") -> Leitura:
    return Leitura(direto=R("apto", why))


def _le_audio(f, c: Contexto) -> Optional[Leitura]:
    conc = _txt(f, "audiometria__conclusao")
    if conc not in ("normal", "alterado"):
        return None
    l = Leitura()
    if c.tipo == "ADM":
        if conc == "normal":
            l.itens.append(("", {"grau": "nao"}))
            return l
        grau = _txt(f, "audiometria__grau")
        if grau not in ("leve", "moderada", "severa", "profunda"):
            l.premissas.append("audio.grau")
        atipica = _txt(f, "audiometria__tipo") in ("condutiva", "mista", "neurossensorial_outra")
        l.itens.append(("", {"grau": "sp" if grau in ("severa", "profunda") else "lm",
                             "padrao": "atip" if atipica else "ocup"}))
        return l
    if conc == "normal":
        l.itens.append(("", {"perda": "nao"}))
        return l
    l.premissas += ["audio.comp", "audio.nexo"]
    l.itens.append(("", {"perda": "sim", "comp": "agrav", "nexo": "aguard"}))
    return l


_ECG_GRAVE = ("ecg_achado_bloqueio_ramo_esquerdo", "ecg_achado_bloqueio_av", "ecg_achado_fibrilacao_flutter",
              "ecg_achado_pre_excitacao", "ecg_achado_isquemia_area_inativa")


def _le_ecg(f, c, p) -> Optional[Leitura]:
    conc = _txt(f, "ecg__conclusao")
    if conc == "normal":
        return Leitura(itens=[("", {"r": "normal"})])
    if conc != "alterado":
        return None
    fc = _n(f.get("ecg__fc"))
    grave = _sim(f, *_ECG_GRAVE) or (_sim(f, "ecg_achado_bradicardia") and fc is not None
                                     and fc < p["ecg.fc_bradicardia_grave"])
    return Leitura(itens=[("", {"r": "grave" if grave else "benigno"})])


def _le_te(f, c) -> Optional[Leitura]:
    conc, pres = _txt(f, "teste_ergometrico__conclusao"), _txt(f, "teste_ergometrico__resposta_pressorica")
    if conc not in ("normal", "alterado_outro", "arritmia", "isquemia"):
        return None
    if conc == "isquemia":
        r = "grave"
    elif conc in ("arritmia", "alterado_outro") or pres in ("hipertensiva", "hipotensiva"):
        r = "brando"
    else:
        r = "normal"
    return Leitura(itens=[("", {"r": r})])


def _le_eeg(f, c) -> Optional[Leitura]:
    conc = _txt(f, "eeg__conclusao")
    if conc not in ("normal", "alterado"):
        return None
    return Leitura(itens=[("", {"r": "normal" if conc == "normal" else "alt"})])


def _le_lab(analitos: Iterable[str], f, c, p) -> Optional[Leitura]:
    l = Leitura()
    for a in analitos:
        st = _txt(f, f"{a}__status")
        if st not in ("normal", "acima", "abaixo"):
            continue
        if st == "normal":
            l.itens.append((a, {"faixa": "dentro"}))
            continue
        desvio = _n(f.get(f"{a}__desvio"))
        if c.tipo == "ADM":
            faixa = "mais2" if desvio is not None and abs(desvio) > p["lab.desvio_pendencia"] else "ate2"
        else:
            faixa = "fora"
        item = {"faixa": faixa}
        if faixa != "mais2":
            item["cor"] = "nao"
            l.premissas.append(f"lab.{a}.cor")
        l.itens.append((a, item))
    return l if l.itens else None


def _le_hb(f, c) -> Optional[Leitura]:
    st = _txt(f, "hemoglobina__status")
    if st not in ("normal", "acima", "abaixo"):
        return None
    v, ref = _n(f.get("hemoglobina__valor")), _n(f.get("hemoglobina__ref_min"))
    if not (st == "abaixo" or (v is not None and ref is not None and v < ref)):
        return _normal("Sem anemia.")
    if c.tipo == "DEM":
        return Leitura(itens=[("", {"q": "agudo"})], premissas=["hb.q"])
    return Leitura(itens=[("", {"hb": v})])


def _le_plq(f, c) -> Optional[Leitura]:
    st = _txt(f, "plaquetas__status")
    if st not in ("normal", "acima", "abaixo"):
        return None
    v, ref = _n(f.get("plaquetas__valor")), _n(f.get("plaquetas__ref_min"))
    if not (st == "abaixo" or (v is not None and ref is not None and v < ref)):
        return _normal("Sem plaquetopenia.")
    if c.tipo == "DEM":
        return Leitura(itens=[("", {"q": "agudo"})], premissas=["plq.q"])
    if v is not None and v < 1000:  # laudo em mil/mm³
        v *= 1000
    return Leitura(itens=[("", {"plq": v})])


_DIABETES = ("ficha_doenca_diabetes", "ficha_medicamento_antidiabetico_oral", "ficha_medicamento_insulina",
             "ficha_doenca_diabetes_insulinodependente")
_INSULINA = ("ficha_doenca_diabetes_insulinodependente", "ficha_medicamento_insulina")


def _le_gli(f, c) -> Optional[Leitura]:
    v = _n(f.get("glicemia__valor"))
    if v is None:
        return None
    l = Leitura()
    if c.tipo == "DEM":
        l.premissas.append("gli.sint")
        l.itens.append(("", {"sint": "assint"}))
        return l
    l.itens.append(("", {"v": v, "dm": _ficha(f, l, "gli.dm", *_DIABETES), "ins": _ficha(f, l, "gli.ins", *_INSULINA)}))
    return l


def _le_hba1c(f, c, p) -> Optional[Leitura]:
    v = _n(f.get("hba1c__valor"))
    if v is None:
        return None
    l = Leitura()
    dm = _ficha(f, l, "hba1c.dm", *_DIABETES)
    if v < p["hba1c.normal_abaixo"] and dm == "nao":
        l.direto = R("apto", f"HbA1c {_js(v)}%, normal.")
        return l
    l.itens.append(("", {"v": v, "dm": dm}))
    return l


def _le_pa(f, c) -> Optional[Leitura]:
    s, d = _n(f.get("ficha_pa_sistolica")), _n(f.get("ficha_pa_diastolica"))
    if s is None or d is None:
        return None
    l = Leitura()
    l.itens.append(("", {"s": s, "d": d, "tto": _ficha(f, l, "pa.tto", "ficha_doenca_hipertensao",
                                                         "ficha_medicamento_anti_hipertensivo")}))
    return l


def _le_espiro(f, c) -> Optional[Leitura]:
    conc = _txt(f, "espirometria__conclusao")
    if conc == "normal":
        return Leitura(itens=[("", {"g": "normal"})])
    if conc != "alterado":
        return None
    g = "grave" if _txt(f, "espirometria__grau") == "grave" else "lm"
    return Leitura(itens=[("", {"g": g, "cor": "neg"})], premissas=["espiro.cor"])


def _le_rxcol(f, c) -> Optional[Leitura]:
    conc = _txt(f, "rx_coluna__conclusao")
    if conc == "normal":
        return Leitura(itens=[("", {"r": "normal"})])
    if conc != "alterado":
        return None
    if c.tipo == "ADM":
        return Leitura(itens=[("", {"r": "disc" if _sim(f, "rx_coluna_achado_discopatia") else "menor"})])
    return Leitura(itens=[("", {"r": "alt", "cor": "neg"})], premissas=["rxcol.cor"])


_RXTX_GRAVE = ("rx_torax_achado_opacidade", "rx_torax_achado_derrame", "rx_torax_achado_atelectasia",
               "rx_torax_achado_nodulo")


def _le_rxtx(f, c) -> Optional[Leitura]:
    conc = _txt(f, "rx_torax__conclusao")
    if conc == "normal":
        return Leitura(itens=[("", {"r": "normal"})])
    if conc != "alterado":
        return None
    if _sim(f, *_RXTX_GRAVE):
        return Leitura(itens=[("", {"r": "grave"})])
    return Leitura(itens=[("", {"r": "benigno", "cor": "neg"})], premissas=["rxtx.cor"])


def _le_av(f, c) -> Optional[Leitura]:
    od, oe = _n(f.get("acuidade_visual__od")), _n(f.get("acuidade_visual__oe"))
    if od is None or oe is None:
        # Só um olho ou só o pior olho lido: os dois olhos valem o pior (o artifact pede os dois).
        pior = max([x for x in (od, oe) if x is not None], default=None)
        pior = pior if pior is not None else _n(f.get("acuidade_pior_olho"))
        if pior is None:
            return None
        od = oe = pior
    l = Leitura(premissas=["av.j3"])
    if _sim(f, "ficha_doenca_visao_monocular"):
        item = {"mono": "sim", "bom": min(od, oe), "j3": "sim"}
        if c.tem("nr33", "nr35") and c.tipo != "DEM":
            l.premissas.append("av.meses")
    else:
        item = {"mono": "nao", "od": od, "oe": oe, "j3": "sim"}
    l.itens.append(("", item))
    return l


def _le_menst(f, c) -> Optional[Leitura]:
    if not _sim(f, "ficha_doenca_gestacao"):
        return None
    if c.tipo == "DEM":
        return Leitura(itens=[("", {})])
    risco = "sim" if _sim(f, "risco_quimico", "risco_biologico") else "nao"
    return Leitura(itens=[("", {"risco": risco, "conf": "sim"})], premissas=["menst.risco"])


def _le_imc(f, c) -> Optional[Leitura]:
    peso, alt, imc = _n(f.get("ficha_peso")), _n(f.get("ficha_altura")), _n(f.get("ficha_imc"))
    if c.tipo == "DEM" or not c.tem("nr30", "nr33", "nr35", "nr37"):
        return Leitura(itens=[("", {"peso": peso, "alt": alt})])
    if peso is None and imc is None:
        return None
    if peso is None:  # só o IMC lido: o peso não decide (premissa: abaixo dos limites)
        return Leitura(itens=[("", {"peso": 0.0, "imc": imc})], premissas=["imc.peso"])
    if alt is None and imc is None:  # só o peso lido: o IMC não decide (premissa: abaixo dos limites)
        return Leitura(itens=[("", {"peso": peso, "imc": 0.0})], premissas=["imc.altura"])
    # Com peso e altura, o IMC é recalculado como no artifact: o IMC escrito na ficha erra (77 kg, 1,72 m, "58,14").
    return Leitura(itens=[("", {"peso": peso, "alt": alt, "imc": imc})])


_URINA = ("urina__proteina", "urina__glicose", "urina__sangue", "urina__leucocitos", "urina__nitrito")


def _le_eas(f, c) -> Optional[Leitura]:
    vals = [_txt(f, k) for k in _URINA]
    if not any(v in ("normal", "alterado") for v in vals):
        return None
    if "alterado" not in vals:
        return Leitura(itens=[("", {"r": "normal"})])
    if c.tipo == "DEM":
        return Leitura(itens=[("", {"r": "alt", "sint": "assint"})], premissas=["eas.sint"])
    return Leitura(itens=[("", {"r": "alt", "sint": "assint", "risco": "nao"})], premissas=["eas.sint", "eas.risco"])


def _le_hernia(f, c) -> Optional[Leitura]:
    if not _sim(f, "ficha_doenca_hernia"):
        return None
    return Leitura(itens=[("", {"enc": "nao", "adm": "nao"})], premissas=["hernia.enc", "hernia.adm"])


def _ler(achado: str, f: Mapping, c: Contexto, p: Mapping) -> Optional[Leitura]:
    if achado == "lab":
        return _le_lab(LAB_BIOQUIMICA, f, c, p)
    if achado == "lab_hemograma":
        return _le_lab(LAB_HEMOGRAMA, f, c, p)
    if achado in ("ecg", "hba1c"):
        return globals()[f"_le_{achado}"](f, c, p)
    if achado in ("quim", "epf"):
        return None  # a extração não lê o resultado do indicador biológico nem do parasitológico
    return globals()[f"_le_{achado}"](f, c)


# ---------------------------------------------------------------------------
# Documento inteiro
# ---------------------------------------------------------------------------

def contexto(f: Mapping) -> tuple[Contexto, list[str]]:
    premissas = []
    tipo = TIPO.get(_txt(f, "tipo_exame"))
    if tipo is None:
        tipo = "PER"
        premissas.append("contexto.tipo")
    return Contexto(tipo, frozenset(k for k, col in ATIVIDADES.items() if _sim(f, col))), premissas


def avaliar_achado(achado: str, f: Mapping, c: Contexto, p: Mapping) -> tuple[Resultado, list[str]]:
    """Desfecho de um achado no documento ("na" se não se aplica) e as premissas usadas."""
    leitura = _ler(achado, f, c, p)
    if leitura is None:
        return R("na", "Não se aplica ao documento."), []
    if leitura.direto is not None:
        return leitura.direto, leitura.premissas
    resultados = []
    for nome, respostas in leitura.itens:
        r = AVALIAR[achado](respostas, c, p)
        if nome:
            r.why = f"{nome}: {r.why}"
        resultados.append(r)
    pior = max(resultados, key=lambda r: SEV[r.res])
    if len(resultados) > 1:
        pior.why = " ".join(r.why for r in resultados if r.res == pior.res)
    return pior, leitura.premissas


def _especialidades(achado: str, r: Resultado, f: Mapping) -> set[str]:
    if not r.esp:
        return set()
    if r.esp != "especialista":
        return set(_ESPECIALIDADE.get(r.esp, ()))
    if achado == "lab":
        return {e for a, esp in LAB_BIOQUIMICA.items() if _txt(f, f"{a}__status") in ("acima", "abaixo") for e in esp}
    return set(_ESPECIALISTA.get(achado, ("clinica_medica",)))


def versao(limites: Mapping[str, float], desligados: Iterable[str] = ()) -> str:
    """Versão do protocolo + hash dos limites e achados desligados usados."""
    corpo = json.dumps({"limites": dict(sorted(limites.items())), "desligados": sorted(desligados)}, sort_keys=True)
    return f"{VERSAO_PROTOCOLO}+{hashlib.sha256(corpo.encode()).hexdigest()[:8]}"


def avaliar_documento(f: Mapping, limites: Optional[Mapping[str, float]] = None,
                      desligados: Iterable[str] = ()) -> dict[str, Any]:
    """Colunas do protocolo para um documento (features no formato da tabela de features do ml-exams).

    protocolo_<achado>: desfecho de cada achado; protocolo_pior (e protocolo_pior_sev, a gravidade 0–6);
    protocolo_nao_libera; protocolo_encaminha; protocolo_n_encaminha; protocolo_motivos (achados que encaminham);
    protocolo_nao_liberam (achados que não liberam); protocolo_especialidades; protocolo_premissas. Achado desligado
    tem a coluna calculada, mas fica fora dos agregados."""
    p = {**limites_padrao(), **(limites or {})}
    desligados = set(desligados)
    c, premissas = contexto(f)
    out: dict[str, Any] = {}
    especialidades: set[str] = set()
    pior, motivos, nao_liberam = "na", [], []
    for achado in ACHADOS:
        r, usadas = avaliar_achado(achado, f, c, p)
        out[f"protocolo_{achado}"] = r.res
        if r.res == "na" or achado in desligados:
            continue
        premissas += usadas
        if SEV[r.res] > SEV[pior]:
            pior = r.res
        if r.res in NAO_LIBERA:
            nao_liberam.append(achado)
        if r.res in ENCAMINHA:
            motivos.append(achado)
            especialidades |= _especialidades(achado, r, f)
    out.update({
        "protocolo_pior": pior,
        "protocolo_pior_sev": SEV[pior],
        "protocolo_nao_libera": bool(nao_liberam),
        "protocolo_encaminha": bool(motivos),
        "protocolo_n_encaminha": len(motivos),
        "protocolo_motivos": "|".join(motivos),
        "protocolo_nao_liberam": "|".join(nao_liberam),
        "protocolo_especialidades": "|".join(sorted(especialidades)),
        "protocolo_premissas": "|".join(premissas),
    })
    return out


# ---------------------------------------------------------------------------
# Particularidades do contrato v2 (o que o ProntuAI manda em casos[].particularidades)
# ---------------------------------------------------------------------------

# Desfecho do protocolo → ações do contrato. Nenhuma delas libera.
ACOES = {"enc": ["encaminhar"], "pend": ["reter_aso", "encaminhar"], "inapto": ["inapto"],
         "avaliar": ["avaliar_individualmente"], "indef": ["avaliar_individualmente"],
         "falta": ["avaliar_individualmente"]}
NOME_ACHADO = {"audio": "Audiometria", "ecg": "Eletrocardiograma", "te": "Teste ergométrico",
               "eeg": "Eletroencefalograma", "lab": "Exame laboratorial", "lab_hemograma": "Hemograma",
               "hb": "Hemoglobina", "plq": "Plaquetas", "gli": "Glicemia de jejum", "hba1c": "Hemoglobina glicada",
               "quim": "Indicador biológico", "pa": "Pressão arterial", "espiro": "Espirometria",
               "rxcol": "Radiografia da coluna", "rxtx": "Radiografia do tórax", "av": "Acuidade visual",
               "menst": "Atraso menstrual", "imc": "IMC / peso corporal", "epf": "Parasitológico de fezes",
               "eas": "EAS / urina tipo 1", "hernia": "Hérnia"}
_CAMPOS = {
    "audio": ["audiometria__conclusao", "audiometria__tipo", "audiometria__grau"],
    "ecg": ["ecg__conclusao", "ecg__fc", *_ECG_GRAVE, "ecg_achado_bradicardia"],
    "te": ["teste_ergometrico__conclusao", "teste_ergometrico__resposta_pressorica"],
    "eeg": ["eeg__conclusao"],
    "hb": ["hemoglobina__status", "hemoglobina__valor"], "plq": ["plaquetas__status", "plaquetas__valor"],
    "gli": ["glicemia__valor", *_DIABETES], "hba1c": ["hba1c__valor", *_DIABETES],
    "pa": ["ficha_pa_sistolica", "ficha_pa_diastolica", "ficha_doenca_hipertensao",
           "ficha_medicamento_anti_hipertensivo"],
    "espiro": ["espirometria__conclusao", "espirometria__grau"],
    "rxcol": ["rx_coluna__conclusao", "rx_coluna_achado_discopatia"], "rxtx": ["rx_torax__conclusao", *_RXTX_GRAVE],
    "av": ["acuidade_visual__od", "acuidade_visual__oe", "acuidade_pior_olho", "ficha_doenca_visao_monocular"],
    "menst": ["ficha_doenca_gestacao", "risco_quimico", "risco_biologico"],
    "imc": ["ficha_peso", "ficha_altura", "ficha_imc"], "eas": list(_URINA), "hernia": ["ficha_doenca_hernia"],
}


def _campos(achado: str, f: Mapping, c: Contexto) -> list[str]:
    if achado in ("lab", "lab_hemograma"):
        analitos = LAB_BIOQUIMICA if achado == "lab" else LAB_HEMOGRAMA
        base = [f"{a}__status" for a in analitos if _txt(f, f"{a}__status") in ("acima", "abaixo")]
    else:
        base = _CAMPOS.get(achado, [])
    # Só os campos do achado com valor lido; os filtros de contexto (tipo de exame, atividades, riscos) não vão
    # (contrato v6 do ml-exams: o contexto nunca sai da conta do modelo).
    return [k for k in base if _txt(f, k) not in ("", "nao_informado", "nao", "ausente")
            and k != "tipo_exame" and not k.startswith(("atividade_", "risco_"))]


def particularidades(f: Mapping, limites: Optional[Mapping[str, float]] = None,
                     desligados: Iterable[str] = ()) -> list[dict]:
    """Os achados do protocolo BR MED que não liberam o documento, no formato de casos[].particularidades do contrato
    v2. Lista vazia = o protocolo libera (ou não se aplica): o modelo decide sozinho."""
    p = {**limites_padrao(), **(limites or {})}
    desligados = set(desligados)
    c, _ = contexto(f)
    out = []
    for achado in ACHADOS:
        if achado in desligados:
            continue
        r, premissas = avaliar_achado(achado, f, c, p)
        if r.res not in NAO_LIBERA:
            continue
        out.append({
            "origem": "protocolo_brmed",
            "regra_id": f"protocolo_brmed.{achado}",
            "exame": NOME_ACHADO[achado],
            "desfecho": r.res,
            "acoes": ACOES[r.res],
            "especialidades": sorted(_especialidades(achado, r, f)),
            "motivo": r.why,
            "orientacoes": r.extras,
            "campos": _campos(achado, f, c),
            "premissas": sorted(set(premissas)),
        })
    return out
