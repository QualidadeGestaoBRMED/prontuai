"""Regras de conduta por empresa (STC-1240, migration 022): carga inicial e validação, sem banco.

**O que trava.** A carga do artifact "Conduta ASO por Empresa" entra inteira (6 empresas, 370 regras, 28
observações) e passa pelas mesmas validações da tela; o campo que a empresa não define continua nulo, nunca vira
"não"; e a tela não grava tipo de exame inventado nem lista vazia de tipos.

O caminho com banco (carga só com a tabela vazia, histórico com antes e depois, desativar sem apagar) foi
exercitado num Postgres de verdade ao criar a migration; aqui fica o que roda sem DATABASE_URL:

    PYTHONPATH=back-end pytest back-end/tests/test_regras_conduta_empresa.py -q --noconftest
"""
from collections import Counter

import pytest

from app.core.db.models import TIPOS_EXAME_CONDUTA
from app.services.conduta import regras_empresa as r


@pytest.fixture(scope="module")
def semente():
    return r.ler_semente()


def test_carga_do_artifact_entra_inteira(semente):
    r.validar_semente(semente)
    assert len(semente["empresas"]) == 6
    assert Counter(x["empresa_id"] for x in semente["regras"]) == {
        "modec": 157, "ogmo": 69, "prio": 77, "light": 26, "ikm": 34, "cmat": 7,
    }
    assert len(semente["obs_gerais"]) == 28


def test_carga_mantem_o_nao_define(semente):
    """Booleano vazio no artifact é "a empresa não define": continua nulo, não vira "não"."""
    encaminhar = Counter(x["encaminhar"] for x in semente["regras"])
    assert encaminhar[None] == 153
    assert encaminhar[False] == 54


def test_carga_so_tem_tipos_de_exame_conhecidos(semente):
    for regra in semente["regras"]:
        assert regra["tipos_exame"] is None or set(regra["tipos_exame"]) <= set(TIPOS_EXAME_CONDUTA)


def test_termo_de_reter_por_empresa(semente):
    termos = {e["id"]: e["termo_reter"] for e in semente["empresas"]}
    assert termos["prio"] == "Pendente"
    assert termos["modec"] is None   # o artifact não informa
    assert {termos[k] for k in ("ogmo", "light", "ikm", "cmat")} == {"Inapto"}


@pytest.mark.parametrize("tipos, esperado", [
    (["Periódico", "Admissional"], ["Admissional", "Periódico"]),   # ordem canônica
    (list(TIPOS_EXAME_CONDUTA), None),                               # todos = vale para todos
    (None, None),
])
def test_tipos_de_exame_normalizados(tipos, esperado):
    assert r._normalizar_regra({"tipos_exame": tipos})["tipos_exame"] == esperado


@pytest.mark.parametrize("dados", [
    {"tipos_exame": []},
    {"tipos_exame": ["Outro"]},
    {"exame": "   "},
    {"alteracao": None},
    {"reter_aso": "sim"},
    {"campo_inventado": 1},
])
def test_dado_invalido_e_recusado(dados):
    with pytest.raises(r.RegraInvalida):
        r._normalizar_regra(dados)


def test_texto_vazio_vira_nulo():
    assert r._normalizar_regra({"referencia": "  ", "observacao": " x "}) == {"referencia": None, "observacao": "x"}


def test_id_da_empresa_estavel():
    assert r.id_da_empresa("Petrobrás S.A.") == "petrobras-s-a"
    assert r.id_da_empresa("Concremat (CMAT)") == "concremat-cmat"


def test_condicao_nula_grava_null_do_sql():
    """None na condição grava NULL do SQL, não o `null` do JSON (15/12/2026). Com o `null` do JSON, a carga da 022 em
    prod deixou as 370 regras "com condição" para o SQL, e a carga da 023 (raízes de CNPJ e condições) nunca rodou."""
    from app.core.db.models import CondutaRegraEmpresaModel

    assert CondutaRegraEmpresaModel.__table__.c.condicao.type.none_as_null is True
