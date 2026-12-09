-- Critério estruturado nas regras de conduta por empresa (09/12/2026).
--
-- A tela de regras passa a montar o critério (a `condicao` da 023) por seleção, e a referência vira o texto gerado
-- dele. A regra sem critério é manual: o médico confere no laudo. Esta coluna diz qual achado ela cobre, para o
-- alerta só aparecer quando aquele achado existe (contrato v6 do ml-exams, regras_manuais[].campos).
--
-- conduta_regras_empresa.campos_manuais
--   nula        o achado sai do nome do exame, como antes (particularidades.campos_da_regra_manual)
--   vazia       só alerta, a regra não tem campo que o ProntuAI leia
--   lista       as features do achado (ex.: audiometria__tipo, audiometria__lado)
--
-- Só nomes de campo; nada do paciente.

BEGIN;

ALTER TABLE conduta_regras_empresa ADD COLUMN IF NOT EXISTS campos_manuais VARCHAR[];

COMMENT ON COLUMN conduta_regras_empresa.campos_manuais IS
    'Regra manual: features do achado que ela cobre; nula = pelo nome do exame, vazia = só alerta';

COMMIT;
