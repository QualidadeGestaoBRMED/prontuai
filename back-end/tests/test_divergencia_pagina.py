"""
Em que página o CPF ou o nome do paciente não bate (`app/services/divergencia_pagina.py`)
e a rota que leva isso à Checagem, à tela do médico e ao Histórico/Pendentes
(`GET /documents/{id}/divergencias-pagina`).

CPFs e nomes fictícios; os CPFs têm dígito verificador válido.
"""
import types

import pytest
from fastapi import HTTPException

from app.models.user import User, UserRole
from app.services import divergencia_pagina, layout_ocr
from app.services.ocr_service import textract_to_markdown
from tests.test_localizacao_rotas import BancoFalso, _analisar, _resposta, carregar

CPF_PACIENTE = "123.456.789-09"
NOME_PACIENTE = "Fulano de Tal"

PAGINAS = [
    # 1: ASO, página de lista (rótulo de exames e três exames citados).
    _resposta(
        ("## ASO - Atestado de Saúde Ocupacional", 0.05),
        ("Nome: FULANO DE TAL", 0.10),
        ("CPF: 123.456.789-09", 0.12),
        ("Exames complementares realizados:", 0.20),
        ("ELETROCARDIOGRAMA", 0.22),
        ("ESPIROMETRIA", 0.24),
        ("AUDIOMETRIA", 0.26),
    ),
    # 2: laudo com o nome lido com um zero no lugar do O.
    _resposta(("ELETROCARDIOGRAMA", 0.05), ("Paciente: FULAN0 DE TAL", 0.10), ("Ritmo sinusal", 0.20)),
    # 3: laudo sem nome e sem CPF.
    _resposta(("ESPIROMETRIA", 0.05), ("Resultado dentro da normalidade", 0.20)),
    # 4 e 5: laudo com o CPF do paciente, sem o nome, e com os dados de outra pessoa na continuação.
    _resposta(("AUDIOMETRIA", 0.05), ("CPF: 123.456.789-09", 0.10), ("Limiares normais", 0.20)),
    _resposta(("Paciente: CICRANO SOUZA LIMA", 0.10), ("CPF: 111.444.777-35", 0.12)),
]
MARKDOWN = "\n\n".join(textract_to_markdown(r, pagina=n) for n, r in enumerate(PAGINAS, 1))
LAYOUT = layout_ocr.montar([l for n, r in enumerate(PAGINAS, 1) for l in layout_ocr.linhas_textract(r, pagina=n)])
TABELA = [{"exame": e, "status": "encontrado"} for e in ("ELETROCARDIOGRAMA", "ESPIROMETRIA", "AUDIOMETRIA")]


def _documento(**extra):
    payload = {
        "tabela_comparacao": TABELA,
        "patient_name": NOME_PACIENTE,
        "cpf_processado": "12345678909",
        "analysis_details": {"outra_pessoa": _analisar(MARKDOWN, CPF_PACIENTE, NOME_PACIENTE)},
    }
    return types.SimpleNamespace(ocr_markdown=MARKDOWN, result_payload=payload, cpf=CPF_PACIENTE, **extra)


def _usuario(papel=UserRole.CHECKER, id="revisora"):
    return User(id=id, email=f"{id}@grupobrmed.com.br", name=id, role=papel, is_active=True, clinic_id="clinica-1")


def _resumo(resposta):
    return [(d.campo, d.tipo, d.pagina) for d in resposta.divergencias]


def test_aponta_outra_pessoa_e_laudo_sem_identificacao(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso(_documento(), LAYOUT))
    resposta = rota.divergencias_do_documento("doc-1", current_user=_usuario())
    assert resposta.disponivel
    assert _resumo(resposta) == [
        ("cpf", "diferente", 5),
        # Laudo da espirometria sem nome e sem CPF; o da audiometria tem o CPF.
        ("cpf", "ausente", 3),
        ("nome_paciente", "diferente", 5),
        # O ECG da página 2 tem o nome, com o zero do OCR; o ASO é lista e não entra.
        ("nome_paciente", "ausente", 3),
        ("nome_paciente", "ausente", 4),
    ]
    caixas = {(d.campo, d.tipo, d.pagina): d.caixas[0] for d in resposta.divergencias}
    # Outra pessoa: o trecho do CPF dela. Ausente: o título do laudo.
    assert (caixas[("cpf", "diferente", 5)].x, caixas[("cpf", "diferente", 5)].y) == (0.15, 0.12)
    assert caixas[("nome_paciente", "ausente", 4)].y == 0.05


