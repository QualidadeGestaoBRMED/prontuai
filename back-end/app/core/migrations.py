"""
Auto-migration system - Executa migrações automaticamente no startup.
"""
import os
import logging
from typing import Optional

logger = logging.getLogger(__name__)


def check_if_migration_needed() -> tuple[bool, list[str]]:
    """
    Verifica quais migrações são necessárias checando colunas específicas.

    Returns:
        (needs_migration, migrations_to_run): tupla indicando se precisa migrar
        e lista de arquivos de migração a executar
    """
    import psycopg2

    try:
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            logger.info("DATABASE_URL não configurado - pulando verificação de migração")
            return False, []

        # Conectar ao banco para verificar colunas
        conn = psycopg2.connect(database_url)
        cursor = conn.cursor()

        migrations_needed = []

        # Verificar migration 001: clinic_id em users
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='users' AND column_name='clinic_id'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 001 necessária: coluna clinic_id não existe")
            migrations_needed.append("001_add_multi_tenant.sql")

        # Verificar migration 002: cnpj em clinics
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='clinics' AND column_name='cnpj'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 002 necessária: coluna cnpj não existe")
            migrations_needed.append("002_update_clinic_fields.sql")

        # Verificar migration 004: review_active_ms em documents
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='documents' AND column_name='review_active_ms'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 004 necessária: coluna review_active_ms não existe")
            migrations_needed.append("004_add_review_timing.sql")

        # Verificar migration 005: tabelas do catálogo de exames
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='exam_parents'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 005 necessária: tabela exam_parents não existe")
            migrations_needed.append("005_add_exam_catalog.sql")

        # Verificar migration 006: vector_id no catálogo de exames
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='exam_parents' AND column_name='vector_id'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 006 necessária: coluna vector_id não existe")
            migrations_needed.append("006_add_exam_vector_id.sql")

        # Verificar migration 007: archived_at em documents
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='documents' AND column_name='archived_at'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 007 necessária: coluna archived_at não existe")
            migrations_needed.append("007_add_archived_at.sql")

        # Verificar migration 008: tabela de feedback da checagem
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='document_feedbacks'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 008 necessária: tabela document_feedbacks não existe")
            migrations_needed.append("008_add_document_feedback.sql")

        # Verificar migration 009: índices das listagens paginadas de documentos.
        # Única checagem que olha pg_indexes e não information_schema.columns:
        # a migration não cria coluna nenhuma, só índice. Basta conferir um dos
        # três — eles nascem e morrem juntos, no mesmo arquivo.
        cursor.execute("""
            SELECT indexname
            FROM pg_indexes
            WHERE tablename='documents' AND indexname='idx_documents_uploaded_at'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 009 necessária: índice idx_documents_uploaded_at não existe")
            migrations_needed.append("009_add_documents_list_indexes.sql")

        # Verificar migration 010: motivos estruturados da rejeição
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='documents' AND column_name='rejection_codes'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 010 necessária: coluna rejection_codes não existe")
            migrations_needed.append("010_add_rejection_codes.sql")

        # Verificar migration 011: motivo externo no parecer da checagem
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='document_feedbacks' AND column_name='motivo_externo'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 011 necessária: coluna motivo_externo não existe")
            migrations_needed.append("011_add_feedback_motivo_externo.sql")

        # Verificar migration 012: mais de um cargo por usuário
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='users' AND column_name='roles'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 012 necessária: coluna roles não existe")
            migrations_needed.append("012_add_user_roles.sql")

        # Verificar migration 013: previsão de liberação como coluna
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='documents' AND column_name='data_previsao_liberacao'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 013 necessária: coluna data_previsao_liberacao não existe")
            migrations_needed.append("013_add_data_previsao_liberacao.sql")

        # Verificar migration 014: vínculo da clínica com o credenciado do BRNET
        # e e-mail da clínica. Confere as duas colunas: o dev recebeu a 014
        # antes de a coluna email entrar nela, e os ADD COLUMN IF NOT EXISTS
        # tornam a reexecução segura.
        cursor.execute("""
            SELECT count(*)
            FROM information_schema.columns
            WHERE table_name='clinics' AND column_name IN ('brnet_id', 'email')
        """)
        if cursor.fetchone()[0] < 2:
            logger.warning("⚠️  Migration 014 necessária: coluna brnet_id ou email não existe em clinics")
            migrations_needed.append("014_add_clinic_brnet_id.sql")

        # Verificar migration 015: reenvio de prontuário já liberado.
        cursor.execute("""
            SELECT count(*)
            FROM information_schema.columns
            WHERE table_name='documents' AND column_name IN ('pedido_exame_id', 'reenvio_de')
        """)
        if cursor.fetchone()[0] < 2:
            logger.warning("⚠️  Migration 015 necessária: coluna pedido_exame_id ou reenvio_de não existe")
            migrations_needed.append("015_add_document_reenvio.sql")

        # Verificar migration 016: status de abordagem das credenciadas sem cadastro
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='credenciado_abordagens'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 016 necessária: tabela credenciado_abordagens não existe")
            migrations_needed.append("016_add_credenciado_abordagens.sql")

        # Verificar migration 017: ajuste das faixas de referência da normalidade
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='faixas_normalidade'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 017 necessária: tabela faixas_normalidade não existe")
            migrations_needed.append("017_add_faixas_normalidade.sql")

        # Verificar migration 018: posição das linhas do OCR no PDF
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='documento_layout'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 018 necessária: tabela documento_layout não existe")
            migrations_needed.append("018_add_documento_layout.sql")

        # Verificar migration 019: regras de identificação de exame (STC-1052).
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='exam_report_rules'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 019 necessária: tabela exam_report_rules não existe")
            migrations_needed.append("019_add_exam_report_rules.sql")

        # Verificar migration 020: trilha da conduta sugerida (resposta do ml-exams, exibição, decisão).
        cursor.execute("""
            SELECT count(*)
            FROM information_schema.tables
            WHERE table_name IN ('conduta_sugestoes', 'conduta_exibicoes', 'conduta_decisoes')
        """)
        if cursor.fetchone()[0] < 3:
            logger.warning("⚠️  Migration 020 necessária: tabelas da conduta sugerida não existem")
            migrations_needed.append("020_add_conduta_sugestoes.sql")

        # Verificar migration 021: cálculo da conduta guardado por entrada (não relê o documento a cada abertura).
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='conduta_calculos'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 021 necessária: tabela conduta_calculos não existe")
            migrations_needed.append("021_add_conduta_calculos.sql")

        # Verificar migration 022: regras de conduta por empresa, editáveis na tela (STC-1240).
        cursor.execute("""
            SELECT count(*)
            FROM information_schema.tables
            WHERE table_name IN (
                'conduta_empresas', 'conduta_regras_empresa', 'conduta_obs_empresa', 'conduta_regras_historico',
                'conduta_protocolo_fluxos', 'conduta_protocolo_parametros'
            )
        """)
        if cursor.fetchone()[0] < 6:
            logger.warning("⚠️  Migration 022 necessária: tabelas das regras de conduta (empresas e protocolo BR MED) não existem")
            migrations_needed.append("022_add_regras_conduta_empresa.sql")

        # Verificar migration 023: empresa do documento e particularidades da conduta (STC-1246).
        cursor.execute("""
            SELECT count(*)
            FROM information_schema.columns
            WHERE (table_name='conduta_empresas' AND column_name IN ('cnpj_raizes', 'nomes_documento'))
               OR (table_name='conduta_regras_empresa' AND column_name IN ('condicao', 'atividades'))
               OR (table_name='conduta_sugestoes' AND column_name IN (
                   'particularidades', 'particularidades_versao', 'empresa_id', 'empresa_fonte',
                   'campos_regulados', 'regras_manuais'))
               OR (table_name='conduta_exibicoes' AND column_name = 'acao_obrigatoria')
        """)
        if cursor.fetchone()[0] < 11:
            logger.warning("⚠️  Migration 023 necessária: colunas da empresa do documento e das particularidades não existem")
            migrations_needed.append("023_add_particularidades_empresa.sql")

        # Verificar migration 024: alterações do documento aprovado (a tela do médico só lista o com alteração).
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='documento_alteracoes'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 024 necessária: tabela documento_alteracoes não existe")
            migrations_needed.append("024_add_documento_alteracoes.sql")

        # Verificar migration 025: achado da regra manual (critério estruturado nas regras de conduta, 09/12/2026).
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='conduta_regras_empresa' AND column_name='campos_manuais'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 025 necessária: coluna campos_manuais das regras de conduta não existe")
            migrations_needed.append("025_add_campos_manuais_regras.sql")

        # Verificar migration 026: documento enviado pelo médico, sem Checagem e sem clínica (10/12/2026).
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='documents' AND column_name='origem'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 026 necessária: coluna origem de documents não existe")
            migrations_needed.append("026_add_documento_origem.sql")

        # Verificar migration 027: valor corrigido e situação ajustada pelo revisor na Checagem (10/12/2026).
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='normalidade_correcoes' AND column_name='situacao'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 027 necessária: coluna situacao de normalidade_correcoes não existe")
            migrations_needed.append("027_add_normalidade_correcoes.sql")

        # Verificar migration 028: conduta do ML na Checagem e decisão do revisor que aprova sem encaminhar (11/12/2026).
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE (table_name='conduta_decisoes' AND column_name='origem')
               OR (table_name='documento_conduta_ml' AND column_name='recalculo_pedido_em')
        """)
        if len(cursor.fetchall()) < 2:
            logger.warning("⚠️  Migration 028 necessária: coluna origem de conduta_decisoes ou recalculo_pedido_em de "
                           "documento_conduta_ml não existe")
            migrations_needed.append("028_conduta_ml_na_checagem.sql")

        # Verificar migration 029: escolha do revisor de encaminhar à análise médica o documento que o ML liberar.
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='documents' AND column_name='encaminhar_medico'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 029 necessária: coluna encaminhar_medico de documents não existe")
            migrations_needed.append("029_add_documento_encaminhar_medico.sql")

        # Verificar migration 030: observação do revisor para o médico, escrita ao aprovar na Checagem.
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name='documents' AND column_name='observacao_encaminhamento'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 030 necessária: coluna observacao_encaminhamento de documents não existe")
            migrations_needed.append("030_add_documento_observacao_encaminhamento.sql")

        # Verificar migration 031: cargas incrementais das regras de exame (15/12/2026).
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='exam_report_rule_loads'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 031 necessária: tabela exam_report_rule_loads não existe")
            migrations_needed.append("031_add_cargas_regras_exames.sql")

        # Verificar migration 032: gestor com ou sem o dashboard (STC-1333, 17/12/2026).
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_name='usuarios_acesso_dashboard'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 032 necessária: tabela usuarios_acesso_dashboard não existe")
            migrations_needed.append("032_add_usuarios_acesso_dashboard.sql")

        # Verificar migration 033: índices das notificações, da busca das listas e o CPF duplicado (STC-1368).
        # Como a 009, olha pg_indexes. O índice do sino é o que sempre nasce: o trigram depende do pg_trgm.
        cursor.execute("""
            SELECT indexname
            FROM pg_indexes
            WHERE tablename='notifications' AND indexname='idx_notifications_user_created'
        """)
        if not cursor.fetchone():
            logger.warning("⚠️  Migration 033 necessária: índice idx_notifications_user_created não existe")
            migrations_needed.append("033_indices_notificacoes_busca_cpf.sql")

        cursor.close()
        conn.close()

        if not migrations_needed:
            logger.info("✓ Banco de dados já migrado (todas as colunas existem)")
            return False, []

        return True, migrations_needed

    except Exception as e:
        logger.error(f"Erro ao verificar migração: {e}")
        return False, []


