-- Particularidades da conduta por empresa (STC-1246): o ProntuAI identifica a empresa do documento, aplica as regras
-- dela (ou o Protocolo BR MED, quando o documento não é de nenhuma; empresa cadastrada nunca usa o protocolo) e manda ao ml-exams só o que não libera
-- (contrato v2, casos[].particularidades).
--
-- conduta_empresas
--   cnpj_raizes         raízes (8 dígitos) do CNPJ da empresa no ASO/voucher; a identificação mais firme.
--   nomes_documento     nomes como aparecem no ASO, só usados numa linha com rótulo de empresa (reserva).
-- conduta_regras_empresa
--   condicao            a regra traduzida em condição sobre as features do documento (condicao_regra.py). Nula =
--                       a regra não é avaliada automaticamente (o texto continua na tela para o médico).
--   atividades          atividades críticas a que a regra se limita (nr_33, nr_35, ...); nula = qualquer.
-- conduta_sugestoes
--   particularidades, particularidades_versao, empresa_id, empresa_fonte: o que foi mandado ao ml-exams e por quê.
--
-- A carga das raízes, nomes e condições NÃO está aqui: vem de 023_particularidades_empresa.json, gravada por
-- app/services/conduta/particularidades.py só quando nenhuma empresa tem raiz e nenhuma regra tem condição, para
-- nunca passar por cima do que alguém ajustou.

BEGIN;

ALTER TABLE conduta_empresas ADD COLUMN IF NOT EXISTS cnpj_raizes VARCHAR[];
ALTER TABLE conduta_empresas ADD COLUMN IF NOT EXISTS nomes_documento VARCHAR[];

ALTER TABLE conduta_regras_empresa ADD COLUMN IF NOT EXISTS condicao JSONB;
ALTER TABLE conduta_regras_empresa ADD COLUMN IF NOT EXISTS atividades VARCHAR[];

ALTER TABLE conduta_sugestoes ADD COLUMN IF NOT EXISTS particularidades JSONB;
ALTER TABLE conduta_sugestoes ADD COLUMN IF NOT EXISTS particularidades_versao VARCHAR;
ALTER TABLE conduta_sugestoes ADD COLUMN IF NOT EXISTS empresa_id VARCHAR;
ALTER TABLE conduta_sugestoes ADD COLUMN IF NOT EXISTS empresa_fonte VARCHAR;

COMMENT ON COLUMN conduta_empresas.cnpj_raizes IS 'Raízes (8 dígitos) do CNPJ da empresa no ASO/voucher; STC-1246';
COMMENT ON COLUMN conduta_regras_empresa.condicao IS 'Regra traduzida em condição sobre as features do documento; nula = não avaliada';
COMMENT ON COLUMN conduta_sugestoes.particularidades IS 'Particularidades mandadas ao ml-exams (contrato v2)';

COMMIT;
