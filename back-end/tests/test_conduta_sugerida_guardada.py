"""Trilha do ml-exams por documento: cada chamada vira uma linha (resposta ou falha), e abrir de novo com as mesmas
features reaproveita a última resposta sem chamar o POST /prever."""
import httpx
import pytest

from app.services.conduta import conduta_sugerida as cs

MD = "ATESTADO DE SAUDE OCUPACIONAL\nTipo de exame: PERIODICO\nPressao arterial: 120 x 80 mmHg\n"
RESPOSTA = {"versao_modelo": "teste-v1", "versao_features": cs.VERSAO_FEATURES,
            "resultados": [{"caso_id": "x", "prob_encaminhamento": 0.05, "zona": "liberar", "fatores": [],
                            "especialidades": {}, "features_ausentes": 6}]}


class Memoria:
    def __init__(self):
        self.linhas = []
        self.calculos = {}

    def ler_calculo(self, entrada_hash):
        c = self.calculos.get(entrada_hash)
        return {**self.linhas[c[0] - 1], "ficha_fonte": c[1]} if c else None

    def gravar_calculo(self, entrada_hash, sugestao_id, ficha_fonte):
        self.calculos[entrada_hash] = (sugestao_id, ficha_fonte)

    def ler(self, features_hash):
        ok = [l for l in self.linhas if l["features_hash"] == features_hash and l["resposta"] is not None]
        return ok[-1] if ok else None

    def gravar(self, features_hash, features, versao_modelo, resposta, status_http, erro, duracao_ms, request_id):
        self.linhas.append({"id": len(self.linhas) + 1, "features_hash": features_hash, "versao_modelo": versao_modelo,
                            "resposta": resposta, "status_http": status_http, "erro": erro, "duracao_ms": duracao_ms,
                            "request_id": request_id, "criado_em": "2026-11-25T00:00:00"})
        return len(self.linhas)


@pytest.fixture(autouse=True)
def sem_openai(monkeypatch):
    """Os testes nunca chamam a OpenAI: ficha só por regras, salvo onde o teste liga o 4o mini com um falso."""
    monkeypatch.setattr(cs, "CONDUTA_FICHA_LLM", False)
    cs._ficha_plana_cache.cache_clear()
    yield
    cs._ficha_plana_cache.cache_clear()


@pytest.fixture
def chamadas(monkeypatch):
    feitas = []

    def falso(casos, request_id=None, protocolo=None):
        feitas.append(casos)
        return RESPOSTA

    monkeypatch.setattr(cs, "_chamar_modelo", falso)
    return feitas


def test_segunda_abertura_reaproveita_a_resposta(chamadas):
    memoria = Memoria()
    a = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    b = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert len(chamadas) == 1
    assert a["conduta_sugerida"]["situacao_aso"] == b["conduta_sugerida"]["situacao_aso"] == "LIBERADO"
    assert a["sugestao_guardada_em"] is None and b["sugestao_guardada_em"]
    assert a["sugestao_id"] == b["sugestao_id"] == 1
    linha = memoria.linhas[0]
    assert linha["status_http"] == 200 and linha["request_id"] and linha["duracao_ms"] >= 0
    assert linha["resposta"] == RESPOSTA


def test_features_novas_chamam_o_modelo_de_novo(chamadas):
    memoria = Memoria()
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    # Outro pedido no BR NET muda os exames obrigatórios, e com eles as features.
    cs.sugerir(MD, "2026-11-25", [], [], ["AUDIOMETRIA TONAL OCUPACIONAL"], memoria)
    assert len(chamadas) == 2


def test_exame_ausente_vale_mesmo_com_resposta_guardada(chamadas):
    memoria = Memoria()
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    r = cs.sugerir(MD, "2026-11-25", ["AUDIOMETRIA"], [], [], memoria)
    assert len(chamadas) == 1
    assert r["conduta_sugerida"]["situacao_aso"] == "RETIDO"


def test_falha_fica_na_trilha_e_a_proxima_abertura_tenta_de_novo(monkeypatch, chamadas):
    resposta_ok = cs._chamar_modelo

    def caiu(casos, request_id=None, protocolo=None):
        raise httpx.ConnectError("fora do ar")

    monkeypatch.setattr(cs, "_chamar_modelo", caiu)
    monkeypatch.setattr(cs, "_saude", lambda: "sem resposta")
    memoria = Memoria()
    r = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert r["conduta_sugerida"] is None and r["motivo_sem_sugestao"] == "CONFIANCA_BAIXA"
    assert memoria.linhas[0]["resposta"] is None and memoria.linhas[0]["erro"] == "ConnectError"
    monkeypatch.setattr(cs, "_chamar_modelo", resposta_ok)
    r = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert r["conduta_sugerida"]["situacao_aso"] == "LIBERADO" and len(memoria.linhas) == 2


