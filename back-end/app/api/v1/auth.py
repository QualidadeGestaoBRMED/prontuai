"""
Endpoints de autenticação e autorização.
"""
from fastapi import APIRouter, HTTPException, Request, status, Depends
from pydantic import BaseModel, EmailStr, Field
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from app.core.auth import (
    create_access_token,
    create_refresh_token,
    get_current_user,
    hash_refresh_jti,
    SECRET_KEY,
    ALGORITHM,
)
from jose import JWTError, jwt as jose_jwt
from app.core.config import settings
from app.core.database import user_db
from app.models.user import User, UserRole, com_dashboard
from datetime import datetime
from typing import Optional
import logging
import os

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Autenticação"])


def _trilha(
    request: Request,
    action: str,
    *,
    motivo: Optional[str] = None,
    email: Optional[str] = None,
    email_verificado: bool = True,
    user: Optional[User] = None,
    **extra,
) -> None:
    """Registra o desfecho de uma operação de autenticação na trilha.

    Escreve em `request.state.audit`, não em `set_audit_context()`: o
    contextvar não sobe do handler até o middleware de auditoria (ver o
    comentário em `main.py`), e sem isso toda tentativa de login caía na
    tabela como `post:/v1/auth/google` com `user_email` nulo — dava para
    contar as recusas, nunca para saber de quem eram.

    `email_verificado=False` marca endereço que veio do cliente ou de um token
    que não passou na validação: serve para investigar, não para confiar.
    """
    metadata = {k: v for k, v in extra.items() if v is not None}
    if motivo:
        metadata["motivo"] = motivo
    if email and not email_verificado:
        metadata["email_verificado"] = False

    estado: dict = {"action": action, "resource": "auth", "metadata": metadata}
    if user is not None:
        estado.update(
            user_id=user.id,
            user_email=user.email,
            user_role=user.role.value if hasattr(user.role, "value") else str(user.role),
            clinic_id=user.clinic_id,
        )
    elif email:
        estado["user_email"] = email
    request.state.audit = estado

    logger.info(action, extra={"auth_action": action, "auth_motivo": motivo, "auth_email": email})


def _email_nao_verificado(token: str) -> Optional[str]:
    """Extrai o `sub` de um token que não passou na validação.

    Um refresh token expirado ainda carrega de quem ele era, e é justamente
    nesse caso — sessão vencida — que se quer saber quem foi deslogado. O valor
    não é confiável (ninguém conferiu a assinatura) e só entra na trilha
    marcado como tal.
    """
    try:
        return jose_jwt.get_unverified_claims(token).get("sub")
    except Exception:
        return None


class GoogleAuthRequest(BaseModel):
    """Request de autenticação via Google"""
    id_token: str
    email: Optional[EmailStr] = None
    name: Optional[str] = None
    google_id: Optional[str] = None


class TokenResponse(BaseModel):
    """Response com token de acesso"""
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: User


class RefreshRequest(BaseModel):
    refresh_token: str


class RefreshResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class SessionLostRequest(BaseModel):
    """Aviso do front de que uma sessão morreu antes de chegar até aqui.

    Chega sem autenticação — por definição a sessão que ele relata já não
    existe —, então nada neste corpo é confiável. Ver `session_lost`.
    """
    motivo: Optional[str] = None
    email: Optional[str] = Field(default=None, max_length=320)
    sessao_iniciada_em: Optional[int] = None
    url: Optional[str] = Field(default=None, max_length=200)


# Motivos aceitos em /session-lost. Qualquer outro vira `desconhecido`: a rota
# é anônima e o campo não pode virar texto livre dentro da trilha.
_MOTIVOS_DE_SESSAO_PERDIDA = frozenset({
    "cookie_ausente",
    "cookie_sem_refresh",
    "refresh_failed",
    "refresh_error",
    "retry_ainda_401",
})

# Teto para a duração relatada: descarta relógio de cliente adiantado ou
# atrasado em vez de gravar uma sessão de meses na trilha.
_DURACAO_MAXIMA_DE_SESSAO_S = 60 * 60 * 24 * 90


