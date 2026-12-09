"""
STC-1068: extração da ficha clínica — regras primeiro, 4o mini só completa.

Sem rede: o cliente `OpenAI` é trocado por mock e `ler_ficha_regras` por um módulo falso
(o leitor por regras é escrito em paralelo, em `app/services/ficha_clinica_regras.py`).
Texto de ficha fictício.
"""
import sys
import types
from unittest.mock import MagicMock

import pytest
from openai.lib._parsing._completions import type_to_response_format_param

from app.core.pii_redaction import VazamentoDeDadoCadastral
from app.models.ficha_clinica import ficha_vazia
from app.services import ficha_clinica as servico
from app.services.ficha_clinica import RespostaFichaLLM, extrair_ficha

TEXTO = (
    "FICHA MÉDICA\n"
    "Hipertensão arterial: (X) Sim ( ) Não\n"
    "Diabetes: ( ) Sim (X) Não\n"
    "Medicamentos em uso: Losartana 50mg 1x ao dia\n"
    "Fumante: nega\n"
    "PA: 130 x 85 mmHg   FC: 72 bpm\n"
    "Observações: visão monocular à direita\n"
)


def _regras(ficha):
    """Instala um `app.services.ficha_clinica_regras` falso devolvendo `ficha`."""
    modulo = types.ModuleType("app.services.ficha_clinica_regras")
    modulo.ler_ficha_regras = MagicMock(return_value=ficha)
    return modulo


@pytest.fixture
def regras(monkeypatch):
    def instalar(ficha):
        modulo = _regras(ficha)
        monkeypatch.setitem(sys.modules, "app.services.ficha_clinica_regras", modulo)
        return modulo.ler_ficha_regras

    return instalar


def _resposta_llm() -> RespostaFichaLLM:
    """Resposta do LLM com tudo nao_informado."""
    return RespostaFichaLLM.model_validate(ficha_vazia().model_dump(exclude={"fonte"}))


@pytest.fixture
def openai_mock(monkeypatch):
    """Troca `OpenAI` no serviço; devolve (classe mockada, cliente) para configurar a resposta."""
    classe = MagicMock(name="OpenAI")
    cliente = MagicMock(name="cliente")
    classe.return_value.__enter__.return_value = cliente
    classe.return_value.__exit__.return_value = False
    monkeypatch.setattr(servico, "OpenAI", classe)

    def responder(resposta: RespostaFichaLLM | None, refusal=None):
        mensagem = MagicMock()
        mensagem.parsed = resposta
        mensagem.refusal = refusal
        cliente.chat.completions.parse.return_value = MagicMock(choices=[MagicMock(message=mensagem)])

    return classe, cliente, responder


def _ficha_regras_com_hipertensao():
    ficha = ficha_vazia()
    ficha.condicoes.hipertensao.valor = "sim"
    ficha.condicoes.hipertensao.trecho = "Hipertensão arterial: (X) Sim"
    ficha.sinais_vitais.pa_sistolica = 130
    return ficha


# (a) ------------------------------------------------------------------------

def test_regras_decidem_e_llm_nao_sobrescreve(regras, openai_mock):
    regras(_ficha_regras_com_hipertensao())
    _, _, responder = openai_mock
    responder(_resposta_com_vitais_e_hipertensao())

    ficha = extrair_ficha(TEXTO)

    assert ficha is not None
    assert ficha.condicoes.hipertensao.valor == "sim"
    assert ficha.condicoes.hipertensao.trecho == "Hipertensão arterial: (X) Sim"
    assert ficha.sinais_vitais.pa_sistolica == 130  # regra vence
    assert ficha.sinais_vitais.pa_diastolica == 85  # null nas regras, entra do LLM
    assert ficha.fonte == "regras+llm"


def _resposta_com_vitais_e_hipertensao() -> RespostaFichaLLM:
    dados = ficha_vazia().model_dump(exclude={"fonte"})
    dados["condicoes"]["hipertensao"] = {"valor": "nao", "trecho": "Diabetes: ( ) Sim (X) Não"}
    dados["sinais_vitais"]["pa_sistolica"] = 999
    dados["sinais_vitais"]["pa_diastolica"] = 85
    return RespostaFichaLLM.model_validate(dados)


# (b) ------------------------------------------------------------------------

def test_llm_completa_nao_informado(regras, openai_mock):
    regras(_ficha_regras_com_hipertensao())
    _, cliente, responder = openai_mock
    resposta = ficha_vazia().model_dump(exclude={"fonte"})
    resposta["medicamentos"]["anti_hipertensivo"] = {"valor": "sim", "trecho": "Losartana 50mg"}
    # Espaço e caixa diferentes do texto: a conferência normaliza.
    resposta["condicoes"]["diabetes"] = {"valor": "nao", "trecho": "diabetes: ( ) sim (x)  não"}
    resposta["anamnese"]["tabagismo"] = {"valor": "nao", "trecho": "Fumante: nega"}
    resposta["outros_achados_relevantes"] = ["visão monocular"]
    responder(RespostaFichaLLM.model_validate(resposta))

    ficha = extrair_ficha(TEXTO)

    assert ficha.medicamentos.anti_hipertensivo.valor == "sim"
    assert ficha.condicoes.diabetes.valor == "nao"
    assert ficha.anamnese.tabagismo.valor == "nao"
    assert ficha.outros_achados_relevantes == ["visão monocular"]
    assert ficha.fonte == "regras+llm"

    kwargs = cliente.chat.completions.parse.call_args.kwargs
    assert kwargs["temperature"] == 0
    assert kwargs["response_format"] is RespostaFichaLLM


