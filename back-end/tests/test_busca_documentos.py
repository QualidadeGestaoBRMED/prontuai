"""
Condição da busca das telas de lista — `_filtro_busca_documento`.

**Por que existe.** Histórico, Pendentes e Checagem têm UM campo de busca que
atende a CPF, nome do paciente, nome do arquivo e e-mail de quem enviou. O CPF é
o caso delicado: a coluna guarda só dígitos (`52998224725`) e a tela exibe
formatado (`529.982.247-25`), então o usuário copia da própria tela um valor que
o `ILIKE` cru não encontra.

Isso já foi regressão uma vez: enquanto o Histórico filtrava no cliente, ele
normalizava os dígitos; ao mover a busca para o banco, a normalização ficou para
trás e buscar por CPF formatado passou a não achar nada. O teste trava a volta
disso sem precisar de banco — ele lê a expressão SQL compilada.
"""
import re

import pytest

from app.core.database_postgres import _filtro_busca_documento


def _sql(termo: str) -> str:
    """SQL da condição, com os valores embutidos, para poder inspecionar."""
    return str(
        _filtro_busca_documento(termo).compile(compile_kwargs={"literal_binds": True})
    )


@pytest.mark.parametrize(
    "coluna",
    ["cpf", "filename", "uploaded_by_user_email", "patient_name"],
)
def test_busca_cobre_as_quatro_colunas(coluna):
    """Um campo só atende aos quatro, senão o usuário não acha o que vê na tela."""
    assert coluna in _sql("MARIA")


def test_cpf_formatado_vira_comparacao_por_digitos():
    """`529.982.247-25` precisa achar a linha gravada como `52998224725`."""
    sql = _sql("529.982.247-25")
    # A comparação normalizada usa só os dígitos do termo, direto na coluna.
    assert "%52998224725%" in sql.replace("'", "")


def test_cpf_parcial_tambem_normaliza():
    assert "%529982%" in _sql("529.982").replace("'", "")


def test_nenhuma_condicao_transforma_a_coluna():
    """Função sobre a coluna (`regexp_replace(cpf)`) impede o índice trigram da migration 033 e o OR inteiro
    vira varredura da tabela (STC-1368: 175 ms → 0,8 ms)."""
    for termo in ("MARIA", "529.982.247-25", "ASO 2026.pdf"):
        assert "regexp_replace" not in _sql(termo)


def test_termo_com_digito_no_meio_de_texto_mantem_o_like_original():
    """`ASO 2026.pdf` tem dígitos, mas ainda precisa achar pelo nome do arquivo."""
    sql = _sql("ASO 2026.pdf").replace("'", "")
    assert "%ASO 2026.pdf%" in sql
    assert "%2026%" in sql  # os dígitos também são tentados, de graça