def _email_plausivel(valor: Optional[str]) -> Optional[str]:
    """Descarta o que não tem forma de e-mail antes de entrar na trilha.

    O valor vem de um cliente anônimo e vai parar em `user_email`: melhor
    perder o dado do que indexar lixo junto com os e-mails verificados.
    """
    if not valor:
        return None
    candidato = valor.strip()
    local, arroba, dominio = candidato.partition("@")
    if not arroba or not local or "." not in dominio or any(c.isspace() for c in candidato):
        return None
    return candidato


@router.post("/google", response_model=TokenResponse)
async def google_auth(auth_request: GoogleAuthRequest, request: Request):
    """
    Autentica usuário via Google OAuth.
    Se usuário não existir, retorna erro (admin deve criar primeiro).

    Todo desfecho — inclusive cada recusa — vira uma linha na trilha com o
    email envolvido e o motivo; ver `_trilha`.
    """
    # Email que o cliente disse ser o dele. Não vale nada até o id_token
    # validar, mas é o único identificador disponível quando ele não valida.
    email_alegado = str(auth_request.email) if auth_request.email else None

    if not settings.GOOGLE_CLIENT_ID:
        _trilha(
            request,
            "auth.login.error",
            motivo="google_client_id_ausente",
            email=email_alegado,
            email_verificado=False,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Configuração de autenticação Google inválida no servidor."
        )

    # Validação criptográfica do token Google
    try:
        token_info = google_id_token.verify_oauth2_token(
            auth_request.id_token,
            google_requests.Request(),
            settings.GOOGLE_CLIENT_ID,
        )
    except Exception as exc:
        logger.warning("Falha ao validar id_token Google: %s", exc)
        _trilha(
            request,
            "auth.login.denied",
            motivo="google_token_invalido",
            email=email_alegado,
            email_verificado=False,
            erro=type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token Google inválido."
        ) from exc

    email = token_info.get("email")
    email_verified = token_info.get("email_verified")
    google_sub = token_info.get("sub")
    if not email or email_verified is not True or not google_sub:
        _trilha(
            request,
            "auth.login.denied",
            motivo="google_claims_incompletas",
            email=email or email_alegado,
            email_verificado=False,
            email_confirmado_pelo_google=bool(email_verified),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token Google sem claims obrigatórias."
        )

    divergencia_de_email = bool(
        auth_request.email and str(auth_request.email).lower() != str(email).lower()
    )
    if divergencia_de_email:
        logger.warning("Email no payload diverge do id_token Google. Ignorando payload do cliente.")

    # Buscar usuário no banco usando somente o email validado no token
    user = user_db.get_user_by_email(email)

    if user is None:
        _trilha(
            request,
            "auth.login.denied",
            motivo="usuario_nao_cadastrado",
            email=email,
            divergencia_de_email=divergencia_de_email or None,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Usuário não cadastrado. Contate o administrador para obter acesso."
        )

    if not user.is_active:
        _trilha(
            request,
            "auth.login.denied",
            motivo="usuario_inativo",
            user=user,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Usuário inativo. Contate o administrador."
        )

    # Criar token JWT com clinic_id (se usuário for SENDER)
    token_data = {
        "sub": user.email,
        "role": user.role.value,
        "name": user.name
    }

    if user.clinic_id:
        token_data["clinic_id"] = user.clinic_id

    access_token = create_access_token(data=token_data)
    refresh_token, refresh_jti, family_id, refresh_expires_at = create_refresh_token(data=token_data)
    user_db.create_refresh_session(
        jti_hash=hash_refresh_jti(refresh_jti),
        user_email=user.email,
        family_id=family_id,
        expires_at=refresh_expires_at,
    )

    _trilha(
        request,
        "auth.login.success",
        user=user,
        expira_em_horas=settings.JWT_EXPIRATION_HOURS,
        divergencia_de_email=divergencia_de_email or None,
    )
    logger.info(
        "Usuário autenticado: %s (role: %s, clinic_id: %s, google_sub: %s)",
        user.email,
        user.role.value,
        user.clinic_id,
        google_sub,
    )

    # O menu do front mostra o dashboard por este campo; quem protege o dado é `require_dashboard`.
    user = com_dashboard(user, user_db.acesso_dashboard(user.id))
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=user
    )


# Reuso de um token rotacionado há poucos segundos costuma ser corrida benigna
# (duas abas renovando juntas), não roubo; nesse caso só nega sem derrubar a família.
REFRESH_REUSE_GRACE_SECONDS = int(os.getenv("REFRESH_REUSE_GRACE_SECONDS", "30"))


