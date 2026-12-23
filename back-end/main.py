from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from app.api import api_router
from app.core.logging import (
    setup_logging,
    set_request_context,
    clear_context,
    get_user_context,
    get_request_id,
    get_audit_context,
    was_audit_logged,
    mark_audit_logged,
)
from jose import JWTError
from app.core.auth import decode_token, decode_token_claims, assert_auth_security_configuration
from app.core.config import settings
from app.core.database import user_db
from app.models.audit_log import AuditLogCreate
from app.core.telemetry import setup_telemetry, shutdown_telemetry
from app.core.rate_limit import create_rate_limiter
import ipaddress
import logging
import os
import time
import asyncio
from uuid import uuid4

logger = logging.getLogger(__name__)

setup_logging(settings.LOG_FILE)

_RATE_LIMITER = create_rate_limiter()

_RECON_PATH_MARKERS = (
    "/.env",
    "/.git/",
    "/phpinfo.php",
    "/.aws/credentials",
    "/config.php",
    ".bak",
    ".old",
    ".swp",
)


def _normalize_ip(raw_ip: str | None) -> str:
    if not raw_ip:
        return "unknown"
    candidate = raw_ip.strip()
    if not candidate:
        return "unknown"
    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1:candidate.index("]")]
    elif candidate.count(":") == 1 and "." in candidate:
        host, maybe_port = candidate.rsplit(":", 1)
        if maybe_port.isdigit():
            candidate = host
    if candidate.startswith("::ffff:"):
        candidate = candidate.replace("::ffff:", "", 1)
    return candidate or "unknown"


def _parse_trusted_proxies() -> list:
    """Lê TRUSTED_PROXY_IPS aceitando IPs simples e faixas CIDR."""
    networks = []
    for item in os.getenv("TRUSTED_PROXY_IPS", "127.0.0.1,::1").split(","):
        candidate = item.strip()
        if not candidate:
            continue
        try:
            networks.append(ipaddress.ip_network(candidate, strict=False))
        except ValueError:
            logger.warning("TRUSTED_PROXY_IPS contém entrada inválida ignorada: %s", candidate)
    return networks


_TRUSTED_PROXY_NETWORKS = _parse_trusted_proxies()


def _is_trusted_proxy(ip: str) -> bool:
    if ip == "unknown":
        return False
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(address in network for network in _TRUSTED_PROXY_NETWORKS)


def _get_client_ip(request: Request) -> str:
    peer_ip = _normalize_ip(request.client.host if request.client else None)

    # Headers de proxy só são confiáveis quando a conexão TCP vem de um
    # proxy conhecido (nginx no host); caso contrário são spoofáveis.
    if not _is_trusted_proxy(peer_ip):
        return peer_ip

    # CF-Connecting-IP não é lido: não há Cloudflare na frente, e o nginx da
    # EC2 repassa esse header como o cliente mandou. Lido aqui, qualquer um
    # escolheria o próprio IP e escaparia do rate limit do login.
    x_forwarded_for = request.headers.get("x-forwarded-for")
    if x_forwarded_for:
        candidates = [_normalize_ip(item) for item in x_forwarded_for.split(",") if item.strip()]
        candidates = [candidate for candidate in candidates if candidate != "unknown"]
        if candidates:
            # Seleciona o último IP não confiável para reduzir spoofing via XFF.
            for candidate in reversed(candidates):
                if not _is_trusted_proxy(candidate):
                    return candidate
            return candidates[0]

    x_real_ip = _normalize_ip(request.headers.get("x-real-ip"))
    if x_real_ip != "unknown":
        return x_real_ip

    return peer_ip


def _get_rate_limit_subject(request: Request) -> str:
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            try:
                claims = decode_token_claims(token)
                subject = str(claims.get("sub") or "").strip().lower()
                scope = str(claims.get("scope") or "access").strip().lower()
                if subject:
                    return f"user:{scope}:{subject}"
            except JWTError:
                pass
            except Exception:
                logger.debug("Falha inesperada ao resolver sujeito para rate limit.", exc_info=True)
    return f"ip:{_get_client_ip(request)}"


def _is_recon_path(path: str) -> bool:
    lowered = (path or "").lower()
    return any(marker in lowered for marker in _RECON_PATH_MARKERS)


