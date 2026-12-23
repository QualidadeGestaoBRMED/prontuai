"""
Reordenação das páginas no envio da clínica (STC-1347): o markdown, o layout e
o PDF saem na mesma ordem nova, e o layout continua pareando com o markdown.

O markdown e o layout são montados com as mesmas funções do OCR por página
(`textract_to_markdown` e `layout_ocr.linhas_textract`), a partir de respostas
falsas do Textract. O PDF tem páginas em branco de larguras diferentes, para
saber qual página foi parar onde.

Rodar sem o conftest, que importa main.py e exige DATABASE_URL:
    PYTHONPATH=back-end pytest back-end/tests/test_reordenacao_paginas.py -q --noconftest
"""
from __future__ import annotations

import io

import pytest
from PyPDF2 import PdfReader, PdfWriter

from app.services import layout_ocr, reordenacao_paginas
from app.services.ocr_service import textract_to_markdown


def _resposta(linhas: list[str]) -> dict:
    blocos = []
    for i, texto in enumerate(linhas):
        ids = []
        for j, palavra in enumerate(texto.split()):
            ids.append(f"w{i}-{j}")
            blocos.append({"BlockType": "WORD", "Id": f"w{i}-{j}", "Text": palavra, "Confidence": 99.0,
                           "Geometry": {"BoundingBox": {"Left": 0.1 + j * 0.05, "Top": 0.1, "Width": 0.04, "Height": 0.02}}})
        blocos.append({"BlockType": "LINE", "Id": f"l{i}", "Text": texto, "Confidence": 99.0,
                       "Geometry": {"BoundingBox": {"Left": 0.1, "Top": 0.05 + i * 0.03, "Width": 0.5, "Height": 0.02}},
                       "Relationships": [{"Type": "CHILD", "Ids": ids}]})
    return {"Blocks": blocos}


def _ocr(paginas: list[list[str]]) -> tuple[str, list[list]]:
    """Markdown e layout como o OCR por página monta (`processar_pdf_textract_sincrono_por_pagina`)."""
    partes, layout = [], []
    for numero, linhas in enumerate(paginas, start=1):
        resposta = _resposta(linhas)
        partes.append(textract_to_markdown(resposta, pagina=numero))
        layout.extend(layout_ocr.linhas_textract(resposta, pagina=numero))
    return "\n\n".join(partes), layout


def _pdf(total: int) -> bytes:
    """Página n com largura 100 + n, para reconhecer cada uma depois de reordenar."""
    escritor = PdfWriter()
    for numero in range(1, total + 1):
        escritor.add_blank_page(width=100 + numero, height=200)
    saida = io.BytesIO()
    escritor.write(saida)
    return saida.getvalue()


def _paginas_do_pdf(conteudo: bytes) -> list[int]:
    return [int(float(p.mediabox.width)) - 100 for p in PdfReader(io.BytesIO(conteudo)).pages]


LAB = ["LABORATÓRIO EXEMPLO", "Hemograma completo do paciente", "Hemoglobina 14,2 g/dL valores de referência"]
ASO = ["ATESTADO DE SAÚDE OCUPACIONAL", "Paciente apto para a função", "Exames complementares realizados na data"]
FICHA = ["FICHA CLÍNICA", "Anamnese ocupacional do paciente", "Antecedentes pessoais sem alteração"]
VOUCHER = ["VOUCHER", "Apresente este voucher na clínica credenciada", "Exames do pedido"]
AUDIO = ["AUDIOMETRIA TONAL", "Limiares auditivos dentro da normalidade", "Orelha direita e esquerda"]


