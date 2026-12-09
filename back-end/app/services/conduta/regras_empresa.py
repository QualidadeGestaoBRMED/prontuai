"""
Regras de conduta por empresa (STC-1240, migration 022).

As particularidades de cada cliente (retém o ASO? encaminha? manda comunicado? em que tipo de exame?) estavam só no
artifact "Conduta ASO por Empresa", da Saúde. Aqui elas ficam no banco e são ajustadas pela tela
Administração › Regras de conduta, por ADMIN, MANAGER e MEDICO.

- A carga inicial vem de `migrations/022_regras_conduta_empresa.json` e só é gravada com as tabelas vazias:
  nada do que alguém ajustou na tela é regravado por cima.
- Nada se apaga. Desativar é `ativo = false`; a regra some da conduta, mas continua na tabela e no histórico.
- Cada mudança grava uma linha em `conduta_regras_historico`, com o registro inteiro antes e depois.
- Booleano nulo = a empresa não define (o médico decide). Não é convertido para "não" em lugar nenhum.

Sem request/response: quem chama passa a sessão do SQLAlchemy e o usuário.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.services.conduta import criterio_regra
from app.core.db.models import (
    TIPOS_EXAME_CONDUTA,
    CondutaEmpresaModel,
    CondutaObsEmpresaModel,
    CondutaRegraEmpresaModel,
    CondutaRegrasHistoricoModel,
)

logger = logging.getLogger(__name__)

SEMENTE = Path(__file__).resolve().parents[3] / "migrations" / "022_regras_conduta_empresa.json"

# Campos que a tela pode mudar, por entidade. O resto (id, empresa, datas, autor) é do servidor.
CAMPOS_EMPRESA = ("nome", "termo_reter")
CAMPOS_REGRA = (
    "exame", "alteracao", "reter_aso", "encaminhar", "comunicado", "avaliar_individualmente",
    "referencia", "observacao", "tipos_exame", "escopo", "termo",
    # Critério estruturado (09/12/2026): a condição que o ProntuAI compara, as atividades críticas e, na regra
    # manual, o achado que ela cobre. Com condição, a referência é o texto gerado dela (criterio_regra.texto).
    "condicao", "atividades", "campos_manuais",
)
CAMPOS_OBS = ("texto",)


class RegraInvalida(ValueError):
    """Dado recusado antes de chegar ao banco (a rota devolve 400)."""


class NaoEncontrada(LookupError):
    """Empresa, regra ou observação inexistente (a rota devolve 404)."""


@dataclass(frozen=True)
class Autor:
    id: Optional[str]
    email: Optional[str]
    nome: Optional[str]


# ---------------------------------------------------------------------------
# Serialização
# ---------------------------------------------------------------------------

def _iso(valor: Optional[datetime]) -> Optional[str]:
    return valor.isoformat() if valor else None


def empresa_dict(m: CondutaEmpresaModel) -> dict:
    return {
        "id": m.id, "nome": m.nome, "termo_reter": m.termo_reter, "ativo": m.ativo,
        "atualizado_em": _iso(m.atualizado_em), "atualizado_por_email": m.atualizado_por_email,
        # Identificação do documento (migration 023); só leitura por enquanto.
        "cnpj_raizes": list(m.cnpj_raizes or []), "nomes_documento": list(m.nomes_documento or []),
    }


def regra_dict(m: CondutaRegraEmpresaModel) -> dict:
    return {
        "id": m.id, "empresa_id": m.empresa_id, "ordem": m.ordem,
        **{campo: getattr(m, campo) for campo in CAMPOS_REGRA},
        "tipos_exame": list(m.tipos_exame) if m.tipos_exame else None,
        "atividades": list(m.atividades) if m.atividades else None,
        "campos_manuais": list(m.campos_manuais) if m.campos_manuais is not None else None,
        # Automática = tem critério; manual = o médico confere. Pendente = sobrou referência digitada sem critério e
        # ninguém disse ainda qual achado a regra cobre (a Saúde completa ou marca como manual).
        "modo": "automatica" if m.condicao else "manual",
        "referencia_gerada": criterio_regra.texto(m.condicao) if m.condicao else None,
        "pendente": not m.condicao and bool(m.referencia) and m.campos_manuais is None,
        "ativo": m.ativo,
        "criado_em": _iso(m.criado_em), "criado_por_email": m.criado_por_email,
        "atualizado_em": _iso(m.atualizado_em), "atualizado_por_email": m.atualizado_por_email,
    }


def obs_dict(m: CondutaObsEmpresaModel) -> dict:
    return {
        "id": m.id, "empresa_id": m.empresa_id, "ordem": m.ordem, "texto": m.texto, "ativo": m.ativo,
        "criado_em": _iso(m.criado_em), "criado_por_email": m.criado_por_email,
        "atualizado_em": _iso(m.atualizado_em), "atualizado_por_email": m.atualizado_por_email,
    }


def historico_dict(m: CondutaRegrasHistoricoModel) -> dict:
    return {
        "id": m.id, "entidade": m.entidade, "registro_id": m.registro_id, "empresa_id": m.empresa_id,
        "acao": m.acao, "antes": m.antes, "depois": m.depois,
        "user_email": m.user_email, "user_nome": m.user_nome, "alterado_em": _iso(m.alterado_em),
    }


# O que vai para o histórico: só o conteúdo, sem datas nem autor (que já estão na própria linha do histórico).
def _foto_empresa(m: CondutaEmpresaModel) -> dict:
    return {"nome": m.nome, "termo_reter": m.termo_reter, "ativo": m.ativo}


def _foto_regra(m: CondutaRegraEmpresaModel) -> dict:
    foto = {campo: getattr(m, campo) for campo in CAMPOS_REGRA}
    foto["tipos_exame"] = list(m.tipos_exame) if m.tipos_exame else None
    foto["atividades"] = list(m.atividades) if m.atividades else None
    foto["campos_manuais"] = list(m.campos_manuais) if m.campos_manuais is not None else None
    return {"ordem": m.ordem, **foto, "ativo": m.ativo}


def _foto_obs(m: CondutaObsEmpresaModel) -> dict:
    return {"ordem": m.ordem, "texto": m.texto, "ativo": m.ativo}


# ---------------------------------------------------------------------------
# Normalização e validação do que chega da tela
# ---------------------------------------------------------------------------

def _texto(valor: Any, campo: str, obrigatorio: bool = False, limite: int = 2000) -> Optional[str]:
    if valor is None:
        if obrigatorio:
            raise RegraInvalida(f"O campo {campo} é obrigatório")
        return None
    if not isinstance(valor, str):
        raise RegraInvalida(f"O campo {campo} precisa ser texto")
    texto = valor.strip()
    if not texto:
        if obrigatorio:
            raise RegraInvalida(f"O campo {campo} é obrigatório")
        return None
    if len(texto) > limite:
        raise RegraInvalida(f"O campo {campo} passa de {limite} caracteres")
    return texto


def _booleano(valor: Any, campo: str) -> Optional[bool]:
    if valor is None or isinstance(valor, bool):
        return valor
    raise RegraInvalida(f"O campo {campo} aceita sim, não ou vazio (a empresa não define)")


def _tipos(valor: Any) -> Optional[list[str]]:
    if valor is None:
        return None
    if not isinstance(valor, (list, tuple)):
        raise RegraInvalida("tipos_exame precisa ser uma lista")
    invalidos = [t for t in valor if t not in TIPOS_EXAME_CONDUTA]
    if invalidos:
        raise RegraInvalida(f"Tipo de exame desconhecido: {', '.join(map(str, invalidos))}")
    # Na ordem canônica e sem repetição; todos marcados = vale para todos, que é o nulo.
    tipos = [t for t in TIPOS_EXAME_CONDUTA if t in valor]
    if not tipos:
        raise RegraInvalida("Marque pelo menos um tipo de exame, ou deixe vazio para valer em todos")
    return None if len(tipos) == len(TIPOS_EXAME_CONDUTA) else tipos


def _normalizar_regra(dados: dict) -> dict:
    saida: dict = {}
    for campo, valor in dados.items():
        if campo in ("exame", "alteracao"):
            saida[campo] = _texto(valor, campo, obrigatorio=True, limite=500)
        elif campo in ("reter_aso", "encaminhar", "comunicado", "avaliar_individualmente"):
            saida[campo] = _booleano(valor, campo)
        elif campo == "tipos_exame":
            saida[campo] = _tipos(valor)
        elif campo in ("escopo", "termo"):
            saida[campo] = _texto(valor, campo, limite=200)
        elif campo in ("referencia", "observacao"):
            saida[campo] = _texto(valor, campo)
        elif campo in ("condicao", "atividades", "campos_manuais"):
            validar = {"condicao": criterio_regra.validar, "atividades": criterio_regra.validar_atividades,
                       "campos_manuais": criterio_regra.validar_campos_manuais}[campo]
            try:
                saida[campo] = validar(valor)
            except criterio_regra.CriterioInvalido as exc:
                raise RegraInvalida(str(exc)) from exc
        else:
            raise RegraInvalida(f"Campo desconhecido: {campo}")
    return saida


def _normalizar_empresa(dados: dict) -> dict:
    saida: dict = {}
    for campo, valor in dados.items():
        if campo == "nome":
            saida[campo] = _texto(valor, campo, obrigatorio=True, limite=200)
        elif campo == "termo_reter":
            saida[campo] = _texto(valor, campo, limite=100)
        else:
            raise RegraInvalida(f"Campo desconhecido: {campo}")
    return saida


def _normalizar_obs(dados: dict) -> dict:
    saida: dict = {}
    for campo, valor in dados.items():
        if campo == "texto":
            saida[campo] = _texto(valor, campo, obrigatorio=True, limite=4000)
        else:
            raise RegraInvalida(f"Campo desconhecido: {campo}")
    return saida


def id_da_empresa(nome: str) -> str:
    """Identificador estável a partir do nome: minúsculo, sem acento, só letras, números e hífen."""
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")[:60]


# ---------------------------------------------------------------------------
# Histórico
# ---------------------------------------------------------------------------

def _registrar(
    session: Session, entidade: str, registro_id: Any, empresa_id: str, acao: str,
    antes: Optional[dict], depois: Optional[dict], autor: Autor, quando: datetime,
) -> None:
    session.add(CondutaRegrasHistoricoModel(
        entidade=entidade, registro_id=str(registro_id), empresa_id=empresa_id, acao=acao,
        antes=antes, depois=depois, user_id=autor.id, user_email=autor.email, user_nome=autor.nome,
        alterado_em=quando,
    ))


def historico(
    session: Session, empresa_id: Optional[str] = None, entidade: Optional[str] = None,
    registro_id: Optional[str] = None, limite: int = 200,
) -> list[dict]:
    """As mudanças mais recentes primeiro, filtradas por empresa e/ou registro."""
    q = session.query(CondutaRegrasHistoricoModel)
    if empresa_id:
        q = q.filter(CondutaRegrasHistoricoModel.empresa_id == empresa_id)
    if entidade:
        q = q.filter(CondutaRegrasHistoricoModel.entidade == entidade)
    if registro_id:
        q = q.filter(CondutaRegrasHistoricoModel.registro_id == str(registro_id))
    q = q.order_by(CondutaRegrasHistoricoModel.alterado_em.desc(), CondutaRegrasHistoricoModel.id.desc())
    return [historico_dict(m) for m in q.limit(limite).all()]


# ---------------------------------------------------------------------------
# Leitura
# ---------------------------------------------------------------------------

def listar_empresas(session: Session) -> list[dict]:
    """Todas as empresas, com quantas regras e observações ativas cada uma tem."""
    contagem_regras = dict(
        session.query(CondutaRegraEmpresaModel.empresa_id, func.count())
        .filter(CondutaRegraEmpresaModel.ativo.is_(True))
        .group_by(CondutaRegraEmpresaModel.empresa_id)
        .all()
    )
    contagem_obs = dict(
        session.query(CondutaObsEmpresaModel.empresa_id, func.count())
        .filter(CondutaObsEmpresaModel.ativo.is_(True))
        .group_by(CondutaObsEmpresaModel.empresa_id)
        .all()
    )
    empresas = session.query(CondutaEmpresaModel).order_by(CondutaEmpresaModel.nome).all()
    return [
        {**empresa_dict(e), "regras_ativas": contagem_regras.get(e.id, 0), "obs_ativas": contagem_obs.get(e.id, 0)}
        for e in empresas
    ]


def _empresa(session: Session, empresa_id: str) -> CondutaEmpresaModel:
    empresa = session.get(CondutaEmpresaModel, empresa_id)
    if empresa is None:
        raise NaoEncontrada("Empresa não encontrada")
    return empresa


def detalhe_empresa(session: Session, empresa_id: str) -> dict:
    """A empresa com todas as regras e observações, inclusive as desativadas (a tela filtra)."""
    empresa = _empresa(session, empresa_id)
    regras = (
        session.query(CondutaRegraEmpresaModel)
        .filter(CondutaRegraEmpresaModel.empresa_id == empresa_id)
        .order_by(CondutaRegraEmpresaModel.ordem, CondutaRegraEmpresaModel.id)
        .all()
    )
    obs = (
        session.query(CondutaObsEmpresaModel)
        .filter(CondutaObsEmpresaModel.empresa_id == empresa_id)
        .order_by(CondutaObsEmpresaModel.ordem, CondutaObsEmpresaModel.id)
        .all()
    )
    return {
        **empresa_dict(empresa),
        "regras": [regra_dict(r) for r in regras],
        "obs_gerais": [obs_dict(o) for o in obs],
        "tipos_exame_validos": list(TIPOS_EXAME_CONDUTA),
    }


# ---------------------------------------------------------------------------
# Escrita
# ---------------------------------------------------------------------------

def criar_empresa(session: Session, dados: dict, autor: Autor) -> dict:
    valores = _normalizar_empresa({"nome": dados.get("nome"), "termo_reter": dados.get("termo_reter")})
    empresa_id = id_da_empresa(valores["nome"])
    if not empresa_id:
        raise RegraInvalida("O nome da empresa precisa ter letras ou números")
    if session.get(CondutaEmpresaModel, empresa_id) is not None:
        raise RegraInvalida("Já existe uma empresa com esse nome")
    agora = datetime.utcnow()
    empresa = CondutaEmpresaModel(
        id=empresa_id, **valores, ativo=True, criado_em=agora, atualizado_em=agora,
        atualizado_por_email=autor.email,
    )
    session.add(empresa)
    _registrar(session, "empresa", empresa_id, empresa_id, "criar", None, _foto_empresa(empresa), autor, agora)
    session.commit()
    return empresa_dict(empresa)


def editar_empresa(session: Session, empresa_id: str, dados: dict, autor: Autor) -> dict:
    empresa = _empresa(session, empresa_id)
    valores = _normalizar_empresa(dados)
    antes = _foto_empresa(empresa)
    for campo, valor in valores.items():
        setattr(empresa, campo, valor)
    return _fechar(session, "empresa", empresa, empresa_id, antes, _foto_empresa, empresa_dict, autor)


def definir_empresa_ativa(session: Session, empresa_id: str, ativo: bool, autor: Autor) -> dict:
    empresa = _empresa(session, empresa_id)
    antes = _foto_empresa(empresa)
    empresa.ativo = ativo
    return _fechar(session, "empresa", empresa, empresa_id, antes, _foto_empresa, empresa_dict, autor,
                   acao="reativar" if ativo else "desativar")


def _proxima_ordem(session: Session, modelo, empresa_id: str) -> int:
    atual = session.query(func.max(modelo.ordem)).filter(modelo.empresa_id == empresa_id).scalar()
    return (atual or 0) + 1


def criar_regra(session: Session, empresa_id: str, dados: dict, autor: Autor) -> dict:
    _empresa(session, empresa_id)
    completos = {campo: dados.get(campo) for campo in CAMPOS_REGRA}
    valores = _normalizar_regra(completos)
    agora = datetime.utcnow()
    regra = CondutaRegraEmpresaModel(
        empresa_id=empresa_id, ordem=_proxima_ordem(session, CondutaRegraEmpresaModel, empresa_id), **valores,
        ativo=True, criado_em=agora, criado_por_email=autor.email, atualizado_em=agora,
        atualizado_por_email=autor.email,
    )
    _referencia_do_criterio(regra)
    session.add(regra)
    session.flush()
    _registrar(session, "regra", regra.id, empresa_id, "criar", None, _foto_regra(regra), autor, agora)
    session.commit()
    return regra_dict(regra)


def _regra(session: Session, regra_id: int) -> CondutaRegraEmpresaModel:
    regra = session.get(CondutaRegraEmpresaModel, regra_id)
    if regra is None:
        raise NaoEncontrada("Regra não encontrada")
    return regra


def editar_regra(session: Session, regra_id: int, dados: dict, autor: Autor) -> dict:
    """Muda só os campos enviados. Mandar um campo com nulo limpa o campo (booleano nulo = a empresa não define)."""
    regra = _regra(session, regra_id)
    valores = _normalizar_regra(dados)
    antes = _foto_regra(regra)
    for campo, valor in valores.items():
        setattr(regra, campo, valor)
    _referencia_do_criterio(regra)
    return _fechar(session, "regra", regra, regra.empresa_id, antes, _foto_regra, regra_dict, autor)


def _referencia_do_criterio(regra: CondutaRegraEmpresaModel) -> None:
    """Com critério, a referência é o texto gerado dele, e a regra não tem achado manual: o que o médico lê é o
    que o ProntuAI compara."""
    if regra.condicao:
        regra.referencia = criterio_regra.texto(regra.condicao)
        regra.campos_manuais = None


def definir_regra_ativa(session: Session, regra_id: int, ativo: bool, autor: Autor) -> dict:
    regra = _regra(session, regra_id)
    antes = _foto_regra(regra)
    regra.ativo = ativo
    return _fechar(session, "regra", regra, regra.empresa_id, antes, _foto_regra, regra_dict, autor,
                   acao="reativar" if ativo else "desativar")


def criar_obs(session: Session, empresa_id: str, dados: dict, autor: Autor) -> dict:
    _empresa(session, empresa_id)
    valores = _normalizar_obs({"texto": dados.get("texto")})
    agora = datetime.utcnow()
    obs = CondutaObsEmpresaModel(
        empresa_id=empresa_id, ordem=_proxima_ordem(session, CondutaObsEmpresaModel, empresa_id), **valores,
        ativo=True, criado_em=agora, criado_por_email=autor.email, atualizado_em=agora,
        atualizado_por_email=autor.email,
    )
    session.add(obs)
    session.flush()
    _registrar(session, "observacao", obs.id, empresa_id, "criar", None, _foto_obs(obs), autor, agora)
    session.commit()
    return obs_dict(obs)


def _obs(session: Session, obs_id: int) -> CondutaObsEmpresaModel:
    obs = session.get(CondutaObsEmpresaModel, obs_id)
    if obs is None:
        raise NaoEncontrada("Observação não encontrada")
    return obs


def editar_obs(session: Session, obs_id: int, dados: dict, autor: Autor) -> dict:
    obs = _obs(session, obs_id)
    valores = _normalizar_obs(dados)
    antes = _foto_obs(obs)
    for campo, valor in valores.items():
        setattr(obs, campo, valor)
    return _fechar(session, "observacao", obs, obs.empresa_id, antes, _foto_obs, obs_dict, autor)


def definir_obs_ativa(session: Session, obs_id: int, ativo: bool, autor: Autor) -> dict:
    obs = _obs(session, obs_id)
    antes = _foto_obs(obs)
    obs.ativo = ativo
    return _fechar(session, "observacao", obs, obs.empresa_id, antes, _foto_obs, obs_dict, autor,
                   acao="reativar" if ativo else "desativar")


def _fechar(session, entidade, modelo, empresa_id, antes, foto, serializar, autor: Autor, acao: str = "editar"):
    """Grava a mudança e o histórico juntos. Sem diferença, não grava nada (nem histórico)."""
    depois = foto(modelo)
    if depois == antes:
        session.rollback()
        return serializar(modelo)
    agora = datetime.utcnow()
    modelo.atualizado_em = agora
    modelo.atualizado_por_email = autor.email
    _registrar(session, entidade, modelo.id, empresa_id, acao, antes, depois, autor, agora)
    session.commit()
    return serializar(modelo)


# ---------------------------------------------------------------------------
# Carga inicial (chamada por app.core.migrations depois da 022)
# ---------------------------------------------------------------------------

def ler_semente(caminho: Path = SEMENTE) -> dict:
    with open(caminho, encoding="utf-8") as arquivo:
        return json.load(arquivo)


def validar_semente(semente: dict) -> None:
    """Nada entra se uma linha da carga não passar pelas mesmas regras da tela."""
    ids = {e["id"] for e in semente["empresas"]}
    for e in semente["empresas"]:
        _normalizar_empresa({"nome": e["nome"], "termo_reter": e.get("termo_reter")})
    for r in semente["regras"]:
        if r["empresa_id"] not in ids:
            raise RegraInvalida(f"Regra de empresa desconhecida: {r['empresa_id']}")
        _normalizar_regra({campo: r.get(campo) for campo in CAMPOS_REGRA})
    for o in semente["obs_gerais"]:
        if o["empresa_id"] not in ids:
            raise RegraInvalida(f"Observação de empresa desconhecida: {o['empresa_id']}")
        _normalizar_obs({"texto": o["texto"]})


def semear_se_vazio(session: Session, semente: Optional[dict] = None, autor: str = "migracao_022") -> int:
    """Grava a carga inicial quando não há nenhuma empresa. Devolve quantas regras gravou (0 se já havia dados).

    Empresa desativada continua na tabela, então ela só fica vazia na primeira vez."""
    if session.query(func.count(CondutaEmpresaModel.id)).scalar():
        return 0
    semente = semente or ler_semente()
    validar_semente(semente)
    quem = Autor(id=None, email=autor, nome=None)
    agora = datetime.utcnow()
    for e in semente["empresas"]:
        valores = _normalizar_empresa({"nome": e["nome"], "termo_reter": e.get("termo_reter")})
        session.add(CondutaEmpresaModel(
            id=e["id"], **valores, ativo=True, criado_em=agora, atualizado_em=agora, atualizado_por_email=autor,
        ))
    session.flush()
    for r in semente["regras"]:
        valores = _normalizar_regra({campo: r.get(campo) for campo in CAMPOS_REGRA})
        session.add(CondutaRegraEmpresaModel(
            empresa_id=r["empresa_id"], ordem=r["ordem"], **valores, ativo=True, criado_em=agora,
            criado_por_email=autor, atualizado_em=agora, atualizado_por_email=autor,
        ))
    for o in semente["obs_gerais"]:
        session.add(CondutaObsEmpresaModel(
            empresa_id=o["empresa_id"], ordem=o["ordem"], texto=_normalizar_obs({"texto": o["texto"]})["texto"],
            ativo=True, criado_em=agora, criado_por_email=autor, atualizado_em=agora, atualizado_por_email=autor,
        ))
    # Uma linha de histórico por empresa marca de onde vieram as regras dela.
    for e in semente["empresas"]:
        _registrar(
            session, "empresa", e["id"], e["id"], "carga", None,
            {
                "origem": semente.get("origem"),
                "regras": sum(1 for r in semente["regras"] if r["empresa_id"] == e["id"]),
                "obs_gerais": sum(1 for o in semente["obs_gerais"] if o["empresa_id"] == e["id"]),
            },
            quem, agora,
        )
    session.commit()
    logger.info(
        "[REGRAS_CONDUTA] Carga inicial gravada: %d empresas, %d regras, %d observações",
        len(semente["empresas"]), len(semente["regras"]), len(semente["obs_gerais"]),
    )
    return len(semente["regras"])

