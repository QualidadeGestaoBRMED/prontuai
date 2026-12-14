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

    def gravar(self, features_hash, features, versao_modelo, resposta, status_http, erro, duracao_ms, request_id,
               **particularidades):
        self.linhas.append({"id": len(self.linhas) + 1, "features_hash": features_hash, "versao_modelo": versao_modelo,
                            "features": features, "versao_features": cs.VERSAO_FEATURES,
                            "resposta": resposta, "status_http": status_http, "erro": erro, "duracao_ms": duracao_ms,
                            "request_id": request_id, "criado_em": "2026-11-25T00:00:00", **particularidades})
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

    def falso(casos, request_id=None, particularidades_versao=None):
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

    def caiu(casos, request_id=None, particularidades_versao=None):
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


def test_nova_tentativa_chama_o_4o_mini_de_novo_sem_reiniciar(monkeypatch, chamadas):
    """A fila tenta de novo depois de 300 s, no mesmo processo: a ficha com falha não pode sair do cache em memória,
    senão a nova tentativa recebe a mesma falha sem chamar o 4o mini e o cálculo nunca é guardado (10/12/2026)."""
    falhar = {"agora": True}
    vistos = []

    def extrair_falso(texto, *, usar_llm=True, valores_conhecidos=(), falhas=None):
        vistos.append(usar_llm)
        if falhar["agora"]:
            falhas.append("APITimeoutError")
        return None

    monkeypatch.setattr(cs, "CONDUTA_FICHA_LLM", True)
    monkeypatch.setattr(cs._fc, "extrair_ficha", extrair_falso)
    memoria = Memoria()
    primeira = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert primeira["ficha_llm_falhou"] and not memoria.calculos
    falhar["agora"] = False
    segunda = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert vistos == [True, True]
    assert not segunda["ficha_llm_falhou"] and len(memoria.calculos) == 1
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert vistos == [True, True]  # a ficha boa fica no cache


def test_sem_a_tabela_de_calculos_a_sugestao_continua_saindo(chamadas):
    class SemTabela(Memoria):
        def ler_calculo(self, entrada_hash):
            raise RuntimeError("relation does not exist")

        gravar_calculo = ler_calculo

    assert cs.sugerir(MD, "2026-11-25", [], [], [], SemTabela())["conduta_sugerida"]


# ---------------------------------------------------------------------------
# Contrato v2 (STC-1246): particularidades no POST /prever, versão das regras no hash e regra de zona.
# ---------------------------------------------------------------------------

from app.services.conduta import particularidades as part  # noqa: E402
from app.services.conduta import protocolo_brmed_fluxos as fluxos  # noqa: E402

# PA 165x105 sem tratamento num periódico: o Protocolo BR MED encaminha (enc). A ficha vem pronta (o leitor da ficha
# tem testes próprios); MD_PA só precisa ser outro texto, para não reaproveitar o cálculo de MD.
MD_PA = "ATESTADO DE SAUDE OCUPACIONAL\nTipo de exame: PERIODICO\nFicha com PA alterada\n"


@pytest.fixture(autouse=True)
def ficha_pa(monkeypatch):
    original = cs._ficha_plana

    def ficha(entrada, valores_conhecidos=()):
        if "PA alterada" in entrada:
            return {"pa_sistolica": 165.0, "pa_diastolica": 105.0, "fonte": "regras"}
        return original(entrada, valores_conhecidos)

    monkeypatch.setattr(cs, "_ficha_plana", ficha)


def _regras(limites=None) -> part.Regras:
    lim = {**fluxos.limites_padrao(), **(limites or {})}
    return part.Regras(limites=lim, desligados=(), empresas=(), versao=part.versao(lim, (), ()))


@pytest.fixture
def enviados(monkeypatch):
    feitos = []

    def falso(casos, request_id=None, particularidades_versao=None):
        feitos.append({"casos": casos, "particularidades_versao": particularidades_versao})
        return RESPOSTA

    monkeypatch.setattr(cs, "_chamar_modelo", falso)
    return feitos


