"""Erros de leitura achados na vistoria da Conduta Médica da staging (10/12/2026): grade de Snellen numerada,
absoluto do diferencial com dígito perdido, faixas em colunas por sexo, tabela de idade com "<" e ">", faixa de
adulto rotulada depois ("em adultos") ou antes do nome, e o teto do VCM. Textos imitam o OCR; valores fictícios.

    PYTHONPATH=back-end pytest back-end/tests/test_leitura_vistoria_1012.py -q --noconftest
"""
from app.services import normalidade_exames as ne
from app.services.conduta.leitores import qual_acuidade
from app.services.layout_ocr import LinhaPosicionada


def faixa(markdown, chave, **kw):
    leitura = ne.ler_valores(markdown, **kw)[chave]
    return (leitura.faixa.minimo, leitura.faixa.maximo) if leitura.faixa else None


# ---------------------------------------------------------------- acuidade: grade de Snellen numerada

_REGUA = ["20/400 (1)", "20/200 (2)", "20/100 (3)", "20/70 (4)", "20/50 (5)", "20/40 (6)", "20/30 (7)", "20/25 (8)",
          "20/20 (9)"]
_TEXTO_GRADE = "ACUIDADE VISUAL\nSNELLEN\n" + "\n".join(_REGUA) + "\nO.D.\nX\nO.E.\nX\nJAEGER\nJ1\n"


def _grade(col_od, col_oe):
    linhas = [LinhaPosicionada(t, 1, (100 + 80 * i, 100, 50, 10)) for i, t in enumerate(_REGUA)]
    linhas += [LinhaPosicionada("O.D.", 1, (20, 130, 30, 10)), LinhaPosicionada("X", 1, (100 + 80 * col_od, 130, 50, 10)),
               LinhaPosicionada("O.E.", 1, (20, 160, 30, 10)), LinhaPosicionada("X", 1, (100 + 80 * col_oe, 160, 50, 10)),
               LinhaPosicionada("JAEGER", 1, (20, 200, 60, 10))]
    return linhas


def test_regua_numerada_solta_no_texto_nao_vira_resultado():
    # O texto sozinho não diz onde o X caiu: antes saía 20/400 (alterado) da régua.
    out = qual_acuidade.ler(_TEXTO_GRADE)
    assert out["acuidade_visual"] in (None, "sem_conclusao")


def test_grade_lida_pela_posicao_do_x():
    out = qual_acuidade.ler(_TEXTO_GRADE, linhas=_grade(8, 8))
    assert (out["acuidade_visual"], out["acuidade_pior_olho"]) == ("normal", 20)
    out = qual_acuidade.ler(_TEXTO_GRADE, linhas=_grade(8, 3))
    assert out["acuidade_pior_olho"] == 70


def test_grade_nao_apaga_olho_pior_lido_no_texto():
    texto = "ACUIDADE VISUAL\nOD 20/20\nOE 20/60\n\n" + _TEXTO_GRADE
    out = qual_acuidade.ler(texto, linhas=_grade(8, 8))
    assert out["acuidade_pior_olho"] == 60


# ---------------------------------------------------------------- diferencial: absoluto incoerente com o total

def _leucograma(seg_abs):
    return f"""## LEUCOGRAMA
Leucócitos 7.000 /mm3 4.000 a 10.000
Segmentados 60,0 % {seg_abs} /mm3 45 a 70 % 2.000 a 7.000
"""


def test_absoluto_com_digito_perdido_volta_pelo_total():
    seg = ne.ler_valores(_leucograma("200"))["segmentados_abs"]   # 60% de 7.000 = 4.200
    assert (seg.valor, ne.classificar(seg)) == (4200, ne.NORMAL)


def test_absoluto_com_virgula_de_milhar():
    assert ne.ler_valores(_leucograma("4,200"))["segmentados_abs"].valor == 4200


def test_absoluto_sem_relacao_com_o_total_sai():
    assert "segmentados_abs" not in ne.ler_valores(_leucograma("900"))


def test_absoluto_coerente_fica():
    assert ne.ler_valores(_leucograma("4.150"))["segmentados_abs"].valor == 4150


# ---------------------------------------------------------------- faixas

_ERITROGRAMA = """## ERITROGRAMA
{cab}
Hemácias:
5,33
milhões/mm³
4,50 a 5,50
3,80 a 4,80
Sexo: {sexo}
"""


def test_colunas_por_sexo_com_unidade_composta():
    assert faixa(_ERITROGRAMA.format(cab="Homens\nMulheres", sexo="Masculino"), "eritrocitos") == (4.5, 5.5)
    assert faixa(_ERITROGRAMA.format(cab="Homens\nMulheres", sexo="Feminino"), "eritrocitos") == (3.8, 4.8)
    assert faixa(_ERITROGRAMA.format(cab="Mulheres\nHomens", sexo="Masculino"), "eritrocitos") == (3.8, 4.8)


def test_cabecalho_com_homem_lido_errado_pelo_ocr():
    assert faixa(_ERITROGRAMA.format(cab="Ilomem\nMulher", sexo="Masculino"), "eritrocitos") == (4.5, 5.5)


def test_sem_cabecalho_nem_sexo_continua_sem_faixa():
    assert faixa(_ERITROGRAMA.format(cab="", sexo=""), "eritrocitos") is None


_UREIA = """## UREIA
Resultado
23,70
mg/dL
Valor de Referência
Mulheres < 50 anos: 15 a 40 mg/dL
Mulheres > 50 anos: 21 a 43 mg/dL
Homens < 50 anos: 19 a 44 mg/dL
Homens > 50 anos: 18 a 55 mg/dL
Sexo: Masculino
"""


def test_tabela_com_menor_e_maior_que_a_idade():
    assert faixa(_UREIA, "ureia", idade_paciente=30) == (19, 44)
    assert faixa(_UREIA, "ureia", idade_paciente=61) == (18, 55)
    # 50 anos completos não cabe no "< 50": a tabela só fecha com o "> 50".
    assert faixa(_UREIA, "ureia", idade_paciente=50) == (18, 55)


def test_maior_que_a_idade_continua_estrito_quando_ha_linha_de_adulto():
    glicose = """## GLICOSE
Resultado 107 mg/dL
Criança 60,0 a 100,0
Adulto 70,0 a 105,0
> 60 anos 80,0 a 115,0
> 70 anos 83,0 a 110,0
"""
    assert faixa(glicose, "glicemia", idade_paciente=60) == (70, 105)
    assert faixa(glicose, "glicemia", idade_paciente=64) == (80, 115)


def test_faixa_de_adulto_rotulada_depois_do_intervalo():
    plaquetas = """## CONTAGEM DE PLAQUETAS
Plaquetas /mm3
215.000
/mm
150.000 a 450.000/mm em adultos
140.000 a 500.000/mm em crianças
"""
    assert faixa(plaquetas, "plaquetas", idade_paciente=50) == (150000, 450000)


def test_faixa_de_adulto_antes_do_nome_da_contagem():
    leucograma = """## LEUCOGRAMA
Valores de Referência
Valores encontrados
Adultos
3.500 10.000
Leucócitos por mm3
7.900
/mm3
"""
    assert faixa(leucograma, "leucocitos") == (3500, 10000)


def test_vcm_com_teto_103():
    vcm = """## ERITROGRAMA
Volume corpuscular médio (VCM)
86 fL
83 a 103 fL
"""
    assert faixa(vcm, "vcm") == (83, 103)