def test_sem_layout_nao_esta_disponivel(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso(_documento(), None))
    assert not rota.divergencias_do_documento("doc-1", current_user=_usuario()).disponivel


def test_a_clinica_ve_so_o_que_enviou(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso(_documento(uploaded_by_user_id="clinica-a"), LAYOUT))
    assert UserRole.SENDER in rota._LEITORES_DIVERGENCIA
    assert UserRole.SENDER not in rota._LEITORES
    propria = rota.divergencias_do_documento("doc-1", current_user=_usuario(UserRole.SENDER, "clinica-a"))
    assert propria.disponivel and propria.divergencias
    with pytest.raises(HTTPException) as erro:
        rota.divergencias_do_documento("doc-1", current_user=_usuario(UserRole.SENDER, "clinica-b"))
    assert erro.value.status_code == 403


def test_nome_quebrado_em_duas_linhas_conta():
    assert divergencia_pagina.nome_presente(["Paciente: FULANO", "DE TAL"], NOME_PACIENTE)
    assert not divergencia_pagina.nome_presente(["Paciente: CICRANO SOUZA"], NOME_PACIENTE)


def test_nome_de_uma_palavra_nao_e_conferido():
    assert divergencia_pagina.nome_presente(["Resultado normal"], "Fulano")


def test_sem_laudo_identificado_nao_acusa_ausencia():
    linhas = layout_ocr.alinhar(MARKDOWN, LAYOUT)
    assert divergencia_pagina.divergencias(linhas, {}, set(), NOME_PACIENTE, CPF_PACIENTE) == []


def test_nome_desfigurado_pelo_ocr_conta_pela_grafia():
    # Nenhuma palavra bate a uma letra, mas a grafia soa como o paciente (mesmo limiar de `identidade_laudo`).
    assert divergencia_pagina.nome_presente(["Paciente: Mraia Fictuia da Sliva"], "Maria Ficticia da Silva")
    # Um parágrafo qualquer não é nome, mesmo com letras em comum.
    assert not divergencia_pagina.nome_presente(
        ["O avaliado apresentou relatos de atitudes voltadas a prevencao de riscos"], "Maria Ficticia da Silva"
    )


def test_nome_abreviado_no_rotulo_e_o_paciente():
    """21/12/2026: "Nome: Marcos A L Pinheiro" dava "laudo sem o nome". É o paciente pela mesma regra que não o
    acusa de outra pessoa (primeiro nome e sobrenome iguais)."""
    paciente = "Fulano Beltrano Ciclano de Tal"
    assert divergencia_pagina.nome_presente(["Nome: Fulano B C de Tal"], paciente)
    assert divergencia_pagina.nome_presente(["Paciente: FULANO B. C. TAL"], paciente)
    # Outro nome, mesmo rotulado, continua ausente; e o nome solto, sem rótulo, não conta por esta regra.
    assert not divergencia_pagina.nome_presente(["Nome: Cicrano Souza Lima"], paciente)
    assert not divergencia_pagina.nome_presente(["Fulano B Tal"], paciente)
    # Só o primeiro nome não basta.
    assert not divergencia_pagina.nome_presente(["Nome: Fulano"], paciente)


def test_nome_espalhado_em_campos_da_espirometria():
    # Impressão do espirômetro: sobrenome e nome em campos separados, a algumas linhas um do outro.
    linhas = ["Resultados de Teste de Funções pulmonares", "Sobrenome", "DE TAL", "Sexo", "Masculino", "Nome", "FULANO"]
    assert divergencia_pagina.nome_presente(linhas, NOME_PACIENTE)


def _linhas_de(*paginas):
    markdown = "\n\n".join(textract_to_markdown(r, pagina=n) for n, r in enumerate(paginas, 1))
    layout = layout_ocr.montar([l for n, r in enumerate(paginas, 1) for l in layout_ocr.linhas_textract(r, pagina=n)])
    return layout_ocr.alinhar(markdown, layout)