def test_sem_regras_o_hash_e_o_de_antes():
    """Banco fora (sem regras): a chamada e o hash são os de antes do contrato v2."""
    f = {"pa_sistolica": 120}
    assert cs.hash_features(f) == cs.hash_features(f, None, None)
    assert cs.hash_entrada(MD, "2026-11-25") == cs.hash_entrada(MD, "2026-11-25", regras_versao=None)


def test_versao_das_regras_muda_o_hash():
    f = {"pa_sistolica": 120}
    a, b = _regras(), _regras({"pa.normal_sistolica": 150.0})
    assert a.versao != b.versao
    assert cs.hash_entrada(MD, "2026-11-25", regras_versao=a.versao) != cs.hash_entrada(MD, "2026-11-25",
                                                                                          regras_versao=b.versao)
    assert cs.hash_features(f, [], a.versao) != cs.hash_features(f, [], b.versao) != cs.hash_features(f)


def test_particularidades_vao_no_post_e_mudar_a_regra_recalcula(enviados):
    memoria = Memoria()
    cs.sugerir(MD_PA, "2026-11-25", [], [], [], memoria, regras=_regras())
    cs.sugerir(MD_PA, "2026-11-25", [], [], [], memoria, regras=_regras())
    assert len(enviados) == 1  # mesma regra: reaproveita
    caso = enviados[0]["casos"][0]
    assert enviados[0]["particularidades_versao"] == _regras().versao
    assert [p["regra_id"] for p in caso["particularidades"]] == ["protocolo_brmed.pa"]
    assert caso["particularidades"][0]["acoes"] == ["encaminhar"]
    assert memoria.linhas[0]["particularidades_versao"] == _regras().versao
    # Limite da PA subiu na tela: a PA 165x105 continua fora; mudou a versão, o documento é recalculado.
    cs.sugerir(MD_PA, "2026-11-25", [], [], [], memoria, regras=_regras({"pa.ac_diastolica": 106.0}))
    assert len(enviados) == 2


def test_documento_que_o_protocolo_libera_manda_lista_vazia(enviados):
    cs.sugerir(MD, "2026-11-25", [], [], [], Memoria(), regras=_regras())
    assert enviados[0]["casos"][0]["particularidades"] == []
    assert enviados[0]["particularidades_versao"]


def test_ml_exams_antigo_liberar_com_encaminhar_vira_revisao(enviados):
    """Resposta sem particularidades_versao (ml-exams sem o contrato v2): a regra de zona é aplicada aqui."""
    r = cs.sugerir(MD_PA, "2026-11-25", [], [], [], Memoria(), regras=_regras())
    assert r["conduta_sugerida"] is None
    assert r["motivo_sem_sugestao"] == "FORA_DO_PROTOCOLO"
    assert r["zona_modelo"] == "liberar" and r["zona"] == "revisao"
    assert "regra_particularidade" in r["alertas_modelo"]


def test_ml_exams_v2_decide_a_zona(monkeypatch):
    """Resposta com particularidades_versao: a zona é a do ml-exams, o ProntuAI não refaz a conta."""
    resp = {**RESPOSTA, "particularidades_versao": _regras().versao,
            "resultados": [{**RESPOSTA["resultados"][0], "zona": "encaminhar", "zona_modelo": "liberar",
                            "especialidades": {"cardiologia": 0.4}}]}
    monkeypatch.setattr(cs, "_chamar_modelo", lambda *a, **k: resp)
    r = cs.sugerir(MD_PA, "2026-11-25", [], [], [], Memoria(), regras=_regras())
    assert r["zona"] == "encaminhar" and r["zona_modelo"] == "liberar"
    assert r["conduta_sugerida"]["situacao_aso"] == "LIBERADO_COM_ENCAMINHAMENTO"


