-- Cargas incrementais das regras de identificação de exame (15/12/2026).
--
-- A carga da 019 só semeia a tabela vazia: regra nova ou ajuste depois dela não
-- chegava aos bancos já semeados (dev, staging, produção). Cada carga é um JSON
-- em migrations/ (lista em regras_identificacao.CARGAS), aplicado uma vez por
-- banco no startup; esta tabela guarda quais já entraram, para a carga não
-- voltar por cima de um ajuste feito depois.
--
-- Idempotente (IF NOT EXISTS).

BEGIN;

CREATE TABLE IF NOT EXISTS exam_report_rule_loads (
    name        VARCHAR PRIMARY KEY,
    applied_at  TIMESTAMP NOT NULL DEFAULT NOW(),
    rules       INTEGER NOT NULL DEFAULT 0
);

COMMIT;
