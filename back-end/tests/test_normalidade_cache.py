"""Cache da leitura de normalidade (`GET /documents/{id}/normalidade`).

A lista da Conduta Médica pede a normalidade de cada linha ao abrir; na staging (1 CPU) as leituras saíam em fila.
O que não pode cair: a segunda leitura igual não recalcula, e correção do revisor, parecer novo ou texto do OCR
diferente recalculam. Falha e documento sem layout não ficam guardados.
"""
from types import SimpleNamespace

import pytest

from app.api.v1 import normalidade as rota
from app.models.user import UserRole

TABELA = [{"exame_brnet": "GLICEMIA DE JEJUM", "status": "encontrado"}]


class Banco:
    def __init__(self):
        self.correcoes = {}
        self.layout = {"linhas": []}
        self.markdown = "GLICEMIA 99 mg/dL"

    def get_document_by_id(self, did):
        return SimpleNamespace(id=did, ocr_markdown=self.markdown, result_payload={"tabela_comparacao": TABELA},
                               exams_ocr=["GLICEMIA DE JEJUM"], uploaded_by_user_id="u")

    def correcoes_normalidade(self, did):
        return dict(self.correcoes)

    def get_document_layout(self, did):
        return self.layout

    def get_document_feedback(self, did):
        return None


@pytest.fixture
def ambiente(monkeypatch):
    banco = Banco()
    chamadas = []
    monkeypatch.setattr(rota, "user_db", banco)
    monkeypatch.setattr(rota.ne, "HABILITADA", True)
    monkeypatch.setattr(rota.layout_ocr, "alinhar", lambda md, layout: [] if layout is not None else None)

    def avaliar(markdown, tabela, exames, linhas, correcoes):
        chamadas.append(dict(correcoes))
        return [], "brnet"

    monkeypatch.setattr(rota.ne, "avaliar", avaliar)
    rota._cache.clear()
    yield banco, chamadas
    rota._cache.clear()


def _ler(did="d1"):
    return rota.normalidade_do_documento(did, current_user=SimpleNamespace(role=UserRole.MEDICO, id="m"))


def test_segunda_leitura_igual_nao_recalcula(ambiente):
    _, chamadas = ambiente
    _ler()
    _ler()
    assert len(chamadas) == 1


def test_correcao_do_revisor_recalcula(ambiente):
    banco, chamadas = ambiente
    _ler()
    banco.correcoes = {"glicemia": {"valor": 150}}
    _ler()
    assert len(chamadas) == 2 and chamadas[-1] == {"glicemia": {"valor": 150}}


def test_texto_do_ocr_diferente_recalcula(ambiente):
    banco, chamadas = ambiente
    _ler()
    banco.markdown = "GLICEMIA 140 mg/dL"
    _ler()
    assert len(chamadas) == 2


def test_documentos_diferentes_nao_se_misturam(ambiente):
    _, chamadas = ambiente
    _ler("d1")
    _ler("d2")
    assert len(chamadas) == 2


def test_sem_layout_nao_guarda(ambiente):
    banco, chamadas = ambiente
    banco.layout = None
    _ler()
    _ler()
    assert len(chamadas) == 2


def test_falha_na_leitura_nao_guarda(ambiente, monkeypatch):
    _, chamadas = ambiente

    def quebra(*a):
        chamadas.append("x")
        raise ValueError("leitura")

    monkeypatch.setattr(rota.ne, "avaliar", quebra)
    _ler()
    _ler()
    assert chamadas == ["x", "x"]
