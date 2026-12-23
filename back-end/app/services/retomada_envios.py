"""Retomada dos envios interrompidos pela parada do back-end (STC-1252).

O envio roda numa thread do próprio processo. Quando o container é trocado (deploy) ou cai, o job fica no banco como
`pending`/`in_progress` e ninguém o termina: a clínica só era avisada 15 min depois, pelo watchdog. No startup, os jobs
que o processo anterior deixou pela metade são refeitos a partir do PDF guardado, com o mesmo `job_id`: a tela da
clínica, que consulta o job, segue como se nada tivesse acontecido.

- Só com `RETOMAR_ENVIOS_NO_STARTUP=true` (composes de staging e produção). Fora deles dois back-ends podem dividir o
  mesmo banco, e um tomaria os jobs vivos do outro.
- Só com um worker (`WORKERS=1`): com mais, o reinício de um levaria os jobs dos vizinhos.
- Cada envio é retomado no máximo `RETOMADAS_MAXIMAS` vezes, para um PDF que derruba o processo não o derrubar para
  sempre. O que não dá para retomar vira falha na hora, com aviso para reenviar.
"""
from __future__ import annotations

import asyncio
import logging
import os
import queue
import threading
from datetime import datetime, timedelta
from typing import Any, Callable

from app.core.database import user_db
from app.core.job_manager import Job, job_manager

logger = logging.getLogger(__name__)

RETOMADAS_MAXIMAS = 2
# O watchdog já encerra o job parado há 15 min; a folga cobre o back-end que ficou horas fora do ar.
JANELA_HORAS = 24
EM_PARALELO = 3

MENSAGEM_RETOMADA = "Retomando o processamento após uma atualização do sistema"
MENSAGEM_FALHA = "O processamento foi interrompido por uma atualização do sistema. Reenvie o arquivo."


class EnvioNaoRetomavel(Exception):
    """Falta o PDF ou algum dado do envio: só resta avisar quem enviou."""


def ligada() -> bool:
    if os.getenv("RETOMAR_ENVIOS_NO_STARTUP", "false").lower() != "true":
        return False
    if os.getenv("WORKERS", "1") != "1":
        logger.warning("[RETOMADA] Desligada: exige WORKERS=1")
        return False
    return True


def _falhar(job: Job, motivo: str) -> None:
    from app.core.job_watchdog import notificar_falha

    logger.warning("[RETOMADA] Job %s não retomado: %s", job.job_id, motivo)
    asyncio.run(job_manager.fail_job(job.job_id, MENSAGEM_FALHA))
    filename = (job.metadata or {}).get("filename") or "Documento"
    try:
        notificar_falha(
            job,
            titulo="Processamento interrompido",
            mensagem=f"O processamento de '{filename}' foi interrompido por uma atualização do sistema. "
                     "Reenvie o arquivo.",
        )
    except Exception as exc:  # noqa: BLE001 — o job já está como falho; o aviso é complemento
        logger.warning("[RETOMADA] Job %s: aviso não gravado: %s", job.job_id, type(exc).__name__)


def _retomar(job: Job, refazer: Callable[[Job], None]) -> None:
    if int((job.metadata or {}).get("retomadas") or 0) > RETOMADAS_MAXIMAS:
        _falhar(job, f"já retomado {RETOMADAS_MAXIMAS} vezes")
        return
    try:
        refazer(job)
    except EnvioNaoRetomavel as exc:
        _falhar(job, str(exc))
    except Exception as exc:  # noqa: BLE001 — um envio com erro não impede os outros
        logger.exception("[RETOMADA] Job %s: falha ao retomar", job.job_id)
        _falhar(job, type(exc).__name__)


def retomar_no_startup(refazer: Callable[[Job], None], agora: datetime | None = None) -> list[threading.Thread]:
    """Toma os jobs deixados pelo processo anterior e os refaz em segundo plano. Devolve as threads abertas.

    Roda antes de o servidor aceitar requisição: todo job ativo no banco é do processo anterior. `refazer` processa o
    envio até o fim, ou levanta `EnvioNaoRetomavel`.
    """
    if not ligada():
        return []
    agora = agora or datetime.utcnow()
    registros: list[dict[str, Any]] = user_db.tomar_jobs_interrompidos(
        criados_desde=agora - timedelta(hours=JANELA_HORAS), criados_ate=agora, mensagem=MENSAGEM_RETOMADA,
    )
    if not registros:
        return []
    logger.warning("[RETOMADA] %d envio(s) interrompido(s) voltam ao processamento", len(registros))

    fila: queue.SimpleQueue[Job] = queue.SimpleQueue()
    for registro in registros:
        fila.put(job_manager.adotar(registro))

    def trabalhar() -> None:
        while True:
            try:
                job = fila.get_nowait()
            except queue.Empty:
                return
            _retomar(job, refazer)

    # daemon, como a thread do envio: um deploy novo não espera por elas, e o job volta a ser retomado.
    threads = [
        threading.Thread(target=trabalhar, daemon=True, name=f"retomada-{i}")
        for i in range(min(EM_PARALELO, len(registros)))
    ]
    for t in threads:
        t.start()
    return threads
