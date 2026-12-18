"""
Qual ordem de tipos de página os documentos do ProntuAI costumam seguir.

    python scripts/ordem_comum.py dados/sequencias.jsonl

Entrada: a saída de `extrair_sequencias.py`. Para cada par de tipos que aparecem
juntos num documento, conta qual vem antes (pela primeira página de cada um).
A ordem de consenso é a que ganha mais confrontos diretos (Copeland), com a
posição média desempatando. Depois mede quantos documentos já chegam nessa
ordem, isto é, quantos não precisariam de nenhum ajuste.
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from itertools import combinations, groupby
from statistics import median

IGNORAR = {"em_branco"}  # não tem lugar próprio na ordem


def blocos(tipos: list[str]) -> list[str]:
    """Tipos na ordem em que aparecem, juntando páginas seguidas do mesmo tipo."""
    return [t for t, _ in groupby(t for t in tipos if t not in IGNORAR)]


def primeiras_posicoes(tipos: list[str]) -> dict[str, float]:
    """Posição relativa (0 a 1) da primeira página de cada tipo."""
    vistos: dict[str, float] = {}
    n = max(len(tipos) - 1, 1)
    for i, t in enumerate(tipos):
        if t not in IGNORAR:
            vistos.setdefault(t, i / n)
    return vistos


def consenso(documentos: list[list[str]]) -> tuple[list[str], dict, dict, Counter]:
    antes: dict[tuple[str, str], int] = defaultdict(int)  # (a, b) -> docs com a antes de b
    posicoes: dict[str, list[float]] = defaultdict(list)
    presenca: Counter = Counter()

    for tipos in documentos:
        primeiras = primeiras_posicoes(tipos)
        presenca.update(primeiras.keys())
        for t, p in primeiras.items():
            posicoes[t].append(p)
        for a, b in combinations(primeiras, 2):
            if primeiras[a] < primeiras[b]:
                antes[a, b] += 1
            else:
                antes[b, a] += 1

    tipos = list(presenca)
    vitorias = {
        t: sum(1 for o in tipos if o != t and antes[t, o] > antes[o, t]) for t in tipos
    }
    ordem = sorted(tipos, key=lambda t: (-vitorias[t], median(posicoes[t])))
    return ordem, antes, posicoes, presenca


def segue(sequencia: list[str], ordem: list[str]) -> bool:
    posicao = {t: i for i, t in enumerate(ordem)}
    rank = [posicao[t] for t in sequencia]
    return rank == sorted(rank) and len(rank) == len(set(rank))


def main(caminho: str) -> None:
    registros = [json.loads(l) for l in open(caminho, encoding="utf-8") if l.strip()]
    documentos = [r["t"] for r in registros]
    multi = [d for d in documentos if len(blocos(d)) >= 2]
    print(f"{len(documentos)} documentos lidos página a página; {len(multi)} com 2+ tipos (os que importam para ordem)")
    print(f"período: {min(r['d'] for r in registros)} a {max(r['d'] for r in registros)}")
    print(f"páginas: mediana {median(len(d) for d in documentos)}, máx {max(len(d) for d in documentos)}")

    paginas = Counter(t for d in documentos for t in d)
    print(f"\nTipo de cada página ({sum(paginas.values())} páginas):")
    for t, n in paginas.most_common():
        print(f"  {t:22s} {n:6d}  {100 * n / sum(paginas.values()):5.1f}%")

    ordem, antes, posicoes, presenca = consenso(multi)
    print("\nOrdem de consenso (tipo · em quantos docs aparece · posição mediana da 1ª página):")
    for i, t in enumerate(ordem, 1):
        print(f"  {i:2d}. {t:22s} {presenca[t]:5d} docs   posição {median(posicoes[t]):.2f}")

    print("\nQuão decidido é cada passo (doc com os dois tipos: % em que o de cima vem antes):")
    for a, b in zip(ordem, ordem[1:]):
        juntos = antes[a, b] + antes[b, a]
        if juntos:
            print(f"  {a:>20s} antes de {b:<20s} {100 * antes[a, b] / juntos:5.1f}%  (n={juntos})")

    conformes = sum(segue(blocos(d), ordem) for d in multi)
    print(f"\nJá chegam na ordem de consenso: {conformes} de {len(multi)} ({100 * conformes / len(multi):.1f}%)")

    print("\nSequências de blocos mais comuns:")
    for seq, n in Counter(" → ".join(blocos(d)) for d in multi).most_common(12):
        print(f"  {n:5d}  {seq}")

    por_clinica: dict[str, list[bool]] = defaultdict(list)
    for r in registros:
        if len(blocos(r["t"])) >= 2:
            por_clinica[r["c"] or "-"].append(segue(blocos(r["t"]), ordem))
    grandes = [(c, v) for c, v in por_clinica.items() if len(v) >= 20]
    if grandes:
        taxas = sorted(100 * sum(v) / len(v) for _, v in grandes)
        print(
            f"\nClínicas com 20+ docs: {len(grandes)}. % já na ordem, por clínica: "
            f"mín {taxas[0]:.0f}%, mediana {median(taxas):.0f}%, máx {taxas[-1]:.0f}%"
        )


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "dados/sequencias.jsonl")
