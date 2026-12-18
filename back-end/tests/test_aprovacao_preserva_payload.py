"""
A aprovação junta o que a Checagem manda ao payload guardado, em vez de substituí-lo (11/12/2026).

No documento aberto pelo link fora da página carregada, a Checagem mandava só quem revisou e quando, e o payload
inteiro (nome do paciente, comparação) sumia; o da lista vem compacto, com o texto do OCR nulo.
"""
import asyncio

from fastapi import BackgroundTasks

from app.models.document import DocumentUpdate
from app.models.user import UserRole
from tests.patch_documento_falso import BancoDoPatch, carregar, documento_do_patch, usuario

GUARDADO = {
    "patient_name": "Maria Fictícia da Silva",
    "tabela_comparacao": [{"exame": "Glicemia", "status": "encontrado"}],
    "ocr_result": {"text": "texto completo do OCR", "pages": 3},
}


def aprovar_com(monkeypatch, result_payload):
    banco = BancoDoPatch(documento_do_patch(uploaded_by_user_id="clinica", result_payload=dict(GUARDADO)))
    documents = carregar(monkeypatch, "app.api.v1.documents", banco)
    monkeypatch.setattr(documents.fila_conduta, "CONDUTA_NA_APROVACAO", False)
    asyncio.run(
        documents.update_document(
            document_id="doc1",
            payload=DocumentUpdate(validation_status="validated", result_payload=result_payload),
            background_tasks=BackgroundTasks(),
            current_user=usuario("revisora", UserRole.CHECKER),
        )
    )
    return banco.gravado["result_payload"]


def test_so_quem_revisou_nao_apaga_o_resto(monkeypatch):
    gravado = aprovar_com(monkeypatch, {"reviewed_by": "revisora@grupobrmed.com.br", "reviewed_at": "2026-12-11T21:02:09Z"})
    assert gravado["patient_name"] == "Maria Fictícia da Silva"
    assert gravado["tabela_comparacao"] == GUARDADO["tabela_comparacao"]
    assert gravado["ocr_result"]["text"] == "texto completo do OCR"
    assert gravado["reviewed_by"] == "revisora@grupobrmed.com.br"


def test_payload_compacto_da_lista_nao_apaga_o_ocr(monkeypatch):
    compacto = {**GUARDADO, "ocr_result": {"text": None, "pages": 3}, "reviewed_by": "revisora@grupobrmed.com.br"}
    gravado = aprovar_com(monkeypatch, compacto)
    assert gravado["ocr_result"] == {"text": "texto completo do OCR", "pages": 3}


def test_valor_novo_substitui_o_guardado(monkeypatch):
    gravado = aprovar_com(monkeypatch, {"approvalReason": "cliente autorizou", "patient_name": "Maria F. da Silva"})
    assert gravado["approvalReason"] == "cliente autorizou"
    assert gravado["patient_name"] == "Maria F. da Silva"
