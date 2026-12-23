"""Conclusão dos laudos que não são de laboratório na coluna "Normalidade" da Checagem (`resultado_laudos`).

Os textos imitam o markdown do OCR dos laudos reais; nomes e valores são fictícios.

    PYTHONPATH=back-end pytest back-end/tests/test_resultado_laudos.py -q --noconftest
"""
import os

import pytest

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


def _linhas(textos, pagina=2):
    from app.services.layout_ocr import LinhaPosicionada
    return [LinhaPosicionada(texto=t, pagina=pagina, caixa=(500, 300 * i, 4000, 120), linha_markdown=i)
            for i, t in enumerate(textos)]


def _no(linha):
    from app.services import layout_ocr
    return [{"pagina": linha.pagina, "caixas": [layout_ocr.caixa_json(linha.caixa)]}]


def test_conclusao_normal_leva_a_frase_da_conclusao():
    linhas = _linhas(["ELETROCARDIOGRAMA", "FC: 70 bpm (Normal: 50 a 100 bpm)", "Eixo QRS normal.", "Conclusão:",
                      "Traçado dentro dos limites da normalidade."])
    loc, trecho = rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set())
    assert trecho == "Traçado dentro dos limites da normalidade."
    assert loc == _no(linhas[4])[0]


def test_conclusao_alterada_longe_do_rotulo_leva_a_linha_sem_trecho():
    linhas = _linhas(["RAIO X DE TÓRAX", "Ausência de", "nódulos ou outras alterações focais."])
    loc, trecho = rl._conclusao_no_pdf("alterado", _no(linhas[0]), linhas, set())
    assert trecho is None and loc == _no(linhas[2])[0]


def test_conclusao_sem_frase_leva_ao_inicio_do_laudo_e_so_na_lista_nao_leva():
    linhas = _linhas(["ESPIROMETRIA", "CVF 4,10 L", "VEF1 3,20 L"])
    assert rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set()) == (_no(linhas[0])[0], None)
    assert rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, {2}) == (None, None)


def test_conclusao_normal_vira_o_valor_clicavel():
    linhas = _linhas(["ELETROCARDIOGRAMA", "Conclusão:", "Traçado dentro dos limites da normalidade."])
    f = {"ecg__conclusao": "normal"}
    p = rl._parametros("ecg", f, {}, _no(linhas[0]), linhas, set())[0]
    assert (p["valor_texto"], p["localizacao"]) == ("Traçado dentro dos limites da normalidade.", _no(linhas[2])[0])


def test_folha_oit_ignora_aviso_e_para_no_laudo_seguinte():
    """Folha OIT da Telecardio (18/12/2026): sem frase no tórax, o aviso "Importante" da espirometria seguinte e o
    "Eixo lombar normal" do laudo de coluna viravam a conclusão."""
    linhas = _linhas(["FOLHA DE LEITURA RADIOLOGICA", "Radiografia normal:", "X", "Sim",
                      "Observações:", "A \"impressão diagnóstica\" é de probabilidade",
                      "Laudo de Coluna lombo sacra", "Eixo lombar normal.",
                      "Laudo de Espirometria", "ESPIROMETRIA DENTRO DOS PADRÕES DA NORMALIDADE.",
                      "Importante: a análise do médico assistente é soberana e uma espirometria alterado ou normal",
                      "não exclue diagnósticos"])
    loc, trecho = rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set(), inicios=[8], exame="rx_torax")
    assert trecho == "Radiografia normal: Sim"
    assert loc["caixas"][0] == _no(linhas[1])[0]["caixas"][0]


@pytest.mark.parametrize("respostas,esperado", [
    (["## (X) SIM () NÃO"], "Avaliação normal: Sim"),
    (["( ) SIM ( X) NÃO"], "Avaliação normal: Não"),
    (["Comentário:", "(X) SIM (finalizar a leitura) ( ) NÃO (passe p/ a seção 2)"], "Avaliação normal: Sim"),
    (["x", "SIM (finalizar a leitura)", "NÃO (passe para a seção 2)"], "Avaliação normal: Sim"),
    (["( )SIM (complete 2B e 2C) (X)NÃO (passe para a seção 3)"], "Avaliação normal: Não"),
    (["Comentário:", "[X] SIM (finalizar a leitura)", "[ ]"], "Avaliação normal: Sim"),
])
def test_pergunta_do_formulario_mostra_so_a_resposta_marcada(respostas, esperado):
    """Lote da staging (21/12/2026): a célula mostrava só a pergunta ("Avaliação normal:", "RADIOGRAFIA NORMAL:")."""
    linhas = _linhas(["ACUIDADE VISUAL", "OLHO DIREITO: 20/20", "CONCLUSÃO:", "Avaliação normal:", *respostas,
                      "Observações:"])
    loc, trecho = rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set(), exame="acuidade_visual")
    assert trecho == esperado
    assert len(loc["caixas"]) >= 2


@pytest.mark.parametrize("respostas", [
    ["Comentário:", "X"],                                       # marca sem a opção
    ["SIM (finalizar a leitura)", "X", "NÃO (passe para a seção 2)"],  # entre as duas: ambígua
    ["(X) SIM (X) NÃO"],
])
def test_pergunta_com_resposta_ambigua_fica_sem_texto(respostas):
    linhas = _linhas(["ACUIDADE VISUAL", "CONCLUSÃO:", "Avaliação normal:", *respostas, "Observações:"])
    loc, trecho = rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set(), exame="acuidade_visual")
    assert trecho is None and loc == _no(linhas[2])[0]


def test_pergunta_sem_resposta_legivel_nao_vira_texto_da_celula():
    """Folha OIT com o "Radiologia normal:" e a marca perdida pelo OCR: a pergunta sozinha não diz nada."""
    linhas = _linhas(["FOLHA DE LEITURA RADIOLOGICA", "RADIOLOGIA NORMAL:", "1 2 3 4", "Comentário:"])
    loc, trecho = rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set(), exame="rx_torax")
    assert trecho is None and loc == _no(linhas[1])[0]


