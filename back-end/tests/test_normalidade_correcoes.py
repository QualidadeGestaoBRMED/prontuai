"""Valor de laboratório corrigido pelo revisor na Checagem (10/12/2026): substitui o lido na leitura, na tela, na
fila do médico e na conduta; a faixa continua a do laudo e a situação sai dela."""
from app.services import normalidade_exames as ne
from app.services.conduta import conduta_sugerida as cs

_LAUDO = """## GLICOSE EM JEJUM
Resultado: 298 mg/dL
Valor de referência: 70 a 99 mg/dL
## CREATININA
Resultado: 1,32 mg/dL
Valor de referência: 0,84 a 1,25 mg/dL
"""


def test_valor_corrigido_substitui_o_lido_e_recalcula_a_situacao():
    lido = ne.ler_valores(_LAUDO)["glicemia"]
    assert (lido.valor, ne.classificar(lido)) == (298, ne.ACIMA)
    corrigido = ne.ler_valores(_LAUDO, correcoes={"glicemia": 98})["glicemia"]
    assert (corrigido.valor, corrigido.valor_texto, corrigido.valor_lido) == (98, "98", "298")
    assert (corrigido.faixa.minimo, corrigido.faixa.maximo) == (70, 99)
    assert ne.classificar(corrigido) == ne.NORMAL
    # O que não foi corrigido segue como lido.
    assert ne.ler_valores(_LAUDO, correcoes={"glicemia": 98})["creatinina"].valor == 1.32


def test_decimal_sai_com_virgula_e_nova_correcao_guarda_o_primeiro_lido():
    leituras = ne.corrigir(ne.ler_valores(_LAUDO), {"creatinina": 1.1})
    assert leituras["creatinina"].valor_texto == "1,1"
    assert ne.corrigir(leituras, {"creatinina": 1.2})["creatinina"].valor_lido == "1,32"


def test_parametro_sem_leitura_nao_e_inventado():
    assert "hemoglobina" not in ne.ler_valores(_LAUDO, correcoes={"hemoglobina": 14})


def test_a_tela_recebe_o_corrigido_e_o_lido():
    itens, _ = ne.avaliar(_LAUDO, [], ["GLICOSE EM JEJUM"], correcoes={"glicemia": 98})
    par = next(p for i in itens for p in i["parametros"] if p["chave"] == "glicemia")
    assert (par["valor"], par["valor_lido"], par["situacao"]) == (98, "298", ne.NORMAL)


def test_conduta_usa_o_valor_corrigido_e_muda_o_hash():
    sem = cs.features_do_documento(_LAUDO, None, ["GLICOSE EM JEJUM"], usar_llm=False)
    com = cs.features_do_documento(_LAUDO, None, ["GLICOSE EM JEJUM"], usar_llm=False, correcoes={"glicemia": 98})
    assert (sem["glicemia__valor"], sem["glicemia__status"]) == (298, "acima")
    assert (com["glicemia__valor"], com["glicemia__status"]) == (98, "normal")
    assert cs.hash_entrada(_LAUDO, None) == cs.hash_entrada(_LAUDO, None, correcoes={})
    assert cs.hash_entrada(_LAUDO, None) != cs.hash_entrada(_LAUDO, None, correcoes={"glicemia": 98})


_SOROLOGIA = """## VDRL
Resultado: Reagente 1/4
Valor de referência: Não reagente
"""


def test_ajuste_para_normal_vale_na_leitura_e_guarda_a_situacao_lida():
    lida = ne.ler_valores(_LAUDO, correcoes={"glicemia": {"valor": None, "situacao": "normal"}})["glicemia"]
    assert (lida.valor, ne.classificar(lida), lida.situacao_lida) == (298, ne.NORMAL, ne.ACIMA)


def test_ajuste_para_normal_em_qualitativo():
    sem = ne.ler_valores(_SOROLOGIA)["vdrl"]
    assert ne.classificar(sem) == ne.ALTERADO
    com = ne.ler_valores(_SOROLOGIA, correcoes={"vdrl": {"valor": None, "situacao": "normal"}})["vdrl"]
    assert (ne.classificar(com), com.situacao_lida) == (ne.NORMAL, ne.ALTERADO)


def test_conduta_usa_a_situacao_ajustada():
    ajuste = {"glicemia": {"valor": None, "situacao": "normal"}}
    com = cs.features_do_documento(_LAUDO, None, ["GLICOSE EM JEJUM"], usar_llm=False, correcoes=ajuste)
    # O valor segue o lido (o modelo vê o número); a situação e o desvio são os do ajuste.
    assert (com["glicemia__valor"], com["glicemia__status"], com["glicemia__desvio"]) == (298, "normal", 0.0)
    vdrl = cs.features_do_documento(_SOROLOGIA, None, ["VDRL"], usar_llm=False,
                                    correcoes={"vdrl": {"valor": None, "situacao": "normal"}})
    assert vdrl["vdrl__status"] == "normal"
