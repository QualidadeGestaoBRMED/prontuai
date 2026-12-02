"""
Reconhece os documentos da BR MED que chegam pelo envio de ASO sem ser ASO.

Em novembro/2026, 74 documentos eram "Homologação de Atestado" ou "Atendimento
Assistencial" (modelos internos da BR MED, sem CNPJ de empresa nem exames do BR NET).
O fluxo os tratava como ASO: a consulta ao BR NET falhava com "cnpj é obrigatório e
deve ter 14 dígitos" e, em 11 dos 16 rejeitados pelo revisor, esse texto da máquina foi
o motivo que a clínica recebeu. Este módulo só dá nome ao tipo, para a mensagem dizer
o que o documento é; não muda a decisão do fluxo.

Só vale quando o texto não menciona um ASO: um PDF com o ASO e uma página de atestado
junta continua sendo ASO.
"""
from __future__ import annotations

import re
from typing import Optional

_ASO = re.compile(r"ATESTADO DE SA[ÚU]DE OCUPACIONAL|MEDICAL HEALTH CERTIFICATE|\bASO\b", re.IGNORECASE)

# (rótulo para a mensagem, padrão do título)
_TIPOS: tuple[tuple[str, re.Pattern], ...] = (
    ("Homologação de Atestado", re.compile(r"HOMOLOGA[ÇC][ÃA]O DE ATESTADO", re.IGNORECASE)),
    ("Atendimento Assistencial", re.compile(r"ATENDIMENTO ASSISTENCIAL", re.IGNORECASE)),
)


def nao_aso(markdown: Optional[str]) -> Optional[str]:
    """O rótulo do tipo quando o documento é um destes e não traz ASO; senão None."""
    if not markdown or _ASO.search(markdown):
        return None
    for rotulo, padrao in _TIPOS:
        if padrao.search(markdown):
            return rotulo
    return None


def mensagem(rotulo: str) -> str:
    return (
        f"Documento do tipo {rotulo}, que não é ASO: não há exames do BR NET para comparar. "
        "Conferir o documento manualmente."
    )