def test_aviso_padrao_nao_e_conclusao_e_importante_encerra():
    linhas = _linhas(["Laudo de Espirometria", "CVF 4,10 L",
                      "Importante: a análise do médico assistente é soberana e uma espirometria alterado ou normal",
                      "Exame normal."])
    assert rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set(), exame="espirometria") == (
        _no(linhas[0])[0], None)


def test_sem_frase_na_primeira_ocorrencia_tenta_a_seguinte():
    """Cabeçalho repetido: a 1ª ocorrência do exame cai no laudo de coluna, a 2ª no de tórax."""
    linhas = _linhas(["FOLHA DE LEITURA RADIOLOGICA", "Data da leitura: 11/12/2026", "Laudo de Coluna lombo sacra",
                      "Eixo lombar normal.", "FOLHA DE LEITURA RADIOLOGICA", "Radiografia normal: X Sim"])
    loc, trecho = rl._conclusao_no_pdf("normal", _no(linhas[0]) + _no(linhas[4]), linhas, set(), exame="rx_torax")
    assert trecho == "Radiografia normal: X Sim"


def test_formulario_le_so_a_opcao_marcada():
    linhas = _linhas(["ACUIDADE VISUAL", "5 DIAGNÓSTICO", "RESULTADO:",
                      "(X) DENTRO DOS PADRÕES DA NORMALIDADE ( ) ALTERAÇÃO DA VISÃO"])
    loc, trecho = rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set(), exame="acuidade_visual")
    assert trecho == "(X) DENTRO DOS PADRÕES DA NORMALIDADE"


def test_nome_no_pe_do_laudo_busca_a_conclusao_acima():
    """Salud (18/12/2026): o exame é achado no "LOGOAUDIOMETRIA*", abaixo do diagnóstico; o clique caía no "Exame
    normal" da acuidade da página seguinte."""
    from app.services.layout_ocr import LinhaPosicionada
    linhas = _linhas(["Laudo de ECG", "Conclusão: ECG normal.", "Exame Audiométrico", "OUVIDO DIREITO"]
                     + ["Presença de resposta aérea não mascarada"] * 150
                     + ["LAUDO", "Diagnóstico audiológico: Limiares auditivos dentro do padrão de normalidade bilateral.",
                        "LOGOAUDIOMETRIA*", "Equipamento: AVS500"])
    linhas += [LinhaPosicionada(texto=t, pagina=3, caixa=(500, 300 * i, 4000, 120), linha_markdown=len(linhas) + i)
               for i, t in enumerate(["ACUIDADE VISUAL", "Conclusão: (X) Exame Normal"])]
    loc, trecho = rl._conclusao_no_pdf("normal", _no(linhas[-4]), linhas, set(), inicios=[0, len(linhas) - 2],
                                       exame="audiometria")
    assert trecho.startswith("Diagnóstico audiológico: Limiares auditivos")
    assert loc == _no(linhas[-5])[0]


def test_ocorrencia_seguinte_na_pagina_ganha_com_rotulo_de_conclusao():
    linhas = _linhas(["AUDIOMETRIA", "OTOSCOPIA", "Obstrução Parcial", "Obstrução Total",
                      "AUDIOGRAMA ORELHA DIREITA", "DIAGNÓSTICO AUDIOLÓGICO", "Rebaixamento Auditivo"])
    loc, _ = rl._conclusao_no_pdf("alterado", _no(linhas[0]) + _no(linhas[4]), linhas, set(), inicios=[0, 4],
                                  exame="audiometria")
    assert loc == _no(linhas[6])[0]


_HOLOS_PSICO = """AVALIAÇÃO PSICOLÓGICA
III.- Conclusão:
De acordo com a avaliação realizada, conclui-se que o candidato encontra-se, no momento apto
{}
03 de Dezembro de 2026"""


@pytest.mark.parametrize("linha, esperado", [
    ("(x) inapto () a exercer a função.", "favoravel"),
    ("( ) inapto (x) a exercer a função.", "desfavoravel"),
])
def test_psicologica_holos_caixa_depois_da_opcao(linha, esperado):
    """Holos (18/12/2026): "apto (x) inapto ( )" — a marca é do "apto"; lido como "(x) inapto", saía desfavorável."""
    from app.services.conduta.leitores import qual_psico
    assert qual_psico.ler(_HOLOS_PSICO.format(linha))["psicologica"] == esperado


def test_dentro_da_empresa_nao_e_frase_de_normal():
    linhas = _linhas(["AVALIAÇÃO PSICOLÓGICA", "Curso de capacitação dentro da empresa (NR 33) nos últimos anos",
                      "III.- Conclusão:", "encontra-se apto psicologicamente para a função"])
    loc, trecho = rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set(), exame="avaliacao_psicologica")
    assert trecho == "encontra-se apto psicologicamente para a função"


_REGUA = "\n".join(["( ) 20/20", "( ) 20/25", "(x) 20/30", "( ) 20/40", "( ) 20/50", "( ) 20/70", "( ) 20/100"])


def test_acuidade_parentese_repetido_nao_vira_valor_medido():
    """Holos (18/12/2026): "( ) ) 20/200" na régua do OD era lido como valor medido; 20/30 nos olhos saía alterado."""
    from app.services.conduta.leitores import qual_acuidade
    texto = ("ACUIDADE VISUAL\nVISÃO DE LONGE (Teste de Snellen)\nOD:\n" + _REGUA + "\n( ) ) 20/200\nOE:\n" + _REGUA
             + "\n( ) 20/200\nDentro dos padrões de normalidade: (x)\n")
    r = qual_acuidade.ler(texto)
    assert (r["acuidade_visual"], r["acuidade_pior_olho"]) == ("normal", 30)


def test_acuidade_marca_deformada_colada_continua_marca():
    """"())" colado é o "(X)" deformado pelo OCR, não parêntese repetido (formulário da BR MED, 7cb511f2)."""
    from app.services.conduta.leitores import qual_acuidade
    texto = ("ACUIDADE VISUAL\nOlho direito: 20/20\nOlho esquerdo: 20/20\nConclusão:\n())\nExame Normal\n"
             "Necessita de avaliação oftalmológica.\n")
    assert qual_acuidade.ler(texto)["acuidade_visual"] == "normal"