def _handle_refresh_reuse(session_row: dict, request: Request, email: Optional[str] = None) -> None:
    """Trata reuso de um refresh token já rotacionado/revogado.

    Dentro da janela de graça (rotação recente e legítima), apenas nega a
    requisição. Fora dela, presume roubo e revoga a família inteira.
    """
    revoked_at = session_row.get("revoked_at")
    was_rotated = session_row.get("replaced_by_jti_hash") is not None
    age_seconds = (
        (datetime.utcnow() - revoked_at).total_seconds() if revoked_at is not None else None
    )
    if was_rotated and age_seconds is not None and age_seconds <= REFRESH_REUSE_GRACE_SECONDS:
        logger.info(
            "Refresh token rotacionado em corrida recente; negando sem revogar família.",
            extra={"family_id": session_row["family_id"]},
        )
        _trilha(
            request,
            "auth.refresh.denied",
            motivo="reuso_em_corrida",
            email=email or session_row.get("user_email"),
            family_id=session_row["family_id"],
            idade_da_revogacao_s=round(age_seconds, 2) if age_seconds is not None else None,
        )
    else:
        revoked = user_db.revoke_refresh_family(session_row["family_id"])
        logger.warning(
            "Reuso de refresh token detectado; família revogada.",
            extra={"family_id": session_row["family_id"], "sessions_revoked": revoked},
        )
        # Suspeita de token roubado: a família inteira caiu e todas as sessões
        # daquele login morreram junto. É o evento mais grave desta rota.
        _trilha(
            request,
            "auth.refresh.reuse_detected",
            motivo="reuso_detectado_familia_revogada",
            email=email or session_row.get("user_email"),
            family_id=session_row["family_id"],
            sessoes_revogadas=revoked,
            idade_da_revogacao_s=round(age_seconds, 2) if age_seconds is not None else None,
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Sessão inválida. Faça login novamente.",
    )


def _decode_refresh_payload(refresh_token: str, request: Request, action: str) -> dict:
    """Valida assinatura/expiração e scope de um refresh token."""
    try:
        payload = jose_jwt.decode(
            refresh_token,
            SECRET_KEY,
            algorithms=[ALGORITHM],
            issuer=settings.JWT_ISSUER,
            audience=settings.JWT_AUDIENCE,
        )
    except JWTError as exc:
        logger.warning("Refresh token inválido ou expirado: %s", exc)
        # Token vencido é o caso comum aqui — o usuário ficou fora além dos
        # 30 dias da família. O `sub` ainda está legível e é o que responde
        # "de quem era a sessão que expirou".
        _trilha(
            request,
            action,
            motivo="refresh_token_invalido_ou_expirado",
            email=_email_nao_verificado(refresh_token),
            email_verificado=False,
            erro=type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token inválido ou expirado",
        ) from exc

    if payload.get("scope") != "refresh":
        _trilha(
            request,
            action,
            motivo="token_nao_e_refresh",
            email=payload.get("sub"),
            scope_recebido=payload.get("scope"),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token não é um refresh token",
        )
    return payload


