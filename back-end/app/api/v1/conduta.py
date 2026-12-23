"""Conduta sugerida para a tela do médico (Conduta Médica): o objeto Conduta da API de Normalidade e Conduta
Sugerida, calculado para um documento já processado pelo ProntuAI, e a decisão do médico.

Trilha (migration 020, só linhas novas): cada chamada ao ml-exams em `conduta_sugestoes`, cada exibição da sugestão
em `conduta_exibicoes` (quem viu e quando) e cada decisão em `conduta_decisoes`. O POST da decisão também entra no
`audit_log` pelo middleware, enriquecido via `request.state.audit`.
"""
import asyncio
import logging
from datetime import datetime, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.core.auth import require_admin, require_conduta
from app.core.database import user_db
from app.models.user import User, somente_leitura
from app.services import faltantes_encontrados
from app.services.conduta import conduta_sugerida as cs
from app.services.conduta.fila_aprovacao import conduta_para_abertura, fila as fila_conduta

logger = logging.getLogger(__name__)

SituacaoAso = Literal["LIBERADO", "LIBERADO_COM_ENCAMINHAMENTO", "RETIDO", "INAPTO"]


router = APIRouter(tags=["Conduta sugerida"])


def _iso(valor) -> Optional[str]:
    return valor.isoformat() if hasattr(valor, "isoformat") else valor


