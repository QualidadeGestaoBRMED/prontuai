"""DDL do startup só roda quando falta (17/12/2026).

Com um pg_dump rodando, `ALTER TABLE users ADD COLUMN IF NOT EXISTS` esperava o
dump inteiro e todo SELECT em users entrava na fila atrás dele. O catálogo é
consultado antes, e o DDL só roda (com lock_timeout) quando falta de fato.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:
    PYTHONPATH=back-end pytest back-end/tests/test_ddl_startup_sem_lock.py -q --noconftest
"""
from app.core.database_postgres import executar_ddl_idempotente


class _Resultado:
    def __init__(self, valor):
        self.valor = valor

    def scalar(self):
        return self.valor


class ConexaoFalsa:
    """Responde às consultas de catálogo com o que `existe` diz e grava o resto."""

    def __init__(self, existe: bool):
        self.existe = existe
        self.executados: list[str] = []

    def execute(self, sql, params=None):
        texto = " ".join(str(sql).split())
        if "information_schema.columns" in texto or "FROM pg_enum" in texto:
            return _Resultado(1 if self.existe else None)
        if "to_regclass" in texto:
            return _Resultado("idx" if self.existe else None)
        self.executados.append(texto)
        return _Resultado(None)


def test_coluna_que_ja_existe_nao_roda_alter():
    conexao = ConexaoFalsa(existe=True)
    rodou = executar_ddl_idempotente(conexao, "ALTER TABLE users ADD COLUMN IF NOT EXISTS roles VARCHAR[]")
    assert rodou is False
    assert conexao.executados == []


def test_coluna_que_falta_roda_com_lock_timeout_antes():
    conexao = ConexaoFalsa(existe=False)
    rodou = executar_ddl_idempotente(conexao, "ALTER TABLE users ADD COLUMN IF NOT EXISTS roles VARCHAR[]")
    assert rodou is True
    assert conexao.executados[0].startswith("SET LOCAL lock_timeout")
    assert conexao.executados[1] == "ALTER TABLE users ADD COLUMN IF NOT EXISTS roles VARCHAR[]"


def test_indice_que_ja_existe_nao_roda_create_index():
    conexao = ConexaoFalsa(existe=True)
    sql = "CREATE INDEX IF NOT EXISTS idx_documents_archived_at ON documents(archived_at) WHERE archived_at IS NOT NULL"
    assert executar_ddl_idempotente(conexao, sql) is False
    assert conexao.executados == []


def test_valor_de_enum_em_autocommit_nao_usa_set_local():
    conexao = ConexaoFalsa(existe=False)
    rodou = executar_ddl_idempotente(conexao, "ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'MEDICO'", em_transacao=False)
    assert rodou is True
    assert conexao.executados == ["ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'MEDICO'"]


def test_valor_de_enum_que_ja_existe_nao_roda():
    conexao = ConexaoFalsa(existe=True)
    assert executar_ddl_idempotente(conexao, "ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'MEDICO'", em_transacao=False) is False
    assert conexao.executados == []