def test_zona_com_particularidades():
    enc = [{"acoes": ["encaminhar"]}]
    reter = [{"acoes": ["reter_aso", "encaminhar"]}]
    comunicado = [{"acoes": ["comunicado"]}]
    assert cs.zona_com_particularidades("liberar", []) == ("liberar", [])
    assert cs.zona_com_particularidades("liberar", enc) == ("revisao", ["regra_particularidade"])
    assert cs.zona_com_particularidades("encaminhar", enc) == ("encaminhar", [])
    assert cs.zona_com_particularidades("encaminhar", reter) == ("revisao", ["particularidade_reter"])
    assert cs.zona_com_particularidades("liberar", comunicado) == ("liberar", ["particularidade_comunicado"])


def test_corpo_do_post_v2(monkeypatch):
    corpos = []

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
            corpos.append(json)
            return Resposta()

    monkeypatch.setattr(cs, "ML_SERVICE_URL", "http://ml")
    monkeypatch.setattr(cs.httpx, "Client", Cliente)
    cs._chamar_modelo([{"caso_id": "x", "features": {}}])
    cs._chamar_modelo([{"caso_id": "x", "features": {}, "particularidades": []}], None, "brmed-2026-01-08.abc")
    assert "particularidades_versao" not in corpos[0]
    assert corpos[1]["particularidades_versao"] == "brmed-2026-01-08.abc"
    assert all("protocolo" not in c for c in corpos)  # v2: protocolo + particularidades = 422


# ---------------------------------------------------------------------------
# Contrato v3.1: fonte_regras, ação obrigatória e origem da decisão
# ---------------------------------------------------------------------------

def _cnpj(raiz: str, filial: str = "0001") -> str:
    base = [int(c) for c in raiz + filial]
    for pesos in ([5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]):
        resto = sum(d * p for d, p in zip(base, pesos)) % 11
        base.append(0 if resto < 2 else 11 - resto)
    d = "".join(map(str, base))
    return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"


MD_PA_MODEC = MD_PA + f"CNPJ: {_cnpj('05217376')}\n"


def _regras_modec(**regra) -> part.Regras:
    # id 7 e ordem 3 de propósito: o regra_id é pelo id, estável quando alguém reordena na tela.
    base = dict(id=7, empresa_id="modec", ordem=3, exame="CLÍNICO OCUPACIONAL", alteracao="PA alterada",
                referencia=None, observacao=None, reter_aso=True, encaminhar=True, comunicado=None,
                avaliar_individualmente=None, tipos_exame=(), atividades=(),
                condicao={"campo": "ficha_pa_sistolica", "op": ">=", "valor": 160})
    from app.services.conduta.empresa_documento import EmpresaConduta
    modec = EmpresaConduta(id="modec", nome="MODEC", cnpj_raizes=("05217376",),
                           regras=(part.RegraCondicao(**{**base, **regra}),))
    lim = fluxos.limites_padrao()
    return part.Regras(limites=lim, desligados=(), empresas=(modec,), versao=part.versao(lim, (), (modec,)))


def test_fonte_regras_vai_sempre_no_caso_e_entra_no_hash(enviados):
    cs.sugerir(MD, "2026-11-25", [], [], [], Memoria(), regras=_regras())
    caso = enviados[0]["casos"][0]
    assert caso["fonte_regras"] == "protocolo_brmed" and caso["particularidades"] == []
    f, v = {"pa_sistolica": 120}, _regras().versao
    assert cs.hash_features(f, [], v, "empresa") != cs.hash_features(f, [], v, "protocolo_brmed")


def test_empresa_que_retem_vira_acao_obrigatoria(enviados):
    """ml-exams sem o contrato: a regra local segura e a exigência sai daqui, com a regra como origem."""
    r = cs.sugerir(MD_PA_MODEC, "2026-11-25", [], [], [], Memoria(), regras=_regras_modec())
    caso = enviados[0]["casos"][0]
    assert caso["fonte_regras"] == "empresa"
    assert [p["regra_id"] for p in caso["particularidades"]] == ["empresa.modec.7"]
    # A zona fica em revisão, mas a Sugestão do ProntuAI é a exigência (decisão de 09/12).
    assert r["zona"] == "revisao" and r["motivo_sem_sugestao"] is None
    assert r["conduta_sugerida"]["situacao_aso"] == "RETIDO"
    assert r["acao_obrigatoria"]["acao"] == "reter_aso" and r["acao_obrigatoria"]["situacao_aso"] == "RETIDO"
    assert r["acao_obrigatoria"]["origem"] == ["empresa.modec.7"]
    assert r["decisao_origem"] == ["empresa.modec.7"]


