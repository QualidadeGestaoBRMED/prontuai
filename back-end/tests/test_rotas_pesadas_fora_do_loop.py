"""
Rotas pesadas de leitura rodam no pool de threads, não no event loop (STC-1368, 21/12/2026).

O back-end roda com um processo só (o JobManager é em memória). Um handler `async def` que chama o banco síncrono
para o event loop inteiro enquanto espera a consulta: na produção eram 17 a 27 minutos por dia com o servidor
parado, somando a lista paginada, os envios do colaborador, o sino e o resumo do catálogo (9–10 s cada). Com `def`,
o FastAPI roda o handler numa thread e as outras requisições seguem.
"""
import inspect

import pytest

from app.api import v1_notifications
from app.api.v1 import documents, exams


@pytest.mark.parametrize("handler", [
    documents.list_documents_paged,
    documents.envios_do_colaborador,
    v1_notifications.list_notifications,
    exams.get_catalog_stats,
    exams.list_pendencies,
])
def test_rota_pesada_nao_e_corrotina(handler):
    assert not inspect.iscoroutinefunction(handler), handler.__name__
