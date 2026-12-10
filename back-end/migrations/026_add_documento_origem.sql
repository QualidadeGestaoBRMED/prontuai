-- Documento enviado pelo médico na Conduta Médica (10/12/2026).
--
-- O médico envia o PDF pelo mesmo fluxo da clínica (OCR, BRNET, comparação), mas o documento não passa pela
-- Checagem: cai direto na lista da Conduta Médica. Ele não é envio de clínica e não entra nos números das clínicas.
--
-- documents.origem
--   nula      envio de clínica (ou de gestor), como sempre
--   'medico'  enviado pelo médico: só aparece na fila `medico`; Pendentes, Checagem e Histórico não o listam
--
-- documents.clinic_id deixa de ser obrigatório: o envio do médico não é de nenhuma clínica. Sem clínica, o
-- documento já fica fora do dashboard (JOIN clinics) e da detecção de reenvio (que procura na mesma clínica).

BEGIN;

ALTER TABLE documents ADD COLUMN IF NOT EXISTS origem VARCHAR(20);
ALTER TABLE documents ALTER COLUMN clinic_id DROP NOT NULL;

CREATE INDEX IF NOT EXISTS ix_documents_origem ON documents (origem) WHERE origem IS NOT NULL;

COMMENT ON COLUMN documents.origem IS
    'Quem originou o documento fora do envio da clínica: medico = enviado na Conduta Médica, sem Checagem';

COMMIT;
