-- Conduta Médica: o médico só recebe o documento aprovado COM alteração (04/12/2026).
-- Calculado na aprovação da Checagem (app/services/conduta/alteracao.py) e, para os já aprovados,
-- por back-end/scripts/calcular_alteracoes_medico.py. Lista vazia = sem alteração, o documento sai da
-- tela do médico; sem linha = ainda não calculado, ele continua aparecendo.
-- Só nomes de exame e a situação ("Audiometria: alterado"), nunca valor, nome ou CPF.
--
-- `Base.metadata.create_all()` roda antes do auto_migrate(); este arquivo é para bases já de pé (IF NOT EXISTS).

BEGIN;

CREATE TABLE IF NOT EXISTS documento_alteracoes (
    document_id VARCHAR PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    alteracoes JSONB NOT NULL DEFAULT '[]'::jsonb,
    versao VARCHAR NOT NULL,
    calculado_em TIMESTAMP NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE documento_alteracoes IS 'Alterações do documento aprovado (exame fora da faixa ou qualitativo alterado); vazia = fora da tela do médico';

COMMIT;