def _decisao_registrada(document_id: str) -> Optional[dict]:
    """A última decisão do médico no documento, para a tela reabrir com o selo "Registrado"."""
    try:
        decisao = user_db.ultima_conduta_decisao(document_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[CONDUTA] Falha ao ler a decisão registrada: {type(exc).__name__}")
        return None
    if not decisao:
        return None
    return {
        "situacao_aso": decisao["situacao_final"],
        "decidido_em": _iso(decisao["decidido_em"]),
        "registrado_em": _iso(decisao["registrado_em"]),
        "decidido_por": decisao["user_email"],
    }


@router.get("/documents/{document_id}/conduta-sugerida")
async def conduta_do_documento(
    document_id: str,
    previa: bool = False,
    current_user: User = Depends(require_conduta),
) -> dict:
    """A sugestão de conduta do documento para a tela do médico. Abrir registra a exibição (o que o médico viu).

    `previa=true` (a lista do médico, antes de abrir): só o cálculo já guardado, sem esperar a fila, sem calcular
    (documento sem cálculo volta `{"guardado": false}`) e sem registrar exibição. O modal abre com ela na hora e
    a chamada normal, por trás, registra a exibição (10/12/2026).

    O Auditor (STC-1374) lê sempre como na prévia: este GET grava a exibição e pode calcular, e ele não altera nada.
    Documento sem cálculo volta `{"guardado": false}` e a tela dele mostra "Ainda não calculada"."""
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    if previa or somente_leitura(current_user):
        out = await asyncio.to_thread(conduta_para_abertura, document, True)
        if out.get("guardado") is False:
            if previa:
                return {"guardado": False}
            return {"guardado": False, "decisao_registrada": await asyncio.to_thread(_decisao_registrada, document_id)}
        out["exibicao_id"] = None
        out["decisao_registrada"] = await asyncio.to_thread(_decisao_registrada, document_id)
        return out
    # Aprovado há pouco, o documento pode estar na fila da aprovação: fura a fila (ou espera a fila terminar o que já
    # está calculando) em vez de chamar o modelo de novo.
    await fila_conduta.aguardar(document_id)
    # O cálculo guardado do documento, com a referência da empresa ao lado da faixa do laudo ("Regra Modec: acima de
    # 350 mg/dL"; None = Protocolo BR MED). Sem cálculo nenhum, calcula agora.
    out = await asyncio.to_thread(conduta_para_abertura, document)
    sugestao = out.get("conduta_sugerida") or {}
    acao = (out.get("acao_obrigatoria") or {}).get("acao")
    out["exibicao_id"] = None
    try:
        out["exibicao_id"] = await asyncio.to_thread(
            user_db.registrar_conduta_exibicao, document_id, out.get("sugestao_id"), sugestao.get("situacao_aso"),
            out.get("motivo_sem_sugestao"), sugestao.get("confianca"), out.get("versao_modelo"),
            current_user.id, current_user.email, acao,
        )
    except Exception as exc:  # noqa: BLE001 — a trilha não pode impedir o médico de ver a sugestão
        logger.warning(f"[CONDUTA] Falha ao registrar a exibição: {type(exc).__name__}")
    out["decisao_registrada"] = await asyncio.to_thread(_decisao_registrada, document_id)
    return out


def regras_da_sugestao(chamada: Optional[dict]) -> list[dict]:
    """As regras que dispararam na sugestão guardada (as particularidades da chamada já são só as disparadas), com as
    `chaves` que a regra lê, no mesmo corte de `conduta_sugerida._regras_disparadas`."""
    return [{"regra_id": p.get("regra_id"), "origem": p.get("origem"), "exame": p.get("exame") or "",
             "chaves": list(dict.fromkeys(map(cs._prefixo_do_campo, p.get("campos") or [])))}
            for p in ((chamada or {}).get("particularidades") or []) if isinstance(p, dict)]


# Síncrona de propósito: só lê o banco. É a coluna "Pontos de atenção" da lista contar as regras que dispararam, como
# o modal (STC-1260), sem montar features nem chamar o ml-exams: sem sugestão guardada, a lista vem vazia e a coluna
# conta só o laboratório.
@router.get("/documents/{document_id}/conduta-sugerida/regras")
def regras_disparadas_guardadas(
    document_id: str,
    current_user: User = Depends(require_conduta),
) -> dict:
    if not user_db.get_document_by_id(document_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    return {"regras": regras_da_sugestao(user_db.obter_conduta_sugestao(document_id, None))}


# Síncrona de propósito: só lê o banco, e o FastAPI a roda no pool de threads em vez de travar o loop.
@router.get("/documents/{document_id}/conduta-sugerida/detalhes")
def detalhes_da_sugestao(
    document_id: str,
    sugestao_id: Optional[int] = None,
    current_user: User = Depends(require_admin),
) -> dict:
    """O que foi enviado ao ml-exams e o que ele respondeu, mais o que o OCR leu do documento.

    Só para conferência na tela Conduta Médica (bloco recolhido, carregado ao abrir), e só para ADMIN. O texto do OCR é o mesmo que o
    PDF mostra a quem já tem acesso ao documento; nada disto sai do ProntuAI além das features, que já foram ao modelo.
    """
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    chamada = user_db.obter_conduta_sugestao(document_id, sugestao_id)
    resultado = ((chamada or {}).get("resposta") or {}).get("resultados") or [{}]
    payload = document.result_payload if isinstance(document.result_payload, dict) else {}
    return {
        "sugestao_id": (chamada or {}).get("id"),
        "caso_id": resultado[0].get("caso_id"),
        "request_id": (chamada or {}).get("request_id"),
        "versao_features": (chamada or {}).get("versao_features") or cs.VERSAO_FEATURES,
        "versao_modelo": (chamada or {}).get("versao_modelo"),
        "chamado_em": _iso((chamada or {}).get("criado_em")),
        "duracao_ms": (chamada or {}).get("duracao_ms"),
        "status_http": (chamada or {}).get("status_http"),
        "erro": (chamada or {}).get("erro"),
        # O corpo do POST /prever como foi enviado (sem o token, que vai no header).
        "requisicao": cs.requisicao_guardada(chamada),
        "features": (chamada or {}).get("features"),
        # Contrato v2: o que foi mandado como particularidade e de qual empresa (None = Protocolo BR MED).
        "particularidades": (chamada or {}).get("particularidades"),
        "particularidades_versao": (chamada or {}).get("particularidades_versao"),
        "empresa_id": (chamada or {}).get("empresa_id"),
        "empresa_fonte": (chamada or {}).get("empresa_fonte"),
        "resposta": (chamada or {}).get("resposta"),
        "exames_ocr": document.exams_ocr or [],
        "exames_brnet": document.exams_brnet or [],
        "exames_faltantes": faltantes_encontrados.faltantes(payload.get("tabela_comparacao") or []),
        # Dos faltantes, os que têm o laudo no documento: não seguram a conduta (`faltantes_encontrados`).
        "faltantes_encontrados": [{"exame": e["exame"], "motivo": e["motivo"]} for e in faltantes_encontrados.encontrados(
            document.ocr_markdown or "", payload.get("tabela_comparacao") or [],
            user_db.get_document_feedback(document.id))],
        "texto_ocr": document.ocr_markdown or "",
    }


_SITUACAO_EXIGIDA = {"reter_aso": "RETIDO", "inapto": "INAPTO"}


class CondutaFinal(BaseModel):
    situacao_aso: SituacaoAso
    observacao: Optional[str] = Field(None, max_length=4000)


class NormalidadeFinal(BaseModel):
    exame_id: str = Field(..., min_length=1, max_length=200)
    classificacao: Literal["normal", "alterado", "inconclusivo"]


class DecisaoMedico(BaseModel):
    """Corpo da decisão, no formato do `POST /v1/analises/{id}/decisao` da API. A sugestão que o médico viu e se ele
    concordou são conferidos aqui pela exibição registrada, não confiados ao cliente."""
    exibicao_id: Optional[int] = None
    sugestao_exibida: bool = False
    concordou_com_sugestao: Optional[bool] = None
    conduta_final: CondutaFinal
    normalidade_final: List[NormalidadeFinal] = Field(default_factory=list, max_length=200)
    decidido_em: datetime


def _na_conduta_medica(document) -> bool:
    """O documento está na Conduta Médica: enviado pelo médico ou aprovado pelo revisor (fila `medico`)."""
    if getattr(document, "origem", None) == "medico":
        return True
    return getattr(document, "validation_status", None) == "validated" and bool(getattr(document, "reviewed_by", None))


# Síncrona de propósito: só lê e grava no banco, e o FastAPI a roda no pool de threads em vez de travar o loop.
@router.post("/documents/{document_id}/conduta-decisao", status_code=status.HTTP_201_CREATED)
def registrar_decisao(
    document_id: str,
    corpo: DecisaoMedico,
    request: Request,
    current_user: User = Depends(require_conduta),
) -> dict:
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    if not _na_conduta_medica(document):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="Documento fora da Conduta Médica: ainda não foi aprovado pelo revisor")
    if corpo.exibicao_id:
        exibicao = user_db.obter_conduta_exibicao(document_id, exibicao_id=corpo.exibicao_id)
        if not exibicao:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="Exibição não é deste documento")
        regra = exibicao
    else:
        # Sem a exibição, a tela não mostrou sugestão (falhou ao carregar): não há concordância a medir. Antes valia a
        # última exibição do médico para o documento, que podia ser de outro dia (10/12/2026). A exigência da regra
        # continua valendo, pela última exibição do documento: o cálculo é feito uma vez e não muda.
        exibicao = None
        regra = user_db.obter_conduta_exibicao(document_id)
    situacao_sugerida = (exibicao or {}).get("situacao_aso")
    sugestao_exibida = bool(situacao_sugerida)
    final = corpo.conduta_final.situacao_aso
    observacao = (corpo.conduta_final.observacao or "").strip() or None
    # Contrato v6: a ação obrigatória (reter o ASO, inapto) é exigência da regra; mudar pede justificativa.
    exigida = _SITUACAO_EXIGIDA.get((regra or {}).get("acao_obrigatoria") or "")
    if exigida and final != exigida and not observacao:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"A regra exige {exigida}: escreva a justificativa na observação para registrar outra conduta",
        )
    # Sem sugestão exibida não há concordância a registrar (regra do PDF da API).
    concordou = (final == situacao_sugerida) if sugestao_exibida else None
    # Gravado em UTC sem fuso, como o resto do banco.
    decidido_em = corpo.decidido_em if corpo.decidido_em.tzinfo is None \
        else corpo.decidido_em.astimezone(timezone.utc).replace(tzinfo=None)
    registro = user_db.registrar_conduta_decisao(
        document_id, (exibicao or {}).get("id"), sugestao_exibida, situacao_sugerida, concordou, final,
        observacao, [n.model_dump() for n in corpo.normalidade_final],
        (exibicao or {}).get("versao_modelo"), decidido_em, current_user.id, current_user.email,
    )
    request.state.audit = {
        "action": "conduta.decisao.registrada",
        "resource": "document",
        "resource_id": document_id,
        "user_id": current_user.id,
        "user_email": current_user.email,
        "user_role": current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role),
        "clinic_id": current_user.clinic_id,
        "metadata": {"decisao_id": registro["id"], "situacao_final": final, "situacao_sugerida": situacao_sugerida,
                     "concordou_com_sugestao": concordou, "versao_modelo": (exibicao or {}).get("versao_modelo"),
                     "situacao_exigida": exigida, "seguiu_exigencia": (final == exigida) if exigida else None},
    }
    return {"decisao_id": registro["id"], "registrado_em": _iso(registro["registrado_em"]),
            "sugestao_exibida": sugestao_exibida, "situacao_sugerida": situacao_sugerida,
            "concordou_com_sugestao": concordou}
