"""
Nenhum dado de paciente sai nos logs nem nos traces (`pii.redigir`,
`RedacaoPiiFilter`, exportadores da telemetria). Dados fictícios.
"""
import io
import json
import logging

import pytest

from app.core import pii
from app.core.logging import JsonFormatter, RedacaoPiiFilter

CPF = "529.982.247-25"
CPF_CORRIDO = "52998224725"
CNPJ = "11.222.333/0001-81"
NOME = "MARIA FICTICIA DA SILVA"


@pytest.mark.parametrize("texto, esperado", [
    (f"paciente {CPF} ok", "paciente ***.***.***-25 ok"),
    (f'{{"cpf": "{CPF_CORRIDO}"}}', '{"cpf": "***"}'),
    ('{"cpf": "***.***.***-25"}', '{"cpf": "***.***.***-25"}'),
    (f"empresa {CNPJ}", "empresa **.***.***/****-81"),
    ("empresa 11222333000181", "empresa **.***.***/****-81"),
    (f"GET https://api/x?cnpj=11222333000181&passport=AB12345 200", "GET https://api/x?cnpj=***&passport=*** 200"),
    ("GET /v1/documents?search=Maria+Silva&page=2 HTTP/1.1", "GET /v1/documents?search=***&page=2 HTTP/1.1"),
    (f"erro em {{'patient_name': '{NOME}', 'idade': 40}}", "erro em {'patient_name': '***', 'idade': 40}"),
    ("DETAIL:  Failing row contains (1, MARIA FICTICIA, (x), null).", "DETAIL:  Failing row contains (***)"),
])
def test_redigir_tira_o_dado_do_paciente(texto, esperado):
    assert pii.redigir(texto) == esperado
    assert pii.redigir(esperado) == esperado


@pytest.mark.parametrize("texto", [
    "[JOB 2f633cf7-caeb-460b-b98a-c012c54f5eb4] 70% - validacao: 14 exames",
    "duração 0.12345678901 s em 2026-12-23T17:29:03.096381Z",
    "backup 20261223144840 gravado",
    "user_email=revisor@grupobrmed.com.br status=200 pedido=4817263",
    "source=prontuai_api cpf=*** passaporte=None",
])
def test_redigir_nao_mexe_no_que_nao_e_do_paciente(texto):
    assert pii.redigir(texto) == texto


def test_caminho_do_pdf_em_erro_de_arquivo_perde_o_nome():
    erro = OSError(28, "No space left on device", f"/app/uploads/{NOME.replace(' ', '_')}_ASO.pdf")
    limpo = pii.redigir(str(erro))
    assert "MARIA" not in limpo and "/app/uploads/arquivo#" in limpo and "No space left" in limpo
    assert pii.redigir(limpo) == limpo


def _logger(formatador):
    saida = io.StringIO()
    handler = logging.StreamHandler(saida)
    handler.addFilter(RedacaoPiiFilter())
    handler.setFormatter(formatador)
    logger = logging.Logger("teste.redacao")
    logger.addHandler(handler)
    return logger, saida


@pytest.mark.parametrize("formatador", [JsonFormatter(), logging.Formatter("%(levelname)s %(message)s")])
def test_mensagem_argumentos_extras_e_traceback_saem_limpos(formatador):
    logger, saida = _logger(formatador)
    logger.info("consulta de %s", CPF, extra={"alvo": CPF_CORRIDO})
    try:
        try:
            raise ValueError(f"cpf {CPF_CORRIDO}")
        except ValueError as causa:
            raise RuntimeError({"patient_name": NOME}) from causa
    except RuntimeError:
        logger.exception("falhou")
    texto = saida.getvalue()
    assert CPF not in texto and CPF_CORRIDO not in texto and NOME not in texto
    assert "***.***.***-25" in texto and "RuntimeError" in texto and "Traceback" in texto


