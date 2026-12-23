"""
Endpoints para gerenciamento de documentos.
"""
from fastapi import APIRouter, HTTPException, status, Depends, Query, Request, BackgroundTasks
from fastapi.responses import FileResponse, Response
from typing import Annotated, Any, List, Optional
from pydantic import BaseModel, Field
from app.core.auth import (
    get_current_user,
    require_admin,
    require_checker,
    require_document_reader,
    require_roles,
)
from app.core.database import user_db
from app.models.user import User, UserRole, GLOBAL_READ_ROLES
from app.models.document import (
    Document,
    DocumentUpdate,
    DocumentQueue,
    PaginatedDocumentsResponse,
    PaginatedRevisoesResponse,
    previsao_liberacao_do_payload,
)
from app.core.logging import set_audit_context
from app.core.config import settings
from app.core import metrics
from app.services import drive_service, reordenacao_paginas
from app.services.review_timing import sanitizar_review_timing
from app.services.conduta import fila_aprovacao as fila_conduta
from app.services.conduta import alteracao as alteracao_medico
import asyncio
import logging
import time
import json
import threading
import mimetypes
import os
import re
import unicodedata
from urllib.parse import quote
from datetime import date, datetime, timedelta, timezone

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/documents", tags=["Documentos"])

_DOCS_CACHE: dict[str, dict] = {}
_DOCS_CACHE_MAX_SECONDS = 60
_DOCS_STALE_MAX_SECONDS = 300
_DOCS_CACHE_LOCK = threading.Lock()

def _compact_result_payload(payload: dict | None) -> dict | None:
    if not isinstance(payload, dict):
        return payload
    # Faz uma cópia rasa para não alterar o payload salvo em memória
    compact = dict(payload)
    ocr_result = compact.get("ocr_result")
    if isinstance(ocr_result, dict):
        ocr_result = dict(ocr_result)
        # Remover texto completo do OCR para reduzir payload
        if "text" in ocr_result:
            ocr_result["text"] = None
        compact["ocr_result"] = ocr_result
    return compact

def _juntar_payload(existente: dict, recebido: dict) -> dict:
    """O que a atualização manda por cima do que o documento já tem, sem apagar o resto (11/12/2026). A Checagem
    manda o payload da lista, que vem compacto (`ocr_result.text` nulo), e, no documento aberto pelo link fora da
    página carregada, só quem revisou e quando: substituir apagava o nome do paciente, a comparação e o OCR.
    Dicionário dentro de dicionário junta do mesmo jeito; nulo recebido não apaga o valor guardado."""
    junto = dict(existente)
    for chave, valor in recebido.items():
        atual = junto.get(chave)
        if isinstance(valor, dict) and isinstance(atual, dict):
            junto[chave] = _juntar_payload(atual, valor)
        elif valor is None and atual is not None:
            continue
        else:
            junto[chave] = valor
    return junto

def _get_cache_entry(cache_key: str) -> dict | None:
    with _DOCS_CACHE_LOCK:
        return _DOCS_CACHE.get(cache_key)

def _set_cache_entry(cache_key: str, documents: List[Document]) -> None:
    with _DOCS_CACHE_LOCK:
        _DOCS_CACHE[cache_key] = {
            "cached_at": time.monotonic(),
            "documents": documents,
            "refreshing": False,
        }

def _set_cache_refreshing(cache_key: str, refreshing: bool) -> None:
    with _DOCS_CACHE_LOCK:
        entry = _DOCS_CACHE.get(cache_key)
        if entry is not None:
            entry["refreshing"] = refreshing

def _load_documents(
    role: UserRole,
    clinic_id: str | None,
    compact: bool,
    user_id: str | None = None,
    incluir_medico: bool = False,
) -> List[Document]:
    if role in GLOBAL_READ_ROLES:
        # O enviado pelo médico só entra quando a fila é a dele (ver `list_documents_paged`).
        documents = user_db.get_all_documents(use_compact_payload=compact, incluir_medico=incluir_medico)
        logger.debug(f"[DOCUMENTS] {role.value} listou {len(documents)} documentos (todas clínicas)")
    else:
        if not clinic_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Usuário SENDER deve estar associado a uma clínica",
            )
        documents = user_db.get_documents_by_clinic(clinic_id, use_compact_payload=compact)
        if user_id:
            documents = [doc for doc in documents if doc.uploaded_by_user_id == user_id]
            logger.debug(
                "[DOCUMENTS] SENDER listou %d documentos (clinic_id: %s, user_id: %s)",
                len(documents),
                clinic_id,
                user_id,
            )
        else:
            logger.debug(
                "[DOCUMENTS] SENDER listou %d documentos (clinic_id: %s)",
                len(documents),
                clinic_id,
            )

    uploader_ids = list({doc.uploaded_by_user_id for doc in documents if doc.uploaded_by_user_id})
    uploader_map = {}
    if uploader_ids:
        try:
            uploaders = user_db.get_users_by_ids(uploader_ids)
            uploader_map = {u.id: u.email for u in uploaders}
        except Exception:
            uploader_map = {}

    for doc in documents:
        if not doc.uploaded_by_user_email:
            doc.uploaded_by_user_email = uploader_map.get(doc.uploaded_by_user_id)
        if compact:
            doc.ocr_markdown = None
            doc.result_payload = _compact_result_payload(doc.result_payload)

    return documents

def _refresh_cache_async(
    cache_key: str,
    role: UserRole,
    clinic_id: str | None,
    compact: bool,
    user_id: str | None,
) -> None:
    def _runner() -> None:
        try:
            documents = _load_documents(role, clinic_id, compact, user_id=user_id)
            _set_cache_entry(cache_key, documents)
            logger.debug("[DOCUMENTS] Cache refresh concluído key=%s rows=%d", cache_key, len(documents))
        except Exception as exc:
            logger.warning("[DOCUMENTS] Cache refresh falhou key=%s erro=%s", cache_key, exc)
        finally:
            _set_cache_refreshing(cache_key, False)

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()

def warm_documents_cache() -> None:
    try:
        documents = _load_documents(UserRole.ADMIN, None, True)
        _set_cache_entry("ADMIN:all:True", documents)
        logger.debug("[DOCUMENTS] Cache warmup concluído key=ADMIN:all:True rows=%d", len(documents))
    except Exception as exc:
        logger.warning("[DOCUMENTS] Cache warmup falhou: %s", exc)


