#!/usr/bin/env python3
"""
Lê na imagem do PDF a marca da 1B do RX OIT dos documentos já processados (app/services/marca_oit_imagem.py).

O QUE RESOLVE
    Desde 21/12/2026 o processamento lê na imagem a caixa da 1B ("RADIOGRAFIA NORMAL: SIM / NÃO") que o OCR perdeu
    e grava o resultado no layout do documento. O que foi processado antes não tem essa leitura e o RX OIT continua
    "sem conclusão" na Checagem, na fila do médico e nas features até este script rodar.

O QUE É GRAVADO
    Só a chave `marcas.oit_1b` no layout do documento (`documento_layout`): resultado, página e a tinta medida em
    cada caixa. Nada de nome, CPF ou texto. Só documentos com formulário OIT cujo texto não decide a 1B e cujo PDF
    ainda está no disco (o arquivado fica de fora). Leitura local, sem rede.

DEPOIS
    A fila do médico guarda a alteração calculada na aprovação: para um documento já aprovado passar a contar o
    RX alterado lido aqui, rodar `scripts/calcular_alteracoes_medico.py --aplicar --todos`.

USO (dentro do contêiner do back-end)
    python scripts/marca_oit_imagem_backfill.py                       # dry-run: lê e conta, não grava
    python scripts/marca_oit_imagem_backfill.py --aplicar
    python scripts/marca_oit_imagem_backfill.py --desde 2026-11-15 --limite 50
"""
import argparse
import os
import sys
import time
from collections import Counter
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from app.core.database import user_db  # noqa: E402
from app.services import marca_oit_imagem  # noqa: E402

# Formulário OIT no texto (o mesmo critério de qual_rx._OIT, em SQL para filtrar no banco).
_SQL = text("""
    SELECT d.id, d.file_path
      FROM documents d
      JOIN documento_layout l ON l.document_id = d.id
     WHERE d.ocr_markdown ~* 'LEITURA OIT|PEQUENAS OPACIDADES|PROFUS[ÃA]O|QUALIDADE T[ÉE]CNICA|CONSISTENTE COM PNEUMOCONIOSE'
       AND d.ocr_markdown ~* 'RADIO(GRAFIA|LOGIA) NORMAL'
       AND NOT (l.layout ? 'marcas' AND l.layout -> 'marcas' ? 'oit_1b')
       AND (CAST(:desde AS timestamp) IS NULL OR d.uploaded_at >= CAST(:desde AS timestamp))
     ORDER BY d.uploaded_at DESC
""")


def _reordenacao(document) -> dict | None:
    """O `reordenacao_paginas` gravado no resultado do processamento (só a staging reordena no envio)."""
    # `get_document_by_id` já devolve o resultado como dict, não como texto.
    payload = document.result_payload
    r = payload.get("reordenacao_paginas") if isinstance(payload, dict) else None
    return r if isinstance(r, dict) else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     epilog="Sem --aplicar não grava nada.")
    parser.add_argument("--aplicar", action="store_true", help="grava (padrão é dry-run)")
    parser.add_argument("--desde", type=date.fromisoformat, help="só os enviados a partir desta data (AAAA-MM-DD)")
    parser.add_argument("--limite", type=int, default=0, help="só os N mais recentes (0 = todos)")
    args = parser.parse_args()

    session = user_db._get_session()
    try:
        linhas = session.execute(_SQL, {"desde": args.desde}).fetchall()
    finally:
        session.close()
    if args.limite:
        linhas = linhas[: args.limite]
    print(f"{len(linhas)} documento(s) com formulário OIT sem a marca lida | "
          f"{'GRAVANDO' if args.aplicar else 'DRY-RUN (use --aplicar)'}")

    contagem, falhas = Counter(), 0
    inicio = time.monotonic()
    for i, (document_id, file_path) in enumerate(linhas, 1):
        try:
            if not file_path or not os.path.exists(file_path):
                contagem["pdf fora do disco"] += 1
                continue
            document = user_db.get_document_by_id(document_id)
            layout = user_db.get_document_layout(document_id)
            if document is None or not layout:
                contagem["sem documento ou sem layout"] += 1
                continue
            # Reordenado sem regravar o PDF: o arquivo não está na numeração do layout.
            reordenacao = _reordenacao(document)
            if isinstance(reordenacao, dict) and reordenacao.get("alterada") and not reordenacao.get("arquivo_reordenado"):
                contagem["páginas fora da ordem do layout"] += 1
                continue
            marca_oit_imagem.anotar_layout(layout, file_path, document.ocr_markdown or "")
            marca = (layout.get("marcas") or {}).get("oit_1b")
            if marca is None:
                contagem["texto já decide ou 1B não achada"] += 1
                continue
            contagem[f"imagem: {marca['resultado'] or 'sem decisão'}"] += 1
            if args.aplicar:
                user_db.save_document_layout(document_id, layout)
        except Exception as e:  # noqa: BLE001 — só o tipo: a mensagem pode carregar trecho do laudo
            falhas += 1
            print(f"  falha em {document_id}: {type(e).__name__}")
            continue
        if i % 100 == 0:
            print(f"  {i}/{len(linhas)} ({time.monotonic() - inicio:.0f} s)")

    print(f"\n{sum(contagem.values())} visto(s) em {time.monotonic() - inicio:.0f} s, {falhas} falha(s)")
    for k, v in contagem.most_common():
        print(f"  {k}: {v}")
    return 0 if not falhas else 1


if __name__ == "__main__":
    sys.exit(main())