def test_empresa_sem_regra_disparada_vai_vazia_e_decide_o_modelo(enviados):
    r = cs.sugerir(MD_PA_MODEC, "2026-11-25", [], [], [], Memoria(),
                   regras=_regras_modec(condicao={"campo": "ficha_pa_sistolica", "op": ">=", "valor": 200}))
    caso = enviados[0]["casos"][0]
    assert caso["fonte_regras"] == "empresa" and caso["particularidades"] == []
    assert r["acao_obrigatoria"] is None and r["decisao_origem"] == ["modelo"]


def test_ml_exams_v31_zona_acao_e_origem_vem_da_resposta(monkeypatch):
    """Com particularidades_versao na resposta, nada é recalculado aqui: vale o que o serviço devolveu."""
    resp = {**RESPOSTA, "particularidades_versao": "v",
            "resultados": [{**RESPOSTA["resultados"][0], "zona": "revisao", "zona_modelo": "liberar",
                            "acao_obrigatoria": {"acao": "inapto", "origem": ["empresa.modec.7"], "motivo": "x"},
                            "decisao_origem": ["empresa.modec.7"]}]}
    monkeypatch.setattr(cs, "_chamar_modelo", lambda *a, **k: resp)
    r = cs.sugerir(MD_PA_MODEC, "2026-11-25", [], [], [], Memoria(), regras=_regras_modec())
    assert r["zona"] == "revisao" and r["acao_obrigatoria"]["situacao_aso"] == "INAPTO"
    assert r["decisao_origem"] == ["empresa.modec.7"]


def test_sem_o_modelo_a_exigencia_continua(monkeypatch):
    def falha(*a, **k):
        raise RuntimeError("fora do ar")

    monkeypatch.setattr(cs, "_chamar_modelo", falha)
    r = cs.sugerir(MD_PA_MODEC, "2026-11-25", [], [], [], Memoria(), regras=_regras_modec())
    assert r["conduta_sugerida"] is None
    assert r["acao_obrigatoria"]["situacao_aso"] == "RETIDO"


def test_acao_obrigatoria_local_inapto_vence_reter():
    partes = [{"regra_id": "a", "exame": "PA", "motivo": "m", "acoes": ["reter_aso", "encaminhar"]},
              {"regra_id": "b", "exame": "ECG", "motivo": "n", "acoes": ["inapto"]},
              {"regra_id": "c", "exame": "Glicemia", "motivo": "o", "acoes": ["encaminhar"]}]
    assert cs.acao_obrigatoria_local(partes) == {"acao": "inapto", "origem": ["b"], "motivo": "ECG: n"}
    assert cs.acao_obrigatoria_local(partes[2:]) is None


def test_campos_regulados_vao_so_no_caso_de_empresa_e_entram_no_hash(enviados):
    m = Memoria()
    cs.sugerir(MD_PA_MODEC, "2026-11-25", [], [], [], m,
               regras=_regras_modec(condicao={"campo": "ficha_pa_sistolica", "op": ">=", "valor": 200}))
    caso = enviados[0]["casos"][0]
    # A regra não disparou, mas leu a PA com valor: a PA é do cliente.
    assert caso["particularidades"] == [] and caso["campos_regulados"] == ["ficha_pa_sistolica"]
    assert m.linhas[-1]["campos_regulados"] == ["ficha_pa_sistolica"]
    cs.sugerir(MD, "2026-11-25", [], [], [], Memoria(), regras=_regras())
    assert "campos_regulados" not in enviados[1]["casos"][0]
    f, v = {"pa_sistolica": 120}, _regras().versao
    assert (cs.hash_features(f, [], v, "empresa", ["ficha_pa_sistolica"])
            != cs.hash_features(f, [], v, "empresa", []))


