"""Envio do médico pela Conduta Médica ("Validar outro documento", `/medico/enviar`).

**Por que existe.** O médico envia o PDF pelo mesmo fluxo da clínica, mas o documento não passa pela Checagem: entra
direto na fila `medico`, sem clínica (`origem = 'medico'`, migration 026). Ele não pode mexer nos números das clínicas:
Pendentes, Checagem e Histórico não o listam nem o contam nos cards.

O que não pode cair:
- só quem usa a Conduta Médica envia com `origem=medico`, e o MEDICO não faz envio de clínica;
- na fila `medico`, o enviado pelo médico entra com qualquer decisão da IA e ordena pelo envio (sem `reviewed_at`,
  ficaria sempre no topo);
- o job de envio roda em thread e loop próprios, e a fila da conduta só pode ser mexida no loop da aplicação.
"""
import asyncio
import threading
import types
from datetime import datetime

import pytest
from fastapi import HTTPException

from app.models.user import User, UserRole
from app.services.conduta import fila_aprovacao as fa
from tests.test_filtro_data_envio import BancoFalso, carregar


def _usuario(*papeis: UserRole) -> User:
    return User(id="u1", email="u1@grupobrmed.com.br", name="u1", role=papeis[0], roles=list(papeis), is_active=True)


@pytest.fixture
def origem_do_envio(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "chave-de-teste")
    from app.api import v1_brmed

    return v1_brmed._origem_do_envio


@pytest.mark.parametrize("papeis", [(UserRole.MEDICO,), (UserRole.ADMIN,)])
def test_quem_usa_a_conduta_envia_para_ela(origem_do_envio, papeis):
    assert origem_do_envio("medico", _usuario(*papeis)) == "medico"


# O Gestor saiu da Conduta Médica na STC-1333 (17/12/2026).
@pytest.mark.parametrize("papeis", [(UserRole.SENDER,), (UserRole.CHECKER, UserRole.SENDER), (UserRole.MANAGER,)])
def test_clinica_nao_envia_para_a_conduta(origem_do_envio, papeis):
    with pytest.raises(HTTPException) as erro:
        origem_do_envio("medico", _usuario(*papeis))
    assert erro.value.status_code == 403


def test_medico_nao_faz_envio_de_clinica(origem_do_envio):
    with pytest.raises(HTTPException) as erro:
        origem_do_envio(None, _usuario(UserRole.MEDICO))
    assert erro.value.status_code == 403


@pytest.mark.parametrize("papeis", [(UserRole.SENDER,), (UserRole.ADMIN,), (UserRole.MEDICO, UserRole.SENDER)])
def test_envio_de_clinica_continua_como_antes(origem_do_envio, papeis):
    assert origem_do_envio(None, _usuario(*papeis)) is None
    assert origem_do_envio("  ", _usuario(*papeis)) is None


def test_origem_desconhecida_da_422(origem_do_envio):
    with pytest.raises(HTTPException) as erro:
        origem_do_envio("checagem", _usuario(UserRole.ADMIN))
    assert erro.value.status_code == 422


def _doc(did, status, revisor=None, aprovado=None, origem=None, enviado=datetime(2026, 12, 10, 12)):
    return types.SimpleNamespace(
        id=did, clinic_id=None if origem else "c1", filename="a.pdf", cpf="", uploaded_by_user_email="",
        result_payload={}, validation_status=status, reviewed_by=revisor, reviewed_at=aprovado, origem=origem,
        uploaded_at=enviado, updated_at=enviado,
    )


DOCS = [
    _doc("clinica_aprovado", "validated", "rev@x", datetime(2026, 12, 9, 12)),
    _doc("clinica_pendente", "pending"),
    _doc("medico_pendente", "pending", origem="medico", enviado=datetime(2026, 12, 8, 12)),
    _doc("medico_rejeitado", "rejected", origem="medico", enviado=datetime(2026, 12, 10, 12)),
]


def _pagina(mod, fila):
    return mod._in_memory_paged_documents(
        list(DOCS), page=1, page_size=10, queue=fila, status_filter=None, search=None,
        sort_by="reviewed_at", sort_dir="desc",
    )


def test_fila_do_medico_traz_o_enviado_por_ele_na_ordem_de_chegada(monkeypatch):
    mod = carregar(monkeypatch, BancoFalso())
    pagina = _pagina(mod, mod.DocumentQueue.MEDICO)
    # O enviado pelo médico entra sem revisor e com qualquer decisão da IA; a ordem é a da chegada ao médico
    # (aprovação do revisor ou envio), não com o envio do médico sempre no topo.
    assert [d.id for d in pagina["items"]] == ["medico_rejeitado", "clinica_aprovado", "medico_pendente"]


