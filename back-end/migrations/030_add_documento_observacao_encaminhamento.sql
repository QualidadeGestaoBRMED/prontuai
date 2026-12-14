-- Observação do revisor para o médico, no "Deseja encaminhar para análise médica?" da aprovação na Checagem
-- (14/12/2026). Aparece na Revisão do ASO da Conduta Médica.
--
-- Texto livre do revisor: não vai para log nem para a OpenAI. NULL = sem observação (ou aprovado antes do campo).
--
-- `Base.metadata.create_all()` roda antes do auto_migrate(); este arquivo é para bases já de pé (IF NOT EXISTS).

BEGIN;

ALTER TABLE documents ADD COLUMN IF NOT EXISTS observacao_encaminhamento TEXT;

COMMENT ON COLUMN documents.observacao_encaminhamento IS 'Observação do revisor para o médico, escrita ao aprovar na Checagem. NULL = sem observação';

COMMIT;
