"""Um cargo por usuário e conta de clínica só com Enviador (STC-1333, 17/12/2026).

**O incidente.** Em 19/10/2026 a tela de usuários passou a somar cargos e
abria o "Novo usuário" com Checador marcado. Quem cadastrava uma clínica
marcava Enviador e o Checador ficava: entre 21/10 e 05/11, quatro contas de
clínica (e-mail gmail) saíram CHECKER + SENDER. O CHECKER lê documentos de
todas as clínicas (`GLOBAL_READ_ROLES`), então essas contas viam prontuários de
pacientes de outras empresas.

**O que trava.** Criar e editar gravam exatamente um cargo, e e-mail fora de
`DOMINIOS_INTERNOS` (padrão: grupobrmed.com.br) só recebe cargo interno com
`confirmar_acesso_interno` (decisão de 17/12/2026: cliente interessado pode
conhecer o ProntuAI inteiro). E-mail BR MED pode ser conta de clínica.
Renomear ou ativar uma conta antiga sem mexer no cargo continua passando.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:

    OPENAI_API_KEY=x PYTHONPATH=back-end pytest back-end/tests/test_cargo_unico.py -q --noconftest
"""
import pytest
from fastapi import HTTPException

from app.models.user import User, UserRole

from tests.test_multiplos_cargos import ADMIN, GESTOR, BancoFalso, carregar, criar, editar

CH, S, CU, V = UserRole.CHECKER, UserRole.SENDER, UserRole.CURATOR, UserRole.VIEWER


def conta(uid, email, *papeis, clinic=None):
    return User(id=uid, email=email, name=uid, roles=list(papeis), clinic_id=clinic, is_active=True)


def recusa(func, *args):
    with pytest.raises(HTTPException) as exc:
        func(*args)
    return exc.value


# ── o caso real ──────────────────────────────────────────────────────────────

def test_gestor_nao_cria_conta_de_clinica_com_checador(monkeypatch):
    """Exatamente o que a tela mandava em 21/10–05/11/2026."""
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    erro = recusa(criar, users, {"email": "saude.clinica@gmail.com", "name": "CIDADE - UF - CLÍNICA",
                                 "roles": ["CHECKER", "SENDER"], "clinic_id": "c1"}, GESTOR)
    assert erro.status_code == 400
    assert banco.criado is None


@pytest.mark.parametrize("papel", ["CHECKER", "CURATOR", "MEDICO", "MANAGER", "ADMIN"])
def test_email_de_fora_sem_confirmacao_nao_recebe_cargo_interno(monkeypatch, papel):
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    erro = recusa(criar, users, {"email": "contato@clinica.com.br", "name": "c", "roles": [papel]}, ADMIN)
    assert erro.status_code == 400
    assert "confirmação" in erro.detail
    assert banco.criado is None


def test_email_de_fora_com_confirmacao_recebe_cargo_interno(monkeypatch):
    """Visita de cliente interessado: equipe interna de propósito, confirmada na tela."""
    banco = BancoFalso([conta("alvo", "contato@clinica.com.br", S, clinic="c1")])
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    criar(users, {"email": "visita@cliente.com.br", "name": "v", "roles": ["CHECKER"],
                  "confirmar_acesso_interno": True}, ADMIN)
    assert banco.criado["roles"] == [CH]
    editar(users, "alvo", {"roles": ["CHECKER"], "confirmar_acesso_interno": True}, ADMIN)
    assert banco.atualizado["roles"] == [CH]


def test_conta_de_clinica_com_enviador_e_clinica_passa(monkeypatch):
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    criar(users, {"email": "contato@clinica.com.br", "name": "c", "roles": ["SENDER"], "clinic_id": "c1"}, GESTOR)
    assert banco.criado["roles"] == [S]
    assert banco.criado["clinic_id"] == "c1"


def test_role_sozinho_tambem_passa_pela_trava(monkeypatch):
    """O formato antigo (`role`) não pode ser um jeito de contornar a regra."""
    users = carregar(monkeypatch, BancoFalso(), "app.api.v1.users")
    erro = recusa(criar, users, {"email": "contato@clinica.com.br", "name": "c", "role": "CHECKER"}, ADMIN)
    assert erro.status_code == 400


