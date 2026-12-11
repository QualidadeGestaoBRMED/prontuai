"""
ML_Exams logo após o envio da clínica e "Aprovar sem encaminhar ao médico" na Checagem (11/12/2026).

  * o documento da clínica entra na fila da conduta assim que é gravado, menos o que a IA rejeitou;
  * a fila guarda a conduta que vale para o documento (documento_conduta_ml), da qual sai a etiqueta da Checagem;
  * só o que o ML liberou (LIBERADO, sem regra que exija reter) pode ser aprovado sem encaminhar ao médico; a decisão
    "Liberado" fica gravada como do revisor (origem 'checagem') e o documento não vai à fila do médico;
  * aprovar normalmente continua encaminhando ao médico.
"""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.models.document import DocumentUpdate
from app.models.user import UserRole
from app.services.conduta import fila_aprovacao as fa
from tests.test_cargo_filial import BancoDoPatch, carregar, documento_do_patch, usuario

LIBERADO = {"situacao_aso": "LIBERADO", "acao_obrigatoria": None, "motivo_sem_sugestao": None}


class BancoDaChecagem(BancoDoPatch):
    def __init__(self, doc, conduta_ml=None):
        super().__init__(doc)
        self.conduta_ml = conduta_ml
        self.decisoes = []

    def obter_conduta_ml(self, document_id):
        return self.conduta_ml

    def registrar_conduta_decisao(self, **kwargs):
        self.decisoes.append(kwargs)
        return {"id": 1}


def aprovar(monkeypatch, conduta_ml, encaminhar_medico, pendente=False):
    banco = BancoDaChecagem(documento_do_patch(uploaded_by_user_id="clinica"), conduta_ml)
    documents = carregar(monkeypatch, "app.api.v1.documents", banco)
    enfileirados = []
    monkeypatch.setattr(documents.fila_conduta, "CONDUTA_NA_APROVACAO", True)
    monkeypatch.setattr(documents.fila_conduta.fila, "enfileirar", enfileirados.append)
    monkeypatch.setattr(documents.fila_conduta.fila, "pendente", lambda _id: pendente)
    asyncio.run(
        documents.update_document(
            document_id="doc1",
            payload=DocumentUpdate(validation_status="validated", encaminhar_medico=encaminhar_medico),
            background_tasks=BackgroundTasks(),
            current_user=usuario("revisora", UserRole.CHECKER),
        )
    )
    return banco, enfileirados


def test_sem_encaminhar_grava_a_decisao_do_revisor_e_nao_vai_ao_medico(monkeypatch):
    banco, enfileirados = aprovar(monkeypatch, LIBERADO, encaminhar_medico=False)
    assert banco.gravado["validation_status"] == "validated"
    (decisao,) = banco.decisoes
    assert decisao["origem"] == "checagem"
    assert decisao["situacao_final"] == "LIBERADO" and decisao["situacao_sugerida"] == "LIBERADO"
    # Fora da concordância médico × modelo (só o médico concorda ou não) e fora do shadow (o revisor viu a sugestão).
    assert decisao["concordou_com_sugestao"] is None and decisao["sugestao_exibida"] is True
    assert decisao["user_email"] == "revisora@grupobrmed.com.br"
    # Já decidido: nada de recalcular a conduta para o médico.
    assert enfileirados == []


@pytest.mark.parametrize("conduta_ml", [
    None,  # a fila ainda não calculou
    {"situacao_aso": "LIBERADO_COM_ENCAMINHAMENTO", "acao_obrigatoria": None},
    {"situacao_aso": "LIBERADO", "acao_obrigatoria": "reter_aso"},  # a regra exige reter
    {"situacao_aso": None, "acao_obrigatoria": None, "motivo_sem_sugestao": "CONFIANCA_BAIXA"},
])
def test_sem_encaminhar_so_no_que_o_ml_liberou(monkeypatch, conduta_ml):
    with pytest.raises(HTTPException) as erro:
        aprovar(monkeypatch, conduta_ml, encaminhar_medico=False)
    assert erro.value.status_code == 422


def test_sem_encaminhar_espera_o_recalculo(monkeypatch):
    with pytest.raises(HTTPException) as erro:
        aprovar(monkeypatch, LIBERADO, encaminhar_medico=False, pendente=True)
    assert erro.value.status_code == 409


@pytest.mark.parametrize("encaminhar", [None, True])
def test_aprovar_normal_encaminha_ao_medico(monkeypatch, encaminhar):
    banco, enfileirados = aprovar(monkeypatch, LIBERADO, encaminhar_medico=encaminhar)
    assert banco.decisoes == []
    assert enfileirados == ["doc1"]


@pytest.mark.parametrize("status, entra", [
    ("pending", True), ("validated", True), ("rejected", False), ("reenvio", False), (None, False),
])
def test_envio_da_clinica_entra_na_fila_menos_o_rejeitado(monkeypatch, status, entra):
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
