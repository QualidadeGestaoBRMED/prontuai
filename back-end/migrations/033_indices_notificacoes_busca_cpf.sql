-- 033: índices que faltavam na produção (STC-1368, 21/12/2026).
--
-- Notificações: a tabela só tinha a chave primária. Os `index=True` do modelo
-- nunca viraram índice porque a tabela é anterior ao create_all, que não cria
-- índice em tabela que já existe. A lista do sino (`list_notifications`, por
-- usuário, mais recentes primeiro) varria as 66 mil linhas a cada chamada; com
-- a tabela passando de 32 MB (¼ do shared_buffers) a varredura saiu da memória
-- do banco e as leituras de disco foram de 0,5 para 25 GB por dia (17/12).
--
-- Busca das listas (Histórico, Pendentes, Checagem): `ILIKE '%termo%'` em CPF,
-- nome do paciente, arquivo e e-mail de quem enviou não usa índice btree.
-- Trigram (pg_trgm) atende ao ILIKE com curinga dos dois lados. O usuário do
-- banco da produção é superusuário, então a extensão nasce aqui; sem permissão,
-- o bloco só avisa e a busca continua como antes (varredura).
--
-- CPF: `idx_documents_cpf` (migration 001) e `ix_documents_cpf` (modelo) são o
-- mesmo índice. Fica o do modelo.
--
-- Sem CONCURRENTLY: o runner executa o arquivo numa transação. Medido na cópia
-- de 14/12: menos de 2 s no total, com escrita travada nessas duas tabelas só
-- durante a criação, no startup.

BEGIN;

CREATE INDEX IF NOT EXISTS idx_notifications_user_created
  ON notifications (user_id, created_at DESC);

-- Limpeza do sino por clínica (mark_all/clear sem usuário) e a purga por data.
CREATE INDEX IF NOT EXISTS idx_notifications_created_at
  ON notifications (created_at);

DROP INDEX IF EXISTS idx_documents_cpf;

DO $$
BEGIN
  BEGIN
    CREATE EXTENSION IF NOT EXISTS pg_trgm;
  EXCEPTION WHEN insufficient_privilege OR undefined_file THEN
    RAISE NOTICE 'pg_trgm indisponível (%): busca das listas segue sem índice', SQLERRM;
    RETURN;
  END;
  EXECUTE 'CREATE INDEX IF NOT EXISTS idx_documents_busca_cpf_trgm ON documents USING gin (cpf gin_trgm_ops)';
  EXECUTE 'CREATE INDEX IF NOT EXISTS idx_documents_busca_paciente_trgm ON documents USING gin (patient_name gin_trgm_ops)';
  EXECUTE 'CREATE INDEX IF NOT EXISTS idx_documents_busca_arquivo_trgm ON documents USING gin (filename gin_trgm_ops)';
  EXECUTE 'CREATE INDEX IF NOT EXISTS idx_documents_busca_email_trgm ON documents USING gin (uploaded_by_user_email gin_trgm_ops)';
END
$$;

COMMIT;
