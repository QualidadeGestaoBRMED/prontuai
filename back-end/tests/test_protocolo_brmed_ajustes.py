"""Ajustes do protocolo BR MED (STC-1240, migration 022): carga, validação e o que vai ao ml-exams, sem banco.

**O que trava.** A carga traz os 18 fluxos e os 24 limites do protocolo de 08/01/2026 com o mesmo nome e o mesmo
padrão do ml-exams (`exam/protocolo_brmed.py::PARAMETROS_PADRAO`, que recusa chave desconhecida com 422); a tela não
grava limite fora da faixa nem fora de ordem; e sem ajuste nenhum o POST /prever sai sem o campo `protocolo`, para
as respostas guardadas continuarem valendo.

O caminho com banco (carga só com tabela vazia, histórico, restaurar o padrão) foi exercitado no Postgres de dev.

    PYTHONPATH=back-end pytest back-end/tests/test_protocolo_brmed_ajustes.py -q --noconftest
"""
import pytest

from app.core.db.models import CondutaProtocoloFluxoModel, CondutaProtocoloParametroModel
from app.services.conduta import protocolo_brmed as p
from app.services.conduta.regras_empresa import RegraInvalida

# Espelho do ml-exams (exam/protocolo_brmed.py, FLUXOS e PARAMETROS_PADRAO). Mudou lá, muda aqui e na carga.
FLUXOS_ML = ("audio", "ecg", "te", "eeg", "lab", "lab_hemograma", "hb", "plq", "gli", "hba1c", "pa", "espiro",
             "rxcol", "rxtx", "av", "imc", "eas", "hernia")
PADRAO_ML = {
    "ecg.fc_bradicardia_grave": 45, "lab.desvio_pendencia": 1.0, "hb.minimo_encaminhar": 10,
    "plq.minimo_atividade_critica": 80000, "plq.minimo_geral": 50000,
    "gli.normal_abaixo": 100, "gli.sem_ac_encaminhar_abaixo": 250, "gli.ac_encaminhar_ate": 150,
    "gli.ac_pendencia_acima": 180,
    "hba1c.normal_abaixo": 5.7, "hba1c.sem_ac_encaminhar_abaixo": 9, "hba1c.controlado_abaixo": 7,
    "pa.normal_sistolica": 140, "pa.normal_diastolica": 90, "pa.ac_sistolica": 160, "pa.ac_diastolica": 100,
    "pa.grave_sistolica": 180, "pa.grave_diastolica": 110,
    "av.limite_pior_olho": 40, "av.limite_melhor_olho_conducao": 30,
    "imc.peso_inapto": 140, "imc.imc_inapto": 40, "imc.peso_avaliar": 130, "imc.imc_avaliar": 35,
}


@pytest.fixture(scope="module")
def semente():
    return p.ler_semente()


def test_carga_espelha_o_ml_exams(semente):
    p.validar_semente(semente)
    assert tuple(f["id"] for f in sorted(semente["fluxos"], key=lambda f: f["ordem"])) == FLUXOS_ML
    assert {x["chave"]: x["padrao"] for x in semente["parametros"]} == PADRAO_ML


def test_cada_limite_pertence_ao_fluxo_do_prefixo(semente):
    for x in semente["parametros"]:
        assert x["chave"].split(".")[0] == x["fluxo_id"]
        assert x["rotulo"] and x["unidade"]


def test_carga_com_padrao_fora_de_ordem_e_recusada(semente):
    torta = {**semente, "parametros": [
        {**x, "padrao": 200} if x["chave"] == "pa.normal_sistolica" else x for x in semente["parametros"]
    ]}
    with pytest.raises(RegraInvalida):
        p.validar_semente(torta)


# ---------------------------------------------------------------------------
# Edição, com uma sessão falsa que só guarda os registros
# ---------------------------------------------------------------------------

