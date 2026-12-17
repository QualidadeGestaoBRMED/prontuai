"""
Modelos SQLAlchemy do ProntuAI.

Mantidos isolados para que a definição das tabelas seja lida sem precisar
abrir o arquivo de 1400+ linhas de operações em
`app.core.database_postgres`. A `Base` declarativa exportada daqui é a
única usada pelo `engine.create_all()` no startup.
"""
from datetime import datetime

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Enum as SQLEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.declarative import declarative_base

from app.models.user import UserRole

Base = declarative_base()


class ClinicModel(Base):
    """Modelo SQLAlchemy para tabela Clinic."""
    __tablename__ = "clinics"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    cnpj = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    address = Column(String, nullable=True)
    city = Column(String, nullable=True)
    state = Column(String, nullable=True)
    # Credenciado do BRNET ("C25414", migration 014). Índice comum e não único
    # enquanto as clínicas duplicadas não são unificadas — ver a migration.
    brnet_id = Column(String(16), nullable=True, index=True)
    # E-mail de contato (migration 014): o digitado no cadastro ou, vazio, o do
    # credenciado na rede do BRNET.
    email = Column(String, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class UserModel(Base):
    """Modelo SQLAlchemy para tabela User."""
    __tablename__ = "users"

    id = Column(String, primary_key=True)
    email = Column(String, unique=True, nullable=False, index=True)
    name = Column(String, nullable=False)
    # Papel principal, derivado de `roles` (ver migrations/012_add_user_roles.sql).
    role = Column(SQLEnum(UserRole), nullable=False, default=UserRole.CHECKER)
    roles = Column(ARRAY(String), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    clinic_id = Column(String, ForeignKey('clinics.id'), nullable=True)  # obrigatório só quando um dos cargos é SENDER
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class DocumentModel(Base):
    """Modelo SQLAlchemy para tabela Document."""
    __tablename__ = "documents"

    id = Column(String, primary_key=True)
    # NULL só no documento enviado pelo médico (migration 026): não é de nenhuma clínica.
    clinic_id = Column(String, ForeignKey('clinics.id'), nullable=True)
    uploaded_by_user_id = Column(String, ForeignKey('users.id'), nullable=False)
    uploaded_by_user_email = Column(String, nullable=True, index=True)
    content_hash = Column(String, nullable=True, index=True)
    filename = Column(String, nullable=False)
    file_path = Column(String, nullable=True)
    cpf = Column(String, nullable=True, index=True)
    # Extraído de result_payload.patient_name para permitir busca server-side
    patient_name = Column(String, nullable=True, index=True)
    uploaded_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    exams_found = Column(ARRAY(String), nullable=True)
    exams_ocr = Column(ARRAY(String), nullable=True)
    exams_brnet = Column(ARRAY(String), nullable=True)
    validation_status = Column(String, nullable=False, default='pending')
    ocr_markdown = Column(Text, nullable=True)
    run_id = Column(String, nullable=True)
    result_payload = Column(Text, nullable=True)
    result_payload_compact = Column(Text, nullable=True)
    reviewed_by = Column(String, nullable=True, index=True)
    reviewed_at = Column(DateTime, nullable=True)
    approval_reason = Column(Text, nullable=True)
    rejection_reason = Column(Text, nullable=True)
    # Motivos estruturados da rejeição (migration 010): [{codigo, exame?}].
    # `rejection_reason` continua sendo o texto que a clínica lê; isto é o
    # que permite contar. NULL em tudo que foi rejeitado antes da migration.
    rejection_codes = Column(JSONB, nullable=True)
    confidence_score = Column(Float, nullable=True)
    quality_score = Column(Float, nullable=True)
    mandatory_coverage = Column(Float, nullable=True)
    # Cronometragem da tela de revisão (migration 004). NULL = revisão sem
    # instrumentação, nunca zero — consulta de BI precisa filtrar.
    review_opened_at = Column(DateTime, nullable=True)
    review_active_ms = Column(Integer, nullable=True)
    review_wall_ms = Column(Integer, nullable=True)
    review_open_count = Column(SmallInteger, nullable=True)
    # Quando o PDF saiu do disco para o arquivo morto no Drive (migration 007).
    # NULL = nunca arquivado. Escrito pelo job de arquivamento, não pela app;
    # é o que permite o endpoint de visualização responder "arquivado, peça a
    # recuperação" em vez de um 404 indistinguível de arquivo perdido por bug.
    archived_at = Column(DateTime, nullable=True)
    # Previsão de liberação do pedido no BRNET (migration 013), copiada de
    # `result_payload` a cada gravação por `previsao_liberacao_do_payload`.
    # Existe para o filtro da Checagem: ler do JSON custava 5s por consulta.
    # NULL = pedido sem previsão (12% dos documentos) ou anterior a jun/2026.
    data_previsao_liberacao = Column(Date, nullable=True)
    # Pedido de exame no BRNET (migration 015), copiado de `result_payload` a
    # cada gravação: é a chave da detecção de reenvio.
    pedido_exame_id = Column(BigInteger, nullable=True, index=True)
    # Documento já liberado de que este é reenvio; vem com
    # validation_status = 'reenvio' (app/services/reenvio_service.py).
    reenvio_de = Column(String, nullable=True, index=True)
    # 'medico' = enviado pelo médico na Conduta Médica (migration 026): sem Checagem, fora dos números das clínicas.
    # NULL = envio de clínica, como sempre.
    origem = Column(String(20), nullable=True)
    # Escolha do revisor ao aprovar: "Deseja encaminhar para análise médica" (migration 029). Só vale quando o ML
    # libera o documento: False = não vai ao médico. NULL = aprovado antes do checkbox, conta como encaminhado.
    encaminhar_medico = Column(Boolean, nullable=True)
    # Observação do revisor para o médico, escrita ao aprovar (migration 030). NULL = sem observação.
    observacao_encaminhamento = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class NotificationModel(Base):
    """Modelo SQLAlchemy para tabela Notification."""
    __tablename__ = "notifications"

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey('users.id'), nullable=True, index=True)
    user_email = Column(String, nullable=True, index=True)
    clinic_id = Column(String, ForeignKey('clinics.id'), nullable=True)
    document_id = Column(String, ForeignKey('documents.id'), nullable=True)
    type = Column(String, nullable=False)
    title = Column(String, nullable=False)
    message = Column(Text, nullable=False)
    variant = Column(String, nullable=True)
    action_url = Column(String, nullable=True)
    action_label = Column(String, nullable=True)
    metadata_json = Column(Text, nullable=True)
    read = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class AuditLogModel(Base):
    """Modelo SQLAlchemy para tabela AuditLog."""
    __tablename__ = "audit_logs"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=True)
    user_email = Column(String, nullable=True, index=True)
    user_role = Column(String, nullable=True)
    action = Column(String, nullable=False)
    resource = Column(String, nullable=True)
    resource_id = Column(String, nullable=True)
    method = Column(String, nullable=True)
    path = Column(String, nullable=True)
    status_code = Column(Integer, nullable=True)
    ip = Column(String, nullable=True)
    user_agent = Column(Text, nullable=True)
    request_id = Column(String, nullable=True, index=True)
    metadata_json = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class JobModel(Base):
    """Modelo SQLAlchemy para tabela Job (progresso assíncrono)."""
    __tablename__ = "jobs"

    id = Column(String, primary_key=True)
    job_type = Column(String, nullable=False)
    status = Column(String, nullable=False)
    progress = Column(Integer, nullable=False, default=0)
    current_step = Column(String, nullable=True)
    message = Column(Text, nullable=True)
    result_json = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    metadata_json = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