def test_aso_primeiro_voucher_por_ultimo_e_tudo_na_mesma_ordem():
    markdown, layout = _ocr([LAB, VOUCHER, ASO, FICHA, AUDIO])
    novo_markdown, novo_layout, info = reordenacao_paginas.aplicar(markdown, layout, _pdf(5))

    assert info["alterada"] is True
    assert info["tipos"] == ["laboratorio", "voucher", "aso", "ficha_clinica", "audiometria"]
    assert info["ordem"] == [3, 4, 5, 1, 2]

    # Os marcadores saem de 1 a 5 e o comentário de leitura acompanha a página.
    assert [int(n) for n in reordenacao_paginas._RE_PAGINA.findall(novo_markdown)] == [1, 2, 3, 4, 5]
    assert [m.group(1) for m in reordenacao_paginas._RE_LEITURA.finditer(novo_markdown)] == ["1", "2", "3", "4", "5"]

    # O layout continua pareando com o markdown, e cada linha está na página nova certa.
    alinhadas = layout_ocr.alinhar(novo_markdown, layout_ocr.montar(novo_layout))
    assert alinhadas is not None
    titulo_por_pagina = {l.pagina: l.texto for l in alinhadas if l.cabecalho}
    assert titulo_por_pagina[1] == "ATESTADO DE SAÚDE OCUPACIONAL"
    assert titulo_por_pagina[4] == "LABORATÓRIO EXEMPLO"
    assert titulo_por_pagina[5] == "VOUCHER"

    # O PDF se deixa regravar nessa ordem.
    assert _paginas_do_pdf(reordenacao_paginas.reordenar_pdf(_pdf(5), info["ordem"])) == [3, 4, 5, 1, 2]


def test_ultima_pagina_levada_para_o_meio_nao_cola_no_marcador_seguinte():
    markdown, layout = _ocr([LAB, ASO])  # a última página (ASO) vai para o começo
    novo_markdown, novo_layout, info = reordenacao_paginas.aplicar(markdown, layout, _pdf(2))

    assert info["ordem"] == [2, 1]
    linhas = [l.strip() for l in novo_markdown.split("\n") if l.strip()]
    assert "<!-- pagina 2 -->" in linhas  # o marcador segue numa linha própria
    assert layout_ocr.alinhar(novo_markdown, layout_ocr.montar(novo_layout)) is not None


def test_ordem_que_ja_esta_certa_fica_intacta():
    markdown, layout = _ocr([ASO, FICHA, LAB, VOUCHER])
    novo_markdown, novo_layout, info = reordenacao_paginas.aplicar(markdown, layout, _pdf(4))

    assert info["alterada"] is False
    assert info["ordem"] == [1, 2, 3, 4]
    assert novo_markdown == markdown
    assert novo_layout == layout


def test_pagina_quase_vazia_fica_antes_do_voucher():
    markdown, layout = _ocr([VOUCHER, ["fim"], ASO])
    _, _, info = reordenacao_paginas.aplicar(markdown, layout, _pdf(3))
    assert info["tipos"] == ["voucher", "em_branco", "aso"]
    assert info["ordem"] == [3, 2, 1]


@pytest.mark.parametrize("markdown", ["texto sem marcador de página", "<!-- pagina 1 -->\na\n<!-- pagina 3 -->\nb"])
def test_sem_numeracao_confiavel_nao_reordena(markdown):
    assert reordenacao_paginas.aplicar(markdown, [], _pdf(2)) is None


def test_pdf_com_outra_quantidade_de_paginas_nao_reordena():
    markdown, layout = _ocr([LAB, ASO])
    assert reordenacao_paginas.aplicar(markdown, layout, _pdf(3)) is None


def test_pdf_que_nao_abre_levanta_erro_para_o_ocr_seguir_na_ordem_original():
    markdown, layout = _ocr([LAB, ASO])
    with pytest.raises(Exception):
        reordenacao_paginas.aplicar(markdown, layout, b"nao e um pdf")


