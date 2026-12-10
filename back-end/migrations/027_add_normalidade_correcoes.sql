-- Valor de laboratório corrigido pelo revisor na Checagem (10/12/2026). O valor corrigido substitui o lido na
-- Checagem, na tela do médico, na fila do médico e na conduta (normalidade_exames.corrigir); a faixa continua a do
-- laudo. Um valor por parâmetro do documento; apagar a linha volta ao valor lido.
--
-- `Base.metadata.create_all()` roda antes do auto_migrate(); este arquivo é para bases já de pé (IF NOT EXISTS).

BEGIN;

CREATE TABLE IF NOT EXISTS normalidade_correcoes (
    document_id VARCHAR NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    parametro VARCHAR NOT NULL,
    valor DOUBLE PRECISION NOT NULL,
    valor_lido VARCHAR,
    corrigido_por_id VARCHAR,
    corrigido_por_email VARCHAR,
    corrigido_em TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (document_id, parametro)
);

COMMENT ON TABLE normalidade_correcoes IS 'Valor de laboratório corrigido pelo revisor na Checagem; substitui o lido pelo OCR';

COMMIT;