class RefreshTokenModel(Base):
    """Sessão de refresh token (rotação de uso único com detecção de reuso).

    Armazena apenas o hash SHA-256 do `jti` — nunca o token em si. Tokens da
    mesma cadeia de rotação compartilham `family_id`; reuso de um jti já
    rotacionado revoga a família inteira.
    """
    __tablename__ = "refresh_tokens"

    jti_hash = Column(String, primary_key=True)
    user_email = Column(String, nullable=False, index=True)
    family_id = Column(String, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    revoked_at = Column(DateTime, nullable=True)
    replaced_by_jti_hash = Column(String, nullable=True)


class UsuarioAcessoDashboardModel(Base):
    """Quem vê o dashboard de indicadores, decidido na gestão de usuários (STC-1333, 17/12/2026).

    O cargo Visualizador saiu: o dashboard é do Administrador (sempre) e do Gestor, que tem um checkbox "Ver o
    dashboard". Sem linha aqui o Gestor vê (padrão), e por isso não houve carga de dados no deploy. Tabela própria, e não coluna em `users`, de propósito: o construtor do banco lê `users` no import,
    antes do auto_migrate, e uma coluna nova no modelo quebraria a subida de toda base ainda sem ela. Sem chave
    estrangeira para não travar `users` ao criar a tabela.
    """
    __tablename__ = "usuarios_acesso_dashboard"

    user_id = Column(String, primary_key=True)
    ver = Column(Boolean, nullable=False)
    alterado_por = Column(String, nullable=True)
    alterado_em = Column(DateTime, nullable=False, default=datetime.utcnow)


class MaintenanceWindowModel(Base):
    """Janela operacional de manutenção da aplicação."""
    __tablename__ = "maintenance_windows"

    id = Column(String, primary_key=True)
    status = Column(String, nullable=False, default="scheduled", index=True)
    title = Column(String, nullable=False)
    message = Column(Text, nullable=False)
    starts_at = Column(DateTime, nullable=False, index=True)
    ends_at = Column(DateTime, nullable=True)
    eta = Column(String, nullable=True)
    created_by = Column(String, nullable=True)
    created_by_email = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    activated_at = Column(DateTime, nullable=True)
    cancelled_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


class ExamParentModel(Base):
    """
    Exame pai (canônico) do catálogo de similaridade.

    O pai é o nome pelo qual o BRNET pede o exame: a comparação do motor é
    sempre BRNET → OCR, então um pai que não seja nome do BRNET nunca aparece
    do lado esquerdo de um match. Daí a coluna `status`:

    - `ativo`      — nome confirmado no BRNET, vale como canônico;
    - `quarentena` — herdado do CSV sem correspondência no BRNET. Não serve de
      canônico, mas o nome continua valendo como vocabulário (ele alarga o
      portão de extração do OCR), então não é descartado.

    `is_external` é o antigo sufixo "(externo)" promovido a flag — ver
    `app.core.exam_normalize.separar_marcador_externo`.

    As colunas de embedding ficam nulas nesta fase: o painel só cataloga. A
    geração de vetor e a reconstrução do índice FAISS entram na fase seguinte.
    """
    __tablename__ = "exam_parents"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    name_normalized = Column(String, nullable=False, unique=True, index=True)
    # Id int64 no índice FAISS, derivado da UUID. Ver migrations/006.
    vector_id = Column(BigInteger, nullable=True, unique=True)
    status = Column(String, nullable=False, default="quarentena")
    is_external = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)
    source = Column(String, nullable=True)
    notes = Column(Text, nullable=True)
    # Reservado para a fase de lógica: vetor de 3072 dims (text-embedding-3-large).
    embedding = Column(LargeBinary, nullable=True)
    embedding_model = Column(String, nullable=True)
    embedding_generated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_by = Column(String, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    updated_by = Column(String, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('ativo', 'quarentena')",
            name="ck_exam_parents_status",
        ),
    )


