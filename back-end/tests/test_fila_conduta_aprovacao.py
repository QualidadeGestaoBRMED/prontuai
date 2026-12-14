"""Fila da conduta na aprovação da Checagem: no máximo N documentos chamando o ml-exams ao mesmo tempo, documento
repetido não entra duas vezes, falha não para a fila e a abertura espera o documento que ainda está nela."""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from app.services.conduta import fila_aprovacao as fa


@pytest.fixture
def ambiente(monkeypatch):
    estado = {"ativos": 0, "pico": 0, "feitos": [], "lento": 0.05}
    trava = threading.Lock()

    def documento(document_id):
        return None if document_id == "sumiu" else SimpleNamespace(id=document_id)

    def sugerir(document):
        with trava:
            estado["ativos"] += 1
            estado["pico"] = max(estado["pico"], estado["ativos"])
        try:
            time.sleep(estado["lento"])
            if document.id == "ruim":
                raise ValueError("leitura quebrou")
            estado["feitos"].append(document.id)
            return {"conduta_sugerida": {"situacao_aso": "LIBERADO"}, "sugestao_id": 1}
        finally:
            with trava:
                estado["ativos"] -= 1

    monkeypatch.setattr(fa.user_db, "get_document_by_id", documento, raising=False)
    monkeypatch.setattr(fa, "sugerir_para_documento", sugerir)
    return estado


async def _rodar(fila, ids):
    fila.iniciar()
    for i in ids:
        fila.enfileirar(i)
    await asyncio.wait_for(fila._fila.join(), 5)


def test_no_maximo_tres_ao_mesmo_tempo(ambiente):
    async def caso():
        fila = fa.FilaConduta(paralelo=3)
        await _rodar(fila, [f"d{i}" for i in range(10)])
        await fila.parar()

    asyncio.run(caso())
    assert ambiente["pico"] == 3
    assert sorted(ambiente["feitos"]) == sorted(f"d{i}" for i in range(10))


def test_documento_repetido_e_falha_nao_param_a_fila(ambiente):
    async def caso():
        fila = fa.FilaConduta(paralelo=3)
        fila.iniciar()
        assert fila.enfileirar("a") is True
        assert fila.enfileirar("a") is False
        for i in ("ruim", "sumiu", "b"):
            fila.enfileirar(i)
        await asyncio.wait_for(fila._fila.join(), 5)
        assert fila._pendentes == {}
        # Depois de sair da fila, uma nova aprovação do mesmo documento entra de novo.
        assert fila.enfileirar("a") is True
        await asyncio.wait_for(fila._fila.join(), 5)
        await fila.parar()

    asyncio.run(caso())
    assert ambiente["feitos"] == ["a", "b", "a"]


def test_fila_desligada_nao_enfileira():
    assert fa.FilaConduta().enfileirar("x") is False


def test_abertura_espera_o_documento_da_fila(ambiente):
    ambiente["lento"] = 0.3

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        fila.enfileirar("a")
        await fila.aguardar("a", timeout=5)
        assert ambiente["feitos"] == ["a"]
        inicio = time.monotonic()
        await fila.aguardar("nunca-entrou", timeout=5)
        assert time.monotonic() - inicio < 0.05
        await fila.parar()

    asyncio.run(caso())


def test_abertura_nao_espera_alem_do_limite(ambiente):
    ambiente["lento"] = 1.0

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        fila.enfileirar("a")
        inicio = time.monotonic()
        await fila.aguardar("a", timeout=0.1)
        assert time.monotonic() - inicio < 0.5
        await fila.parar()

    asyncio.run(caso())


def test_abertura_fura_a_fila(ambiente):
    """O último de um lote não espera os outros: abriu, calcula na hora; a fila pula o documento quando chega nele."""
    ambiente["lento"] = 0.3

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        for i in ("a", "b", "c", "ultimo"):
            fila.enfileirar(i)
        await asyncio.sleep(0.05)  # o trabalhador pega o "a"
        inicio = time.monotonic()
        await fila.aguardar("ultimo", timeout=5)
        espera = time.monotonic() - inicio
        assert espera < 0.5  # não esperou "a", "b" e "c" (0,9 s)
        assert "ultimo" in ambiente["feitos"]
        await asyncio.wait_for(fila._fila.join(), 5)
        await fila.parar()

    asyncio.run(caso())
    assert sorted(ambiente["feitos"]) == ["a", "b", "c", "ultimo"]  # calculado uma vez só


def test_abertura_espera_o_que_a_fila_ja_esta_calculando(ambiente):
    ambiente["lento"] = 0.3

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        fila.enfileirar("a")
        await asyncio.sleep(0.05)  # o trabalhador já está no "a"
        await asyncio.gather(fila.aguardar("a", timeout=5), fila.aguardar("a", timeout=5))
        await fila.parar()

    asyncio.run(caso())
    assert ambiente["feitos"] == ["a"]


def test_paralelismo_padrao_e_seis(monkeypatch):
    import importlib

    monkeypatch.delenv("CONDUTA_FILA_PARALELO", raising=False)
    assert importlib.reload(fa).CONDUTA_FILA_PARALELO == 6


# Restart e falha do ml-exams (10/12/2026): a fila retoma os aprovados sem conduta e tenta de novo o que não guardou.

