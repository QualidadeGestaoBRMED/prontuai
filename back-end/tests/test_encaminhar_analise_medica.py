"""
"Deseja encaminhar para análise médica" no modal de aprovação da Checagem (STC-1286, 11/12/2026).

  * o ML_Exams roda depois da aprovação, com o checkbox marcado ou não; no envio da clínica, só com a chave
    CONDUTA_NO_ENVIO (desligada por padrão);
  * a escolha do revisor é gravada na aprovação (documents.encaminhar_medico), e só nela;
  * na fila do médico (14/12/2026), o checkbox marcado entra sempre, liberado pelo ML ou não, com ou sem
    alteração; com alteração entra marcado ou não; desmarcado e sem alteração, não entra. Aprovado antes do
    checkbox (NULL): o liberado pelo ML conta como marcado, o resto só entra com alteração;
  * a fila guarda a conduta que vale para o documento (documento_conduta_ml), da qual sai o "liberado pelo ML".

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:

    PYTHONPATH=back-end pytest back-end/tests/test_encaminhar_analise_medica.py -q --noconftest
"""
import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks

from app.models.document import DocumentUpdate
from app.models.user import UserRole
from app.services.conduta import fila_aprovacao as fa
from tests.patch_documento_falso import BancoDoPatch, carregar, documento_do_patch, usuario

LIBERADO = {"situacao_aso": "LIBERADO", "acao_obrigatoria": None, "motivo_sem_sugestao": None}


class BancoDaChecagem(BancoDoPatch):
    def __init__(self, doc):
        super().__init__(doc)
        self.decisoes = []

    def registrar_conduta_decisao(self, **kwargs):
        self.decisoes.append(kwargs)
        return {"id": 1}


def decidir(monkeypatch, validation_status, encaminhar_medico, observacao=None):
    banco = BancoDaChecagem(documento_do_patch(uploaded_by_user_id="clinica"))
    documents = carregar(monkeypatch, "app.api.v1.documents", banco)
    enfileirados = []
    monkeypatch.setattr(documents.fila_conduta, "CONDUTA_NA_APROVACAO", True)
    monkeypatch.setattr(documents.fila_conduta.user_db, "pedir_recalculo_conduta", lambda _id: None, raising=False)
    monkeypatch.setattr(documents.fila_conduta.fila, "enfileirar", enfileirados.append)
    asyncio.run(
        documents.update_document(
            document_id="doc1",
            payload=DocumentUpdate(validation_status=validation_status, encaminhar_medico=encaminhar_medico,
                                   observacao_encaminhamento=observacao,
                                   rejection_reason="ilegível" if validation_status == "rejected" else None),
            background_tasks=BackgroundTasks(),
            current_user=usuario("revisora", UserRole.CHECKER),
        )
    )
    return banco, enfileirados


@pytest.mark.parametrize("encaminhar", [False, True, None])
def test_aprovar_grava_a_escolha_e_sempre_calcula_a_conduta(monkeypatch, encaminhar):
    """Marcado ou não, o ML roda depois da aprovação: é ele que diz se a escolha vale. Ninguém decide a conduta pelo
    médico na Checagem (a decisão 'checagem' do "Aprovar sem encaminhar" saiu)."""
    banco, enfileirados = decidir(monkeypatch, "validated", encaminhar)
    assert banco.gravado["validation_status"] == "validated"
    assert banco.gravado["encaminhar_medico"] is encaminhar
    assert enfileirados == ["doc1"]
    assert banco.decisoes == []


def test_aprovar_grava_a_observacao_para_o_medico_sem_espacos(monkeypatch):
    banco, _ = decidir(monkeypatch, "validated", True, observacao="  Paciente com queixa visual.  ")
    assert banco.gravado["observacao_encaminhamento"] == "Paciente com queixa visual."


def test_aprovar_com_observacao_vazia_apaga_a_anterior(monkeypatch):
    banco, _ = decidir(monkeypatch, "validated", False, observacao="   ")
    assert banco.gravado["observacao_encaminhamento"] == ""