def _status_from_validation(doc: Document) -> str:
    if doc.validation_status == "validated":
        return "approved"
    if doc.validation_status == "rejected":
        return "rejected"
    return "pending_review"


def _utc_sem_fuso(valor: datetime) -> datetime:
    """Instante em UTC sem tzinfo, o formato em que `uploaded_at` é gravado.

    O filtro de data chega com o fuso do browser ("2026-10-15T03:00:00.000Z"),
    e comparar datetime com e sem fuso levanta TypeError no Python.
    """
    if valor.tzinfo is None:
        return valor
    return valor.astimezone(timezone.utc).replace(tzinfo=None)


def _in_memory_paged_documents(
    docs: List[Document],
    *,
    page: int,
    page_size: int,
    queue: DocumentQueue | None,
    status_filter: str | None,
    search: str | None,
    sort_by: str,
    sort_dir: str,
    filter_clinic_id: str | None = None,
    uploaded_from: datetime | None = None,
    uploaded_to: datetime | None = None,
    previsao_from: date | None = None,
    previsao_to: date | None = None,
    aprovado_from: datetime | None = None,
    aprovado_to: datetime | None = None,
    origem: str | None = None,
    situacao_conduta: str | None = None,
) -> dict[str, Any]:
    normalized_search = (search or "").strip().lower()

    def _patient_name(doc: Document) -> str:
        payload = doc.result_payload if isinstance(doc.result_payload, dict) else {}
        name = payload.get("patient_name") or payload.get("patientName") or ""
        return name if isinstance(name, str) else ""

    filtered = docs
    if filter_clinic_id:
        filtered = [d for d in filtered if d.clinic_id == filter_clinic_id]
    if normalized_search:
        filtered = [
            d for d in filtered
            if normalized_search in (d.filename or "").lower()
            or normalized_search in (d.cpf or "").lower()
            or normalized_search in (d.uploaded_by_user_email or "").lower()
            or normalized_search in _patient_name(d).lower()
        ]
    if uploaded_from or uploaded_to:
        filtered = [
            d for d in filtered
            if d.uploaded_at
            and (not uploaded_from or _utc_sem_fuso(d.uploaded_at) >= uploaded_from)
            and (not uploaded_to or _utc_sem_fuso(d.uploaded_at) < uploaded_to)
        ]
    if previsao_from or previsao_to:
        def _na_previsao(doc: Document) -> bool:
            previsao = previsao_liberacao_do_payload(doc.result_payload)
            return bool(
                previsao
                and (not previsao_from or previsao >= previsao_from)
                and (not previsao_to or previsao <= previsao_to)
            )

        filtered = [d for d in filtered if _na_previsao(d)]
    if aprovado_from or aprovado_to:
        # Quando chegou ao médico: a aprovação do revisor ou, no enviado pelo médico, o envio.
        filtered = [
            d for d in filtered
            if (d.reviewed_at or d.uploaded_at)
            and (not aprovado_from or _utc_sem_fuso(d.reviewed_at or d.uploaded_at) >= aprovado_from)
            and (not aprovado_to or _utc_sem_fuso(d.reviewed_at or d.uploaded_at) < aprovado_to)
        ]

    # O enviado pelo médico só existe na fila dele, como em `list_documents_paged` do Postgres.
    if queue != DocumentQueue.MEDICO:
        filtered = [d for d in filtered if getattr(d, "origem", None) is None]

    summary_counts ={"approved": 0, "rejected": 0, "pending_review": 0, "total": len(filtered)}
    for doc in filtered:
        summary_counts[_status_from_validation(doc)] += 1

    if queue == DocumentQueue.PENDENTES:
        filtered = [d for d in filtered if d.validation_status not in ("validated", "reenvio")]
    elif queue == DocumentQueue.CHECAGEM:
        filtered = [
            d for d in filtered
            if d.validation_status in {"validated", "pending"}
            or (d.validation_status == "rejected" and not d.reviewed_by)
        ]
    elif queue == DocumentQueue.MEDICO:
        # O enviado pelo próprio médico entra direto, sem revisor e com ou sem alteração.
        do_medico = [d for d in filtered if getattr(d, "origem", None) == "medico"]
        filtered = [d for d in filtered if d.validation_status == "validated" and d.reviewed_by]
        # Como no banco: "Deseja encaminhar para análise médica" marcado vai sempre; com alteração vai marcado ou
        # não; desmarcado e sem alteração, não vai. NULL (antes do checkbox): o liberado pelo ML conta como marcado e
        # o resto só vai com alteração.
        ids = [d.id for d in filtered]
        sem_alteracao = getattr(user_db, "documentos_sem_alteracao", None)
        liberados_pelo_ml = getattr(user_db, "documentos_liberados_pelo_ml", None)
        fora = sem_alteracao(ids) if callable(sem_alteracao) and ids else set()
        liberados = liberados_pelo_ml(ids) if callable(liberados_pelo_ml) and ids else set()
        filtered = [
            d for d in filtered
            if getattr(d, "encaminhar_medico", None) is True
            or d.id not in fora
            or (getattr(d, "encaminhar_medico", None) is None and d.id in liberados)
        ]
        filtered = do_medico + [d for d in filtered if getattr(d, "origem", None) != "medico"]
        # Filtro Origem da tela: só os enviados pelo médico ou só os que vieram da Checagem.
        if origem == "medico":
            filtered = [d for d in filtered if getattr(d, "origem", None) == "medico"]
        elif origem == "checagem":
            filtered = [d for d in filtered if getattr(d, "origem", None) != "medico"]
        # A decisão gravada do médico: a coluna Situação e o filtro Aguardando/Registrado.
        por_documento = getattr(user_db, "decisoes_por_documento", None)
        decisoes = por_documento([d.id for d in filtered]) if callable(por_documento) and filtered else {}
        for d in filtered:
            d.conduta_decisao = decisoes.get(d.id)
        if situacao_conduta == "registrado":
            filtered = [d for d in filtered if d.conduta_decisao]
        elif situacao_conduta == "aguardando":
            filtered = [d for d in filtered if not d.conduta_decisao]

    if status_filter == "approved":
        filtered = [d for d in filtered if d.validation_status == "validated"]
    elif status_filter == "rejected":
        filtered = [d for d in filtered if d.validation_status == "rejected"]
    elif status_filter == "pending_review":
        filtered = [d for d in filtered if d.validation_status in {"pending", None}]

    def _to_ts(value: Any) -> float:
        if not value:
            return 0.0
        try:
            return value.timestamp()
        except Exception:
            return 0.0

    reverse = sort_dir.lower() != "asc"
    if sort_by == "updated_at":
        filtered.sort(key=lambda d: _to_ts(d.updated_at), reverse=reverse)
    elif sort_by == "reviewed_at":
        filtered.sort(key=lambda d: _to_ts(d.reviewed_at or d.uploaded_at), reverse=reverse)
    elif sort_by == "filename":
        filtered.sort(key=lambda d: (d.filename or "").lower(), reverse=reverse)
    elif sort_by == "cpf":
        filtered.sort(key=lambda d: (d.cpf or "").lower(), reverse=reverse)
    elif sort_by == "status":
        filtered.sort(key=lambda d: (d.validation_status or "").lower(), reverse=reverse)
    elif sort_by == "previsao":
        # O mesmo ORDER BY do banco: desempate pelo envio mais recente (o sort
        # do Python é estável) e quem não tem previsão no fim.
        filtered.sort(key=lambda d: _to_ts(d.uploaded_at), reverse=True)
        com_previsao = [d for d in filtered if previsao_liberacao_do_payload(d.result_payload)]
        sem_previsao = [d for d in filtered if not previsao_liberacao_do_payload(d.result_payload)]
        com_previsao.sort(key=lambda d: previsao_liberacao_do_payload(d.result_payload), reverse=reverse)
        filtered = com_previsao + sem_previsao
    else:
        filtered.sort(key=lambda d: _to_ts(d.uploaded_at), reverse=reverse)

    total_items = len(filtered)
    total_pages = max(1, (total_items + page_size - 1) // page_size)
    safe_page = max(1, min(page, total_pages))
    start = (safe_page - 1) * page_size
    end = start + page_size
    items = filtered[start:end]

    return {
        "items": items,
        "page": safe_page,
        "page_size": page_size,
        "total_items": total_items,
        "total_pages": total_pages,
        "has_next": safe_page < total_pages,
        "summary_counts": summary_counts,
    }


def _attach_clinic_names(documents: list[Document]) -> None:
    """Preenche clinic_name sem expor dados administrativos da clínica."""
    if not documents or not hasattr(user_db, "get_clinic_by_id"):
        return

    clinic_name_cache: dict[str, str | None] = {}
    for doc in documents:
        if getattr(doc, "clinic_name", None) or not getattr(doc, "clinic_id", None):
            continue
        if doc.clinic_id not in clinic_name_cache:
            clinic = user_db.get_clinic_by_id(doc.clinic_id)
            clinic_name_cache[doc.clinic_id] = clinic.name if clinic else None
        doc.clinic_name = clinic_name_cache.get(doc.clinic_id)


@router.get("/paged", response_model=PaginatedDocumentsResponse)
def list_documents_paged(
    current_user: User = Depends(require_document_reader),
    queue: DocumentQueue | None = Query(None, description="Fila para otimizar a consulta"),
    compact: bool = Query(True, description="Remove campos pesados do payload para melhorar performance"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = Query(None, max_length=120),
    status_filter: str | None = Query(None, pattern="^(approved|rejected|pending_review)$"),
    sort_by: str = Query("uploaded_at", pattern="^(uploaded_at|updated_at|filename|cpf|status|previsao|reviewed_at)$"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    filter_clinic_id: str | None = Query(None, alias="clinic_id", description="Filtra documentos de uma clínica específica"),
    uploaded_from: datetime | None = Query(None, description="Enviados a partir deste instante (inclusive), ISO 8601"),
    uploaded_to: datetime | None = Query(None, description="Enviados antes deste instante (exclusive), ISO 8601"),
    previsao_from: date | None = Query(None, description="Previsão de liberação a partir deste dia (inclusive), AAAA-MM-DD"),
    previsao_to: date | None = Query(None, description="Previsão de liberação até este dia (inclusive), AAAA-MM-DD"),
    # `Annotated` para o padrão ser None de verdade quando a função é chamada
    # direto (os testes fazem isso): com `= Query(None)` viria o objeto Query.
    aprovado_from: Annotated[
        datetime | None, Query(description="Aprovados pelo revisor a partir deste instante (inclusive), ISO 8601")
    ] = None,
    aprovado_to: Annotated[
        datetime | None, Query(description="Aprovados pelo revisor antes deste instante (exclusive), ISO 8601")
    ] = None,
    origem: Annotated[
        str | None,
        Query(pattern="^(medico|checagem)$",
              description="Fila medico: medico = enviados pelo médico; checagem = aprovados pelo revisor"),
    ] = None,
    situacao_conduta: Annotated[
        str | None,
        Query(pattern="^(aguardando|registrado)$",
              description="Fila medico: registrado = com decisão do médico; aguardando = sem decisão"),
    ] = None,
    conduta_ml: Annotated[
        str | None,
        Query(pattern="^liberado$",
              description="Fila checagem: liberado = só os que o ML liberou logo após o envio"),
    ] = None,
):
    """
    Lista documentos com paginação e filtros server-side.
    """
    uploaded_from = _utc_sem_fuso(uploaded_from) if uploaded_from else None
    uploaded_to = _utc_sem_fuso(uploaded_to) if uploaded_to else None
    if uploaded_from and uploaded_to and uploaded_from >= uploaded_to:
        raise HTTPException(
            status_code=422,  # literal: o nome da constante mudou entre versões do Starlette
            detail="uploaded_from deve ser anterior a uploaded_to.",
        )
    aprovado_from = _utc_sem_fuso(aprovado_from) if aprovado_from else None
    aprovado_to = _utc_sem_fuso(aprovado_to) if aprovado_to else None
    if aprovado_from and aprovado_to and aprovado_from >= aprovado_to:
        raise HTTPException(status_code=422, detail="aprovado_from deve ser anterior a aprovado_to.")
    # Pontas inclusas: o mesmo dia nas duas é um dia só, e vale.
    if previsao_from and previsao_to and previsao_from > previsao_to:
        raise HTTPException(
            status_code=422,
            detail="previsao_from deve ser igual ou anterior a previsao_to.",
        )

    try:
        role = current_user.role
        user_id = current_user.id if role == UserRole.SENDER else None
        clinic_id = current_user.clinic_id

        # SENDER já é limitado à própria clínica; ignora filtro externo
        if role == UserRole.SENDER:
            filter_clinic_id = None

        if hasattr(user_db, "list_documents_paged"):
            payload = user_db.list_documents_paged(
                role=role,
                clinic_id=clinic_id,
                user_id=user_id,
                queue=queue.value if queue else None,
                page=page,
                page_size=page_size,
                use_compact_payload=compact,
                search=search,
                status_filter=status_filter,
                sort_by=sort_by,
                sort_dir=sort_dir,
                filter_clinic_id=filter_clinic_id,
                uploaded_from=uploaded_from,
                uploaded_to=uploaded_to,
                previsao_from=previsao_from,
                previsao_to=previsao_to,
                aprovado_from=aprovado_from,
                aprovado_to=aprovado_to,
                origem=origem,
                situacao_conduta=situacao_conduta,
                conduta_ml=conduta_ml,
            )
        else:
            docs = _load_documents(
                role,
                clinic_id,
                compact,
                user_id=user_id,
                incluir_medico=queue == DocumentQueue.MEDICO,
            )
            payload = _in_memory_paged_documents(
                docs,
                page=page,
                page_size=page_size,
                queue=queue,
                status_filter=status_filter,
                search=search,
                sort_by=sort_by,
                sort_dir=sort_dir,
                filter_clinic_id=filter_clinic_id,
                uploaded_from=uploaded_from,
                uploaded_to=uploaded_to,
                previsao_from=previsao_from,
                previsao_to=previsao_to,
                aprovado_from=aprovado_from,
                aprovado_to=aprovado_to,
                origem=origem,
                situacao_conduta=situacao_conduta,
            )

        items = payload.get("items", [])
        _attach_clinic_names(items)

        if role == UserRole.SENDER and current_user.email:
            for doc in items:
                if doc.uploaded_by_user_id == current_user.id and not doc.uploaded_by_user_email:
                    doc.uploaded_by_user_email = current_user.email

        return PaginatedDocumentsResponse(
            items=items,
            page=int(payload.get("page", page)),
            page_size=int(payload.get("page_size", page_size)),
            total_items=int(payload.get("total_items", 0)),
            total_pages=int(payload.get("total_pages", 1)),
            has_next=bool(payload.get("has_next", False)),
            summary_counts=payload.get("summary_counts") or {},
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Erro ao listar documentos paginados: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Erro ao listar documentos paginados."
        ) from exc

@router.get("/revisoes", response_model=PaginatedRevisoesResponse)
async def list_revisoes(
    current_user: User = Depends(require_admin),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    cpf: str | None = Query(None, max_length=20),
    revisor: str | None = Query(None, max_length=120),
    status_filter: str | None = Query(None, pattern="^(validated|rejected|pending)$"),
    texto: str | None = Query(None, max_length=120),
    so_com_justificativa: bool = Query(False),
):
    """
    Tela de Revisões (`/admin/validacoes`), paginada e do mais recente para o
    mais antigo. Substitui o `GET /v1/documents` inteiro que a tela baixava.
    """
    payload = user_db.list_revisoes_paged(
        page=page,
        page_size=page_size,
        cpf=cpf,
        revisor=revisor,
        status=status_filter,
        texto=texto,
        so_com_justificativa=so_com_justificativa,
    )
    return PaginatedRevisoesResponse(**payload)


@router.get("", response_model=List[Document])
async def list_documents(
    request: Request,
    current_user: User = Depends(require_document_reader),
    compact: bool = Query(True, description="Remove campos pesados do payload para melhorar performance"),
    cache_seconds: int = Query(5, ge=0, le=_DOCS_CACHE_MAX_SECONDS, description="Cache em memória para aliviar latência do DB"),
    stale_seconds: int = Query(30, ge=0, le=_DOCS_STALE_MAX_SECONDS, description="Permite retornar cache expirado enquanto atualiza em background")
):
    """
    Lista documentos processados.

    - SENDER: retorna apenas documentos da própria clínica
    - CHECKER/ADMIN: retorna documentos de todas as clínicas
    """
    try:
        client_ip = request.headers.get("x-forwarded-for") or (request.client.host if request.client else "unknown")
        user_agent = request.headers.get("user-agent") or "unknown"
        referer = request.headers.get("referer") or "unknown"
        logger.debug(
            "[DOCUMENTS] request user=%s ip=%s ua=%s referer=%s",
            current_user.email,
            client_ip,
            user_agent,
            referer,
        )
        if current_user.role == UserRole.SENDER:
            cache_key = f"{current_user.role.value}:{current_user.clinic_id or 'all'}:{current_user.id}:{compact}"
        else:
            cache_key = f"{current_user.role.value}:{current_user.clinic_id or 'all'}:{compact}"
        now = time.monotonic()
        if cache_seconds > 0:
            cached = _get_cache_entry(cache_key)
            if cached:
                cached_at = cached["cached_at"]
                cached_docs = cached["documents"]
                age = now - cached_at
                if age <= cache_seconds:
                    logger.debug("[DOCUMENTS] Cache hit (fresh %.0fs) key=%s rows=%d", age, cache_key, len(cached_docs))
                    return cached_docs
                if stale_seconds > 0 and age <= stale_seconds:
                    if not cached.get("refreshing"):
                        _set_cache_refreshing(cache_key, True)
                        _refresh_cache_async(
                            cache_key,
                            current_user.role,
                            current_user.clinic_id,
                            compact,
                            current_user.id if current_user.role == UserRole.SENDER else None,
                        )
                    logger.debug("[DOCUMENTS] Cache hit (stale %.0fs) key=%s rows=%d", age, cache_key, len(cached_docs))
                    return cached_docs

        start_time = time.perf_counter()
        documents = _load_documents(
            current_user.role,
            current_user.clinic_id,
            compact,
            user_id=current_user.id if current_user.role == UserRole.SENDER else None,
        )
        _attach_clinic_names(documents)

        if current_user.role == UserRole.SENDER and current_user.email:
            for doc in documents:
                if doc.uploaded_by_user_id == current_user.id:
                    doc.uploaded_by_user_email = current_user.email

        if cache_seconds > 0:
            _set_cache_entry(cache_key, documents)

        elapsed = time.perf_counter() - start_time
        try:
            payload_size = len(json.dumps([doc.dict() for doc in documents], default=str).encode("utf-8"))
            logger.debug(f"[DOCUMENTS] Listagem concluída em {elapsed:.2f}s | payload ~{payload_size / 1024:.1f} KB | compact={compact}")
        except Exception:
            logger.debug(f"[DOCUMENTS] Listagem concluída em {elapsed:.2f}s | compact={compact}")

        return documents
    except Exception as e:
        logger.exception(f"Erro ao listar documentos: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao listar documentos: {str(e)}"
        )


@router.get("/{document_id}", response_model=Document)
async def get_document(document_id: str, current_user: User = Depends(require_document_reader)):
    """
    Obtém detalhes de um documento específico.

    - SENDER: apenas se o documento pertencer à sua clínica
    - CHECKER/ADMIN: qualquer documento
    """
    try:
        document = user_db.get_document_by_id(document_id)

        if not document:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Documento não encontrado"
            )

        # Verificar permissão
        if current_user.role == UserRole.SENDER:
            if not current_user.clinic_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Usuário SENDER deve estar associado a uma clínica"
                )
            if document.clinic_id != current_user.clinic_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Você não tem permissão para acessar este documento"
                )

        logger.debug(f"[DOCUMENTS] {current_user.email} acessou documento {document_id}")
        # A conduta sugerida pelo ML (o modal da Checagem aberto por link): informação médica, nunca para a clínica.
        if current_user.role != UserRole.SENDER and hasattr(user_db, "obter_conduta_ml"):
            try:
                conduta_ml = user_db.obter_conduta_ml(document_id)
            except Exception as conduta_error:  # noqa: BLE001 — o modal segue sem a etiqueta
                logger.warning("[CONDUTA] conduta do ML de %s não lida: %s", document_id, type(conduta_error).__name__)
                conduta_ml = None
            if conduta_ml:
                document.conduta_ml = conduta_ml.get("situacao_aso")
                document.liberado_pelo_ml = fila_conduta.liberado_pelo_ml(conduta_ml)
        return document

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao obter documento {document_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao obter documento: {str(e)}"
        )


