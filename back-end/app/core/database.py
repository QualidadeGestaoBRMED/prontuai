"""
Ponto de entrada do banco de dados de usuários/documentos/notificações/jobs.

A única implementação ativa em produção é PostgreSQL
(`app.core.database_postgres.PostgresUserDatabase`). O caminho JSON existia
para desenvolvimento e foi movido para `app.core._legacy.json_user_database`
como referência histórica; não é mais carregado em runtime.
"""
import logging
import os
from datetime import datetime
from typing import List, Optional, Protocol

from app.models.audit_log import AuditLog, AuditLogCreate
from app.models.clinic import Clinic, ClinicCreate, ClinicUpdate
from app.models.document import Document
from app.models.abordagem import Abordagem
from app.models.normalidade import AjusteFaixa
from app.models.feedback import DocumentFeedback
from app.models.notification import Notification, NotificationCreate
from app.models.user import User, UserRole, UserUpdate

logger = logging.getLogger(__name__)


class UserDatabaseProtocol(Protocol):
    """Interface mínima que toda implementação de banco precisa expor.

    Documenta o contrato consumido pelos handlers da API; o tipo concreto
    em produção é `PostgresUserDatabase`.
    """

    def get_user_by_email(self, email: str) -> Optional[User]: ...
    def get_user_by_id(self, user_id: str) -> Optional[User]: ...
    def get_all_users(self) -> List[User]: ...
    def create_user(
        self,
        email: str,
        name: str,
        role: UserRole = UserRole.CHECKER,
        clinic_id: Optional[str] = None,
        roles: Optional[List[UserRole]] = None,
    ) -> User: ...
    def update_user(
        self,
        user_id: str,
        name: Optional[str] = None,
        role: Optional[UserRole] = None,
        is_active: Optional[bool] = None,
        clinic_id: Optional[str] = None,
        roles: Optional[List[UserRole]] = None,
        limpar_clinica: bool = False,
    ) -> User: ...
    def delete_user(self, user_id: str) -> bool: ...
    def acessos_dashboard(self) -> dict: ...
    def acesso_dashboard(self, user_id: str) -> Optional[bool]: ...
    def definir_dashboard(self, user_id: str, ver: bool, autor: Optional[str] = None) -> None: ...
    def limpar_dashboard(self, user_id: str) -> None: ...
    def create_notification(self, data: NotificationCreate) -> Notification: ...
    def list_notifications(
        self,
        clinic_id: Optional[str] = None,
        user_id: Optional[str] = None,
        limit: int = 100,
        include_read: bool = True,
    ) -> List[Notification]: ...
    def mark_notification_read(
        self, notification_id: str, user_id: Optional[str] = None
    ) -> Optional[Notification]: ...
    def mark_all_notifications_read(
        self, clinic_id: Optional[str] = None, user_id: Optional[str] = None
    ) -> int: ...
    def clear_notifications(
        self, clinic_id: Optional[str] = None, user_id: Optional[str] = None
    ) -> int: ...
    def save_document_layout(self, document_id: str, layout: dict) -> None: ...
    def get_document_layout(self, document_id: str) -> Optional[dict]: ...
    def correcoes_normalidade(self, document_id: str) -> dict[str, dict]: ...
    def gravar_correcao_normalidade(self, document_id: str, parametro: str, campos: dict,
                                    valor_lido: Optional[str], user_id: Optional[str],
                                    user_email: Optional[str]) -> None: ...
    def registrar_conduta_sugestao(
        self,
        document_id: str,
        features_hash: str,
        versao_features: str,
        versao_modelo: Optional[str],
        features: dict,
        resposta: Optional[dict],
        status_http: Optional[int],
        erro: Optional[str],
        duracao_ms: Optional[int],
        request_id: Optional[str],
        particularidades: Optional[list] = None,
        particularidades_versao: Optional[str] = None,
        empresa_id: Optional[str] = None,
        empresa_fonte: Optional[str] = None,
        campos_regulados: Optional[list] = None,
        regras_manuais: Optional[list] = None,
    ) -> int: ...
    def ultima_conduta_sugestao(self, document_id: str, features_hash: str) -> Optional[dict]: ...
    def registrar_conduta_calculo(
        self, document_id: str, entrada_hash: str, sugestao_id: int, ficha_fonte: Optional[str]
    ) -> None: ...
    def obter_conduta_calculo(self, document_id: str, entrada_hash: str) -> Optional[dict]: ...
    def obter_conduta_sugestao(self, document_id: str, sugestao_id: Optional[int] = None) -> Optional[dict]: ...
    def registrar_conduta_exibicao(
        self,
        document_id: str,
        sugestao_id: Optional[int],
        situacao_aso: Optional[str],
        motivo_sem_sugestao: Optional[str],
        confianca: Optional[float],
        versao_modelo: Optional[str],
        user_id: Optional[str],
        user_email: Optional[str],
        acao_obrigatoria: Optional[str] = None,
    ) -> int: ...
    def obter_conduta_exibicao(
        self, document_id: str, exibicao_id: Optional[int] = None, user_id: Optional[str] = None
    ) -> Optional[dict]: ...
    def registrar_conduta_decisao(
        self,
        document_id: str,
        exibicao_id: Optional[int],
        sugestao_exibida: bool,
        situacao_sugerida: Optional[str],
        concordou_com_sugestao: Optional[bool],
        situacao_final: str,
        observacao: Optional[str],
        normalidade_final: list,
        versao_modelo: Optional[str],
        decidido_em: datetime,
        user_id: Optional[str],
        user_email: Optional[str],
    ) -> dict: ...
    def ultima_conduta_decisao(self, document_id: str) -> Optional[dict]: ...
    def get_document_feedback(self, document_id: str) -> Optional[DocumentFeedback]: ...
    def upsert_document_feedback(
        self,
        document_id: str,
        status: str,
        issue_categories: List[str],
        issue_items: List[dict],
        document_issues: List[str],
        notes: Optional[str],
        reviewed_by_id: Optional[str] = None,
        reviewed_by_email: Optional[str] = None,
    ) -> DocumentFeedback: ...
    def list_credenciado_abordagens(self) -> List[Abordagem]: ...
    def get_credenciado_abordagem(self, credenciado: str) -> Optional[Abordagem]: ...
    def upsert_credenciado_abordagem(
        self,
        credenciado: str,
        status: str,
        motivo: Optional[str],
        atualizado_por_id: Optional[str],
        atualizado_por_email: Optional[str],
        atualizado_por_nome: Optional[str],
    ) -> Abordagem: ...
    def list_faixas_normalidade(self) -> List[AjusteFaixa]: ...
    def upsert_faixa_normalidade(
        self,
        parametro: str,
        minimo: Optional[float],
        maximo: Optional[float],
        atualizado_por_id: Optional[str],
        atualizado_por_email: Optional[str],
        atualizado_por_nome: Optional[str],
    ) -> AjusteFaixa: ...
    def delete_faixa_normalidade(self, parametro: str) -> bool: ...
    def create_audit_log(self, data: AuditLogCreate) -> AuditLog: ...
    def list_audit_logs(
        self,
        limit: int = 200,
        user_id: Optional[str] = None,
        user_email: Optional[str] = None,
        action: Optional[str] = None,
        request_id: Optional[str] = None,
        since: Optional[datetime] = None,
    ) -> List[AuditLog]: ...
    def create_refresh_session(
        self, jti_hash: str, user_email: str, family_id: str, expires_at: datetime
    ) -> None: ...
    def get_refresh_session(self, jti_hash: str) -> Optional[dict]: ...
    def rotate_refresh_session(
        self,
        old_jti_hash: str,
        new_jti_hash: str,
        user_email: str,
        family_id: str,
        expires_at: datetime,
    ) -> bool: ...
    def revoke_refresh_family(self, family_id: str) -> int: ...
    def purge_expired_refresh_sessions(self) -> int: ...


def get_user_database() -> UserDatabaseProtocol:
    """Retorna a instância do banco de dados.

    Exige `DATABASE_URL` no ambiente. Falha em fail-fast se ausente para
    evitar fallback silencioso para o caminho JSON legado.
    """
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError(
            "DATABASE_URL não configurada. O caminho JSON legado foi "
            "removido do hot path; configure um Postgres antes de subir."
        )

    from app.core.database_postgres import PostgresUserDatabase

    logger.info("Usando banco de dados PostgreSQL")
    return PostgresUserDatabase(database_url)


# Instância global compartilhada por todos os handlers/serviços.
user_db: UserDatabaseProtocol = get_user_database()
