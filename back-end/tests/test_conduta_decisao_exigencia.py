"""Decisão do médico com ação obrigatória (contrato v3.1): a regra exige reter o ASO ou inapto; o médico pode
registrar outra conduta, sempre com justificativa, inclusive para uma mais rígida (RETIDO → INAPTO)."""
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import conduta
from app.core.auth import require_conduta


class Banco:
    def __init__(self, acao):
        self.acao = acao
        self.decisoes = []

    def get_document_by_id(self, document_id):
        return object()

    def obter_conduta_exibicao(self, document_id, exibicao_id=None, user_id=None):
        return {"id": 1, "situacao_aso": None, "versao_modelo": "v", "user_id": "u", "exibido_em": datetime(2026, 12, 8),
                "acao_obrigatoria": self.acao}

    def registrar_conduta_decisao(self, *args):
        self.decisoes.append(args)
        return {"id": len(self.decisoes), "registrado_em": datetime(2026, 12, 8)}


def _cliente(monkeypatch, acao):
    banco = Banco(acao)
    monkeypatch.setattr(conduta, "user_db", banco)
    app = FastAPI()
    app.include_router(conduta.router, prefix="/v1")
    app.dependency_overrides[require_conduta] = lambda: type(
        "U", (), {"id": "u", "email": "medico@teste", "role": "MEDICO", "clinic_id": None})()
    return TestClient(app), banco


def _decidir(cliente, situacao, observacao=None):
    return cliente.post("/v1/documents/d1/conduta-decisao", json={
        "exibicao_id": 1, "conduta_final": {"situacao_aso": situacao, "observacao": observacao},
        "decidido_em": "2026-12-08T12:00:00Z"})


@pytest.mark.parametrize("acao,exigida", [("reter_aso", "RETIDO"), ("inapto", "INAPTO")])
def test_seguir_a_exigencia_dispensa_justificativa(monkeypatch, acao, exigida):
    cliente, banco = _cliente(monkeypatch, acao)
    assert _decidir(cliente, exigida).status_code == 201
    assert len(banco.decisoes) == 1


@pytest.mark.parametrize("outra", ["LIBERADO", "LIBERADO_COM_ENCAMINHAMENTO", "INAPTO"])
def test_mudar_a_exigencia_pede_justificativa(monkeypatch, outra):
    cliente, banco = _cliente(monkeypatch, "reter_aso")
    assert _decidir(cliente, outra).status_code == 422
    assert _decidir(cliente, outra, "   ").status_code == 422
    assert banco.decisoes == []
    assert _decidir(cliente, outra, "Cardiologista avaliou e liberou").status_code == 201


def test_sem_exigencia_a_observacao_continua_opcional(monkeypatch):
    cliente, _ = _cliente(monkeypatch, None)
    assert _decidir(cliente, "LIBERADO").status_code == 201