def run_migration(migration_files: list[str]) -> bool:
    """
    Executa as migrações SQL necessárias em sequência.

    Args:
        migration_files: Lista de arquivos de migração a executar

    Returns:
        True se todas as migrações executadas com sucesso, False caso contrário
    """
    import psycopg2

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        logger.error("DATABASE_URL não configurado")
        return False

    if not migration_files:
        logger.info("Nenhuma migração para executar")
        return True

    logger.info(f"🔄 Executando {len(migration_files)} migração(ões)...")

    try:
        # Conectar ao banco
        conn = psycopg2.connect(database_url)
        conn.autocommit = False
        cursor = conn.cursor()

        # Executar cada migration em sequência
        for migration_file in migration_files:
            migration_path = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                "migrations",
                migration_file
            )

            if not os.path.exists(migration_path):
                logger.error(f"Arquivo de migração não encontrado: {migration_path}")
                conn.rollback()
                conn.close()
                return False

            logger.info(f"📜 Executando: {migration_file}")

            with open(migration_path, "r") as f:
                sql_script = f.read()

            cursor.execute(sql_script)
            conn.commit()

            logger.info(f"✅ {migration_file} executada com sucesso!")

        cursor.close()
        conn.close()

        logger.info("✅ Todas as migrações executadas com sucesso!")
        return True

    except Exception as e:
        logger.exception(f"❌ Erro ao executar migração: {e}")
        if 'conn' in locals():
            conn.rollback()
            conn.close()
        return False