def test_log_de_acesso_do_uvicorn_continua_formatavel():
    from uvicorn.logging import AccessFormatter

    args = ("127.0.0.1:1", "GET", f"/v1/documents?cpf={CPF_CORRIDO}", "1.1", 200)
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert RedacaoPiiFilter().filter(record)
    linha = AccessFormatter('%(client_addr)s "%(request_line)s" %(status_code)s', use_colors=False).format(record)
    assert CPF_CORRIDO not in linha and "cpf=***" in linha and "200" in linha


def test_falha_na_redacao_descarta_o_texto_em_vez_de_imprimir_cru():
    record = logging.LogRecord("x", logging.INFO, "", 0, f"{CPF} %d", ("não é número",), None)
    assert RedacaoPiiFilter().filter(record)
    assert CPF not in record.getMessage()


def test_trace_sai_sem_o_cpf_da_url_e_da_excecao(monkeypatch):
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    trace = pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from app.core.telemetry import _exportador_de_spans_redigido

    memoria = InMemorySpanExporter()
    provider = trace.TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(_exportador_de_spans_redigido(memoria)))
    tracer = provider.get_tracer("teste")
    with pytest.raises(ValueError):
        with tracer.start_as_current_span("GET") as span:
            span.set_attribute("http.url", f"https://api/x?cpf={CPF_CORRIDO}&passport=AB123")
            span.set_attribute("url.query", f"cpf={CPF_CORRIDO}")
            span.set_attribute("http.status_code", 200)
            raise ValueError(f"cpf {CPF}")
    with tracer.start_as_current_span("limpo") as span:
        span.set_attribute("http.status_code", 200)

    sujo, limpo = memoria.get_finished_spans()
    assert CPF_CORRIDO not in sujo.to_json() and CPF not in sujo.to_json() and "AB123" not in sujo.to_json()
    assert sujo.attributes["http.status_code"] == 200 and sujo.events[0].attributes["exception.type"] == "ValueError"
    assert limpo.attributes["http.status_code"] == 200


def test_log_exportado_sai_sem_a_excecao_crua(monkeypatch):
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    logs = pytest.importorskip("opentelemetry.sdk._logs")
    from opentelemetry.sdk._logs.export import SimpleLogRecordProcessor

    from app.core.telemetry import _handler_de_logs_redigido

    exportados = []

    class Exportador:
        def export(self, lote):
            exportados.extend(lote)

        def shutdown(self):
            pass

        def force_flush(self, *_):
            return True

    provider = logs.LoggerProvider()
    provider.add_log_record_processor(SimpleLogRecordProcessor(Exportador()))
    handler = _handler_de_logs_redigido(logging.INFO, provider)
    handler.addFilter(RedacaoPiiFilter())
    logger = logging.Logger("teste.otlp")
    logger.addHandler(handler)
    try:
        raise ValueError(f"cpf {CPF_CORRIDO} de {{'nome': '{NOME}'}}")
    except ValueError:
        logger.exception("falhou para %s", CPF)

    registro = exportados[0].log_record
    tudo = json.dumps([str(registro.body), {k: str(v) for k, v in registro.attributes.items()}])
    assert CPF not in tudo and CPF_CORRIDO not in tudo and NOME not in tudo
    assert registro.attributes["exception.type"] == "ValueError"
    assert "Traceback" in registro.attributes["exception.stacktrace"]


def test_erro_de_banco_nao_traz_os_valores_da_consulta():
    from app.core.database import user_db

    assert user_db.engine.hide_parameters is True


def test_validacao_nao_grava_arquivo_com_cpf(tmp_path, monkeypatch):
    from app.services import validacao_service

    monkeypatch.chdir(tmp_path)
    assert validacao_service.salvar_auditoria(CPF_CORRIDO, [], [], {}) == ""
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(validacao_service.settings, "SALVAR_ARQUIVOS_DE_DEPURACAO", True)
    assert CPF_CORRIDO not in validacao_service.salvar_auditoria(CPF_CORRIDO, [], [], {})