@router.post("/refresh", response_model=RefreshResponse)
async def refresh_token(body: RefreshRequest, request: Request):
    """Renova o access token usando um refresh token válido.

    Rotação de uso único: cada refresh token só pode ser usado uma vez.
    Reuso de um token já rotacionado indica roubo e revoga a família
    inteira de tokens (todas as rotações derivadas do mesmo login).
    """
    payload = _decode_refresh_payload(body.refresh_token, request, "auth.refresh.denied")
    email: str = payload.get("sub", "")

    jti = str(payload.get("jti") or "")
    if not jti:
        _trilha(request, "auth.refresh.denied", motivo="refresh_token_sem_jti", email=email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token inválido ou expirado",
        )

    session_row = user_db.get_refresh_session(hash_refresh_jti(jti))
    if session_row is None:
        # Token assinado mas sem sessão persistida: emitido antes da rotação
        # de uso único existir, ou de uma família já purgada. Exige novo login.
        logger.warning("Refresh token sem sessão registrada; exigindo novo login.")
        _trilha(request, "auth.refresh.denied", motivo="sessao_expirada", email=email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão expirada. Faça login novamente.",
        )

    if session_row["revoked_at"] is not None:
        _handle_refresh_reuse(session_row, request, email)

    user = user_db.get_user_by_email(email)
    if user is None or not user.is_active:
        _trilha(
            request,
            "auth.refresh.denied",
            motivo="usuario_inexistente" if user is None else "usuario_inativo",
            email=email,
            family_id=session_row["family_id"],
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuário não encontrado ou inativo",
        )

    token_data = {"sub": user.email, "role": user.role.value, "name": user.name}
    if user.clinic_id:
        token_data["clinic_id"] = user.clinic_id

    new_refresh_token, new_jti, family_id, new_expires_at = create_refresh_token(
        data=token_data, family_id=session_row["family_id"]
    )
    rotated = user_db.rotate_refresh_session(
        old_jti_hash=session_row["jti_hash"],
        new_jti_hash=hash_refresh_jti(new_jti),
        user_email=user.email,
        family_id=family_id,
        expires_at=new_expires_at,
    )
    if not rotated:
        # Outra requisição rotacionou este mesmo token em corrida.
        refreshed_row = user_db.get_refresh_session(session_row["jti_hash"]) or session_row
        _handle_refresh_reuse(refreshed_row, request, email)

    _trilha(
        request,
        "auth.refresh.success",
        user=user,
        family_id=family_id,
        expira_em_horas=settings.JWT_EXPIRATION_HOURS,
    )
    logger.info("Token renovado para: %s", user.email)

    return RefreshResponse(
        access_token=create_access_token(data=token_data),
        refresh_token=new_refresh_token,
    )


@router.post("/logout")
async def logout(body: RefreshRequest, request: Request):
    """Revoga a sessão de refresh token (e toda a família de rotação)."""
    payload = _decode_refresh_payload(body.refresh_token, request, "auth.logout.denied")
    email = payload.get("sub")
    jti = str(payload.get("jti") or "")
    revoked = 0
    family_id = None
    if jti:
        session_row = user_db.get_refresh_session(hash_refresh_jti(jti))
        if session_row is not None:
            family_id = session_row["family_id"]
            revoked = user_db.revoke_refresh_family(family_id)
            logger.info(
                "Logout: família de refresh tokens revogada.",
                extra={"family_id": family_id, "sessions_revoked": revoked},
            )
    _trilha(
        request,
        "auth.logout.success",
        email=email,
        family_id=family_id,
        sessoes_revogadas=revoked,
    )
    return {"success": True}


@router.post("/session-lost", status_code=status.HTTP_204_NO_CONTENT)
async def session_lost(body: SessionLostRequest, request: Request):
    """Registra uma sessão que morreu no cliente, sem passar por `/refresh`.

    Quando o cookie do NextAuth vence, o navegador para de enviá-lo e a rota
    `/api/auth/refresh-token` do front responde 401 sem nos chamar: o usuário lê
    "Sessão expirada" e não sobra linha nenhuma aqui. Era o único desfecho de
    autenticação invisível — todos os outros já saem por `_trilha`.

    Nada é verificado. A rota é anônima (a sessão que ela relata acabou), então
    o e-mail entra marcado como não verificado e o motivo é restrito a uma lista
    fechada. Serve para investigar, nunca para decidir. O rate limit do escopo
    `auth` já cobre a rota por ela ser `/v1/auth/*`.
    """
    motivo = body.motivo if body.motivo in _MOTIVOS_DE_SESSAO_PERDIDA else "desconhecido"

    # A duração é calculada aqui, não aceita pronta do cliente.
    duracao = None
    if body.sessao_iniciada_em:
        decorrido = datetime.utcnow().timestamp() - body.sessao_iniciada_em
        if 0 <= decorrido <= _DURACAO_MAXIMA_DE_SESSAO_S:
            duracao = round(decorrido)

    _trilha(
        request,
        "auth.session.lost",
        motivo=motivo,
        email=_email_plausivel(body.email),
        email_verificado=False,
        url=body.url,
        duracao_da_sessao_s=duracao,
    )
    return None


@router.get("/me", response_model=User)
async def get_me(current_user: User = Depends(get_current_user)):
    """
    Retorna dados do usuário autenticado atual.
    """
    return com_dashboard(current_user, user_db.acesso_dashboard(current_user.id))


@router.post("/verify")
async def verify_token(current_user: User = Depends(get_current_user)):
    """
    Verifica se o token é válido.
    """
    return {
        "valid": True,
        "user": current_user
    }
