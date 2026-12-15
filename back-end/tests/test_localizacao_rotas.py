"""
Rotas do atalho até o PDF: onde cada exame está (`/localizacoes`) e o texto do
OCR com a posição de cada linha (`/texto`), que a busca do visualizador usa.

As duas leem o layout gravado pelo OCR e o pareiam com o markdown; sem layout,
respondem `disponivel: false` e a tela segue como era.
"""
import importlib
import sys
import types

import pytest
from fastapi import HTTPException

from app.models.user import User, UserRole
from app.services import layout_ocr
from app.services.ocr_service import textract_to_markdown


def _bb(x, y, w, h):
    return {"Geometry": {"BoundingBox": {"Left": x, "Top": y, "Width": w, "Height": h}}}


def _resposta(*linhas):
    """Resposta do Textract: cada linha (texto, y), palavras de 0,01 por letra."""
    blocos = []
    for n, (texto, y) in enumerate(linhas):
        ids, x = [], 0.1
        for m, palavra in enumerate(texto.split()):
            ids.append(f"w{n}-{m}")
            blocos.append({"BlockType": "WORD", "Id": f"w{n}-{m}", "Text": palavra, **_bb(x, y, 0.01 * len(palavra), 0.02)})
            x += 0.01 * len(palavra) + 0.01
        blocos.append({
            "BlockType": "LINE", "Id": f"l{n}", "Text": texto, **_bb(0.1, y, x - 0.11, 0.02),
            "Relationships": [{"Type": "CHILD", "Ids": ids}],
        })
    return {"Blocks": blocos}


ASO = _resposta(("Exames complementares realizados:", 0.30), ("GLICEMIA DE JEJUM 10/10/2026", 0.35))
LAUDO = _resposta(("GLICOSE", 0.20), ("Resultado: 110 mg/dL", 0.22))
MARKDOWN = textract_to_markdown(ASO, pagina=1) + "\n\n" + textract_to_markdown(LAUDO, pagina=2)
LAYOUT = layout_ocr.montar(layout_ocr.linhas_textract(ASO, pagina=1) + layout_ocr.linhas_textract(LAUDO, pagina=2))
PAYLOAD = {
    "tabela_comparacao": [{"exame": "GLICEMIA DE JEJUM", "status": "encontrado"}],
    "analysis_details": {"match_confidence": [{"exame": "GLICEMIA DE JEJUM", "ocr_match": "GLICOSE"}]},
}


class BancoFalso:
    def __init__(self, documento=None, layout=None):
        self.documento = documento
        self.layout = layout

    def get_document_by_id(self, document_id):
        return self.documento

    def get_document_layout(self, document_id):
        return self.layout


def _documento():
    return types.SimpleNamespace(ocr_markdown=MARKDOWN, result_payload=PAYLOAD, cpf=None)


def carregar(monkeypatch, banco):
    # Mesmo truque de test_normalidade_exames.py: importar o router carrega
    # `app.api` inteiro, que cria um cliente da OpenAI e abre o banco na importação.
    monkeypatch.setenv("OPENAI_API_KEY", "chave-de-teste")
    import app.core.config as config
    for chave, valor in {"APP_ENV": "test", "JWT_SECRET_KEY": "x" * 40, "DEV_AUTH_BYPASS": False}.items():
        monkeypatch.setattr(config.settings, chave, valor, raising=False)
    falso = types.ModuleType("app.core.database")
    falso.user_db = banco
    monkeypatch.setitem(sys.modules, "app.core.database", falso)
    for nome in ("app.core.auth", "app.api.v1.localizacao"):
        sys.modules.pop(nome, None)
    return importlib.import_module("app.api.v1.localizacao")


def usuario():
    return User(id="revisora", email="revisora@grupobrmed.com.br", name="Revisora", role=UserRole.CHECKER, is_active=True)


