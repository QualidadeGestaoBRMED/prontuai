"""Selo "só na lista do ASO" para exame de laboratório dado como encontrado.

Os textos imitam o markdown do OCR; nomes e CPFs são fictícios.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:
  PYTHONPATH=back-end back-end/.venv/bin/python -m pytest \
      back-end/tests/test_evidencia_laboratorio.py -q --noconftest
"""
import asyncio

import pytest

from app.services import evidencia_laboratorio as ev

LISTA_ASO = """# ATESTADO DE SAÚDE OCUPACIONAL
Paciente: FULANO DE TAL FICTICIO
## Procedimentos realizados
## URÉIA 15/10/2026
## CLÍNICO OCUPACIONAL 15/10/2026
"""

# A janela de resultado atravessa linhas: o laudo precisa estar a mais de 250
# caracteres da lista para a ocorrência da lista não herdar o resultado.
SEPARACAO = "Texto corrido do atestado, sem exame nenhum.\n" * 8

LAUDO_UREIA = SEPARACAO + """
## LAUDO LABORATORIAL
UREIA
Material: soro   Método: enzimático
32 mg/dL    Valores de referência: 15 a 45 mg/dL
"""


def test_ureia_so_na_lista_do_aso():
    evidencia, linha = ev.avaliar(LISTA_ASO, "URÉIA")
    assert evidencia == ev.SO_LISTA
    assert linha == "## URÉIA 15/10/2026"


def test_ureia_com_laudo_tem_resultado():
    evidencia, linha = ev.avaliar(LISTA_ASO + LAUDO_UREIA, "URÉIA")
    assert evidencia == ev.COM_RESULTADO
    # A linha de origem é a da ocorrência que tem resultado, não a da lista.
    assert linha == "UREIA"


def test_data_nao_conta_como_valor():
    # "15/10" seguido de "MIL" ou de número solto não pode virar resultado.
    md = "## URÉIA 15/10/2026 15/10 mil\n## CREATININA 01/09\n"
    assert ev.avaliar(md, "URÉIA")[0] == ev.SO_LISTA
    assert ev.avaliar(md, "CREATININA")[0] == ev.SO_LISTA


def test_glicemia_achada_como_glicose():
    md = "## GLICEMIA DE JEJUM 15/10/2026\n\nGLICOSE\nRESULTADO 93 MG/DL\n"
    assert ev.avaliar(md, "GLICEMIA DE JEJUM")[0] == ev.COM_RESULTADO


def test_hemograma_pela_hemoglobina():
    md = "## HEMOGRAMA COMPLETO 15/10/2026\n" + SEPARACAO + "HEMOGRAMA COMPLETO\nHemoglobina 14,2 g/dL\n"
    assert ev.avaliar(md, "HEMOGRAMA COMPLETO")[0] == ev.COM_RESULTADO


def test_hemograma_so_na_lista():
    assert ev.avaliar("## HEMOGRAMA COMPLETO 15/10/2026\n", "HEMOGRAMA COMPLETO")[0] == ev.SO_LISTA


# Os três abaixo eram selo à toa em documentos aprovados (conferido no texto em
# 26/10/2026): o laboratório imprime outro nome, ou o resultado vem em "%".
def test_ggt_pelo_nome_do_laboratorio():
    md = "## GGT (GAMA-GT) 16/10/2026\n" + SEPARACAO + "GAMA GLUTAMIL TRANSFERASE\nRESULTADO 31,0 U/L\n"
    assert ev.avaliar(md, "GGT (GAMA-GT)")[0] == ev.COM_RESULTADO


def test_triglicerides_com_a_grafia_do_laudo():
    md = "## TRIGLICERÍDEOS 14/10/2026\n" + SEPARACAO + "TRIGLICERIDES\n56 mg/dL\n"
    assert ev.avaliar(md, "TRIGLICERÍDEOS")[0] == ev.COM_RESULTADO


def test_hemoglobina_glicada_em_percentual():
    md = "## HEMOGLOBINA GLICADA 15/10/2026\n" + SEPARACAO + "HbA1c 5,6%\n"
    assert ev.avaliar(md, "HEMOGLOBINA GLICADA")[0] == ev.COM_RESULTADO
    assert ev.avaliar("## HEMOGLOBINA GLICADA 15/10/2026\n", "HEMOGLOBINA GLICADA")[0] == ev.SO_LISTA


