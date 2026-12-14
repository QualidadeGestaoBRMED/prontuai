"""Faltante com o laudo no documento: valor lido ou parecer do revisor (09/12/2026)."""
import types

from app.services import faltantes_encontrados as fe

# Laudo real de laboratório (DB Recife), sem dado do paciente: o nome não casa com "TGO (AST)" do BRNET.
LAUDO_TGO = """## ASPARTATO AMINOTRANSFERASE - TGO
VALOR DE REFERÊNCIA RESULTADO
27 U/L Homem: Inferior a 35 U/L
Mulher: Inferior a 31 U/L
Material: Soro Método: Enzimático
"""
# O erro "só listado": o nome e a data na lista de procedimentos do ASO, sem laudo.
SO_LISTA = """## PROCEDIMENTOS REALIZADOS
TGO (AST) 15/10/2026
TGP (ALT) 15/10/2026
"""
TABELA = [{"exame": "TGO (AST)", "status": "faltante"}, {"exame": "TGP (ALT)", "status": "faltante"},
          {"exame": "HEMOGRAMA COMPLETO", "status": "encontrado"}, {"exame": "ETANOL", "status": "faltante"}]


def _parecer(*exames, categoria="FALTANTE_INCORRETO"):
    return types.SimpleNamespace(issue_items=[types.SimpleNamespace(categoria=categoria, exame=e) for e in exames])


def test_valor_lido_no_laudo_conta_como_encontrado():
    achados = fe.encontrados(LAUDO_TGO, TABELA)
    assert [(e["exame"], e["motivo"]) for e in achados] == [("TGO (AST)", "valor_lido")]
    tgo = next(p for p in achados[0]["parametros"] if p["chave"] == "tgo")
    assert tgo["valor"] == 27
    assert fe.ausentes(LAUDO_TGO, TABELA) == ["TGP (ALT)", "ETANOL"]


def test_so_listado_no_aso_continua_faltante():
    assert fe.encontrados(SO_LISTA, TABELA) == []
    assert fe.ausentes(SO_LISTA, TABELA) == ["TGO (AST)", "TGP (ALT)", "ETANOL"]


def test_parecer_do_revisor_conta_como_encontrado():
    achados = fe.encontrados(SO_LISTA, TABELA, _parecer("ETANOL"))
    assert achados == [{"exame": "ETANOL", "motivo": "revisor", "parametros": []}]
    assert fe.ausentes(SO_LISTA, TABELA, _parecer("ETANOL")) == ["TGO (AST)", "TGP (ALT)"]


def test_outra_categoria_do_parecer_nao_conta():
    assert fe.encontrados(SO_LISTA, TABELA, _parecer("ETANOL", categoria="ENCONTRADO_INCORRETO")) == []


def test_valor_lido_vem_antes_do_revisor_e_parecer_em_dict():
    achados = fe.encontrados(LAUDO_TGO, TABELA, {"issue_items": [{"categoria": "FALTANTE_INCORRETO",
                                                                  "exame": "TGO (AST)"}]})
    assert [(e["exame"], e["motivo"]) for e in achados] == [("TGO (AST)", "valor_lido")]


def test_sem_faltante_nao_le_nada():
    assert fe.encontrados(LAUDO_TGO, [{"exame": "TGO (AST)", "status": "encontrado"}]) == []
    assert fe.encontrados(LAUDO_TGO, []) == []


def test_trava_da_conduta_recebe_so_os_ausentes_sem_prova(monkeypatch):
    from app.services.conduta import fila_aprovacao as fa
    recebido = {}
    monkeypatch.setattr(fa.cs, "sugerir", lambda md, data, ausentes, *a, **k: recebido.setdefault("ausentes", ausentes))
    monkeypatch.setattr(fa, "regras_atuais", lambda: None)
    monkeypatch.setattr(fa.user_db, "get_document_feedback", lambda _id: _parecer("ETANOL"), raising=False)
    doc = types.SimpleNamespace(id="d1", ocr_markdown=LAUDO_TGO, result_payload={"tabela_comparacao": TABELA},
                                uploaded_at=None, exams_ocr=[], exams_brnet=[], cpf=None, patient_name=None)
    fa.sugerir_para_documento(doc)
    assert recebido["ausentes"] == ["TGP (ALT)"]


def test_parecer_fora_do_ar_segue_so_com_o_valor_lido(monkeypatch):
    from app.services.conduta import fila_aprovacao as fa
    recebido = {}
    monkeypatch.setattr(fa.cs, "sugerir", lambda md, data, ausentes, *a, **k: recebido.setdefault("ausentes", ausentes))
    monkeypatch.setattr(fa, "regras_atuais", lambda: None)

    def falha(_id):
        raise RuntimeError("banco fora")
    monkeypatch.setattr(fa.user_db, "get_document_feedback", falha, raising=False)
    doc = types.SimpleNamespace(id="d1", ocr_markdown=LAUDO_TGO, result_payload={"tabela_comparacao": TABELA},
                                uploaded_at=None, exams_ocr=[], exams_brnet=[], cpf=None, patient_name=None)
    fa.sugerir_para_documento(doc)
    assert recebido["ausentes"] == ["TGP (ALT)", "ETANOL"]


def test_faltante_com_valor_alterado_leva_o_documento_ao_medico():
    from app.services.conduta import alteracao
    # A faixa do laudo é por sexo: sem o sexo do paciente, o valor fica sem referência.
    normal = "Sexo: Masculino\n" + LAUDO_TGO
    alterado = normal.replace("27 U/L", "47 U/L")
    assert any(a.startswith("TGO (AST):") and "acima" in a for a in alteracao.alteracoes(alterado, TABELA))
    assert not any(a.startswith("TGO (AST):") for a in alteracao.alteracoes(normal, TABELA))