@pytest.mark.parametrize("linhas, tipo", [
    # O rodapé do laboratório cita o toxicológico; o painel de drogas é que prova o exame.
    (["LABORATÓRIO EXEMPLO", "Glicose 90 mg/dL", *["Resultado conferido"] * 12, "R.T. Unidade Toxicológico"],
     "laboratorio"),
    (["LABORATÓRIO EXEMPLO", "Cocaína negativo", "Maconha negativo", "Anfetamina negativo"], "toxicologico"),
    # O exame pelo título que não é o principal, e o traçado que não tem título (STC-1377).
    (["Clínica Exemplo", "Exame Audiológico", "Nome: Fulano", "Audiômetro: AD229"], "audiometria"),
    (["Resultados do Teste de Função Pulmonar", "ID do Paciente", "Masculino 170 cm"], "espirometria"),
    (["Fulano de Tal - Exm: ex12345", "Deitado 25mm/s", "V1", "D1", "V2", "AVR", "V3", "AVL"], "eletrocardiograma"),
    (["FULANO (M) 30 anos", "Realização: 01/12/2026 - Arquivo: 12345_1", "50 µV", "Informe o nome do médico"],
     "eletroencefalograma"),
    (["GABINETE DE RADIOLOGIA DR. EXEMPLO", "Paciente: Fulano", "Campos pulmonares sem alteração"], "imagem"),
    # "FICHA MÉDICA" como cabeçalho de outro exame; e a ficha de verdade, que cita os exames.
    (["PREVENIR", "FICHA MÉDICA", "NOME Fulano", "Teste Ishihara/Daltonismo -", "Olho Esquerdo: Acuidade visual"],
     "acuidade_visual"),
    (["FICHA MÉDICA", "Anamnese: sem queixas", "Exame: Acuidade visual normal"], "ficha_clinica"),
    # Cita o ASO em frase: recibo de entrega e declaração não são o ASO.
    (["BR MED", "Comprovante de Recebimento de ASO", "ATESTADO DE SAÚDE OCUPACIONAL"], "outro"),
    (["BR MED", *["Dados do colaborador"] * 12,
      "Declaro que recebi a via correspondente ao meu Atestado de Saúde Ocupacional (ASO), ciente do teor."], "outro"),
    (["BR MED", *["Dados do colaborador"] * 12, "ASO - Atestado de Saúde Ocupacional"], "aso"),
    (["Gmail Recepção <contato@exemplo.com>", "Agendamento", "1 mensagem", "EXAME CLÍNICO e AUDIOMETRIA TONAL"], "outro"),
    # Segunda folha do e-mail de agendamento: orientações de preparo, um exame por parágrafo.
    (["ACUIDADE VISUAL / VISUAL ACUITY", "Caso faça uso de óculos, é necessário que os leve para o exame.",
      "AUDIOMETRIA TONAL", "Não se expor a sons fortes"], "outro"),
    # E-mail impresso cita ASO e ficha, mas não é nenhum deles.
    (["De: clinica@exemplo.com", "Para: agenda@exemplo.com", "Assunto: imprimir o KIT (ASO e ficha médica)"], "outro"),
])
def test_tipo_da_pagina(linhas, tipo):
    texto = "\n".join(linhas)
    assert reordenacao_paginas.tipo_da_pagina(texto, len(texto.split())) == tipo


# ── O arquivo guardado (`v1_brmed._reordenar_arquivo_guardado`) ─────────────

def _v1_brmed():
    import importlib

    return importlib.import_module("app.api.v1_brmed")


def test_arquivo_guardado_e_regravado_na_ordem_e_o_original_fica_ao_lado(tmp_path):
    guardado = tmp_path / "job_exame.pdf"
    guardado.write_bytes(_pdf(3))
    resultado = {"reordenacao_paginas": {"alterada": True, "ordem": [3, 1, 2]}}

    _v1_brmed()._reordenar_arquivo_guardado(str(guardado), resultado, "job")

    assert _paginas_do_pdf(guardado.read_bytes()) == [3, 1, 2]
    assert _paginas_do_pdf((tmp_path / "original_job_exame.pdf").read_bytes()) == [1, 2, 3]
    assert resultado["reordenacao_paginas"]["arquivo_reordenado"] is True
    assert resultado["reordenacao_paginas"]["arquivo_original"] == "original_job_exame.pdf"


@pytest.mark.parametrize("resultado", [{}, {"reordenacao_paginas": None},
                                       {"reordenacao_paginas": {"alterada": False, "ordem": [1, 2, 3]}}])