def test_ausente_aponta_o_campo_de_identificacao_do_laudo():
    linhas = _linhas_de(
        # O valor depois do rótulo, que o OCR leu como outra coisa: aponta o valor.
        _resposta(("ELETROCARDIOGRAMA", 0.05), ("Paciente: XQWZ KRTV", 0.10), ("CPF:", 0.12)),
        # Rótulo sozinho na linha (cabeçalho em tabela): aponta o rótulo.
        _resposta(("ESPIROMETRIA", 0.05), ("Médico: Dr. Beltrano Rocha", 0.08), ("Paciente", 0.10)),
        # Sem campo de identificação: fica o título do laudo.
        _resposta(("AUDIOMETRIA", 0.05), ("Limiares normais", 0.20)),
    )
    titulos = {p: {"x": 0.1, "y": 0.05, "w": 0.1, "h": 0.02} for p in (1, 2, 3)}
    achados = divergencia_pagina.divergencias(linhas, titulos, set(), NOME_PACIENTE, CPF_PACIENTE)
    caixas = {(d["campo"], d["pagina"]): d["caixas"][0] for d in achados}
    assert (caixas[("nome_paciente", 1)]["x"], caixas[("nome_paciente", 1)]["y"]) == (0.2, 0.10)  # "XQWZ KRTV"
    assert caixas[("cpf", 1)]["y"] == 0.12  # o rótulo "CPF"
    # A linha do médico tem rótulo de nome, mas é de profissional: vale o "Paciente" sozinho.
    assert caixas[("nome_paciente", 2)]["y"] == 0.10
    assert caixas[("cpf", 2)]["y"] == 0.10  # sem rótulo de CPF, o campo do nome
    assert caixas[("nome_paciente", 3)]["y"] == 0.05


def test_outra_pessoa_traz_o_nome_dela(monkeypatch):
    """O nome da outra pessoa vai junto, para a conferência antes de aprovar pô-lo ao lado do paciente."""
    rota = carregar(monkeypatch, BancoFalso(_documento(), LAYOUT))
    resposta = rota.divergencias_do_documento("doc-1", current_user=_usuario())
    nomes = {(d.campo, d.tipo, d.pagina): d.nome for d in resposta.divergencias}
    assert nomes[("nome_paciente", "diferente", 5)]
    assert "CICRANO" in nomes[("nome_paciente", "diferente", 5)].upper()
    assert nomes[("nome_paciente", "ausente", 3)] is None


# ── A folha que continua o laudo da anterior ────────────────────────────────

FICHA_1 = ["Ficha Médica", "Nome Completo: MARIA FICTICIA DA SILVA", "Anamnese: sem queixas"]
FICHA_2 = ["Exame Físico", "Ficha Clínica Ocupacional", "Paciente orientado e corado", "Pressão Arterial 120/80",
           *["Normal"] * 7, "Médico Examinador", "Paciente"]  # assinaturas no rodapé


def _ausentes_em(paginas, inicio, reordenacao=None):
    titulo = {"x": 0, "y": 0, "w": 1, "h": 1}
    respostas = [_resposta(*[(texto, 0.05 * i) for i, texto in enumerate(pagina, 1)]) for pagina in paginas]
    achados = divergencia_pagina.divergencias(
        _linhas_de(*respostas), {inicio: titulo}, set(), "MARIA FICTICIA DA SILVA", None, None, reordenacao
    )
    return [a["pagina"] for a in achados]


def test_segunda_folha_da_ficha_vale_o_nome_da_primeira():
    assert _ausentes_em([FICHA_1, FICHA_2], 2) == []
    lado_a_lado = {"ordem": [3, 4], "tipos": ["outro", "outro", "ficha_clinica", "ficha_clinica"]}
    assert _ausentes_em([FICHA_1, FICHA_2], 2, lado_a_lado) == []


def test_pagina_que_a_reordenacao_aproximou_continua_com_o_aviso():
    aproximadas = {"ordem": [1, 3, 2], "tipos": ["ficha_clinica", "outro", "ficha_clinica"]}
    assert _ausentes_em([FICHA_1, FICHA_2, ["Declaração"]], 2, aproximadas) == [2]


@pytest.mark.parametrize("campo", ["Nome:", "Nome do Colaborador:", "Paciente", "Idade"])
def test_formulario_com_identificacao_em_branco_continua_com_o_aviso(campo):
    assert _ausentes_em([FICHA_1, ["Ficha Médica", campo, "Exame Físico"]], 2) == [2]


def test_folha_anterior_de_outro_exame_nao_conta():
    audio = ["Audiometria Tonal", "Nome: MARIA FICTICIA DA SILVA"]
    assert _ausentes_em([audio, FICHA_2], 2) == [2]
