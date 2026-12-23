"""
Implementação PostgreSQL do banco de dados.

Modelos SQLAlchemy ficam em `app.core.db.models`; este módulo contém
apenas a classe de operações `PostgresUserDatabase`. Próximo passo de
refactor (documentado em CONTEXTO.md): quebrar a classe em mixins por
agregado dentro de `app.core.db`.
"""
import os
import re
import time
import json
import logging
from typing import List, Optional
from datetime import date, datetime, timedelta, timezone
from sqlalchemy import String, cast, create_engine, text, func, or_, and_, case
from sqlalchemy.orm import sessionmaker, Session, defer
from app.models.user import User, UserCreate, UserUpdate, UserRole, GLOBAL_READ_ROLES, normalizar_papeis, com_dashboard
from app.models.clinic import Clinic, ClinicCreate, ClinicUpdate
from app.models.document import (
    Document,
    DocumentCreate,
    DocumentUpdate,
    JUSTIFICATIVAS_VAZIAS,
    analise_do_payload,
    pedido_exame_id_do_payload,
    previsao_liberacao_do_payload,
)
from app.models.feedback import DocumentFeedback
from app.models.abordagem import Abordagem
from app.models.normalidade import AjusteFaixa
from app.models.notification import Notification, NotificationCreate, NotificationUpdate
from app.models.audit_log import AuditLog, AuditLogCreate
from app.models.exam import (
    ExamCatalogStats,
    ExamPendency,
    ExamParent,
    ExamParentDetail,
    ExamVariation,
    ExamVariationConflict,
)
from app.core.exam_normalize import limpar_texto, normalizar_termo
from app.services.exam_vector_service import derivar_vector_id
from app.core.db.models import (
    Base,
    ClinicModel,
    UserModel,
    UsuarioAcessoDashboardModel,
    DocumentModel,
    NotificationModel,
    AuditLogModel,
    JobModel,
    MaintenanceWindowModel,
    RefreshTokenModel,
    ExamParentModel,
    ExamVariationModel,
    ExamVariationConflictModel,
    DocumentFeedbackModel,
    CredenciadoAbordagemModel,
    FaixaNormalidadeModel,
    DocumentoLayoutModel,
    CondutaSugestaoModel,
    CondutaCalculoModel,
    DocumentoAlteracaoModel,
    DocumentoCondutaMlModel,
    NormalidadeCorrecaoModel,
    CondutaExibicaoModel,
    CondutaDecisaoModel,
)

logger = logging.getLogger(__name__)


def _filtro_busca_documento(termo: str):
    """Condição da busca única das telas de lista (Histórico, Pendentes, Checagem).

    Um campo só atende a CPF, nome do paciente, nome do arquivo e e-mail de
    quem enviou, então a condição é um OR sobre as quatro colunas.

    **O CPF é comparado também sem pontuação.** A coluna guarda só dígitos
    (`05700231735`), mas o usuário copia o CPF da própria tela, que o exibe
    formatado (`057.002.317-35`) — e aí o `ILIKE` não casava com nada. A busca
    do Histórico fazia essa normalização quando ainda filtrava no cliente; ao
    passar para o banco ela se perdeu, e com ela a busca por CPF.

    Os dígitos do termo são comparados direto com a coluna, sem tirar a
    pontuação dela: assim as cinco condições usam os índices trigram da
    migration 033 (com `regexp_replace` na coluna, o OR inteiro virava
    varredura, 175 ms → 0,8 ms na cópia de 14/12). Fora dos dígitos, a coluna só
    tem o texto "Não encontrado", que não casa com dígito nenhum.
    """
    like = f"%{termo}%"
    condicoes = [
        DocumentModel.cpf.ilike(like),
        DocumentModel.filename.ilike(like),
        DocumentModel.uploaded_by_user_email.ilike(like),
        DocumentModel.patient_name.ilike(like),
    ]
    digitos = re.sub(r"\D", "", termo)
    if digitos:
        condicoes.append(
            DocumentModel.cpf.ilike(f"%{digitos}%")
        )
    return or_(*condicoes)


def _particularidades_da_linha(m) -> dict:
    """Particularidades mandadas ao ml-exams naquela chamada (migration 023); None nas linhas de antes dela."""
    return {"particularidades": m.particularidades, "particularidades_versao": m.particularidades_versao,
            "empresa_id": m.empresa_id, "empresa_fonte": m.empresa_fonte, "campos_regulados": m.campos_regulados,
            "regras_manuais": m.regras_manuais}


# Chamada ao ml-exams com resposta: um objeto JSON. Linhas gravadas antes de 09/12/2026 guardam a falha como o `null`
# do JSON (não o NULL do banco), que o IS NOT NULL sozinho deixava passar.
_COM_RESPOSTA = and_(CondutaSugestaoModel.resposta.isnot(None),
                     func.jsonb_typeof(CondutaSugestaoModel.resposta) == "object")


# DDL do startup sem fila de lock (17/12/2026). `ALTER TABLE ... ADD COLUMN IF NOT
# EXISTS` pede ACCESS EXCLUSIVE antes de ver que a coluna já existe, e o
# `CREATE INDEX IF NOT EXISTS` pede SHARE na tabela. Com um pg_dump rodando
# (deploy ou backup diário), o ALTER esperava o dump inteiro, e todo SELECT em
# `users` — toda requisição autenticada — entrava na fila atrás dele: em
# 17/12 a produção ficou ~10 min fora por um script que só importou o
# user_db durante o dump. Por isso o catálogo é consultado antes (sem lock na
# tabela) e o DDL só roda quando falta de fato, com `lock_timeout` para nunca
# segurar a fila por mais que alguns segundos.
_DDL_ADD_COLUMN = re.compile(r"^\s*ALTER TABLE\s+(\w+)\s+ADD COLUMN IF NOT EXISTS\s+(\w+)", re.I)
_DDL_CREATE_INDEX = re.compile(r"^\s*CREATE\s+(?:UNIQUE\s+)?INDEX IF NOT EXISTS\s+(\w+)", re.I)
_DDL_ENUM_VALUE = re.compile(r"^\s*ALTER TYPE\s+(\w+)\s+ADD VALUE IF NOT EXISTS\s+'([^']+)'", re.I)
DDL_LOCK_TIMEOUT = os.getenv("DDL_LOCK_TIMEOUT", "5s")


def _ddl_ja_aplicado(connection, sql: str) -> bool:
    """True quando o catálogo já tem o que o DDL idempotente criaria."""
    m = _DDL_ADD_COLUMN.match(sql)
    if m:
        return bool(connection.execute(text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"
        ), {"t": m.group(1).lower(), "c": m.group(2).lower()}).scalar())
    m = _DDL_CREATE_INDEX.match(sql)
    if m:
        return connection.execute(text("SELECT to_regclass(:i)"), {"i": m.group(1).lower()}).scalar() is not None
    m = _DDL_ENUM_VALUE.match(sql)
    if m:
        return bool(connection.execute(text(
            "SELECT 1 FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
            "WHERE t.typname = :t AND e.enumlabel = :v"
        ), {"t": m.group(1).lower(), "v": m.group(2)}).scalar())
    return False


def executar_ddl_idempotente(connection, sql: str, *, em_transacao: bool = True) -> bool:
    """Roda o DDL só se ele ainda falta. Devolve True se rodou.

    Em transação (engine.begin()), o `SET LOCAL lock_timeout` vale só para ela.
    Em autocommit (ALTER TYPE ... ADD VALUE), não há SET LOCAL: o valor de enum
    não pede lock de tabela, e a checagem prévia já evita o comando no dia a dia.
    """
    if _ddl_ja_aplicado(connection, sql):
        return False
    if em_transacao:
        connection.execute(text(f"SET LOCAL lock_timeout = '{DDL_LOCK_TIMEOUT}'"))
    logger.info("[DDL] aplicando: %s", " ".join(sql.split())[:160])
    connection.execute(text(sql))
    return True


