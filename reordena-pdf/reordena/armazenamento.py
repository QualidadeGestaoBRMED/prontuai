"""
Cada documento vive em `dados/<sha256>/`:

    original.pdf   o arquivo enviado
    meta.json      nome e total de páginas
    leitura.json   uma `Leitura` por página (só existe depois do OCR)

O id é o hash do conteúdo: reenviar o mesmo PDF reaproveita o OCR já pago.
O estado do processamento (fila, progresso, erro) fica em memória.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from reordena.paginas import Leitura

DADOS = Path(os.getenv("REORDENA_DADOS") or Path(__file__).resolve().parents[1] / "dados")


@dataclass
class Estado:
    situacao: str  # processando | pronto | erro
    lidas: int = 0  # páginas que o OCR já terminou
    erro: str = ""


class Repositorio:
    def __init__(self, raiz: Path = DADOS):
        self.raiz = raiz
        self._estados: dict[str, Estado] = {}
        self._trava = threading.Lock()

    def pasta(self, doc_id: str) -> Path:
        if len(doc_id) != 64 or not all(c in "0123456789abcdef" for c in doc_id):
            raise KeyError(doc_id)
        return self.raiz / doc_id

    def salvar_original(self, conteudo: bytes) -> str:
        doc_id = hashlib.sha256(conteudo).hexdigest()
        pasta = self.pasta(doc_id)
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / "original.pdf").write_bytes(conteudo)
        return doc_id

    def caminho_original(self, doc_id: str) -> Path:
        caminho = self.pasta(doc_id) / "original.pdf"
        if not caminho.exists():
            raise KeyError(doc_id)
        return caminho

    def salvar_meta(self, doc_id: str, meta: dict) -> None:
        (self.pasta(doc_id) / "meta.json").write_text(json.dumps(meta, ensure_ascii=False))

    def meta(self, doc_id: str) -> dict:
        return json.loads((self.pasta(doc_id) / "meta.json").read_text())

    def salvar_leituras(self, doc_id: str, leituras: list[Leitura]) -> None:
        caminho = self.pasta(doc_id) / "leitura.json"
        temporario = caminho.with_suffix(".tmp")
        temporario.write_text(json.dumps([l.para_json() for l in leituras], ensure_ascii=False))
        temporario.replace(caminho)

    def leituras(self, doc_id: str) -> Optional[list[Leitura]]:
        caminho = self.pasta(doc_id) / "leitura.json"
        if not caminho.exists():
            return None
        return [Leitura.de_json(d) for d in json.loads(caminho.read_text())]

    # -- estado em memória ---------------------------------------------------

    def reservar(self, doc_id: str) -> bool:
        """Marca o documento como em processamento; False se já está ou já terminou."""
        with self._trava:
            atual = self._estados.get(doc_id)
            if atual and atual.situacao == "processando":
                return False
            if (self.pasta(doc_id) / "leitura.json").exists():
                return False
            self._estados[doc_id] = Estado("processando")
            return True

    def estado(self, doc_id: str) -> Estado:
        if (self.pasta(doc_id) / "leitura.json").exists():
            return Estado("pronto")
        return self._estados.get(doc_id) or Estado("erro", erro="Leitura interrompida; envie o arquivo de novo")

    def atualizar(self, doc_id: str, **campos) -> None:
        with self._trava:
            estado = self._estados.setdefault(doc_id, Estado("processando"))
            for chave, valor in campos.items():
                setattr(estado, chave, valor)
