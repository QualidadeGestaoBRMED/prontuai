"""
Sequência de tipos de página de cada documento do ProntuAI, sem texto.

Roda ONDE O BANCO ESTÁ (dentro do container da API), com o classificador
concatenado na frente, para nenhum texto de documento sair do servidor:

    cat reordena/paginas.py scripts/extrair_sequencias.py \
      | ssh ec2-user@HOST 'docker exec -i prontuai-backend python -' \
      > dados/sequencias.jsonl

Uma linha JSON por documento: {"d": "2026-11-03", "c": "<clinic_id>", "t": ["aso", "ficha_clinica", ...]}.
Só entram documentos lidos página a página (com o marcador `<!-- pagina N -->`).
"""
import json
import os
import sys

try:  # rodando local, com o pacote; no servidor os nomes vêm do paginas.py concatenado
    from reordena.paginas import _RE_PAGINA, dividir_markdown, tipo_da_pagina
except ImportError:
    pass

import psycopg2

url = os.environ["DATABASE_URL"].replace("postgresql+psycopg2://", "postgresql://")
conexao = psycopg2.connect(url)
cursor = conexao.cursor(name="sequencias")  # cursor no servidor: não carrega tudo na memória
cursor.itersize = 200
cursor.execute(
    """
    SELECT uploaded_at::date, clinic_id, ocr_markdown
    FROM documents
    WHERE ocr_markdown LIKE '%<!-- pagina %'
    """
)

total = 0
for data, clinica, markdown in cursor:
    paginas = [int(n) for n in _RE_PAGINA.findall(markdown)]
    if not paginas:
        continue
    leituras = dividir_markdown(markdown, [], max(paginas))
    print(json.dumps({"d": str(data), "c": clinica, "t": [tipo_da_pagina(l) for l in leituras]}))
    total += 1

print(f"{total} documentos", file=sys.stderr)