def _resolve_rate_limit(path: str) -> tuple[str, int, float]:
    window = float(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))
    lowered = (path or "").lower()
    if lowered.startswith("/v1/auth/"):
        return "auth", int(os.getenv("RATE_LIMIT_AUTH_PER_MINUTE", "30")), window
    if lowered.startswith("/v1/jobs/") or lowered == "/v1/jobs":
        return "jobs", int(os.getenv("RATE_LIMIT_JOBS_PER_MINUTE", "600")), window
    if lowered.startswith("/v1/notifications"):
        return "notifications", int(os.getenv("RATE_LIMIT_NOTIFICATIONS_PER_MINUTE", "240")), window
    if lowered.startswith("/v1/upload-token"):
        return "upload", int(os.getenv("RATE_LIMIT_UPLOAD_TOKEN_PER_MINUTE", "120")), window
    if _is_recon_path(lowered):
        return "recon", int(os.getenv("RATE_LIMIT_RECON_PER_MINUTE", "5")), window
    return "default", int(os.getenv("RATE_LIMIT_PER_MINUTE", "180")), window


def _rate_limit_allowed(subject: str, scope: str, limit: int, window: float) -> bool:
    return _RATE_LIMITER.allow(f"{scope}:{subject}", limit, window)

if os.getenv("SENTRY_DSN"):
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration

        from app.core.pii import redigir_estrutura

        sentry_sdk.init(
            dsn=os.getenv("SENTRY_DSN"),
            integrations=[FastApiIntegration()],
            traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.1")),
            environment=os.getenv("SENTRY_ENVIRONMENT", "production"),
            # Sem dado de paciente: variáveis locais e corpo da requisição levam o OCR e o cadastro.
            send_default_pii=False,
            include_local_variables=False,
            max_request_body_size="never",
            before_send=lambda evento, _: redigir_estrutura(evento),
            before_send_transaction=lambda evento, _: redigir_estrutura(evento),
        )
        logger.info("Sentry inicializado")
    except Exception as e:
        logger.warning(f"Falha ao inicializar Sentry: {e}")

app = FastAPI(title="API BR MED - Exames e Validação")
setup_telemetry(app=app, engine=getattr(user_db, "engine", None))

@app.middleware("http")
async def cors_preflight_middleware(request: Request, call_next):
    if request.method == "OPTIONS":
        origin = request.headers.get("origin")
        response = Response(status_code=200)
        if origin and origin in settings.ALLOWED_ORIGINS:
            response.headers["access-control-allow-origin"] = origin
            response.headers["access-control-allow-credentials"] = "true"
            response.headers["access-control-allow-methods"] = "DELETE, GET, HEAD, OPTIONS, PATCH, POST, PUT"
            req_headers = request.headers.get("access-control-request-headers")
            if req_headers:
                response.headers["access-control-allow-headers"] = req_headers
            response.headers["vary"] = "Origin"
        return response
    return await call_next(request)

@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    if request.method == "OPTIONS" or request.url.path == "/health":
        return await call_next(request)
    rate_limit_subject = _get_rate_limit_subject(request)
    client_ip = _get_client_ip(request)
    path = request.url.path or "/"
    scope, limit, window = _resolve_rate_limit(path)

    if _is_recon_path(path):
        logger.warning("recon.path.blocked", extra={"ip": client_ip, "path": path})
        return Response(status_code=404, content="Not Found")

    if not _rate_limit_allowed(rate_limit_subject, scope, limit, window):
        logger.warning(
            "rate.limit.exceeded",
            extra={"ip": client_ip, "subject": rate_limit_subject, "path": path, "scope": scope},
        )
        return Response(
            status_code=429,
            content="Rate limit exceeded",
            headers={
                "Retry-After": str(int(window)),
                "X-RateLimit-Scope": scope,
                "X-RateLimit-Subject": rate_limit_subject.split(":", 1)[0],
            },
        )
    return await call_next(request)