def run_data_migration() -> bool:
    """
    Migra dados existentes (usuários para clínica padrão).

    Returns:
        True se migração de dados executada com sucesso
    """
    try:
        from app.core.database_postgres import PostgresUserDatabase
        from app.models.user import UserRole

        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            logger.error("DATABASE_URL não configurado")
            return False

        user_db = PostgresUserDatabase(database_url)

        logger.info("🔄 Migrando dados existentes...")

        # 1. Criar clínica padrão
        default_clinic_name = "Grupo BRMED - Legado"

        existing_clinic = user_db.get_clinic_by_name(default_clinic_name)

        if existing_clinic:
            logger.info(f"✓ Clínica padrão já existe: {existing_clinic.id}")
            default_clinic_id = existing_clinic.id
        else:
            default_clinic = user_db.create_clinic(
                name=default_clinic_name
            )
            default_clinic_id = default_clinic.id
            logger.info(f"✓ Clínica padrão criada: {default_clinic_id}")

        # 2. Migrar usuários SENDER
        all_users = user_db.get_all_users()
        senders_updated = 0

        for user in all_users:
            # Pular se já tem clinic_id
            if user.clinic_id:
                continue

            # Associar SENDER à clínica padrão
            if user.tem_papel(UserRole.SENDER):
                user_db.update_user(
                    user_id=user.id,
                    clinic_id=default_clinic_id
                )
                senders_updated += 1
                logger.info(f"  ✓ SENDER {user.email} associado à clínica padrão")

        logger.info(f"✅ Migração de dados concluída: {senders_updated} SENDERs migrados")
        return True

    except Exception as e:
        logger.exception(f"❌ Erro ao migrar dados: {e}")
        return False