_ACUIDADE_PERGUNTAS = ("## TESTE DE ACUIDADE VISUAL\n## SEM CORREÇÃO\n## OLHO DIREITO: 20/20\n## OLHO ESQUERDO 20/20\n"
                       "## TESTE DE VISÃO CROMÁTICA\n## NORMAL (X)\n## ALTERADO ()\n## CONCLUSÃO:\nAvaliação normal:\n"
                       "{normal}\nNecessita de avaliação\nOftalmológica:\n{necessita}\n## OBSERVAÇÃO\n")


@pytest.mark.parametrize("normal,necessita,esperado", [
    ("(X ) SIM () NÃO", "() SIM ( X) NÃO", "normal"),
    ("() SIM (X ) NÃO", "() SIM ( X) NÃO", "alterado"),
    ("(X ) SIM () NÃO", "(X) SIM () NÃO", "alterado"),
])
def test_acuidade_pergunta_vale_pela_resposta_marcada(normal, necessita, esperado):
    """Vitalab (21/12/2026): "Necessita de avaliação oftalmológica: (X) NÃO" saía alterado pela pergunta, num laudo
    20/20 com "Avaliação normal: (X) SIM"."""
    from app.services.conduta.leitores import qual_acuidade
    texto = _ACUIDADE_PERGUNTAS.format(normal=normal, necessita=necessita)
    assert qual_acuidade.ler(texto)["acuidade_visual"] == esperado


def test_eeg_sem_titulo_so_na_conclusao():
    """Laudo de EEG com o cabeçalho em imagem (21/12/2026): o "EEG" só aparece na conclusão, a descrição vem acima."""
    from app.services.conduta.leitores import qual_eeg
    texto = ("<!-- pagina 18 -->\nCONVÊNIO: GRUPO BRMED\n"
             "O registro da atividade elétrica cerebral revela, nas áreas posteriores, um ritmo de base alfa dominante.\n"
             "As provas de hiperpneia, audio e fotoestímulo não modificam significativamente o traçado.\n"
             "CONCLUSÃO: EEG dentro dos limites normais.\nObs: O EEG normal, não significa ausência de patologia.\n")
    assert qual_eeg.ler(texto)["eeg"] == "normal"


def test_eeg_so_na_lista_do_aso_continua_sem_laudo():
    from app.services.conduta.leitores import qual_eeg
    assert qual_eeg.ler("Exames agendados\n## - ELETROENCEFALOGRAMA\n## ESPIROMETRIA\n")["eeg"] is None


_PARECER_NORMAL = """{titulo}
## CONFIDENCIAL
## II-DEMANDA:
Avaliação Psicossocial RETORNO AO TRABALHO, com finalidade de comprovar
## V. PARECER:
Após o processo e análise do evento, consideramos que o Sr. FULANO
DE TAL, no momento está NORMAL a exercer a função de
"""


@pytest.mark.parametrize("titulo, chave", [("Laudo Psicossocial", "psicossocial"), ("Laudo Psicológico", "psicologica")])
def test_parecer_normal_a_exercer_a_funcao(titulo, chave):
    """O modelo do laudo deixa o parecer em branco e o psicólogo escreve "NORMAL" (21/12/2026); "Laudo Psicossocial"
    não era título."""
    from app.services.conduta.leitores import qual_psico
    assert qual_psico.ler(_PARECER_NORMAL.format(titulo=titulo))[chave] == "favoravel"


def test_parecer_sem_o_nome_do_avaliado():
    assert rl._sem_sujeito("DE TAL, no momento está NORMAL a exercer a função de") == \
        "No momento está NORMAL a exercer a função de"
    assert rl._sem_sujeito("encontra-se apto psicologicamente") == "encontra-se apto psicologicamente"
    frase = "De acordo com a avaliação realizada, conclui-se que o candidato encontra-se, no momento apto"
    assert rl._sem_sujeito(frase) == frase


@pytest.mark.parametrize("frase, esperado", [
    ("Síntese: O Sr. Fulano Ficticio Gomes, se encontra APTO para a função", "Se encontra APTO para a função"),
    ("Síntese: O examinando, Sr. Fulano de Tal se encontra apto", "Se encontra apto"),
    ("Fulano do Nascimento de Tal está apto a realizar suas tarefas.", "Está apto a realizar suas tarefas."),
    ("Concluímos que Fulano de Tal está atualmente Apto", "Está atualmente Apto"),
    ("o avaliado Fulano de Tal encontra-se apto", "Encontra-se apto"),
    ("Conclui-se que o candidato encontra-se apto", "Conclui-se que o candidato encontra-se apto"),
    ("Apto para Função do Ponto de Vista Psicológico", "Apto para Função do Ponto de Vista Psicológico"),
    # Palavras do parecer antes do verbo não são nome: nada sai (revisão do PR #176).
    ("Conclusão Final Apto encontra-se em condições", "Conclusão Final Apto encontra-se em condições"),
    ("Parecer Psicológico Favorável está apto", "Parecer Psicológico Favorável está apto"),
])
def test_parecer_sem_o_nome_em_caixa_mista(frase, esperado):
    """~50 pareceres mostravam o nome do avaliado na célula (medição de 21/12/2026)."""
    assert rl._sem_sujeito(frase) == esperado


def test_audiometria_conclusao_depois_da_grade():
    """Cisviver (21/12/2026): a grade do audiograma solta centenas de números e a conclusão na página seguinte ficava
    fora da janela de 200 linhas do leitor e de 120 do clique."""
    from app.services.conduta.leitores import qual_audiometria
    grade = [str(n) for n in range(250)]
    texto = "\n".join(["## AUDIOMETRIA TONAL OCUPACIONAL", "Orelha Direita", "Limiar", *grade, "<!-- pagina 8 -->",
                       "Conclusão", "Perda auditiva sensorioneural bilateralmente"])
    assert qual_audiometria.ler(texto)["audiometria"] == "alterado"
    linhas = _linhas(["AUDIOMETRIA TONAL OCUPACIONAL", *grade, "Conclusão", "Perda auditiva sensorioneural bilateralmente"])
    loc, trecho = rl._conclusao_no_pdf("alterado", _no(linhas[0]), linhas, set(), exame="audiometria")
    assert trecho == "Perda auditiva sensorioneural bilateralmente"


