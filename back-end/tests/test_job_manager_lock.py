"""
Lock do JobManager entre o loop principal e as threads de processamento.

Incidentes de 29/10, 06/11 e 11/12/2026: `JobManager._lock` era um `asyncio.Lock`, usado pelo loop do uvicorn e
pelos `asyncio.run()` das threads de `v1_brmed._run_background_job_in_thread`. Na disputa entre threads o lock se
prendia ao loop de uma delas; o acquire seguinte levantava "is bound to a different event loop". Em 11/12 um job
gravou o documento e não conseguiu se marcar como concluído (o watchdog o fechou como falho 15 min depois); em 06/11
todo upload seguinte deu 500 até o restart.

Roda sem banco: `PYTHONPATH=back-end pytest back-end/tests/test_job_manager_lock.py -q --noconftest`.
"""
import ast
import asyncio
import importlib.util
import sys
import threading
import time
import types
from datetime import timedelta
from pathlib import Path

import pytest

ARQUIVO = Path(__file__).resolve().parents[1] / "app" / "core" / "job_manager.py"


@pytest.fixture
def jm(monkeypatch):
    """Carrega o job_manager num módulo próprio, sem banco (o JobManager só referencia `user_db`)."""
    if "app.core.database" not in sys.modules:
        banco = types.ModuleType("app.core.database")
        banco.user_db = types.SimpleNamespace()
        monkeypatch.setitem(sys.modules, "app.core.database", banco)
    spec = importlib.util.spec_from_file_location("job_manager_sob_teste", ARQUIVO)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_lock_e_de_thread_e_nao_de_event_loop(jm):
    manager = jm.JobManager()
    assert isinstance(manager._lock, type(threading.Lock()))


def test_nenhuma_secao_do_lock_faz_await():
    """Um threading.Lock segurado através de um await travaria o loop principal: as seções só mexem no dicionário."""
    arvore = ast.parse(ARQUIVO.read_text(encoding="utf-8"))
    blocos = [
        n for n in ast.walk(arvore)
        if isinstance(n, (ast.With, ast.AsyncWith)) and "self._lock" in ast.unparse(n.items[0].context_expr)
    ]
    assert blocos, "nenhum bloco com self._lock encontrado"
    assert not [b.lineno for b in blocos if isinstance(b, ast.AsyncWith)]
    assert not [b.lineno for b in blocos if any(isinstance(x, ast.Await) for x in ast.walk(b))]


def test_threads_com_asyncio_run_e_loop_principal_concluem_todos_os_jobs(jm, monkeypatch):
    """O cenário de produção: várias threads, cada uma com seu asyncio.run, e o loop principal consultando jobs."""
    # Seção crítica mais longa que a real, para a disputa acontecer em todo teste (com o asyncio.Lock antigo este
    # teste falha na primeira centena de jobs com "bound to a different event loop").
    for metodo in ("start", "complete", "update_progress"):
        original = getattr(jm.Job, metodo)

        def lento(self, *args, _original=original, **kwargs):
            time.sleep(0.0002)
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(jm.Job, metodo, lento)

    manager = jm.JobManager()
    manager._persist_enabled = False
    erros: list[str] = []
    ids: list[str] = []
    guarda = threading.Lock()

    def worker(rodadas: int) -> None:
        for _ in range(rodadas):
            async def job() -> str:
                job_id = await manager.create_job("document_processing")
                await manager.start_job(job_id)
                await manager.update_job_progress(job_id, 50, "ocr", "processando")
                await manager.complete_job(job_id, {"status": "success"})
                return job_id

            try:
                job_id = asyncio.run(asyncio.wait_for(job(), timeout=5))
                with guarda:
                    ids.append(job_id)
            except Exception as exc:  # noqa: BLE001 — o teste conta qualquer falha
                with guarda:
                    erros.append(f"{type(exc).__name__}: {exc}")

    parar = threading.Event()

    async def loop_principal() -> None:
        while not parar.is_set():
            await manager.list_jobs(limit=5)
            await manager.collect_stale_jobs(timedelta(hours=1))
            await asyncio.sleep(0.001)

    principal = threading.Thread(target=lambda: asyncio.run(loop_principal()), daemon=True)
    principal.start()
    threads = [threading.Thread(target=worker, args=(40,), daemon=True) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    parar.set()
    principal.join(timeout=10)

    assert not erros, erros[:3]
    assert not any(t.is_alive() for t in threads), "thread travada no lock"
    assert len(ids) == 240
    assert all(manager._jobs[i].status == jm.JobStatus.COMPLETED for i in ids)


def test_limpeza_de_jobs_antigos_roda_dentro_do_create_job(jm):
    """`_cleanup_old_jobs` virou síncrona e roda com o lock já adquirido (threading.Lock não é reentrante)."""
    manager = jm.JobManager(max_jobs_history=3, cleanup_after_hours=1)
    manager._persist_enabled = False
    antigos = []
    for _ in range(3):
        job = jm.Job(str(jm.uuid.uuid4()), "document_processing")
        job.complete({})
        job.completed_at = jm.datetime.utcnow() - timedelta(hours=2)
        manager._jobs[job.job_id] = job
        antigos.append(job.job_id)

    novo = asyncio.run(manager.create_job("document_processing"))

    assert list(manager._jobs) == [novo]
