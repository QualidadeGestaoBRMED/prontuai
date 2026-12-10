-- Correção do revisor na Checagem (10/12/2026): o valor de laboratório que o OCR leu errado e/ou a situação ajustada
-- para normal. Substitui o lido na Checagem, na tela do médico, na fila do médico e na conduta
-- (normalidade_exames.corrigir); a faixa continua a do laudo. Uma linha por parâmetro do documento; sem valor nem
-- situação, a linha sai e volta o lido.
--
-- `Base.metadata.create_all()` roda antes do auto_migrate(); este arquivo é para bases já de pé (IF NOT EXISTS), e
-- os ALTER cobrem a tabela criada antes da coluna `situacao`.

BEGIN;

CREATE TABLE IF NOT EXISTS normalidade_correcoes (
    document_id VARCHAR NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    parametro VARCHAR NOT NULL,
    valor DOUBLE PRECISION,
    valor_lido VARCHAR,
    situacao VARCHAR,
    corrigido_por_id VARCHAR,
    corrigido_por_email VARCHAR,
    corrigido_em TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (document_id, parametro)
);
ALTER TABLE normalidade_correcoes ALTER COLUMN valor DROP NOT NULL;
ALTER TABLE normalidade_correcoes ADD COLUMN IF NOT EXISTS situacao VARCHAR;

COMMENT ON TABLE normalidade_correcoes IS 'Valor de laboratório corrigido ou situação ajustada pelo revisor na Checagem; substitui o lido pelo OCR';

COMMIT;