# --- Lote de 21/12/2026: conclusões que a investigação de 15/11 a 15/12 achou sem leitura ---------------------------

_PSICO_PARAGRAFO = """## LAUDO PSICOLÓGICO
Nome: PACIENTE FICTICIO
Finalidade: Admissional
III - PROCEDIMENTOS
Entrevista e testes psicológicos.
IV - CONCLUSÃO
Com base nos resultados obtidos nos instrumentos aplicados, o
avaliado apresenta perfil psicológico adequado
ao cargo pretendido.
Psicóloga Fictícia CRP 05/00000
"""


def test_psicologica_conclusao_em_paragrafo():
    """A frase da conclusão quebrada em várias linhas (132 psicológicas e 33 psicossociais sem leitura)."""
    from app.services.conduta.leitores import qual_psico
    assert qual_psico.ler(_PSICO_PARAGRAFO)["psicologica"] == "favoravel"
    desfavoravel = _PSICO_PARAGRAFO.replace("apresenta perfil psicológico adequado\nao cargo pretendido.",
                                            "no momento, não está apto\npara o cargo pretendido.")
    assert qual_psico.ler(desfavoravel)["psicologica"] == "desfavoravel"


@pytest.mark.parametrize("linha", ["No momento, não está apto", "O avaliado não se encontra apto"])
def test_psicologica_nao_esta_apto_e_desfavoravel(linha):
    """O "APTO" de "não está apto" dava favorável no leitor por linha."""
    from app.services.conduta.leitores import qual_psico
    assert qual_psico.ler(f"## LAUDO PSICOLÓGICO\nIV - CONCLUSÃO\n{linha}\n")["psicologica"] == "desfavoravel"


@pytest.mark.parametrize("paragrafo", [
    "PARECER: [X] APTO [ ] INAPTO ASSINO O PRESENTE",
    "CONCLUSAO: ( ) APTO ( ) INAPTO",
    "CONCLUSAO O AVALIADO ESTA APTO E INAPTO",
])
def test_paragrafo_de_formulario_nao_decide(paragrafo):
    from app.services.conduta.leitores import qual_psico
    assert qual_psico._resultado_paragrafo(paragrafo) is None


def test_psicossocial_lida_no_laudo_de_psicologica():
    """O BRNET pede uma e a clínica anexa o laudo da outra (253 documentos de 15/11 a 15/12/2026)."""
    f = {"avaliacao_psicossocial__resultado": "ausente", "avaliacao_psicologica__resultado": "favoravel"}
    assert rl._situacao("avaliacao_psicossocial", f, {"avaliacao_psicossocial"})[0] == "normal"
    # Listada no ASO e sem laudo lido também.
    assert rl._situacao("avaliacao_psicossocial", {**f, "avaliacao_psicossocial__resultado": "sem_resultado"},
                        {"avaliacao_psicossocial"})[0] == "normal"
    # Pedidas as duas, cada uma fica com o próprio laudo.
    assert rl._situacao("avaliacao_psicossocial", f, {"avaliacao_psicossocial", "avaliacao_psicologica"})[0] \
        == "sem_resultado"
    # As duas sem leitura: nada a trocar.
    assert rl._situacao("avaliacao_psicossocial", {"avaliacao_psicossocial__resultado": "sem_resultado",
                                                   "avaliacao_psicologica__resultado": "sem_resultado"},
                        {"avaliacao_psicossocial"})[0] == "sem_resultado"
    itens = rl.avaliar(_PSICO_PARAGRAFO, ["AVALIAÇÃO PSICOSSOCIAL"])
    p = itens[0]["parametros"][0]
    assert (p["situacao"], p["detalhe"]) == ("normal", "Lido no laudo de avaliação psicológica")


EEG_SUPER_SEG = """## ELETROENCEFALOGRAMA
Paciente: PACIENTE FICTICIO
Médico solicitante: Dr. Fulano CRM 00000
Ritmo de base
Frequencia: 8-12 Hz
Atividade anterior na faixa beta
Há boa atenuação visual posterior
Conclusão
Eletroencefalograma dentro dos limites da normalidade.
Dra. Fictícia CRM 11111
"""

EEG_MEDIAR = """## ELETROENCEFALOGRAMA
Montagem
FP1 F3 F3 C3 C3 P3 P3 O1
12 15 18 22 9 11 7 8
14 16 19 21 10 12 6 9
Laudo normal
"""

EEG_PROTEMED = """## ELETROENCEFALOGRAMA
Dr. Fictício CRM 22222
1 - IDENTIFICAÇÃO
Exame realizado em vigília
4 - DESCRIÇÃO
Atividade de base organizada, ritmo alfa posterior simétrico.
5 - CONCLUSÃO
Apto
"""


@pytest.mark.parametrize("texto", [EEG_SUPER_SEG, EEG_MEDIAR, EEG_PROTEMED])
def test_eeg_formatos_sem_leitura(texto):
    """Super Seg (faixa beta, atenuação visual), Mediar (só a montagem) e Protemed (CRM do cabeçalho fechava a
    janela antes do corpo): 200 de 234 EEGs pedidos e sem resultado passam a ser lidos."""
    from app.services.conduta.leitores import qual_eeg
    assert qual_eeg.ler(texto)["eeg"] == "normal"


@pytest.mark.parametrize("frase, esperado", [
    ("Limiares auditivos dentro dos padrões de normalidade em A.O.", "normal"),
    ("Exame compatível com os padrões de normalidade", "normal"),
    ("Limiares auditivos normais bilateralmente", "normal"),
    ("Queda nas frequências de 6K e 8KHz na orelha esquerda", "alterado"),
    ("Perda isolada em 4 kHz à direita", "alterado"),
    ("Audiometria com aIteração em 4K", "alterado"),
])
def test_audiometria_frases_da_conclusao(frase, esperado):
    from app.services.conduta.leitores import qual_audiometria
    texto = "\n".join(["## AUDIOMETRIA TONAL OCUPACIONAL", "Meatoscopia: sem obstrução", "Conclusão", frase])
    assert qual_audiometria.ler(texto)["audiometria"] == esperado


