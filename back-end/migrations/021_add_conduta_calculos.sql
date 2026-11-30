-- Conduta sugerida: o resultado de cada entrada já calculada, para a abertura do documento não remontar as features
-- (nem chamar o 4o mini) quando nada mudou. `entrada_hash` cobre texto do OCR, extrator, exames e opção da ficha
-- (app/services/conduta/conduta_sugerida.py::hash_entrada). A trilha da migration 020 não muda.
--
-- `Base.metadata.create_all()` roda antes do auto_migrate(); este arquivo é para bases já de pé (IF NOT EXISTS).

BEGIN;

CREATE TABLE IF NOT EXISTS conduta_calculos (
    document_id VARCHAR NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    entrada_hash VARCHAR(64) NOT NULL,
    sugestao_id BIGINT NOT NULL REFERENCES conduta_sugestoes(id) ON DELETE CASCADE,
    ficha_fonte VARCHAR,
    criado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (document_id, entrada_hash)
);

COMMENT ON TABLE conduta_calculos IS 'Entrada já calculada da conduta sugerida e a sugestão que a respondeu; só hash, sem dado do documento';

COMMIT;