def test_regras_manuais_vao_so_no_caso_de_empresa_e_entram_no_hash(enviados):
    regras = _regras_modec()
    modec = regras.empresas[0]
    manual = part.RegraCondicao(id=112, empresa_id="modec", ordem=9, exame="AVALIAÇÃO PSICOLÓGICA",
                                alteracao="Síndrome do pânico", referencia=None, observacao=None, reter_aso=None,
                                encaminhar=None, comunicado=None, avaliar_individualmente=True, tipos_exame=(),
                                atividades=(), condicao=None)
    from app.services.conduta.empresa_documento import EmpresaConduta
    modec = EmpresaConduta(id=modec.id, nome=modec.nome, cnpj_raizes=modec.cnpj_raizes, regras=modec.regras,
                           regras_manuais=(manual,))
    lim = fluxos.limites_padrao()
    m = Memoria()
    cs.sugerir(MD_PA_MODEC, "2026-11-25", [], [], [], m,
               regras=part.Regras(limites=lim, desligados=(), empresas=(modec,), versao=part.versao(lim, (), (modec,))))
    caso = enviados[0]["casos"][0]
    assert [r["regra_id"] for r in caso["regras_manuais"]] == ["empresa.modec.112"]
    assert m.linhas[-1]["regras_manuais"] == caso["regras_manuais"]
    cs.sugerir(MD, "2026-11-25", [], [], [], Memoria(), regras=_regras())
    assert "regras_manuais" not in enviados[1]["casos"][0]
    f, v = {"pa_sistolica": 120}, _regras().versao
    assert (cs.hash_features(f, [], v, "empresa", [], caso["regras_manuais"])
            != cs.hash_features(f, [], v, "empresa", [], []))


# ---------------------------------------------------------------------------
# "Ver o que foi enviado ao modelo": a requisição guardada é a que foi mandada
# ---------------------------------------------------------------------------

@pytest.fixture
def corpos_http(monkeypatch):
    """O POST /prever de verdade até o httpx, com um ml-exams falso que ecoa o caso_id, como o serviço."""
    corpos = []

    class Cliente:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json, headers):
            corpos.append(json)
            resultado = {**RESPOSTA["resultados"][0], "caso_id": json["casos"][0]["caso_id"]}
            return httpx.Response(200, json={**RESPOSTA, "resultados": [resultado]},
                                  request=httpx.Request("POST", url))

    monkeypatch.setattr(cs, "ML_SERVICE_URL", "http://ml")
    monkeypatch.setattr(cs.httpx, "Client", Cliente)
    return corpos


def test_requisicao_guardada_e_o_corpo_enviado_no_protocolo(corpos_http):
    m = Memoria()
    cs.sugerir(MD_PA, "2026-11-25", [], [], [], m, regras=_regras())
    assert cs.requisicao_guardada(m.linhas[-1]) == corpos_http[0]
    assert corpos_http[0]["casos"][0]["fonte_regras"] == "protocolo_brmed"


def test_requisicao_guardada_e_o_corpo_enviado_na_empresa(corpos_http):
    m = Memoria()
    cs.sugerir(MD_PA_MODEC, "2026-11-25", [], [], [], m, regras=_regras_modec())
    enviado = corpos_http[0]
    assert enviado["casos"][0]["fonte_regras"] == "empresa" and "campos_regulados" in enviado["casos"][0]
    assert cs.requisicao_guardada(m.linhas[-1]) == enviado


def test_requisicao_guardada_sem_regras_e_sem_chamada():
    linha = {"features": {"pa_sistolica": 120}, "versao_features": "v.antiga", "resposta": None,
             "particularidades_versao": None}
    assert cs.requisicao_guardada(linha) == {"versao_features": "v.antiga",
                                             "casos": [{"caso_id": None, "features": {"pa_sistolica": 120}}]}
    assert cs.requisicao_guardada(None) is None
    assert cs.requisicao_guardada({"features": None}) is None