def test_sem_ordem_alterada_o_arquivo_nao_muda(tmp_path, resultado):
    guardado = tmp_path / "job_exame.pdf"
    guardado.write_bytes(_pdf(3))
    _v1_brmed()._reordenar_arquivo_guardado(str(guardado), resultado, "job")
    assert _paginas_do_pdf(guardado.read_bytes()) == [1, 2, 3]
    assert [p.name for p in tmp_path.iterdir()] == ["job_exame.pdf"]


def test_falha_ao_regravar_fica_marcada_e_o_arquivo_continua_inteiro(tmp_path):
    guardado = tmp_path / "job_exame.pdf"
    guardado.write_bytes(_pdf(2))
    resultado = {"reordenacao_paginas": {"alterada": True, "ordem": [3, 1, 2]}}  # 3 páginas num PDF de 2

    _v1_brmed()._reordenar_arquivo_guardado(str(guardado), resultado, "job")

    assert resultado["reordenacao_paginas"]["arquivo_reordenado"] is False
    assert _paginas_do_pdf(guardado.read_bytes()) == [1, 2]


def test_falha_na_troca_do_arquivo_nao_deixa_copia_orfa(tmp_path, monkeypatch):
    guardado = tmp_path / "job_exame.pdf"
    guardado.write_bytes(_pdf(3))
    resultado = {"reordenacao_paginas": {"alterada": True, "ordem": [3, 1, 2]}}
    modulo = _v1_brmed()

    def falha(*_):
        raise OSError("disco")

    monkeypatch.setattr(modulo.os, "replace", falha)
    modulo._reordenar_arquivo_guardado(str(guardado), resultado, "job")

    # O PDF se deixa reordenar, só não deu para gravar: `/view` o entrega na ordem nova.
    assert resultado["reordenacao_paginas"]["reordenar_na_leitura"] is True
    assert "arquivo_reordenado" not in resultado["reordenacao_paginas"]
    assert _paginas_do_pdf(guardado.read_bytes()) == [1, 2, 3]
    assert [p.name for p in tmp_path.iterdir()] == ["job_exame.pdf"]


# ── Folhas numeradas pelo próprio laudo ("Página 2/3") ──────────────────────

@pytest.mark.parametrize("texto, esperado", [
    ("Hemograma\nPágina 2/3", (2, 3)),
    ("Pág.: 1 de 4", (1, 4)),
    ("Página: 1/1", None),
    ("Folha 10/12/2026", None),
    ("Página 5/3", None),
    ("sem numeração", None),
])
def test_numeracao_impressa(texto, esperado):
    assert reordenacao_paginas.numeracao_impressa(texto) == esperado


@pytest.mark.parametrize("numeracoes, ordem", [
    ([(2, 3), (1, 3), (3, 3)], [2, 1, 3]),
    ([(4, 4), (3, 4), (2, 4), (1, 4)], [4, 3, 2, 1]),
    # Dois laudos de duas folhas já em ordem: não mistura um com o outro.
    ([(1, 2), (2, 2), (1, 2), (2, 2)], [1, 2, 3, 4]),
    # Número mal lido no meio do laudo invertido (8/11 lido duas vezes).
    ([(9, 11), (8, 11), (7, 11), (8, 11), (6, 11)], [5, 4, 3, 2, 1]),
    ([None, (2, 2), (1, 2), None], [1, 3, 2, 4]),
])
def test_folhas_do_mesmo_exame_seguem_a_numeracao(numeracoes, ordem):
    tipos = ["laboratorio"] * len(numeracoes)
    assert reordenacao_paginas.ordem_por_tipo(tipos, numeracoes) == ordem


def test_continuacao_numerada_herda_o_tipo_da_folha_vizinha():
    herdar = reordenacao_paginas.herdar_da_continuacao
    assert herdar(["imagem", "outro", "outro"], [(1, 3), (2, 3), (3, 3)]) == ["imagem"] * 3
    assert herdar(["outro", "imagem"], [(2, 2), (1, 2)]) == ["imagem"] * 2
    assert herdar(["imagem", "outro"], [(1, 2), (2, 5)]) == ["imagem", "outro"]
    assert herdar(["em_branco", "outro"], [(1, 2), (2, 2)]) == ["em_branco", "outro"]


# ── O arquivo que não pôde ser regravado sai na ordem certa ao abrir ────────