def test_texto_traz_cada_linha_com_a_posicao_e_as_palavras(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso(_documento(), LAYOUT))
    resposta = rota.texto_do_documento("doc-1", current_user=usuario())
    assert resposta.disponivel
    assert [(l.pagina, l.texto) for l in resposta.linhas] == [
        (1, "Exames complementares realizados:"),
        (1, "GLICEMIA DE JEJUM 10/10/2026"),
        (2, "GLICOSE"),
        (2, "Resultado: 110 mg/dL"),
    ]
    resultado = resposta.linhas[3]
    assert (resultado.x, resultado.y) == (0.1, 0.22)
    # "Resultado:", "110", "mg/dL" — a faixa de cada palavra, em fração da página.
    assert resultado.palavras[1] == [0.21, 0.03]


def test_texto_sem_layout_nao_esta_disponivel(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso(_documento(), None))
    resposta = rota.texto_do_documento("doc-1", current_user=usuario())
    assert not resposta.disponivel and resposta.linhas == []


def test_texto_de_documento_inexistente_e_404(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso())
    with pytest.raises(HTTPException) as erro:
        rota.texto_do_documento("doc-1", current_user=usuario())
    assert erro.value.status_code == 404


def test_localizacoes_poe_o_laudo_antes_da_lista_do_aso(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso(_documento(), LAYOUT))
    resposta = rota.localizacoes_do_documento("doc-1", current_user=usuario())
    assert resposta.disponivel
    (exame,) = resposta.exames
    # O nome lido no OCR ("GLICOSE") também vale para achar o laudo.
    assert [o.pagina for o in exame.ocorrencias] == [2, 1]


def test_sender_fica_de_fora(monkeypatch):
    rota = carregar(monkeypatch, BancoFalso())
    assert UserRole.SENDER not in rota._LEITORES


# ── Checklist de Campos ────────────────────────────────────────────────────

FICHA = _resposta(
    ("## ASO - Atestado de Saúde Ocupacional", 0.08),
    ("Nome: FULANO DE TAL", 0.10),
    ("CPF: 123.456.789-09", 0.12),
    ("Data do exame: 10/10/2026", 0.14),
    ("CRM 52.12345-6 Dr. Medico", 0.16),
    ("Assinatura do medico: ____", 0.18),
)
MARKDOWN_FICHA = textract_to_markdown(FICHA, pagina=1)
LAYOUT_FICHA = layout_ocr.montar(layout_ocr.linhas_textract(FICHA, pagina=1))


def _caixa(c):
    return (round(c.x, 2), round(c.y, 2), round(c.w, 2))


def test_campos_apontam_o_trecho_que_a_checklist_achou(monkeypatch):
    documento = types.SimpleNamespace(
        ocr_markdown=MARKDOWN_FICHA,
        result_payload={"tabela_comparacao": [], "patient_name": "Fulano de Tál"},
        cpf=None,
    )
    rota = carregar(monkeypatch, BancoFalso(documento, LAYOUT_FICHA))
    campos = {c.campo: c.ocorrencias for c in rota.localizacoes_do_documento("doc-1", current_user=usuario()).campos}
    assert list(campos) == ["cpf", "nome_paciente", "data", "crm_medico", "assinatura", "aso"]
    # Cada palavra tem 0,01 por letra e 0,01 de espaço, a partir de x = 0,1.
    assert _caixa(campos["cpf"][0].caixas[0]) == (0.15, 0.12, 0.14)          # "123.456.789-09"
    assert _caixa(campos["nome_paciente"][0].caixas[0]) == (0.16, 0.10, 0.13)  # "FULANO DE TAL", sem o acento
    assert _caixa(campos["data"][0].caixas[0]) == (0.25, 0.14, 0.10)         # "10/10/2026"
    assert _caixa(campos["crm_medico"][0].caixas[0]) == (0.10, 0.16, 0.14)   # "CRM 52.12345-6"
    assert _caixa(campos["assinatura"][0].caixas[0]) == (0.10, 0.18, 0.10)   # "Assinatura"


def test_campos_sao_as_mesmas_linhas_da_checklist():
    from app.services import workflow_service as ws
    linhas = ws._extrair_linhas_markdown(MARKDOWN_FICHA)
    checklist = {c["field"]: c["evidence"] for c in ws._avaliar_campos(MARKDOWN_FICHA, linhas, "Fulano de Tál")}
    pares = [(t, ws._normalizar_busca(t)) for t, _ in linhas]
    for campo, _rotulo, indices in ws.linhas_dos_campos(pares, "Fulano de Tál"):
        assert [pares[i][0] for i in indices] == checklist[campo]