# O que a tela do médico mostra das regras (pedido do ml-exams em 09/12): exame e valor de cada regra, para onde
# encaminhar, o que comunicar e a regra manual do exame alterado. Recorte de um caso da Modec na staging.
FEATURES_MODEC = {"creatinina__valor": 1.32, "creatinina__ref_min": 0.84, "creatinina__ref_max": 1.25,
                  "creatinina__status": "acima", "triglic__valor": 542.0, "triglic__ref_max": 150.0,
                  "triglic__ref_min": None, "triglic__status": "acima", "ecg__conclusao": "normal",
                  "ecg__achados": "repolarizacao", "ecg_achado_repolarizacao": "sim", "ecg_achado_sobrecarga": "nao",
                  "rx_coluna__conclusao": "alterado", "rx_coluna_achado_osteofitos": "sim",
                  "audiometria__conclusao": "normal"}
PARTES_MODEC = [
    {"origem": "empresa", "regra_id": "empresa.modec.63", "exame": "CREATININA", "campos": ["creatinina__status"],
     "motivo": "Acima do valor de referência", "acoes": ["reter_aso", "encaminhar", "comunicado"],
     "especialidades": ["nefrologia"]},
    {"origem": "empresa", "regra_id": "empresa.modec.123", "exame": "TESTE ERGOMÉTRICO E ELETROCARDIOGRAMA",
     "campos": ["ecg_achado_repolarizacao"], "motivo": "Alteração inespecífica da repolarização ventricular",
     "acoes": ["reter_aso", "encaminhar", "comunicado"], "especialidades": ["cardiologia"]},
    {"origem": "empresa", "regra_id": "empresa.modec.157", "exame": "TRIGLICERÍDEOS", "campos": ["triglic__valor"],
     "motivo": "Acima do valor de referência (ACIMA DE 350 mg/dL)",
     "acoes": ["reter_aso", "encaminhar", "comunicado"], "especialidades": ["endocrinologia"]},
]
MANUAIS_MODEC = [
    {"regra_id": "empresa.modec.93", "exame": "RADIOGRAFIA DE COLUNA LOMBO SACRA AP/PERFIL",
     "campos": ["rx_coluna__conclusao", "rx_coluna_achado_osteofitos"], "acoes": ["reter_aso"],
     "texto": "Artrose de coluna lombar"},
    {"regra_id": "empresa.modec.99", "exame": "RADIOGRAFIA DE COLUNA LOMBO SACRA AP/PERFIL",
     "campos": ["rx_coluna__conclusao", "rx_coluna_achado_osteofitos"], "acoes": ["reter_aso"],
     "texto": "Retrolistese"},
    {"regra_id": "empresa.modec.20", "exame": "AUDIOMETRIA", "campos": ["audiometria__conclusao"],
     "acoes": ["avaliar_individualmente"], "texto": "PAIR"},
    {"regra_id": "empresa.modec.5", "exame": "HBSAG", "campos": [], "acoes": ["comunicado"], "texto": "Reagente"},
]
RESPOSTA_MODEC_V6 = {
    **RESPOSTA, "particularidades_versao": "v",
    "resultados": [{**RESPOSTA["resultados"][0], "zona": "revisao", "zona_modelo": "encaminhar",
                    "acao_obrigatoria": {"acao": "reter_aso", "origem": [p["regra_id"] for p in PARTES_MODEC],
                                         "motivo": "Acima do valor de referência; Alteração inespecífica da "
                                                   "repolarização ventricular; Acima do valor de referência"},
                    "decisao_origem": [p["regra_id"] for p in PARTES_MODEC],
                    "especialidades": {"endocrinologia": 0.616, "clinica_medica": 0.53},
                    "especialidades_sugeridas": [
                        {"especialidade": "nefrologia", "origem": ["empresa.modec.63"], "prob_modelo": 0.079},
                        {"especialidade": "clinica_medica", "origem": ["modelo"], "prob_modelo": 0.53},
                        {"especialidade": "endocrinologia", "origem": ["empresa.modec.157", "modelo"],
                         "prob_modelo": 0.616}]}]}


def _saida_modec():
    info = {"particularidades": PARTES_MODEC, "regras_manuais": MANUAIS_MODEC, "particularidades_versao": "v"}
    return cs._conduta_da_resposta(RESPOSTA_MODEC_V6, [], {}, info, FEATURES_MODEC)