def _documento(reordenacao):
    from types import SimpleNamespace

    return SimpleNamespace(id="doc", result_payload={"reordenacao_paginas": reordenacao})


def test_view_reordena_na_leitura_so_quando_a_gravacao_falhou(tmp_path):
    import importlib

    documents = importlib.import_module("app.api.v1.documents")
    arquivo = tmp_path / "exame.pdf"
    arquivo.write_bytes(_pdf(3))

    pendente = _documento({"alterada": True, "ordem": [3, 1, 2], "reordenar_na_leitura": True})
    assert _paginas_do_pdf(documents._pdf_reordenado_na_leitura(pendente, str(arquivo))) == [3, 1, 2]
    regravado = _documento({"alterada": True, "ordem": [3, 1, 2], "arquivo_reordenado": True})
    assert documents._pdf_reordenado_na_leitura(regravado, str(arquivo)) is None
    assert documents._pdf_reordenado_na_leitura(_documento(None), str(arquivo)) is None


# ── Reenvio do mesmo arquivo: a ordem da regra atual sobre a leitura anterior ──

def _envio_anterior(paginas, ordem=None):
    """Resultado e layout como ficaram gravados: na `ordem` da regra antiga, com páginas apontadas pela análise."""
    markdown, linhas = _ocr(paginas)
    reordenacao = None
    if ordem:
        markdown = reordenacao_paginas.renumerar_markdown(markdown, ordem)
        linhas = reordenacao_paginas.renumerar_layout(linhas, ordem)
        reordenacao = {"versao": 1, "alterada": True, "ordem": ordem, "tipos": [], "arquivo_original": "original_antigo.pdf"}
    # O laudo de outra pessoa é a audiometria, na posição em que ela ficou.
    audio = 1 + next(i for i, n in enumerate(ordem or range(1, len(paginas) + 1)) if "AUDIO" in paginas[n - 1][0].upper())
    resultado = {
        "status": "success",
        "ocr_result": {"text": markdown, "exames_extraidos": ["AUDIOMETRIA"]},
        "reordenacao_paginas": reordenacao,
        "confidence_details": {"paginas": len(paginas)},
        "analysis_details": {"outra_pessoa": [{"pagina": audio, "paginas_sem_exame": [audio, None]}]},
    }
    return resultado, layout_ocr.montar(linhas)


@pytest.mark.parametrize("ordem_antiga", [None, [3, 2, 4, 1]])
def test_reenvio_refaz_a_ordem_e_as_paginas_apontadas(ordem_antiga):
    audiologico = ["Exame Audiológico", "Orelha direita e esquerda", "Audiômetro AD229 calibrado"]
    paginas = [audiologico, LAB, ASO, VOUCHER]
    resultado, layout = _envio_anterior(paginas, ordem_antiga)
    antes = str((resultado, layout))

    refeito, layout_novo = reordenacao_paginas.refazer(resultado, layout, _pdf(4))

    direto = reordenacao_paginas.aplicar(*_ocr(paginas), _pdf(4))
    assert refeito["reordenacao_paginas"] == direto[2]
    assert refeito["reordenacao_paginas"]["ordem"] == [3, 1, 2, 4]
    assert refeito["ocr_result"]["text"].split() == direto[0].split()
    assert layout_novo["linhas"] == direto[1]
    assert layout_ocr.alinhar(refeito["ocr_result"]["text"], layout_novo) is not None
    assert refeito["analysis_details"]["outra_pessoa"] == [{"pagina": 2, "paginas_sem_exame": [2, None]}]
    assert refeito["confidence_details"] == {"paginas": 4}
    assert str((resultado, layout)) == antes  # o do documento anterior não muda


def test_reenvio_com_a_regra_atual_ou_sem_paginas_fica_como_esta():
    resultado, layout = _envio_anterior([ASO, AUDIO])
    resultado["reordenacao_paginas"] = {"versao": reordenacao_paginas.VERSAO, "alterada": False, "ordem": [1, 2]}
    assert reordenacao_paginas.refazer(resultado, layout, _pdf(2)) is None
    sem_marcador = {"ocr_result": {"text": "texto sem página"}}
    assert reordenacao_paginas.refazer(sem_marcador, None, _pdf(1)) is None
    resultado, layout = _envio_anterior([ASO, AUDIO])
    assert reordenacao_paginas.refazer(resultado, layout, _pdf(3)) is None


