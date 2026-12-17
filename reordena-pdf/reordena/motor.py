"""
Ponte para o motor de OCR do ProntuAI.

Nada aqui reimplementa OCR: importa o `ocr_service` do back-end do ProntuAI e
chama a mesma leitura página a página que o fluxo de lá usa
(`processar_pdf_textract_sincrono_por_pagina`: repara o PDF, otimiza, manda cada
página ao Textract síncrono e marca o markdown com `<!-- pagina N -->`).

O back-end é achado em `PRONTUAI_BACKEND` ou, sem a variável, na pasta irmã
`../back-end`. O `.env` de lá é carregado pelo caminho porque o
`load_dotenv()` do ProntuAI procura o arquivo a partir da pasta corrente.
"""
from __future__ import annotations

import os
import sys
from functools import cache
from pathlib import Path
from typing import Callable, Optional

from reordena.paginas import Leitura, dividir_markdown

PRONTUAI_BACKEND = Path(
    os.getenv("PRONTUAI_BACKEND")
    or Path(__file__).resolve().parents[2] / "back-end"
)


@cache
def _ocr_service():
    if not (PRONTUAI_BACKEND / "app" / "services" / "ocr_service.py").exists():
        raise RuntimeError(f"Back-end do ProntuAI não encontrado em {PRONTUAI_BACKEND}")

    from dotenv import load_dotenv

    load_dotenv(PRONTUAI_BACKEND / ".env")
    sys.path.insert(0, str(PRONTUAI_BACKEND))
    from app.services import ocr_service

    if ocr_service.textract_client is None:
        raise RuntimeError("Textract indisponível: confira USE_TEXTRACT e as chaves AWS no .env do ProntuAI")
    return ocr_service


def ler_paginas(
    caminho_pdf: Path,
    total_paginas: int,
    progresso: Optional[Callable[[str], None]] = None,
) -> list[Leitura]:
    """Uma `Leitura` por página do PDF, na ordem original."""
    ocr = _ocr_service()
    layout: list[list] = []
    markdown = ocr.processar_pdf_textract_sincrono_por_pagina(
        str(caminho_pdf), progress_hook=progresso, layout=layout
    )
    return dividir_markdown(markdown, layout, total_paginas)