def test_rejeitar_nao_grava_observacao(monkeypatch):
    banco, _ = decidir(monkeypatch, "rejected", None, observacao="não deveria gravar")
    assert banco.gravado["observacao_encaminhamento"] is None


def test_rejeitar_nao_grava_escolha_nem_calcula(monkeypatch):
    banco, enfileirados = decidir(monkeypatch, "rejected", True)
    assert banco.gravado["encaminhar_medico"] is None
    assert enfileirados == []


@pytest.mark.parametrize("status, entra", [
    ("pending", True), ("validated", True), ("rejected", False), ("reenvio", False), (None, False),
])
def test_envio_com_a_chave_entra_na_fila_menos_o_rejeitado(monkeypatch, status, entra):
    from app.api import v1_brmed

    enfileirados = []
    monkeypatch.setattr(v1_brmed, "CONDUTA_NO_ENVIO", True)
    monkeypatch.setattr(v1_brmed, "_enfileirar_conduta", enfileirados.append)
    v1_brmed._enfileirar_conduta_no_envio("doc1", status)
    assert enfileirados == (["doc1"] if entra else [])


def test_envio_sem_a_chave_nao_entra_na_fila(monkeypatch):
    from app.api import v1_brmed

    enfileirados = []
    monkeypatch.setattr(v1_brmed, "CONDUTA_NO_ENVIO", False)
    monkeypatch.setattr(v1_brmed, "_enfileirar_conduta", enfileirados.append)
    v1_brmed._enfileirar_conduta_no_envio("doc1", "pending")
    assert enfileirados == []


def test_chave_do_envio_vem_desligada(monkeypatch):
    """O ML no envio saiu (STC-1286): sem a variável, o documento da clínica só calcula a conduta na aprovação."""
    import importlib

    from app.api import v1_brmed

    monkeypatch.delenv("CONDUTA_NO_ENVIO", raising=False)
    try:
        assert importlib.reload(v1_brmed).CONDUTA_NO_ENVIO is False
    finally:
        importlib.reload(v1_brmed)


class BancoDaFilaDoMedico:
    """Caminho em memória da fila `medico`: quem o ML liberou e quem foi calculado sem alteração."""

    def __init__(self, liberados=(), sem_alteracao=()):
        self.liberados, self.sem_alteracao = set(liberados), set(sem_alteracao)

    def documentos_liberados_pelo_ml(self, ids):
        return {i for i in ids if i in self.liberados}

    def documentos_sem_alteracao(self, ids):
        return {i for i in ids if i in self.sem_alteracao}

    def decisoes_por_documento(self, ids):
        return {}


def _aprovado(did, encaminhar_medico):
    return SimpleNamespace(
        id=did, clinic_id="c1", filename="a.pdf", cpf="", uploaded_by_user_email="", result_payload={},
        validation_status="validated", reviewed_by="rev@x", reviewed_at=datetime(2026, 12, 11, 12),
        uploaded_at=datetime(2026, 12, 11), updated_at=datetime(2026, 12, 11), encaminhar_medico=encaminhar_medico,
    )


