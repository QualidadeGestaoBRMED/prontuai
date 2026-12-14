"""
"Apto com restrições" escrito pelo médico examinador no documento.

Caso real (teste da conduta por empresa, 09/12/2026): retorno ao trabalho depois de cirurgia de hérnia de disco, o
examinador escreve "paciente considerado APTO COM RESTRIÇÕES" e lista o que evitar; o modelo não lê isso e sugeria
liberar. Restrição do examinador nunca vira liberação automática: a sugestão passa a revisão, com o trecho para o
médico (conduta_sugerida). Não é feature do ml-exams (mudaria o contrato); a trava é do ProntuAI.

O ASO traz a opção impressa: "( ) APTO COM RESTRIÇÕES", "(X) APTO ( ) APTO COM RESTRIÇÕES ( ) INAPTO", ou a caixa
partida em duas linhas pelo OCR ("(" e ") APTO COM RESTRIÇÕES"). Opção desmarcada não conta; nem o rótulo do
formulário "APTO COM RESTRIÇÃO (DEFINA A RESTRIÇÃO):". Conta a opção marcada, a frase corrida e a observação solta
("Observações: APTO COM RESTRIÇÕES"). Medido em 12.448 aprovados (set–dez/2026): 220 documentos com a expressão, a
maior parte opção desmarcada.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

_FRASE = re.compile(r"\bAPT[OA]\s*,?\s+(?:COM|C/)\s*RESTRI")
# Caixa vazia logo antes, na mesma linha: "( ) APTO C/ RESTRIÇÃO", "() APTO", "[ ] APTO", "( ). APTO".
_CAIXA_VAZIA_ANTES = re.compile(r"[(\[]\s*[)\]]\W{0,3}$")
# Caixa partida pelo OCR: a linha começa com ")" ou "]" e a anterior termina em "(" ou "[".
_FECHA_CAIXA = re.compile(r"^\W{0,2}[)\]]\W{0,3}$")
_ROTULO = re.compile(r"DEFINA A RESTRI")
_NEGADO = re.compile(r"\bNAO\s+(?:ESTA\s+|E\s+|ENCONTRA-SE\s+)?$")


def _normalizar(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().upper()


def trecho(markdown: str) -> Optional[str]:
    """A linha (no texto original) em que o examinador registra "apto com restrições", ou None."""
    if not markdown or "RESTRI" not in _normalizar(markdown):
        return None
    linhas = markdown.split("\n")
    for i, linha in enumerate(linhas):
        n = _normalizar(linha)
        for m in _FRASE.finditer(n):
            antes = n[:m.start()]
            if _CAIXA_VAZIA_ANTES.search(antes) or _ROTULO.search(n) or _NEGADO.search(antes):
                continue
            if _FECHA_CAIXA.match(antes) and i > 0 and re.search(r"[(\[]\s*$", _normalizar(linhas[i - 1])):
                continue
            return re.sub(r"\s+", " ", linha.strip().lstrip("#").strip())[:300]
    return None
