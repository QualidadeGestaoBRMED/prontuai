#!/usr/bin/env python3
"""
Calcula a alteração dos documentos já aprovados, para a tela do médico listar só o aprovado com alteração.

O QUE RESOLVE
    Desde 04/12/2026 a Conduta Médica só lista o documento aprovado na Checagem que tem alteração: valor fora
    da faixa do laudo ou exame qualitativo alterado (app/services/conduta/alteracao.py). A aprovação calcula
    isso na hora; o que foi aprovado antes do deploy não tem cálculo e continua aparecendo para o médico até
    este script rodar.

    Também recalcula as linhas de uma versão anterior da regra (alteracao.VERSAO), quando a leitura melhora.

O QUE É GRAVADO
    Uma linha por documento em `documento_alteracoes`: os nomes dos exames alterados e a situação, nunca valor,
    nome ou CPF. Lista vazia tira o documento da tela do médico. Leitura local, sem LLM.

USO (dentro do contêiner do back-end)
    python scripts/calcular_alteracoes_medico.py              # dry-run: conta, não grava
    python scripts/calcular_alteracoes_medico.py --aplicar
    python scripts/calcular_alteracoes_medico.py --aplicar --todos   # recalcula até os já calculados
"""
import argparse
import os
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.database import user_db  # noqa: E402
from app.services.conduta import alteracao  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     epilog="Sem --aplicar não grava nada.")
    parser.add_argument("--aplicar", action="store_true", help="grava (padrão é dry-run)")
    parser.add_argument("--todos", action="store_true", help="recalcula também os já calculados nesta versão")
    parser.add_argument("--limite", type=int, default=0, help="só os N aprovados mais recentes (0 = todos)")
    args = parser.parse_args()

    ids = user_db.aprovados_para_alteracao(alteracao.VERSAO, todos=args.todos)
    if args.limite:
        ids = ids[: args.limite]
    print(f"{len(ids)} documento(s) aprovado(s) a calcular | versão {alteracao.VERSAO} | "
          f"{'GRAVANDO' if args.aplicar else 'DRY-RUN (use --aplicar)'}")

    # Regras da empresa e do protocolo (que retém, encaminha...) lidas uma vez para o lote.
    from app.services.conduta.fila_aprovacao import regras_atuais

    regras = regras_atuais()
    if regras is None:
        print("  AVISO: regras de conduta não carregadas; a fila sai só por laboratório e laudo")
    contagem, por_exame, falhas = Counter(), Counter(), 0
    inicio = time.monotonic()
    for i, document_id in enumerate(ids, 1):
        try:
            document = user_db.get_document_by_id(document_id)
            if document is None:
                continue
            lista = alteracao.alteracoes_do_documento(document, regras)
            if args.aplicar:
                user_db.registrar_alteracoes_documento(document_id, lista, alteracao.VERSAO)
        except Exception as e:  # noqa: BLE001 — só o tipo: a mensagem pode carregar trecho do laudo
            falhas += 1
            print(f"  falha em {document_id}: {type(e).__name__}")
            continue
        contagem["com alteração" if lista else "sem alteração"] += 1
        por_exame.update({item.split(":")[0] for item in lista})
        if i % 200 == 0:
            print(f"  {i}/{len(ids)} ({time.monotonic() - inicio:.0f} s)")

    total = sum(contagem.values())
    print(f"\n{total} calculado(s) em {time.monotonic() - inicio:.0f} s, {falhas} falha(s)")
    for k, v in contagem.most_common():
        print(f"  {k}: {v} ({v / total:.1%})" if total else f"  {k}: {v}")
    print("Exames que mais aparecem alterados:")
    for exame, n in por_exame.most_common(15):
        print(f"  {exame}: {n}")
    return 0 if not falhas else 1


if __name__ == "__main__":
    sys.exit(main())