def test_exame_que_nao_aparece_nao_e_avaliado():
    assert ev.avaliar(LISTA_ASO, "TSH") == (None, None)


def test_parte_entre_parenteses_e_sinonimo_do_catalogo():
    md = "TGO\n25 U/L\n"
    assert ev.avaliar(md, "TRANSAMINASE OXALACÉTICA (TGO)")[0] == ev.COM_RESULTADO
    termos = ev.termos_do_exame("ÁCIDO ÚRICO", ["URICEMIA"])
    assert ev.avaliar("URICEMIA 4,1 mg/dL\n", "ÁCIDO ÚRICO", termos)[0] == ev.COM_RESULTADO


def test_quem_e_laboratorio():
    assert ev.eh_laboratorio("URÉIA")
    assert ev.eh_laboratorio("GAMA GT")
    assert ev.eh_laboratorio("HEMOGRAMA COMPLETO")
    assert not ev.eh_laboratorio("AUDIOMETRIA TONAL")
    assert not ev.eh_laboratorio("ELETROCARDIOGRAMA")
    assert not ev.eh_laboratorio("CLÍNICO OCUPACIONAL")


@pytest.mark.parametrize("cpf", ["123.456.789-09", "12345678909"])
def test_cpf_mascarado_na_linha_de_origem(cpf):
    md = f"Paciente FULANO FICTICIO CPF {cpf} UREIA 15/10/2026\n"
    evidencia, linha = ev.avaliar(md, "URÉIA")
    assert evidencia == ev.SO_LISTA
    assert cpf not in linha and "***.***.***-**" in linha


def test_linha_de_origem_truncada():
    md = "UREIA " + "X" * 400 + "\n"
    assert len(ev.avaliar(md, "URÉIA")[1]) == ev.LIMITE_LINHA_ORIGEM


def test_anotar_comparativo():
    comparativo = [
        {"exame": "URÉIA", "status": "encontrado"},
        {"exame": "CREATININA", "status": "encontrado"},
        {"exame": "CLÍNICO OCUPACIONAL", "status": "encontrado"},
        {"exame": "AUDIOMETRIA", "status": "encontrado"},
        {"exame": "TSH", "status": "faltante"},
    ]
    md = LISTA_ASO + SEPARACAO + "CREATININA 0,9 mg/dL\n"
    so_lista = ev.anotar_comparativo(comparativo, md)
    assert so_lista == ["URÉIA"]
    ureia, creatinina, clinico, audiometria, tsh = comparativo
    assert ureia["evidencia"] == "so_lista" and ureia["linha_origem"] == "## URÉIA 15/10/2026"
    assert creatinina["evidencia"] == "com_resultado"
    # Não laboratório: só a linha de origem, sem evidência.
    assert clinico["linha_origem"] == "## CLÍNICO OCUPACIONAL 15/10/2026" and "evidencia" not in clinico
    assert "linha_origem" not in audiometria and "evidencia" not in audiometria
    assert tsh == {"exame": "TSH", "status": "faltante"}
    assert [i["status"] for i in comparativo] == ["encontrado"] * 4 + ["faltante"]


def _so_na_lista(exame, md=None):
    comparativo = [{"exame": exame, "status": "encontrado", "justificativa": "foi encontrado na lista de exames recebidos."}]
    assert ev.anotar_comparativo(comparativo, md or LISTA_ASO) == [exame]
    return comparativo


def test_exame_pedido_so_na_lista_vira_faltante():
    comparativo = _so_na_lista("URÉIA")
    assert ev.resolver_so_lista(comparativo, lambda _e: True) == (["URÉIA"], [])
    ureia = comparativo[0]
    assert ureia["status"] == "faltante" and ureia["justificativa"] == ev.JUSTIFICATIVA_SO_LISTA
    assert ureia["ajuste"] == {"regra": "exigir_laudo", "tipo": "LABORATORIO", "antes": "encontrado"}
    assert "evidencia" not in ureia and "linha_origem" not in ureia