@pytest.mark.parametrize("texto, apto", [
    ("## ATESTADO DE SAÚDE BUCAL\nDeclaro que o paciente foi examinado\nRECOMENDADO PARA 0 TRABALHO\n", "apto"),
    ("## EXAME CLÍNICO ODONTOLÓGICO\nO paciente encontra-se apto ao exercício da função\n", "apto"),
    ("## AVALIAÇÃO ODONTOLÓGICA\n(X) APTO ao exercício profissional\n) INAPTO ao exercício profissional\n", "apto"),
    ("## AVALIAÇÃO ODONTOLÓGICA\nNÃO RECOMENDADO PARA 0 TRABALHO\n", "inapto"),
])
def test_odonto_formatos_sem_leitura(texto, apto):
    from app.services.conduta.leitores import qual_odonto
    assert qual_odonto.ler(texto)["odonto"] == apto


@pytest.mark.parametrize("linha", ["Sem anormalidades", "XNORMAL"])
def test_acuidade_conclusao_sem_anormalidades(linha):
    from app.services.conduta.leitores import qual_acuidade
    texto = f"## ACUIDADE VISUAL\nOD 20/20 OE 20/20\nImpressão ao exame oftalmológico:\n{linha}\n"
    assert qual_acuidade.ler(texto)["acuidade_visual"] == "normal"


@pytest.mark.parametrize("trecho, esperado", [
    ("(X) EXAME NORMAL", "Exame Normal"),
    ("Conclusão: (X) Exame Normal", "Exame Normal"),
    ("( X )Exame normal.", "Exame Normal"),
    ("(x) Exame Normal", "Exame Normal"),
    ("Conclusão: (X ) Apto ao Trabalho", "Apto ao Trabalho"),
    # frase longa: fica como está escrita
    ("(X) Apto ao exercício profissional, sem risco iminente de dor.",
     "Apto ao exercício profissional, sem risco iminente de dor."),
    ("(X) DENTRO DOS PADRÕES DA NORMALIDADE", "Dentro dos Padrões da Normalidade"),
    ("X ) APTO", "Apto"),
    ("( X ) ALTERAÇÃO DA VISÃO OD", "Alteração da Visão OD"),
    ("[x] NORMAL EM A.O.", "Normal em A.O."),
    # sem marca: como está
    ("Exame dentro da normalidade", "Exame dentro da normalidade"),
    ("Radiografia normal: X Sim", "Radiografia normal: X Sim"),
    ("Radiografia normal: (X) SIM (finalizar a leitura)", "Radiografia normal: (X) SIM (finalizar a leitura)"),
])
def test_celula_sem_a_marca_do_formulario(trecho, esperado):
    """A célula mostrava "(X) EXAME NORMAL" na acuidade (21/12/2026)."""
    assert rl._texto_da_celula(trecho) == esperado


def test_acuidade_marcada_na_celula_sem_o_x():
    texto = "## ACUIDADE VISUAL\nOD 20/40 OE 20/40\nConclusão:\n(X) EXAME NORMAL ( ) ENCAMINHAR AO OFTALMOLOGISTA\n"
    linhas = _linhas(texto.replace("## ", "").strip().split("\n"))
    p = rl.avaliar(texto, ["ACUIDADE VISUAL"], ocorrencias={"ACUIDADE VISUAL": _no(linhas[0])},
                   layout={"versao": 1, "linhas": [[l.pagina, *l.caixa, []] for l in linhas]})[0]["parametros"][0]
    assert (p["situacao"], p["valor_texto"]) == ("normal", "Exame Normal")


@pytest.mark.parametrize("respostas,esperado", [
    (["SIM (complete 2B e 2C)", "X", "NÃO (passe para a seção 3)"], None),
    (["( )SIM (complete 2B e 2C) (X)NÃO (passe para a seção 3)"],
     "ALGUMA ANORMALIDADE DE PARÊNQUIMA CONSISTENTE COM PNEUMOCONIOSE: Não"),
])
def test_pergunta_da_oit_em_duas_linhas(respostas, esperado):
    """Lote da staging (21/12/2026): a célula do RX normal mostrava só "ALGUMA ANORMALIDADE DE PARÊNQUIMA"."""
    linhas = _linhas(["FOLHA DE LEITURA RADIOLOGICA", "2A", "ALGUMA ANORMALIDADE DE PARÊNQUIMA",
                      "CONSISTENTE COM PNEUMOCONIOSE:", *respostas, "2B", "PEQUENAS OPACIDADES:"])
    i = rl._conclusao_no_pdf("normal", _no(linhas[0]), linhas, set(), exame="rx_torax")[1]
    assert i == esperado


DOIS_LAUDOS_PSICO = """## Laudo Psicológico

Demanda: exame periódico
{psicologico}

## Laudo Psicológico de Avaliação Psicossocial

Demanda: exame periódico
{psicossocial}
"""


def test_psicologica_nao_recomendada_com_psicossocial_apto_no_mesmo_pdf():
    """O "Apto" do laudo psicossocial não vale pela psicológica que concluiu "Não recomendado" (22/12/2026)."""
    from app.services.conduta.leitores import qual_psico
    md = DOIS_LAUDOS_PSICO.format(
        psicologico="5. Conclusão: Não recomendado para atividades com exposição a riscos de acidentes",
        psicossocial="5. Conclusão: Apto")
    assert qual_psico.ler(md) == {"psicossocial": "favoravel", "psicologica": "desfavoravel"}
    parametro = rl.avaliar(md, ["AVALIAÇÃO PSICOLÓGICA"], ["AVALIAÇÃO PSICOLÓGICA"], ["AVALIAÇÃO PSICOLÓGICA"])[0]["parametros"][0]
    assert parametro["situacao"] == "alterado"