@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or str(uuid4())
    set_request_context(request_id)
    start_time = time.perf_counter()
    response = None
    error = None
    try:
        response = await call_next(request)
    except Exception as exc:
        error = exc
    finally:
        if response is not None:
            response.headers["x-request-id"] = request_id
    elapsed_ms = (time.perf_counter() - start_time) * 1000
    status_code = response.status_code if response is not None else 500
    if error is not None:
        logger.exception(
            "request.error",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": status_code,
                "duration_ms": round(elapsed_ms, 2),
                "ip": _get_client_ip(request),
                "user_agent": request.headers.get("user-agent"),
            },
        )
        clear_context()
        raise error
    if os.getenv("REQUEST_LOGGING", "true").lower() == "true":
        logger.info(
            "request.completed",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": status_code,
                "duration_ms": round(elapsed_ms, 2),
                "ip": _get_client_ip(request),
                "user_agent": request.headers.get("user-agent"),
            },
        )
    audit_enabled = os.getenv("AUDIT_LOG_ENABLED", "true").lower() == "true"
    audit_all = os.getenv("AUDIT_LOG_ALL_REQUESTS", "false").lower() == "true"
    if audit_enabled and not was_audit_logged() and (audit_all or request.method not in {"GET", "HEAD", "OPTIONS"}):
        try:
            path_parts = request.url.path.split("/")
            default_resource = path_parts[2] if len(path_parts) > 2 else None
            default_resource_id = path_parts[3] if len(path_parts) > 3 else None
            user_context = get_user_context()
            if not user_context.get("user_email"):
                auth_header = request.headers.get("authorization")
                if auth_header and auth_header.lower().startswith("bearer "):
                    token = auth_header.split(" ", 1)[1].strip()
                    if token:
                        try:
                            token_data = decode_token(token)
                            user_context = {
                                "user_id": None,
                                "user_email": token_data.email,
                                "user_role": token_data.role.value,
                                "clinic_id": token_data.clinic_id,
                            }
                        except Exception:
                            pass
            audit_context = get_audit_context()
            # `set_audit_context()` grava num contextvar, e contextvar escrito
            # dentro do handler NÃO sobe até aqui: `BaseHTTPMiddleware` executa
            # o handler em outra task, que recebe uma cópia do contexto. Já
            # `request.state` é o mesmo objeto nas duas pontas — inclusive
            # quando o handler termina levantando HTTPException. É por ele que
            # os handlers enriquecem a trilha; ver `app/api/v1/auth.py`.
            audit_state = getattr(request.state, "audit", None) or {}
            if audit_state:
                audit_context = {**audit_context, **audit_state}
                # Rotas de autenticação identificam o sujeito sem Bearer algum
                # (no login ele ainda não existe; na recusa, nunca vai existir).
                if audit_state.get("user_email"):
                    user_context = {
                        "user_id": audit_state.get("user_id"),
                        "user_email": audit_state.get("user_email"),
                        "user_role": audit_state.get("user_role"),
                        "clinic_id": audit_state.get("clinic_id"),
                    }
            user_db.create_audit_log(
                AuditLogCreate(
                    user_id=user_context.get("user_id"),
                    user_email=user_context.get("user_email"),
                    user_role=user_context.get("user_role"),
                    action=audit_context.get("action") or f"{request.method.lower()}:{request.url.path}",
                    resource=audit_context.get("resource") or default_resource,
                    resource_id=audit_context.get("resource_id") or default_resource_id,
                    method=request.method,
                    path=request.url.path,
                    status_code=status_code,
                    ip=_get_client_ip(request),
                    user_agent=request.headers.get("user-agent"),
                    request_id=get_request_id(),
                    metadata=audit_context.get("metadata"),
                )
            )
            logger.info(
                "audit.created",
                extra={
                    "action": audit_context.get("action") or f"{request.method.lower()}:{request.url.path}",
                    "resource": audit_context.get("resource") or default_resource,
                    "resource_id": audit_context.get("resource_id") or default_resource_id,
                    "status_code": status_code,
                    "request_id": get_request_id(),
                },
            )
            mark_audit_logged(True)
        except Exception as audit_error:
            logger.warning(f"Falha ao registrar audit log: {audit_error}")
    clear_context()
    return response