def test_nada_identificavel_vai_para_o_modelo(chamadas):
    cs.sugerir(MD, "2026-11-25", [], [], [], Memoria())
    enviadas = chamadas[0][0]["features"]
    assert not [k for k in enviadas if cs._nunca_sai(k)]


def test_contrato_v13_confianca_da_zona_achado_contexto_e_motivos():
    resp = {"versao_modelo": "ml-exams-v13", "resultados": [{
        "prob_encaminhamento": 0.6551, "zona": "encaminhar", "confianca_zona": 0.798,
        "fatores": [
            {"feature": "ficha_pa_sistolica", "tipo": "achado", "valor": "150.0", "valor_texto": "150", "peso": 0.69},
            {"feature": "atividade_nr_37", "tipo": "contexto", "valor": "sim", "valor_texto": "sim", "peso": 0.44},
            {"feature": "ecg_achado_repolarizacao", "tipo": "achado", "valor": "sim", "valor_texto": "sim", "peso": 0.11},
        ],
        "especialidades": {"cardiologia": 0.683, "endocrinologia": 0.634},
        "motivos_por_especialidade": {"cardiologia": ["pressao_arterial", "ecg"], "endocrinologia": ["imc"]},
        "features_ausentes": 6}]}
    c = cs._conduta_da_resposta(resp, [], {})["conduta_sugerida"]
    assert c["confianca"] == 0.798
    assert c["fatores"] == ["PA sistólica: 150", "Eletrocardiograma: alteração da repolarização"]
    assert c["contexto"] == ["Plataforma de petróleo (NR-37): sim"]
    assert c["explicacao"] == "Encaminhar para cardiologia (pressão arterial, ECG); endocrinologia (IMC)."


def test_ficha_com_4o_mini_ligado_passa_valores_conhecidos_e_chama_uma_vez(monkeypatch, chamadas):
    vistos = []

    def extrair_falso(texto, *, usar_llm=True, valores_conhecidos=(), falhas=None):
        vistos.append((usar_llm, valores_conhecidos))
        return None

    monkeypatch.setattr(cs, "CONDUTA_FICHA_LLM", True)
    monkeypatch.setattr(cs._fc, "extrair_ficha", extrair_falso)
    memoria = Memoria()
    for _ in range(3):  # aprovação + duas aberturas: o 4o mini é chamado uma vez só
        r = cs.sugerir(MD, "2026-11-25", [], [], [], memoria, ("12345678909", "FULANO DE TAL"))
    assert vistos == [(True, ("12345678909", "FULANO DE TAL"))]
    assert r["ficha_fonte"] == "sem_ficha"


def test_ficha_so_regras_com_a_variavel_desligada(monkeypatch, chamadas):
    vistos = []

    def extrair_falso(texto, *, usar_llm=True, valores_conhecidos=(), falhas=None):
        vistos.append(usar_llm)
        return None

    monkeypatch.setattr(cs._fc, "extrair_ficha", extrair_falso)
    cs.sugerir(MD, "2026-11-25", [], [], [], Memoria())
    assert vistos == [False]


def _ficha_contada(monkeypatch, falhar=False):
    vistos = []

    def extrair_falso(texto, *, usar_llm=True, valores_conhecidos=(), falhas=None):
        vistos.append(usar_llm)
        if falhar:
            falhas.append("APITimeoutError")
        return None

    monkeypatch.setattr(cs, "CONDUTA_FICHA_LLM", True)
    monkeypatch.setattr(cs._fc, "extrair_ficha", extrair_falso)
    return vistos


def test_depois_de_reiniciar_usa_o_guardado_sem_remontar_as_features(monkeypatch, chamadas):
    vistos = _ficha_contada(monkeypatch)
    memoria = Memoria()
    a = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    cs._ficha_plana_cache.cache_clear()  # deploy ou reinício: a memória some, o banco fica
    monkeypatch.setattr(cs, "features_do_documento", lambda *a, **k: pytest.fail("remontou as features"))
    b = cs.sugerir(MD, "2026-11-25", ["AUDIOMETRIA"], [], [], memoria)
    assert len(vistos) == len(chamadas) == 1
    assert b["sugestao_id"] == a["sugestao_id"] and b["ficha_fonte"] == "sem_ficha" and b["sugestao_guardada_em"]
    assert b["conduta_sugerida"]["situacao_aso"] == "RETIDO"  # exame ausente continua aplicado na abertura


