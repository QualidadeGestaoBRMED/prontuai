from app.services import tipo_documento


def test_homologacao_de_atestado_sem_aso():
    md = "## BR MED SAÚDE CORPORATIVA\n\nHomologação de Atestado\n\nNome FULANO\nEmpresa X\n"
    assert tipo_documento.nao_aso(md) == "Homologação de Atestado"


def test_atendimento_assistencial_sem_aso():
    assert tipo_documento.nao_aso("Atendimento Assistencial\nDados do paciente:\n") == "Atendimento Assistencial"


def test_pdf_com_aso_e_pagina_de_atestado_continua_sendo_aso():
    md = "Atestado de Saúde Ocupacional\n...\nHomologação de Atestado\n"
    assert tipo_documento.nao_aso(md) is None


def test_documento_comum_e_vazio():
    assert tipo_documento.nao_aso("Hemograma completo\nResultado\n") is None
    assert tipo_documento.nao_aso("") is None
    assert tipo_documento.nao_aso(None) is None


def test_mensagem_diz_o_tipo_e_nao_repassa_o_erro_da_consulta():
    texto = tipo_documento.mensagem("Homologação de Atestado")
    assert "Homologação de Atestado" in texto and "cnpj" not in texto.lower()
