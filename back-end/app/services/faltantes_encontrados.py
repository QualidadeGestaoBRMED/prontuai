"""
Exame previsto que a Comparação deu como faltante, mas cujo laudo está no documento.

A Comparação Detalhada marca faltante quando o nome do exame do BRNET não casa com o que o OCR achou (o laudo diz
"Transaminase oxalacética" e o BRNET pede "TGO (AST)"). Para o médico e para a trava da conduta ("exame previsto
ausente nunca libera"), o exame conta como encontrado quando há prova forte de que o laudo veio:

- `valor_lido`: algum parâmetro do exame tem valor lido no laudo (`normalidade_exames`), como TGO 27 U/L ou
  toxicológico "negativo";
- `revisor`: o revisor marcou "faltante incorreto" no parecer do documento.

Não contam: o nome só na lista de procedimentos do ASO ou do pedido (o erro "só listado", o mais comum nas
divergências) e a conclusão lida pelos leitores da conduta. Decisão de 09/12/2026, para não liberar por engano.

Medido em 09/12/2026 na cópia de produção de 08/12 (aprovados desde 10/09): 616 faltantes em 342 documentos;
117 com valor lido, 86 com parecer do revisor (9 nos dois). Conferidos no texto do documento 30 dos 108 com valor lido
e sem parecer: nos 30 o laudo com o resultado está lá.

Não muda a Comparação, o status do documento nem a Checagem: vale só na tela do médico e na conduta.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Literal, Optional

from app.services import normalidade_exames as ne

logger = logging.getLogger(__name__)

Motivo = Literal["valor_lido", "revisor"]


def faltantes(tabela_comparacao: Iterable[Any]) -> list[str]:
    """Os exames previstos que a Comparação deu como faltantes, na ordem da tabela."""
    return [t["exame"] for t in tabela_comparacao or []
            if isinstance(t, dict) and t.get("status") == "faltante" and t.get("exame")]


def confirmados_pelo_revisor(parecer: Any) -> set[str]:
    """Exames que o revisor marcou como "faltante incorreto" (o exame estava no documento)."""
    itens = getattr(parecer, "issue_items", None) if parecer is not None else None
    if itens is None and isinstance(parecer, dict):
        itens = parecer.get("issue_items")
    exames = set()
    for it in itens or []:
        categoria = getattr(it, "categoria", None) if not isinstance(it, dict) else it.get("categoria")
        exame = getattr(it, "exame", None) if not isinstance(it, dict) else it.get("exame")
        if categoria == "FALTANTE_INCORRETO" and exame:
            exames.add(exame)
    return exames


def encontrados(markdown: str, tabela_comparacao: Iterable[Any], parecer: Any = None,
                linhas: Optional[list] = None, correcoes: Optional[dict[str, float]] = None) -> list[dict[str, Any]]:
    """Os faltantes com prova forte, cada um com o motivo e os valores lidos (vazio quando a prova é o revisor).
    O valor lido vem antes do revisor: a tela mostra o resultado."""
    tabela = list(tabela_comparacao or [])
    falt = faltantes(tabela)
    if not falt:
        return []
    revisor = confirmados_pelo_revisor(parecer)
    lidos = {i["exame"]: i["parametros"] for i in ne.avaliar_faltantes(markdown, tabela, linhas, correcoes)}
    saida = []
    for exame in falt:
        if exame in lidos:
            saida.append({"exame": exame, "motivo": "valor_lido", "parametros": lidos[exame]})
        elif exame in revisor:
            saida.append({"exame": exame, "motivo": "revisor", "parametros": []})
    return saida


def ausentes(markdown: str, tabela_comparacao: Iterable[Any], parecer: Any = None) -> list[str]:
    """Os faltantes sem prova forte: são estes que seguram a conduta."""
    achados = {e["exame"] for e in encontrados(markdown, tabela_comparacao, parecer)}
    return [e for e in faltantes(tabela_comparacao) if e not in achados]
