"""Cargo MEDICO (STC-1240).

**O que trava.** O médico usa a tela Conduta Médica e ajusta as regras de conduta por empresa, e por isso lê
documento de todas as clínicas. Ele NÃO aprova nem rejeita na Checagem, NÃO entra na gestão e NÃO edita o
catálogo de exames. E o papel principal precisa seguir a precedência: o CHECKER + MEDICO continua CHECKER, ou a
revisão dele some da acurácia do dashboard; o MEDICO + SENDER fica MEDICO, como o CURATOR, porque lê documento.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:

    PYTHONPATH=back-end pytest back-end/tests/test_cargo_medico.py -q --noconftest
"""
import pytest
from fastapi import HTTPException

from app.models.user import CARGOS_CONTIDOS, GLOBAL_READ_ROLES, UserRole
from tests.test_multiplos_cargos import BancoFalso, _passa, carregar, criar, usuario

A, M, CH, CU, ME, S, V = (UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.CURATOR,
                          UserRole.MEDICO, UserRole.SENDER, UserRole.VIEWER)

ADMIN = usuario("admin", A)
GESTOR = usuario("gestor", M)


@pytest.mark.parametrize("papeis, principal", [
    ([ME], ME),
    ([ME, CH], CH),     # revisão do CHECKER continua contando no dashboard
    ([ME, CU], CU),
    ([S, ME], ME),      # lê documento de todas as clínicas: não cai no recorte do SENDER
    ([V, ME], ME),
])
def test_principal_segue_a_precedencia(papeis, principal):
    assert usuario("u", *papeis).role == principal


def test_medico_le_documento_de_todas_as_clinicas():
    assert ME in GLOBAL_READ_ROLES


def test_medico_usa_a_conduta_e_nada_alem(monkeypatch):
    auth = carregar(monkeypatch, BancoFalso(), "app.core.auth")
    medico = usuario("u", ME)
    assert _passa(auth, medico, auth.CONDUTA_ROLES)
    assert _passa(auth, medico, auth.DOCUMENT_ROLES)
    assert not _passa(auth, medico, (CH, A, M))          # aprovar/rejeitar na Checagem
    assert not _passa(auth, medico, (A, CU))             # catálogo de exames
    assert not _passa(auth, medico, (A, M))              # gestão
    from app.models.user import pode_ver_dashboard
    assert not pode_ver_dashboard(medico)                # dashboard só com o checkbox (STC-1333)
    assert not _passa(auth, medico, (S, A, M))           # envio


def test_conduta_e_de_admin_e_medico(monkeypatch):
    """O Gestor saiu da Conduta Médica na STC-1333 (17/12/2026)."""
    auth = carregar(monkeypatch, BancoFalso(), "app.core.auth")
    assert set(auth.CONDUTA_ROLES) == {A, ME}
    for outro in (M, CH, CU, S, V):
        assert not _passa(auth, usuario("u", outro), auth.CONDUTA_ROLES)


def test_gestor_nao_contem_o_medico():
    """Desde a STC-1333 o Gestor não acessa a Conduta Médica; o ADMIN continua contendo tudo."""
    assert ME not in CARGOS_CONTIDOS[M]
    assert ME in CARGOS_CONTIDOS[A]


def test_gestor_nao_atribui_medico(monkeypatch):
    """Como o CURATOR e o VIEWER, o cargo de médico é atribuído só pelo ADMIN."""
    from fastapi import HTTPException

    users = carregar(monkeypatch, BancoFalso(), "app.api.v1.users")
    with pytest.raises(HTTPException) as exc:
        criar(users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": ["MEDICO"]}, GESTOR)
    assert exc.value.status_code == 403


def test_admin_cria_medico_sem_clinica(monkeypatch):
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    criar(users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": ["MEDICO"]}, ADMIN)
    assert banco.criado["roles"] == [ME]
    assert banco.criado["clinic_id"] is None


def test_medico_e_checker_nao_somam_mais(monkeypatch):
    """Um cargo por usuário desde a STC-1333 (17/12/2026); não havia Médico com outro cargo em produção."""
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    with pytest.raises(HTTPException) as exc:
        criar(users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": ["MEDICO", "CHECKER"]}, ADMIN)
    assert exc.value.status_code == 400
    assert banco.criado is None
