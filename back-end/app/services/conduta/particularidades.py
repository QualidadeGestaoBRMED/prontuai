"""
Particularidades da conduta de um documento (STC-1246, contrato v2 do ml-exams).

Decisão da coordenação (08/12/2026):
- O documento é de uma empresa com regra própria (Modec, OGMO, PRIO, Light, IKM, Concremat)? Pela raiz do CNPJ do
  ASO/voucher, com o nome como reserva (empresa_documento.py). Se sim, valem as regras dela
  (conduta_regras_empresa com `condicao`); se não, vale o Protocolo BR MED (protocolo_brmed_fluxos.py, com os limites
  e os fluxos da tela).
- Regra global: empresa cadastrada usa só as regras dela, nunca o protocolo. Nenhuma regra dela disparou = o
  documento vai sem particularidades e o modelo decide.
- O ProntuAI avalia e manda ao ml-exams só o que não libera (`casos[].particularidades`), com as features completas
  e a `particularidades_versao`. O modelo não aprende as regras: elas mudam na tela e valem na hora.

`particularidades_versao` = versão do protocolo + hash de tudo o que decide (limites, fluxos desligados, empresas,
raízes, nomes, regras e condições). Mudou alguma coisa na tela, muda a versão, e o documento é recalculado na
próxima abertura (entra no hash da entrada da conduta_sugerida).
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional

from sqlalchemy.orm import Session

from app.core.db.models import (
    CondutaEmpresaModel,
    CondutaProtocoloFluxoModel,
    CondutaProtocoloParametroModel,
    CondutaRegraEmpresaModel,
)
from app.services.conduta import condicao_regra
from app.services.conduta import protocolo_brmed_fluxos as fluxos
from app.services.conduta.empresa_documento import EmpresaConduta, identificar

logger = logging.getLogger(__name__)

CARGA_023 = Path(__file__).resolve().parents[3] / "migrations" / "023_particularidades_empresa.json"

# O contrato recusa (422) caso com mais de 30 particularidades.
MAXIMO = 30
ACOES_ORDEM = ("inapto", "reter_aso", "encaminhar", "avaliar_individualmente", "comunicado")
_PESO_ACAO = {"inapto": 4, "reter_aso": 3, "encaminhar": 2, "avaliar_individualmente": 1, "comunicado": 0}

# tipo_exame das features → tipos_exame da regra (TIPOS_EXAME_CONDUTA).
_TIPO = {"admissional": "Admissional", "periodico": "Periódico", "mudanca_risco": "Mudança de risco",
         "retorno_trabalho": "Retorno ao trabalho", "demissional": "Demissional"}

# Campo da condição → especialidade (códigos do ml-exams), para a regra de empresa que encaminha.
_ESPECIALIDADE_DO_CAMPO = (
    (("ficha_pa_", "teste_ergometrico", "ecg", "ficha_doenca_cardiopatia"), "cardiologia"),
    (("glicemia", "hba1c", "colesterol", "triglic", "insulin", "diabetes", "calc.imc", "ficha_peso",
      "ficha_circ_abdominal"), "endocrinologia"),
    (("eeg", "epilepsia", "labirintite", "neurologica", "romberg"), "neurologia"),
    (("acuidade", "calc.av_", "visao_monocular", "senso_cromatico"), "oftalmologia"),
    (("espirometria", "rx_torax"), "pneumologia"),
    (("hemoglobina", "hematocrito", "eritrocitos", "calc.plaquetas", "plaquetas", "calc.leucocitos", "leucocitos"),
     "hematologia"),
    (("creatinina",), "nefrologia"),
    (("tgo", "tgp", "ggt"), "gastroenterologia"),
    (("rx_coluna",), "ortopedia"),
    (("audiometria",), "otorrinolaringologia"),
    (("odontologica",), "odontologia"),
    (("gestacao", "lactante"), "ginecologia"),
    (("psicotropico", "benzodiazepinico", "anticonvulsivante", "opioide", "transtorno_psiquiatrico", "fobia",
      "uso_drogas", "sinais_uso_substancia", "tox_", "psicologica"), "psiquiatria"),
)


# Contrato v6: `campos` e `campos_regulados` levam só os campos que a condição leu, nunca os filtros de contexto.
def _e_filtro(campo: str) -> bool:
    return campo == "tipo_exame" or campo.startswith(("atividade_", "risco_"))


# Campo calculado da condição (condicao_regra.py) → features de origem, que é o que o ml-exams conhece.
_FEATURES_DO_CALCULADO = {
    "calc.imc": ("ficha_peso", "ficha_altura", "ficha_imc"),
    "calc.plaquetas": ("plaquetas__valor",),
    "calc.leucocitos": ("leucocitos__valor",),
    "calc.av_pior_olho": ("acuidade_visual__od", "acuidade_visual__oe"),
    "calc.av_melhor_olho": ("acuidade_visual__od", "acuidade_visual__oe"),
}


def features_dos_campos(campos) -> list[str]:
    """Campos lidos por uma condição → nomes de feature do contrato: `calc.*` vira as features de origem, filtros
    (tipo de exame, atividades, riscos) saem, repetidos saem, na ordem em que apareceram."""
    saida: list[str] = []
    for campo in campos:
        for feature in _FEATURES_DO_CALCULADO.get(campo, (campo,)):
            if not _e_filtro(feature) and feature not in saida:
                saida.append(feature)
    return saida


@dataclass(frozen=True)
class RegraCondicao:
    id: int
    empresa_id: str
    ordem: int
    exame: str
    alteracao: str
    referencia: Optional[str]
    observacao: Optional[str]
    reter_aso: Optional[bool]
    encaminhar: Optional[bool]
    comunicado: Optional[bool]
    avaliar_individualmente: Optional[bool]
    tipos_exame: tuple[str, ...]
    atividades: tuple[str, ...]
    condicao: Any

    @property
    def acoes(self) -> list[str]:
        marcadas = {"reter_aso": self.reter_aso, "encaminhar": self.encaminhar, "comunicado": self.comunicado,
                    "avaliar_individualmente": self.avaliar_individualmente}
        return [a for a in ACOES_ORDEM if marcadas.get(a)]


@dataclass(frozen=True)
class Regras:
    limites: dict
    desligados: tuple[str, ...]
    empresas: tuple[EmpresaConduta, ...]
    versao: str


# ---------------------------------------------------------------------------
# Leitura do banco
# ---------------------------------------------------------------------------

def carregar(session: Session) -> Regras:
    """Tudo o que decide as particularidades, lido do banco de uma vez (poucas centenas de linhas)."""
    limites = {**fluxos.limites_padrao(),
               **{p.chave: float(p.valor) for p in session.query(CondutaProtocoloParametroModel)}}
    desligados = tuple(sorted(
        f.id for f in session.query(CondutaProtocoloFluxoModel).filter(CondutaProtocoloFluxoModel.ligado.is_(False))
    ))
    regras_por_empresa: dict[str, list[RegraCondicao]] = {}
    for r in (session.query(CondutaRegraEmpresaModel)
              .filter(CondutaRegraEmpresaModel.ativo.is_(True), CondutaRegraEmpresaModel.condicao.isnot(None))
              .order_by(CondutaRegraEmpresaModel.empresa_id, CondutaRegraEmpresaModel.ordem)):
        regras_por_empresa.setdefault(r.empresa_id, []).append(RegraCondicao(
            id=r.id, empresa_id=r.empresa_id, ordem=r.ordem, exame=r.exame, alteracao=r.alteracao,
            referencia=r.referencia, observacao=r.observacao, reter_aso=r.reter_aso, encaminhar=r.encaminhar,
            comunicado=r.comunicado, avaliar_individualmente=r.avaliar_individualmente,
            tipos_exame=tuple(r.tipos_exame or ()), atividades=tuple(r.atividades or ()), condicao=r.condicao,
        ))
    empresas = tuple(
        EmpresaConduta(
            id=e.id, nome=e.nome, cnpj_raizes=tuple(e.cnpj_raizes or ()), nomes_documento=tuple(e.nomes_documento or ()),
            regras=tuple(regras_por_empresa.get(e.id, ())),
        )
        for e in session.query(CondutaEmpresaModel).filter(CondutaEmpresaModel.ativo.is_(True))
        .order_by(CondutaEmpresaModel.id)
    )
    return Regras(limites=limites, desligados=desligados, empresas=empresas,
                  versao=versao(limites, desligados, empresas))


def versao(limites: Mapping[str, float], desligados, empresas) -> str:
    corpo = json.dumps({
        "limites": dict(sorted(limites.items())), "desligados": sorted(desligados),
        "empresas": [
            {"id": e.id, "raizes": sorted(e.cnpj_raizes), "nomes": sorted(e.nomes_documento),
             "regras": [[r.ordem, r.acoes, list(r.tipos_exame), list(r.atividades), r.condicao] for r in e.regras]}
            for e in empresas
        ],
    }, sort_keys=True, ensure_ascii=False, default=str)
    return f"brmed-{fluxos.VERSAO_PROTOCOLO.removeprefix('BRMED-').lower()}.{hashlib.sha256(corpo.encode()).hexdigest()[:8]}"


# ---------------------------------------------------------------------------
# Avaliação de um documento
# ---------------------------------------------------------------------------

def _especialidades(campos: list[str]) -> list[str]:
    saida: set[str] = set()
    for campo in campos:
        for chaves, especialidade in _ESPECIALIDADE_DO_CAMPO:
            if any(c in campo for c in chaves):
                saida.add(especialidade)
                break
    return sorted(saida) or ["clinica_medica"]


def _regra_vale(regra: RegraCondicao, f: Mapping[str, Any], premissas: list[str]) -> bool:
    if regra.tipos_exame:
        tipo = _TIPO.get(str(f.get("tipo_exame") or ""))
        if tipo is None:
            # Tipo de exame não lido: a regra vale (liberar errado é pior que mandar para revisão).
            premissas.append("contexto.tipo")
        elif tipo not in regra.tipos_exame:
            return False
    if regra.atividades and not any(f.get(f"atividade_{a}") == "sim" for a in regra.atividades):
        return False
    return True


def _particularidade_da_regra(regra: RegraCondicao, f: Mapping[str, Any]) -> Optional[dict]:
    acoes = regra.acoes
    if not acoes:
        return None  # a empresa não retém, não encaminha nem comunica: não trava nada
    premissas: list[str] = []
    if not _regra_vale(regra, f, premissas):
        return None
    lidos: list[str] = []
    if condicao_regra.avaliar(regra.condicao, f, lidos) is not True:
        return None
    motivo = regra.alteracao + (f" ({regra.referencia})" if regra.referencia else "")
    return {
        "origem": "empresa",
        # Id da regra, estável (contrato v6): a ordem muda quando alguém reordena na tela.
        "regra_id": f"empresa.{regra.empresa_id}.{regra.id}",
        "exame": regra.exame,
        "desfecho": None,
        "acoes": acoes,
        "especialidades": _especialidades(condicao_regra.campos_da_condicao(regra.condicao))
        if "encaminhar" in acoes else [],
        "motivo": motivo,
        "orientacoes": [regra.observacao] if regra.observacao else [],
        # Só os campos da condição com valor lido, já como features (contrato v6); os filtros ficam de fora.
        "campos": features_dos_campos(lidos),
        "premissas": sorted(set(premissas)),
    }


def campos_regulados(empresa: EmpresaConduta, f: Mapping[str, Any]) -> list[str]:
    """Contrato v6: as features lidas **com valor** por alguma regra automática da empresa que se aplica a este caso
    (tipo de exame e atividades batem), disparando ou não. Para esses campos vale só o cliente: o modelo BR MED não
    os usa. Campo sem valor lido não entra, e fica com o modelo (como num documento sem aquele exame)."""
    lidos: list[str] = []
    for regra in empresa.regras:
        if not _regra_vale(regra, f, []):
            continue
        condicao_regra.avaliar(regra.condicao, f, lidos)
    return sorted(features_dos_campos(lidos))


def _ordenar(partes: list[dict]) -> list[dict]:
    """Mais grave primeiro (inapto, reter, encaminhar, avaliar, comunicado); no máximo MAXIMO."""
    partes = sorted(partes, key=lambda p: -max(_PESO_ACAO[a] for a in p["acoes"]))
    if len(partes) > MAXIMO:
        logger.warning(f"[CONDUTA] {len(partes)} particularidades no documento; vão as {MAXIMO} mais graves")
    return partes[:MAXIMO]


def do_documento(features: Mapping[str, Any], markdown: str, regras: Regras) -> dict[str, Any]:
    """{empresa_id, empresa_nome, empresa_fonte, fonte_regras, particularidades, campos_regulados,
    particularidades_versao} de um documento. `fonte_regras` vai sempre, mesmo sem particularidade: com a lista
    vazia, o ml-exams precisa saber se nada disparou no protocolo ou se o documento é de empresa e nenhuma regra dela
    disparou. `campos_regulados` só existe em documento de empresa (contrato v6); no do protocolo é None."""
    ident = identificar(markdown, regras.empresas)
    empresa = ident.empresa
    partes: list[dict] = []
    if empresa is not None:
        for regra in empresa.regras:
            p = _particularidade_da_regra(regra, features)
            if p:
                partes.append(p)
    else:
        partes = fluxos.particularidades(features, regras.limites, regras.desligados)
    return {
        "empresa_id": empresa.id if empresa else None,
        "empresa_nome": empresa.nome if empresa else None,
        "empresa_fonte": ident.fonte,
        "fonte_regras": "empresa" if empresa else "protocolo_brmed",
        "particularidades": _ordenar(partes),
        "campos_regulados": campos_regulados(empresa, features) if empresa else None,
        "particularidades_versao": regras.versao,
    }


# ---------------------------------------------------------------------------
# Carga da migração 023
# ---------------------------------------------------------------------------

def ler_carga(caminho: Path = CARGA_023) -> dict:
    with open(caminho, encoding="utf-8") as arquivo:
        return json.load(arquivo)


def validar_carga(carga: dict) -> None:
    for empresa_id, e in carga["empresas"].items():
        for raiz in e.get("cnpj_raizes") or []:
            if len(raiz) != 8 or not raiz.isdigit():
                raise condicao_regra.CondicaoInvalida(f"Raiz de CNPJ inválida em {empresa_id}: {raiz}")
    for r in carga["regras"]:
        condicao_regra.validar(r["condicao"])


def semear_se_vazio(session: Session, carga: Optional[dict] = None, autor: str = "migracao_023") -> int:
    """Grava raízes, nomes e condições quando nenhuma empresa tem raiz e nenhuma regra tem condição. Só atualiza a
    regra cujo exame e alteração batem com a carga (regra editada na tela fica sem condição, e o log avisa).
    Devolve quantas condições gravou."""
    from app.services.conduta.regras_empresa import Autor, _registrar

    if (session.query(CondutaEmpresaModel).filter(CondutaEmpresaModel.cnpj_raizes.isnot(None)).first()
            or session.query(CondutaRegraEmpresaModel).filter(CondutaRegraEmpresaModel.condicao.isnot(None)).first()):
        return 0
    carga = carga or ler_carga()
    validar_carga(carga)
    agora = datetime.utcnow()
    quem = Autor(id=None, email=autor, nome=None)
    gravadas: dict[str, int] = {}
    for empresa_id, dados in carga["empresas"].items():
        empresa = session.get(CondutaEmpresaModel, empresa_id)
        if empresa is None:
            logger.warning(f"[REGRAS_CONDUTA] Carga 023: empresa {empresa_id} não existe; pulada")
            continue
        empresa.cnpj_raizes = list(dados.get("cnpj_raizes") or []) or None
        empresa.nomes_documento = list(dados.get("nomes_documento") or []) or None
    regras = {(r.empresa_id, r.ordem): r for r in session.query(CondutaRegraEmpresaModel)}
    for item in carga["regras"]:
        regra = regras.get((item["empresa_id"], item["ordem"]))
        if regra is None or regra.exame != item["exame"] or regra.alteracao != item["alteracao"]:
            logger.warning(f"[REGRAS_CONDUTA] Carga 023: regra {item['empresa_id']}.{item['ordem']} mudou ou não "
                           f"existe; fica sem condição")
            continue
        regra.condicao = item["condicao"]
        regra.atividades = item.get("atividades") or None
        gravadas[item["empresa_id"]] = gravadas.get(item["empresa_id"], 0) + 1
    for empresa_id, dados in carga["empresas"].items():
        if session.get(CondutaEmpresaModel, empresa_id) is None:
            continue
        _registrar(session, "empresa", empresa_id, empresa_id, "carga", None,
                   {"origem": carga.get("origem"), "cnpj_raizes": dados.get("cnpj_raizes"),
                    "nomes_documento": dados.get("nomes_documento"), "condicoes": gravadas.get(empresa_id, 0)},
                   quem, agora)
    session.commit()
    total = sum(gravadas.values())
    logger.info(f"[REGRAS_CONDUTA] Carga 023 gravada: {total} condições em {len(gravadas)} empresas")
    return total