def test_fila_do_medico_segue_o_checkbox_e_a_alteracao(monkeypatch):
    from tests.test_filtro_data_envio import carregar as carregar_documents

    banco = BancoDaFilaDoMedico(
        liberados={"lib_marcado", "lib_desmarcado", "lib_antigo", "lib_desmarcado_com_alteracao"},
        sem_alteracao={
            "lib_marcado", "lib_desmarcado", "lib_antigo", "nao_lib_sem_alt_marcado", "nao_lib_sem_alt_desmarcado",
            "nao_lib_sem_alt_antigo",
        },
    )
    mod = carregar_documents(monkeypatch, banco)
    docs = [
        _aprovado("lib_marcado", True),  # liberado e marcado: vai, mesmo sem alteração
        _aprovado("lib_desmarcado", False),  # liberado, desmarcado e sem alteração: não vai
        _aprovado("lib_desmarcado_com_alteracao", False),  # com alteração vai, mesmo desmarcado
        _aprovado("lib_antigo", None),  # aprovado antes do checkbox: conta como marcado
        _aprovado("nao_lib_com_alt_desmarcado", False),  # com alteração vai, marcado ou não
        _aprovado("nao_lib_sem_alt_marcado", True),  # marcado vai, mesmo não liberado e sem alteração (Elizeu)
        _aprovado("nao_lib_sem_alt_desmarcado", False),  # desmarcado e sem alteração: não vai
        _aprovado("nao_lib_sem_alt_antigo", None),  # antes do checkbox, não liberado: só com alteração
    ]
    pagina = mod._in_memory_paged_documents(
        docs, page=1, page_size=20, queue=mod.DocumentQueue.MEDICO, status_filter=None, search=None,
        sort_by="reviewed_at", sort_dir="desc",
    )
    assert sorted(d.id for d in pagina["items"]) == [
        "lib_antigo", "lib_desmarcado_com_alteracao", "lib_marcado", "nao_lib_com_alt_desmarcado",
        "nao_lib_sem_alt_marcado",
    ]


def _rodar_fila(monkeypatch, saida):
    gravadas = []
    monkeypatch.setattr(fa.user_db, "get_document_by_id", lambda i: SimpleNamespace(id=i), raising=False)
    monkeypatch.setattr(fa.user_db, "registrar_conduta_ml", lambda *a: gravadas.append(a), raising=False)
    monkeypatch.setattr(fa, "sugerir_para_documento", lambda d: saida)

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        fila.enfileirar("doc1")
        await asyncio.wait_for(fila._fila.join(), 5)
        await fila.parar()

    asyncio.run(caso())
    return gravadas


def test_fila_guarda_a_conduta_do_ml(monkeypatch):
    saida = {"conduta_sugerida": {"situacao_aso": "LIBERADO"}, "motivo_sem_sugestao": None,
             "acao_obrigatoria": None, "sugestao_id": 7}
    assert _rodar_fila(monkeypatch, saida) == [("doc1", "LIBERADO", None, None, 7)]


def test_fila_guarda_a_acao_exigida_pela_regra(monkeypatch):
    saida = {"conduta_sugerida": {"situacao_aso": "RETIDO"}, "acao_obrigatoria": {"acao": "reter_aso"},
             "sugestao_id": 8}
    assert _rodar_fila(monkeypatch, saida) == [("doc1", "RETIDO", None, "reter_aso", 8)]


def test_fila_sem_resposta_do_ml_nao_guarda(monkeypatch):
    monkeypatch.setattr(fa.FilaConduta, "_tentar_de_novo", lambda *a: None)
    assert _rodar_fila(monkeypatch, {"erro_modelo": "timeout"}) == []


@pytest.mark.parametrize("conduta_ml, liberado", [
    (LIBERADO, True),
    ({"situacao_aso": "LIBERADO", "acao_obrigatoria": "inapto"}, False),
    ({"situacao_aso": "RETIDO", "acao_obrigatoria": None}, False),
    (None, False),
])
def test_liberado_pelo_ml(conduta_ml, liberado):
    assert fa.liberado_pelo_ml(conduta_ml) is liberado


def test_pedido_durante_o_calculo_recalcula_depois(monkeypatch):
    """O revisor deixa o parecer enquanto a fila calcula a aprovação: o cálculo em andamento leu o documento antes do
    parecer, e o documento volta para a fila quando ele termina, em vez de o pedido se perder."""
    chamadas = []
    liberar = None

    def sugerir(doc):
        chamadas.append(doc.id)
        return {"sugestao_id": len(chamadas)}

    monkeypatch.setattr(fa.user_db, "get_document_by_id", lambda i: SimpleNamespace(id=i), raising=False)
    monkeypatch.setattr(fa.user_db, "registrar_conduta_ml", lambda *a: None, raising=False)
    monkeypatch.setattr(fa, "sugerir_para_documento", sugerir)

    async def caso():
        nonlocal liberar
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        fila._em_andamento.add("doc1")  # como se um trabalhador já estivesse nele
        assert fila.enfileirar("doc1") is True  # o pedido não se perde
        fila._pendentes["doc1"] = asyncio.Event()
        await fila._calcular("doc1", "teste")  # o cálculo em andamento termina e devolve o documento à fila
        await asyncio.wait_for(fila._fila.join(), 5)
        await fila.parar()

    asyncio.run(caso())
    assert chamadas == ["doc1", "doc1"]