def test_sem_regras_fonte_e_llm(regras, openai_mock):
    regras(ficha_vazia())
    _, _, responder = openai_mock
    resposta = ficha_vazia().model_dump(exclude={"fonte"})
    resposta["medicamentos"]["anti_hipertensivo"] = {"valor": "sim", "trecho": "Losartana"}
    responder(RespostaFichaLLM.model_validate(resposta))

    ficha = extrair_ficha(TEXTO)

    assert ficha.fonte == "llm"
    assert ficha.medicamentos.anti_hipertensivo.valor == "sim"


def test_usar_llm_false_nao_chama_openai(regras, openai_mock):
    regras(_ficha_regras_com_hipertensao())
    classe, _, _ = openai_mock

    ficha = extrair_ficha(TEXTO, usar_llm=False)

    assert ficha.fonte == "regras"
    classe.assert_not_called()


# (c) ------------------------------------------------------------------------

def test_trecho_inexistente_volta_a_nao_informado(regras, openai_mock):
    regras(_ficha_regras_com_hipertensao())
    _, _, responder = openai_mock
    resposta = ficha_vazia().model_dump(exclude={"fonte"})
    resposta["medicamentos"]["insulina"] = {"valor": "sim", "trecho": "Insulina NPH 10 UI"}
    resposta["condicoes"]["epilepsia_convulsao"] = {"valor": "sim", "trecho": None}
    resposta["medicamentos"]["anti_hipertensivo"] = {"valor": "sim", "trecho": "Losartana 50mg"}
    responder(RespostaFichaLLM.model_validate(resposta))

    ficha = extrair_ficha(TEXTO)

    assert ficha.medicamentos.insulina.valor == "nao_informado"
    assert ficha.medicamentos.insulina.trecho is None
    assert ficha.condicoes.epilepsia_convulsao.valor == "nao_informado"
    assert ficha.medicamentos.anti_hipertensivo.valor == "sim"


def test_so_trechos_inventados_devolve_regras(regras, openai_mock):
    regras(_ficha_regras_com_hipertensao())
    _, _, responder = openai_mock
    resposta = ficha_vazia().model_dump(exclude={"fonte"})
    resposta["medicamentos"]["insulina"] = {"valor": "sim", "trecho": "Insulina NPH"}
    responder(RespostaFichaLLM.model_validate(resposta))

    ficha = extrair_ficha(TEXTO)

    assert ficha.fonte == "regras"
    assert ficha.medicamentos.insulina.valor == "nao_informado"


# (d) ------------------------------------------------------------------------

@pytest.mark.parametrize("falha", [ConnectionError("rede"), ValueError("saída inválida")])
def test_falha_da_openai_devolve_regras(regras, openai_mock, falha):
    regras(_ficha_regras_com_hipertensao())
    _, cliente, _ = openai_mock
    cliente.chat.completions.parse.side_effect = falha

    ficha = extrair_ficha(TEXTO)

    assert ficha is not None
    assert ficha.fonte == "regras"
    assert ficha.condicoes.hipertensao.valor == "sim"


def test_recusa_devolve_regras(regras, openai_mock):
    regras(_ficha_regras_com_hipertensao())
    _, _, responder = openai_mock
    responder(None, refusal="não posso ajudar")

    assert extrair_ficha(TEXTO).fonte == "regras"


def test_saida_invalida_no_pydantic_devolve_regras(regras, openai_mock):
    regras(_ficha_regras_com_hipertensao())
    _, _, responder = openai_mock
    responder({"sinais_vitais": {"pa_sistolica": "alto"}})  # dict fora do schema

    assert extrair_ficha(TEXTO).fonte == "regras"


def test_falha_sem_regras_devolve_none(regras, openai_mock):
    regras(ficha_vazia())
    _, cliente, _ = openai_mock
    cliente.chat.completions.parse.side_effect = RuntimeError("timeout")

    assert extrair_ficha(TEXTO) is None


def test_regras_quebradas_nao_derrubam(monkeypatch, openai_mock):
    modulo = types.ModuleType("app.services.ficha_clinica_regras")
    modulo.ler_ficha_regras = MagicMock(side_effect=KeyError("x"))
    monkeypatch.setitem(sys.modules, "app.services.ficha_clinica_regras", modulo)
    _, cliente, _ = openai_mock
    cliente.chat.completions.parse.side_effect = RuntimeError("timeout")

    assert extrair_ficha(TEXTO) is None


