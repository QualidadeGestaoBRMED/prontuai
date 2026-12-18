"""Conclusão dos laudos que não são de laboratório na coluna "Normalidade" da Checagem (`resultado_laudos`).

Os textos imitam o markdown do OCR dos laudos reais; nomes e valores são fictícios.

    PYTHONPATH=back-end pytest back-end/tests/test_resultado_laudos.py -q --noconftest
"""
import os

os.environ.setdefault("CONDUTA_FICHA_LLM", "false")

from app.services import resultado_laudos as rl

AUDIOMETRIA_NORMAL = """## Procedimentos Realizados
AUDIOMETRIA TONAL-17/12/2026
PURE TONE AUDIOMETRY

Resultado de Exames
CLINICA FICTICIA LTDA
Audiometria Tonal Ocupacional
Funcionário: PACIENTE FICTICIO
Data do Exame: 17/12/2026
Aparelho: VIBRASOM AVS 500   Calibração: 23/06/2026
Meatoscopia(OD): Sem Obstrução
Limiares Tonais - Orelha Direita
kHz .25 .50 1 2 3 4 6 8
V.A. 25 15 5 10 0 0 0 0
LLOYD & KAPLAN Limiares auditivos dentro dos padrões de normalidade
Limiares Tonais - Orelha Esquerda
kHz .25 .50 1 2 3 4 6 8
V.A. 20 10 0 0 0 0 0 0
LLOYD & KAPLAN Limiares auditivos dentro dos padrões de normalidade
"""

ECG_ALTERADO = """## ELETROCARDIOGRAMA
Ritmo: sinusal
FC: 46 bpm
Conclusão: Bradicardia sinusal. Alteração difusa da repolarização ventricular.
"""


def _avaliar(md, exames):
    return rl.avaliar(md, exames, exames, exames, "2026-12-17")


def test_audiometria_normal_pela_conclusao_escrita():
    itens = _avaliar(AUDIOMETRIA_NORMAL, ["AUDIOMETRIA TONAL"])
    assert [i["exame"] for i in itens] == ["AUDIOMETRIA TONAL"]
    p = itens[0]["parametros"][0]
    assert p["chave"] == "laudo_audiometria"
    assert p["situacao"] == "normal"
    assert p["valor"] is None and p["valor_texto"] is None
    assert p["detalhe"] == rl.CONCLUSAO_ESCRITA


def test_ecg_alterado_traz_o_achado_e_a_frequencia():
    p = _avaliar(ECG_ALTERADO, ["ELETROCARDIOGRAMA"])[0]["parametros"][0]
    assert p["situacao"] == "alterado"
    assert "repolarização" in p["valor_texto"]
    assert "FC 46 bpm" in p["detalhe"]


def test_laudo_que_nao_esta_no_pdf():
    p = _avaliar("## GLICOSE DE JEJUM\nResultado: 90 mg/dL", ["AUDIOMETRIA TONAL"])[0]["parametros"][0]
    assert p["situacao"] == "sem_resultado"
    assert p["detalhe"] == rl.LAUDO_NAO_ACHADO


def test_laboratorio_e_clinico_ficam_de_fora():
    # Laboratório sai em normalidade_exames (o Romberg também); o exame físico dá "normal" em quase todo documento.
    assert rl.exames_de_laudo("GLICEMIA DE JEJUM") == []
    assert rl.exames_de_laudo("ROMBERG") == []
    assert rl.exames_de_laudo("CLINICO OCUPACIONAL") == []
    assert rl.exames_de_laudo("AUDIOMETRIA TONAL") == ["audiometria"]
    assert rl.exames_de_laudo("RX DE TORAX PA OIT") == ["rx_torax"]


def test_mesmo_exame_em_dois_nomes_aparece_uma_vez():
    itens = _avaliar(AUDIOMETRIA_NORMAL, ["AUDIOMETRIA TONAL", "AUDIOMETRIA OCUPACIONAL"])
    assert [i["exame"] for i in itens] == ["AUDIOMETRIA TONAL"]


def test_sem_exame_de_laudo_nao_le_nada():
    assert _avaliar(AUDIOMETRIA_NORMAL, ["GLICEMIA DE JEJUM"]) == []
    assert _avaliar("", ["AUDIOMETRIA TONAL"]) == []


def test_audiometria_fora_dos_limites_aceitaveis_e_alterada():
    # "Limites aceitáveis" é a frase do normal na Portaria 19; com "fora dos" é perda (vistoria de 18/12/2026: 12
    # documentos lidos como normal, perdas de 35 a 60 dB em 4 a 8 kHz).
    from app.services.conduta import conduta_sugerida  # noqa: F401 — põe leitores/ no sys.path
    import qual_audiometria

    laudo = """## AUDIOMETRIA
Audiômetro calibrado
Orelha direita
OD: Limiares auditivos fora dos limites aceitáveis nas frequencias de 4000 a 8000Hz
OE: Limiares auditivos dentro dos limites aceitáveis
"""
    assert qual_audiometria.ler(laudo)["audiometria"] == "alterado"
    assert qual_audiometria.ler(laudo.replace("fora dos", "dentro dos"))["audiometria"] == "normal"


def test_audiometria_traz_os_limiares_de_cada_orelha():
    md = AUDIOMETRIA_NORMAL.replace("V.A. 20 10 0 0 0 0 0 0", "V.A. 20 10 0 0 0 40 55 45")
    parametros = _avaliar(md, ["AUDIOMETRIA TONAL"])[0]["parametros"]
    od, oe = (p for p in parametros if p["chave"].startswith("laudo_limiares_"))
    assert (od["nome"], od["situacao"], od["valor_texto"]) == ("Limiares orelha direita", "normal", "até 25 dB")
    assert oe["situacao"] == "alterado"
    assert oe["valor_texto"] == "4 kHz 40, 6 kHz 55, 8 kHz 45 dB"
    assert oe["detalhe"].startswith("Via aérea: 0,25 kHz 20, 0,5 kHz 10")
