"""
Leitura determinística da Ficha Médica da BR MED (STC-1068).

Textos FICTÍCIOS no formato da ficha real (sem dados de pessoas). Rodar com --noconftest:
    PYTHONPATH=. pytest tests/test_ficha_clinica_regras.py -q --noconftest
"""
from app.services.ficha_clinica_regras import ler_ficha_regras

FICHA_NEGACOES = """\
Anamnese: Paciente sem queixas atuais. Não faz uso de medicamentos. Nega doenças crônicas. Nega cirurgias prévias.
Nega alergias medicamentosas. Nada digno de nota na história familiar. Nega internações.
História Ocupacional: Nega histórico de acidentes de trabalho. Nega afastamentos pela Previdência Social.
Hábitos de Vida:
Atividade Física: Até 2x por semana.
Nega etilismo, nega uso de drogas e nega tabagismo
Observações da Ficha Médica: NEGA CONVULSÃO, DESMAIO, VERTIGEM, SONOLÊNCIA DIURNA. Nega acrofobia e claustrofobia.
Exame Físico
Paciente em bom estado geral, corado, hidratado.
Teste de Romberg negativo.
Sinais Vitais
Pressão Sistólica
Pressão Diastólica
Circunferência Abdominal
120
80
88
Pulso
Peso
Altura
IMC
70,00
168
24.80
57
"""

FICHA_DOENCAS = """\
Anamnese: Paciente sem queixas atuais. Uso de medicamento(s): BENICAR 20MG, METFORMINA 850MG E RIVOTRIL. Doença(s) crônica(s): DISTURBIOS DO METABOLISMO DE LIPOPROTEINAS, DIABETES MELLITUS NÃO-INSULINO-DEPENDENTE, HIPERTENSÃO ESSENCIAL.
Cirurgia(s) prévia(s): RETIRADA DE CISTO HÁ 2 MESES
Nega alergias medicamentosas. Histórico familiar: PAI COM HAS E AVC. Internação(ões): PARA A CIRURGIA
História Ocupacional: Nega histórico de acidentes de trabalho. Nega afastamentos pela Previdência Social.
Hábitos de Vida:
Atividade Física: Nunca Sedentário.
Etilismo: SOCIAL
Tempo de tabagismo: 10 ANOS
Exame Físico
Teste de Romberg positivo.
Sinais Vitais
Pressão Sistólica (mmHg): 140
Pressão Diastólica (mmHg): 90
Circunferência
Abdominal
(cm):
62
Pulso (bpm): 72
Peso (kg): 80
Altura (cm): 175
IMC (kg/m2): 26.12
"""


def _confere_trechos(texto, ficha):
    """Todo trecho existe literalmente no texto, cabe em 120 caracteres e só existe quando há valor."""
    for bloco in ("anamnese", "condicoes", "exame_fisico", "historico_familiar", "medicamentos"):
        b = getattr(ficha, bloco)
        for nome in type(b).model_fields:
            c = getattr(b, nome)
            if c.valor == "nao_informado":
                assert c.trecho is None, (bloco, nome)
            else:
                assert c.trecho and c.trecho in texto and len(c.trecho) <= 120, (bloco, nome, c.trecho)


def test_grade_de_sinais_vitais_em_ordem_trocada():
    sv = ler_ficha_regras(FICHA_NEGACOES).sinais_vitais
    assert (sv.pa_sistolica, sv.pa_diastolica, sv.circ_abdominal_cm) == (120, 80, 88)
    # "70,00 / 168 / 24.80 / 57": o formato decide, e 70/1,68² fecha com 24.80.
    assert (sv.peso_kg, sv.altura_cm, sv.imc, sv.freq_cardiaca) == (70.0, 168, 24.80, 57)


