-- Regras de conduta por empresa (STC-1240): as particularidades de cada cliente que estavam só no artifact
-- "Conduta ASO por Empresa", da Saúde. Para cada exame e alteração, a empresa diz se retém o ASO, se encaminha,
-- se manda comunicado e em quais tipos de exame a regra vale.
--
-- O protocolo BR MED ("Empresas com coordenação BR MED", versão 08/01/2026) é lógica e mora no ml-exams
-- (exam/protocolo_brmed.py), como trava do liberar. O que a coordenação médica ajusta nele fica aqui:
-- quais fluxos travam (conduta_protocolo_fluxos) e os limites numéricos (conduta_protocolo_parametros), que o
-- ProntuAI manda em cada POST /prever.
--
-- As cargas iniciais NÃO estão aqui: vêm de 022_regras_conduta_empresa.json e 022_protocolo_brmed.json, gravadas
-- por app/services/conduta/regras_empresa.py e protocolo_brmed.py depois desta migração, e só quando as tabelas
-- estão vazias, para nunca passar por cima do que alguém ajustou na tela.
--
-- Campo booleano nulo = a regra da empresa não define (o médico decide); não é o mesmo que "não".
-- Nada se apaga: desativar é `ativo = false`, e cada mudança fica em conduta_regras_historico com o antes e
-- o depois.
--
-- `Base.metadata.create_all()` roda antes do auto_migrate() e cria as tabelas numa base nova; este arquivo
-- existe para bases já de pé, e por isso tudo aqui é IF NOT EXISTS.

BEGIN;

CREATE TABLE IF NOT EXISTS conduta_empresas (
    id VARCHAR PRIMARY KEY,
    nome VARCHAR NOT NULL,
    -- Como a empresa chama o ASO retido: "Inapto" ou "Pendente". Nulo quando o documento dela não diz.
    termo_reter VARCHAR,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_por_email VARCHAR
);

CREATE TABLE IF NOT EXISTS conduta_regras_empresa (
    id BIGSERIAL PRIMARY KEY,
    empresa_id VARCHAR NOT NULL REFERENCES conduta_empresas(id) ON DELETE RESTRICT,
    ordem INTEGER NOT NULL,
    exame VARCHAR NOT NULL,
    alteracao TEXT NOT NULL,
    reter_aso BOOLEAN,
    encaminhar BOOLEAN,
    comunicado BOOLEAN,
    avaliar_individualmente BOOLEAN,
    referencia TEXT,
    observacao TEXT,
    -- Nulo = vale para todos os tipos de exame.
    tipos_exame VARCHAR[],
    -- Atividade a que a regra se limita (ex.: "NR-33/NR-35"); nulo = qualquer atividade.
    escopo VARCHAR,
    -- Termo próprio da regra quando difere do da empresa (ex.: "Não liberar").
    termo VARCHAR,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    criado_por_email VARCHAR,
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_por_email VARCHAR,
    CONSTRAINT ck_conduta_regras_tipos_exame CHECK (
        tipos_exame IS NULL OR tipos_exame <@ ARRAY[
            'Admissional', 'Periódico', 'Mudança de risco', 'Retorno ao trabalho', 'Demissional'
        ]::VARCHAR[]
    )
);
CREATE INDEX IF NOT EXISTS ix_conduta_regras_empresa_ordem ON conduta_regras_empresa (empresa_id, ordem);

CREATE TABLE IF NOT EXISTS conduta_obs_empresa (
    id BIGSERIAL PRIMARY KEY,
    empresa_id VARCHAR NOT NULL REFERENCES conduta_empresas(id) ON DELETE RESTRICT,
    ordem INTEGER NOT NULL,
    texto TEXT NOT NULL,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    criado_por_email VARCHAR,
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_por_email VARCHAR
);
CREATE INDEX IF NOT EXISTS ix_conduta_obs_empresa_ordem ON conduta_obs_empresa (empresa_id, ordem);

-- Fluxos do protocolo BR MED. Desligado = o fluxo deixa de travar o liberar do modelo.
CREATE TABLE IF NOT EXISTS conduta_protocolo_fluxos (
    id VARCHAR PRIMARY KEY,
    nome VARCHAR NOT NULL,
    descricao TEXT,
    ordem INTEGER NOT NULL,
    ligado BOOLEAN NOT NULL DEFAULT TRUE,
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_por_email VARCHAR
);

-- Limites numéricos do protocolo BR MED. `padrao` é o valor do protocolo de 08/01/2026 (o mesmo do ml-exams);
-- `minimo`/`maximo` só barram digitação absurda, não são regra médica.
CREATE TABLE IF NOT EXISTS conduta_protocolo_parametros (
    chave VARCHAR PRIMARY KEY,
    fluxo_id VARCHAR NOT NULL REFERENCES conduta_protocolo_fluxos(id) ON DELETE RESTRICT,
    ordem INTEGER NOT NULL,
    rotulo TEXT NOT NULL,
    unidade VARCHAR,
    valor DOUBLE PRECISION NOT NULL,
    padrao DOUBLE PRECISION NOT NULL,
    minimo DOUBLE PRECISION NOT NULL,
    maximo DOUBLE PRECISION NOT NULL,
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_por_email VARCHAR,
    CONSTRAINT ck_conduta_protocolo_parametros_faixa CHECK (valor BETWEEN minimo AND maximo)
);

-- Cada mudança feita pela tela (ou pela carga inicial), com o registro inteiro antes e depois. Só recebe linhas
-- novas. O protocolo BR MED entra com empresa_id 'brmed'.
CREATE TABLE IF NOT EXISTS conduta_regras_historico (
    id BIGSERIAL PRIMARY KEY,
    entidade VARCHAR NOT NULL,
    registro_id VARCHAR NOT NULL,
    empresa_id VARCHAR NOT NULL,
    acao VARCHAR NOT NULL,
    antes JSONB,
    depois JSONB,
    user_id VARCHAR,
    user_email VARCHAR,
    user_nome VARCHAR,
    alterado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_conduta_regras_historico_entidade CHECK (
        entidade IN ('empresa', 'regra', 'observacao', 'protocolo', 'protocolo_fluxo', 'protocolo_parametro')
    ),
    CONSTRAINT ck_conduta_regras_historico_acao CHECK (acao IN ('carga', 'criar', 'editar', 'desativar', 'reativar'))
);
CREATE INDEX IF NOT EXISTS ix_conduta_regras_historico_registro
    ON conduta_regras_historico (entidade, registro_id, alterado_em);
CREATE INDEX IF NOT EXISTS ix_conduta_regras_historico_empresa ON conduta_regras_historico (empresa_id, alterado_em);

COMMENT ON TABLE conduta_empresas IS 'Empresas com regras de conduta próprias (artifact Conduta ASO por Empresa); STC-1240';
COMMENT ON TABLE conduta_regras_empresa IS 'Regra de conduta por exame e alteração de cada empresa; booleano nulo = a empresa não define';
COMMENT ON TABLE conduta_obs_empresa IS 'Observações gerais de conduta de cada empresa';
COMMENT ON TABLE conduta_protocolo_fluxos IS 'Fluxos do protocolo BR MED que travam o liberar do modelo; STC-1240';
COMMENT ON TABLE conduta_protocolo_parametros IS 'Limites do protocolo BR MED ajustados pela coordenação médica, enviados ao ml-exams';
COMMENT ON TABLE conduta_regras_historico IS 'Cada mudança nas regras de conduta, com o registro antes e depois';

COMMIT;