def test_exame_que_o_brnet_nao_pediu_sai_da_comparacao():
    # Ficha de recepção com todos os exames impressos, de quem só fez o clínico.
    comparativo = [{"exame": "CLÍNICO OCUPACIONAL", "status": "encontrado"}] + _so_na_lista(
        "HEMOGRAMA", "Exame Clinico\nTeste de Ishihara\nHemograma\n## TGO\nAudiometria\n")
    assert ev.resolver_so_lista(comparativo, lambda e: e != "HEMOGRAMA") == ([], ["HEMOGRAMA"])
    assert [i["exame"] for i in comparativo] == ["CLÍNICO OCUPACIONAL"]


def test_prova_pelo_conteudo_mantem_o_exame():
    comparativo = _so_na_lista("URÉIA")
    assert ev.resolver_so_lista(comparativo, lambda _e: True, lambda _e: "laudo com resultado") == ([], [])
    assert comparativo[0]["status"] == "encontrado" and comparativo[0]["evidencia"] == "com_resultado"


def test_foi_pedido_pelo_nome_e_sem_lista_nao_nega():
    from app.services import validacao_service as vs

    assert vs.foi_pedido("Uréia", ["URÉIA", "CLÍNICO OCUPACIONAL"])
    assert not vs.foi_pedido("HEMOGRAMA", ["CLÍNICO OCUPACIONAL"])
    assert vs.foi_pedido("HEMOGRAMA", [])


@pytest.mark.parametrize("resultado", [
    "Inferior a 50 \u03bcg/g de creatinina", "224,18 \u00b5g/g de creatinina", "Indetectável", "Não detectado",
    "0,4 mg/L", "INDETECTAVEL mcg/L",
])
def test_formatos_de_resultado_de_indicador_biologico(resultado):
    assert ev.avaliar(f"ÁCIDO MANDÉLICO\n{resultado}\n", "ÁCIDO MANDÉLICO")[0] == ev.COM_RESULTADO


# ---------------------------------------------------------------------------
# Integração no workflow: exame pedido e só listado vira faltante; o não pedido sai.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pedidos, tabela_final, faltantes", [
    (["URÉIA", "CLÍNICO OCUPACIONAL"], [("URÉIA", "faltante"), ("CLÍNICO OCUPACIONAL", "encontrado")], ["URÉIA"]),
    (["CLÍNICO OCUPACIONAL"], [("CLÍNICO OCUPACIONAL", "encontrado")], []),
])
def test_workflow_exame_so_listado(monkeypatch, pedidos, tabela_final, faltantes):
    from app.services import workflow_service as ws

    markdown = LISTA_ASO
    comparados = ["URÉIA", "CLÍNICO OCUPACIONAL"]

    async def ocr_falso(arquivo, progress_hook=None, reordenar_paginas=False):
        return {"cpf": "52998224725", "exames": comparados, "markdown_content": markdown, "patient_name": None}

    async def brmed_falso(cpf=None, passaporte=None, cnpj=None):
        return {"cpf_processado": cpf, "exames": pedidos, "nome": "FULANO FICTICIO", "source": "teste"}

    async def validar_falso(cpf, exames_obrigatorios, exames_enviados, exames_brnet, run_id=None):
        return {
            "status_liberado": True,
            "mensagem": "Todos os exames obrigatórios foram enviados. Liberação concedida.",
            "exames_faltantes": [],
            "exames_presentes": list(comparados),
            "exames_comparativo": [{"exame": e, "status": "encontrado"} for e in comparados],
        }

    monkeypatch.setattr(ws.ocr_service, "ocr_pipeline", ocr_falso)
    monkeypatch.setattr(ws.brmed_service, "consultar_exames_prontuai", brmed_falso)
    monkeypatch.setattr(ws.validacao_service, "validar_exames", validar_falso)
    monkeypatch.setattr(ws, "_filtrar_exames_ocr", lambda enviados, brnet_, md: enviados)
    monkeypatch.setattr(ws.exam_catalog_source, "sinonimos_de", lambda chave: set())
    monkeypatch.setattr(ws.settings, "LAUDO_RECUPERAR_POR_CONTEUDO", False)
    monkeypatch.setattr(ws.settings, "LAUDO_EXIGIR_EVIDENCIA", False)
    monkeypatch.setattr(ws.evidencia_laboratorio, "HABILITADA", True)

    class Arquivo:
        filename = "ficticio.pdf"
        content_type = "application/pdf"

    resultado = asyncio.run(ws._processar_documento_completo_impl(Arquivo(), []))

    assert [(i["exame"], i["status"]) for i in resultado["tabela_comparacao"]] == tabela_final
    assert resultado["status"] == "success"
    assert resultado["validation_result"]["exames_faltantes"] == faltantes
    assert ws.decisao_da_ia(resultado) == ("pending" if faltantes else "validated")
    assert resultado["decisao_final"].startswith("Faltam exames" if faltantes else "Todos os exames")
    assert "exames_so_lista" not in resultado["confidence_details"]


