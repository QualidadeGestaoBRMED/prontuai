"""Cargo AUDITOR (STC-1374).

**O que trava.** O Auditor vê tudo o que o ADMIN vê e não altera nada. A leitura passa por toda guarda de
papel; a escrita é recusada no `get_current_user`, antes da guarda da rota, para que uma rota nova de
escrita já nasça fechada para ele. Só ficam de fora o `/auth/verify` e as próprias notificações, que não
mudam dado do sistema. E só o ADMIN atribui o cargo: ele vê mais do que o Gestor.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:

    PYTHONPATH=back-end pytest back-end/tests/test_cargo_auditor.py -q --noconftest
"""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Request

from app.models.user import CARGOS_CONTIDOS, GLOBAL_READ_ROLES, UserRole, pode_ver_dashboard, somente_leitura
from tests.test_multiplos_cargos import BancoFalso, carregar, criar, usuario

A, M, CH, CU, ME, AU, S = (UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.CURATOR,
                           UserRole.MEDICO, UserRole.AUDITOR, UserRole.SENDER)

AUDITOR = usuario("auditor", AU)


class BancoComEmail(BancoFalso):
    def get_user_by_email(self, email):
        return next((u for u in self.usuarios.values() if u.email == email), None)


def requisicao(metodo, caminho):
    return Request({"type": "http", "method": metodo, "path": caminho, "headers": [], "query_string": b""})


def guarda(auth, user, permitidos, metodo="GET", caminho="/v1/qualquer"):
    try:
        auth._exigir_papel(requisicao(metodo, caminho), user, permitidos, "negado")
        return True
    except HTTPException as exc:
        assert exc.status_code == 403
        return False


def usuario_do_token(auth, banco, user, metodo, caminho):
    token = auth.create_access_token({"sub": user.email, "role": user.role.value, "name": user.name})
    credenciais = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    return asyncio.run(auth.get_current_user(requisicao(metodo, caminho), credenciais))


def test_auditor_le_de_todas_as_clinicas_e_ve_o_dashboard():
    assert AU in GLOBAL_READ_ROLES
    assert pode_ver_dashboard(AUDITOR)
    assert AUDITOR.role == AU
    assert somente_leitura(AUDITOR)


@pytest.mark.parametrize("permitidos", [(A,), (A, M), (A, CU), (CH, A, M), (A, ME), (S, A, M)])
def test_auditor_passa_por_toda_guarda_numa_leitura(monkeypatch, permitidos):
    auth = carregar(monkeypatch, BancoFalso(), "app.core.auth")
    assert guarda(auth, AUDITOR, permitidos, "GET")


@pytest.mark.parametrize("metodo", ["POST", "PATCH", "PUT", "DELETE"])
def test_guarda_recusa_a_escrita_do_auditor(monkeypatch, metodo):
    auth = carregar(monkeypatch, BancoFalso(), "app.core.auth")
    assert not guarda(auth, AUDITOR, (CH, A, M), metodo)


@pytest.mark.parametrize("metodo, caminho", [
    ("PATCH", "/v1/documents/doc-1"),        # aprovar/rejeitar
    ("PUT", "/v1/feedback/doc-1"),           # parecer
    ("POST", "/v1/users"),
    ("DELETE", "/v1/exams/variations/v-1"),
    ("POST", "/v1/upload-token"),
    ("POST", "/v1/notificationsx"),          # prefixo parecido não vale
])
def test_token_do_auditor_nao_escreve_em_rota_nenhuma(monkeypatch, metodo, caminho):
    banco = BancoComEmail([AUDITOR])
    auth = carregar(monkeypatch, banco, "app.core.auth")
    with pytest.raises(HTTPException) as exc:
        usuario_do_token(auth, banco, AUDITOR, metodo, caminho)
    assert exc.value.status_code == 403


@pytest.mark.parametrize("metodo, caminho", [
    ("GET", "/v1/documents"),
    ("GET", "/v1/audit-logs"),
    ("POST", "/v1/auth/verify"),
    ("POST", "/v1/notifications"),
    ("POST", "/v1/notifications/n-1/read"),
])
def test_token_do_auditor_le_e_cuida_das_proprias_notificacoes(monkeypatch, metodo, caminho):
    banco = BancoComEmail([AUDITOR])
    auth = carregar(monkeypatch, banco, "app.core.auth")
    assert usuario_do_token(auth, banco, AUDITOR, metodo, caminho).id == "auditor"


