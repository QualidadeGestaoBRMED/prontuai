-- "Deseja encaminhar para análise médica" no modal de aprovação da Checagem (11/12/2026).
--
-- O ML_Exams volta a rodar só depois da aprovação, sempre. A escolha do revisor fica aqui e só vale quando o ML libera
-- o documento (LIBERADO, sem regra que exija reter): marcado vai ao médico, desmarcado não. O que o ML não libera vai
-- ao médico pela regra de sempre (com alteração), marcado ou não.
--
-- NULL = aprovado antes do checkbox (ou por caminho que não manda a escolha): conta como encaminhado, como era.
--
-- `Base.metadata.create_all()` roda antes do auto_migrate(); este arquivo é para bases já de pé (IF NOT EXISTS).

BEGIN;

ALTER TABLE documents ADD COLUMN IF NOT EXISTS encaminhar_medico BOOLEAN;

COMMENT ON COLUMN documents.encaminhar_medico IS 'Escolha do revisor ao aprovar: encaminhar à Conduta Médica se o ML liberar. NULL = de antes do checkbox, conta como encaminhado';

COMMIT;