def test_rotulo_valor_com_rotulo_partido():
    sv = ler_ficha_regras(FICHA_DOENCAS).sinais_vitais
    assert (sv.pa_sistolica, sv.pa_diastolica) == (140, 90)
    assert sv.circ_abdominal_cm == 62  # "Circunferência / Abdominal / (cm): / 62"
    assert (sv.freq_cardiaca, sv.peso_kg, sv.altura_cm, sv.imc) == (72, 80, 175, 26.12)


def test_imc_que_nao_fecha_derruba_peso_altura_e_imc():
    texto = FICHA_NEGACOES.replace("24.80", "31.50")
    sv = ler_ficha_regras(texto).sinais_vitais
    assert sv.peso_kg is None and sv.altura_cm is None and sv.imc is None


def test_anamnese_com_negacoes():
    f = ler_ficha_regras(FICHA_NEGACOES)
    an = f.anamnese
    for campo in ("queixa_atual", "usa_medicamento", "doenca_cronica", "cirurgia_previa", "alergia",
                  "internacao", "acidente_trabalho", "afastamento_inss", "uso_drogas"):
        assert getattr(an, campo).valor == "nao", campo
    assert an.alergia.trecho == "Nega alergias medicamentosas"
    assert an.cirurgia_ha_menos_de_4_meses.valor == "nao"  # nega cirurgias
    assert (an.tabagismo.valor, an.etilismo.valor, an.atividade_fisica.valor) == ("nao", "nao", "ate_2x_semana")
    # "Nega doenças crônicas" vale "nao" para as condições; gestação não é doença crônica.
    assert f.condicoes.hipertensao.valor == "nao"
    assert f.condicoes.hipertensao.trecho == "Nega doenças crônicas"
    assert f.condicoes.gestacao.valor == "nao_informado"
    assert f.historico_familiar.diabetes.valor == "nao"
    assert f.medicamentos.anti_hipertensivo.valor == "nao"
    assert f.outros_achados_relevantes == [] and f.fonte == "regras"
    _confere_trechos(FICHA_NEGACOES, f)


def test_negacoes_explicitas_do_medico_e_romberg():
    f = ler_ficha_regras(FICHA_NEGACOES)
    c = f.condicoes
    assert c.epilepsia_convulsao.valor == "nao"
    assert c.epilepsia_convulsao.trecho.startswith("NEGA CONVULSÃO")
    assert c.labirintite_vertigem.valor == "nao"
    assert c.fobia_altura_ou_confinamento.valor == "nao"
    assert c.fobia_altura_ou_confinamento.trecho.startswith("Nega acrofobia")
    assert f.exame_fisico.romberg_positivo.valor == "nao"
    assert f.exame_fisico.romberg_positivo.trecho == "Romberg negativo"
    # Só explícito: nada na ficha sobre lactação, doença neurológica ou sinais de uso.
    assert c.lactante.valor == "nao_informado"
    assert c.doenca_neurologica.valor == "nao_informado"
    assert f.exame_fisico.sinais_uso_substancia.valor == "nao_informado"


def test_doenca_cronica_em_cid_e_remedio_comercial():
    f = ler_ficha_regras(FICHA_DOENCAS)
    c, m = f.condicoes, f.medicamentos
    assert c.dislipidemia.valor == "sim"
    assert "DISTURBIOS DO METABOLISMO DE LIPOPROTEINAS" in c.dislipidemia.trecho
    assert c.hipertensao.valor == "sim" and c.diabetes.valor == "sim"
    assert c.diabetes_insulinodependente.valor == "nao"  # CID E11, "não-insulino-dependente"
    assert c.cardiopatia.valor == "nao"  # declarou as crônicas e não está entre elas
    assert m.anti_hipertensivo.valor == "sim" and "BENICAR" in m.anti_hipertensivo.trecho
    assert m.antidiabetico_oral.valor == "sim"
    assert m.sedativo_benzodiazepinico.valor == "sim" and m.psicotropico.valor == "nao"
    assert m.insulina.valor == "nao" and m.opioide.valor == "nao"
    assert f.exame_fisico.romberg_positivo.valor == "sim"
    # AVC do pai é histórico familiar, não doença neurológica do trabalhador.
    assert c.doenca_neurologica.valor == "nao_informado"
    assert f.historico_familiar.hipertensao.valor == "sim"
    an = f.anamnese
    assert an.cirurgia_previa.valor == "sim"
    assert an.cirurgia_ha_menos_de_4_meses.valor == "sim" and "HÁ 2 MESES" in an.cirurgia_ha_menos_de_4_meses.trecho
    assert (an.tabagismo.valor, an.etilismo.valor, an.atividade_fisica.valor) == ("sim", "eventual", "sedentario")
    _confere_trechos(FICHA_DOENCAS, f)