def test_host_forjado_nao_passa_por_notificacao(monkeypatch):
    """A exceção olha o caminho da rota. A URL do Starlette leva o cabeçalho Host, que quem chama escolhe."""
    auth = carregar(monkeypatch, BancoFalso(), "app.core.auth")

    class UrlForjada(Request):
        @property
        def url(self):
            return SimpleNamespace(path="/v1/notifications")

    req = UrlForjada({"type": "http", "method": "DELETE", "path": "/v1/jobs/j-1", "headers": [], "query_string": b""})
    assert not auth._leitura_do_auditor(req)


def test_cancelar_job_nao_herda_a_leitura_do_auditor(monkeypatch):
    jobs = carregar(monkeypatch, BancoFalso(), "app.api.v1_jobs")
    alheio = {"metadata": {"uploaded_by_user_id": "outro", "clinic_id": "c2"}}
    revisor_auditor = usuario("u", CH, AU)
    assert jobs._can_access_job(AUDITOR, alheio)
    assert jobs._can_access_job(revisor_auditor, alheio)
    assert not jobs._can_access_job(revisor_auditor, alheio, leitura=False)
    assert jobs._can_access_job(usuario("a", A), alheio, leitura=False)


class BancoDaConduta(BancoFalso):
    def __init__(self):
        super().__init__()
        self.exibicoes = []

    def get_document_by_id(self, _id):
        return SimpleNamespace(id=_id)

    def ultima_conduta_decisao(self, _id):
        return None

    def registrar_conduta_exibicao(self, *args):
        self.exibicoes.append(args)
        return 1


@pytest.mark.parametrize("guardado", [True, False])
@pytest.mark.parametrize("quem, le_apenas", [(AUDITOR, True), (usuario("medico", ME), False), (usuario("m", ME, AU), False)])
def test_auditor_abre_a_conduta_sem_calcular_nem_registrar(monkeypatch, quem, le_apenas, guardado):
    banco = BancoDaConduta()
    conduta = carregar(monkeypatch, banco, "app.api.v1.conduta")
    chamadas, esperas = [], []

    def abertura(_document, so_guardado=False):
        chamadas.append(so_guardado)
        return {"guardado": False} if so_guardado and not guardado else {"conduta_sugerida": None}

    async def aguardar(document_id):
        esperas.append(document_id)

    monkeypatch.setattr(conduta, "conduta_para_abertura", abertura)
    monkeypatch.setattr(conduta.fila_conduta, "aguardar", aguardar)
    saida = asyncio.run(conduta.conduta_do_documento("d-1", False, quem))
    assert chamadas == [le_apenas]
    assert len(esperas) == len(banco.exibicoes) == (0 if le_apenas else 1)
    assert (saida.get("guardado") is False) == (le_apenas and not guardado)


def test_trava_vale_so_para_o_auditor(monkeypatch):
    revisor = usuario("revisor", CH)
    banco = BancoComEmail([AUDITOR, revisor])
    auth = carregar(monkeypatch, banco, "app.core.auth")
    assert usuario_do_token(auth, banco, revisor, "PATCH", "/v1/documents/doc-1").id == "revisor"


def test_auditor_somado_a_outro_cargo_mantem_o_outro():
    """Cargo único desde a STC-1333, mas conta antiga com dois cargos não perde o que o outro dá."""
    assert not somente_leitura(usuario("u", CH, AU))


def test_admin_contem_o_auditor():
    assert AU in CARGOS_CONTIDOS[A]
    assert AU not in CARGOS_CONTIDOS[M]


def test_gestor_nao_atribui_o_auditor(monkeypatch):
    users = carregar(monkeypatch, BancoFalso(), "app.api.v1.users")
    with pytest.raises(HTTPException) as exc:
        criar(users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": ["AUDITOR"]}, usuario("gestor", M))
    assert exc.value.status_code == 403


def test_admin_cria_auditor_sem_clinica(monkeypatch):
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    criar(users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": ["AUDITOR"]}, usuario("admin", A))
    assert banco.criado["roles"] == [AU]
    assert banco.criado["clinic_id"] is None