def test_motivo_da_exigencia_diz_o_exame_e_o_valor_de_cada_regra():
    """Sem o exame, "Acima do valor de referência" ficava solto no começo (era a creatinina)."""
    motivo = _saida_modec()["acao_obrigatoria"]["motivo"]
    assert motivo.startswith("CREATININA: 1,32 (referência 0,84–1,25) — regra: Acima do valor de referência")
    assert "TRIGLICERÍDEOS: 542 (referência até 150) — regra: Acima do valor de referência (ACIMA DE 350" in motivo


def test_regra_de_laudo_com_achado_e_conclusao_normal_pede_conferir():
    ecg = _saida_modec()["regras_disparadas"][1]
    assert ecg["lido"] == "achado: alteração da repolarização"
    assert ecg["aviso"] == "o laudo conclui normal: conferir o laudo"


def test_especialidades_da_regra_antes_das_do_modelo():
    esp = _saida_modec()["especialidades_sugeridas"]
    assert [(e["especialidade"], e["pela_regra"]) for e in esp] == [
        ("endocrinologia", True), ("nefrologia", True), ("clinica_medica", False)]
    assert esp[2]["nome"] == "clínica médica"


def test_regra_manual_so_do_exame_alterado_e_as_sem_campos_a_parte():
    grupos = _saida_modec()["regras_manuais_do_caso"]
    assert grupos[0] == {"exame": "RADIOGRAFIA DE COLUNA LOMBO SACRA AP/PERFIL", "avaliavel": True,
                         "lido": "achado: osteófitos", "aviso": None,
                         "regras": ["Artrose de coluna lombar", "Retrolistese"]}
    # Audiometria normal: a regra manual não se aplica e não aparece.
    assert [g["exame"] for g in grupos] == ["RADIOGRAFIA DE COLUNA LOMBO SACRA AP/PERFIL", "HBSAG"]
    assert grupos[1]["avaliavel"] is False


def test_resposta_guardada_sem_features_nao_quebra():
    info = {"particularidades": PARTES_MODEC, "regras_manuais": MANUAIS_MODEC, "particularidades_versao": "v"}
    out = cs._conduta_da_resposta(RESPOSTA_MODEC_V6, [], {}, info, None)
    assert out["regras_disparadas"][0]["lido"] is None
    assert out["acao_obrigatoria"]["motivo"].startswith("CREATININA: Acima do valor de referência")
    assert [g["exame"] for g in out["regras_manuais_do_caso"]] == ["HBSAG"]


def test_exigencia_vira_a_sugestao_com_encaminhamento_e_o_modelo():
    """Decisão de 09/12, como no artifact das regras por empresa: a regra da Modec retém, então a Sugestão do
    ProntuAI é reter o ASO ("de acordo com a sugestão" quando o médico retém), com o encaminhamento da regra e do
    modelo e o que pesou no modelo."""
    out = _saida_modec()
    sug = out["conduta_sugerida"]
    assert out["zona"] == "revisao" and out.get("motivo_sem_sugestao") is None
    assert sug["situacao_aso"] == out["acao_obrigatoria"]["situacao_aso"] == "RETIDO"
    assert sug["explicacao"].startswith("Encaminhar para ")
    assert "nefrologia" in sug["explicacao"] and "clínica médica" in sug["explicacao"]
    assert {r["efeito"] for r in sug["regras_cliente"]} == {"RETIDO"}


def test_revisao_por_regra_sem_exigencia_com_modelo_que_encaminha_sugere_encaminhar():
    partes = [{**PARTES_MODEC[1], "acoes": ["avaliar_individualmente"], "especialidades": []}]
    res = {k: v for k, v in RESPOSTA_MODEC_V6["resultados"][0].items() if k != "acao_obrigatoria"}
    resp = {**RESPOSTA_MODEC_V6, "resultados": [res]}
    info = {"particularidades": partes, "regras_manuais": [], "particularidades_versao": "v"}
    out = cs._conduta_da_resposta(resp, [], {"conduta_sugerida": None}, info, FEATURES_MODEC)
    assert out["acao_obrigatoria"] is None
    assert out["conduta_sugerida"]["situacao_aso"] == "LIBERADO_COM_ENCAMINHAMENTO"


