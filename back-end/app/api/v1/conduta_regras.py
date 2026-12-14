"""
Regras de conduta por empresa (STC-1240): leitura e ajuste pela tela Administração › Regras de conduta.

Só ADMIN, MANAGER e MEDICO (`require_conduta`). Nada se apaga: desativar e reativar substituem o DELETE, e cada
mudança fica em `conduta_regras_historico` com o antes e o depois. O middleware grava o `audit_log` de todo
POST/PATCH; `request.state.audit` dá nome à ação e aponta o registro.

Em `/protocolo` ficam os ajustes do protocolo BR MED (fluxos ligados e limites), que vão ao ml-exams em cada
POST /prever (ver app/services/conduta/protocolo_brmed.py).
"""
from typing import Any, Dict, Iterator, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.auth import require_conduta
from app.core.database import user_db
from app.models.user import User
from app.services.conduta import criterio_regra
from app.services.conduta import protocolo_brmed as protocolo
from app.services.conduta import regras_empresa as regras
from app.services.conduta.regras_empresa import Autor, NaoEncontrada, RegraInvalida

router = APIRouter(prefix="/conduta-regras", tags=["Regras de conduta por empresa"])

TipoExame = Literal["Admissional", "Periódico", "Mudança de risco", "Retorno ao trabalho", "Demissional"]


class EmpresaEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nome: Optional[str] = Field(None, max_length=200)
    termo_reter: Optional[str] = Field(None, max_length=100)


class RegraEntrada(BaseModel):
    """Na criação, `exame` e `alteracao` são obrigatórios. Na edição vale só o que foi enviado; nulo limpa o campo."""
    model_config = ConfigDict(extra="forbid")
    exame: Optional[str] = Field(None, max_length=500)
    alteracao: Optional[str] = Field(None, max_length=500)
    reter_aso: Optional[bool] = None
    encaminhar: Optional[bool] = None
    comunicado: Optional[bool] = None
    avaliar_individualmente: Optional[bool] = None
    referencia: Optional[str] = Field(None, max_length=2000)
    observacao: Optional[str] = Field(None, max_length=2000)
    tipos_exame: Optional[List[TipoExame]] = None
    escopo: Optional[str] = Field(None, max_length=200)
    termo: Optional[str] = Field(None, max_length=200)
    # Critério estruturado (criterio_regra.py): a condição montada na tela; nula = regra manual. Validada no serviço.
    condicao: Optional[Dict[str, Any]] = None
    atividades: Optional[List[str]] = None
    campos_manuais: Optional[List[str]] = None


class ObsEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")
    texto: Optional[str] = Field(None, max_length=4000)


class Ativo(BaseModel):
    ativo: bool


class Ligado(BaseModel):
    ligado: bool


class ValorParametro(BaseModel):
    model_config = ConfigDict(extra="forbid")
    valor: float


def _sessao() -> Iterator[Session]:
    session = user_db._get_session()
    try:
        yield session
    finally:
        session.close()


def _autor(user: User) -> Autor:
    return Autor(id=user.id, email=user.email, nome=user.name)


def _trilha(request: Request, user: User, action: str, resource: str, resource_id, **metadata) -> None:
    request.state.audit = {
        "action": action,
        "resource": resource,
        "resource_id": str(resource_id),
        "user_id": user.id,
        "user_email": user.email,
        "user_role": user.role.value,
        "metadata": {k: v for k, v in metadata.items() if v is not None},
    }


def _executar(session: Session, funcao, *args):
    try:
        return funcao(session, *args)
    except NaoEncontrada as e:
        session.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except RegraInvalida as e:
        session.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


# ---------------------------------------------------------------------------
# Empresas
# ---------------------------------------------------------------------------

@router.get("/criterio/catalogo")
def catalogo_do_criterio(current_user: User = Depends(require_conduta)) -> dict:
    """Campos, operadores, atividades e achados com que a tela monta o critério de uma regra."""
    return criterio_regra.catalogo()


