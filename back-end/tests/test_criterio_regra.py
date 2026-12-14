"""Critério estruturado das regras de conduta (09/12/2026): o que a tela monta é o que o ProntuAI compara.

Roda sem banco:

    PYTHONPATH=back-end pytest back-end/tests/test_criterio_regra.py -q --noconftest
"""
import importlib.util
import json
from pathlib import Path

import pytest

from app.core.db.models import CondutaRegraEmpresaModel
from app.services.conduta import criterio_regra as cr
from app.services.conduta import particularidades as part
from app.services.conduta import regras_empresa as re_

BACK = Path(__file__).resolve().parents[1]
CARGA_023 = json.loads((BACK / "migrations" / "023_particularidades_empresa.json").read_text(encoding="utf-8"))


def _folhas(c):
    if "campo" in c:
        return [c]
    return [f for s in c.get("todas", c.get("qualquer", [])) for f in _folhas(s)]


def test_todas_as_condicoes_da_carga_abrem_no_editor():
    """As 148 condições traduzidas na 023 passam na validação: todo campo está no catálogo, com operador e valor
    permitidos. Se uma regra nova usar campo fora do catálogo, a tela não conseguiria abri-la."""
    condicoes = [r["condicao"] for r in CARGA_023["regras"] if r.get("condicao")]
    assert len(condicoes) == 148
    for c in condicoes:
        cr.validar(c)
    assert {f["campo"] for c in condicoes for f in _folhas(c)} <= set(cr.POR_ID)


@pytest.mark.parametrize("condicao, esperado", [
    ({"qualquer": [{"campo": "ficha_pa_sistolica", "op": ">=", "valor": 150},
                   {"campo": "ficha_pa_diastolica", "op": ">=", "valor": 100}]},
     "PA sistólica a partir de 150 mmHg OU PA diastólica a partir de 100 mmHg"),
    ({"todas": [{"campo": "glicemia__valor", "op": ">=", "valor": 100}, {"campo": "glicemia__valor", "op": "<=", "valor": 150}]},
     "Glicemia entre 100 e 150 mg/dL"),
    ({"todas": [{"qualquer": [{"campo": "glicemia__valor", "op": ">=", "valor": 126},
                              {"campo": "hba1c__valor", "op": ">=", "valor": 6.5}]},
                {"campo": "ficha_doenca_diabetes", "op": "!=", "valor": "sim"}]},
     "(Glicemia a partir de 126 mg/dL OU Hemoglobina glicada a partir de 6,5 %) E Ficha: diabetes: não"),
    ({"campo": "calc.av_melhor_olho", "op": ">=", "valor": 200}, "Acuidade visual, melhor olho a partir de 20/200"),
    ({"campo": "tgo__status", "op": "==", "valor": "acima"}, "TGO acima da faixa do laudo"),
    ({"campo": "audiometria__tipo", "op": "==", "valor": "condutiva"}, "Audiometria: tipo de perda é condutiva"),
    ({"campo": "ecg_achado_repolarizacao", "op": "==", "valor": "sim"}, "ECG: alteração da repolarização"),
    ({"campo": "calc.plaquetas", "op": "<", "valor": 80000}, "Plaquetas abaixo de 80.000 /mm³"),
    # "Um entre vários" e o mesmo critério montado na tela (várias linhas "é" no OU) dão o mesmo texto.
    ({"todas": [{"campo": "espirometria__padrao", "op": "em", "valor": ["obstrutivo", "misto"]},
                {"campo": "espirometria__grau", "op": "==", "valor": "grave"}]},
     "Espirometria: padrão é obstrutivo ou misto E Espirometria: grau é grave"),
    ({"todas": [{"qualquer": [{"campo": "espirometria__padrao", "op": "==", "valor": "obstrutivo"},
                              {"campo": "espirometria__padrao", "op": "==", "valor": "misto"}]},
                {"campo": "espirometria__grau", "op": "==", "valor": "grave"}]},
     "Espirometria: padrão é obstrutivo ou misto E Espirometria: grau é grave"),
])
def test_referencia_gerada(condicao, esperado):
    assert cr.texto(condicao) == esperado