# ── Folha solta no meio de um laudo (bateria de 30 documentos, 23/12/2026) ──

def _classificar(*textos):
    paginas = [(t, len(t.split())) for t in textos]
    return reordenacao_paginas.classificar_paginas(paginas, [reordenacao_paginas.numeracao_impressa(t) for t in textos])


PSICO = "AVALIAÇÃO PSICOSSOCIAL\nNome: Fulano de Tal\nFunção: Operador\nEmpresa: Teste"


def test_assinatura_da_fonoaudiologa_e_da_audiometria():
    assinatura = "Clínica Teste\nAssinado biometricamente\nFULANA DE TAL\nFonoaudiólogo(a) - CRFa 1-00000\n10/12/2026"
    assert reordenacao_paginas.tipo_da_pagina(assinatura, 14) == "audiometria"


def test_folha_sem_titulo_entre_duas_do_mesmo_laudo():
    meio = "Doença(s) na família? ( ) Não (x) Sim\nPratica atividade física? ( ) Não (x) Sim Quais? Caminhada"
    assert _classificar(PSICO, meio, PSICO) == ["psicologico"] * 3
    assert _classificar(PSICO, meio, "AUDIOMETRIA TONAL\nNome: Fulano de Tal\nFunção: Operador")[1] == "outro"


@pytest.mark.parametrize("avulsa", [
    "De: agenda@teste.com\nPara: fulano@teste.com\nAssunto: exames\nSegue a lista",
    "Comprovante de Recebimento de ASO\nNome: Fulano de Tal\nRecebi a via",
    "DECLARAÇÃO\nDeclaro que recebi as orientações sobre o uso do protetor",
    "REPÚBLICA FEDERATIVA DO BRASIL\nNome: Fulano de Tal\nRegistro Geral 00000",
    "AVALIAÇÃO ODONTOLÓGICA\nNome: Fulano de Tal\nDentes ausentes: nenhum",
])
def test_documento_avulso_nao_herda_o_laudo_em_volta(avulsa):
    assert _classificar(PSICO, avulsa, PSICO)[1] == "outro"


def test_numeracao_do_navegador():
    rodape = "https://laudos.teste.com.br/imprimir/1\n{}/10"
    laboratorio = "Laboratório Teste\nGLICOSE\nResultado: 90 mg/dL\n" + rodape
    toxicologico = "Laboratório Teste\nTRIAGEM TOXICOLÓGICO\nCocaína: Negativo\nAnfetamina: Negativo\nOpiáceos: Negativo\n" + rodape
    assinatura = "laudos.teste.com.br/laboratorio/imprimir/1\nDra. Fulana de Tal\nDra. Beltrana de Tal\n" + rodape
    assert reordenacao_paginas.numeracao_impressa(laboratorio.format(7)) == (7, 10)
    assert _classificar(laboratorio.format(7), assinatura.format(8), toxicologico.format(9), assinatura.format(10)) == [
        "laboratorio", "laboratorio", "toxicologico", "toxicologico"]


def test_comprovante_impresso_junto_com_o_aso_nao_vira_aso():
    rodape = "https://sistema.teste.com.br/aso/1\n{}/2"
    aso = "ATESTADO DE SAÚDE OCUPACIONAL\nNome: Fulano de Tal\nApto para a função\n" + rodape.format(1)
    recibo = "Comprovante de Recebimento de ASO\nNome: Fulano de Tal\nRecebi a via\n" + rodape.format(2)
    assert _classificar(aso, recibo) == ["aso", "outro"]


def test_teste_de_cores_e_acuidade_visual():
    assert reordenacao_paginas.tipo_da_pagina("PACIENTE: Fulano\nEXAME:\nTESTE DE CORES - BINOCULAR\nOBS:", 9) == "acuidade_visual"