@app.on_event("startup")
async def startup_event():
    """Executa tarefas no startup da aplicação"""
    logger.info("🚀 Iniciando aplicação...")
    assert_auth_security_configuration()

    # Auto-migração do banco de dados
    try:
        from app.core.migrations import auto_migrate
        auto_migrate()
    except Exception as e:
        logger.error(f"Erro durante auto-migração: {e}")
        # Não interromper o startup - a aplicação pode funcionar mesmo sem migração

    # Housekeeping de sessões de refresh token expiradas
    try:
        purged = user_db.purge_expired_refresh_sessions()
        if purged:
            logger.info(f"Sessões de refresh token expiradas removidas: {purged}")
    except Exception as e:
        logger.warning(f"Falha ao limpar sessões de refresh expiradas: {e}")

    # Warmup de cache de documentos (não bloqueia o startup)
    try:
        from app.api.v1 import documents as documents_api
        import threading
        threading.Thread(target=documents_api.warm_documents_cache, daemon=True).start()
    except Exception as e:
        logger.warning(f"Warmup de cache de documentos falhou: {e}")

    # Vocabulário de nomes do aviso de outra pessoa no laudo (não bloqueia o startup)
    try:
        from app.services import nomes_conhecidos
        nomes_conhecidos.aquecer()
    except Exception as e:
        logger.warning(f"Carga do vocabulário de nomes falhou: {e}")

    # Envios que o processo anterior deixou pela metade (deploy, queda). Antes do watchdog, que os daria como falhos.
    try:
        from app.api.v1_brmed import refazer_envio
        from app.services import retomada_envios
        retomada_envios.retomar_no_startup(refazer_envio)
    except Exception as e:
        logger.warning(f"Retomada dos envios interrompidos falhou: {type(e).__name__}")

    # Watchdog de jobs para encerrar processamentos travados
    try:
        from app.core.job_watchdog import job_watchdog_loop
        asyncio.create_task(job_watchdog_loop())
    except Exception as e:
        logger.warning(f"Job watchdog falhou ao iniciar: {e}")

    # Fila da conduta sugerida: o documento aprovado na Checagem já chama o ml-exams
    try:
        from app.services.conduta.fila_aprovacao import CONDUTA_NA_APROVACAO, fila as fila_conduta
        if CONDUTA_NA_APROVACAO:
            fila_conduta.iniciar()
            # O restart perdeu a fila: os aprovados sem conduta voltam para ela (não segura o startup).
            fila_conduta.retomar_em_segundo_plano()
    except Exception as e:
        logger.warning(f"Fila da conduta sugerida falhou ao iniciar: {e}")

    # Atualização diária dos indicadores do dashboard (7h em São Paulo)
    try:
        from app.services.dashboard_service import atualizacao_diaria_loop
        asyncio.create_task(atualizacao_diaria_loop())
    except Exception as e:
        logger.warning(f"Atualização diária do dashboard falhou ao iniciar: {e}")


@app.on_event("shutdown")
async def shutdown_event():
    """Descarrega métricas/spans pendentes para não perder o último intervalo."""
    try:
        from app.services.conduta.fila_aprovacao import fila as fila_conduta
        await fila_conduta.parar()
    except Exception as e:
        logger.warning(f"Falha ao parar a fila da conduta sugerida: {e}")
    shutdown_telemetry()

# Compressão das respostas. O gargalo das telas de lista não é o banco, é o
# tamanho do JSON atravessando back-end → proxy do Next → browser: medido no dev,
# `/v1/dashboard/indicadores` devolve 414 KB e uma página de 10 documentos, 53 KB.
# JSON comprime ~10x, e o custo de CPU é irrelevante perto da latência do salto.
#
# `minimum_size` evita gastar CPU com resposta pequena (health, 204, erro curto),
# onde o cabeçalho do gzip chega a ser maior que o corpo.
#
# Entra ANTES do CORS de propósito: `add_middleware` empilha de fora para dentro
# na ordem inversa da adição, então o CORS continua sendo a camada mais externa e
# segue respondendo preflight sem passar pela compressão.
app.add_middleware(GZipMiddleware, minimum_size=1024)

# Configuração de CORS usando variáveis de ambiente
# Permite configurar origens dinamicamente para diferentes ambientes (dev, staging, prod)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

@app.get("/")
async def root():
    """Endpoint raiz - Informações da API"""
    return {
        "service": "ProntuAI Backend API",
        "version": "2.0.0",
        "status": "online",
        "docs": "/docs",
        "health": "/health",
        "api_prefix": "/v1"
    }

@app.get("/health")
async def health_check():
    """Endpoint de verificação de saúde para Render e monitoramento"""
    return {
        "status": "healthy",
        "service": "prontuai-backend",
    }