class Sessao:
    def __init__(self, semente):
        self.fluxos = {f["id"]: CondutaProtocoloFluxoModel(
            id=f["id"], nome=f["nome"], ordem=f["ordem"], ligado=True) for f in semente["fluxos"]}
        self.parametros = {x["chave"]: CondutaProtocoloParametroModel(
            chave=x["chave"], fluxo_id=x["fluxo_id"], ordem=x["ordem"], rotulo=x["rotulo"], unidade=x["unidade"],
            valor=x["padrao"], padrao=x["padrao"], minimo=x["minimo"], maximo=x["maximo"],
        ) for x in semente["parametros"]}
        self.historico, self.commits = [], 0

    def get(self, modelo, chave):
        return (self.parametros if modelo is CondutaProtocoloParametroModel else self.fluxos).get(chave)

    def query(self, modelo):
        return Consulta(list((self.parametros if modelo is CondutaProtocoloParametroModel else self.fluxos).values()))

    def add(self, objeto):
        self.historico.append(objeto)

    def commit(self):
        self.commits += 1


class Consulta(list):
    def filter(self, *_):
        return Consulta(f for f in self if f.ligado is False)


AUTOR = p.Autor(id="1", email="medico@grupobrmed.com.br", nome="Médico")


@pytest.fixture
def sessao(semente):
    return Sessao(semente)


def test_sem_ajuste_nada_vai_ao_modelo(sessao):
    assert p.ajustes_para_o_modelo(sessao) is None


def test_ajuste_vai_so_com_o_que_mudou(sessao):
    p.editar_parametro(sessao, "pa.normal_sistolica", 150, AUTOR)
    p.definir_fluxo_ligado(sessao, "lab", False, AUTOR)
    assert p.ajustes_para_o_modelo(sessao) == {
        "parametros": {"pa.normal_sistolica": 150.0}, "fluxos_desligados": ["lab"],
    }
    p.restaurar_padrao(sessao, "pa.normal_sistolica", AUTOR)
    p.definir_fluxo_ligado(sessao, "lab", True, AUTOR)
    assert p.ajustes_para_o_modelo(sessao) is None


def test_mudanca_grava_historico_com_antes_e_depois(sessao):
    p.editar_parametro(sessao, "gli.normal_abaixo", 110, AUTOR)
    p.editar_parametro(sessao, "gli.normal_abaixo", 110, AUTOR)   # sem diferença: sem histórico
    p.definir_fluxo_ligado(sessao, "hernia", False, AUTOR)
    assert [(h.entidade, h.registro_id, h.acao, h.antes, h.depois, h.empresa_id) for h in sessao.historico] == [
        ("protocolo_parametro", "gli.normal_abaixo", "editar", {"valor": 100}, {"valor": 110.0}, "brmed"),
        ("protocolo_fluxo", "hernia", "desativar", {"ligado": True}, {"ligado": False}, "brmed"),
    ]


@pytest.mark.parametrize("chave, valor", [
    ("pa.normal_sistolica", 170),      # passa do limite de atividade crítica (160)
    ("pa.grave_diastolica", 95),       # abaixo do de atividade crítica (100)
    ("gli.ac_encaminhar_ate", 190),    # acima da pendência (180)
    ("imc.imc_avaliar", 40),           # igual ao inapto
    ("ecg.fc_bradicardia_grave", 10),  # fora da faixa aceita
    ("pa.normal_sistolica", True),
    ("pa.normal_sistolica", "150"),
    ("pa.normal_sistolica", float("nan")),
])
def test_valor_invalido_e_recusado(sessao, chave, valor):
    with pytest.raises(RegraInvalida):
        p.editar_parametro(sessao, chave, valor, AUTOR)
    assert not sessao.historico


def test_conducao_aceita_o_mesmo_limite_do_pior_olho(sessao):
    p.editar_parametro(sessao, "av.limite_melhor_olho_conducao", 40, AUTOR)
    assert p.ajustes_para_o_modelo(sessao)["parametros"] == {"av.limite_melhor_olho_conducao": 40.0}


def test_chave_ou_fluxo_inexistente(sessao):
    with pytest.raises(p.NaoEncontrada):
        p.editar_parametro(sessao, "pa.inventado", 1, AUTOR)
    with pytest.raises(p.NaoEncontrada):
        p.definir_fluxo_ligado(sessao, "empresa", False, AUTOR)
