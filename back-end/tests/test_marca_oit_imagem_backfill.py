"""scripts/marca_oit_imagem_backfill.py: documento com as páginas fora da ordem do layout não pode ser lido."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_CAMINHO = Path(__file__).resolve().parents[1] / "scripts" / "marca_oit_imagem_backfill.py"


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("marca_oit_imagem_backfill", _CAMINHO)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.mark.parametrize("reordenacao, grava", [
    ({"alterada": True, "arquivo_reordenado": False}, False),
    ({"alterada": True, "arquivo_reordenado": True}, True),
    (None, True),
])
def test_pula_pdf_que_nao_esta_na_ordem_do_layout(script, monkeypatch, tmp_path, reordenacao, grava):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF")
    # O resultado chega como dict, do jeito que `get_document_by_id` devolve.
    documento = SimpleNamespace(result_payload={"reordenacao_paginas": reordenacao}, ocr_markdown="")
    gravados = []
    sessao = SimpleNamespace(
        execute=lambda *_: SimpleNamespace(fetchall=lambda: [("doc-1", str(pdf))]), close=lambda: None)
    monkeypatch.setattr(script, "user_db", SimpleNamespace(
        _get_session=lambda: sessao,
        get_document_by_id=lambda _: documento,
        get_document_layout=lambda _: {"linhas": []},
        save_document_layout=lambda document_id, layout: gravados.append(document_id),
    ))
    monkeypatch.setattr(script.marca_oit_imagem, "anotar_layout",
                        lambda layout, *_: layout.update(marcas={"oit_1b": {"resultado": "normal"}}))
    monkeypatch.setattr(sys, "argv", ["marca_oit_imagem_backfill.py", "--aplicar"])
    script.main()
    assert gravados == (["doc-1"] if grava else [])