def test_pedir_recalculo_marca_antes_de_enfileirar(monkeypatch):
    ordem = []
    monkeypatch.setattr(fa, "CONDUTA_NA_APROVACAO", True)
    monkeypatch.setattr(fa.user_db, "pedir_recalculo_conduta", lambda i: ordem.append(("marca", i)), raising=False)
    monkeypatch.setattr(fa.fila, "enfileirar", lambda i: ordem.append(("fila", i)) or True)
    assert fa.pedir_recalculo("doc1") is True
    assert ordem == [("marca", "doc1"), ("fila", "doc1")]


def test_pedir_recalculo_com_a_fila_desligada_nao_faz_nada(monkeypatch):
    monkeypatch.setattr(fa, "CONDUTA_NA_APROVACAO", False)
    monkeypatch.setattr(fa.user_db, "pedir_recalculo_conduta", lambda i: pytest.fail("não deveria marcar"), raising=False)
    assert fa.pedir_recalculo("doc1") is False


def test_conferencia_das_paginas_de_outra_pessoa_vai_para_a_trilha(monkeypatch):
    """Conferência antes de aprovar (21/12/2026): só `metadata` no `request.state.audit`, a ação fica a de sempre."""
    from app.models.document import ConferenciaDivergencia

    banco = BancoDaChecagem(documento_do_patch(uploaded_by_user_id="clinica"))
    documents = carregar(monkeypatch, "app.api.v1.documents", banco)
    monkeypatch.setattr(documents.fila_conduta, "CONDUTA_NA_APROVACAO", False)
    request = SimpleNamespace(state=SimpleNamespace())
    asyncio.run(
        documents.update_document(
            document_id="doc1",
            payload=DocumentUpdate(
                validation_status="validated",
                conferencia_divergencias=[ConferenciaDivergencia(campo="nome_paciente", pagina=13)],
            ),
            background_tasks=BackgroundTasks(),
            current_user=usuario("revisora", UserRole.CHECKER),
            request=request,
        )
    )
    assert request.state.audit == {
        "metadata": {"conferencia_divergencias": [{"campo": "nome_paciente", "pagina": 13}]}
    }
    assert "action" not in request.state.audit


def test_conferencia_mescla_com_a_trilha_ja_anotada(monkeypatch):
    """O que outro trecho da requisição já escreveu em `request.state.audit` continua lá (revisão do PR #176)."""
    from app.models.document import ConferenciaDivergencia

    banco = BancoDaChecagem(documento_do_patch(uploaded_by_user_id="clinica"))
    documents = carregar(monkeypatch, "app.api.v1.documents", banco)
    monkeypatch.setattr(documents.fila_conduta, "CONDUTA_NA_APROVACAO", False)
    request = SimpleNamespace(state=SimpleNamespace(audit={"action": "outra", "metadata": {"motivo": "x"}}))
    asyncio.run(
        documents.update_document(
            document_id="doc1",
            payload=DocumentUpdate(
                validation_status="validated",
                conferencia_divergencias=[ConferenciaDivergencia(campo="nome_paciente", pagina=13)],
            ),
            background_tasks=BackgroundTasks(),
            current_user=usuario("revisora", UserRole.CHECKER),
            request=request,
        )
    )
    assert request.state.audit == {
        "action": "outra",
        "metadata": {"motivo": "x", "conferencia_divergencias": [{"campo": "nome_paciente", "pagina": 13}]},
    }
