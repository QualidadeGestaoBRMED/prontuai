-- ML_Exams logo após o envio e "Aprovar sem encaminhar ao médico" na Checagem (11/12/2026).
--
-- documento_conduta_ml: a conduta sugerida que vale para o documento (a do último cálculo da fila), para a Checagem
-- mostrar "Liberado pelo ML" e filtrar sem remontar as features documento a documento. A situação é a final do
-- ProntuAI (depois das regras do contrato: exame previsto ausente nunca libera, regra que exige reter), não a resposta
-- crua do modelo. Sem nome, CPF nem valor.
--
-- conduta_decisoes.origem: quem decidiu. NULL = o médico na Conduta Médica; 'checagem' = o revisor aprovou sem
-- encaminhar ao médico o documento que o ML liberou. Com decisão da Checagem, o documento não entra na fila do médico.
--
-- `Base.metadata.create_all()` roda antes do auto_migrate(); este arquivo é para bases já de pé (IF NOT EXISTS).

BEGIN;

CREATE TABLE IF NOT EXISTS documento_conduta_ml (
    document_id VARCHAR PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    situacao_aso VARCHAR,
    motivo_sem_sugestao VARCHAR,
    acao_obrigatoria VARCHAR,
    sugestao_id BIGINT REFERENCES conduta_sugestoes(id) ON DELETE SET NULL,
    calculado_em TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_documento_conduta_ml_situacao ON documento_conduta_ml (situacao_aso);
-- Recálculo pedido (aprovação, correção de valor) e ainda não terminado: a fila do médico espera, para o médico não
-- ver a sugestão de antes do que o revisor mudou.
ALTER TABLE documento_conduta_ml ADD COLUMN IF NOT EXISTS recalculo_pedido_em TIMESTAMP;

ALTER TABLE conduta_decisoes ADD COLUMN IF NOT EXISTS origem VARCHAR;

COMMENT ON TABLE documento_conduta_ml IS 'Conduta sugerida que vale para o documento (último cálculo da fila), para a Checagem; sem dado pessoal';
COMMENT ON COLUMN conduta_decisoes.origem IS 'Quem decidiu: NULL = médico na Conduta Médica; checagem = revisor aprovando sem encaminhar ao médico o documento liberado pelo ML';

COMMIT;