class ExamVariationModel(Base):
    """
    Variação (sinônimo) de um exame pai.

    Árvore estrita: `name_normalized` é único no catálogo inteiro, ou seja uma
    variação pertence a exatamente um pai. Quando o CSV de origem manda o mesmo
    termo para dois pais, a linha não entra — vai para
    `exam_variation_conflicts` e espera decisão humana no painel.

    `occurrences` guarda quantas vezes o termo foi visto nos documentos, para
    ordenar a curadoria. Nulo = nunca medido (não é zero).
    """
    __tablename__ = "exam_variations"

    id = Column(String, primary_key=True)
    parent_id = Column(String, ForeignKey("exam_parents.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)
    name_normalized = Column(String, nullable=False, unique=True, index=True)
    # Id int64 no índice FAISS, derivado da UUID. Ver migrations/006.
    vector_id = Column(BigInteger, nullable=True, unique=True)
    is_active = Column(Boolean, nullable=False, default=True)
    source = Column(String, nullable=True)
    occurrences = Column(Integer, nullable=True)
    embedding = Column(LargeBinary, nullable=True)
    embedding_model = Column(String, nullable=True)
    embedding_generated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_by = Column(String, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    updated_by = Column(String, nullable=True)


class ExamVariationConflictModel(Base):
    """
    Variação que a importação não soube atribuir: o mesmo termo apareceu sob
    mais de um pai.

    Existe porque a alternativa era o importador escolher sozinho. São poucas
    e todas são pergunta de negócio ("chumbo sérico e chumbo sanguíneo são o
    mesmo exame?"), não defeito de dado — então param aqui e o painel pergunta.
    """
    __tablename__ = "exam_variation_conflicts"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    name_normalized = Column(String, nullable=False, index=True)
    candidate_parents = Column(ARRAY(String), nullable=False)
    source = Column(String, nullable=True)
    resolution = Column(String, nullable=True)
    resolved_parent_id = Column(String, ForeignKey("exam_parents.id", ondelete="SET NULL"), nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    resolved_by = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("name_normalized", name="uq_exam_variation_conflicts_name"),
        CheckConstraint(
            "resolution IS NULL OR resolution IN ('atribuida', 'descartada')",
            name="ck_exam_variation_conflicts_resolution",
        ),
    )


class DocumentFeedbackModel(Base):
    """
    Parecer humano sobre o resultado da IA em um documento (migration 008).

    Um parecer por documento — daí o unique em `document_id`: reabrir a
    checagem e responder de novo atualiza a linha, não empilha versões. O
    histórico de quem mudou o quê fica no `audit_logs`, escrito pelo
    middleware de logging, e não em uma tabela de eventos própria.

    A ausência de linha é o estado "não avaliado". Diferente da Triagem BR NET,
    que tem o status explícito `NAO_AVALIADO`, aqui o parecer é opcional: a
    maioria dos documentos legitimamente nunca terá feedback, e inventar uma
    linha vazia para cada um só inflaria a tabela e a consulta de acurácia.
    """
    __tablename__ = "document_feedbacks"

    id = Column(String, primary_key=True)
    document_id = Column(
        String, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    reviewed_by_id = Column(String, ForeignKey("users.id"), nullable=True)
    reviewed_by_email = Column(String, nullable=True, index=True)
    status = Column(String, nullable=False, index=True)
    # Categorias distintas de `issue_items`, derivadas no servidor. Redundante de
    # propósito: responde "quais motivos aparecem" sem desmontar o JSONB, e o
    # índice GIN abaixo torna o filtro por categoria barato.
    issue_categories = Column(ARRAY(String), nullable=False, default=list)
    # Pares (categoria, exame): o motivo e o exame em que ele aconteceu. Lista
    # plana, e não agrupada por categoria, porque a pergunta do painel é "quais
    # exames a IA mais erra" — com `jsonb_array_elements` isso vira um GROUP BY.
    issue_items = Column(JSONB, nullable=False, default=list)
    # Problemas do documento inteiro (nome, CPF, data, ilegibilidade): não há
    # exame a que amarrar, então ficam fora do `issue_items` — lá `exame` é
    # obrigatório justamente para não voltar a existir motivo solto.
    document_issues = Column(ARRAY(String), nullable=False, default=list)
    # Texto livre do revisor: pode conter nome/CPF de paciente. Não logar.
    notes = Column(Text, nullable=True)
    # A IA leu certo e a decisão mudou por algo fora do documento (migration
    # 010). Só num parecer IA_CORRETA; é o que o painel de acurácia lê para
    # contar a divergência como acerto. Códigos em `app.models.feedback`.
    motivo_externo = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        CheckConstraint(
            "status IN ('IA_CORRETA', 'IA_CORRETA_COM_AJUSTES', 'IA_INCORRETA')",
            name="ck_document_feedbacks_status",
        ),
    )


class CredenciadoAbordagemModel(Base):
    """
    Em que pé está a conversa com uma credenciada sem cadastro (migration 016).

    Uma linha por credenciada, chaveada pelo rótulo do BRNET — a API de
    monitoramento não manda id nem CNPJ. Mudar o status atualiza a linha; o
    histórico de quem mudou o quê fica no `audit_logs`, como no parecer da
    checagem. Sem linha = "Não abordada".
    """
    __tablename__ = "credenciado_abordagens"

    credenciado = Column(String, primary_key=True)
    status = Column(String, nullable=False, index=True)
    # Só na recusa. Texto livre sobre a clínica, não sobre paciente.
    motivo = Column(Text, nullable=True)
    atualizado_por_id = Column(String, ForeignKey("users.id"), nullable=True)
    atualizado_por_email = Column(String, nullable=True)
    # Gravado junto para a lista mostrar o autor sem juntar com `users`.
    atualizado_por_nome = Column(String, nullable=True)
    atualizado_em = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        CheckConstraint(
            "status IN ('NAO_ABORDADA', 'EM_CONTATO', 'AGUARDANDO_RETORNO', 'ACEITOU', 'RECUSOU')",
            name="ck_credenciado_abordagens_status",
        ),
    )


class FaixaNormalidadeModel(Base):
    """
    Ajuste da faixa de referência de um parâmetro de exame (migration 017).

    Os parâmetros e a faixa padrão estão no código
    (`app/services/normalidade_exames.py`); aqui fica só o que alguém mudou na
    tela. Sem linha = vale o padrão. Restaurar o padrão apaga a linha, e o
    histórico de quem mudou o quê fica no `audit_logs`.
    """
    __tablename__ = "faixas_normalidade"

    parametro = Column(String, primary_key=True)
    minimo = Column(Float, nullable=True)
    maximo = Column(Float, nullable=True)
    atualizado_por_id = Column(String, ForeignKey("users.id"), nullable=True)
    atualizado_por_email = Column(String, nullable=True)
    atualizado_por_nome = Column(String, nullable=True)
    atualizado_em = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        CheckConstraint("minimo IS NOT NULL OR maximo IS NOT NULL", name="ck_faixas_normalidade_limite"),
        CheckConstraint("minimo IS NULL OR maximo IS NULL OR minimo <= maximo", name="ck_faixas_normalidade_ordem"),
    )


class DocumentoLayoutModel(Base):
    """
    Posição de cada linha do OCR na página do PDF (migration 018).

    Uma linha por documento, só para os lidos pelo Textract. Fica fora de
    `documents` de propósito: são centenas de caixas por documento que só a
    checagem lê, ao abrir um documento, e a listagem não pode carregá-las.
    Formato do JSON em `app/services/layout_ocr.py`.
    """
    __tablename__ = "documento_layout"

    document_id = Column(String, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    layout = Column(JSONB, nullable=False)
    criado_em = Column(DateTime, nullable=False, default=datetime.utcnow)


class CondutaSugestaoModel(Base):
    """
    Cada chamada ao POST /prever do ml-exams (migration 020), com a resposta
    inteira ou a falha. Só recebe linhas novas. Abrir o documento de novo
    reaproveita a última resposta com as mesmas features (`features_hash`).
    Sem nome, CPF nem texto: as features são as que já saem para o ml-exams.
    """
    __tablename__ = "conduta_sugestoes"
    __table_args__ = (Index("ix_conduta_sugestoes_documento", "document_id", "criado_em"),)

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    document_id = Column(String, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    features_hash = Column(String(64), nullable=False)
    versao_features = Column(String, nullable=False)
    versao_modelo = Column(String, nullable=True)
    features = Column(JSONB, nullable=False)
    # none_as_null: a falha grava NULL do banco, não o `null` do JSON. Com o `null` do JSON, o filtro "tem
    # resposta" (IS NOT NULL) deixava a falha passar como resposta guardada e o documento nunca mais chamava o
    # ml-exams (10 casos na staging, 09/12/2026).
    resposta = Column(JSONB(none_as_null=True), nullable=True)
    status_http = Column(Integer, nullable=True)
    erro = Column(String, nullable=True)
    duracao_ms = Column(Integer, nullable=True)
    request_id = Column(String(64), nullable=True)
    criado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    # Contrato v2 (migration 023): o que foi mandado em casos[].particularidades, a versão das regras e de qual
    # empresa (e por qual sinal: cnpj, cnpj_texto, nome) o documento foi tomado. Sem empresa = Protocolo BR MED.
    particularidades = Column(JSONB, nullable=True)
    particularidades_versao = Column(String, nullable=True)
    empresa_id = Column(String, nullable=True)
    empresa_fonte = Column(String, nullable=True)
    # Contrato v6: features lidas pelas regras automáticas da empresa que se aplicam ao caso (nulo = protocolo).
    campos_regulados = Column(JSONB, nullable=True)
    # Contrato v6: regras da empresa sem condição automática que valem para o caso (nulo = protocolo).
    regras_manuais = Column(JSONB, nullable=True)


class CondutaCalculoModel(Base):
    """Entrada já calculada da conduta (migration 021): com o mesmo texto, extrator, exames e ficha, a abertura usa a
    sugestão apontada aqui sem remontar as features. Sem nome, CPF nem texto: só o hash."""
    __tablename__ = "conduta_calculos"

    document_id = Column(String, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    entrada_hash = Column(String(64), primary_key=True)
    sugestao_id = Column(BigInteger, ForeignKey("conduta_sugestoes.id", ondelete="CASCADE"), nullable=False)
    ficha_fonte = Column(String, nullable=True)
    criado_em = Column(DateTime, nullable=False, default=datetime.utcnow)


class DocumentoAlteracaoModel(Base):
    """Alterações do documento aprovado (migration 024): a tela do médico só lista o aprovado com alteração.
    Lista vazia = sem alteração (sai da tela); sem linha = ainda não calculado (continua na tela).
    Só nomes de exame e a situação, nunca valor, nome ou CPF (app/services/conduta/alteracao.py)."""
    __tablename__ = "documento_alteracoes"

    document_id = Column(String, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    alteracoes = Column(JSONB, nullable=False, default=list)
    versao = Column(String, nullable=False)
    calculado_em = Column(DateTime, nullable=False, default=datetime.utcnow)


class NormalidadeCorrecaoModel(Base):
    """Valor de laboratório corrigido pelo revisor na Checagem (migration 027): substitui o lido pelo OCR na Checagem,
    na tela do médico, na fila do médico e na conduta. A faixa continua a do laudo."""
    __tablename__ = "normalidade_correcoes"

    document_id = Column(String, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    parametro = Column(String, primary_key=True)
    valor = Column(Float, nullable=True)
    valor_lido = Column(String, nullable=True)
    # "normal": o revisor ajustou o alterado lido para normal (vale no lugar da situação pela faixa).
    situacao = Column(String, nullable=True)
    corrigido_por_id = Column(String, nullable=True)
    corrigido_por_email = Column(String, nullable=True)
    corrigido_em = Column(DateTime, nullable=False, default=datetime.utcnow)


class DocumentoCondutaMlModel(Base):
    """A conduta sugerida que vale para o documento: a do último cálculo da fila (migration 028). O ML_Exams roda logo
    após o envio da clínica (11/12/2026), e a Checagem mostra "Liberado pelo ML" e filtra por aqui, sem remontar as
    features documento a documento. A situação é a final do ProntuAI, depois das regras do contrato, não a resposta
    crua do modelo. Sem nome, CPF nem valor."""
    __tablename__ = "documento_conduta_ml"

    document_id = Column(String, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    # LIBERADO | LIBERADO_COM_ENCAMINHAMENTO | RETIDO | INAPTO; NULL = sem sugestão (ver motivo_sem_sugestao).
    situacao_aso = Column(String, nullable=True, index=True)
    motivo_sem_sugestao = Column(String, nullable=True)
    # reter_aso | inapto: a regra exige; o documento nunca conta como liberado pelo ML.
    acao_obrigatoria = Column(String, nullable=True)
    sugestao_id = Column(BigInteger, ForeignKey("conduta_sugestoes.id", ondelete="SET NULL"), nullable=True)
    calculado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    # Recálculo pedido (aprovação, correção de valor) depois de `calculado_em`: a conduta guardada é de antes do que o
    # revisor mudou, e a fila do médico espera o novo cálculo.
    recalculo_pedido_em = Column(DateTime, nullable=True)


class CondutaExibicaoModel(Base):
    """Cada vez que a tela Conduta Médica mostrou a sugestão (ou a falta dela) a alguém (migration 020)."""
    __tablename__ = "conduta_exibicoes"
    __table_args__ = (Index("ix_conduta_exibicoes_documento", "document_id", "exibido_em"),)

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    document_id = Column(String, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    sugestao_id = Column(BigInteger, ForeignKey("conduta_sugestoes.id", ondelete="SET NULL"), nullable=True)
    situacao_aso = Column(String, nullable=True)
    motivo_sem_sugestao = Column(String, nullable=True)
    confianca = Column(Float, nullable=True)
    versao_modelo = Column(String, nullable=True)
    user_id = Column(String, nullable=True)
    user_email = Column(String, nullable=True)
    exibido_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    # Exigência mostrada (reter_aso | inapto; contrato v3.1, migration 023): mudar a conduta exigida pede justificativa.
    acao_obrigatoria = Column(String, nullable=True)


class CondutaDecisaoModel(Base):
    """Cada decisão do médico na tela Conduta Médica, com a sugestão que ele viu (migration 020). A última vale.
    Desde a migration 028, também a do revisor que aprova sem encaminhar ao médico (`origem='checagem'`)."""
    __tablename__ = "conduta_decisoes"
    __table_args__ = (Index("ix_conduta_decisoes_documento", "document_id", "registrado_em"),)

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    document_id = Column(String, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    exibicao_id = Column(BigInteger, ForeignKey("conduta_exibicoes.id", ondelete="SET NULL"), nullable=True)
    sugestao_exibida = Column(Boolean, nullable=False)
    situacao_sugerida = Column(String, nullable=True)
    concordou_com_sugestao = Column(Boolean, nullable=True)
    situacao_final = Column(String, nullable=False)
    observacao = Column(Text, nullable=True)
    normalidade_final = Column(JSONB, nullable=False, default=list)
    versao_modelo = Column(String, nullable=True)
    decidido_em = Column(DateTime, nullable=False)
    user_id = Column(String, nullable=True)
    user_email = Column(String, nullable=True)
    registrado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    # Quem decidiu (migration 028): NULL = o médico; 'checagem' = o revisor aprovou sem encaminhar ao médico o
    # documento que o ML liberou (11/12/2026). Com decisão da Checagem, o documento não entra na fila do médico.
    origem = Column(String, nullable=True)


# Tipos de exame aceitos em `conduta_regras_empresa.tipos_exame` (o CHECK da migration 022).
TIPOS_EXAME_CONDUTA = ("Admissional", "Periódico", "Mudança de risco", "Retorno ao trabalho", "Demissional")


class CondutaEmpresaModel(Base):
    """Empresa com regras de conduta próprias (migration 022). Carga inicial: artifact "Conduta ASO por Empresa"."""
    __tablename__ = "conduta_empresas"

    id = Column(String, primary_key=True)
    nome = Column(String, nullable=False)
    # Como a empresa chama o ASO retido ("Inapto", "Pendente"); nulo quando o documento dela não diz.
    termo_reter = Column(String, nullable=True)
    ativo = Column(Boolean, nullable=False, default=True)
    criado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    atualizado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    atualizado_por_email = Column(String, nullable=True)
    # Identificação do documento (migration 023): raízes de 8 dígitos do CNPJ e nomes no ASO (reserva).
    cnpj_raizes = Column(ARRAY(String), nullable=True)
    nomes_documento = Column(ARRAY(String), nullable=True)


class CondutaRegraEmpresaModel(Base):
    """
    Regra de conduta de uma empresa para um exame e uma alteração (migration 022).

    Booleano nulo = a empresa não define, e o médico decide; não é o mesmo que "não". `tipos_exame` nulo vale para
    todos os tipos. Nada se apaga: desativar é `ativo = false`, e o antes/depois fica em
    `conduta_regras_historico`.
    """
    __tablename__ = "conduta_regras_empresa"
    __table_args__ = (
        Index("ix_conduta_regras_empresa_ordem", "empresa_id", "ordem"),
        CheckConstraint(
            "tipos_exame IS NULL OR tipos_exame <@ ARRAY['Admissional', 'Periódico', 'Mudança de risco', "
            "'Retorno ao trabalho', 'Demissional']::VARCHAR[]",
            name="ck_conduta_regras_tipos_exame",
        ),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    empresa_id = Column(String, ForeignKey("conduta_empresas.id", ondelete="RESTRICT"), nullable=False)
    ordem = Column(Integer, nullable=False)
    exame = Column(String, nullable=False)
    alteracao = Column(Text, nullable=False)
    reter_aso = Column(Boolean, nullable=True)
    encaminhar = Column(Boolean, nullable=True)
    comunicado = Column(Boolean, nullable=True)
    avaliar_individualmente = Column(Boolean, nullable=True)
    referencia = Column(Text, nullable=True)
    observacao = Column(Text, nullable=True)
    tipos_exame = Column(ARRAY(String), nullable=True)
    escopo = Column(String, nullable=True)
    termo = Column(String, nullable=True)
    ativo = Column(Boolean, nullable=False, default=True)
    criado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    criado_por_email = Column(String, nullable=True)
    atualizado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    atualizado_por_email = Column(String, nullable=True)
    # Migration 023: a regra em condição sobre as features (condicao_regra.py); nula = não avaliada sozinha.
    # `none_as_null`: None grava NULL do SQL, não o `null` do JSON (15/12/2026). Em prod a tabela nasceu já com a
    # coluna, a carga da 022 gravou `null` nas 370 regras e a carga da 023 (raízes de CNPJ e condições) se achou
    # aplicada: nenhum documento era ligado à empresa, e tudo caía no Protocolo BR MED.
    condicao = Column(JSONB(none_as_null=True), nullable=True)
    # Atividades críticas a que a regra se limita (nr_33, nr_35, ...); nula = qualquer.
    atividades = Column(ARRAY(String), nullable=True)
    # Migration 025: na regra manual, as features do achado que ela cobre (nula = pelo nome do exame, como antes;
    # lista vazia = só alerta, sem campo). Contrato v6, regras_manuais[].campos.
    campos_manuais = Column(ARRAY(String), nullable=True)


class CondutaObsEmpresaModel(Base):
    """Observação geral de conduta de uma empresa (migration 022)."""
    __tablename__ = "conduta_obs_empresa"
    __table_args__ = (Index("ix_conduta_obs_empresa_ordem", "empresa_id", "ordem"),)

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    empresa_id = Column(String, ForeignKey("conduta_empresas.id", ondelete="RESTRICT"), nullable=False)
    ordem = Column(Integer, nullable=False)
    texto = Column(Text, nullable=False)
    ativo = Column(Boolean, nullable=False, default=True)
    criado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    criado_por_email = Column(String, nullable=True)
    atualizado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    atualizado_por_email = Column(String, nullable=True)


class CondutaProtocoloFluxoModel(Base):
    """Fluxo do protocolo BR MED (migration 022). Desligado = deixa de travar o liberar do modelo no ml-exams."""
    __tablename__ = "conduta_protocolo_fluxos"

    id = Column(String, primary_key=True)
    nome = Column(String, nullable=False)
    descricao = Column(Text, nullable=True)
    ordem = Column(Integer, nullable=False)
    ligado = Column(Boolean, nullable=False, default=True)
    atualizado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    atualizado_por_email = Column(String, nullable=True)


class CondutaProtocoloParametroModel(Base):
    """Limite numérico do protocolo BR MED (migration 022), mandado ao ml-exams no POST /prever. `padrao` é o valor
    da versão 08/01/2026; `minimo`/`maximo` só barram digitação absurda."""
    __tablename__ = "conduta_protocolo_parametros"
    __table_args__ = (
        CheckConstraint("valor BETWEEN minimo AND maximo", name="ck_conduta_protocolo_parametros_faixa"),
    )

    chave = Column(String, primary_key=True)
    fluxo_id = Column(String, ForeignKey("conduta_protocolo_fluxos.id", ondelete="RESTRICT"), nullable=False)
    ordem = Column(Integer, nullable=False)
    rotulo = Column(Text, nullable=False)
    unidade = Column(String, nullable=True)
    valor = Column(Float, nullable=False)
    padrao = Column(Float, nullable=False)
    minimo = Column(Float, nullable=False)
    maximo = Column(Float, nullable=False)
    atualizado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    atualizado_por_email = Column(String, nullable=True)


class CondutaRegrasHistoricoModel(Base):
    """Cada mudança nas regras de conduta, com o registro inteiro antes e depois (migration 022). Só linhas novas."""
    __tablename__ = "conduta_regras_historico"
    __table_args__ = (
        Index("ix_conduta_regras_historico_registro", "entidade", "registro_id", "alterado_em"),
        Index("ix_conduta_regras_historico_empresa", "empresa_id", "alterado_em"),
        CheckConstraint(
            "entidade IN ('empresa', 'regra', 'observacao', 'protocolo', 'protocolo_fluxo', 'protocolo_parametro')",
            name="ck_conduta_regras_historico_entidade",
        ),
        CheckConstraint(
            "acao IN ('carga', 'criar', 'editar', 'desativar', 'reativar')", name="ck_conduta_regras_historico_acao",
        ),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    entidade = Column(String, nullable=False)
    registro_id = Column(String, nullable=False)
    empresa_id = Column(String, nullable=False)
    acao = Column(String, nullable=False)
    antes = Column(JSONB, nullable=True)
    depois = Column(JSONB, nullable=True)
    user_id = Column(String, nullable=True)
    user_email = Column(String, nullable=True)
    user_nome = Column(String, nullable=True)
    alterado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