def semear_regras_de_exame() -> bool:
    """
    Grava a carga inicial das regras de identificação de exame (migração 019)
    quando a tabela existe e está vazia. Roda em todo startup: é só um COUNT
    quando já há regras, e cobre a tabela criada por fora (create_all) sem a
    carga. Regra desativada no painel continua na tabela, então nada é
    regravado por cima da curadoria. Depois, as cargas incrementais (031) que
    o banco ainda não recebeu, cada uma uma vez só.
    """
    import psycopg2

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        return False
    conn = None
    try:
        conn = psycopg2.connect(database_url)
        cursor = conn.cursor()
        cursor.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_name='exam_report_rules'"
        )
        existe = cursor.fetchone() is not None
        cursor.close()
        if not existe:
            return False
        from app.services import regras_identificacao

        gravadas = regras_identificacao.semear_se_vazio(conn)
        # Cargas incrementais (031) por cima da carga inicial, uma vez por banco.
        cursor = conn.cursor()
        cursor.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_name='exam_report_rule_loads'"
        )
        tem_cargas = cursor.fetchone() is not None
        cursor.close()
        if tem_cargas:
            gravadas += regras_identificacao.aplicar_cargas(conn)
        if gravadas:
            regras_identificacao.invalidar()
        return True
    except Exception as e:
        logger.exception(f"❌ Erro ao gravar a carga inicial das regras de exame: {e}")
        if conn is not None:
            conn.rollback()
        return False
    finally:
        if conn is not None:
            conn.close()