@router.post("/{document_id}/complemento", response_model=Document)
async def marcar_como_complemento(
    document_id: str,
    request: Request,
    current_user: User = Depends(
        require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.SENDER])
    ),
):
    """
    Devolve à Checagem um documento marcado como reenvio de prontuário já
    liberado, quando a clínica ou o revisor dizem que era complemento.

    É a saída para o que a detecção não enxerga: o laudo de um exame que a IA
    deu como encontrado porque estava listado no ASO. O documento volta ao
    status que a IA tinha decidido (ver app/services/reenvio_service.py).

    - SENDER: apenas documento da sua clínica
    - CHECKER/MANAGER/ADMIN: qualquer documento
    """
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    if not current_user.tem_papel(UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER):
        if not current_user.clinic_id or document.clinic_id != current_user.clinic_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Você não tem permissão para acessar este documento",
            )
    if document.validation_status != "reenvio":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="O documento não está marcado como reenvio de prontuário já liberado",
        )

    atualizado = user_db.desfazer_reenvio(document_id, por=current_user.email)
    if not atualizado:
        # Outra pessoa desfez entre a leitura e a escrita.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="O documento não está marcado como reenvio de prontuário já liberado",
        )
    request.state.audit = {
        "action": "documents.reenvio.complemento",
        "resource": "documents",
        "resource_id": document_id,
        "metadata": {"reenvio_de": document.reenvio_de, "status_ia": atualizado.validation_status},
    }
    logger.info(
        "[REENVIO] %s devolveu à Checagem o documento %s (era reenvio de %s)",
        current_user.email,
        document_id,
        document.reenvio_de,
    )
    return atualizado