class PostgresUserDatabase:
    """Implementação do banco de dados de usuários baseado em PostgreSQL."""

    def __init__(self, database_url: Optional[str] = None):
        """
        Inicializa conexão PostgreSQL.

        Args:
            database_url: String de conexão PostgreSQL
                         Formato: postgresql://user:password@host:port/dbname
        """
        self.database_url = database_url or os.getenv("DATABASE_URL")

        if not self.database_url:
            raise ValueError("DATABASE_URL not set")

        # DATABASE_URL padrão usa postgresql:// mas SQLAlchemy 2.0 requer postgresql+psycopg2://
        if self.database_url.startswith("postgresql://"):
            self.database_url = self.database_url.replace("postgresql://", "postgresql+psycopg2://", 1)

        # Configuração do pool de conexões para evitar erros SSL intermitentes
        self.engine = create_engine(
            self.database_url,
            echo=False,
            hide_parameters=True,  # A mensagem de erro do SQLAlchemy traz os valores da consulta (nome, CPF, payload)
            pool_pre_ping=True,  # Verifica se a conexão está viva antes de usar
            pool_recycle=3600,   # Recicla conexões a cada hora (evita conexões stale)
            pool_size=5,         # Tamanho base do pool
            max_overflow=10,     # Conexões extras permitidas sob carga
            connect_args={
                "connect_timeout": 10,  # Timeout de conexão em segundos
                "keepalives": 1,        # Habilita TCP keepalive
                "keepalives_idle": 30,  # Tempo antes de enviar keepalive
                "keepalives_interval": 10,  # Intervalo entre keepalives
                "keepalives_count": 5   # Número de keepalives antes de desistir
            }
        )
        self.SessionLocal = sessionmaker(bind=self.engine)

        # Enum userrole pode ter sido criado antes da role MANAGER existir
        self._ensure_role_enum_values()

        # Cria tabelas se não existirem
        Base.metadata.create_all(self.engine)
        self._ensure_user_columns()
        self._ensure_document_columns()
        self._ensure_notification_columns()
        self._ensure_audit_log_table()
        self._ensure_job_table()
        self._ensure_maintenance_table()

        # Preenche patient_name de documentos antigos (extraído do result_payload)
        self._backfill_patient_names()

        # Cria admin padrão se banco estiver vazio
        self._ensure_default_admin()

    def _get_session(self) -> Session:
        """Obtém uma nova sessão do banco de dados."""
        return self.SessionLocal()

    @staticmethod
    def _extract_patient_name(result_payload) -> Optional[str]:
        """Extrai o nome do paciente do payload de resultado, se presente."""
        if not isinstance(result_payload, dict):
            return None
        name = result_payload.get("patient_name") or result_payload.get("patientName")
        if isinstance(name, str) and name.strip():
            return name.strip()
        return None

    def _backfill_patient_names(self, batch_size: int = 200) -> None:
        """Preenche patient_name de documentos criados antes da coluna existir.

        Usa '' como sentinela para payloads sem nome, evitando reprocessar a
        cada boot. Roda em lotes para não carregar payloads grandes de uma vez.
        """
        session = self._get_session()
        try:
            total = 0
            while True:
                rows = (
                    session.query(DocumentModel)
                    .options(defer(DocumentModel.ocr_markdown), defer(DocumentModel.result_payload))
                    .filter(DocumentModel.patient_name.is_(None))
                    .filter(
                        or_(
                            DocumentModel.result_payload_compact.isnot(None),
                            DocumentModel.result_payload.isnot(None),
                        )
                    )
                    .limit(batch_size)
                    .all()
                )
                if not rows:
                    break
                for model in rows:
                    raw = model.result_payload_compact or model.result_payload
                    try:
                        payload = json.loads(raw) if raw else None
                    except (TypeError, ValueError):
                        payload = None
                    model.patient_name = self._extract_patient_name(payload) or ""
                session.commit()
                total += len(rows)
            if total:
                logger.info(f"[DB] Backfill de patient_name concluído: {total} documentos atualizados")
        except Exception as e:
            session.rollback()
            logger.error(f"[DB] Erro no backfill de patient_name: {e}")
        finally:
            session.close()

    def _ensure_role_enum_values(self) -> None:
        """Garante que o enum userrole contenha as roles novas (ex.: MANAGER).

        ALTER TYPE ... ADD VALUE precisa rodar fora de transação; em banco novo o
        tipo ainda não existe e o create_all cria com todos os valores.
        """
        with self.engine.connect() as connection:
            autocommit = connection.execution_options(isolation_level="AUTOCOMMIT")
            type_exists = autocommit.execute(
                text("SELECT 1 FROM pg_type WHERE typname = 'userrole'")
            ).scalar()
            if type_exists:
                executar_ddl_idempotente(autocommit, "ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'MANAGER'", em_transacao=False)
                executar_ddl_idempotente(autocommit, "ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'CURATOR'", em_transacao=False)
                # Visualizador só do dashboard: a coluna `role` (papel principal)
                # é o enum, e o principal de quem só tem VIEWER é VIEWER.
                executar_ddl_idempotente(autocommit, "ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'VIEWER'", em_transacao=False)
                # Médico: tela Conduta Médica e regras de conduta; pode ser o único cargo.
                executar_ddl_idempotente(autocommit, "ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'MEDICO'", em_transacao=False)
                # Auditor (STC-1374): vê tudo e não altera nada; é cargo único, então pode ser o principal.
                executar_ddl_idempotente(autocommit, "ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'AUDITOR'", em_transacao=False)

    def _ensure_user_columns(self) -> None:
        """Garante a coluna `roles` (migration 012) antes de qualquer consulta a users.

        Não basta a migration: o `auto_migrate` roda no evento de startup, DEPOIS
        deste construtor, e o `_ensure_default_admin` logo abaixo já faz um
        `query(UserModel).count()` — que seleciona todas as colunas mapeadas e
        quebraria o startup inteiro com "column users.roles does not exist".
        Mesmo SQL da migration, idempotente.
        """
        with self.engine.begin() as connection:
            executar_ddl_idempotente(connection, "ALTER TABLE users ADD COLUMN IF NOT EXISTS roles VARCHAR[]")
            connection.execute(text(
                "UPDATE users SET roles = ARRAY[role::text] "
                "WHERE roles IS NULL OR cardinality(roles) = 0"
            ))

    def _ensure_document_columns(self) -> None:
        """Garante que colunas novas existam para documentos."""
        with self.engine.begin() as connection:
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS file_path VARCHAR")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS run_id VARCHAR")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS result_payload TEXT")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS result_payload_compact TEXT")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS reviewed_by VARCHAR")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMP")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS approval_reason TEXT")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS rejection_reason TEXT")
            # Também na migration 010; repetido aqui pelo mesmo motivo do
            # archived_at abaixo: este método roda em todo startup.
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS rejection_codes JSONB")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS confidence_score DOUBLE PRECISION")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS quality_score DOUBLE PRECISION")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS mandatory_coverage DOUBLE PRECISION")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS exams_ocr TEXT[]")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS exams_brnet TEXT[]")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS content_hash VARCHAR")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS uploaded_by_user_email VARCHAR")
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS patient_name VARCHAR")
            # Escrito pelo job de arquivamento, não pela app. Vai aqui além da
            # migration 007 porque este método roda em TODO startup: uma VPS que
            # suba com o banco atrás da migration ainda ganha a coluna, e sem
            # ela o endpoint de visualização não consegue diferenciar documento
            # arquivado (410, com caminho de recuperação) de arquivo perdido
            # por defeito (404).
            executar_ddl_idempotente(connection, "ALTER TABLE documents ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP")
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_documents_patient_name ON documents(patient_name)")
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_documents_content_hash ON documents(content_hash)")
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_documents_uploader_email ON documents(uploaded_by_user_email)")
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_documents_reviewed_by ON documents(reviewed_by)")
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_documents_clinic_id ON documents(clinic_id)")
            # Índice parcial: só as linhas já arquivadas são consultadas, e são
            # a minoria. Mantém o índice pequeno e não pesa no INSERT do fluxo
            # normal, em que archived_at é sempre NULL.
            executar_ddl_idempotente(
                connection,
                "CREATE INDEX IF NOT EXISTS idx_documents_archived_at ON documents(archived_at) "
                "WHERE archived_at IS NOT NULL",
            )

    def _ensure_notification_columns(self) -> None:
        """Garante que colunas novas existam para notificações."""
        with self.engine.begin() as connection:
            executar_ddl_idempotente(connection, "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS metadata_json TEXT")
            executar_ddl_idempotente(connection, "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS user_id VARCHAR")
            executar_ddl_idempotente(connection, "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS user_email VARCHAR")

    def _ensure_audit_log_table(self) -> None:
        """Garante índices úteis para auditoria."""
        with self.engine.begin() as connection:
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_audit_logs_user_email ON audit_logs(user_email)")
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs(created_at)")
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_audit_logs_request_id ON audit_logs(request_id)")

    def _ensure_job_table(self) -> None:
        """Garante índices úteis para jobs."""
        with self.engine.begin() as connection:
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)")
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON jobs(created_at)")

    def _ensure_maintenance_table(self) -> None:
        """Garante índices úteis para janelas de manutenção."""
        with self.engine.begin() as connection:
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_maintenance_status ON maintenance_windows(status)")
            executar_ddl_idempotente(connection, "CREATE INDEX IF NOT EXISTS idx_maintenance_starts_at ON maintenance_windows(starts_at)")

    # =============== MÉTODOS DE NOTIFICAÇÃO ===============

    def _model_to_notification(self, model: NotificationModel) -> Notification:
        metadata = None
        if model and model.metadata_json:
            try:
                import json
                metadata = json.loads(model.metadata_json)
            except Exception:
                metadata = None
        return Notification(
            id=model.id,
            user_id=model.user_id,
            user_email=model.user_email,
            clinic_id=model.clinic_id,
            document_id=model.document_id,
            type=model.type,
            title=model.title,
            message=model.message,
            variant=model.variant,
            action_url=model.action_url,
            action_label=model.action_label,
            metadata=metadata,
            read=model.read,
            created_at=model.created_at.isoformat()
        )

    def create_notification(self, data: NotificationCreate) -> Notification:
        session = self._get_session()
        try:
            import uuid
            import json
            notification_model = NotificationModel(
                id=str(uuid.uuid4()),
                user_id=data.user_id,
                user_email=data.user_email,
                clinic_id=data.clinic_id,
                document_id=data.document_id,
                type=data.type,
                title=data.title,
                message=data.message,
                variant=data.variant,
                action_url=data.action_url,
                action_label=data.action_label,
            metadata_json=json.dumps(data.metadata, ensure_ascii=False) if data.metadata is not None else None,
                read=False,
                created_at=datetime.utcnow()
            )
            session.add(notification_model)
            session.commit()
            session.refresh(notification_model)
            return self._model_to_notification(notification_model)
        finally:
            session.close()

    # =============== MÉTODOS DE AUDITORIA ===============

    def _model_to_audit_log(self, model: AuditLogModel) -> AuditLog:
        metadata = None
        if model and model.metadata_json:
            try:
                import json
                metadata = json.loads(model.metadata_json)
            except Exception:
                metadata = None
        return AuditLog(
            id=model.id,
            user_id=model.user_id,
            user_email=model.user_email,
            user_role=model.user_role,
            action=model.action,
            resource=model.resource,
            resource_id=model.resource_id,
            method=model.method,
            path=model.path,
            status_code=model.status_code,
            ip=model.ip,
            user_agent=model.user_agent,
            request_id=model.request_id,
            metadata=metadata,
            created_at=model.created_at,
        )

    def create_audit_log(self, data: AuditLogCreate) -> AuditLog:
        session = self._get_session()
        try:
            import uuid
            import json
            audit_model = AuditLogModel(
                id=str(uuid.uuid4()),
                user_id=data.user_id,
                user_email=data.user_email,
                user_role=data.user_role,
                action=data.action,
                resource=data.resource,
                resource_id=data.resource_id,
                method=data.method,
                path=data.path,
                status_code=data.status_code,
                ip=data.ip,
                user_agent=data.user_agent,
                request_id=data.request_id,
                metadata_json=json.dumps(data.metadata, ensure_ascii=False) if data.metadata is not None else None,
                created_at=datetime.utcnow(),
            )
            session.add(audit_model)
            session.commit()
            session.refresh(audit_model)
            return self._model_to_audit_log(audit_model)
        finally:
            session.close()

    def list_audit_logs(
        self,
        limit: int = 200,
        user_id: Optional[str] = None,
        user_email: Optional[str] = None,
        action: Optional[str] = None,
        request_id: Optional[str] = None,
        since: Optional[datetime] = None,
    ) -> List[AuditLog]:
        session = self._get_session()
        try:
            query = session.query(AuditLogModel)
            if user_id:
                query = query.filter(AuditLogModel.user_id == user_id)
            if user_email:
                normalized = user_email.strip()
                if normalized:
                    query = query.filter(AuditLogModel.user_email.ilike(f"%{normalized}%"))
            if action:
                normalized_action = action.strip()
                if normalized_action:
                    query = query.filter(AuditLogModel.action.ilike(f"%{normalized_action}%"))
            if request_id:
                normalized_request = request_id.strip()
                if normalized_request:
                    query = query.filter(AuditLogModel.request_id.ilike(f"%{normalized_request}%"))
            if since:
                query = query.filter(AuditLogModel.created_at >= since)
            models = query.order_by(AuditLogModel.created_at.desc()).limit(limit).all()
            return [self._model_to_audit_log(model) for model in models]
        finally:
            session.close()

    # =============== MÉTODOS DE REFRESH TOKEN (SESSÕES) ===============

    def create_refresh_session(
        self,
        jti_hash: str,
        user_email: str,
        family_id: str,
        expires_at: datetime,
    ) -> None:
        """Registra uma nova sessão de refresh token."""
        session = self._get_session()
        try:
            session.add(
                RefreshTokenModel(
                    jti_hash=jti_hash,
                    user_email=user_email,
                    family_id=family_id,
                    expires_at=expires_at,
                    created_at=datetime.utcnow(),
                )
            )
            session.commit()
        finally:
            session.close()

    def get_refresh_session(self, jti_hash: str) -> Optional[dict]:
        """Busca uma sessão de refresh token pelo hash do jti."""
        session = self._get_session()
        try:
            model = session.query(RefreshTokenModel).filter(
                RefreshTokenModel.jti_hash == jti_hash
            ).first()
            if model is None:
                return None
            return {
                "jti_hash": model.jti_hash,
                "user_email": model.user_email,
                "family_id": model.family_id,
                "expires_at": model.expires_at,
                "created_at": model.created_at,
                "revoked_at": model.revoked_at,
                "replaced_by_jti_hash": model.replaced_by_jti_hash,
            }
        finally:
            session.close()

    def rotate_refresh_session(
        self,
        old_jti_hash: str,
        new_jti_hash: str,
        user_email: str,
        family_id: str,
        expires_at: datetime,
    ) -> bool:
        """Rotaciona uma sessão de refresh token de forma atômica.

        Revoga a sessão antiga e cria a nova na mesma família em uma única
        transação. Retorna False se a sessão antiga já estava revogada ou não
        existe (o UPDATE condicional impede uso duplo em corrida).
        """
        session = self._get_session()
        try:
            rows = session.query(RefreshTokenModel).filter(
                RefreshTokenModel.jti_hash == old_jti_hash,
                RefreshTokenModel.revoked_at.is_(None),
            ).update(
                {
                    "revoked_at": datetime.utcnow(),
                    "replaced_by_jti_hash": new_jti_hash,
                },
                synchronize_session=False,
            )
            if rows != 1:
                session.rollback()
                return False
            session.add(
                RefreshTokenModel(
                    jti_hash=new_jti_hash,
                    user_email=user_email,
                    family_id=family_id,
                    expires_at=expires_at,
                    created_at=datetime.utcnow(),
                )
            )
            session.commit()
            return True
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def revoke_refresh_family(self, family_id: str) -> int:
        """Revoga todas as sessões ativas de uma família de rotação."""
        session = self._get_session()
        try:
            rows = session.query(RefreshTokenModel).filter(
                RefreshTokenModel.family_id == family_id,
                RefreshTokenModel.revoked_at.is_(None),
            ).update({"revoked_at": datetime.utcnow()}, synchronize_session=False)
            session.commit()
            return rows
        finally:
            session.close()

    def purge_expired_refresh_sessions(self) -> int:
        """Remove sessões expiradas (housekeeping)."""
        session = self._get_session()
        try:
            rows = session.query(RefreshTokenModel).filter(
                RefreshTokenModel.expires_at < datetime.utcnow()
            ).delete(synchronize_session=False)
            session.commit()
            return rows
        finally:
            session.close()

    # =============== MÉTODOS DE JOBS (PROGRESSO ASSÍNCRONO) ===============

    def _model_to_job_dict(self, model: JobModel) -> dict:
        metadata = None
        result = None
        if model.metadata_json:
            try:
                metadata = json.loads(model.metadata_json)
            except Exception:
                metadata = None
        if model.result_json:
            try:
                result = json.loads(model.result_json)
            except Exception:
                result = None
        return {
            "job_id": model.id,
            "job_type": model.job_type,
            "status": model.status,
            "progress": model.progress,
            "current_step": model.current_step,
            "message": model.message,
            "created_at": model.created_at.isoformat() if model.created_at else None,
            "updated_at": model.updated_at.isoformat() if model.updated_at else None,
            "started_at": model.started_at.isoformat() if model.started_at else None,
            "completed_at": model.completed_at.isoformat() if model.completed_at else None,
            "result": result,
            "error": model.error,
            "metadata": metadata,
        }

    def create_job_record(self, job_id: str, job_type: str, metadata: Optional[dict] = None) -> dict:
        session = self._get_session()
        try:
            job_model = JobModel(
                id=job_id,
                job_type=job_type,
                status="pending",
                progress=0,
                current_step="pending",
                message="Job criado, aguardando processamento",
                metadata_json=json.dumps(metadata, ensure_ascii=False) if metadata is not None else None,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            session.add(job_model)
            session.commit()
            session.refresh(job_model)
            return self._model_to_job_dict(job_model)
        finally:
            session.close()

    def update_job_record(
        self,
        job_id: str,
        status: Optional[str] = None,
        progress: Optional[int] = None,
        current_step: Optional[str] = None,
        message: Optional[str] = None,
        result: Optional[dict] = None,
        error: Optional[str] = None,
        started_at: Optional[datetime] = None,
        completed_at: Optional[datetime] = None,
        metadata: Optional[dict] = None,
    ) -> Optional[dict]:
        session = self._get_session()
        try:
            model = session.query(JobModel).filter(JobModel.id == job_id).first()
            if not model:
                return None
            if status is not None:
                model.status = status
            if progress is not None:
                model.progress = progress
            if current_step is not None:
                model.current_step = current_step
            if message is not None:
                model.message = message
            if result is not None:
                model.result_json = json.dumps(result, ensure_ascii=False)
            if error is not None:
                model.error = error
            if metadata is not None:
                model.metadata_json = json.dumps(metadata, ensure_ascii=False)
            if started_at is not None:
                model.started_at = started_at
            if completed_at is not None:
                model.completed_at = completed_at
            model.updated_at = datetime.utcnow()
            session.commit()
            session.refresh(model)
            return self._model_to_job_dict(model)
        finally:
            session.close()

    def get_job_record(self, job_id: str) -> Optional[dict]:
        session = self._get_session()
        try:
            model = session.query(JobModel).filter(JobModel.id == job_id).first()
            return self._model_to_job_dict(model) if model else None
        finally:
            session.close()

    def get_job_record_scoped(
        self,
        job_id: str,
        *,
        papeis: List[UserRole],
        user_id: Optional[str] = None,
        clinic_id: Optional[str] = None,
    ) -> Optional[dict]:
        job = self.get_job_record(job_id)
        if not job:
            return None
        return job if self._job_visivel(job, papeis, user_id, clinic_id) else None

    @staticmethod
    def _job_visivel(
        job: dict, papeis: List[UserRole], user_id: Optional[str], clinic_id: Optional[str]
    ) -> bool:
        """Mesma regra de `v1_jobs._can_access_job`: cada cargo soma um recorte."""
        metadata = job.get("metadata") if isinstance(job.get("metadata"), dict) else {}
        if UserRole.ADMIN in papeis or UserRole.AUDITOR in papeis:
            return True
        if (UserRole.SENDER in papeis or UserRole.MANAGER in papeis or UserRole.MEDICO in papeis) and user_id \
                and metadata.get("uploaded_by_user_id") == user_id:
            return True
        if UserRole.CHECKER in papeis and clinic_id and metadata.get("clinic_id") == clinic_id:
            return True
        return False

    def list_job_records(self, status: Optional[str] = None, limit: int = 50) -> list[dict]:
        session = self._get_session()
        try:
            query = session.query(JobModel)
            if status:
                query = query.filter(JobModel.status == status)
            models = query.order_by(JobModel.created_at.desc()).limit(limit).all()
            return [self._model_to_job_dict(model) for model in models]
        finally:
            session.close()

    def list_stale_job_records(self, cutoff_time: datetime, limit: int = 100) -> list[dict]:
        """Lista jobs ativos (pending/in_progress) sem atualização desde `cutoff_time`.

        Usado pelo job_watchdog para detectar jobs órfãos que sobreviveram a
        restart de worker ou foram criados em outro processo.
        """
        session = self._get_session()
        try:
            query = (
                session.query(JobModel)
                .filter(JobModel.status.in_(["pending", "in_progress"]))
                .filter(JobModel.updated_at < cutoff_time)
                .order_by(JobModel.updated_at.asc())
                .limit(limit)
            )
            return [self._model_to_job_dict(model) for model in query.all()]
        finally:
            session.close()

    def tomar_jobs_interrompidos(self, *, criados_desde: datetime, criados_ate: datetime, mensagem: str) -> list[dict]:
        """Jobs ativos deixados pelo processo anterior, já marcados como retomados (ver `services/retomada_envios`).

        `retomadas` no metadata conta as vezes, e o `updated_at` novo tira o job da mira do watchdog.
        """
        session = self._get_session()
        try:
            models = (
                session.query(JobModel)
                .filter(JobModel.status.in_(["pending", "in_progress"]))
                .filter(JobModel.created_at >= criados_desde, JobModel.created_at < criados_ate)
                .order_by(JobModel.created_at.asc())
                .with_for_update(skip_locked=True)
                .all()
            )
            for model in models:
                metadata = self._model_to_job_dict(model)["metadata"] or {}
                metadata["retomadas"] = int(metadata.get("retomadas") or 0) + 1
                model.metadata_json = json.dumps(metadata, ensure_ascii=False)
                model.status = "pending"
                model.message = mensagem
                model.updated_at = datetime.utcnow()
            session.commit()
            return [self._model_to_job_dict(model) for model in models]
        finally:
            session.close()

    def documento_do_arquivo(self, file_path: str, desde: datetime) -> Optional[Document]:
        """O documento gravado a partir deste PDF guardado, enviado de `desde` em diante."""
        session = self._get_session()
        try:
            model = (
                session.query(DocumentModel)
                .filter(DocumentModel.uploaded_at >= desde, DocumentModel.file_path == file_path)
                .order_by(DocumentModel.uploaded_at.asc())
                .first()
            )
            return self._model_to_document(model) if model else None
        finally:
            session.close()

    def list_job_records_scoped(
        self,
        *,
        papeis: List[UserRole],
        status: Optional[str] = None,
        limit: int = 50,
        user_id: Optional[str] = None,
        clinic_id: Optional[str] = None,
    ) -> list[dict]:
        records = self.list_job_records(status=status, limit=limit)
        # Um job só uma vez, mesmo que dois cargos o liberem.
        return [job for job in records if self._job_visivel(job, papeis, user_id, clinic_id)]

    def list_notifications(self, clinic_id: Optional[str] = None, user_id: Optional[str] = None, limit: int = 100, include_read: bool = True) -> List[Notification]:
        session = self._get_session()
        try:
            query = session.query(NotificationModel)
            if user_id:
                query = query.filter(NotificationModel.user_id == user_id)
            if clinic_id:
                query = query.filter(NotificationModel.clinic_id == clinic_id)
            if not include_read:
                query = query.filter(NotificationModel.read == False)
            models = query.order_by(NotificationModel.created_at.desc()).limit(limit).all()
            return [self._model_to_notification(m) for m in models]
        finally:
            session.close()

    def mark_notification_read(self, notification_id: str, user_id: Optional[str] = None) -> Optional[Notification]:
        session = self._get_session()
        try:
            query = session.query(NotificationModel).filter(NotificationModel.id == notification_id)
            if user_id:
                query = query.filter(NotificationModel.user_id == user_id)
            model = query.first()
            if not model:
                return None
            model.read = True
            session.commit()
            session.refresh(model)
            return self._model_to_notification(model)
        finally:
            session.close()

    def mark_all_notifications_read(self, clinic_id: Optional[str] = None, user_id: Optional[str] = None) -> int:
        session = self._get_session()
        try:
            query = session.query(NotificationModel)
            if user_id:
                query = query.filter(NotificationModel.user_id == user_id)
            if clinic_id:
                query = query.filter(NotificationModel.clinic_id == clinic_id)
            updated = query.update({NotificationModel.read: True})
            session.commit()
            return updated
        finally:
            session.close()

    def clear_notifications(self, clinic_id: Optional[str] = None, user_id: Optional[str] = None) -> int:
        session = self._get_session()
        try:
            query = session.query(NotificationModel)
            if user_id:
                query = query.filter(NotificationModel.user_id == user_id)
            if clinic_id:
                query = query.filter(NotificationModel.clinic_id == clinic_id)
            updated = query.update({NotificationModel.read: True})
            session.commit()
            return updated
        finally:
            session.close()

    def _ensure_default_admin(self):
        """Cria usuário admin padrão se banco estiver vazio."""
        session = self._get_session()
        try:
            count = session.query(UserModel).count()
            if count == 0:
                # Cria admin padrão
                admin = UserModel(
                    id="admin-default",
                    email="gabriel.rodrigues@grupobrmed.com.br",
                    name="Gabriel Rodrigues",
                    role=UserRole.ADMIN,
                    roles=[UserRole.ADMIN.value],
                    is_active=True,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                session.add(admin)
                session.commit()
                print("✅ Default admin created: gabriel.rodrigues@grupobrmed.com.br")
        finally:
            session.close()

    def _model_to_user(self, model: UserModel) -> User:
        """Converte modelo SQLAlchemy para Pydantic User."""
        return User(
            id=model.id,
            email=model.email,
            name=model.name,
            role=model.role,
            roles=model.roles or [],
            is_active=model.is_active,
            clinic_id=model.clinic_id,
            # `User` aceita os dois como None. Chamar .isoformat() sem checar
            # transformava uma linha com timestamp nulo em 500 — e, na listagem,
            # derrubava a tela de administração inteira por causa dela.
            created_at=model.created_at.isoformat() if model.created_at else None,
            updated_at=model.updated_at.isoformat() if model.updated_at else None,
        )

    def get_user_by_email(self, email: str) -> Optional[User]:
        """Busca usuário por email."""
        session = self._get_session()
        try:
            model = session.query(UserModel).filter(UserModel.email == email).first()
            return self._model_to_user(model) if model else None
        finally:
            session.close()

    def get_user_by_id(self, user_id: str) -> Optional[User]:
        """Busca usuário por ID."""
        session = self._get_session()
        try:
            model = session.query(UserModel).filter(UserModel.id == user_id).first()
            return self._model_to_user(model) if model else None
        finally:
            session.close()

    def get_users_by_ids(self, user_ids: List[str]) -> List[User]:
        """Busca usuários por uma lista de IDs."""
        if not user_ids:
            return []
        session = self._get_session()
        try:
            models = session.query(UserModel).filter(UserModel.id.in_(user_ids)).all()
            return [self._model_to_user(m) for m in models]
        finally:
            session.close()

    def get_all_users(self) -> List[User]:
        """Obtém todos os usuários."""
        session = self._get_session()
        try:
            models = session.query(UserModel).all()
            return [self._model_to_user(m) for m in models]
        finally:
            session.close()

    def list_users(
        self, include_inactive: bool = False, clinic_id: Optional[str] = None
    ) -> List[User]:
        """Lista usuários com filtragem opcional.

        `clinic_id` recorta pelos usuários vinculados a uma clínica. Na prática
        são os SENDER: ADMIN, MANAGER e CHECKER têm `clinic_id` nulo, porque
        enxergam todas as clínicas.

        Uma linha inconsistente **não** derruba a lista. Antes derrubava: a tela
        de administração inteira respondia 500 por causa de um registro, sem dizer
        qual, e como a listagem é o que confirma a criação de usuário, parecia que
        criar usuário estava quebrado (o POST respondia 201 normalmente).

        Por isso a consulta traz `role` como TEXTO, e não pelo enum do ORM: o
        enum do Postgres foi criado pelo `create_all` e nunca foi migrado, então
        pode conter valor que o `UserRole` de hoje não tem. Nesse caso o próprio
        `query.all()` estourava, antes de qualquer conversão — proteger só a
        conversão não bastaria.

        Linha que não converte sai do resultado e vai para o log com o id, que é
        o que permite achar e corrigir o registro.
        """
        session = self._get_session()
        try:
            query = session.query(
                UserModel.id,
                UserModel.email,
                UserModel.name,
                cast(UserModel.role, String).label("role"),
                UserModel.roles,
                UserModel.is_active,
                UserModel.clinic_id,
                UserModel.created_at,
                UserModel.updated_at,
            )
            if not include_inactive:
                query = query.filter(UserModel.is_active == True)
            if clinic_id is not None:
                query = query.filter(UserModel.clinic_id == clinic_id)

            usuarios: List[User] = []
            invalidas: List[str] = []
            for linha in query.all():
                try:
                    usuarios.append(User(
                        id=linha.id,
                        email=linha.email,
                        name=linha.name,
                        role=linha.role,
                        roles=linha.roles or [],
                        is_active=linha.is_active,
                        clinic_id=linha.clinic_id,
                        created_at=linha.created_at.isoformat() if linha.created_at else None,
                        updated_at=linha.updated_at.isoformat() if linha.updated_at else None,
                    ))
                except Exception as exc:  # noqa: BLE001 - uma linha não pode matar a lista
                    # Só o tipo do erro e o CAMPO que falhou. A mensagem do
                    # Pydantic embute o valor rejeitado, e email e nome são PII
                    # (ver app/core/pii.py). O id basta para achar o registro.
                    motivo = type(exc).__name__
                    erros = getattr(exc, "errors", None)
                    if callable(erros):
                        try:
                            campos = sorted({str(e.get("loc", ("?",))[0]) for e in erros()})
                            motivo = f"{motivo} em {', '.join(campos)}"
                        except Exception:  # noqa: BLE001 - log não pode falhar
                            pass
                    invalidas.append(f"{linha.id} ({motivo})")

            if invalidas:
                # Sem PII: só id e o motivo. Email e nome ficam de fora de propósito.
                logger.error(
                    "[USERS] %s de %s registros não puderam ser lidos e ficaram fora da "
                    "listagem: %s",
                    len(invalidas), len(invalidas) + len(usuarios), "; ".join(invalidas[:10]),
                )
            acessos = self.acessos_dashboard()
            return [com_dashboard(u, acessos.get(u.id)) for u in usuarios]
        finally:
            session.close()

    def acessos_dashboard(self) -> dict:
        """{user_id: ver} de quem teve o dashboard definido na gestão (ver `UsuarioAcessoDashboardModel`)."""
        session = self._get_session()
        try:
            return {
                linha.user_id: linha.ver
                for linha in session.query(UsuarioAcessoDashboardModel.user_id, UsuarioAcessoDashboardModel.ver)
            }
        finally:
            session.close()

    def acesso_dashboard(self, user_id: str) -> Optional[bool]:
        """O que a gestão definiu para o usuário, ou None (vale o padrão do cargo)."""
        session = self._get_session()
        try:
            linha = session.get(UsuarioAcessoDashboardModel, user_id)
            return None if linha is None else linha.ver
        finally:
            session.close()

    def definir_dashboard(self, user_id: str, ver: bool, autor: Optional[str] = None) -> None:
        """Grava o checkbox "Ver o dashboard" do usuário, com quem mudou e quando."""
        session = self._get_session()
        try:
            linha = session.get(UsuarioAcessoDashboardModel, user_id)
            if linha is None:
                session.add(UsuarioAcessoDashboardModel(user_id=user_id, ver=ver, alterado_por=autor))
            elif linha.ver != ver:
                linha.ver, linha.alterado_por, linha.alterado_em = ver, autor, datetime.utcnow()
            session.commit()
        finally:
            session.close()

    def get_users_activity(
        self,
        user_ids: List[str],
        user_emails: List[str],
    ) -> dict[str, dict[str, Optional[datetime]]]:
        """Último envio e último login de um conjunto de usuários.

        Devolve `{user_id: {"last_upload_at": dt|None, "last_login_at": dt|None}}`.

        **Duas consultas agregadas, nunca uma por usuário.** Uma clínica grande
        tem dezenas de SENDER; fazer N+1 aqui transformaria abrir a linha da
        clínica numa espera visível.

        As duas chaves são diferentes de propósito:

        - o envio sai de `documents.uploaded_by_user_id`, que é a chave real e
          sobrevive a troca de e-mail;
        - o login sai de `audit_logs`, que **não tem** `user_id` preenchido de
          forma confiável na trilha de autenticação (`auth.login.success` grava
          `user_email`, inclusive nas recusas em que ainda não há usuário
          resolvido — ver CLAUDE.md). Por isso o join do login é por e-mail.

        Só `auth.login.success` conta. `auth.refresh.success` é o token sendo
        renovado em segundo plano: contaria como "logou agora" uma aba deixada
        aberta, que é justamente o oposto do que a pergunta quer saber.
        """
        vazio: dict[str, dict[str, Optional[datetime]]] = {
            uid: {"last_upload_at": None, "last_login_at": None} for uid in user_ids
        }
        if not user_ids:
            return vazio

        session = self._get_session()
        try:
            for uid, ultimo in (
                session.query(
                    DocumentModel.uploaded_by_user_id,
                    func.max(DocumentModel.uploaded_at),
                )
                .filter(DocumentModel.uploaded_by_user_id.in_(user_ids))
                .group_by(DocumentModel.uploaded_by_user_id)
            ):
                if uid in vazio:
                    vazio[uid]["last_upload_at"] = ultimo

            # O e-mail volta para o id do usuário correspondente.
            por_email = {
                (email or "").lower(): uid
                for uid, email in zip(user_ids, user_emails)
                if email
            }
            if por_email:
                # A comparação é pela COLUNA crua, não por `lower(user_email)`:
                # existe `idx_audit_logs_user_email` sobre a coluna, e envolvê-la
                # numa função descarta o índice e vira Seq Scan — numa tabela que
                # cresce a cada requisição não-GET do sistema inteiro. A caixa é
                # coberta mandando as duas formas na lista do IN e normalizando a
                # chave depois, em Python.
                procurados = {e for e in user_emails if e}
                procurados |= {e.lower() for e in procurados}
                for email, ultimo in (
                    session.query(
                        AuditLogModel.user_email,
                        func.max(AuditLogModel.created_at),
                    )
                    .filter(
                        AuditLogModel.user_email.in_(sorted(procurados)),
                        AuditLogModel.action == "auth.login.success",
                    )
                    .group_by(AuditLogModel.user_email)
                ):
                    uid = por_email.get((email or "").lower())
                    if uid is None:
                        continue
                    anterior = vazio[uid]["last_login_at"]
                    # Duas caixas do mesmo e-mail podem cair no mesmo usuário.
                    if anterior is None or (ultimo and ultimo > anterior):
                        vazio[uid]["last_login_at"] = ultimo

            return vazio
        finally:
            session.close()

    def get_clinic_last_upload(self, clinic_id: str) -> Optional[datetime]:
        """Data do último documento enviado pela clínica, por qualquer usuário.

        Não é o máximo dos usuários de hoje: documento enviado por alguém que
        foi desvinculado ou desativado continua sendo envio da clínica. É essa
        diferença que responde "a clínica está parada?" sem depender de quem
        ainda está na lista.
        """
        session = self._get_session()
        try:
            return (
                session.query(func.max(DocumentModel.uploaded_at))
                .filter(DocumentModel.clinic_id == clinic_id)
                .scalar()
            )
        finally:
            session.close()

    def create_user(
        self,
        email: str,
        name: str,
        role: UserRole = UserRole.CHECKER,
        clinic_id: Optional[str] = None,
        roles: Optional[List[UserRole]] = None,
    ) -> User:
        """Cria um novo usuário.

        `roles` é a lista de cargos; sem ela, vale `[role]`. A coluna `role`
        recebe sempre o principal da lista (ver `PRECEDENCIA_PAPEIS`).
        """
        papeis = normalizar_papeis(roles or [role])
        role = papeis[0]
        session = self._get_session()
        try:
            # Verifica se usuário já existe
            existing = session.query(UserModel).filter(UserModel.email == email).first()
            if existing:
                if existing.is_active:
                    raise ValueError(f"Usuário com o e-mail {email} já existe")
                # Reativa usuário inativo
                existing.name = name
                existing.role = role
                existing.roles = [p.value for p in papeis]
                existing.is_active = True
                existing.clinic_id = clinic_id
                existing.updated_at = datetime.utcnow()
                session.commit()
                session.refresh(existing)
                return self._model_to_user(existing)

            # Cria novo usuário
            import uuid
            user_model = UserModel(
                id=str(uuid.uuid4()),
                email=email,
                name=name,
                role=role,
                roles=[p.value for p in papeis],
                is_active=True,
                clinic_id=clinic_id,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )

            session.add(user_model)
            session.commit()
            session.refresh(user_model)

            return self._model_to_user(user_model)
        finally:
            session.close()

    def update_user(
        self,
        user_id: str,
        name: Optional[str] = None,
        role: Optional[UserRole] = None,
        is_active: Optional[bool] = None,
        clinic_id: Optional[str] = None,
        roles: Optional[List[UserRole]] = None,
        limpar_clinica: bool = False,
    ) -> User:
        """Atualiza usuário.

        `clinic_id=None` quer dizer "não mexer"; para tirar a clínica (o usuário
        deixou de ser SENDER) use `limpar_clinica=True`.
        """
        session = self._get_session()
        try:
            user_model = session.query(UserModel).filter(UserModel.id == user_id).first()
            if not user_model:
                raise ValueError(f"User {user_id} not found")

            # Atualiza campos
            if name is not None:
                user_model.name = name
            if roles is not None or role is not None:
                papeis = normalizar_papeis(roles if roles is not None else [role])
                if not papeis:
                    raise ValueError("O usuário precisa ter pelo menos um cargo")
                user_model.role = papeis[0]
                user_model.roles = [p.value for p in papeis]
            if is_active is not None:
                user_model.is_active = is_active
            if limpar_clinica:
                user_model.clinic_id = None
            elif clinic_id is not None:
                user_model.clinic_id = clinic_id

            user_model.updated_at = datetime.utcnow()

            session.commit()
            session.refresh(user_model)

            return self._model_to_user(user_model)
        finally:
            session.close()

    def delete_user(self, user_id: str) -> bool:
        """Exclusão suave do usuário (marca como inativo)."""
        session = self._get_session()
        try:
            user_model = session.query(UserModel).filter(UserModel.id == user_id).first()
            if not user_model:
                raise ValueError(f"User {user_id} not found")

            user_model.is_active = False
            user_model.updated_at = datetime.utcnow()
            session.commit()
            return True
        finally:
            session.close()

    # =============== MÉTODOS DE CLÍNICA ===============

    def _model_to_clinic(self, model: ClinicModel) -> Clinic:
        """Converte modelo SQLAlchemy para Pydantic Clinic."""
        return Clinic(
            id=model.id,
            name=model.name,
            cnpj=model.cnpj,
            phone=model.phone,
            address=model.address,
            city=model.city,
            state=model.state,
            brnet_id=model.brnet_id,
            email=model.email,
            is_active=model.is_active,
            # `User` aceita os dois como None. Chamar .isoformat() sem checar
            # transformava uma linha com timestamp nulo em 500 — e, na listagem,
            # derrubava a tela de administração inteira por causa dela.
            created_at=model.created_at.isoformat() if model.created_at else None,
            updated_at=model.updated_at.isoformat() if model.updated_at else None,
        )

    def get_clinic_by_id(self, clinic_id: str) -> Optional[Clinic]:
        """Busca clínica por ID."""
        session = self._get_session()
        try:
            model = session.query(ClinicModel).filter(ClinicModel.id == clinic_id).first()
            return self._model_to_clinic(model) if model else None
        finally:
            session.close()

    def get_clinic_by_name(self, name: str) -> Optional[Clinic]:
        """Busca clínica por nome."""
        session = self._get_session()
        try:
            model = session.query(ClinicModel).filter(ClinicModel.name == name).first()
            return self._model_to_clinic(model) if model else None
        finally:
            session.close()

    def get_all_clinics(self, include_inactive: bool = False) -> List[Clinic]:
        """Obtém todas as clínicas."""
        session = self._get_session()
        try:
            query = session.query(ClinicModel)
            if not include_inactive:
                query = query.filter(ClinicModel.is_active == True)
            models = query.all()
            return [self._model_to_clinic(m) for m in models]
        finally:
            session.close()

    def create_clinic(
        self,
        name: str,
        cnpj: Optional[str] = None,
        phone: Optional[str] = None,
        address: Optional[str] = None,
        city: Optional[str] = None,
        state: Optional[str] = None,
        brnet_id: Optional[str] = None,
        email: Optional[str] = None,
    ) -> Clinic:
        """Cria uma nova clínica."""
        session = self._get_session()
        try:
            # Cria nova clínica
            import uuid
            clinic_model = ClinicModel(
                id=str(uuid.uuid4()),
                name=name,
                cnpj=cnpj,
                phone=phone,
                address=address,
                city=city,
                state=state,
                brnet_id=brnet_id,
                email=email,
                is_active=True,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )

            session.add(clinic_model)
            session.commit()
            session.refresh(clinic_model)

            return self._model_to_clinic(clinic_model)
        finally:
            session.close()

    def update_clinic(
        self,
        clinic_id: str,
        name: Optional[str] = None,
        cnpj: Optional[str] = None,
        phone: Optional[str] = None,
        address: Optional[str] = None,
        city: Optional[str] = None,
        state: Optional[str] = None,
        is_active: Optional[bool] = None,
        brnet_id: Optional[str] = None,
        remover_vinculo_brnet: bool = False,
        email: Optional[str] = None,
    ) -> Clinic:
        """Atualiza clínica. `brnet_id` None não mexe no vínculo; para tirá-lo, `remover_vinculo_brnet`."""
        session = self._get_session()
        try:
            clinic_model = session.query(ClinicModel).filter(ClinicModel.id == clinic_id).first()
            if not clinic_model:
                raise ValueError(f"Clinic {clinic_id} not found")

            # Atualiza campos
            if name is not None:
                clinic_model.name = name
            if cnpj is not None:
                clinic_model.cnpj = cnpj
            if phone is not None:
                clinic_model.phone = phone
            if address is not None:
                clinic_model.address = address
            if city is not None:
                clinic_model.city = city
            if state is not None:
                clinic_model.state = state
            if is_active is not None:
                clinic_model.is_active = is_active
            if remover_vinculo_brnet:
                clinic_model.brnet_id = None
            elif brnet_id is not None:
                clinic_model.brnet_id = brnet_id
            if email is not None:
                clinic_model.email = email

            clinic_model.updated_at = datetime.utcnow()

            session.commit()
            session.refresh(clinic_model)

            return self._model_to_clinic(clinic_model)
        finally:
            session.close()

    # =============== MÉTODOS DE DOCUMENTO ===============

    def _compact_payload_for_storage(self, payload: Optional[dict]) -> Optional[dict]:
        if not isinstance(payload, dict):
            return payload
        compact = dict(payload)
        ocr_result = compact.get("ocr_result")
        if isinstance(ocr_result, dict):
            ocr_result = dict(ocr_result)
            if "text" in ocr_result:
                ocr_result.pop("text", None)
            compact["ocr_result"] = ocr_result
        return compact

    def _model_to_document(
        self,
        model: DocumentModel,
        include_ocr_markdown: bool = True,
        use_compact_payload: bool = False,
    ) -> Document:
        """Converte modelo SQLAlchemy para Pydantic Document."""
        result_payload = None
        raw_payload = None
        if model:
            if use_compact_payload and getattr(model, "result_payload_compact", None):
                raw_payload = model.result_payload_compact
            elif not use_compact_payload:
                raw_payload = model.result_payload
            elif "result_payload" in model.__dict__:
                raw_payload = model.result_payload
        if raw_payload:
            try:
                import json
                result_payload = json.loads(raw_payload)
            except Exception:
                result_payload = None
        def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
            if not value:
                return None
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return Document(
            id=model.id,
            clinic_id=model.clinic_id,
            clinic_name=getattr(model, "clinic_name", None),
            uploaded_by_user_id=model.uploaded_by_user_id,
            uploaded_by_user_email=getattr(model, "uploaded_by_user_email", None),
            content_hash=getattr(model, "content_hash", None),
            file_path=getattr(model, "file_path", None),
            filename=model.filename,
            cpf=model.cpf,
            uploaded_at=_as_utc(model.uploaded_at),
            exams_found=model.exams_found,
            exams_ocr=getattr(model, "exams_ocr", None),
            exams_brnet=getattr(model, "exams_brnet", None),
            validation_status=model.validation_status,
            ocr_markdown=model.ocr_markdown if include_ocr_markdown else None,
            run_id=model.run_id,
            result_payload=result_payload,
            reviewed_by=getattr(model, "reviewed_by", None),
            reviewed_at=_as_utc(getattr(model, "reviewed_at", None)),
            approval_reason=getattr(model, "approval_reason", None),
            rejection_reason=getattr(model, "rejection_reason", None),
            rejection_codes=getattr(model, "rejection_codes", None),
            confidence_score=model.confidence_score,
            quality_score=model.quality_score,
            mandatory_coverage=model.mandatory_coverage,
            archived_at=_as_utc(getattr(model, "archived_at", None)),
            reenvio_de=getattr(model, "reenvio_de", None),
            origem=getattr(model, "origem", None),
            encaminhar_medico=getattr(model, "encaminhar_medico", None),
            observacao_encaminhamento=getattr(model, "observacao_encaminhamento", None),
            storage_filename=(getattr(model, "file_path", None) or "").rsplit("/", 1)[-1] or None,
            created_at=_as_utc(model.created_at),
            updated_at=_as_utc(model.updated_at)
        )

    def get_document_by_id(self, document_id: str) -> Optional[Document]:
        """Busca documento por ID."""
        session = self._get_session()
        try:
            model = session.query(DocumentModel).filter(DocumentModel.id == document_id).first()
            return self._model_to_document(model) if model else None
        finally:
            session.close()

    def get_documents_by_clinic(self, clinic_id: str, use_compact_payload: bool = False) -> List[Document]:
        """Obtém todos os documentos de uma clínica específica."""
        session = self._get_session()
        try:
            t_query = time.perf_counter()
            query_options = [defer(DocumentModel.ocr_markdown)]
            if use_compact_payload:
                query_options.append(defer(DocumentModel.result_payload))
            models = (
                session.query(DocumentModel)
                .options(*query_options)
                .filter(DocumentModel.clinic_id == clinic_id)
                .all()
            )
            query_elapsed = time.perf_counter() - t_query
            t_map = time.perf_counter()
            docs = [
                self._model_to_document(
                    m,
                    include_ocr_markdown=False,
                    use_compact_payload=use_compact_payload,
                )
                for m in models
            ]
            map_elapsed = time.perf_counter() - t_map
            total_elapsed = query_elapsed + map_elapsed
            logger.info(
                "[DB] get_documents_by_clinic query=%.2fs map=%.2fs total=%.2fs rows=%d",
                query_elapsed,
                map_elapsed,
                total_elapsed,
                len(models),
            )
            return docs
        finally:
            session.close()

    def get_all_documents(self, use_compact_payload: bool = False, incluir_medico: bool = False) -> List[Document]:
        """Obtém todos os documentos (para CHECKER/ADMIN). Sem `incluir_medico`, sai o enviado pelo médico
        (`origem = 'medico'`): ele não é envio de clínica e não entra em lista nem contagem de envios."""
        session = self._get_session()
        try:
            t_query = time.perf_counter()
            query_options = [defer(DocumentModel.ocr_markdown)]
            if use_compact_payload:
                query_options.append(defer(DocumentModel.result_payload))
            query = session.query(DocumentModel).options(*query_options)
            if not incluir_medico:
                query = query.filter(DocumentModel.origem.is_(None))
            models = query.all()
            query_elapsed = time.perf_counter() - t_query
            t_map = time.perf_counter()
            docs = [
                self._model_to_document(
                    m,
                    include_ocr_markdown=False,
                    use_compact_payload=use_compact_payload,
                )
                for m in models
            ]
            map_elapsed = time.perf_counter() - t_map
            total_elapsed = query_elapsed + map_elapsed
            logger.info(
                "[DB] get_all_documents query=%.2fs map=%.2fs total=%.2fs rows=%d",
                query_elapsed,
                map_elapsed,
                total_elapsed,
                len(models),
            )
            return docs
        finally:
            session.close()

    def list_documents_paged(
        self,
        *,
        role: UserRole,
        clinic_id: Optional[str],
        user_id: Optional[str] = None,
        queue: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
        use_compact_payload: bool = True,
        search: Optional[str] = None,
        status_filter: Optional[str] = None,
        sort_by: str = "uploaded_at",
        sort_dir: str = "desc",
        filter_clinic_id: Optional[str] = None,
        uploaded_from: Optional[datetime] = None,
        uploaded_to: Optional[datetime] = None,
        previsao_from: Optional[date] = None,
        previsao_to: Optional[date] = None,
        aprovado_from: Optional[datetime] = None,
        aprovado_to: Optional[datetime] = None,
        origem: Optional[str] = None,
        situacao_conduta: Optional[str] = None,
        conduta_ml: Optional[str] = None,
    ) -> dict:
        """
        Lista documentos paginados com escopo por role e filtros de fila.

        `conduta_ml` é o filtro da fila `checagem`: "liberado" = só os que o ML liberou logo após o envio (LIBERADO, sem
        regra que exija reter), os únicos que o revisor pode aprovar sem encaminhar ao médico.

        `origem` é o filtro Origem da fila `medico`: "medico" = só os enviados pelo médico, "checagem" = só os
        aprovados pelo revisor. Nas outras filas o enviado pelo médico já não entra.

        `situacao_conduta` é o filtro Situação da fila `medico`, pela decisão gravada em `conduta_decisoes`:
        "registrado" = com decisão do médico, "aguardando" = sem nenhuma. Na fila `medico`, cada item vem com
        `conduta_decisao` (a conduta da última decisão).

        `uploaded_from`/`uploaded_to` recortam pela data de envio num intervalo
        semiaberto [de, até), em UTC sem fuso — o mesmo formato de
        `uploaded_at`. Quem converte o dia local em instante é o chamador: o
        "dia 15" do revisor começa às 03:00 UTC, e só o browser sabe disso.

        `previsao_from`/`previsao_to` recortam pela previsão de liberação, com
        as duas pontas inclusas. É data de calendário, sem fuso: não há
        conversão a fazer. Qualquer uma das pontas pode faltar ("atrasados" é
        só o `previsao_to`), e documento sem previsão sai do recorte.

        `aprovado_from`/`aprovado_to` recortam pela aprovação do revisor
        (`reviewed_at`), no mesmo intervalo semiaberto do envio. É o recorte da
        fila `medico`: o documento chega ao médico quando o revisor aprova.
        """
        session = self._get_session()
        try:
            query_options = [defer(DocumentModel.ocr_markdown)]
            if use_compact_payload:
                query_options.append(defer(DocumentModel.result_payload))

            base_query = session.query(DocumentModel).options(*query_options)

            if role in GLOBAL_READ_ROLES:
                scoped_query = base_query
            else:
                if not clinic_id:
                    raise ValueError("Usuário SENDER deve estar associado a uma clínica")
                scoped_query = base_query.filter(DocumentModel.clinic_id == clinic_id)
                if user_id:
                    scoped_query = scoped_query.filter(DocumentModel.uploaded_by_user_id == user_id)

            if filter_clinic_id:
                scoped_query = scoped_query.filter(DocumentModel.clinic_id == filter_clinic_id)

            normalized_search = (search or "").strip()
            if normalized_search:
                scoped_query = scoped_query.filter(_filtro_busca_documento(normalized_search))

            # Data de envio vale também para os cards de contagem, como a busca
            # e a clínica: "pendentes de ontem" tem de bater com a lista.
            filtros_envio = []
            if uploaded_from:
                filtros_envio.append(DocumentModel.uploaded_at >= uploaded_from)
            if uploaded_to:
                filtros_envio.append(DocumentModel.uploaded_at < uploaded_to)
            if filtros_envio:
                scoped_query = scoped_query.filter(*filtros_envio)

            # Previsão de liberação: mesmo raciocínio, entra nos cards também.
            filtros_previsao = []
            if previsao_from:
                filtros_previsao.append(DocumentModel.data_previsao_liberacao >= previsao_from)
            if previsao_to:
                filtros_previsao.append(DocumentModel.data_previsao_liberacao <= previsao_to)
            if filtros_previsao:
                scoped_query = scoped_query.filter(*filtros_previsao)

            # Quando o documento chegou ao médico: a aprovação do revisor ou, no enviado pelo médico (sem revisor),
            # o envio.
            chegada_ao_medico = func.coalesce(DocumentModel.reviewed_at, DocumentModel.uploaded_at)
            filtros_aprovacao = []
            if aprovado_from:
                filtros_aprovacao.append(chegada_ao_medico >= aprovado_from)
            if aprovado_to:
                filtros_aprovacao.append(chegada_ao_medico < aprovado_to)
            if filtros_aprovacao:
                scoped_query = scoped_query.filter(*filtros_aprovacao)

            # O documento enviado pelo médico só existe na fila dele: fora dela, nenhuma lista nem card de contagem
            # o mostra, para não mexer nos números das clínicas.
            if queue != "medico":
                scoped_query = scoped_query.filter(DocumentModel.origem.is_(None))

            if queue == "pendentes":
                # Reenvio de prontuário já liberado não espera nada da clínica:
                # fica no Histórico, com o alerta da liberação.
                scoped_query = scoped_query.filter(
                    or_(
                        DocumentModel.validation_status.is_(None),
                        DocumentModel.validation_status.notin_(("validated", "reenvio")),
                    )
                )
            elif queue == "checagem":
                scoped_query = scoped_query.filter(
                    or_(
                        DocumentModel.validation_status == "validated",
                        DocumentModel.validation_status == "pending",
                        and_(
                            DocumentModel.validation_status == "rejected",
                            DocumentModel.reviewed_by.is_(None),
                        ),
                    )
                )
                if conduta_ml == "liberado":
                    scoped_query = scoped_query.filter(
                        session.query(DocumentoCondutaMlModel.document_id)
                        .filter(
                            DocumentoCondutaMlModel.document_id == DocumentModel.id,
                            DocumentoCondutaMlModel.situacao_aso == "LIBERADO",
                            DocumentoCondutaMlModel.acao_obrigatoria.is_(None),
                        )
                        .exists()
                    )
            elif queue == "medico":
                # Só o aprovado pelo revisor: o "validated" sem `reviewed_by` é a
                # IA aprovando sozinha, ainda à espera da Checagem.
                # E só o com alteração (04/12/2026): sai o documento calculado com a
                # lista vazia. Sem linha (ainda não calculado), continua aparecendo.
                sem_alteracao = (
                    session.query(DocumentoAlteracaoModel.document_id)
                    .filter(
                        DocumentoAlteracaoModel.document_id == DocumentModel.id,
                        func.jsonb_array_length(DocumentoAlteracaoModel.alteracoes) == 0,
                    )
                    .exists()
                )
                # Decisão "Liberado" do revisor gravada pelo "Aprovar sem encaminhar" de 11/12/2026 (antes do checkbox):
                # já decidido, não vai à fila do médico.
                sem_medico = (
                    session.query(CondutaDecisaoModel.id)
                    .filter(
                        CondutaDecisaoModel.document_id == DocumentModel.id,
                        CondutaDecisaoModel.origem == "checagem",
                    )
                    .exists()
                )
                # O enviado pelo próprio médico entra direto, com qualquer decisão da IA e com ou sem alteração:
                # ele não passou pela Checagem e foi o médico que pediu a análise.
                # "Deseja encaminhar para análise médica" (14/12/2026): marcado, vai ao médico sempre, liberado pelo
                # ML ou não, com ou sem alteração. Com alteração, vai marcado ou não. Desmarcado e sem alteração, não
                # vai. NULL (aprovado antes do checkbox) segue a regra de 11/12: o liberado pelo ML conta como
                # marcado e o resto só vai com alteração (assim o histórico sem alteração não volta à fila).
                liberado_pelo_ml = (
                    session.query(DocumentoCondutaMlModel.document_id)
                    .filter(
                        DocumentoCondutaMlModel.document_id == DocumentModel.id,
                        DocumentoCondutaMlModel.situacao_aso == "LIBERADO",
                        DocumentoCondutaMlModel.acao_obrigatoria.is_(None),
                    )
                    .exists()
                )
                scoped_query = scoped_query.filter(
                    or_(
                        DocumentModel.origem == "medico",
                        and_(
                            DocumentModel.validation_status == "validated",
                            DocumentModel.reviewed_by.isnot(None),
                            or_(
                                DocumentModel.encaminhar_medico.is_(True),
                                ~sem_alteracao,
                                and_(liberado_pelo_ml, DocumentModel.encaminhar_medico.is_(None)),
                            ),
                            ~sem_medico,
                        ),
                    )
                )
                # Só entra com a conduta pronta (10/12/2026): enquanto a fila da aprovação calcula (ficha e
                # ml-exams), o documento fica por baixo dos panos e, quando aparece, abre na hora. Rede de
                # segurança: sem conduta depois de CONDUTA_ESPERA_TELA_MIN minutos da aprovação, aparece mesmo assim
                # (ml-exams fora do ar, tentativas esgotadas) e calcula na abertura, para nenhum ASO ficar escondido.
                # O enviado pelo próprio médico entra logo: ele acabou de mandar e espera vê-lo; a abertura mostra
                # "Calculando a sugestão..." até a fila terminar. Sem a fila ligada, nada calcula antes: o filtro
                # não se aplica.
                if os.getenv("CONDUTA_NA_APROVACAO", "true").lower() == "true":
                    # Linha em conduta_calculos só existe com resposta do ml-exams (a falha não grava cálculo).
                    com_conduta = (
                        session.query(CondutaCalculoModel.document_id)
                        .filter(CondutaCalculoModel.document_id == DocumentModel.id)
                        .exists()
                    )
                    espera = timedelta(minutes=float(os.getenv("CONDUTA_ESPERA_TELA_MIN", "30")))
                    chegada = func.coalesce(DocumentModel.reviewed_at, DocumentModel.uploaded_at)
                    scoped_query = scoped_query.filter(
                        or_(DocumentModel.origem == "medico", com_conduta, chegada < datetime.utcnow() - espera)
                    )
                    # Recálculo pedido e ainda não terminado (o revisor corrigiu um valor, deixou parecer ou acabou de
                    # aprovar, 11/12/2026): a conduta guardada é de antes, e o médico veria a sugestão velha. Espera a
                    # fila, com a mesma rede de segurança: passado CONDUTA_ESPERA_TELA_MIN do pedido, aparece.
                    recalculo_pendente = (
                        session.query(DocumentoCondutaMlModel.document_id)
                        .filter(
                            DocumentoCondutaMlModel.document_id == DocumentModel.id,
                            DocumentoCondutaMlModel.recalculo_pedido_em > DocumentoCondutaMlModel.calculado_em,
                            DocumentoCondutaMlModel.recalculo_pedido_em >= datetime.utcnow() - espera,
                        )
                        .exists()
                    )
                    scoped_query = scoped_query.filter(or_(DocumentModel.origem == "medico", ~recalculo_pendente))
                if origem == "medico":
                    scoped_query = scoped_query.filter(DocumentModel.origem == "medico")
                elif origem == "checagem":
                    scoped_query = scoped_query.filter(DocumentModel.origem.is_(None))
                # A decisão do médico fica no banco: Aguardando/Registrado vale depois de recarregar e para os
                # outros médicos (antes a tela só sabia da decisão tomada nela mesma).
                com_decisao = (
                    session.query(CondutaDecisaoModel.id)
                    .filter(CondutaDecisaoModel.document_id == DocumentModel.id)
                    .exists()
                )
                if situacao_conduta == "registrado":
                    scoped_query = scoped_query.filter(com_decisao)
                elif situacao_conduta == "aguardando":
                    scoped_query = scoped_query.filter(~com_decisao)

            if status_filter == "approved":
                scoped_query = scoped_query.filter(DocumentModel.validation_status == "validated")
            elif status_filter == "rejected":
                scoped_query = scoped_query.filter(DocumentModel.validation_status == "rejected")
            elif status_filter == "pending_review":
                scoped_query = scoped_query.filter(
                    or_(
                        DocumentModel.validation_status == "pending",
                        DocumentModel.validation_status.is_(None),
                    )
                )

            # Contagens para dashboard/status cards no frontend
            summary_query = session.query(
                func.count().label("total"),
                func.sum(
                    case((DocumentModel.validation_status == "validated", 1), else_=0)
                ).label("approved"),
                func.sum(
                    case((DocumentModel.validation_status == "rejected", 1), else_=0)
                ).label("rejected"),
                func.sum(
                    case(
                        (
                            or_(
                                DocumentModel.validation_status == "pending",
                                DocumentModel.validation_status.is_(None),
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ).label("pending_review"),
            )

            if role in GLOBAL_READ_ROLES:
                scoped_summary_query = summary_query
            else:
                if not clinic_id:
                    raise ValueError("Usuário SENDER deve estar associado a uma clínica")
                scoped_summary_query = summary_query.filter(DocumentModel.clinic_id == clinic_id)
                if user_id:
                    scoped_summary_query = scoped_summary_query.filter(DocumentModel.uploaded_by_user_id == user_id)

            if filter_clinic_id:
                scoped_summary_query = scoped_summary_query.filter(DocumentModel.clinic_id == filter_clinic_id)

            if normalized_search:
                scoped_summary_query = scoped_summary_query.filter(
                    _filtro_busca_documento(normalized_search)
                )

            if filtros_envio:
                scoped_summary_query = scoped_summary_query.filter(*filtros_envio)

            if filtros_previsao:
                scoped_summary_query = scoped_summary_query.filter(*filtros_previsao)

            if filtros_aprovacao:
                scoped_summary_query = scoped_summary_query.filter(*filtros_aprovacao)

            summary_row = scoped_summary_query.one()
            summary_map = summary_row._mapping if hasattr(summary_row, "_mapping") else {}

            total_items = scoped_query.count()
            total_pages = max(1, (total_items + page_size - 1) // page_size) if page_size > 0 else 1
            safe_page = max(1, min(page, total_pages))

            sort_columns = {
                "uploaded_at": DocumentModel.uploaded_at,
                "updated_at": DocumentModel.updated_at,
                "filename": DocumentModel.filename,
                "cpf": DocumentModel.cpf,
                "status": DocumentModel.validation_status,
                "previsao": DocumentModel.data_previsao_liberacao,
                # Sem revisor (enviado pelo médico), vale o envio: senão o nulo ficaria sempre no topo do desc.
                "reviewed_at": chegada_ao_medico,
            }
            sort_column = sort_columns.get(sort_by, DocumentModel.uploaded_at)
            ordem = sort_column.asc() if sort_dir.lower() == "asc" else sort_column.desc()
            if sort_by == "previsao":
                # Centenas de documentos dividem o mesmo dia de previsão: sem
                # desempate, a paginação por OFFSET repete ou pula linhas entre
                # uma página e outra. Sem previsão vai para o fim nos dois sentidos.
                scoped_query = scoped_query.order_by(
                    ordem.nulls_last(), DocumentModel.uploaded_at.desc(), DocumentModel.id
                )
            elif sort_by == "reviewed_at":
                # Desempate estável pelo mesmo motivo: aprovações em lote têm o
                # mesmo segundo.
                scoped_query = scoped_query.order_by(ordem.nulls_last(), DocumentModel.id)
            else:
                scoped_query = scoped_query.order_by(ordem)

            if page_size > 0:
                scoped_query = scoped_query.offset((safe_page - 1) * page_size).limit(page_size)

            models = scoped_query.all()
            clinic_ids = sorted({m.clinic_id for m in models if m.clinic_id})
            clinic_names = {}
            if clinic_ids:
                clinic_names = dict(
                    session.query(ClinicModel.id, ClinicModel.name)
                    .filter(ClinicModel.id.in_(clinic_ids))
                    .all()
                )
            decisoes = (
                self._decisoes_por_documento(session, [m.id for m in models]) if queue == "medico" else {}
            )
            # Na Checagem, a conduta que o ML sugeriu logo após o envio (etiqueta "Liberado pelo ML").
            condutas_ml = {}
            if queue == "checagem" and models:
                condutas_ml = {
                    d: (situacao, acao)
                    for d, situacao, acao in session.query(
                        DocumentoCondutaMlModel.document_id,
                        DocumentoCondutaMlModel.situacao_aso,
                        DocumentoCondutaMlModel.acao_obrigatoria,
                    ).filter(DocumentoCondutaMlModel.document_id.in_([m.id for m in models]))
                }
            items = []
            for model in models:
                document = self._model_to_document(
                    model,
                    include_ocr_markdown=False,
                    use_compact_payload=use_compact_payload,
                )
                document.clinic_name = clinic_names.get(model.clinic_id)
                document.conduta_decisao = decisoes.get(model.id)
                if model.id in condutas_ml:
                    situacao, acao = condutas_ml[model.id]
                    document.conduta_ml = situacao
                    document.liberado_pelo_ml = situacao == "LIBERADO" and not acao
                items.append(document)

            return {
                "items": items,
                "page": safe_page,
                "page_size": page_size,
                "total_items": total_items,
                "total_pages": total_pages,
                "has_next": safe_page < total_pages,
                "summary_counts": {
                    "approved": int(summary_map.get("approved", 0) or 0),
                    "rejected": int(summary_map.get("rejected", 0) or 0),
                    "pending_review": int(summary_map.get("pending_review", 0) or 0),
                    "total": int(summary_map.get("total", 0) or 0),
                },
            }
        finally:
            session.close()

    def list_revisoes_paged(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        cpf: Optional[str] = None,
        revisor: Optional[str] = None,
        status: Optional[str] = None,
        texto: Optional[str] = None,
        so_com_justificativa: bool = False,
    ) -> dict:
        """
        Página da tela de Revisões (`/admin/validacoes`), do envio mais recente
        para o mais antigo.

        A tela baixava `GET /v1/documents` inteiro (12 mil documentos, ~69 MB) e
        filtrava no navegador — e, como aquela consulta não tem ORDER BY, a lista
        saía na ordem física das linhas, que terminava num documento de 24/09.
        Aqui os filtros são os mesmos da tela, só que no banco:

          * `texto` procura no nome do arquivo, nas justificativas e na mensagem
            da IA. A mensagem mora no payload compacto; o regex isola o valor de
            `analysis` para a busca não casar com nome de chave do JSON (~1s
            sobre a tabela inteira, aceitável numa tela só de ADMIN);
          * `so_com_justificativa` ignora o que está em JUSTIFICATIVAS_VAZIAS.
            As justificativas vêm das colunas: conferido que nenhum documento
            tem a do payload sem a da coluna.
        """
        session = self._get_session()
        try:
            query = session.query(DocumentModel).options(
                defer(DocumentModel.ocr_markdown), defer(DocumentModel.result_payload)
            )

            digitos = re.sub(r"\D", "", cpf or "")
            if digitos:
                query = query.filter(DocumentModel.cpf.like(f"%{digitos}%"))
            if revisor and revisor.strip():
                query = query.filter(DocumentModel.reviewed_by.ilike(f"%{revisor.strip()}%"))
            if status == "pending":
                query = query.filter(
                    or_(DocumentModel.validation_status == "pending", DocumentModel.validation_status.is_(None))
                )
            elif status:
                query = query.filter(DocumentModel.validation_status == status)
            if texto and texto.strip():
                like = f"%{texto.strip()}%"
                analise = func.substring(
                    DocumentModel.result_payload_compact, r'"analysis":\s*"((?:[^"\\]|\\.)*)"'
                )
                query = query.filter(
                    or_(
                        DocumentModel.filename.ilike(like),
                        DocumentModel.approval_reason.ilike(like),
                        DocumentModel.rejection_reason.ilike(like),
                        analise.ilike(like),
                    )
                )
            if so_com_justificativa:
                def _preenchida(coluna):
                    limpa = func.trim(coluna)
                    return and_(limpa != "", func.lower(limpa).notin_(sorted(JUSTIFICATIVAS_VAZIAS)))

                query = query.filter(
                    or_(_preenchida(DocumentModel.approval_reason), _preenchida(DocumentModel.rejection_reason))
                )

            total_items = query.count()
            total_pages = max(1, (total_items + page_size - 1) // page_size)
            safe_page = max(1, min(page, total_pages))
            models = (
                query.order_by(DocumentModel.uploaded_at.desc(), DocumentModel.id)
                .offset((safe_page - 1) * page_size)
                .limit(page_size)
                .all()
            )

            items = []
            for m in models:
                try:
                    compacto = json.loads(m.result_payload_compact) if m.result_payload_compact else None
                except (TypeError, ValueError):
                    compacto = None
                items.append({
                    "id": m.id,
                    "filename": m.filename,
                    "cpf": m.cpf,
                    "validation_status": m.validation_status,
                    "uploaded_at": m.uploaded_at,
                    "reviewed_by": m.reviewed_by,
                    "reviewed_at": m.reviewed_at,
                    "confidence_score": m.confidence_score,
                    "analysis": analise_do_payload(compacto),
                    "approval_reason": m.approval_reason,
                    "rejection_reason": m.rejection_reason,
                })

            return {
                "items": items,
                "page": safe_page,
                "page_size": page_size,
                "total_items": total_items,
                "total_pages": total_pages,
                "has_next": safe_page < total_pages,
            }
        finally:
            session.close()

    def buscar_liberado_anterior(
        self,
        *,
        content_hash: Optional[str],
        pedido_exame_id: Optional[int],
        cpf: Optional[str],
        cnpj_empresa: Optional[str],
        clinic_id: Optional[str],
        desde: datetime,
        antes_de: Optional[datetime] = None,
        incluir_em_revisao: bool = False,
    ) -> Optional[dict]:
        """
        Documento já liberado — ou, com `incluir_em_revisao`, ainda em revisão —
        de que o novo envio é reenvio, ou None.

        Três critérios, nesta ordem (ver app/services/reenvio_service.py):
          1. mesmo arquivo (`content_hash`), da mesma clínica;
          2. mesmo pedido do BRNET, da mesma clínica;
          3. sem pedido: mesmo CPF e mesma empresa (CNPJ lido do ASO), da mesma
             clínica, a partir de `desde`. Com pedido, o critério 3 não vale: o
             BRNET achou um pedido em aberto, e é outro atendimento.
        "Mesma clínica" é o mesmo cadastro ou o mesmo credenciado do BRNET — há
        credenciado cadastrado duas vezes. Outra clínica com o mesmo pedido ou o
        mesmo CPF + empresa é outro credenciado da expedição (laboratório,
        imagem) ou outra unidade, e segue para a Checagem.

        "Liberado" é aprovado PELO REVISOR (`validated` com `reviewed_by`) — é o
        que a clínica vê como "Aprovado". A data é a da revisão.
        "Em revisão" é o que ainda não passou pelo revisor (`reviewed_by` vazio):
        pendente, aprovado ou rejeitado só pela IA, todos na fila da Checagem.
        Os três critérios valem igual; o liberado tem precedência. A data é a
        do envio. Medido na cópia de produção de 23/10/2026: 160 envios
        repetidos chegaram ANTES da revisão do primeiro (contra 63 depois da
        liberação), e em 104 o revisor revisou os dois.

        Devolve também os exames lidos e os faltantes de TODOS os documentos que
        casaram — uma expedição pode ter vários prontuários, e o serviço usa
        isso para separar complemento de reenvio.
        `antes_de` só serve para reconstruir o histórico (cada envio enxerga o
        que estava liberado, ou em revisão, até ele); no envio de verdade tudo é
        anterior.
        """
        session = self._get_session()
        try:
            colunas = (
                DocumentModel.id,
                DocumentModel.reviewed_at,
                DocumentModel.uploaded_at,
                DocumentModel.exams_ocr,
                DocumentModel.result_payload_compact,
                DocumentModel.validation_status,
                # O texto vai para a comparação página a página do serviço
                # (`reenvio_service._motivo_de_conteudo`): são poucas linhas.
                DocumentModel.ocr_markdown,
            )
            liberados = (
                session.query(*colunas)
                .filter(
                    DocumentModel.validation_status == "validated",
                    DocumentModel.reviewed_by.isnot(None),
                    DocumentModel.reviewed_at.isnot(None),
                )
                .order_by(DocumentModel.reviewed_at.desc())
            )
            if antes_de:
                liberados = liberados.filter(DocumentModel.reviewed_at < antes_de)
            em_revisao = (
                session.query(*colunas)
                .filter(DocumentModel.validation_status.in_(("pending", "validated", "rejected")))
                .order_by(DocumentModel.uploaded_at.desc())
            )
            if antes_de:
                em_revisao = em_revisao.filter(
                    DocumentModel.uploaded_at < antes_de,
                    or_(DocumentModel.reviewed_at.is_(None), DocumentModel.reviewed_at >= antes_de),
                )
            else:
                em_revisao = em_revisao.filter(DocumentModel.reviewed_by.is_(None))

            def compacto(linha) -> dict:
                try:
                    dados = json.loads(linha.result_payload_compact or "{}")
                except (TypeError, ValueError):
                    return {}
                return dados if isinstance(dados, dict) else {}

            def utc(momento: Optional[datetime]) -> Optional[str]:
                # Gravado em UTC sem fuso: o fuso vai explícito para o navegador
                # não ler como hora local e trocar o dia perto da meia-noite.
                return momento.replace(tzinfo=timezone.utc).isoformat() if momento else None

            def achado(linhas: list, criterio: str, situacao: str) -> dict:
                exames, faltantes = [], []
                # O que falta em TODOS os documentos anteriores: o faltante que outro
                # documento da mesma expedição trouxe não falta mais (ver
                # `reenvio_service._motivo_de_complemento`).
                ainda_faltam: Optional[set[str]] = None
                for linha in linhas:
                    exames.extend(linha.exams_ocr or [])
                    validacao = compacto(linha).get("validation_result")
                    deste = (validacao.get("exames_faltantes") or []) if isinstance(validacao, dict) else []
                    faltantes.extend(deste)
                    ainda_faltam = set(deste) if ainda_faltam is None else ainda_faltam & set(deste)
                return {
                    "ainda_faltam": sorted(ainda_faltam or []),
                    # Algum anterior aprovado pela IA: sem isso, um envio novo que a
                    # IA aprovaria é a correção do que ela rejeitou.
                    "algum_aprovado_pela_ia": any(linha.validation_status == "validated" for linha in linhas),
                    "textos": [linha.ocr_markdown or "" for linha in linhas],
                    "documento_id": linhas[0].id,
                    "liberado_em": utc(linhas[0].reviewed_at) if situacao == "liberado" else None,
                    "enviado_em": utc(linhas[0].uploaded_at),
                    "criterio": criterio,
                    "situacao": situacao,
                    "exames": exames,
                    "faltantes": faltantes,
                }

            def casar(consulta, situacao: str) -> Optional[dict]:
                # Os três critérios valem só na mesma clínica (ou no mesmo
                # credenciado). O mesmo arquivo vindo de outra clínica já virou
                # "Já em revisão" por um envio de gestor da BR MED, gravado na
                # clínica errada (06/11/2026): segue para a Checagem.
                clinicas = self._clinicas_equivalentes(session, clinic_id)
                if not clinicas:
                    return None
                da_clinica = consulta.filter(DocumentModel.clinic_id.in_(clinicas))
                if content_hash:
                    linha = da_clinica.filter(DocumentModel.content_hash == content_hash).first()
                    if linha:
                        return achado([linha], "arquivo", situacao)
                if pedido_exame_id:
                    linhas = da_clinica.filter(DocumentModel.pedido_exame_id == pedido_exame_id).all()
                    return achado(linhas, "pedido", situacao) if linhas else None
                if cpf and cnpj_empresa:
                    linhas = [
                        linha
                        for linha in da_clinica.filter(DocumentModel.cpf == cpf, DocumentModel.uploaded_at >= desde)
                        if re.sub(r"\D", "", str(compacto(linha).get("cnpj_processado") or "")) == cnpj_empresa
                    ]
                    if linhas:
                        return achado(linhas, "cpf_empresa", situacao)
                return None

            encontrado = casar(liberados, "liberado")
            if encontrado is None and incluir_em_revisao:
                encontrado = casar(em_revisao, "em_revisao")
            return encontrado
        finally:
            session.close()

    @staticmethod
    def _clinicas_equivalentes(session: Session, clinic_id: Optional[str]) -> list[str]:
        """A clínica e os outros cadastros do mesmo credenciado do BRNET."""
        if not clinic_id:
            return []
        # `clinics.brnet_id` vem da migration 014 (STC-792); sem ela, a clínica
        # vale só pelo próprio cadastro.
        coluna_brnet = getattr(ClinicModel, "brnet_id", None)
        if coluna_brnet is None:
            return [clinic_id]
        brnet_id = session.query(coluna_brnet).filter(ClinicModel.id == clinic_id).scalar()
        if not brnet_id:
            return [clinic_id]
        mesmas = [linha.id for linha in session.query(ClinicModel.id).filter(coluna_brnet == brnet_id)]
        return sorted({clinic_id, *mesmas})

    def desfazer_reenvio(self, document_id: str, *, por: str) -> Optional[Document]:
        """
        Devolve à Checagem um documento marcado como reenvio que era complemento.

        O status volta ao que a IA tinha decidido (guardado em
        `reenvio.status_ia` na hora da marcação), e o aviso sai do resultado
        para `reenvio_desfeito`, com quem desfez e quando. None se o documento
        não existe ou não está marcado como reenvio.
        """
        session = self._get_session()
        try:
            doc_model = session.query(DocumentModel).filter(DocumentModel.id == document_id).first()
            if not doc_model or doc_model.validation_status != "reenvio":
                return None
            try:
                payload = json.loads(doc_model.result_payload or "{}")
            except (TypeError, ValueError):
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            reenvio = payload.pop("reenvio", None) or {}
            status_ia = reenvio.get("status_ia")
            if status_ia not in ("validated", "pending", "rejected"):
                status_ia = "pending"
            payload["reenvio_desfeito"] = {
                **reenvio,
                "por": por,
                "em": datetime.utcnow().replace(tzinfo=timezone.utc).isoformat(),
            }

            doc_model.validation_status = status_ia
            doc_model.rejection_reason = reenvio.get("motivo_ia") if status_ia == "rejected" else None
            doc_model.reenvio_de = None
            doc_model.result_payload = json.dumps(payload, ensure_ascii=False)
            compact_payload = self._compact_payload_for_storage(payload)
            doc_model.result_payload_compact = json.dumps(compact_payload, ensure_ascii=False)
            doc_model.updated_at = datetime.utcnow()
            session.commit()
            session.refresh(doc_model)
            return self._model_to_document(doc_model)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def devolver_reenvios_em_revisao(self, document_id: str, *, por: str) -> list[str]:
        """
        Devolve à Checagem os envios repetidos que esperavam a revisão deste
        documento (reenvio "em_revisao" dele), quando o revisor o rejeita: o
        repetido pode ser a versão corrigida, e ficaria parado atrás de uma
        rejeição. Cada um volta como no "É um complemento" (`desfazer_reenvio`).
        Devolve os ids devolvidos.
        """
        session = self._get_session()
        try:
            ids = [
                linha.id
                for linha in session.query(DocumentModel.id, DocumentModel.result_payload_compact).filter(
                    DocumentModel.reenvio_de == document_id,
                    DocumentModel.validation_status == "reenvio",
                )
                if re.search(r'"situacao":\s*"em_revisao"', linha.result_payload_compact or "")
            ]
        finally:
            session.close()
        return [doc_id for doc_id in ids if self.desfazer_reenvio(doc_id, por=por)]

    def envios_por_hash(self, hashes: list[str], clinic_id: Optional[str] = None) -> dict[str, dict]:
        """
        Para cada hash de PDF, o envio mais recente com esse mesmo arquivo:
        quando foi, a situação ("liberado", "rejeitado", "em_revisao" ou
        "reenvio"), o nome do arquivo e, no rejeitado, o motivo que o revisor
        escreveu — a clínica já o vê no Histórico. É o aviso da tela de envio,
        antes de mandar: "Foi identificado o envio deste prontuário em DD/MM".

        Com `clinic_id` (a clínica que está enviando), só os envios dela e do
        mesmo credenciado do BRNET — a clínica não fica sabendo do envio de
        outra. Sem, todos.
        """
        hashes = [h for h in dict.fromkeys(hashes) if h]
        if not hashes:
            return {}
        session = self._get_session()
        try:
            consulta = session.query(
                DocumentModel.id,
                DocumentModel.content_hash,
                DocumentModel.uploaded_at,
                DocumentModel.validation_status,
                DocumentModel.reviewed_by,
                DocumentModel.filename,
                DocumentModel.rejection_reason,
            ).filter(DocumentModel.content_hash.in_(hashes), DocumentModel.archived_at.is_(None))
            if clinic_id is not None:
                clinicas = self._clinicas_equivalentes(session, clinic_id)
                if not clinicas:
                    return {}
                consulta = consulta.filter(DocumentModel.clinic_id.in_(clinicas))
            achados: dict[str, dict] = {}
            for linha in consulta.order_by(DocumentModel.uploaded_at.desc()):
                if linha.content_hash in achados:
                    continue
                if linha.validation_status == "reenvio":
                    situacao = "reenvio"
                elif not linha.reviewed_by:
                    situacao = "em_revisao"
                else:
                    situacao = "liberado" if linha.validation_status == "validated" else "rejeitado"
                achados[linha.content_hash] = {
                    "documento_id": linha.id,
                    "enviado_em": linha.uploaded_at.replace(tzinfo=timezone.utc).isoformat() if linha.uploaded_at else None,
                    "situacao": situacao,
                    "filename": linha.filename,
                    "motivo": (linha.rejection_reason or None) if situacao == "rejeitado" else None,
                }
            return achados
        finally:
            session.close()

    def reenvios_por_clinica(self, desde: datetime) -> list[dict]:
        """
        Clínicas com reenvio desde `desde`, da que mais reenvia para a que menos:
        quantos envios no período, quantos foram reenvio (de liberado ou de
        prontuário ainda em revisão), quantos a clínica ou o revisor devolveram
        como complemento, e a data do último reenvio. Para a operação orientar
        a clínica a não reenviar.

        Reenvio é o documento com `reenvio_de`: desde nov/2026 ele vai para a
        Checagem com o status da IA, e o status "reenvio" ficou só nos antigos
        (que também têm `reenvio_de`). O complemento desfeito perde o
        `reenvio_de` e conta à parte.
        """
        consulta = text(
            """
            SELECT d.clinic_id, c.name,
                   count(*) AS envios,
                   count(*) FILTER (WHERE d.reenvio_de IS NOT NULL) AS reenvios,
                   count(*) FILTER (WHERE d.reenvio_de IS NOT NULL
                                    AND d.result_payload_compact ~ '"situacao":\\s*"em_revisao"') AS em_revisao,
                   count(*) FILTER (WHERE d.result_payload_compact LIKE '%"reenvio_desfeito"%') AS complementos,
                   max(d.uploaded_at) FILTER (WHERE d.reenvio_de IS NOT NULL) AS ultimo
            FROM documents d
            LEFT JOIN clinics c ON c.id = d.clinic_id
            WHERE d.uploaded_at >= :desde AND d.archived_at IS NULL
            GROUP BY d.clinic_id, c.name
            HAVING count(*) FILTER (WHERE d.reenvio_de IS NOT NULL
                                    OR d.result_payload_compact LIKE '%"reenvio_desfeito"%') > 0
            ORDER BY reenvios DESC, envios DESC
            """
        )
        with self.engine.connect() as conexao:
            linhas = conexao.execute(consulta, {"desde": desde}).fetchall()
        return [
            {
                "clinic_id": linha.clinic_id,
                "clinica": linha.name,
                "envios": linha.envios,
                "reenvios": linha.reenvios,
                "em_revisao": linha.em_revisao,
                "complementos": linha.complementos,
                "ultimo": linha.ultimo.replace(tzinfo=timezone.utc).isoformat() if linha.ultimo else None,
            }
            for linha in linhas
        ]

    def envios_relacionados(self, document_id: str, limite: int = 20) -> list[dict]:
        """
        Os outros envios do mesmo colaborador, para o histórico do documento: o
        original de que ele é reenvio, os reenvios dele, os devolvidos como
        complemento e os outros envios do mesmo pedido do BRNET ou do mesmo CPF
        na mesma clínica (ou credenciado). Do mais novo para o mais antigo; o
        próprio documento entra marcado como "este". Vazio se ele não existe.
        """
        session = self._get_session()
        try:
            doc = session.query(DocumentModel).filter(DocumentModel.id == document_id).first()
            if not doc:
                return []
            clinicas = self._clinicas_equivalentes(session, doc.clinic_id)
            # O original: o `reenvio_de`, ou, se o reenvio já voltou para a
            # revisão (o que apaga a coluna), o que o payload guardou dele.
            original = doc.reenvio_de
            if not original:
                try:
                    desfeito = json.loads(doc.result_payload_compact or "{}").get("reenvio_desfeito")
                except (TypeError, ValueError, AttributeError):
                    desfeito = None
                original = desfeito.get("documento_id") if isinstance(desfeito, dict) else None
            ligados = {doc.id}
            if original:
                ligados.add(original)
            condicoes = [DocumentModel.id.in_(ligados), DocumentModel.reenvio_de.in_(ligados)]
            cpf = re.sub(r"\D", "", doc.cpf or "")
            # Devolvido como complemento: perdeu o `reenvio_de`, mas o payload
            # guarda de quem era reenvio (`reenvio_desfeito.documento_id`). O LIKE
            # no payload só entre os envios do mesmo CPF (ou, sem CPF, da mesma
            # clínica): solto, ele varria o payload de todos os documentos, 1,3 s
            # por abertura do histórico na cópia de 14/12 (STC-1368). Os 10
            # complementos da produção têm o CPF do original.
            complemento = or_(*(DocumentModel.result_payload_compact.like(f'%"reenvio_desfeito"%"{alvo}"%')
                                for alvo in ligados))
            if len(cpf) == 11:
                condicoes.append(and_(DocumentModel.cpf == cpf, complemento))
            elif clinicas:
                condicoes.append(and_(DocumentModel.clinic_id.in_(clinicas), complemento))
            if clinicas and doc.pedido_exame_id:
                condicoes.append(and_(DocumentModel.clinic_id.in_(clinicas), DocumentModel.pedido_exame_id == doc.pedido_exame_id))
            if clinicas and len(cpf) == 11:
                condicoes.append(and_(DocumentModel.clinic_id.in_(clinicas), DocumentModel.cpf == cpf))
            linhas = (
                session.query(
                    DocumentModel.id,
                    DocumentModel.filename,
                    DocumentModel.uploaded_at,
                    DocumentModel.validation_status,
                    DocumentModel.reviewed_by,
                    DocumentModel.reviewed_at,
                    DocumentModel.reenvio_de,
                    DocumentModel.clinic_id,
                    DocumentModel.result_payload_compact,
                )
                .filter(or_(*condicoes), DocumentModel.archived_at.is_(None))
                .order_by(DocumentModel.uploaded_at.desc())
                .limit(limite)
                .all()
            )

            def papel(linha) -> str:
                if linha.id == doc.id:
                    return "este"
                if linha.id == original:
                    return "original"
                # Desde nov/2026 o reenvio fica com o status da IA e só o
                # `reenvio_de` o marca; o status "reenvio" é dos antigos.
                if linha.validation_status == "reenvio" or linha.reenvio_de:
                    return "reenvio"
                if '"reenvio_desfeito"' in (linha.result_payload_compact or ""):
                    return "complemento"
                return "outro_envio"

            return [
                {
                    "documento_id": linha.id,
                    "filename": linha.filename,
                    "enviado_em": linha.uploaded_at.replace(tzinfo=timezone.utc).isoformat() if linha.uploaded_at else None,
                    "validation_status": linha.validation_status,
                    "revisado": bool(linha.reviewed_by),
                    "revisado_em": linha.reviewed_at.replace(tzinfo=timezone.utc).isoformat() if linha.reviewed_at else None,
                    # E-mail do revisor. A rota o tira da resposta da clínica.
                    "revisado_por": linha.reviewed_by,
                    "clinic_id": linha.clinic_id,
                    "papel": papel(linha),
                }
                for linha in linhas
            ]
        finally:
            session.close()

    def create_document(
        self,
        clinic_id: str,
        uploaded_by_user_id: str,
        filename: str,
        file_path: Optional[str] = None,
        content_hash: Optional[str] = None,
        uploaded_by_user_email: Optional[str] = None,
        cpf: Optional[str] = None,
        exams_found: Optional[List[str]] = None,
        exams_ocr: Optional[List[str]] = None,
        exams_brnet: Optional[List[str]] = None,
        validation_status: str = "pending",
        ocr_markdown: Optional[str] = None,
        run_id: Optional[str] = None,
        result_payload: Optional[dict] = None,
        reviewed_by: Optional[str] = None,
        reviewed_at: Optional[datetime] = None,
        approval_reason: Optional[str] = None,
        rejection_reason: Optional[str] = None,
        confidence_score: Optional[float] = None,
        quality_score: Optional[float] = None,
        mandatory_coverage: Optional[float] = None,
        reenvio_de: Optional[str] = None,
        origem: Optional[str] = None,
    ) -> Document:
        """Cria um novo documento. `origem='medico'`: enviado pelo médico, sem clínica (migration 026)."""
        session = self._get_session()
        try:
            import uuid
            import json
            compact_payload = self._compact_payload_for_storage(result_payload)
            payload_json = json.dumps(result_payload, ensure_ascii=False) if result_payload is not None else None
            compact_payload_json = json.dumps(compact_payload, ensure_ascii=False) if compact_payload is not None else None
            payload_reviewed_by = None
            payload_reviewed_at = None
            if isinstance(result_payload, dict):
                payload_reviewed_by = result_payload.get("reviewed_by") or result_payload.get("reviewedBy")
                payload_reviewed_at = result_payload.get("reviewed_at") or result_payload.get("reviewedAt")
            if not reviewed_by and payload_reviewed_by:
                reviewed_by = str(payload_reviewed_by)
            if reviewed_at is None and payload_reviewed_at:
                try:
                    reviewed_at = datetime.fromisoformat(str(payload_reviewed_at).replace("Z", "+00:00"))
                except Exception:
                    reviewed_at = None
            document_model = DocumentModel(
                id=str(uuid.uuid4()),
                clinic_id=clinic_id,
                uploaded_by_user_id=uploaded_by_user_id,
                uploaded_by_user_email=uploaded_by_user_email,
                content_hash=content_hash,
                filename=filename,
                file_path=file_path,
                cpf=cpf,
                patient_name=self._extract_patient_name(result_payload) or "",
                data_previsao_liberacao=previsao_liberacao_do_payload(result_payload),
                pedido_exame_id=pedido_exame_id_do_payload(result_payload),
                reenvio_de=reenvio_de,
                origem=origem,
                uploaded_at=datetime.utcnow(),
                exams_found=exams_found,
                exams_ocr=exams_ocr,
                exams_brnet=exams_brnet,
                validation_status=validation_status,
                ocr_markdown=ocr_markdown,
                run_id=run_id,
                result_payload=payload_json,
                result_payload_compact=compact_payload_json,
                reviewed_by=reviewed_by,
                reviewed_at=reviewed_at,
                approval_reason=approval_reason,
                rejection_reason=rejection_reason,
                confidence_score=confidence_score,
                quality_score=quality_score,
                mandatory_coverage=mandatory_coverage,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )

            session.add(document_model)
            session.commit()
            session.refresh(document_model)

            return self._model_to_document(document_model)
        finally:
            session.close()

    def update_document(
        self,
        document_id: str,
        validation_status: Optional[str] = None,
        exams_found: Optional[List[str]] = None,
        exams_ocr: Optional[List[str]] = None,
        exams_brnet: Optional[List[str]] = None,
        ocr_markdown: Optional[str] = None,
        run_id: Optional[str] = None,
        result_payload: Optional[dict] = None,
        reviewed_by: Optional[str] = None,
        reviewed_at: Optional[datetime] = None,
        approval_reason: Optional[str] = None,
        rejection_reason: Optional[str] = None,
        confidence_score: Optional[float] = None,
        quality_score: Optional[float] = None,
        mandatory_coverage: Optional[float] = None,
        file_path: Optional[str] = None,
        content_hash: Optional[str] = None,
        uploaded_by_user_email: Optional[str] = None,
        review_timing: Optional[dict] = None,
        rejection_codes: Optional[List[dict]] = None,
        encaminhar_medico: Optional[bool] = None,
        observacao_encaminhamento: Optional[str] = None
    ) -> Document:
        """Atualiza documento.

        `review_timing` são os incrementos já sanitizados de
        `app/services/review_timing.py` — nunca o payload cru do cliente.
        """
        session = self._get_session()
        try:
            doc_model = session.query(DocumentModel).filter(DocumentModel.id == document_id).first()
            if not doc_model:
                raise ValueError(f"Document {document_id} not found")

            # Atualiza campos
            if validation_status is not None:
                doc_model.validation_status = validation_status
            if exams_found is not None:
                doc_model.exams_found = exams_found
            if exams_ocr is not None:
                doc_model.exams_ocr = exams_ocr
            if exams_brnet is not None:
                doc_model.exams_brnet = exams_brnet
            if ocr_markdown is not None:
                doc_model.ocr_markdown = ocr_markdown
            if run_id is not None:
                doc_model.run_id = run_id
            if file_path is not None:
                doc_model.file_path = file_path
            if content_hash is not None:
                doc_model.content_hash = content_hash
            if uploaded_by_user_email is not None:
                doc_model.uploaded_by_user_email = uploaded_by_user_email
            if result_payload is not None:
                import json
                doc_model.result_payload = json.dumps(result_payload, ensure_ascii=False)
                compact_payload = self._compact_payload_for_storage(result_payload)
                doc_model.result_payload_compact = json.dumps(compact_payload, ensure_ascii=False) if compact_payload is not None else None
                extracted_name = self._extract_patient_name(result_payload)
                if extracted_name:
                    doc_model.patient_name = extracted_name
                # Reprocessar pode trazer outro pedido do BRNET: a previsão
                # acompanha o payload novo, inclusive quando ele não tem uma.
                doc_model.data_previsao_liberacao = previsao_liberacao_do_payload(result_payload)
                doc_model.pedido_exame_id = pedido_exame_id_do_payload(result_payload)
                if reviewed_by is None and isinstance(result_payload, dict):
                    payload_reviewed_by = result_payload.get("reviewed_by") or result_payload.get("reviewedBy")
                    if payload_reviewed_by:
                        reviewed_by = str(payload_reviewed_by)
                if reviewed_at is None and isinstance(result_payload, dict):
                    payload_reviewed_at = result_payload.get("reviewed_at") or result_payload.get("reviewedAt")
                    if payload_reviewed_at:
                        try:
                            reviewed_at = datetime.fromisoformat(str(payload_reviewed_at).replace("Z", "+00:00"))
                        except Exception:
                            reviewed_at = None
            if reviewed_by is not None:
                doc_model.reviewed_by = reviewed_by
            if reviewed_at is not None:
                doc_model.reviewed_at = reviewed_at
            if approval_reason is not None:
                doc_model.approval_reason = approval_reason
            if encaminhar_medico is not None:
                doc_model.encaminhar_medico = encaminhar_medico
            if observacao_encaminhamento is not None:
                # "" apaga a observação anterior: a aprovação regrava o que o revisor deixou no campo.
                doc_model.observacao_encaminhamento = observacao_encaminhamento or None
            if rejection_reason is not None:
                doc_model.rejection_reason = rejection_reason
            if rejection_codes is not None:
                doc_model.rejection_codes = rejection_codes
            if confidence_score is not None:
                doc_model.confidence_score = confidence_score
            if quality_score is not None:
                doc_model.quality_score = quality_score
            if mandatory_coverage is not None:
                doc_model.mandatory_coverage = mandatory_coverage

            if review_timing is not None:
                # Acumula em vez de sobrescrever: reabrir o documento (ou revisar
                # de novo depois) é trabalho adicional e precisa somar. Só o
                # review_opened_at é imutável — guarda a PRIMEIRA abertura, que é
                # o que fecha o tempo de fila contra o uploaded_at.
                # Os min() existem só para não estourar INTEGER/SMALLINT.
                if review_timing.get("started_at") is not None and doc_model.review_opened_at is None:
                    doc_model.review_opened_at = review_timing["started_at"]
                doc_model.review_active_ms = min(
                    2147483647, (doc_model.review_active_ms or 0) + review_timing["active_ms"]
                )
                doc_model.review_wall_ms = min(
                    2147483647, (doc_model.review_wall_ms or 0) + review_timing["wall_ms"]
                )
                doc_model.review_open_count = min(
                    32767, (doc_model.review_open_count or 0) + review_timing["open_count"]
                )

            doc_model.updated_at = datetime.utcnow()

            session.commit()
            session.refresh(doc_model)

            return self._model_to_document(doc_model)
        finally:
            session.close()

    def get_recent_document_by_hash(
        self,
        uploaded_by_user_id: str,
        content_hash: str,
        since: datetime,
        clinic_id: Optional[str] = None,
    ) -> Optional[Document]:
        session = self._get_session()
        try:
            query = (
                session.query(DocumentModel)
                .filter(DocumentModel.uploaded_by_user_id == uploaded_by_user_id)
                .filter(DocumentModel.content_hash == content_hash)
                .filter(DocumentModel.uploaded_at >= since)
            )
            if clinic_id:
                query = query.filter(DocumentModel.clinic_id == clinic_id)
            model = query.order_by(DocumentModel.uploaded_at.desc()).first()
            return self._model_to_document(model, include_ocr_markdown=False, use_compact_payload=True) if model else None
        finally:
            session.close()

    def get_document_by_hash(
        self,
        uploaded_by_user_id: str,
        content_hash: str,
        clinic_id: Optional[str] = None,
    ) -> Optional[Document]:
        session = self._get_session()
        try:
            query = (
                session.query(DocumentModel)
                .filter(DocumentModel.uploaded_by_user_id == uploaded_by_user_id)
                .filter(DocumentModel.content_hash == content_hash)
            )
            if clinic_id:
                query = query.filter(DocumentModel.clinic_id == clinic_id)
            model = query.order_by(DocumentModel.uploaded_at.desc()).first()
            return self._model_to_document(model, include_ocr_markdown=False, use_compact_payload=True) if model else None
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Feedback da checagem (parecer humano sobre o acerto da IA)
    # ------------------------------------------------------------------

    @staticmethod
    def _model_to_document_feedback(model: DocumentFeedbackModel) -> DocumentFeedback:
        return DocumentFeedback(
            id=model.id,
            document_id=model.document_id,
            status=model.status,
            issue_categories=list(model.issue_categories or []),
            issue_items=list(model.issue_items or []),
            document_issues=list(model.document_issues or []),
            notes=model.notes,
            motivo_externo=model.motivo_externo,
            reviewed_by_email=model.reviewed_by_email,
            reviewed_by_id=model.reviewed_by_id,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    # ------------------------------------------------------------------
    # Posição das linhas do OCR no PDF (ver app/services/layout_ocr.py)
    # ------------------------------------------------------------------

    def save_document_layout(self, document_id: str, layout: dict) -> None:
        """Grava o layout do documento. Reprocessar substitui o anterior."""
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        stmt = pg_insert(DocumentoLayoutModel).values(
            document_id=document_id, layout=layout, criado_em=datetime.utcnow()
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[DocumentoLayoutModel.document_id],
            set_={"layout": stmt.excluded.layout, "criado_em": stmt.excluded.criado_em},
        )
        session = self._get_session()
        try:
            session.execute(stmt)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_document_layout(self, document_id: str) -> Optional[dict]:
        """O layout do documento, ou None quando ele não tem (lido antes da
        migração 018 ou pelo OCR local)."""
        session = self._get_session()
        try:
            model = session.get(DocumentoLayoutModel, document_id)
            return model.layout if model else None
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Trilha da conduta sugerida: ml-exams, exibição e decisão (app/services/conduta)
    # ------------------------------------------------------------------

    def _inserir(self, modelo, **valores) -> int:
        """Insere uma linha e devolve o id (tabelas da trilha da conduta: só recebem linhas novas)."""
        session = self._get_session()
        try:
            linha = modelo(**valores)
            session.add(linha)
            session.commit()
            return linha.id
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def registrar_conduta_sugestao(
        self, document_id: str, features_hash: str, versao_features: str, versao_modelo: Optional[str],
        features: dict, resposta: Optional[dict], status_http: Optional[int], erro: Optional[str],
        duracao_ms: Optional[int], request_id: Optional[str], particularidades: Optional[list] = None,
        particularidades_versao: Optional[str] = None, empresa_id: Optional[str] = None,
        empresa_fonte: Optional[str] = None, campos_regulados: Optional[list] = None,
        regras_manuais: Optional[list] = None,
    ) -> int:
        """Uma chamada ao ml-exams: resposta inteira (sucesso) ou só o erro (falha), com as particularidades e os
        campos regulados e as regras manuais mandados (contrato v6) e a empresa de que o documento foi tomado."""
        return self._inserir(
            CondutaSugestaoModel, document_id=document_id, features_hash=features_hash,
            versao_features=versao_features, versao_modelo=versao_modelo, features=features, resposta=resposta,
            status_http=status_http, erro=erro, duracao_ms=duracao_ms, request_id=request_id,
            particularidades=particularidades, particularidades_versao=particularidades_versao,
            empresa_id=empresa_id, empresa_fonte=empresa_fonte, campos_regulados=campos_regulados,
            regras_manuais=regras_manuais, criado_em=datetime.utcnow(),
        )

    def ultima_conduta_sugestao(self, document_id: str, features_hash: str) -> Optional[dict]:
        """A última resposta bem-sucedida do ml-exams para essas features do documento, ou None."""
        session = self._get_session()
        try:
            m = (
                session.query(CondutaSugestaoModel)
                .filter(CondutaSugestaoModel.document_id == document_id,
                        CondutaSugestaoModel.features_hash == features_hash,
                        _COM_RESPOSTA)
                .order_by(CondutaSugestaoModel.criado_em.desc())
                .first()
            )
            if not m:
                return None
            return {"id": m.id, "features_hash": m.features_hash, "versao_modelo": m.versao_modelo,
                    "resposta": m.resposta, "criado_em": m.criado_em, **_particularidades_da_linha(m)}
        finally:
            session.close()

    def registrar_conduta_calculo(
        self, document_id: str, entrada_hash: str, sugestao_id: int, ficha_fonte: Optional[str],
    ) -> None:
        """Aponta a entrada para a sugestão que a respondeu; calculada duas vezes, vale a última."""
        session = self._get_session()
        try:
            session.merge(CondutaCalculoModel(
                document_id=document_id, entrada_hash=entrada_hash, sugestao_id=sugestao_id,
                ficha_fonte=ficha_fonte, criado_em=datetime.utcnow(),
            ))
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def registrar_alteracoes_documento(self, document_id: str, alteracoes: list[str], versao: str) -> None:
        """Alterações do documento aprovado (tela do médico); calculado de novo, vale o último."""
        session = self._get_session()
        try:
            session.merge(DocumentoAlteracaoModel(
                document_id=document_id, alteracoes=list(alteracoes), versao=versao, calculado_em=datetime.utcnow(),
            ))
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def registrar_conduta_ml(self, document_id: str, situacao_aso: Optional[str], motivo_sem_sugestao: Optional[str],
                             acao_obrigatoria: Optional[str], sugestao_id: Optional[int]) -> None:
        """A conduta sugerida que vale para o documento (documento_conduta_ml); calculada de novo, vale a última. Não
        mexe em `recalculo_pedido_em`: ele fica para trás sozinho quando `calculado_em` passa dele."""
        session = self._get_session()
        try:
            m = session.get(DocumentoCondutaMlModel, document_id)
            if m is None:
                m = DocumentoCondutaMlModel(document_id=document_id)
                session.add(m)
            m.situacao_aso = situacao_aso
            m.motivo_sem_sugestao = motivo_sem_sugestao
            m.acao_obrigatoria = acao_obrigatoria
            m.sugestao_id = sugestao_id
            m.calculado_em = datetime.utcnow()
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def pedir_recalculo_conduta(self, document_id: str) -> None:
        """Marca que a conduta guardada ficou para trás (aprovação, correção de valor, parecer): até a fila terminar o
        novo cálculo, o documento não aparece ao médico. Sem conduta guardada (documento de antes do ML no envio), não
        marca nada."""
        session = self._get_session()
        try:
            session.query(DocumentoCondutaMlModel).filter(
                DocumentoCondutaMlModel.document_id == document_id
            ).update({DocumentoCondutaMlModel.recalculo_pedido_em: datetime.utcnow()}, synchronize_session=False)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def obter_conduta_ml(self, document_id: str) -> Optional[dict]:
        """A conduta sugerida que vale para o documento, ou None quando a fila ainda não a calculou."""
        session = self._get_session()
        try:
            m = session.get(DocumentoCondutaMlModel, document_id)
            if not m:
                return None
            return {"situacao_aso": m.situacao_aso, "motivo_sem_sugestao": m.motivo_sem_sugestao,
                    "acao_obrigatoria": m.acao_obrigatoria, "sugestao_id": m.sugestao_id,
                    "calculado_em": m.calculado_em}
        finally:
            session.close()

    @staticmethod
    def _decisoes_por_documento(session, document_ids: list[str]) -> dict[str, str]:
        """A conduta da última decisão de cada documento dado (os sem decisão ficam de fora)."""
        if not document_ids:
            return {}
        linhas = (
            session.query(CondutaDecisaoModel.document_id, CondutaDecisaoModel.situacao_final)
            .filter(CondutaDecisaoModel.document_id.in_(document_ids))
            .order_by(CondutaDecisaoModel.document_id, CondutaDecisaoModel.registrado_em.desc())
            .distinct(CondutaDecisaoModel.document_id)
            .all()
        )
        return {d: s for d, s in linhas}

    def decisoes_por_documento(self, document_ids: list[str]) -> dict[str, str]:
        """`_decisoes_por_documento` com sessão própria (lista em memória da fila `medico`)."""
        session = self._get_session()
        try:
            return self._decisoes_por_documento(session, document_ids)
        finally:
            session.close()

    def documentos_liberados_pelo_ml(self, document_ids: list[str]) -> set[str]:
        """Dos documentos dados, os que o ML liberou (LIBERADO, sem regra que exija reter): na fila do médico, só vão
        se o revisor marcou "Deseja encaminhar para análise médica"."""
        if not document_ids:
            return set()
        session = self._get_session()
        try:
            linhas = (
                session.query(DocumentoCondutaMlModel.document_id)
                .filter(DocumentoCondutaMlModel.document_id.in_(document_ids),
                        DocumentoCondutaMlModel.situacao_aso == "LIBERADO",
                        DocumentoCondutaMlModel.acao_obrigatoria.is_(None))
                .all()
            )
            return {d for (d,) in linhas}
        finally:
            session.close()

    def documentos_sem_alteracao(self, document_ids: list[str]) -> set[str]:
        """Dos documentos dados, os já calculados sem nenhuma alteração (saem da tela do médico)."""
        if not document_ids:
            return set()
        session = self._get_session()
        try:
            linhas = (
                session.query(DocumentoAlteracaoModel.document_id)
                .filter(DocumentoAlteracaoModel.document_id.in_(document_ids),
                        func.jsonb_array_length(DocumentoAlteracaoModel.alteracoes) == 0)
                .all()
            )
            return {d for (d,) in linhas}
        finally:
            session.close()

    def aprovados_para_alteracao(self, versao: str, todos: bool = False) -> list[str]:
        """Aprovados por revisor sem alteração calculada nesta versão (ou todos): o que o script precisa calcular."""
        session = self._get_session()
        try:
            q = (
                session.query(DocumentModel.id)
                .outerjoin(DocumentoAlteracaoModel, DocumentoAlteracaoModel.document_id == DocumentModel.id)
                .filter(DocumentModel.validation_status == "validated", DocumentModel.reviewed_by.isnot(None))
            )
            if not todos:
                q = q.filter(or_(DocumentoAlteracaoModel.document_id.is_(None), DocumentoAlteracaoModel.versao != versao))
            return [d for (d,) in q.order_by(DocumentModel.reviewed_at.desc()).all()]
        finally:
            session.close()

    def correcoes_normalidade(self, document_id: str) -> dict[str, dict]:
        """As correções do revisor no documento, por parâmetro: {"valor": número ou None, "situacao": "normal" ou
        None} ({} sem correção)."""
        session = self._get_session()
        try:
            linhas = session.query(NormalidadeCorrecaoModel).filter(
                NormalidadeCorrecaoModel.document_id == document_id).all()
            return {m.parametro: {"valor": m.valor, "situacao": m.situacao} for m in linhas}
        finally:
            session.close()

    def gravar_correcao_normalidade(self, document_id: str, parametro: str, campos: dict,
                                    valor_lido: Optional[str], user_id: Optional[str],
                                    user_email: Optional[str]) -> None:
        """Muda só os `campos` dados ("valor", "situacao") da correção do parâmetro. Sem valor nem situação, a
        correção sai e volta o lido."""
        session = self._get_session()
        try:
            m = session.get(NormalidadeCorrecaoModel, (document_id, parametro))
            if m is None:
                m = NormalidadeCorrecaoModel(document_id=document_id, parametro=parametro)
                session.add(m)
            if "valor" in campos:
                m.valor = campos["valor"]
                m.valor_lido = valor_lido if campos["valor"] is not None else None
            if "situacao" in campos:
                m.situacao = campos["situacao"]
            m.corrigido_por_id, m.corrigido_por_email, m.corrigido_em = user_id, user_email, datetime.utcnow()
            if m.valor is None and m.situacao is None:
                if m in session.new:
                    session.expunge(m)
                else:
                    session.delete(m)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def aprovados_sem_conduta(self, desde: datetime, limite: int = 500, com_checagem: bool = False) -> list[str]:
        """Aprovados por revisor desde `desde` que estão na Conduta Médica sem conduta calculada nem decisão: os que a
        fila da aprovação perdeu num restart. Fora o que a alteração tirou da tela (lista vazia). Entra também o
        enviado pelo médico (`origem = 'medico'`), que chega à Conduta Médica no envio. Mais recentes primeiro.
        `com_checagem` (ML logo após o envio, 11/12/2026): também os que esperam a Checagem, com o status da IA que
        vai à Checagem (pendente ou aprovado pela IA), sem revisor."""
        session = self._get_session()
        try:
            com_calculo = session.query(CondutaCalculoModel.document_id).filter(
                CondutaCalculoModel.document_id == DocumentModel.id).exists()
            com_decisao = session.query(CondutaDecisaoModel.document_id).filter(
                CondutaDecisaoModel.document_id == DocumentModel.id).exists()
            sem_alteracao = session.query(DocumentoAlteracaoModel.document_id).filter(
                DocumentoAlteracaoModel.document_id == DocumentModel.id,
                func.jsonb_array_length(DocumentoAlteracaoModel.alteracoes) == 0).exists()
            # O enviado pelo médico também está na Conduta Médica, sem revisor e com ou sem alteração; chegou lá no
            # envio.
            chegada = func.coalesce(DocumentModel.reviewed_at, DocumentModel.uploaded_at)
            na_conduta = or_(
                DocumentModel.origem == "medico",
                and_(DocumentModel.validation_status == "validated", DocumentModel.reviewed_by.isnot(None),
                     ~sem_alteracao),
            )
            if com_checagem:
                na_conduta = or_(na_conduta, and_(
                    DocumentModel.origem.is_(None), DocumentModel.reviewed_by.is_(None),
                    DocumentModel.validation_status.in_(("pending", "validated")),
                ))
            q = (
                session.query(DocumentModel.id)
                .filter(na_conduta, chegada >= desde, ~com_calculo, ~com_decisao)
                .order_by(chegada.desc())
                .limit(limite)
            )
            return [d for (d,) in q.all()]
        finally:
            session.close()

    def obter_conduta_calculo(self, document_id: str, entrada_hash: Optional[str]) -> Optional[dict]:
        """A sugestão guardada para essa entrada do documento, ou None. Sem `entrada_hash`, a do último cálculo do
        documento, de qualquer entrada: a abertura mostra ela enquanto o recálculo roda (deploy ou regra nova)."""
        session = self._get_session()
        try:
            q = (
                session.query(CondutaCalculoModel, CondutaSugestaoModel)
                .join(CondutaSugestaoModel, CondutaSugestaoModel.id == CondutaCalculoModel.sugestao_id)
                .filter(CondutaCalculoModel.document_id == document_id, _COM_RESPOSTA)
            )
            if entrada_hash is not None:
                q = q.filter(CondutaCalculoModel.entrada_hash == entrada_hash)
            par = q.order_by(CondutaCalculoModel.criado_em.desc()).first()
            if not par:
                return None
            calculo, m = par
            # features: o valor lido de cada exame que a regra cita, para a tela do médico (sem nome nem CPF).
            return {"id": m.id, "resposta": m.resposta, "criado_em": m.criado_em, "ficha_fonte": calculo.ficha_fonte,
                    "features": m.features, **_particularidades_da_linha(m)}
        finally:
            session.close()

    def obter_conduta_sugestao(self, document_id: str, sugestao_id: Optional[int] = None) -> Optional[dict]:
        """A chamada ao ml-exams pelo id (se for deste documento) ou a última com resposta, com features e resposta."""
        session = self._get_session()
        try:
            q = session.query(CondutaSugestaoModel).filter(CondutaSugestaoModel.document_id == document_id)
            if sugestao_id is not None:
                q = q.filter(CondutaSugestaoModel.id == sugestao_id)
            else:
                q = q.filter(_COM_RESPOSTA)
            m = q.order_by(CondutaSugestaoModel.criado_em.desc()).first()
            if not m:
                return None
            return {"id": m.id, "features_hash": m.features_hash, "versao_features": m.versao_features,
                    "versao_modelo": m.versao_modelo, "features": m.features, "resposta": m.resposta,
                    "status_http": m.status_http, "erro": m.erro, "duracao_ms": m.duracao_ms,
                    "request_id": m.request_id, "criado_em": m.criado_em, **_particularidades_da_linha(m)}
        finally:
            session.close()

    def registrar_conduta_exibicao(
        self, document_id: str, sugestao_id: Optional[int], situacao_aso: Optional[str],
        motivo_sem_sugestao: Optional[str], confianca: Optional[float], versao_modelo: Optional[str],
        user_id: Optional[str], user_email: Optional[str], acao_obrigatoria: Optional[str] = None,
    ) -> int:
        """O que a tela Conduta Médica mostrou, a quem e quando (com a exigência, se houve)."""
        return self._inserir(
            CondutaExibicaoModel, document_id=document_id, sugestao_id=sugestao_id, situacao_aso=situacao_aso,
            motivo_sem_sugestao=motivo_sem_sugestao, confianca=confianca, versao_modelo=versao_modelo,
            user_id=user_id, user_email=user_email, exibido_em=datetime.utcnow(), acao_obrigatoria=acao_obrigatoria,
        )

    def obter_conduta_exibicao(self, document_id: str, exibicao_id: Optional[int] = None,
                               user_id: Optional[str] = None) -> Optional[dict]:
        """A exibição pelo id (se for deste documento) ou a última deste documento para o usuário."""
        session = self._get_session()
        try:
            q = session.query(CondutaExibicaoModel).filter(CondutaExibicaoModel.document_id == document_id)
            if exibicao_id is not None:
                q = q.filter(CondutaExibicaoModel.id == exibicao_id)
            elif user_id is not None:
                q = q.filter(CondutaExibicaoModel.user_id == user_id)
            m = q.order_by(CondutaExibicaoModel.exibido_em.desc()).first()
            if not m:
                return None
            return {"id": m.id, "situacao_aso": m.situacao_aso, "versao_modelo": m.versao_modelo,
                    "user_id": m.user_id, "exibido_em": m.exibido_em, "acao_obrigatoria": m.acao_obrigatoria}
        finally:
            session.close()

    def registrar_conduta_decisao(
        self, document_id: str, exibicao_id: Optional[int], sugestao_exibida: bool,
        situacao_sugerida: Optional[str], concordou_com_sugestao: Optional[bool], situacao_final: str,
        observacao: Optional[str], normalidade_final: list, versao_modelo: Optional[str], decidido_em: datetime,
        user_id: Optional[str], user_email: Optional[str], origem: Optional[str] = None,
    ) -> dict:
        """Grava a decisão do médico, ou a do revisor que aprova sem encaminhar (`origem='checagem'`). Devolve
        {id, registrado_em}."""
        agora = datetime.utcnow()
        id_ = self._inserir(
            CondutaDecisaoModel, document_id=document_id, exibicao_id=exibicao_id, sugestao_exibida=sugestao_exibida,
            situacao_sugerida=situacao_sugerida, concordou_com_sugestao=concordou_com_sugestao,
            situacao_final=situacao_final, observacao=observacao, normalidade_final=normalidade_final,
            versao_modelo=versao_modelo, decidido_em=decidido_em, user_id=user_id, user_email=user_email,
            registrado_em=agora, origem=origem,
        )
        return {"id": id_, "registrado_em": agora}

    def ultima_conduta_decisao(self, document_id: str) -> Optional[dict]:
        """A decisão que vale para o documento (a última registrada), ou None."""
        session = self._get_session()
        try:
            m = (
                session.query(CondutaDecisaoModel)
                .filter(CondutaDecisaoModel.document_id == document_id)
                .order_by(CondutaDecisaoModel.registrado_em.desc())
                .first()
            )
            if not m:
                return None
            return {"id": m.id, "situacao_final": m.situacao_final, "observacao": m.observacao,
                    "concordou_com_sugestao": m.concordou_com_sugestao, "user_email": m.user_email,
                    "decidido_em": m.decidido_em, "registrado_em": m.registrado_em, "origem": m.origem}
        finally:
            session.close()

    def get_document_feedback(self, document_id: str) -> Optional[DocumentFeedback]:
        """Parecer do documento, ou None quando ele nunca foi avaliado."""
        session = self._get_session()
        try:
            model = (
                session.query(DocumentFeedbackModel)
                .filter(DocumentFeedbackModel.document_id == document_id)
                .first()
            )
            return self._model_to_document_feedback(model) if model else None
        finally:
            session.close()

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
        motivo_externo: Optional[str] = None,
    ) -> DocumentFeedback:
        """
        Cria ou substitui o parecer do documento.

        Substitui por inteiro, não faz merge: reavaliar é reescrever a resposta,
        e um merge deixaria categoria de uma versão antiga grudada num parecer
        que já mudou de status. `created_at` é preservado — o `updated_at` é que
        conta a reavaliação, e o par dos dois diz se houve mudança de opinião.

        É um SELECT seguido de INSERT, então dois pareceres simultâneos no mesmo
        documento podem passar os dois pelo SELECT e colidir no unique de
        `document_id`. Hoje isso não acontece (a app roda com WORKERS=1 e o
        handler é síncrono), mas a proteção é barata: o segundo escritor cai no
        IntegrityError, relê a linha que o primeiro criou e atualiza. Sem ela, o
        dia em que alguém subir um segundo worker vira 500 na cara do revisor.
        """
        import uuid

        from sqlalchemy.exc import IntegrityError

        def _gravar(session: Session, criar_se_faltar: bool) -> DocumentFeedbackModel:
            model = (
                session.query(DocumentFeedbackModel)
                .filter(DocumentFeedbackModel.document_id == document_id)
                .first()
            )
            if model is None:
                if not criar_se_faltar:
                    raise RuntimeError(
                        f"Parecer de {document_id} sumiu entre a colisão e o retry."
                    )
                model = DocumentFeedbackModel(id=str(uuid.uuid4()), document_id=document_id)
                session.add(model)
            model.status = status
            model.issue_categories = list(issue_categories or [])
            model.issue_items = list(issue_items or [])
            model.document_issues = list(document_issues or [])
            model.notes = notes
            # Sempre escrito, inclusive como None: reavaliar de "motivo externo"
            # para "a IA errou" tem de apagar o motivo da versão anterior.
            model.motivo_externo = motivo_externo
            model.reviewed_by_id = reviewed_by_id
            model.reviewed_by_email = reviewed_by_email
            session.commit()
            session.refresh(model)
            return model

        session = self._get_session()
        try:
            try:
                return self._model_to_document_feedback(_gravar(session, True))
            except IntegrityError:
                # Outro escritor criou a linha entre o nosso SELECT e o INSERT.
                session.rollback()
                return self._model_to_document_feedback(_gravar(session, False))
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Abordagem das credenciadas sem cadastro ("Quem vale a pena incluir")
    # ------------------------------------------------------------------

    @staticmethod
    def _model_to_abordagem(model: CredenciadoAbordagemModel) -> Abordagem:
        return Abordagem(
            credenciado=model.credenciado,
            status=model.status,
            motivo=model.motivo,
            atualizado_por_email=model.atualizado_por_email,
            atualizado_por_nome=model.atualizado_por_nome,
            atualizado_em=model.atualizado_em,
        )

    def list_credenciado_abordagens(self) -> List[Abordagem]:
        """Todos os status gravados. São poucas centenas de linhas no máximo:
        o ranking inteiro, não paginado, é o que a tela precisa."""
        session = self._get_session()
        try:
            return [self._model_to_abordagem(m) for m in session.query(CredenciadoAbordagemModel).all()]
        finally:
            session.close()

    def get_credenciado_abordagem(self, credenciado: str) -> Optional[Abordagem]:
        session = self._get_session()
        try:
            model = session.get(CredenciadoAbordagemModel, credenciado)
            return self._model_to_abordagem(model) if model else None
        finally:
            session.close()

    def upsert_credenciado_abordagem(
        self,
        credenciado: str,
        status: str,
        motivo: Optional[str],
        atualizado_por_id: Optional[str],
        atualizado_por_email: Optional[str],
        atualizado_por_nome: Optional[str],
    ) -> Abordagem:
        """
        Grava o status corrente da credenciada, substituindo o anterior.

        INSERT ... ON CONFLICT, e não SELECT seguido de INSERT como no parecer:
        a chave é natural (o rótulo), então o próprio Postgres resolve duas
        pessoas marcando a mesma clínica ao mesmo tempo — vence a última.
        """
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        valores = dict(
            credenciado=credenciado,
            status=status,
            motivo=motivo,
            atualizado_por_id=atualizado_por_id,
            atualizado_por_email=atualizado_por_email,
            atualizado_por_nome=atualizado_por_nome,
            atualizado_em=datetime.utcnow(),
        )
        stmt = pg_insert(CredenciadoAbordagemModel).values(**valores)
        stmt = stmt.on_conflict_do_update(
            index_elements=[CredenciadoAbordagemModel.credenciado],
            set_={k: v for k, v in valores.items() if k != "credenciado"},
        )
        session = self._get_session()
        try:
            session.execute(stmt)
            session.commit()
            return self._model_to_abordagem(session.get(CredenciadoAbordagemModel, credenciado))
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Ajuste das faixas de referência da normalidade de exames
    # ------------------------------------------------------------------

    @staticmethod
    def _model_to_ajuste_faixa(model: FaixaNormalidadeModel) -> AjusteFaixa:
        return AjusteFaixa(
            parametro=model.parametro,
            minimo=model.minimo,
            maximo=model.maximo,
            atualizado_por_email=model.atualizado_por_email,
            atualizado_por_nome=model.atualizado_por_nome,
            atualizado_em=model.atualizado_em,
        )

    def list_faixas_normalidade(self) -> List[AjusteFaixa]:
        """Os ajustes gravados; uma linha por parâmetro, uma dúzia no máximo."""
        session = self._get_session()
        try:
            return [self._model_to_ajuste_faixa(m) for m in session.query(FaixaNormalidadeModel).all()]
        finally:
            session.close()

    def upsert_faixa_normalidade(
        self,
        parametro: str,
        minimo: Optional[float],
        maximo: Optional[float],
        atualizado_por_id: Optional[str],
        atualizado_por_email: Optional[str],
        atualizado_por_nome: Optional[str],
    ) -> AjusteFaixa:
        """Grava a faixa do parâmetro, substituindo o ajuste anterior. Mesmo
        INSERT ... ON CONFLICT da abordagem: a chave é natural."""
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        valores = dict(
            parametro=parametro,
            minimo=minimo,
            maximo=maximo,
            atualizado_por_id=atualizado_por_id,
            atualizado_por_email=atualizado_por_email,
            atualizado_por_nome=atualizado_por_nome,
            atualizado_em=datetime.utcnow(),
        )
        stmt = pg_insert(FaixaNormalidadeModel).values(**valores)
        stmt = stmt.on_conflict_do_update(
            index_elements=[FaixaNormalidadeModel.parametro],
            set_={k: v for k, v in valores.items() if k != "parametro"},
        )
        session = self._get_session()
        try:
            session.execute(stmt)
            session.commit()
            return self._model_to_ajuste_faixa(session.get(FaixaNormalidadeModel, parametro))
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def delete_faixa_normalidade(self, parametro: str) -> bool:
        """Apaga o ajuste: o parâmetro volta à faixa padrão do código."""
        session = self._get_session()
        try:
            apagadas = session.query(FaixaNormalidadeModel).filter(FaixaNormalidadeModel.parametro == parametro).delete()
            session.commit()
            return bool(apagadas)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Catálogo de exames similares (exame pai + variações)
    #
    # `ValueError` aqui significa sempre colisão de nome no catálogo — o
    # router traduz para 409. Validação de formato fica nos schemas Pydantic.
    # ------------------------------------------------------------------

    @staticmethod
    def _model_to_exam_variation(model: ExamVariationModel) -> ExamVariation:
        return ExamVariation(
            id=model.id,
            parent_id=model.parent_id,
            name=model.name,
            name_normalized=model.name_normalized,
            is_active=model.is_active,
            source=model.source,
            occurrences=model.occurrences,
            has_embedding=model.embedding is not None,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    @staticmethod
    def _model_to_exam_parent(model: ExamParentModel, variation_count: int = 0) -> ExamParent:
        return ExamParent(
            id=model.id,
            name=model.name,
            name_normalized=model.name_normalized,
            status=model.status,
            is_external=model.is_external,
            is_active=model.is_active,
            source=model.source,
            notes=model.notes,
            has_embedding=model.embedding is not None,
            variation_count=variation_count,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    @staticmethod
    def _model_to_exam_conflict(model: ExamVariationConflictModel) -> ExamVariationConflict:
        return ExamVariationConflict(
            id=model.id,
            name=model.name,
            name_normalized=model.name_normalized,
            candidate_parents=list(model.candidate_parents or []),
            source=model.source,
            resolution=model.resolution,
            resolved_parent_id=model.resolved_parent_id,
            resolved_at=model.resolved_at,
            resolved_by=model.resolved_by,
            created_at=model.created_at,
        )

    def _assert_termo_livre(
        self,
        session: Session,
        normalizado: str,
        ignorar_parent_id: Optional[str] = None,
        ignorar_variation_id: Optional[str] = None,
    ) -> None:
        """
        Árvore estrita: um termo normalizado existe uma única vez no catálogo,
        seja como pai ou como variação. Levanta ValueError se já estiver em uso.
        """
        query = session.query(ExamParentModel).filter(
            ExamParentModel.name_normalized == normalizado
        )
        if ignorar_parent_id:
            query = query.filter(ExamParentModel.id != ignorar_parent_id)
        colidente = query.first()
        if colidente:
            raise ValueError(f"'{colidente.name}' já existe como exame pai no catálogo")

        query = session.query(ExamVariationModel).filter(
            ExamVariationModel.name_normalized == normalizado
        )
        if ignorar_variation_id:
            query = query.filter(ExamVariationModel.id != ignorar_variation_id)
        colidente = query.first()
        if colidente:
            pai = session.query(ExamParentModel).filter(
                ExamParentModel.id == colidente.parent_id
            ).first()
            nome_pai = pai.name if pai else "?"
            raise ValueError(
                f"'{colidente.name}' já é variação de '{nome_pai}'"
            )

    def list_exam_parents(
        self,
        search: Optional[str] = None,
        status: Optional[str] = None,
        include_inactive: bool = False,
        only_without_variations: bool = False,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[List[ExamParent], int]:
        """Lista exames pai com a contagem de variações. Retorna (itens, total)."""
        session = self._get_session()
        try:
            contagem = (
                session.query(
                    ExamVariationModel.parent_id.label("parent_id"),
                    func.count(ExamVariationModel.id).label("total"),
                )
                # Variação desativada não vale na comparação: contá-la fazia o
                # pai parecer coberto por um sinônimo que o motor ignora.
                .filter(ExamVariationModel.is_active.is_(True))
                .group_by(ExamVariationModel.parent_id)
                .subquery()
            )

            query = session.query(
                ExamParentModel,
                func.coalesce(contagem.c.total, 0).label("variation_count"),
            ).outerjoin(contagem, contagem.c.parent_id == ExamParentModel.id)

            if not include_inactive:
                query = query.filter(ExamParentModel.is_active.is_(True))
            if status:
                query = query.filter(ExamParentModel.status == status)
            if only_without_variations:
                query = query.filter(func.coalesce(contagem.c.total, 0) == 0)
            if search:
                normalizado = normalizar_termo(search)
                if not normalizado:
                    # Só pontuação ("%", "_", "-"): normalizada vira vazia, e
                    # "%%" casaria o catálogo inteiro.
                    return [], 0
                termo = f"%{normalizado}%"
                # Busca pelo nome normalizado do pai ou de qualquer variação dele.
                pais_por_variacao = (
                    session.query(ExamVariationModel.parent_id)
                    .filter(ExamVariationModel.name_normalized.like(termo))
                    .subquery()
                )
                query = query.filter(
                    or_(
                        ExamParentModel.name_normalized.like(termo),
                        ExamParentModel.id.in_(session.query(pais_por_variacao.c.parent_id)),
                    )
                )

            total = query.count()
            linhas = (
                query.order_by(ExamParentModel.name_normalized.asc())
                .limit(limit)
                .offset(offset)
                .all()
            )
            itens = [
                self._model_to_exam_parent(modelo, int(contagem_variacoes or 0))
                for modelo, contagem_variacoes in linhas
            ]
            return itens, total
        finally:
            session.close()

    def get_exam_parent(self, parent_id: str) -> Optional[ExamParentDetail]:
        """Exame pai com as variações carregadas."""
        session = self._get_session()
        try:
            modelo = session.query(ExamParentModel).filter(
                ExamParentModel.id == parent_id
            ).first()
            if not modelo:
                return None

            variacoes = (
                session.query(ExamVariationModel)
                .filter(ExamVariationModel.parent_id == parent_id)
                .order_by(ExamVariationModel.name_normalized.asc())
                .all()
            )
            base = self._model_to_exam_parent(
                modelo, sum(1 for v in variacoes if v.is_active)
            )
            return ExamParentDetail(
                **base.model_dump(),
                variations=[self._model_to_exam_variation(v) for v in variacoes],
            )
        finally:
            session.close()

    def create_exam_parent(
        self,
        name: str,
        status: str = "quarentena",
        is_external: bool = False,
        notes: Optional[str] = None,
        variations: Optional[List[str]] = None,
        source: str = "manual",
        actor: Optional[str] = None,
    ) -> ExamParentDetail:
        """Cria exame pai e, opcionalmente, suas variações no mesmo passo."""
        import uuid

        nome_limpo = limpar_texto(name)
        normalizado = normalizar_termo(nome_limpo)
        if not normalizado:
            raise ValueError("Nome de exame inválido depois da normalização")

        session = self._get_session()
        try:
            self._assert_termo_livre(session, normalizado)

            agora = datetime.utcnow()
            parent_id = str(uuid.uuid4())
            session.add(
                ExamParentModel(
                    id=parent_id,
                    name=nome_limpo,
                    name_normalized=normalizado,
                    vector_id=derivar_vector_id(parent_id),
                    status=status,
                    is_external=is_external,
                    is_active=True,
                    source=source,
                    notes=notes,
                    created_at=agora,
                    created_by=actor,
                    updated_at=agora,
                    updated_by=actor,
                )
            )

            vistos = {normalizado}
            for variacao in variations or []:
                nome_var = limpar_texto(variacao)
                norm_var = normalizar_termo(nome_var)
                if not norm_var or norm_var in vistos:
                    continue
                self._assert_termo_livre(session, norm_var)
                vistos.add(norm_var)
                variation_id = str(uuid.uuid4())
                session.add(
                    ExamVariationModel(
                        id=variation_id,
                        parent_id=parent_id,
                        name=nome_var,
                        name_normalized=norm_var,
                        vector_id=derivar_vector_id(variation_id),
                        is_active=True,
                        source=source,
                        created_at=agora,
                        created_by=actor,
                        updated_at=agora,
                        updated_by=actor,
                    )
                )

            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

        return self.get_exam_parent(parent_id)

    def update_exam_parent(
        self,
        parent_id: str,
        name: Optional[str] = None,
        status: Optional[str] = None,
        is_external: Optional[bool] = None,
        is_active: Optional[bool] = None,
        notes: Optional[str] = None,
        actor: Optional[str] = None,
    ) -> Optional[ExamParentDetail]:
        """Atualiza exame pai. Campos None ficam como estão."""
        session = self._get_session()
        try:
            modelo = session.query(ExamParentModel).filter(
                ExamParentModel.id == parent_id
            ).first()
            if not modelo:
                return None

            if name is not None:
                nome_limpo = limpar_texto(name)
                normalizado = normalizar_termo(nome_limpo)
                if not normalizado:
                    raise ValueError("Nome de exame inválido depois da normalização")
                if normalizado != modelo.name_normalized:
                    self._assert_termo_livre(session, normalizado, ignorar_parent_id=parent_id)
                modelo.name = nome_limpo
                modelo.name_normalized = normalizado
            if status is not None:
                modelo.status = status
            if is_external is not None:
                modelo.is_external = is_external
            if is_active is not None:
                modelo.is_active = is_active
            if notes is not None:
                # None = "não mexer"; string vazia = apagar a observação.
                modelo.notes = notes.strip() or None

            modelo.updated_at = datetime.utcnow()
            modelo.updated_by = actor
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

        return self.get_exam_parent(parent_id)

    def create_exam_variation(
        self,
        parent_id: str,
        name: str,
        source: str = "manual",
        occurrences: Optional[int] = None,
        actor: Optional[str] = None,
    ) -> Optional[ExamVariation]:
        """Adiciona variação a um pai. None se o pai não existe."""
        import uuid

        nome_limpo = limpar_texto(name)
        normalizado = normalizar_termo(nome_limpo)
        if not normalizado:
            raise ValueError("Nome de variação inválido depois da normalização")

        session = self._get_session()
        try:
            pai = session.query(ExamParentModel).filter(
                ExamParentModel.id == parent_id
            ).first()
            if not pai:
                return None

            self._assert_termo_livre(session, normalizado)

            agora = datetime.utcnow()
            variation_id = str(uuid.uuid4())
            modelo = ExamVariationModel(
                id=variation_id,
                parent_id=parent_id,
                name=nome_limpo,
                name_normalized=normalizado,
                vector_id=derivar_vector_id(variation_id),
                is_active=True,
                source=source,
                occurrences=occurrences,
                created_at=agora,
                created_by=actor,
                updated_at=agora,
                updated_by=actor,
            )
            session.add(modelo)
            session.commit()
            session.refresh(modelo)
            return self._model_to_exam_variation(modelo)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def update_exam_variation(
        self,
        variation_id: str,
        name: Optional[str] = None,
        parent_id: Optional[str] = None,
        is_active: Optional[bool] = None,
        actor: Optional[str] = None,
    ) -> Optional[ExamVariation]:
        """Atualiza variação. `parent_id` move a variação para outro pai."""
        session = self._get_session()
        try:
            modelo = session.query(ExamVariationModel).filter(
                ExamVariationModel.id == variation_id
            ).first()
            if not modelo:
                return None

            if name is not None:
                nome_limpo = limpar_texto(name)
                normalizado = normalizar_termo(nome_limpo)
                if not normalizado:
                    raise ValueError("Nome de variação inválido depois da normalização")
                if normalizado != modelo.name_normalized:
                    self._assert_termo_livre(
                        session, normalizado, ignorar_variation_id=variation_id
                    )
                modelo.name = nome_limpo
                modelo.name_normalized = normalizado

            if parent_id is not None and parent_id != modelo.parent_id:
                novo_pai = session.query(ExamParentModel).filter(
                    ExamParentModel.id == parent_id
                ).first()
                if not novo_pai:
                    raise ValueError("Exame pai de destino não encontrado")
                modelo.parent_id = parent_id

            if is_active is not None:
                modelo.is_active = is_active

            modelo.updated_at = datetime.utcnow()
            modelo.updated_by = actor
            session.commit()
            session.refresh(modelo)
            return self._model_to_exam_variation(modelo)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_exam_variation_name(self, variation_id: str) -> Optional[str]:
        """Nome atual da variação, ou None se ela não existe."""
        session = self._get_session()
        try:
            linha = session.query(ExamVariationModel.name).filter(
                ExamVariationModel.id == variation_id
            ).first()
            return linha[0] if linha else None
        finally:
            session.close()

    def delete_exam_variation(self, variation_id: str) -> bool:
        """Remove uma variação."""
        session = self._get_session()
        try:
            modelo = session.query(ExamVariationModel).filter(
                ExamVariationModel.id == variation_id
            ).first()
            if not modelo:
                return False
            session.delete(modelo)
            session.commit()
            return True
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def list_exam_conflicts(
        self, pending_only: bool = True
    ) -> List[ExamVariationConflict]:
        """Conflitos de importação (mesmo termo sob mais de um pai)."""
        session = self._get_session()
        try:
            query = session.query(ExamVariationConflictModel)
            if pending_only:
                query = query.filter(ExamVariationConflictModel.resolution.is_(None))
            modelos = query.order_by(ExamVariationConflictModel.name_normalized.asc()).all()
            return [self._model_to_exam_conflict(m) for m in modelos]
        finally:
            session.close()

    def resolve_exam_conflict(
        self,
        conflict_id: str,
        resolution: str,
        parent_id: Optional[str] = None,
        actor: Optional[str] = None,
    ) -> Optional[ExamVariationConflict]:
        """
        Resolve um conflito. 'atribuida' cria a variação sob o pai escolhido;
        'descartada' apenas marca o conflito como decidido.
        """
        import uuid

        session = self._get_session()
        try:
            modelo = session.query(ExamVariationConflictModel).filter(
                ExamVariationConflictModel.id == conflict_id
            ).first()
            if not modelo:
                return None
            if modelo.resolution is not None:
                raise ValueError("Conflito já resolvido")

            if resolution == "atribuida":
                if not parent_id:
                    raise ValueError("parent_id é obrigatório para atribuir a variação")
                pai = session.query(ExamParentModel).filter(
                    ExamParentModel.id == parent_id
                ).first()
                if not pai:
                    raise ValueError("Exame pai de destino não encontrado")

                self._assert_termo_livre(session, modelo.name_normalized)

                agora = datetime.utcnow()
                variation_id = str(uuid.uuid4())
                session.add(
                    ExamVariationModel(
                        id=variation_id,
                        parent_id=parent_id,
                        name=modelo.name,
                        name_normalized=modelo.name_normalized,
                        vector_id=derivar_vector_id(variation_id),
                        is_active=True,
                        source="conflito_resolvido",
                        created_at=agora,
                        created_by=actor,
                        updated_at=agora,
                        updated_by=actor,
                    )
                )
                modelo.resolved_parent_id = parent_id

            modelo.resolution = resolution
            modelo.resolved_at = datetime.utcnow()
            modelo.resolved_by = actor
            session.commit()
            session.refresh(modelo)
            return self._model_to_exam_conflict(modelo)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_exam_catalog_stats(
        self, pendencias: Optional[List[ExamPendency]] = None
    ) -> ExamCatalogStats:
        """Resumo do catálogo para o cabeçalho do painel.

        `pendencias` vem de fora porque a consulta que as produz varre todos os
        documentos (~1,65s no dev) e o painel já a pede para a aba de
        pendências. Recebendo a lista pronta, o cabeçalho e a aba dividem um
        único scan — ver `app/services/exam_pendencies.py`. Sem o parâmetro, o
        método continua autossuficiente (é o que os testes usam).
        """
        session = self._get_session()
        try:
            pais_com_variacao = (
                session.query(ExamVariationModel.parent_id).distinct().subquery()
            )
            if pendencias is None:
                pendencias = self.listar_pendencias_catalogo(limit=10000)
            # Pai desativado não vale na comparação; contá-lo como "confirmado no
            # BRNET" ou "sem variação" inflava o cabeçalho.
            pai_ativo = ExamParentModel.is_active.is_(True)
            return ExamCatalogStats(
                parents_total=session.query(func.count(ExamParentModel.id)).scalar() or 0,
                parents_ativo=session.query(func.count(ExamParentModel.id))
                .filter(pai_ativo, ExamParentModel.status == "ativo")
                .scalar()
                or 0,
                parents_quarentena=session.query(func.count(ExamParentModel.id))
                .filter(pai_ativo, ExamParentModel.status == "quarentena")
                .scalar()
                or 0,
                parents_sem_variacao=session.query(func.count(ExamParentModel.id))
                .filter(
                    pai_ativo,
                    ~ExamParentModel.id.in_(
                        session.query(pais_com_variacao.c.parent_id)
                    ),
                )
                .scalar()
                or 0,
                variations_total=session.query(func.count(ExamVariationModel.id)).scalar() or 0,
                conflicts_pending=session.query(func.count(ExamVariationConflictModel.id))
                .filter(ExamVariationConflictModel.resolution.is_(None))
                .scalar()
                or 0,
                pendencies_total=len(pendencias),
                brnet_never_found=sum(1 for p in pendencias if p.never_found),
                terms_without_vector=sum(
                    session.query(func.count(modelo.id))
                    .filter(modelo.embedding.is_(None))
                    .filter(modelo.is_active.is_(True))
                    .scalar()
                    or 0
                    for modelo in (ExamParentModel, ExamVariationModel)
                ),
            )
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Vetores do catálogo
    #
    # O vetor mora na própria linha; o arquivo FAISS é artefato derivado,
    # reconstruído a partir daqui. Assim editar um exame custa uma chamada de
    # embedding, não o catálogo inteiro.
    # ------------------------------------------------------------------

    def salvar_embedding_exame(
        self,
        row_id: str,
        embedding: bytes,
        modelo: str,
        eh_variacao: bool = False,
    ) -> bool:
        """Grava o vetor na linha do pai ou da variação."""
        Modelo = ExamVariationModel if eh_variacao else ExamParentModel
        session = self._get_session()
        try:
            linha = session.query(Modelo).filter(Modelo.id == row_id).first()
            if not linha:
                return False
            linha.embedding = embedding
            linha.embedding_model = modelo
            linha.embedding_generated_at = datetime.utcnow()
            if linha.vector_id is None:
                linha.vector_id = derivar_vector_id(row_id)
            session.commit()
            return True
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def listar_vetores_catalogo(self) -> List[tuple]:
        """
        Pares (vector_id, bytes) de todo termo ativo com vetor gravado.
        É a entrada da reconstrução do índice.

        Desativar um pai também tira as variações dele daqui, mesmo com a linha
        da variação ainda ativa — é o mesmo recorte que `exam_catalog_source`
        usa para montar o vocabulário, que só considera variação cujo pai está
        ativo. Sem o join, desativar um pai limparia o vocabulário mas deixaria
        os vetores das variações no índice.
        """
        session = self._get_session()
        try:
            linhas = list(
                session.query(ExamParentModel.vector_id, ExamParentModel.embedding)
                .filter(ExamParentModel.embedding.isnot(None))
                .filter(ExamParentModel.vector_id.isnot(None))
                .filter(ExamParentModel.is_active.is_(True))
                .all()
            )
            linhas.extend(
                session.query(ExamVariationModel.vector_id, ExamVariationModel.embedding)
                .join(ExamParentModel, ExamVariationModel.parent_id == ExamParentModel.id)
                .filter(ExamVariationModel.embedding.isnot(None))
                .filter(ExamVariationModel.vector_id.isnot(None))
                .filter(ExamVariationModel.is_active.is_(True))
                .filter(ExamParentModel.is_active.is_(True))
                .all()
            )
            return [(int(vid), bytes(bruto)) for vid, bruto in linhas]
        finally:
            session.close()

    def listar_termos_sem_vetor(self, limit: int = 1000) -> List[dict]:
        """
        Termos ativos ainda sem vetor.

        `embedding IS NULL` é o marcador de pendência — não existe tabela de
        fila. Serve para o painel mostrar o que falta e para uma reprocessagem
        pegar o que ficou atrás depois de uma falha da API.
        """
        session = self._get_session()
        try:
            pendentes: List[dict] = []
            for modelo, eh_variacao in ((ExamParentModel, False), (ExamVariationModel, True)):
                for linha in (
                    session.query(modelo)
                    .filter(modelo.embedding.is_(None))
                    .filter(modelo.is_active.is_(True))
                    .limit(limit)
                    .all()
                ):
                    pendentes.append({
                        "id": linha.id,
                        "name": linha.name,
                        "eh_variacao": eh_variacao,
                    })
            return pendentes[:limit]
        finally:
            session.close()

    def contar_termos_sem_vetor(self) -> int:
        session = self._get_session()
        try:
            total = 0
            for modelo in (ExamParentModel, ExamVariationModel):
                total += (
                    session.query(func.count(modelo.id))
                    .filter(modelo.embedding.is_(None))
                    .filter(modelo.is_active.is_(True))
                    .scalar()
                    or 0
                )
            return total
        finally:
            session.close()

    # Consulta os 'encontrado' de todos os documentos. `result_payload` é text,
    # então o cast para jsonb roda no banco — medido em ~0,9s para 4861
    # documentos, contra parsear tudo em Python. O LIKE evita o cast estourar em
    # payload que não seja objeto JSON.
    _SQL_EXAMES_JA_ENCONTRADOS = (
        "SELECT DISTINCT elem->>'exame' "
        "FROM documents, "
        "     LATERAL jsonb_array_elements((result_payload::jsonb)->'tabela_comparacao') AS elem "
        "WHERE result_payload IS NOT NULL "
        "  AND result_payload LIKE '{%' "
        "  AND elem->>'status' = 'encontrado'"
    )

    def listar_pendencias_catalogo(self, limit: int = 200) -> List[ExamPendency]:
        """
        Exames que o BRNET pede e que merecem olhar da curadoria.

        Junta as duas regras que o painel já teve:

        - **sem pai** no catálogo (regra original): sem pai, o exame não tem
          sinônimo nenhum;
        - **nunca encontrado** em documento algum (regra de evidência): é o
          caso mais grave, e vem com alerta no painel.

        Faltante **não** é critério: exame com pai e já encontrado alguma vez
        não entra, porque faltante não prova falha do catálogo — o exame pode
        realmente não estar no prontuário.

        Só pai **ativo** conta como pai: o motor ignora pai desativado.

        A normalização roda em **Python**, não em SQL: as reescritas de sigla de
        `normalizar_termo` (gama-GT → GGT, entre outras) não existem no banco, e
        reimplementá-las em SQL faria as duas divergirem em silêncio.

        Ordem: nunca encontrados primeiro, depois quem o BRNET mais pede.
        """
        session = self._get_session()
        try:
            bruto = session.execute(
                text(
                    "SELECT btrim(e), count(*), count(DISTINCT d.id), max(d.created_at) "
                    "FROM documents d, unnest(d.exams_brnet) e "
                    "WHERE d.exams_brnet IS NOT NULL AND btrim(e) <> '' "
                    "GROUP BY 1"
                )
            ).all()

            agregado: dict[str, dict] = {}
            for nome, pedidos, docs, ultimo in bruto:
                chave = normalizar_termo(nome)
                if not chave:
                    continue
                # Nomes distintos podem colapsar na mesma chave (acento, sigla).
                item = agregado.setdefault(
                    chave, {"name": nome, "requests": 0, "documents": 0, "last": None}
                )
                item["requests"] += int(pedidos or 0)
                item["documents"] += int(docs or 0)
                if ultimo and (item["last"] is None or ultimo > item["last"]):
                    item["last"] = ultimo

            ja_encontrados = set()
            for (nome,) in session.execute(text(self._SQL_EXAMES_JA_ENCONTRADOS)):
                chave = normalizar_termo(nome or "")
                if chave:
                    ja_encontrados.add(chave)

            pai_por_chave = {
                chave: pid
                for pid, chave in session.query(
                    ExamParentModel.id, ExamParentModel.name_normalized
                ).filter(ExamParentModel.is_active.is_(True))
            }
            # Nome do BRNET coberto por variação já está no catálogo: o motor o
            # reconhece pelo grupo do pai. Sem isto, vincular uma pendência como
            # variação não a tirava da lista, e "Cadastrar" falhava por colisão.
            for pid, chave in (
                session.query(ExamVariationModel.parent_id, ExamVariationModel.name_normalized)
                .join(ExamParentModel, ExamParentModel.id == ExamVariationModel.parent_id)
                .filter(
                    ExamVariationModel.is_active.is_(True),
                    ExamParentModel.is_active.is_(True),
                )
            ):
                pai_por_chave.setdefault(chave, pid)

            pendencias = []
            for chave, item in agregado.items():
                parent_id = pai_por_chave.get(chave)
                nunca = chave not in ja_encontrados
                if parent_id and not nunca:
                    continue
                pendencias.append(
                    ExamPendency(
                        name=item["name"],
                        name_normalized=chave,
                        documents=item["documents"],
                        requests=item["requests"],
                        never_found=nunca,
                        parent_id=parent_id,
                        last_requested_at=item["last"],
                    )
                )
            pendencias.sort(
                key=lambda p: (not p.never_found, -p.documents, p.name)
            )
            return pendencias[:limit]
        finally:
            session.close()