def test_crm_sem_numero_fica_so_com_a_sigla():
    from app.services.workflow_service import trecho_do_campo
    assert trecho_do_campo("crm_medico", "CRM do medico") == (0, 3)
    assert trecho_do_campo("crm_medico", "CRM/RJ 123456 - Dr.") == (0, 13)
    assert trecho_do_campo("assinatura", "Data ____________") == (5, 17)
    assert trecho_do_campo("nome_paciente", "Paciente: FULANO DE TAL", "Fulano") == (10, 16)


def test_aso_so_pelo_titulo():
    """Título do ASO conta; a sigla citada no meio da frase (e-mail, observação) não."""
    from app.services import workflow_service as ws

    def achou(*linhas):
        md = "\n".join(linhas)
        campos = ws._avaliar_campos(md, ws._extrair_linhas_markdown(md))
        return next(c for c in campos if c["field"] == "aso")["found"]

    assert achou("ATESTADO DE SAÚDE OCUPACIONAL")
    assert achou("Atestado de Saúde Ocupacional / Medical Health Certificate")
    assert achou("## ASO")
    assert achou("ASO - Atestado de", "Saúde Ocupacional")
    assert not achou("Aguardo retorno para a liberação do ASO.", "Imprimir ASO")
    assert not achou("ASO - ASSESSORIA EM SAÚDE OCUPACIONAL LTDA")  # nome de empresa, não o título
    assert not achou("Hemograma completo", "Glicemia de jejum")
    assert ws.trecho_do_campo("aso", "## ASO - Atestado de Saúde Ocupacional") == (3, 38)


# ── Dados de outra pessoa (STC-947) ────────────────────────────────────────
# CPFs fictícios com dígito verificador válido.

FICHA_COM_LAUDO_DE_OUTRO = _resposta(
    ("Nome: FULANO DE TAL", 0.10),
    ("CPF: 123.456.789-09", 0.12),
    ("ELETROCARDIOGRAMA", 0.30),
    ("Paciente: CICRANO SOUZA LIMA", 0.32),
    ("CPF: 111.444.777-35", 0.34),
)
MARKDOWN_OUTRO = textract_to_markdown(FICHA_COM_LAUDO_DE_OUTRO, pagina=1)
LAYOUT_OUTRO = layout_ocr.montar(layout_ocr.linhas_textract(FICHA_COM_LAUDO_DE_OUTRO, pagina=1))


def test_com_cpf_do_pedido_o_campo_cpf_aponta_so_o_do_paciente(monkeypatch):
    documento = types.SimpleNamespace(
        ocr_markdown=MARKDOWN_OUTRO,
        result_payload={"tabela_comparacao": [], "patient_name": "Fulano de Tal", "cpf_processado": "12345678909"},
        cpf=None,
    )
    rota = carregar(monkeypatch, BancoFalso(documento, LAYOUT_OUTRO))
    campos = {c.campo: c.ocorrencias for c in rota.localizacoes_do_documento("doc-1", current_user=usuario()).campos}
    assert [o.caixas[0].y for o in campos["cpf"]] == [0.12]


def _analisar(markdown, cpf, nome, nomes=frozenset()):
    """O que a análise (`workflow_service`) grava em `analysis_details.outra_pessoa`,
    rodando sobre as linhas do MARKDOWN — a rota roda sobre as do layout."""
    from app.services import identidade_laudo
    linhas = markdown.splitlines()
    return identidade_laudo.para_payload(
        identidade_laudo.pessoas_no_documento(linhas, cpf, nome, nomes_conhecidos=nomes), linhas
    )


