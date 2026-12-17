# Reordena PDF (MVP)

Reordena as páginas de um PDF a partir da leitura do OCR do ProntuAI.

```bash
./run.sh            # http://localhost:8010
```

Usa o venv e o `.env` de `../back-end` (ou de `PRONTUAI_BACKEND`). Nada
do ProntuAI é copiado: `reordena/motor.py` importa o `ocr_service` e chama a
mesma leitura página a página (`processar_pdf_textract_sincrono_por_pagina`).

## Como funciona

1. **Envio** (`POST /api/documentos`): o PDF é guardado em `dados/<sha256>/`. O id
   é o hash do arquivo, então reenviar o mesmo PDF não gasta Textract de novo.
2. **Leitura** (em segundo plano): o OCR roda uma vez e grava `leitura.json`
   com o texto, a confiança e as linhas com posição de cada página.
3. **Pistas** (`reordena/paginas.py`): tipo da página e "Página X de Y". São
   calculadas a cada consulta, a partir da leitura guardada, então mudar uma
   heurística não pede OCR novo.
4. **Estratégias** (`reordena/estrategias.py`): cada uma recebe as páginas e
   devolve uma ordem. Para criar outra, basta decorar a função com
   `@estrategia(...)`, e ela aparece na tela.
5. **Saída** (`POST /api/documentos/{id}/reordenado.pdf` com `{"ordem": [...]}`):
   o PDF com as páginas na ordem pedida.

Na tela é possível aplicar uma sugestão, arrastar as miniaturas (ou usar ← →) e
baixar o PDF.

## Testes

```bash
../back-end/venv/bin/python -m pytest tests
```