# ── extra com o mesmo resultado de um exame pedido (15/12/2026) ───────────────

LAUDO_GLICOSE = SEPARACAO + """
## GLICOSE
Material: soro
Valor de referência: Glicemia em jejum 70 a 99 mg/dL
RESULTADO: 95 mg/dL
"""


def _item(exame, status, **extra):
    return {"exame": exame, "status": status, **extra}


def test_glicose_extra_com_o_resultado_da_glicemia_sai():
    markdown = LISTA_ASO + LAUDO_GLICOSE
    comparativo = [_item("GLICEMIA DE JEJUM", "encontrado"), _item("GLICOSE", "extra_no_ocr")]
    ev.anotar_comparativo(comparativo, markdown, lambda _c: ("GLICOSE",))
    descartados = ev.descartar_extras_do_mesmo_resultado(comparativo, markdown, lambda _c: ("GLICOSE",))
    assert descartados == [{"exame": "GLICOSE", "mesmo_que": "GLICEMIA DE JEJUM"}]
    assert [i["exame"] for i in comparativo] == ["GLICEMIA DE JEJUM"]


def test_extra_com_resultado_proprio_fica():
    markdown = LISTA_ASO + LAUDO_UREIA + LAUDO_GLICOSE
    comparativo = [_item("UREIA", "encontrado"), _item("GLICOSE", "extra_no_ocr")]
    ev.anotar_comparativo(comparativo, markdown)
    assert ev.descartar_extras_do_mesmo_resultado(comparativo, markdown) == []
    assert len(comparativo) == 2


# --- O valor lido no laudo prova o exame (22/12/2026) ---------------------------

def test_tsh_com_o_valor_antes_da_sigla_nao_fica_so_na_lista():
    # DASA: "Hormônio Tireoestimulante" / valor / faixa / "Ultrassensível (TSH)".
    markdown = "## TSH / TSH\n" + "Texto do ASO sem resultado algum.\n" * 12 + (
        "## RESULTADO\n## INTERVALO DE REFERÊNCIA\nHormônio Tireoestimulante\n## 1,11 µUI/mL\n"
        "## 0,40 a 4,30 µUI/mL\nUltrassensível (TSH)\n(Material:Soro)\n")
    item = _item("TSH", "encontrado", justificativa="ok")
    assert ev.anotar_comparativo([item], markdown) == ["TSH"]
    assert ev.reconhecer_pelo_valor_lido([item], markdown) == ["TSH"]
    assert item["evidencia"] == "com_resultado" and item["justificativa"] == "ok"


def test_eritrocitos_soltos_nao_provam_o_hemograma():
    markdown = "HEMOGRAMA COMPLETO 01/12/2026\n" + "Texto do ASO sem resultado algum.\n" * 12 + "Eritrócitos\n6,9\n"
    item = _item("HEMOGRAMA COMPLETO", "encontrado")
    assert ev.anotar_comparativo([item], markdown) == ["HEMOGRAMA COMPLETO"]
    assert ev.reconhecer_pelo_valor_lido([item], markdown) == [] and item["evidencia"] == "so_lista"


def test_exame_em_andamento_nao_usa_o_resultado_do_seguinte():
    markdown = "ACIDO MANDELICO (URINA)\nExame em andamento\nDOSAGEM DA GLICEMIA\nRESULTADO\n86,0 mg/dL\n"
    assert ev.avaliar(markdown, "ÁCIDO MANDÉLICO")[0] == "so_lista"