@pytest.mark.parametrize("fila", ["PENDENTES", "CHECAGEM", "HISTORICO"])
def test_enviado_pelo_medico_fica_fora_das_filas_e_dos_cards_da_clinica(monkeypatch, fila):
    mod = carregar(monkeypatch, BancoFalso())
    pagina = _pagina(mod, getattr(mod.DocumentQueue, fila))
    ids = {d.id for d in pagina["items"]}
    assert not ids & {"medico_pendente", "medico_rejeitado"}
    assert pagina["summary_counts"]["total"] == 2


def test_fila_da_conduta_recebe_documento_de_outra_thread(monkeypatch):
    feitos = []
    monkeypatch.setattr(fa.user_db, "get_document_by_id", lambda did: types.SimpleNamespace(id=did), raising=False)
    monkeypatch.setattr(fa, "sugerir_para_documento", lambda doc: feitos.append(doc.id) or {})

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        # Como o job de envio: outra thread, com o próprio loop.
        resultado = {}
        job = threading.Thread(target=lambda: resultado.update(ok=fila.enfileirar_de_outra_thread("doc-medico")))
        job.start()
        job.join()
        assert resultado["ok"] is True
        await asyncio.sleep(0.05)
        await asyncio.wait_for(fila._fila.join(), 5)
        await fila.parar()

    asyncio.run(caso())
    assert feitos == ["doc-medico"]


def test_fila_desligada_nao_recebe_de_outra_thread():
    assert fa.FilaConduta().enfileirar_de_outra_thread("x") is False


@pytest.mark.parametrize("origem, esperado", [
    ("medico", ["medico_rejeitado", "medico_pendente"]),
    ("checagem", ["clinica_aprovado"]),
    (None, ["medico_rejeitado", "clinica_aprovado", "medico_pendente"]),
])
def test_filtro_origem_da_conduta(monkeypatch, origem, esperado):
    """O fim do envio leva o médico a `/medico?origem=medico`: só os enviados pelo médico."""
    mod = carregar(monkeypatch, BancoFalso())
    pagina = mod._in_memory_paged_documents(
        list(DOCS), page=1, page_size=10, queue=mod.DocumentQueue.MEDICO, status_filter=None, search=None,
        sort_by="reviewed_at", sort_dir="desc", origem=origem,
    )
    assert [d.id for d in pagina["items"]] == esperado


def test_filtro_origem_chega_ao_banco(monkeypatch):
    import asyncio as aio

    banco = BancoFalso()
    mod = carregar(monkeypatch, banco)
    admin = _usuario(UserRole.ADMIN)
    aio.run(mod.list_documents_paged(
        current_user=admin, queue=mod.DocumentQueue.MEDICO, compact=True, page=1, page_size=10, search=None,
        status_filter=None, sort_by="reviewed_at", sort_dir="desc", filter_clinic_id=None, uploaded_from=None,
        uploaded_to=None, previsao_from=None, previsao_to=None, origem="medico",
    ))
    assert banco.recebido["origem"] == "medico"


class BancoComDecisoes(BancoFalso):
    """Decisão gravada do médico em `conduta_decisoes`."""

    def decisoes_por_documento(self, ids):
        return {i: "LIBERADO" for i in ids if i == "clinica_aprovado"}


@pytest.mark.parametrize("situacao, esperado", [
    (None, ["medico_rejeitado", "clinica_aprovado", "medico_pendente"]),
    ("registrado", ["clinica_aprovado"]),
    ("aguardando", ["medico_rejeitado", "medico_pendente"]),
])
def test_situacao_vem_da_decisao_gravada(monkeypatch, situacao, esperado):
    """Registrado/Aguardando pela decisão no banco: vale depois de recarregar e para os outros médicos."""
    mod = carregar(monkeypatch, BancoComDecisoes())
    pagina = mod._in_memory_paged_documents(
        list(DOCS), page=1, page_size=10, queue=mod.DocumentQueue.MEDICO, status_filter=None, search=None,
        sort_by="reviewed_at", sort_dir="desc", situacao_conduta=situacao,
    )
    assert [d.id for d in pagina["items"]] == esperado
    assert {d.id: d.conduta_decisao for d in pagina["items"]}.get("clinica_aprovado", "LIBERADO") == "LIBERADO"


def test_filtro_situacao_chega_ao_banco(monkeypatch):
    banco = BancoFalso()
    mod = carregar(monkeypatch, banco)
    asyncio.run(mod.list_documents_paged(
        current_user=_usuario(UserRole.ADMIN), queue=mod.DocumentQueue.MEDICO, compact=True, page=1, page_size=10,
        search=None, status_filter=None, sort_by="reviewed_at", sort_dir="desc", filter_clinic_id=None,
        uploaded_from=None, uploaded_to=None, previsao_from=None, previsao_to=None, situacao_conduta="registrado",
    ))
    assert banco.recebido["situacao_conduta"] == "registrado"
