-- Gestor com ou sem o dashboard de indicadores (STC-1333, 17/12/2026). O cargo Visualizador saiu: o dashboard é
-- só do Administrador (sempre) e do Gestor, que vê por padrão e pode ficar sem pelo checkbox "Ver o dashboard" da
-- gestão de usuários. Sem linha aqui vale o padrão (vê), então nenhum gestor perde acesso no deploy.
--
-- Tabela própria, e não coluna em `users`: o construtor do banco lê `users` no import, antes do auto_migrate, e
-- uma coluna nova no modelo quebraria a subida. Sem chave estrangeira, para não travar `users` ao criar.
--
-- `Base.metadata.create_all()` roda antes do auto_migrate(); este arquivo é para bases já de pé (IF NOT EXISTS).

BEGIN;

CREATE TABLE IF NOT EXISTS usuarios_acesso_dashboard (
    user_id       VARCHAR PRIMARY KEY,
    ver           BOOLEAN NOT NULL,
    alterado_por  VARCHAR,
    alterado_em   TIMESTAMP NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE usuarios_acesso_dashboard IS 'Checkbox "Ver o dashboard" do Gestor. Sem linha = vê (padrão)';

COMMIT;
