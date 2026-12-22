import pytest

from app.services.patient_name_extractor import extract_patient_name_from_markdown


def test_prefers_repeated_correct_name_over_corrupted_bilingual_line():
    markdown = """
Dados do paciente:
Nome CARLOS EDUARDO FONSECA BARBOSA Empresa EXEMPLONAV SERVIÇOS MAR TIMOS LTDA.
CPF 111.444.777-35

Nome / Name: C RLOS EDU RDO F NSECA B RBOSA

1. IDENTIFICAÇÃO DO PACIENTE
NOME: CARLOS EDUARDO FONSECA BARBOSA

NOME: CARLOS EDUARDO FONSECA BARBOSA
Nome: CARLOS EDUARDO FONSECA BARBOSA Empresa: 500359 - CLIMED
"""

    assert (
        extract_patient_name_from_markdown(markdown)
        == "CARLOS EDUARDO FONSECA BARBOSA"
    )


def test_uses_bounded_name_without_colon_even_with_one_occurrence():
    markdown = (
        "Dados do paciente:\n"
        "Nome MARIA EDUARDA DA SILVA Empresa ACME SERVIÇOS LTDA.\n"
        "Nascimento 01/01/1990 CPF 123.456.789-00\n"
    )

    assert extract_patient_name_from_markdown(markdown) == "MARIA EDUARDA DA SILVA"


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        (
            "Nome / Name: ADRIANA FICTICIA FONSECA Matrícula / Register: 123\n",
            "ADRIANA FICTICIA FONSECA",
        ),
        ("Nome do paciente: José da Silva\n", "José da Silva"),
        ("## Paciente : SAMUEL FICTICIO CUNHA\n", "SAMUEL FICTICIO CUNHA"),
        ("## Nome: ANA CLÁUDIA DE ASSIS\n", "ANA CLÁUDIA DE ASSIS"),
    ],
)
def test_supports_existing_name_labels(markdown, expected):
    assert extract_patient_name_from_markdown(markdown) == expected


def test_consensus_normalizes_case_and_accents():
    markdown = """
Nome / Name: OCR INCOMPLETO ERRADO
Nome: João Antônio da Silva
NOME: JOAO ANTONIO DA SILVA
NOME: JOÃO ANTÔNIO DA SILVA
"""

    assert extract_patient_name_from_markdown(markdown) == "João Antônio da Silva"


def test_does_not_treat_nascimento_surname_as_a_trailing_field():
    markdown = """
Nome / Name: ANA FICTICIA SILVA DO NASCIMENTO
Nome: ANA FICTICIA SILVA DO NASCIMENTO
"""

    assert (
        extract_patient_name_from_markdown(markdown)
        == "ANA FICTICIA SILVA DO NASCIMENTO"
    )


def test_strips_birth_field_only_when_followed_by_a_date():
    markdown = "Nome: MARIA JESSICA DO NASCIMENTO Nascimento 01/01/1990\n"

    assert (
        extract_patient_name_from_markdown(markdown)
        == "MARIA JESSICA DO NASCIMENTO"
    )


def test_groups_candidates_that_only_differ_by_word_spacing():
    markdown = """
Nome / Name: FICTINO PONTES E SILVA JUNIOR
Nome: FICTINO PONTES E SILVAJUNIOR
Nome: FICTINO PONTES E SILVAJUNIOR
"""

    assert (
        extract_patient_name_from_markdown(markdown)
        == "FICTINO PONTES E SILVA JUNIOR"
    )


def test_does_not_prefer_an_ocr_split_over_a_bilingual_name():
    markdown = """
Nome / Name: FICTINO DA COSTA BERNARDO
Nome FICTINO DA COSTA BERNARDO Empresa ACME LTDA.
Nome: Lindem berg da Costa Bernardo Idade: 38
"""

    assert (
        extract_patient_name_from_markdown(markdown)
        == "FICTINO DA COSTA BERNARDO"
    )


@pytest.mark.parametrize(
    "markdown",
    [
        "",
        "Nome:\nCPF: 123.456.789-00\n",
        "Nome: N/A\n",
        "Nome da empresa: ACME LTDA.\n",
        "Paciente: 123456\n",
    ],
)
def test_rejects_empty_or_non_name_values(markdown):
    assert extract_patient_name_from_markdown(markdown) is None


# "Nome Completo" é rótulo. Antes, o padrão "Nome ... Empresa" o tratava como
# começo do nome e devolvia "Completo: FULANO" (17 documentos de jul a out/2026).
@pytest.mark.parametrize(
    "markdown",
    [
        "Nome Completo: MARIA EDUARDA DA SILVA Empresa: ACME SERVIÇOS LTDA.\n",
        "Nome Completo: MARIA EDUARDA DA SILVA\nEmpresa: ACME SERVIÇOS LTDA.\n",
        "## Nome completo:MARIA EDUARDA DA SILVA\n",
        "Nome Completo / Full Name: MARIA EDUARDA DA SILVA\n",
    ],
)
def test_nome_completo_e_rotulo_nao_parte_do_nome(markdown):
    assert extract_patient_name_from_markdown(markdown) == "MARIA EDUARDA DA SILVA"


# "Nome:" vazio com o campo seguinte colado na mesma linha: o valor é da
# empresa, não do paciente.
@pytest.mark.parametrize(
    "markdown",
    [
        "Nome: Empresa: ACME SERVIÇOS LTDA.\n",
        "Nome: Empresa\n",
        "Nome: CPF: 111.444.777-35\n",
    ],
)
def test_nao_aceita_outro_campo_como_nome(markdown):
    assert extract_patient_name_from_markdown(markdown) is None


def test_campo_vazio_nao_esconde_o_nome_do_paciente():
    markdown = "Nome: Empresa: ACME SERVIÇOS LTDA.\nPaciente: MARIA EDUARDA DA SILVA\n"
    assert extract_patient_name_from_markdown(markdown) == "MARIA EDUARDA DA SILVA"