@pytest.mark.parametrize("condicao", [
    {"campo": "nome_do_paciente", "op": "==", "valor": "x"},
    {"campo": "triglic__valor", "op": ">", "valor": "350"},
    {"campo": "triglic__valor", "op": "==", "valor": 350},
    {"campo": "audiometria__tipo", "op": ">", "valor": "condutiva"},
    {"campo": "audiometria__tipo", "op": "==", "valor": "surdez"},
])
def test_criterio_fora_do_catalogo_e_recusado(condicao):
    with pytest.raises(cr.CriterioInvalido):
        cr.validar(condicao)


def test_atividades_sao_as_que_a_extracao_le():
    spec = importlib.util.spec_from_file_location(
        "montar_features_teste", BACK / "app" / "services" / "conduta" / "leitores" / "montar_features.py")
    texto = spec.loader.get_source("montar_features_teste")
    linha = next(l for l in texto.splitlines() if l.startswith("ATIVIDADES = "))
    assert [a for a, _ in cr.ATIVIDADES] == list(eval(linha.split("=", 1)[1]))  # noqa: S307 — tupla literal do próprio repo
    assert cr.validar_atividades(["nr_35", "nr_33"]) == ["nr_33", "nr_35"]
    assert cr.validar_atividades([]) is None
    with pytest.raises(cr.CriterioInvalido):
        cr.validar_atividades(["nr_99"])


def test_achados_da_regra_manual_sao_campos_que_o_ml_exams_le():
    opcoes = cr.achados_manuais()
    assert any(o["id"] == "exame:audiometria" for o in opcoes)
    assert all(set(o["campos"]) <= cr.features_validas() for o in opcoes)
    assert cr.validar_campos_manuais([]) == []
    with pytest.raises(cr.CriterioInvalido):
        cr.validar_campos_manuais(["ficha_nome_paciente"])


def test_salvar_com_criterio_gera_a_referencia_e_tira_o_achado_manual():
    regra = CondutaRegraEmpresaModel(exame="TRIGLICERÍDEOS", alteracao="Acima do valor de referência",
                                     referencia="ACIMA DE 350 mg/dL", campos_manuais=["triglic__valor"])
    valores = re_._normalizar_regra({"condicao": {"campo": "triglic__valor", "op": ">", "valor": 300}})
    for campo, valor in valores.items():
        setattr(regra, campo, valor)
    re_._referencia_do_criterio(regra)
    assert regra.referencia == "Triglicerídeos acima de 300 mg/dL"
    assert regra.campos_manuais is None
    d = re_.regra_dict(regra)
    assert d["modo"] == "automatica" and d["referencia_gerada"] == regra.referencia and not d["pendente"]


def test_referencia_digitada_sem_criterio_fica_pendente_ate_dizerem_o_achado():
    regra = CondutaRegraEmpresaModel(exame="RX", alteracao="Anterolistese", referencia="GRAU II ou GRAU III")
    assert re_.regra_dict(regra)["pendente"] is True
    regra.campos_manuais = ["rx_coluna_achado_espondilolistese"]
    assert re_.regra_dict(regra)["pendente"] is False and re_.regra_dict(regra)["modo"] == "manual"


def test_criterio_invalido_vira_erro_da_regra():
    with pytest.raises(re_.RegraInvalida):
        re_._normalizar_regra({"condicao": {"campo": "triglic__valor", "op": ">", "valor": "muito"}})


def test_regra_manual_usa_o_achado_gravado():
    base = dict(id=1, empresa_id="prio", ordem=1, exame="AUDIOMETRIA TONAL", alteracao="Perda com vertigem",
                referencia=None, observacao=None, reter_aso=True, encaminhar=True, comunicado=None,
                avaliar_individualmente=None, tipos_exame=(), atividades=(), condicao=None)
    pelo_nome = part.RegraCondicao(**base)
    gravada = part.RegraCondicao(**base, campos_manuais=("audiometria__tipo", "audiometria__lado"))
    so_alerta = part.RegraCondicao(**base, campos_manuais=())
    assert "audiometria__conclusao" in pelo_nome.campos_do_achado
    assert gravada.campos_do_achado == ["audiometria__tipo", "audiometria__lado"]
    assert so_alerta.campos_do_achado == []
