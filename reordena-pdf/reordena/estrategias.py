"""
Estratégias de ordenação: cada uma recebe as páginas (na ordem original) e
devolve a nova ordem como lista de números de página do PDF original.

Para criar outra, basta decorar uma função com `@estrategia(...)`: ela aparece
na API e na tela sem mexer em mais nada.
"""
from __future__ import annotations

from typing import Callable

from reordena.paginas import Pagina

Estrategia = Callable[[list[Pagina]], list[int]]

ESTRATEGIAS: dict[str, tuple[str, Estrategia]] = {}


def estrategia(nome: str, descricao: str) -> Callable[[Estrategia], Estrategia]:
    def registrar(funcao: Estrategia) -> Estrategia:
        ESTRATEGIAS[nome] = (descricao, funcao)
        return funcao

    return registrar


@estrategia("original", "Ordem em que as páginas chegaram")
def original(paginas: list[Pagina]) -> list[int]:
    return [p.numero for p in paginas]


# Regra (definida em 10/12/2026): ASO sempre primeiro, voucher sempre por último.
# O meio ainda é provisório.
ORDEM_TIPOS = (
    "aso",
    "ficha_clinica",
    "audiometria",
    "acuidade_visual",
    "espirometria",
    "eletrocardiograma",
    "eletroencefalograma",
    "imagem",
    "laboratorio",
    "toxicologico",
    "psicologico",
    "outro",
    "encaminhamento",
    "em_branco",
    "voucher",
)


@estrategia("por_tipo", "ASO primeiro, voucher por último e o resto agrupado por tipo, mantendo a ordem dentro de cada grupo")
def por_tipo(paginas: list[Pagina]) -> list[int]:
    posicao = {tipo: i for i, tipo in enumerate(ORDEM_TIPOS)}
    return [p.numero for p in sorted(paginas, key=lambda p: (posicao.get(p.tipo, len(posicao)), p.numero))]


def sugerir(paginas: list[Pagina]) -> list[dict]:
    return [
        {"nome": nome, "descricao": descricao, "ordem": funcao(paginas)}
        for nome, (descricao, funcao) in ESTRATEGIAS.items()
    ]


def validar_ordem(ordem: list[int], total_paginas: int) -> None:
    """A ordem tem que usar cada página do original exatamente uma vez."""
    if sorted(ordem) != list(range(1, total_paginas + 1)):
        raise ValueError(f"A ordem precisa conter cada página de 1 a {total_paginas} exatamente uma vez")