def test_edicao_sem_confirmacao_nao_da_cargo_interno_a_conta_de_clinica(monkeypatch):
    banco = BancoFalso([conta("alvo", "contato@clinica.com.br", S, clinic="c1")])
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    erro = recusa(editar, users, "alvo", {"roles": ["CHECKER"]}, ADMIN)
    assert erro.status_code == 400
    assert banco.atualizado is None


# ── um cargo por usuário ─────────────────────────────────────────────────────

def test_criar_sem_cargo_e_recusado(monkeypatch):
    """O modelo caía no CHECKER quando nada vinha: o mesmo padrão do incidente."""
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    assert recusa(criar, users, {"email": "n@grupobrmed.com.br", "name": "n"}, ADMIN).status_code == 400
    assert recusa(criar, users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": []}, ADMIN).status_code == 400
    assert banco.criado is None


def test_equipe_interna_recebe_um_cargo(monkeypatch):
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    criar(users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": ["CURATOR"]}, ADMIN)
    assert banco.criado["roles"] == [CU]


def test_editar_para_dois_cargos_e_recusado(monkeypatch):
    banco = BancoFalso([conta("alvo", "n@grupobrmed.com.br", CH)])
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    assert recusa(editar, users, "alvo", {"roles": ["CHECKER", "CURATOR"]}, ADMIN).status_code == 400
    assert banco.atualizado is None


def test_cargo_repetido_conta_como_um(monkeypatch):
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    criar(users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": ["CHECKER", "CHECKER"]}, ADMIN)
    assert banco.criado["roles"] == [CH]


# ── contas antigas ───────────────────────────────────────────────────────────

def test_conta_antiga_com_dois_cargos_pode_ser_renomeada_e_corrigida(monkeypatch):
    """As quatro contas de clínica CHECKER + SENDER: a tela precisa conseguir corrigi-las."""
    banco = BancoFalso([conta("alvo", "saude.clinica@gmail.com", CH, S, clinic="c1")])
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    editar(users, "alvo", {"name": "novo nome"}, ADMIN)
    assert banco.atualizado["roles"] is None
    editar(users, "alvo", {"roles": ["SENDER"]}, ADMIN)
    assert banco.atualizado["roles"] == [S]
    assert banco.atualizado["clinic_id"] == "c1"


# ── domínio interno ──────────────────────────────────────────────────────────

def test_dominio_interno_vem_do_ambiente(monkeypatch):
    monkeypatch.setenv("DOMINIOS_INTERNOS", "grupobrmed.com.br, @parceiro.com.br")
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    criar(users, {"email": "x@Parceiro.com.br", "name": "x", "roles": ["CHECKER"]}, ADMIN)
    assert banco.criado["roles"] == [CH]
    assert users.eh_conta_interna("y@grupobrmed.com.br")
    assert not users.eh_conta_interna("y@gmail.com")


# ── e-mail BR MED como clínica ───────────────────────────────────────────────

def test_email_br_med_pode_ser_conta_de_clinica(monkeypatch):
    """Decisão de 17/12/2026: o domínio identifica a BR MED, mas ela pode ser cadastrada como clínica."""
    banco = BancoFalso()
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    criar(users, {"email": "filial@grupobrmed.com.br", "name": "f", "roles": ["SENDER"], "clinic_id": "c1"}, GESTOR)
    assert banco.criado["roles"] == [S]
    assert banco.criado["clinic_id"] == "c1"


# ── dashboard pelo checkbox (o Visualizador saiu) ───────────────────────────

M, A, ME = UserRole.MANAGER, UserRole.ADMIN, UserRole.MEDICO


@pytest.mark.parametrize("papeis, definido, pode", [
    ([M], None, True),     # Gestor vê por padrão
    ([M], False, False),   # checkbox desmarcado
    ([A], None, True),     # Administrador sempre vê
    ([A], False, True),    # e não tem checkbox: o valor é ignorado
    ([CH], True, False),   # os outros cargos não veem, nem com valor gravado
    ([ME], True, False),
    ([S], True, False),    # conta de clínica nunca
    ([V], None, False),    # o Visualizador saiu
])
def test_quem_ve_o_dashboard(papeis, definido, pode):
    from app.models.user import pode_ver_dashboard
    assert pode_ver_dashboard(conta("u", "u@grupobrmed.com.br", *papeis), definido) is pode


def test_rota_do_dashboard_segue_o_checkbox(monkeypatch):
    """O token não sabe do checkbox: a guarda consulta o banco a cada acesso."""
    import asyncio
    banco = BancoFalso()
    banco.definir_dashboard("g", False, autor="admin@grupobrmed.com.br")
    auth = carregar(monkeypatch, banco, "app.core.auth")
    entrar = lambda u: asyncio.run(auth.require_dashboard(request=None, current_user=u))  # noqa: E731
    assert recusa(lambda: entrar(conta("g", "g@grupobrmed.com.br", M))).status_code == 403
    assert recusa(lambda: entrar(conta("c", "c@grupobrmed.com.br", CH))).status_code == 403
    assert entrar(conta("a", "a@grupobrmed.com.br", A)).id == "a"
    assert entrar(conta("g2", "g2@grupobrmed.com.br", M)).id == "g2"


def test_gestao_grava_o_checkbox_do_gestor(monkeypatch):
    banco = BancoFalso([conta("gestor", "g@grupobrmed.com.br", M), conta("checador", "c@grupobrmed.com.br", CH)])
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    novo = criar(users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": ["MANAGER"], "ver_dashboard": False}, ADMIN)
    assert banco.dashboard["novo"] == (False, "admin@grupobrmed.com.br")  # quem mudou fica gravado
    assert novo.ver_dashboard is False
    editado = editar(users, "gestor", {"ver_dashboard": False}, ADMIN)
    assert banco.dashboard["gestor"][0] is False
    editar(users, "gestor", {"name": "outro"}, ADMIN)
    assert banco.dashboard["gestor"][0] is False  # editar sem o campo não mexe
    # Fora do Gestor o checkbox não existe: nada é gravado.
    checador = editar(users, "checador", {"ver_dashboard": True}, ADMIN)
    assert "checador" not in banco.dashboard and checador.ver_dashboard is False
    criar(users, {"email": "x@grupobrmed.com.br", "name": "x", "roles": ["CURATOR"], "ver_dashboard": True}, ADMIN)
    assert set(banco.dashboard) == {"novo", "gestor"}


def test_quem_deixa_de_ser_gestor_perde_o_checkbox_gravado(monkeypatch):
    """Sem isto, quem voltasse a ser Gestor herdava o "não vê" antigo."""
    banco = BancoFalso([conta("g", "g@grupobrmed.com.br", M)])
    banco.definir_dashboard("g", False, autor="admin@grupobrmed.com.br")
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    editar(users, "g", {"roles": ["CHECKER"]}, ADMIN)
    assert banco.dashboard == {}


def test_editar_sem_mudar_o_cargo_nao_pede_a_confirmacao_de_novo(monkeypatch):
    """A tela manda `roles` em toda edição; a confirmação é para o cargo que muda."""
    banco = BancoFalso([conta("v", "visita@cliente.com.br", CH)])
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    editar(users, "v", {"name": "Outro Nome", "roles": ["CHECKER"]}, ADMIN)
    assert banco.atualizado["name"] == "Outro Nome"
    assert recusa(editar, users, "v", {"roles": ["CURATOR"]}, ADMIN).status_code == 400


def test_so_o_admin_muda_o_dashboard(monkeypatch):
    banco = BancoFalso([conta("alvo", "c@grupobrmed.com.br", CH)])
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    assert recusa(editar, users, "alvo", {"ver_dashboard": True}, GESTOR).status_code == 403
    assert banco.dashboard == {}


def test_cargo_visualizador_nao_e_mais_atribuido(monkeypatch):
    banco = BancoFalso([conta("alvo", "c@grupobrmed.com.br", CH)])
    users = carregar(monkeypatch, banco, "app.api.v1.users")
    assert recusa(criar, users, {"email": "n@grupobrmed.com.br", "name": "n", "roles": ["VIEWER"]}, ADMIN).status_code == 400
    assert recusa(editar, users, "alvo", {"roles": ["VIEWER"]}, ADMIN).status_code == 400


def test_usuario_com_filial_gravado_continua_sendo_lido_como_enviador():
    """A Filial saiu do código (18/12/2026), mas pode seguir gravada em `users.roles` na staging."""
    usuario = User(id="u1", email="filial@clinica.com.br", name="f", roles=["SENDER", "FILIAL"], clinic_id="c1")
    assert usuario.roles == [UserRole.SENDER]
    assert usuario.role == UserRole.SENDER