def test_outra_pessoa_aponta_o_cpf_e_o_nome_dela(monkeypatch):
    salvas = _analisar(MARKDOWN_OUTRO, "123.456.789-09", "Fulano de Tal")
    documento = types.SimpleNamespace(
        ocr_markdown=MARKDOWN_OUTRO,
        result_payload={"tabela_comparacao": [], "patient_name": "Fulano de Tal", "analysis_details": {"outra_pessoa": salvas}},
        cpf="123.456.789-09",
    )
    rota = carregar(monkeypatch, BancoFalso(documento, LAYOUT_OUTRO))
    campos = {c.campo: c.ocorrencias for c in rota.localizacoes_do_documento("doc-1", current_user=usuario()).campos}
    ocorrencias = campos["outra_pessoa:0"]
    # Linha do nome e linha do CPF, na ordem do documento; caixa só do trecho.
    assert [_caixa(o.caixas[0]) for o in ocorrencias] == [(0.20, 0.32, 0.18), (0.15, 0.34, 0.14)]


FICHA_COM_DOIS_LAUDOS_DE_OUTROS = _resposta(
    ("Nome: FULANO DE TAL", 0.10),
    ("CPF: 123.456.789-09", 0.12),
    ("ELETROCARDIOGRAMA", 0.30),
    ("Paciente: CICRANO SOUZA LIMA", 0.32),
    ("CPF: 111.444.777-35", 0.34),
    ("ESPIROMETRIA", 0.50),
    ("Paciente: BELTRANO ROCHA DIAS", 0.52),
)


def test_chaves_da_analise_e_da_rota_sao_as_mesmas(monkeypatch):
    # A análise lê o markdown (com "## " nos cabeçalhos); a rota, o layout.
    # Aviso forte (nome + CPF) e aviso só pelo nome no mesmo documento.
    markdown = textract_to_markdown(FICHA_COM_DOIS_LAUDOS_DE_OUTROS, pagina=1)
    layout = layout_ocr.montar(layout_ocr.linhas_textract(FICHA_COM_DOIS_LAUDOS_DE_OUTROS, pagina=1))
    salvas = _analisar(markdown, "123.456.789-09", "Fulano de Tal", {"BELTRANO", "ROCHA", "DIAS"})
    assert [(p["chave"], p["tipo"]) for p in salvas] == [("outra_pessoa:0", "nome_e_cpf"), ("outra_pessoa:1", "so_nome")]
    documento = types.SimpleNamespace(
        ocr_markdown=markdown,
        result_payload={"tabela_comparacao": [], "patient_name": "Fulano de Tal", "analysis_details": {"outra_pessoa": salvas}},
        cpf="123.456.789-09",
    )
    rota = carregar(monkeypatch, BancoFalso(documento, layout))
    campos = {c.campo: c.ocorrencias for c in rota.localizacoes_do_documento("doc-1", current_user=usuario()).campos}
    assert {p["chave"] for p in salvas} <= set(campos)
    assert [o.caixas[0].y for o in campos["outra_pessoa:1"]] == [0.52]


def test_sem_pessoa_no_payload_nao_ha_alerta(monkeypatch):
    # A rota não detecta de novo: documento sem `outra_pessoa` gravado não ganha alerta.
    documento = types.SimpleNamespace(
        ocr_markdown=MARKDOWN_OUTRO,
        result_payload={"tabela_comparacao": [], "patient_name": "Fulano de Tal"},
        cpf="123.456.789-09",
    )
    rota = carregar(monkeypatch, BancoFalso(documento, LAYOUT_OUTRO))
    campos = [c.campo for c in rota.localizacoes_do_documento("doc-1", current_user=usuario()).campos]
    assert not any(c.startswith("outra_pessoa") for c in campos)


def test_exame_de_um_parametro_tambem_procura_os_nomes_do_resultado(monkeypatch):
    # O laudo de TRIGLICERÍDEOS se chama "TRIGLICÉRIDES" e o clique caía só na lista do ASO (15/12/2026).
    rota = carregar(monkeypatch, BancoFalso())
    assert "TRIGLICERIDES" in rota._nomes_do_resultado("TRIGLICERÍDEOS")
    assert rota._nomes_do_resultado("LIPIDOGRAMA") == set()  # mais de um parâmetro: o nome do exame basta
    assert rota._nomes_do_resultado("AUDIOMETRIA TONAL") == set()