def test_insulina_na_lista_e_afirmacoes_explicitas():
    texto = (
        "Anamnese: Uso de medicamento(s): INSULINA NPH E TRAMADOL. Doença(s) crônica(s): DIABETES MELLITUS\n"
        "Observações da Ficha Médica: Paciente lactante. Refere acrofobia. Paciente com visão monocular.\n"
        "Exame Físico\nHálito etílico.\nSinais Vitais\n"
    )
    f = ler_ficha_regras(texto)
    c = f.condicoes
    assert c.diabetes_insulinodependente.valor == "sim"
    assert f.medicamentos.insulina.valor == "sim" and f.medicamentos.opioide.valor == "sim"
    assert c.lactante.valor == "sim" and c.fobia_altura_ou_confinamento.valor == "sim"
    assert c.visao_monocular.valor == "sim"
    assert f.exame_fisico.sinais_uso_substancia.valor == "sim"
    _confere_trechos(texto, f)


def test_historia_gestacional_do_formulario_nao_e_gestacao():
    texto = FICHA_NEGACOES.replace(
        "Observações da Ficha Médica:", "História Gestacional:\nData da última menstruação: 01/01/2000\nObservações da Ficha Médica:"
    )
    assert ler_ficha_regras(texto).condicoes.gestacao.valor == "nao_informado"
    texto2 = texto.replace("Nega acrofobia", "Gestante de 20 semanas. Nega acrofobia")
    g = ler_ficha_regras(texto2).condicoes.gestacao
    assert g.valor == "sim" and "Gestante de 20 semanas" in g.trecho


def test_nao_informado_quando_a_ficha_nao_traz():
    f = ler_ficha_regras("Laudo de audiometria tonal.\nResultado dentro da normalidade.\n")
    assert f.anamnese.doenca_cronica.valor == "nao_informado"
    assert f.condicoes.hipertensao.valor == "nao_informado"
    assert f.medicamentos.anti_hipertensivo.valor == "nao_informado"
    assert f.exame_fisico.romberg_positivo.valor == "nao_informado"
    assert f.sinais_vitais.peso_kg is None
    _confere_trechos("", f)
    # Ficha que não fala de medicamento: medicamentos ficam nao_informado, não "nao".
    texto = "Anamnese: Paciente sem queixas atuais. Nega doenças crônicas.\nExame Físico\n"
    f2 = ler_ficha_regras(texto)
    assert f2.anamnese.usa_medicamento.valor == "nao_informado"
    assert f2.medicamentos.insulina.valor == "nao_informado"
    assert f2.anamnese.cirurgia_ha_menos_de_4_meses.valor == "nao_informado"


def test_cirurgia_com_ano_absoluto_fica_nao_informado():
    texto = "Anamnese: Cirurgia(s) prévia(s): APENDICECTOMIA EM 2019\nExame Físico\n"
    assert ler_ficha_regras(texto).anamnese.cirurgia_ha_menos_de_4_meses.valor == "nao_informado"
    texto = "Anamnese: Cirurgia(s) prévia(s): APENDICECTOMIA HÁ 3 ANOS\nExame Físico\n"
    assert ler_ficha_regras(texto).anamnese.cirurgia_ha_menos_de_4_meses.valor == "nao"