class EnviosAnterioresEntrada(BaseModel):
    hashes: List[str] = Field(..., max_length=100)


@router.post("/envios-anteriores")
async def envios_anteriores(
    entrada: EnviosAnterioresEntrada,
    current_user: User = Depends(require_document_reader),
):
    """
    Antes de enviar: para cada PDF (pelo SHA-256 que o navegador calcula), o
    envio anterior com o mesmo arquivo, se houver — quando foi e em que pé
    está. A tela de envio pergunta "Foi identificado o envio deste prontuário
    em DD/MM. Deseja continuar?". Só recebe o hash, nunca o arquivo.

    - SENDER: só os envios da própria clínica (e do mesmo credenciado do BRNET)
    - demais leitores: todos
    """
    hashes = [h.lower() for h in entrada.hashes if re.fullmatch(r"[0-9a-fA-F]{64}", h or "")]
    restrito = not current_user.tem_papel(UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.CURATOR)
    if restrito and not current_user.clinic_id:
        return {"envios": {}}
    return {"envios": user_db.envios_por_hash(hashes, current_user.clinic_id if restrito else None)}


@router.get("/reenvios/por-clinica")
async def reenvios_por_clinica(
    dias: int = Query(30, ge=1, le=180),
    current_user: User = Depends(
        require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.CURATOR, UserRole.AUDITOR])
    ),
):
    """
    Clínicas que reenviaram prontuário nos últimos `dias`, da que mais reenvia
    para a que menos: envios, reenvios (de liberado ou de prontuário ainda em
    revisão), devolvidos como complemento e o último reenvio. O reenvio não
    entra na Checagem; é por aqui que a operação vê quem orientar.
    """
    desde = datetime.utcnow() - timedelta(days=dias)
    return {"dias": dias, "clinicas": user_db.reenvios_por_clinica(desde)}