def test_revisao_sem_exigencia_com_modelo_que_libera_continua_sem_sugestao():
    partes = [{**PARTES_MODEC[1], "acoes": ["avaliar_individualmente"], "especialidades": []}]
    res = {k: v for k, v in RESPOSTA_MODEC_V6["resultados"][0].items() if k != "acao_obrigatoria"}
    resp = {**RESPOSTA_MODEC_V6, "resultados": [{**res, "zona_modelo": "liberar"}]}
    info = {"particularidades": partes, "regras_manuais": [], "particularidades_versao": "v"}
    out = cs._conduta_da_resposta(resp, [], {"conduta_sugerida": None}, info, FEATURES_MODEC)
    assert out["conduta_sugerida"] is None and out["motivo_sem_sugestao"] == "FORA_DO_PROTOCOLO"


class MemoriaComFalhaGuardada(Memoria):
    """Como o banco antes de 09/12/2026: a falha gravada como `null` do JSON passava pelo filtro "tem resposta", e o
    cálculo da entrada ficava ligado a ela."""

    def ler(self, features_hash):
        linhas = [l for l in self.linhas if l["features_hash"] == features_hash]
        return linhas[-1] if linhas else None


def test_falha_guardada_como_resposta_nao_trava_o_documento(monkeypatch, chamadas):
    memoria = MemoriaComFalhaGuardada()
    monkeypatch.setattr(cs, "_saude", lambda: "sem resposta")
    ok = cs._chamar_modelo

    def demorou(casos, request_id=None, particularidades_versao=None):
        raise httpx.ReadTimeout("20 s")

    monkeypatch.setattr(cs, "_chamar_modelo", demorou)
    cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    # A segunda abertura acha a falha como "anterior" e, antes da correção, ligava o cálculo a ela: a terceira
    # quebrava em resp["resultados"] (TypeError) e o documento nunca mais chamava o modelo.
    monkeypatch.setattr(cs, "_chamar_modelo", ok)
    r2 = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    r3 = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    assert r2["conduta_sugerida"]["situacao_aso"] == r3["conduta_sugerida"]["situacao_aso"] == "LIBERADO"
    assert len(chamadas) == 1


def test_banco_so_reaproveita_resposta_que_e_objeto():
    from sqlalchemy.dialects import postgresql
    from app.core import database_postgres as dbp
    from app.core.db.models import CondutaSugestaoModel
    sql = str(dbp._COM_RESPOSTA.compile(dialect=postgresql.dialect()))
    assert "jsonb_typeof" in sql and "IS NOT NULL" in sql
    assert CondutaSugestaoModel.__table__.c.resposta.type.none_as_null


# Prévia da lista do médico (10/12/2026): só o que está guardado, sem calcular.

def test_previa_sem_calculo_nao_monta_features_nem_chama_o_modelo(monkeypatch, chamadas):
    monkeypatch.setattr(cs, "features_do_documento", lambda *a, **k: pytest.fail("a prévia montou as features"))
    out = cs.sugerir(MD, "2026-11-25", [], [], [], Memoria(), qualquer_guardado=True, so_guardado=True)
    assert out["guardado"] is False and out["conduta_sugerida"] is None
    assert chamadas == []


def test_previa_com_calculo_devolve_o_guardado(monkeypatch, chamadas):
    memoria = Memoria()
    aberta = cs.sugerir(MD, "2026-11-25", [], [], [], memoria)
    monkeypatch.setattr(cs, "features_do_documento", lambda *a, **k: pytest.fail("a prévia montou as features"))
    previa = cs.sugerir(MD, "2026-11-25", [], [], [], memoria, qualquer_guardado=True, so_guardado=True)
    assert previa.get("guardado") is not False
    assert previa["sugestao_id"] == aberta["sugestao_id"]
    assert len(chamadas) == 1