@router.get("/empresas")
def listar_empresas(
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    return {"empresas": regras.listar_empresas(session)}


@router.post("/empresas", status_code=status.HTTP_201_CREATED)
def criar_empresa(
    entrada: EmpresaEntrada,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    empresa = _executar(session, regras.criar_empresa, entrada.model_dump(), _autor(current_user))
    _trilha(request, current_user, "conduta_regras.empresa.criada", "conduta_empresa", empresa["id"])
    return empresa


@router.get("/empresas/{empresa_id}")
def detalhe_empresa(
    empresa_id: str,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    return _executar(session, regras.detalhe_empresa, empresa_id)


@router.patch("/empresas/{empresa_id}")
def editar_empresa(
    empresa_id: str,
    entrada: EmpresaEntrada,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    dados = entrada.model_dump(exclude_unset=True)
    empresa = _executar(session, regras.editar_empresa, empresa_id, dados, _autor(current_user))
    _trilha(request, current_user, "conduta_regras.empresa.editada", "conduta_empresa", empresa_id,
            campos=sorted(dados))
    return empresa


@router.post("/empresas/{empresa_id}/ativo")
def ativar_empresa(
    empresa_id: str,
    entrada: Ativo,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    empresa = _executar(session, regras.definir_empresa_ativa, empresa_id, entrada.ativo, _autor(current_user))
    acao = "reativada" if entrada.ativo else "desativada"
    _trilha(request, current_user, f"conduta_regras.empresa.{acao}", "conduta_empresa", empresa_id)
    return empresa


# ---------------------------------------------------------------------------
# Regras
# ---------------------------------------------------------------------------

@router.post("/empresas/{empresa_id}/regras", status_code=status.HTTP_201_CREATED)
def criar_regra(
    empresa_id: str,
    entrada: RegraEntrada,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    regra = _executar(session, regras.criar_regra, empresa_id, entrada.model_dump(), _autor(current_user))
    _trilha(request, current_user, "conduta_regras.regra.criada", "conduta_regra", regra["id"],
            empresa_id=empresa_id)
    return regra


@router.patch("/regras/{regra_id}")
def editar_regra(
    regra_id: int,
    entrada: RegraEntrada,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    dados = entrada.model_dump(exclude_unset=True)
    regra = _executar(session, regras.editar_regra, regra_id, dados, _autor(current_user))
    _trilha(request, current_user, "conduta_regras.regra.editada", "conduta_regra", regra_id,
            empresa_id=regra["empresa_id"], campos=sorted(dados))
    return regra


@router.post("/regras/{regra_id}/ativo")
def ativar_regra(
    regra_id: int,
    entrada: Ativo,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    regra = _executar(session, regras.definir_regra_ativa, regra_id, entrada.ativo, _autor(current_user))
    acao = "reativada" if entrada.ativo else "desativada"
    _trilha(request, current_user, f"conduta_regras.regra.{acao}", "conduta_regra", regra_id,
            empresa_id=regra["empresa_id"])
    return regra


# ---------------------------------------------------------------------------
# Observações gerais
# ---------------------------------------------------------------------------

@router.post("/empresas/{empresa_id}/obs", status_code=status.HTTP_201_CREATED)
def criar_obs(
    empresa_id: str,
    entrada: ObsEntrada,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    obs = _executar(session, regras.criar_obs, empresa_id, entrada.model_dump(), _autor(current_user))
    _trilha(request, current_user, "conduta_regras.obs.criada", "conduta_obs", obs["id"], empresa_id=empresa_id)
    return obs


@router.patch("/obs/{obs_id}")
def editar_obs(
    obs_id: int,
    entrada: ObsEntrada,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    obs = _executar(session, regras.editar_obs, obs_id, entrada.model_dump(exclude_unset=True), _autor(current_user))
    _trilha(request, current_user, "conduta_regras.obs.editada", "conduta_obs", obs_id,
            empresa_id=obs["empresa_id"])
    return obs


@router.post("/obs/{obs_id}/ativo")
def ativar_obs(
    obs_id: int,
    entrada: Ativo,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    obs = _executar(session, regras.definir_obs_ativa, obs_id, entrada.ativo, _autor(current_user))
    acao = "reativada" if entrada.ativo else "desativada"
    _trilha(request, current_user, f"conduta_regras.obs.{acao}", "conduta_obs", obs_id,
            empresa_id=obs["empresa_id"])
    return obs


# ---------------------------------------------------------------------------
# Protocolo BR MED
# ---------------------------------------------------------------------------

@router.get("/protocolo")
def listar_protocolo(
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    return protocolo.listar(session)


@router.put("/protocolo/parametros/{chave}")
def editar_parametro(
    chave: str,
    entrada: ValorParametro,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    parametro = _executar(session, protocolo.editar_parametro, chave, entrada.valor, _autor(current_user))
    _trilha(request, current_user, "conduta_regras.protocolo.limite_editado", "conduta_protocolo_parametro", chave,
            valor=parametro["valor"])
    return parametro


@router.post("/protocolo/parametros/{chave}/padrao")
def restaurar_parametro(
    chave: str,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    parametro = _executar(session, protocolo.restaurar_padrao, chave, _autor(current_user))
    _trilha(request, current_user, "conduta_regras.protocolo.limite_restaurado", "conduta_protocolo_parametro",
            chave, valor=parametro["valor"])
    return parametro


@router.post("/protocolo/fluxos/{fluxo_id}/ligado")
def ligar_fluxo(
    fluxo_id: str,
    entrada: Ligado,
    request: Request,
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    fluxo = _executar(session, protocolo.definir_fluxo_ligado, fluxo_id, entrada.ligado, _autor(current_user))
    acao = "ligado" if entrada.ligado else "desligado"
    _trilha(request, current_user, f"conduta_regras.protocolo.fluxo_{acao}", "conduta_protocolo_fluxo", fluxo_id)
    return fluxo


# ---------------------------------------------------------------------------
# Histórico
# ---------------------------------------------------------------------------

@router.get("/historico")
def historico(
    empresa_id: Optional[str] = Query(None),
    entidade: Optional[Literal[
        "empresa", "regra", "observacao", "protocolo", "protocolo_fluxo", "protocolo_parametro",
    ]] = Query(None),
    registro_id: Optional[str] = Query(None),
    limite: int = Query(200, ge=1, le=1000),
    current_user: User = Depends(require_conduta),
    session: Session = Depends(_sessao),
) -> dict:
    return {"historico": regras.historico(session, empresa_id, entidade, registro_id, limite)}