@router.get("/{document_id}/envios")
def envios_do_colaborador(document_id: str, current_user: User = Depends(require_document_reader)):
    """
    Os envios do mesmo colaborador ligados a este documento — o original de que
    ele é reenvio, os reenvios, os complementos e os outros envios do mesmo
    pedido do BRNET ou do mesmo CPF —, para o histórico no detalhe.

    - SENDER: só documento da sua clínica, e só os envios dela, sem quem revisou
    - demais leitores: tudo, com o e-mail e o nome do revisor de cada envio —
      é o que o aviso de reenvio da Checagem mostra ("revisado por Fulana em ...")
    """
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    restrito = not current_user.tem_papel(*GLOBAL_READ_ROLES)
    if restrito and (not current_user.clinic_id or document.clinic_id != current_user.clinic_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Você não tem permissão para acessar este documento")
    envios = user_db.envios_relacionados(document_id)
    if restrito:
        envios = [envio for envio in envios if envio.get("clinic_id") == current_user.clinic_id]
        return {
            "envios": [{k: v for k, v in envio.items() if k not in ("clinic_id", "revisado_por")} for envio in envios]
        }
    nomes: dict[str, Optional[str]] = {}
    for envio in envios:
        email = envio.get("revisado_por")
        if email and email not in nomes:
            try:
                revisor = user_db.get_user_by_email(email)
            except Exception:  # sem o nome, o aviso mostra o e-mail
                revisor = None
            nomes[email] = getattr(revisor, "name", None) or None
    return {
        "envios": [
            {
                **{k: v for k, v in envio.items() if k != "clinic_id"},
                "revisado_por_nome": nomes.get(envio.get("revisado_por")),
            }
            for envio in envios
        ]
    }


def _pdf_reordenado_na_leitura(document: Document, caminho: str) -> bytes | None:
    """
    O PDF na ordem do OCR, quando o envio não conseguiu regravar o arquivo
    (`v1_brmed._reordenar_arquivo_guardado`). None no caso comum: o arquivo em
    disco já está na ordem certa.
    """
    payload = document.result_payload if isinstance(document.result_payload, dict) else {}
    reordenacao = payload.get("reordenacao_paginas")
    if not isinstance(reordenacao, dict) or not reordenacao.get("reordenar_na_leitura"):
        return None
    try:
        with open(caminho, "rb") as arquivo:
            return reordenacao_paginas.reordenar_pdf(arquivo.read(), reordenacao["ordem"])
    except Exception as erro:
        logger.error("[DOCUMENTS] Falha ao reordenar o PDF na leitura doc_id=%s: %s", document.id, type(erro).__name__)
        return None


@router.get("/{document_id}/view")
async def view_document(document_id: str, current_user: User = Depends(require_document_reader)):
    """
    Retorna o arquivo original do documento para visualização.

    - SENDER: apenas documentos próprios
    - CHECKER/ADMIN: qualquer documento
    """
    try:
        document = user_db.get_document_by_id(document_id)

        if not document:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Documento não encontrado"
            )

        if current_user.role == UserRole.SENDER:
            if document.uploaded_by_user_id != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Você não tem permissão para acessar este documento"
                )

        base_dir = os.path.abspath(settings.DOCUMENT_STORAGE_DIR)
        base_dir_prefix = base_dir + os.sep
        candidate_paths: list[str] = []
        file_path = getattr(document, "file_path", None)

        def add_candidate(path: str | None) -> None:
            if not path:
                return
            if path not in candidate_paths:
                candidate_paths.append(path)

        def safe_filename(filename: str | None) -> str:
            base = os.path.basename(filename or "documento")
            safe = re.sub(r"[^A-Za-z0-9._-]", "_", base)
            return safe or "documento"

        add_candidate(file_path)
        # Se vier path relativo, resolve dentro do diretório de uploads
        if file_path and not os.path.isabs(file_path):
            add_candidate(os.path.join(base_dir, file_path))
        # Fallback para paths absolutos antigos: tenta basename no diretório atual
        if file_path:
            add_candidate(os.path.join(base_dir, os.path.basename(file_path)))

        # Fallback por NOME do arquivo, só para registros antigos sem file_path
        # persistido. O `if not file_path` não é detalhe: o casamento por sufixo
        # abaixo aceita qualquer "<prefixo>_<nome_sanitizado>", e nomes originais
        # repetem muito neste domínio (exame.pdf, resultado.pdf). Com file_path
        # gravado e o arquivo ausente — o que passou a ser comum depois do
        # arquivamento no Drive — este fallback encontraria o arquivo de OUTRO
        # paciente com o mesmo nome original e o serviria como se fosse deste
        # documento; pior, o update logo abaixo gravaria esse caminho errado no
        # file_path, tornando a troca permanente. Quando há file_path, arquivo
        # ausente tem de virar 404/410, nunca o PDF de outra pessoa.
        if not file_path:
            original_safe_name = safe_filename(document.filename)
            add_candidate(os.path.join(base_dir, original_safe_name))
            try:
                for entry in os.scandir(base_dir):
                    if not entry.is_file():
                        continue
                    if entry.name == original_safe_name or entry.name.endswith(f"_{original_safe_name}"):
                        add_candidate(entry.path)
            except FileNotFoundError:
                pass

        resolved_path: str | None = None
        for candidate in candidate_paths:
            abs_candidate = os.path.abspath(candidate)
            if not abs_candidate.startswith(base_dir_prefix):
                continue
            if os.path.exists(abs_candidate):
                resolved_path = abs_candidate
                break

        if not resolved_path:
            # Arquivado pela política de retenção e sumiço por defeito exigem
            # respostas diferentes: o primeiro é esperado e tem caminho de
            # recuperação; o segundo é bug e precisa continuar aparecendo como
            # 404. `archived_at` é escrito pelo job de arquivamento
            # (ops/deploy/archive_documents_to_drive.sh) só depois de verificar
            # a cópia no Drive por checksum.
            archived_at = getattr(document, "archived_at", None)
            if archived_at:
                logger.info(
                    "[DOCUMENTS] Visualização de documento arquivado doc_id=%s archived_at=%s",
                    document_id,
                    archived_at,
                )
                raise HTTPException(
                    status_code=status.HTTP_410_GONE,
                    detail={
                        "code": "documento_arquivado",
                        # Sem a data: archived_at está em UTC e o fuso é de
                        # quem lê. O front monta a frase com a data local;
                        # esta serve a quem consome a API diretamente.
                        "message": (
                            "Este documento foi arquivado e não está mais disponível "
                            "para visualização. Para recuperá-lo, entre em contato com "
                            f"{settings.DOCUMENT_ARCHIVE_CONTACT}."
                        ),
                        "archived_at": archived_at.isoformat(),
                        "filename": document.filename,
                        "contact": settings.DOCUMENT_ARCHIVE_CONTACT,
                    },
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Arquivo do documento não encontrado"
            )

        # Se o path salvo estava fora do padrão atual, atualiza para evitar novos 404
        try:
            if os.path.abspath(file_path) != resolved_path:
                user_db.update_document(document_id=document_id, file_path=resolved_path)
        except Exception as update_error:
            logger.warning(f"Falha ao atualizar file_path do documento {document_id}: {update_error}")

        display_filename = unicodedata.normalize("NFC", document.filename or "documento")
        media_type, _ = mimetypes.guess_type(display_filename)
        reordenado = await asyncio.to_thread(_pdf_reordenado_na_leitura, document, resolved_path)
        if reordenado is not None:
            response = Response(reordenado, media_type="application/pdf")
        else:
            response = FileResponse(
                resolved_path,
                media_type=media_type or "application/octet-stream",
                filename=display_filename,
            )
        ascii_fallback = re.sub(r'[^\x20-\x7e]', "_", display_filename).replace('"', "_").replace("\\", "_") or "documento"
        response.headers["Content-Disposition"] = (
            f'inline; filename="{ascii_fallback}"; '
            f"filename*=UTF-8''{quote(display_filename, safe='')}"
        )
        return response

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao visualizar documento {document_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao visualizar documento: {str(e)}"
        )