def test_psicologica_nao_recomendada_na_pagina_do_encaminhamento():
    """A página com "Encaminhamento" sai da entrada da conduta; a conclusão da avaliação não pode ir junto (22/12/2026)."""
    md = """<!-- pagina 1 -->
## LAUDO PSICOLÓGICO
1. Identificação
<!-- pagina 2 -->
4. Análise dos resultados da avaliação
Encaminhamento
Avaliação Psiquiátrica
5. Conclusão: Não recomendado para atividades com exposição a riscos de acidentes
<!-- pagina 3 -->
## LAUDO PSICOLÓGICO DE AVALIAÇÃO PSICOSSOCIAL
5. Conclusão: Apto
"""
    parametro = rl.avaliar(md, ["AVALIAÇÃO PSICOLÓGICA"], ["AVALIAÇÃO PSICOLÓGICA"], ["AVALIAÇÃO PSICOLÓGICA"])[0]["parametros"][0]
    assert parametro["situacao"] == "alterado"


def test_troca_da_psicologica_nao_vale_com_o_proprio_laudo_em_conflito():
    f = {"avaliacao_psicossocial__resultado": "favoravel", "avaliacao_psicologica__resultado": "sem_resultado"}
    assert rl._situacao("avaliacao_psicologica", f, {"avaliacao_psicologica"})[0] == "normal"
    f[rl._PSICO_EM_CONFLITO] = {"avaliacao_psicologica"}
    assert rl._situacao("avaliacao_psicologica", f, {"avaliacao_psicologica"})[0] == "sem_resultado"


def _protegy(od: str, diagnostico: str) -> str:
    return f"""## ACUIDADE VISUAL

Exame realizado com lentes de correção: ( ) Sim (x) Não

## VISÃO DE LONGE

## OD:

{od}
( ) 20/50
( ) 20/70
( ) 20/100
( ) 20/200

OE: (x) 20/20 ( ) 20/25 ( ) 20/30 ( ) 20/40 ( ) 20/50 ( ) 20/70 ( ) 20/100 ( )
20/200

## VISÃO CROMÁTICA(ISHIRA)

Normal (x)
Alterado ( )

## DIAGNÓSTICO

{diagnostico}
"""


_DIAGNOSTICO_NORMAL = """Dentro dos padrões de normalidade: (x)
Alteração da visão para longe: ( )
Alteração da visão para perto: ( )
Alteração da visão cromática: ( )"""


@pytest.mark.parametrize("od, diagnostico, esperado, pior", [
    # A caixa partida em duas linhas soltava o 20/40 da opção em branco, e o laudo normal saía alterado.
    ("(x)\n20/20\n( ) 20/25\n(\n)\n20/30\n(\n)\n20/40", _DIAGNOSTICO_NORMAL, "normal", 20),
    # Protocolo BR MED: até 20/40 é normal; pior que isso, "dentro dos padrões" não basta.
    ("( )\n20/20\n( ) 20/25\n( ) 20/30\n(x) 20/40", _DIAGNOSTICO_NORMAL, "normal", 40),
    ("( )\n20/20\n( ) 20/25\n( ) 20/30\n(x) 20/50", _DIAGNOSTICO_NORMAL, "alterado", 50),
    ("(x) 20/20\n( ) 20/25\n( ) 20/30\n( ) 20/40",
     _DIAGNOSTICO_NORMAL.replace("(x)", "( )").replace("longe: ( )", "longe: (x)"), "alterado", 20),
])
def test_acuidade_formulario_com_diagnostico_abaixo_do_ishihara(od, diagnostico, esperado, pior):
    from app.services.conduta.leitores import qual_acuidade
    lido = qual_acuidade.ler(_protegy(od, diagnostico))
    assert (lido["acuidade_visual"], lido["acuidade_pior_olho"], lido["senso_cromatico"]) == (esperado, pior, "normal")


def test_audiometria_legenda_dos_autores_nao_e_perda():
    from app.services.conduta.leitores import qual_audiometria
    md = """EXAME AUDIOMÉTRICO
Laudo
OD: Limiares auditivos normais em orelha direita
OE: Limiares auditivos normais em orelha esquerda
Classificações: Tipos de perda auditiva (Silman e Silverman 1997), grau de perda auditiva média 500khz (Lloyd e Kaplan 1978)
"""
    assert qual_audiometria.ler(md)["audiometria"] == "normal"
    # A conclusão que cita os autores continua valendo.
    assert qual_audiometria.ler(md.replace("Limiares auditivos normais em orelha direita",
                                           "Perda auditiva neurossensorial leve"))["audiometria"] == "alterado"


def test_audiometria_conclusao_ao_lado_da_otoscopia():
    """A perda escrita ao lado de "Otoscopia / Conduto Normal ?" é a conclusão, não o achado da otoscopia (22/12/2026)."""
    from app.services.conduta.leitores import qual_audiometria
    lido = qual_audiometria.ler("""Avaliação Audiológica
Audiometria Tonal
Otoscopia /
Conduto Normal ?
OD: PERDA AUDITIVA NA FREQUENCIA DE 6 KHZ E DEMAIS FREQUENCIAS DENTRO DOS PADROES
DE NORMALIDADE
OE: LIMIARES AUDITIVOS DENTRO DOS PADROES DE NORMALIDADE
""")
    assert (lido["audiometria"], lido["audiometria_lado"]) == ("alterado", "od")


def test_anamnese_audiologica_vem_depois_do_laudo():
    import re

    from app.services import layout_ocr
    linhas = [layout_ocr.LinhaPosicionada("ANAMNESE AUDIOLÓGICA", 1, (0, 0, 100, 10), cabecalho=True),
              layout_ocr.LinhaPosicionada("Avaliação Audiológica", 2, (0, 0, 100, 10))]
    achadas = layout_ocr.localizar_termos(linhas, ["ANAMNESE AUDIOLOGICA", "AVALIACAO AUDIOLOGICA"], [], set(),
                                          [re.compile("AUDIOLOGI")])
    assert [o["pagina"] for o in achadas] == [2, 1]