def semear_regras_de_conduta() -> bool:
    """
    Grava as cargas iniciais da migração 022 quando as tabelas existem e estão
    vazias: regras de conduta por empresa e ajustes do protocolo BR MED, cada uma
    por conta própria; depois a da 023 (raízes de CNPJ e condições das regras). Roda em todo startup, como a das regras de exame: é só um
    COUNT quando já há dados, e nada do que foi ajustado na tela é regravado.
    """
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        return False
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.orm import Session

    engine = create_engine(database_url, hide_parameters=True)
    try:
        if not inspect(engine).has_table("conduta_empresas"):
            return False
        from app.services.conduta import protocolo_brmed, regras_empresa

        with Session(engine) as session:
            regras_empresa.semear_se_vazio(session)
        if inspect(engine).has_table("conduta_protocolo_parametros"):
            with Session(engine) as session:
                protocolo_brmed.semear_se_vazio(session)
        # Raízes de CNPJ, nomes e condições das regras (023), por cima da carga da 022.
        colunas = {c["name"] for c in inspect(engine).get_columns("conduta_regras_empresa")}
        if "condicao" in colunas:
            from app.services.conduta import particularidades

            with Session(engine) as session:
                particularidades.semear_se_vazio(session)
        return True
    except Exception as e:
        logger.exception(f"❌ Erro ao gravar a carga inicial das regras de conduta: {e}")
        return False
    finally:
        engine.dispose()


def auto_migrate():
    """
    Função principal - executa migração automaticamente se necessário.
    Chamada no startup da aplicação.
    """
    logger.info("=" * 60)
    logger.info("VERIFICANDO MIGRAÇÕES DO BANCO DE DADOS")
    logger.info("=" * 60)

    # 1. Verificar se migração é necessária
    needs_migration, migration_files = check_if_migration_needed()

    if not needs_migration:
        logger.info("Nenhuma migração necessária - banco já atualizado")
        semear_regras_de_exame()
        semear_regras_de_conduta()
        return

    # 2. Executar migrações SQL
    logger.info(f"Migração necessária detectada! {len(migration_files)} arquivo(s) a executar")

    if not run_migration(migration_files):
        logger.error("Falha ao executar migração SQL - aplicação pode não funcionar corretamente")
        return

    # Carga inicial das regras de exame (019). Fora do SQL porque ela vem do
    # JSON que o teste de regressão também lê.
    semear_regras_de_exame()
    # Carga inicial das regras de conduta por empresa (022), do JSON da migração.
    semear_regras_de_conduta()

    # 3. Migrar dados existentes (somente se migration 001 foi executada)
    if "001_add_multi_tenant.sql" in migration_files:
        if not run_data_migration():
            logger.warning("Falha ao migrar dados existentes - verifique manualmente")
            return

    logger.info("=" * 60)
    logger.info("✅ AUTO-MIGRAÇÃO CONCLUÍDA COM SUCESSO")
    logger.info("=" * 60)
