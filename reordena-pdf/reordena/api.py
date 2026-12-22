from __future__ import annotations

import logging
import re
from pathlib import Path
from urllib.parse import quote

from fastapi import BackgroundTasks, FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from reordena import estrategias, motor, pdf
from reordena.armazenamento import Repositorio
from reordena.paginas import Pagina

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("reordena")

ESTATICO = Path(__file__).resolve().parents[1] / "static"
LIMITE_BYTES = 50 * 1024 * 1024

app = FastAPI(title="Reordena PDF")
repo = Repositorio()


def _ler(doc_id: str) -> None:
    try:
        total = repo.meta(doc_id)["total_paginas"]
        leituras = motor.ler_paginas(
            repo.caminho_original(doc_id),
            total,
            progresso=lambda texto: repo.atualizar(doc_id, lidas=_lidas(texto)),
        )
        repo.salvar_leituras(doc_id, leituras)
        repo.atualizar(doc_id, situacao="pronto", lidas=total)
    except Exception as erro:
        logger.exception("Falha na leitura do documento %s", doc_id[:12])
        repo.atualizar(doc_id, situacao="erro", erro=str(erro))


_RE_PROGRESSO = re.compile(r"P[áa]gina (\d+)/\d+")


def _lidas(texto: str) -> int:
    """O OCR avisa 'Página N/T' ANTES de ler a página N: já terminou N-1."""
    m = _RE_PROGRESSO.search(texto)
    return int(m.group(1)) - 1 if m else 0


def _doc_id_valido(doc_id: str) -> None:
    try:
        repo.caminho_original(doc_id)
    except KeyError:
        raise HTTPException(404, "Documento não encontrado")


@app.get("/api/ordem-padrao")
def ordem_padrao():
    return estrategias.ORDEM_TIPOS


@app.post("/api/documentos")
async def enviar(arquivo: UploadFile, tarefas: BackgroundTasks):
    conteudo = await arquivo.read()
    if len(conteudo) > LIMITE_BYTES:
        raise HTTPException(413, "Arquivo acima de 50 MB")
    if not conteudo.startswith(b"%PDF"):
        raise HTTPException(415, "O arquivo não é um PDF")

    doc_id = repo.salvar_original(conteudo)
    try:
        total = pdf.contar_paginas(repo.caminho_original(doc_id))
    except Exception:
        raise HTTPException(422, "Não foi possível abrir o PDF")
    repo.salvar_meta(doc_id, {"nome": arquivo.filename, "total_paginas": total})

    if repo.reservar(doc_id):
        tarefas.add_task(_ler, doc_id)
    return {"id": doc_id}


@app.get("/api/documentos/{doc_id}")
def consultar(doc_id: str):
    _doc_id_valido(doc_id)
    meta = repo.meta(doc_id)
    estado = repo.estado(doc_id)
    resposta = {
        "id": doc_id, **meta, **vars(estado),
        "ordem_padrao": estrategias.ORDEM_TIPOS, "paginas": [], "estrategias": [],
    }

    leituras = repo.leituras(doc_id)
    if leituras is not None:
        paginas = [Pagina.de_leitura(l) for l in leituras]
        resposta["paginas"] = [p.resumo() for p in paginas]
        resposta["estrategias"] = estrategias.sugerir(paginas)
    return resposta


@app.get("/api/documentos/{doc_id}/original.pdf")
def original(doc_id: str):
    _doc_id_valido(doc_id)
    return FileResponse(repo.caminho_original(doc_id), media_type="application/pdf")


class PedidoReordenacao(BaseModel):
    ordem: list[int]


@app.post("/api/documentos/{doc_id}/reordenado.pdf")
def reordenado(doc_id: str, pedido: PedidoReordenacao):
    _doc_id_valido(doc_id)
    meta = repo.meta(doc_id)
    try:
        estrategias.validar_ordem(pedido.ordem, meta["total_paginas"])
    except ValueError as erro:
        raise HTTPException(422, str(erro))

    conteudo = pdf.reordenar(repo.caminho_original(doc_id), pedido.ordem)
    nome = Path(meta.get("nome") or "documento.pdf").stem + " - reordenado.pdf"
    return Response(
        conteudo,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nome)}"},
    )


LARGURAS = {"miniatura": 360, "grande": 1100}


@app.get("/api/documentos/{doc_id}/paginas/{numero}.png")
def imagem(doc_id: str, numero: int, tamanho: str = "miniatura"):
    _doc_id_valido(doc_id)
    if tamanho not in LARGURAS:
        raise HTTPException(422, "tamanho deve ser miniatura ou grande")
    if not 1 <= numero <= repo.meta(doc_id)["total_paginas"]:
        raise HTTPException(404, "Página não existe")
    largura = LARGURAS[tamanho]
    caminho = pdf.imagem_da_pagina(
        repo.caminho_original(doc_id), numero, largura,
        repo.pasta(doc_id) / "imagens" / f"{numero}-{largura}.png",
    )
    return FileResponse(caminho, media_type="image/png", headers={"Cache-Control": "max-age=86400"})


@app.get("/")
def inicio():
    return FileResponse(ESTATICO / "index.html")


app.mount("/static", StaticFiles(directory=ESTATICO), name="static")