# (e) ------------------------------------------------------------------------

def test_vazamento_no_payload_nao_chama_openai(regras, openai_mock, monkeypatch):
    regras(_ficha_regras_com_hipertensao())
    classe, _, _ = openai_mock

    def acusar(texto, valores_conhecidos=()):
        raise VazamentoDeDadoCadastral("Dado cadastral sobreviveu à redação: CPF")

    monkeypatch.setattr(servico, "verificar_payload", acusar)

    ficha = extrair_ficha(TEXTO)

    classe.assert_not_called()
    assert ficha.fonte == "regras"


def test_texto_enviado_e_o_redigido(regras, openai_mock):
    regras(ficha_vazia())
    _, cliente, responder = openai_mock
    responder(_resposta_llm())

    extrair_ficha(TEXTO + "Paciente: Fulano Ciclano de Tal\n", valores_conhecidos=["Fulano Ciclano de Tal"])

    enviado = cliente.chat.completions.parse.call_args.kwargs["messages"][1]["content"]
    assert "Fulano" not in enviado
    assert "Losartana" in enviado


# (f) ------------------------------------------------------------------------

def _conferir_estrito(no, caminho="$"):
    if isinstance(no, dict):
        if no.get("type") == "object" or "properties" in no:
            props = set(no.get("properties", {}))
            assert no.get("additionalProperties") is False, f"{caminho}: additionalProperties"
            assert set(no.get("required", [])) == props, f"{caminho}: required incompleto"
        assert "default" not in no, f"{caminho}: default não é aceito no modo estrito"
        for chave, valor in no.items():
            _conferir_estrito(valor, f"{caminho}.{chave}")
    elif isinstance(no, list):
        for i, item in enumerate(no):
            _conferir_estrito(item, f"{caminho}[{i}]")


def test_schema_enviado_e_estrito():
    # O SDK converte `response_format=RespostaFichaLLM` exatamente por esta função.
    formato = type_to_response_format_param(RespostaFichaLLM)

    assert formato["type"] == "json_schema"
    assert formato["json_schema"]["strict"] is True
    schema = formato["json_schema"]["schema"]
    _conferir_estrito(schema)
    assert "fonte" not in schema["properties"]
    assert set(schema["properties"]) == {
        "sinais_vitais", "anamnese", "condicoes", "exame_fisico", "historico_familiar",
        "medicamentos", "outros_achados_relevantes",
    }


def test_trecho_que_e_so_pergunta_ou_opcao_nao_prova_nada():
    from app.services.ficha_clinica import _normalizar, trecho_existe
    texto = _normalizar("Cirurgia?\nNão\nSim\nQuais? Apendicectomia em 2019")
    assert not trecho_existe("Cirurgia?", texto)
    assert not trecho_existe("Sim", texto)
    assert not trecho_existe("(X)", texto)
    assert trecho_existe("Quais? Apendicectomia em 2019", texto)


def test_questionario_sem_marca_e_detectado():
    from app.services.ficha_clinica import questionario_sem_marca
    pares = "\n".join(f"Pergunta {i}?\nNão\nSim" for i in range(6))
    assert questionario_sem_marca(pares)
    assert not questionario_sem_marca("Anamnese: Nega doenças crônicas. Não faz uso de medicamentos.")


def test_regiao_da_ficha_corta_laudos_e_mantem_a_ficha():
    from app.services.ficha_clinica import regiao_da_ficha
    laudo = "\n".join(f"LAUDO DE LABORATORIO linha {i}" for i in range(300))
    ficha = "Ficha Médica Periódico\nAnamnese: Nega doenças crônicas.\nSinais Vitais\n120\n80"
    texto = laudo + "\n" + ficha + "\n" + laudo
    regiao = regiao_da_ficha(texto)
    assert "Nega doenças crônicas" in regiao and "120" in regiao
    assert len(regiao) < len(texto) / 2
    assert regiao_da_ficha("texto corrido sem marca nenhuma") == "texto corrido sem marca nenhuma"


def test_cache_evita_segunda_chamada_e_muda_com_a_versao_do_prompt(tmp_path, monkeypatch):
    import app.services.ficha_clinica as fc
    from app.models.ficha_clinica import ficha_vazia
    monkeypatch.setenv("FICHA_CACHE_DIR", str(tmp_path))
    vazia = ficha_vazia().model_dump()
    vazia.pop("fonte")
    resposta = fc.RespostaFichaLLM.model_validate(vazia)
    chamadas = []
    monkeypatch.setattr(fc, "_chamar_llm", lambda t: chamadas.append(t) or resposta)
    assert fc._chamar_llm_com_cache("ficha x") is not None
    assert fc._chamar_llm_com_cache("ficha x") is not None
    assert len(chamadas) == 1
    monkeypatch.setattr(fc, "PROMPT_VERSAO", "outra")
    fc._chamar_llm_com_cache("ficha x")
    assert len(chamadas) == 2