def test_ml_exams_sem_resposta_tenta_de_novo_ate_o_limite(monkeypatch):
    chamadas = []

    def sugerir(document):
        chamadas.append(document.id)
        return {"conduta_sugerida": None, "motivo_sem_sugestao": "CONFIANCA_BAIXA", "erro_modelo": "ReadTimeout"}

    monkeypatch.setattr(fa.user_db, "get_document_by_id", lambda i: SimpleNamespace(id=i), raising=False)
    monkeypatch.setattr(fa, "sugerir_para_documento", sugerir)
    monkeypatch.setattr(fa, "CONDUTA_RETENTAR_S", 0.01)
    monkeypatch.setattr(fa, "CONDUTA_RETENTATIVAS", 2)

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        fila.enfileirar("lento")
        await asyncio.sleep(0.3)
        await fila.parar()

    asyncio.run(caso())
    assert chamadas == ["lento"] * 3  # a primeira e mais duas


def test_nova_tentativa_para_quando_o_modelo_responde(monkeypatch):
    chamadas = []

    def sugerir(document):
        chamadas.append(document.id)
        if len(chamadas) == 1:
            return {"conduta_sugerida": None, "erro_modelo": "ReadTimeout"}
        return {"conduta_sugerida": {"situacao_aso": "LIBERADO"}, "sugestao_id": 7}

    monkeypatch.setattr(fa.user_db, "get_document_by_id", lambda i: SimpleNamespace(id=i), raising=False)
    monkeypatch.setattr(fa, "sugerir_para_documento", sugerir)
    monkeypatch.setattr(fa, "CONDUTA_RETENTAR_S", 0.01)
    monkeypatch.setattr(fa, "CONDUTA_RETENTATIVAS", 5)

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        fila.enfileirar("d1")
        await asyncio.sleep(0.3)
        assert not fila._tentativas
        await fila.parar()

    asyncio.run(caso())
    assert chamadas == ["d1", "d1"]


def test_ficha_que_falhou_tambem_tenta_de_novo(monkeypatch):
    chamadas = []

    def sugerir(document):
        chamadas.append(document.id)
        return {"conduta_sugerida": {"situacao_aso": "LIBERADO"}, "ficha_llm_falhou": len(chamadas) == 1}

    monkeypatch.setattr(fa.user_db, "get_document_by_id", lambda i: SimpleNamespace(id=i), raising=False)
    monkeypatch.setattr(fa, "sugerir_para_documento", sugerir)
    monkeypatch.setattr(fa, "CONDUTA_RETENTAR_S", 0.01)

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        fila.enfileirar("d1")
        await asyncio.sleep(0.3)
        await fila.parar()

    asyncio.run(caso())
    assert chamadas == ["d1", "d1"]


def test_retomar_poe_os_aprovados_sem_conduta_na_fila(monkeypatch):
    feitos, pedidos = [], []

    def aprovados(desde, limite=500, com_checagem=False):
        pedidos.append((desde, com_checagem))
        return ["a", "b", "a"]

    monkeypatch.setattr(fa.user_db, "aprovados_sem_conduta", aprovados, raising=False)
    monkeypatch.setattr(fa.user_db, "get_document_by_id", lambda i: SimpleNamespace(id=i), raising=False)
    monkeypatch.setattr(fa, "sugerir_para_documento", lambda d: feitos.append(d.id) or {"sugestao_id": 1})

    async def caso():
        fila = fa.FilaConduta(paralelo=2)
        fila.iniciar()
        entraram = await fila.retomar(dias=14)
        await asyncio.wait_for(fila._fila.join(), 5)
        await fila.parar()
        return entraram

    assert asyncio.run(caso()) == 2  # repetido não entra duas vezes
    assert sorted(feitos) == ["a", "b"]
    assert len(pedidos) == 1
    # Sem o ML logo após o envio (padrão desde a STC-1286), a retomada só pega os aprovados.
    assert pedidos[0][1] is False


def test_retomar_com_zero_dias_nao_consulta(monkeypatch):
    def nao_chama(desde, limite=500, com_checagem=False):
        raise AssertionError("não deveria consultar")

    monkeypatch.setattr(fa.user_db, "aprovados_sem_conduta", nao_chama, raising=False)

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        entraram = await fila.retomar(dias=0)
        await fila.parar()
        return entraram

    assert asyncio.run(caso()) == 0


def test_retomar_sem_banco_nao_quebra_o_startup(monkeypatch):
    def quebra(desde, limite=500, com_checagem=False):
        raise RuntimeError("banco fora")

    monkeypatch.setattr(fa.user_db, "aprovados_sem_conduta", quebra, raising=False)

    async def caso():
        fila = fa.FilaConduta(paralelo=1)
        fila.iniciar()
        entraram = await fila.retomar()
        await fila.parar()
        return entraram

    assert asyncio.run(caso()) == 0


def test_calculo_roda_nas_threads_da_fila_e_nao_no_executor_padrao(ambiente, monkeypatch):
    """A fila cheia não pode ocupar o executor padrão do asyncio (5 threads com 1 CPU): ali rodam a abertura da
    conduta e o dashboard."""
    nomes = []
    original = fa.sugerir_para_documento

    def sugerir(document):
        nomes.append(threading.current_thread().name)
        return original(document)

    monkeypatch.setattr(fa, "sugerir_para_documento", sugerir)

    async def caso():
        fila = fa.FilaConduta(paralelo=2)
        await _rodar(fila, ["a", "b", "c"])
        await fila.parar()
        assert fila._executor is None

    asyncio.run(caso())
    assert nomes and all(n.startswith("conduta-fila") for n in nomes)