def test_extrator_novo_recalcula(monkeypatch, chamadas):
    vistos = _ficha_contada(monkeypatch)
    memoria = Memoria()
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    cs._ficha_plana_cache.cache_clear()
    monkeypatch.setattr(cs, "_HASH_EXTRATOR", "outro")
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert len(vistos) == 2 and len(chamadas) == 1  # features iguais: o modelo não é chamado de novo
    assert len(memoria.calculos) == 2


def test_falha_do_4o_mini_nao_fica_guardada(monkeypatch, chamadas):
    _ficha_contada(monkeypatch, falhar=True)
    memoria = Memoria()
    r = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert r["conduta_sugerida"] and not memoria.calculos
    assert "ficha_llm_falhou" not in chamadas[0][0]["features"] and "llm_falhou" not in chamadas[0][0]["features"]
    vistos = _ficha_contada(monkeypatch)
    cs._ficha_plana_cache.cache_clear()
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert vistos == [True] and len(memoria.calculos) == 1


def test_sem_a_tabela_de_calculos_a_sugestao_continua_saindo(chamadas):
    class SemTabela(Memoria):
        def ler_calculo(self, entrada_hash):
            raise RuntimeError("relation does not exist")

        gravar_calculo = ler_calculo

    assert cs.sugerir(MD, "2026-11-25", [], [], [], SemTabela())["conduta_sugerida"]


# ---------------------------------------------------------------------------
# Ajustes do protocolo BR MED (STC-1240): vão no POST /prever e entram no hash, mas só quando existem.
# ---------------------------------------------------------------------------

AJUSTE = {"parametros": {"pa.normal_sistolica": 150.0}, "fluxos_desligados": []}


@pytest.fixture
def protocolos(monkeypatch):
    feitos = []

    def falso(casos, request_id=None, protocolo=None):
        feitos.append(protocolo)
        return RESPOSTA

    monkeypatch.setattr(cs, "_chamar_modelo", falso)
    return feitos


def test_sem_ajuste_o_hash_e_o_de_antes():
    """Sem ajuste nenhum, as respostas já guardadas continuam valendo: nada é recalculado no deploy."""
    f = {"pa_sistolica": 120}
    assert cs.hash_features(f) == cs.hash_features(f, None) == cs.hash_features(f, {})
    assert cs.hash_entrada(MD, "2026-11-25") == cs.hash_entrada(MD, "2026-11-25", protocolo=None)


def test_ajuste_do_protocolo_muda_o_hash():
    f = {"pa_sistolica": 120}
    assert cs.hash_features(f, AJUSTE) != cs.hash_features(f)
    assert cs.hash_entrada(MD, "2026-11-25", protocolo=AJUSTE) != cs.hash_entrada(MD, "2026-11-25")


def test_ajuste_vai_no_post_e_recalcula_o_documento(protocolos):
    memoria = Memoria()
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert protocolos == [None]  # mesmo protocolo: reaproveita
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria, protocolo=AJUSTE)
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria, protocolo=AJUSTE)
    assert protocolos == [None, AJUSTE]  # ajuste novo: chama o modelo uma vez com ele
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert protocolos == [None, AJUSTE]  # voltou ao padrão: a resposta de antes ainda vale


def test_corpo_do_post_so_leva_protocolo_quando_ha_ajuste(monkeypatch):
    enviados = []

    class Resposta:
        def raise_for_status(self):
            pass

        def json(self):
            return RESPOSTA

    class Cliente:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json, headers):
            enviados.append(json)
            return Resposta()

    monkeypatch.setattr(cs, "ML_SERVICE_URL", "http://ml")
    monkeypatch.setattr(cs.httpx, "Client", Cliente)
    cs._chamar_modelo([{"caso_id": "x", "features": {}}])
    cs._chamar_modelo([{"caso_id": "x", "features": {}}], None, AJUSTE)
    assert "protocolo" not in enviados[0]
    assert enviados[1]["protocolo"] == AJUSTE