@router.patch("/{document_id}", response_model=Document)
async def update_document(
    document_id: str,
    payload: DocumentUpdate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_checker),
    request: Request = None,
):
    """
    Atualiza status de validação e dados do documento.

    - CHECKER/ADMIN: atualiza status de validação e payload de revisão
    """
    try:
        document = user_db.get_document_by_id(document_id)
        if not document:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")

        approval_reason = payload.approval_reason
        rejection_reason = payload.rejection_reason
        payload_result = payload.result_payload if isinstance(payload.result_payload, dict) else None
        existing_result = document.result_payload if isinstance(document.result_payload, dict) else None
        reviewed_by = None
        reviewed_at = None
        if payload_result is not None:
            if approval_reason is None:
                approval_reason = payload_result.get("approvalReason")
            if rejection_reason is None:
                rejection_reason = payload_result.get("rejectionReason")
            reviewed_by = payload_result.get("reviewed_by") or payload_result.get("reviewedBy")
            reviewed_at = payload_result.get("reviewed_at") or payload_result.get("reviewedAt")

        existing_reviewed_by = None
        existing_reviewed_at = None
        if existing_result is not None:
            existing_reviewed_by = existing_result.get("reviewed_by") or existing_result.get("reviewedBy")
            existing_reviewed_at = existing_result.get("reviewed_at") or existing_result.get("reviewedAt")

        if not reviewed_by:
            reviewed_by = existing_reviewed_by
        if not reviewed_at:
            reviewed_at = existing_reviewed_at

        is_human_reviewer = current_user.tem_papel(UserRole.ADMIN, UserRole.CHECKER, UserRole.MANAGER)
        effective_status = payload.validation_status or document.validation_status

        if effective_status == "validated" and is_human_reviewer and not reviewed_by:
            reviewed_by = current_user.email
            reviewed_at = reviewed_at or datetime.utcnow().isoformat()
            merged_payload = dict(payload_result) if payload_result is not None else dict(existing_result or {})
            merged_payload["reviewed_by"] = reviewed_by
            merged_payload["reviewed_at"] = reviewed_at
            payload.result_payload = merged_payload
            payload_result = merged_payload
        if isinstance(payload.result_payload, dict) and existing_result:
            payload.result_payload = _juntar_payload(existing_result, payload.result_payload)
        reviewed_at_dt = None
        if reviewed_at:
            try:
                reviewed_at_dt = datetime.fromisoformat(str(reviewed_at).replace("Z", "+00:00"))
            except Exception:
                reviewed_at_dt = None

        # Uma decisão de verdade é a decisão humana sobre um documento que ainda
        # não tinha revisor, ou uma mudança de status.
        #
        # Não basta comparar o status: a fila da checagem inclui documentos que a
        # IA já marcou "validated" aguardando confirmação humana (ver o filtro de
        # DocumentQueue.CHECAGEM acima). Nesses, aprovar manda o MESMO status que
        # já está no banco — e a comparação sozinha descartaria em silêncio o
        # caminho mais comum de todos. O `not document.reviewed_by` cobre isso e
        # continua bloqueando retry: depois da primeira decisão o revisor está
        # gravado, então o segundo PATCH idêntico não conta de novo.
        e_decisao = (
            payload.validation_status in ("validated", "rejected")
            and is_human_reviewer
            and (
                payload.validation_status != document.validation_status
                or not document.reviewed_by
            )
        )
        # "Deseja encaminhar para análise médica" (11/12/2026): a escolha do revisor só é gravada na aprovação. O ML
        # ainda não rodou (roda depois, marcado ou não); a fila do médico é que confere a escolha.
        encaminhar_medico = (
            payload.encaminhar_medico if e_decisao and payload.validation_status == "validated" else None
        )
        # A observação para o médico vai junto da escolha, e só na aprovação. "" = o revisor deixou o campo vazio.
        observacao_encaminhamento = (
            (payload.observacao_encaminhamento or "").strip()
            if e_decisao and payload.validation_status == "validated" and payload.observacao_encaminhamento is not None
            else None
        )
        review_timing = (
            sanitizar_review_timing(payload.review_timing, document_id) if e_decisao else None
        )
        # Conferência das páginas de outra pessoa antes de aprovar (21/12/2026). Vai para a trilha pelo
        # `request.state.audit` (o `set_audit_context` lá embaixo não chega ao middleware); só `metadata`, para a
        # ação continuar a de sempre (`patch:/v1/documents/...`) nas consultas que já existem.
        if request is not None and e_decisao and payload.validation_status == "validated" and payload.conferencia_divergencias:
            # Mescla com o que já estiver lá (mesma convenção de `app/core/auth.py`), sem apagar outra anotação.
            estado = getattr(request.state, "audit", None) or {}
            request.state.audit = {
                **estado,
                "metadata": {
                    **(estado.get("metadata") or {}),
                    "conferencia_divergencias": [c.model_dump() for c in payload.conferencia_divergencias],
                },
            }
        # Motivos estruturados só valem para documento que termina rejeitado.
        # Quem volta atrás e aprova leva junto os códigos da rejeição anterior —
        # senão a contagem por motivo somaria documento que hoje está aprovado.
        rejection_codes = None
        if effective_status == "rejected" and payload.rejection_codes is not None:
            rejection_codes = [c.model_dump(exclude_none=True) for c in payload.rejection_codes]
        elif effective_status == "validated" and getattr(document, "rejection_codes", None):
            rejection_codes = []

        try:
            updated = user_db.update_document(
                document_id=document_id,
                validation_status=payload.validation_status,
                exams_found=payload.exams_found,
                exams_ocr=payload.exams_ocr,
                exams_brnet=payload.exams_brnet,
                ocr_markdown=payload.ocr_markdown,
                run_id=payload.run_id,
                result_payload=payload.result_payload,
                reviewed_by=reviewed_by,
                reviewed_at=reviewed_at_dt,
                approval_reason=approval_reason,
                rejection_reason=rejection_reason,
                review_timing=review_timing,
                rejection_codes=rejection_codes,
                encaminhar_medico=encaminhar_medico,
                observacao_encaminhamento=observacao_encaminhamento,
            )
        except TypeError:
            # Compatibilidade com implementações antigas do backend de persistência.
            updated = user_db.update_document(
                document_id=document_id,
                validation_status=payload.validation_status,
                exams_found=payload.exams_found,
                exams_ocr=payload.exams_ocr,
                exams_brnet=payload.exams_brnet,
                ocr_markdown=payload.ocr_markdown,
                run_id=payload.run_id,
                result_payload=payload.result_payload,
                approval_reason=approval_reason,
                rejection_reason=rejection_reason,
            )
        # Métrica de qualidade: uma decisão humana por documento revisado —
        # inclusive quando o revisor concorda com a IA e o status não muda.
        if e_decisao:
            clinica_nome = getattr(document, "clinic_name", None)
            if not clinica_nome and getattr(document, "clinic_id", None):
                clinica = user_db.get_clinic_by_id(document.clinic_id)
                clinica_nome = clinica.name if clinica else None
            atributos_revisao = {
                "decisao": "aprovado" if payload.validation_status == "validated" else "rejeitado",
                "clinica_id": document.clinic_id or "desconhecida",
                "clinica_nome": clinica_nome or "desconhecida",
            }
            metrics.REVISAO_HUMANA.add(1, atributos_revisao)
            if review_timing is not None:
                # Mesmos atributos do contador de propósito: a razão entre os
                # dois é a cobertura da cronometragem no painel.
                metrics.REVISAO_DURACAO.record(
                    review_timing["active_ms"] / 1000.0, atributos_revisao
                )
        # Rejeitado o original, os envios repetidos que esperavam a revisão dele
        # voltam à Checagem: um deles pode ser a versão corrigida.
        if e_decisao and payload.validation_status == "rejected":
            devolver = getattr(user_db, "devolver_reenvios_em_revisao", None)
            if callable(devolver):
                try:
                    devolvidos = devolver(document_id, por=f"rejeição do original por {current_user.email}")
                    if devolvidos:
                        logger.info(
                            "[REENVIO] original %s rejeitado: %d envio(s) repetido(s) de volta à Checagem",
                            document_id, len(devolvidos),
                        )
                except Exception as devolver_error:
                    logger.warning(
                        "[REENVIO] falha ao devolver os repetidos do rejeitado %s: %s",
                        document_id, type(devolver_error).__name__,
                    )
        # Aprovado na Checagem (pelo revisor), a sugestão do modelo começa a ser calculada agora, na fila, com o
        # checkbox de encaminhar marcado ou não. Na fila do médico (14/12/2026), marcado vai sempre (o liberado pelo
        # ML inclusive) e com alteração vai marcado ou não; o médico só vê depois de a conduta ser calculada.
        if e_decisao and payload.validation_status == "validated" and fila_conduta.CONDUTA_NA_APROVACAO:
            try:
                # Marca o recálculo: o médico só vê o documento depois dele (o parecer, gravado logo depois, também
                # pede o seu).
                fila_conduta.pedir_recalculo(document_id)
            except Exception as fila_error:  # noqa: BLE001 — a fila nunca impede a aprovação
                logger.warning("[CONDUTA] falha ao enfileirar %s: %s", document_id, type(fila_error).__name__)
        # A tela do médico só lista o aprovado com alteração: calcula depois da resposta (leitura local, ~0,1 s).
        # Até calcular, ou se falhar, o documento aparece para o médico.
        if e_decisao and payload.validation_status == "validated":
            if background_tasks is not None:
                background_tasks.add_task(alteracao_medico.calcular_e_gravar, document_id)
            else:
                alteracao_medico.calcular_e_gravar(document_id)
        payload_reviewed_by = None
        if isinstance(payload_result, dict):
            payload_reviewed_by = payload_result.get("reviewed_by") or payload_result.get("reviewedBy")
        should_upload = (
            effective_status == "validated"
            and is_human_reviewer
            and (payload.validation_status == "validated" or payload_reviewed_by or reviewed_by)
        )
        if should_upload and background_tasks is not None:
            logger.info(
                "[DRIVE] Agendando upload doc_id=%s reviewer=%s",
                document_id,
                payload_reviewed_by or reviewed_by,
            )
            background_tasks.add_task(drive_service.upload_document_to_drive, updated)
        elif payload.validation_status == "validated":
            logger.warning(
                "[DRIVE] Upload não agendado doc_id=%s reviewed_by=%s role=%s",
                document_id,
                payload_reviewed_by or reviewed_by,
                current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role),
            )
        try:
            set_audit_context(
                {
                    "action": "documents.update",
                    "resource": "documents",
                    "resource_id": document_id,
                        "metadata": {
                            "before_status": document.validation_status,
                            "after_status": effective_status,
                        "approval_reason": approval_reason,
                        "rejection_reason": rejection_reason,
                        "rejection_codes": rejection_codes,
                        "validation_message": (
                            payload.result_payload.get("validation_result", {}).get("analysis")
                            if isinstance(payload.result_payload, dict)
                            else None
                        ),
                    },
                }
            )
        except Exception as audit_error:
            logger.warning(f"Falha ao preparar auditoria do documento {document_id}: {audit_error}")
        return updated
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao atualizar documento {document_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao atualizar documento: {str(e)}"
        )