def test_opcao_de_cor_com_caixa_vazia_nao_e_resultado():
    """"Normal" marcado e "Deficiência"/"Daltonismo" com a caixa vazia em linhas separadas (22/12/2026)."""
    from app.services.conduta.leitores import qual_acuidade
    md = """ACUIDADE VISUAL - MODELO BRMED - PERIÓDICO
Olho Direito: 20/20 ( ) 20/25 () 20/30 ( ) 20/40 ( ) Outro:
4) Percepção de Cores (Ishihara):
[ ] Não realizado
Normal
[
]
Deficiência na identificação de cores
[ ]
Daltonismo identificado
5) Conclusão:
Apto sem restrições [ ] Necessita de avaliação oftalmológica
"""
    assert qual_acuidade.ler(md)["senso_cromatico"] == "normal"
    # Todas as caixas vazias: a marca não foi lida.
    assert qual_acuidade.ler(md.replace("\nNormal\n", "\n[\n]\nNormal\n"))["senso_cromatico"] is None


def test_nao_recomendado_nunca_e_frase_de_normal():
    from types import SimpleNamespace
    linhas = [SimpleNamespace(texto=t, pagina=1) for t in (
        "LAUDO PSICOLÓGICO", "5. Conclusão: Não recomendado para atividades com exposição a riscos")]
    assert rl._buscar("normal", "avaliacao_psicologica", 0, linhas, []) == []
    assert [c[2] for c in rl._buscar("alterado", "avaliacao_psicologica", 0, linhas, [])] == [1]


def test_clique_da_audiometria_e_da_coluna_nao_caem_em_pergunta():
    from types import SimpleNamespace
    mk = lambda *ts: [SimpleNamespace(texto=t, pagina=1) for t in ts]
    assert rl._buscar("alterado", "audiometria", 0, mk("ANAMNESE", "Há quanto tempo vem sentindo perda auditiva:"), []) == []
    coluna = mk("RX DE COLUNA LOMBOSSACRA:", "Redução do espaço discal L4-L5.", "2A ALGUMA ANORMALIDADE DE PARÊNQUIMA")
    assert [c[2] for c in rl._buscar("alterado", "rx_coluna", 0, coluna, [])] == [1]


def test_perda_numa_orelha_com_a_outra_normal_na_mesma_linha():
    from app.services.conduta.leitores import qual_audiometria
    md = """AUDIOMETRIA TONAL
Audiometria revela Normoacusia em orelha esquerda, e, perda auditiva
condutiva em orelha direita de grau leve nas frequências 1.000 e 2.000 Hz.
"""
    lido = qual_audiometria.ler(md)
    assert (lido["audiometria"], lido["audiometria_lado"]) == ("alterado", "od")


def test_ritmo_sinusal_so_e_conclusao_do_ecg():
    from types import SimpleNamespace
    linhas = [SimpleNamespace(texto=t, pagina=1) for t in ("PARECER PSICOLÓGICO", "O ritmo sinusal;")]
    assert rl._buscar("normal", "avaliacao_psicossocial", 0, linhas, []) == []
    assert [c[2] for c in rl._buscar("normal", "ecg", 0, linhas, [])] == [1]


def test_audiometria_sem_titulo_na_pagina():
    from app.services.conduta.leitores import qual_audiometria as qa
    md = "Repouso auditivo: 14 horas\nMeatoscopia: NORMAL\n## LAUDO\n"
    assert qa.ler(md + "LIMIARES AUDITIVOS DENTRO DOS PADRÕES DE NORMALIDADE BILATERALMENTE (OMS,2014)")["audiometria"] == "normal"
    assert qa.ler(md + "OD: PERDA AUDITIVA MODERADA\nOE: PERDA AUDITIVA LEVE")["audiometria"] == "alterado"
    assert qa.ler("## Exame Audiológico\nRepouso auditivo 14 horas\nConclusão :\n"
                  "OD: Limiares auditivos dentro dos padrões de normalidade")["audiometria"] == "normal"


def test_audiometria_com_as_duas_opcoes_sem_marca_fica_sem_conclusao():
    from app.services.conduta.leitores import qual_audiometria as qa
    md = ("Repouso auditivo: 14 horas\nLimiares tonais dentro dos padrões de normalidade\n"
          "Limiares tonais alterados, sugerindo Perda Auditiva:\nNeurossensorial\nCondutiva\n")
    assert qa.ler("Repouso auditivo: 14 horas\nMeatoscopia\nOD\nSem Obstrução\nObstrução Total\nObstrução Parcial\n"
                  "Alterada\nOE\nSem Obstrução\nObstrução Total\nObstrução Parcial\nAlterada\n"
                  + md)["audiometria"] == "sem_conclusao"
    assert qa.ler(md)["audiometria"] == "sem_conclusao"


def test_normal_so_na_media_tritonal_com_entalhe_e_alterado():
    from app.services.conduta.leitores import qual_audiometria as qa
    md = ("Repouso auditivo: 14 horas\nLIMIARES AUDITIVOS DENTRO DOS PADRÕES DE NORMALIDADE PARA A MÉDIA TRITONAL "
          "BILATERALMENTE, COM CONFIGURAÇÃO{}\n{} (OMS,2014)\n")
    assert qa.ler(md.format(" EM", "ENTALHE À ESQUERDA."))["audiometria"] == "alterado"
    assert qa.ler(md.format("", "DESCENDENTE BILATERAL."))["audiometria"] == "alterado"


def test_audiometria_com_a_conclusao_em_folha_sem_titulo():
    # Cisviver (22/12/2026): a grade tem título e nenhuma conclusão; a conclusão vem noutra página, sem título.
    from types import SimpleNamespace
    from app.services.conduta.leitores import qual_audiometria as qa
    texto = ["<!-- pagina 7 -->", "AUDIOMETRIA TONAL OCUPACIONAL", "OD 1000 VA", "15", "<!-- pagina 11 -->",
             "HEMOGRAMA COMPLETO", "<!-- pagina 19 -->", "Conclusão",
             "OD: Limiares auditivos dentro dos padrões de normalidade", "OE: Perda auditiva em 6 e 8Khz",
             "<!-- pagina 20 -->", "O diagnóstico de diabetes requer dois testes alterados"]
    assert qa.ler("\n".join(texto))["audiometria"] == "alterado"
    assert qa.ler("\n".join(texto[:9] + texto[10:]))["audiometria"] == "normal"
    linhas, pagina = [], 0
    for t in texto:
        if t.startswith("<!--"):
            pagina = int(t.split()[2])
        else:
            linhas.append(SimpleNamespace(texto=t, pagina=pagina, caixa=(1000, 100 * len(linhas), 3000, 80)))
    grade = {"pagina": 7, "caixas": [rl.layout_ocr.caixa_json(linhas[0].caixa)]}
    local, _ = rl._conclusao_no_pdf("alterado", [grade], linhas, set(), (), "audiometria")
    assert local["pagina"] == 19 and local["caixas"] == [rl.layout_ocr.caixa_json(linhas[6].caixa)]


