from __future__ import annotations

import io
import subprocess
from pathlib import Path

from PyPDF2 import PdfReader, PdfWriter


def contar_paginas(caminho: Path) -> int:
    return len(PdfReader(str(caminho)).pages)


def reordenar(caminho: Path, ordem: list[int]) -> bytes:
    """Novo PDF com as páginas do original na `ordem` dada (números a partir de 1)."""
    leitor = PdfReader(str(caminho))
    escritor = PdfWriter()
    for numero in ordem:
        escritor.add_page(leitor.pages[numero - 1])
    saida = io.BytesIO()
    escritor.write(saida)
    return saida.getvalue()


def imagem_da_pagina(caminho: Path, numero: int, largura: int, destino: Path) -> Path:
    """PNG da página com `largura` px, gerado pelo pdftoppm uma vez e reaproveitado."""
    if not destino.exists():
        destino.parent.mkdir(parents=True, exist_ok=True)
        prefixo = destino.with_suffix("")
        subprocess.run(
            ["pdftoppm", "-f", str(numero), "-l", str(numero), "-scale-to-x", str(largura),
             "-scale-to-y", "-1", "-png", "-singlefile", str(caminho), str(prefixo)],
            check=True, capture_output=True, timeout=60,
        )
    return destino