def test_acuidade_alterada_pelo_valor_leva_a_medida():
    texto = "## ACUIDADE VISUAL\nLonge\nOlho direito: 20/20\nOlho esquerdo: 20/70\n(X) EXAME NORMAL\n"
    linhas = _linhas(texto.replace("## ", "").strip().split("\n"))
    p = rl.avaliar(texto, ["ACUIDADE VISUAL"], ocorrencias={"ACUIDADE VISUAL": _no(linhas[0])},
                   layout={"versao": 1, "linhas": [[l.pagina, *l.caixa, []] for l in linhas]})[0]["parametros"][0]
    assert p["situacao"] == "alterado" and "Protocolo BR MED: normal até 20/40" in p["detalhe"]
    assert p["localizacao"]["caixas"] == [rl.layout_ocr.caixa_json(linhas[3].caixa)]


def test_acuidade_com_a_medida_em_outra_pagina():
    """A frase solta de outro laudo ("Distúrbio ventilatório") não leva o clique da acuidade (22/12/2026)."""
    linhas = [*_linhas(["AVALIAÇÃO OFTALMOLÓGICA", "Distúrbio ventilatório obstrutivo leve"]),
              *_linhas(["LONGE:", "( ) 20/200", "OD: ( 20/70)"], pagina=3)]
    loc, trecho = rl._conclusao_no_pdf("alterado", _no(linhas[0]), linhas, set(), exame="acuidade_visual")
    assert (loc["pagina"], loc["caixas"], trecho) == (3, [rl.layout_ocr.caixa_json(linhas[4].caixa)], None)


@pytest.mark.parametrize("laudo, esperado", [
    ("Longe\nOD: 20/40\nOE: 20/20", "normal"),
    ("Longe\nOD: 20/50\nOE: 20/20", "alterado"),
    ("Longe\nOD: 20/40\nOE: 20/20\n(x) Exame normal", "normal"),
    ("Longe\nOD: 20/50\nOE: 20/20\n(x) Exame normal", "alterado"),
    # Enxerga bem com os óculos: vale a medida com correção.
    ("Acuidade visual sem correção:\nLonge: OD: 20/200 e OE: 20/60\nAcuidade visual com correção:\nLonge: 20/25 AO\n"
     "(x) Exame normal", "normal"),
    ("(x) Com correção\nOD: 20/80\nOE: 20/20\n(x) Exame normal", "alterado"),
    ("Sem correção\nLonge: OD 20/200 OE 20/100\nAcuidade visual com correção:\nLonge: OD 20/40 OE 20/30\n(x) Exame normal",
     "normal"),
    ("Acuidade visual com melhor correção:\nOlho direito: pior que 20/400\nOlho esquerdo: 20/20\nDentro da normalidade",
     "alterado"),
    # 20/50 é a medida de perto; de longe os dois olhos têm 20/30.
    ("Longe\nOlho direito: 20/30\nOlho esquerdo: 20/30\nPerto\nOlho direito: 20/50\nOlho esquerdo: 20/50\n"
     "(x) Exame normal", "normal"),
    ("Longe\nOD: 20/57\nOE: 20/20\n(x) Exame normal", "normal"),  # não existe na tabela: leitura errada
])
def test_acuidade_corte_do_protocolo_brmed(laudo, esperado):
    from app.services.conduta.leitores import qual_acuidade
    assert qual_acuidade.ler("ACUIDADE VISUAL\n" + laudo)["acuidade_visual"] == esperado


# ── Bateria de 30 documentos (23/12/2026) ──

def test_audiometria_com_as_duas_opcoes_impressas_e_sem_marca():
    from app.services.conduta.leitores import qual_audiometria

    opcoes = "AUDIOMETRIA\nAUDIÔMETRO\nDIAGNÓSTICO AUDIOLÓGICO E EVOLUTIVO\n{}\n{}\nEstável\nDesencadeamento\nAgravamento\n"
    ler = lambda *linhas: qual_audiometria.ler(opcoes.format(*linhas))["audiometria"]
    assert ler("Dentro dos limites aceitáveis", "Rebaixamento Auditivo") == "sem_conclusao"
    assert ler("Dentro dos limites aceitáveis", "(X) Rebaixamento Auditivo") == "alterado"


def test_audiometria_manuscrita_com_alteracao_mal_lida():
    from app.services.conduta.leitores import qual_audiometria

    md = "AUDIOMETRIA OCUPACIONAL\nORELHA DIREITA\nLaudo: Limiares aucudegicar com alterocoo bilaterol\n00 com configuração entolhe OE\n"
    assert qual_audiometria.ler(md)["audiometria"] == "alterado"


def test_glicemia_do_cabecalho_do_aparelho_nao_fecha_o_ecg():
    from app.services.conduta.leitores import qual_ecg

    cabecalho = "LAUDO DE ELETROCARDIOGRAMA (ECG)\nNome: Fulano de Tal\nGlicemia\n{}\nIMC (kg/cm) 32\nRitmo sinusal\nImpressão: exame normal\n"
    assert qual_ecg.ler(cabecalho.format("(mg/dL) 0"))["ecg"] == "normal"
    # O laudo de glicemia de verdade continua encerrando.
    assert qual_ecg.ler("ELETROCARDIOGRAMA\nNome: Fulano\nGLICEMIA\nMaterial: soro\nExame normal\n")["ecg"] is None
