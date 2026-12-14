"""
Erros achados na conferência manual dos 21 documentos do teste da conduta por empresa (staging, 09/12/2026), cada um
conferido no PDF. Os textos são os do laudo, sem nome nem CPF.
"""
from app.services.conduta import conduta_sugerida as cs
from app.services.conduta import restricao_examinador

import qual_audiometria  # noqa: E402 — leitores/ entra no sys.path pelo import de conduta_sugerida
import qual_ecg  # noqa: E402
import qual_espirometria  # noqa: E402
import qual_rx  # noqa: E402

RESPOSTA = {"versao_modelo": "teste-v1", "versao_features": cs.VERSAO_FEATURES,
            "resultados": [{"caso_id": "x", "prob_encaminhamento": 0.19, "zona": "liberar", "zona_modelo": "liberar",
                            "fatores": [], "especialidades": {}, "features_ausentes": 0}]}
BASE = {"conduta_sugerida": None, "motivo_sem_sugestao": None}  # o mesmo início de cs.sugerir


# --- 1. "Apto com restrições" do examinador nunca vira liberação -------------------------------------------------------

def test_restricao_escrita_pelo_examinador():
    md = ("Conduta\nConsiderando o histórico cirúrgico recente, a persistência de lombalgia aos\n"
          "movimentos e o relatório médico assistencial apresentado, paciente considerado\n"
          "APTO COM RESTRIÇÕES para retorno às atividades laborais.")
    assert restricao_examinador.trecho(md).startswith("APTO COM RESTRIÇÕES para retorno")


def test_opcao_desmarcada_do_aso_nao_e_restricao():
    for md in ("( ) APTO COM RESTRIÇÕES", "(X) APTO ( ) APTO COM RESTRIÇÕES ( ) INAPTO", "() APTO C/ RESTRIÇÃO",
               "(\n) APTO COM RESTRIÇÕES\nOBS:", "## INAPTO\nAPTO COM RESTRIÇÃO (DEFINA A RESTRIÇÃO):\n## 08. OBSERVAÇÕES"):
        assert restricao_examinador.trecho(md) is None, md


def test_opcao_marcada_e_observacao_solta_sao_restricao():
    assert restricao_examinador.trecho("(X) APTO C/ RESTRIÇÃO PARA ATIVIDADES QUE EXIJAM VISÃO BINOCULAR")
    assert restricao_examinador.trecho("6. OBSERVAÇÕES / OBSERVATIONS\nAPTO COM RESTRIÇÕES\nDRA. FULANA")


def test_restricao_tira_a_liberacao_da_sugestao():
    base = {**BASE, "restricao_examinador": "APTO COM RESTRIÇÕES para retorno às atividades laborais."}
    out = cs._conduta_da_resposta(RESPOSTA, [], base)
    assert out["conduta_sugerida"] is None
    assert out["motivo_sem_sugestao"] == "APTO_COM_RESTRICAO"
    assert out["zona"] == "revisao" and "restricao_examinador" in out["decisao_origem"]
    assert out["restricao_examinador"].startswith("APTO COM RESTRIÇÕES")


def test_restricao_tambem_tira_o_liberado_com_encaminhamento():
    resp = {**RESPOSTA, "resultados": [{**RESPOSTA["resultados"][0], "zona": "encaminhar", "zona_modelo": "encaminhar",
                                        "prob_encaminhamento": 0.9}]}
    out = cs._conduta_da_resposta(resp, [], {**BASE, "restricao_examinador": "APTO COM RESTRIÇÕES"})
    assert out["conduta_sugerida"] is None and out["motivo_sem_sugestao"] == "APTO_COM_RESTRICAO"


def test_sem_restricao_a_sugestao_e_a_de_sempre():
    assert cs._conduta_da_resposta(RESPOSTA, [], dict(BASE))["conduta_sugerida"]["situacao_aso"] == "LIBERADO"


# --- 2. RX: negação no rótulo da linha anterior ----------------------------------------------------------------------

def test_ausencia_no_rotulo_nega_a_listese():
    texto = ("ALINHAMENTO OSSEO: EM CONDICOES ADEQUADAS. OSTEOFITOSE MARGINAL ANTERIOR E LATERAL. "
             "AUSENCIA: DE IMAGENS SUGESTIVAS DE LISTESE OU ESPONDILOLISE. CONCLUSAO : ESPONDILOARTROSE LOMBAR.")
    achados = qual_rx._achados_afirmados(texto, "rx_coluna")
    assert "espondilolistese" not in achados and "osteofitos" in achados


def test_listese_afirmada_continua_lida():
    assert "espondilolistese" in qual_rx._achados_afirmados("ALINHAMENTO: ANTEROLISTESE GRAU I DE L5 SOBRE S1.",
                                                             "rx_coluna")


# --- 3. Audiometria e espirometria: a conclusão escrita vence a caixa sem marca -------------------------------------

def test_exame_de_equilibrio_depois_do_campo_audiometria_nao_decide():
    md = ("AUDIOMETRIA TONAL / OCUPACIONAL\nPARECER AUDIOLOGICO\nAMBOS OS OUVIDOS LIMIARES AUDITIVOS NORMAIS\n"
          "ALTERADO:\nFONOAUDIOLOGA\n\nANAMNESE:\nTONTURAS:\nZUMBIDOS:\nAUDIOMETRIA:\nCONFORME LAUDO\n"
          "## EQUILIBRIO ESTATICO\nPROVA DE ROMBERG SIMPLES:\nNEGATIVO\nRESULTADO:\n(0)\nDENTRO DA NORMALIDADE\n"
          "ALTERAÇÕES: ( LEVE ( ) MODERADO ( ) SEVERO\n")
    assert qual_audiometria.ler(md)["audiometria"] == "normal"


def test_espirometria_normal_com_legenda_de_disturbio():
    md = ("ESPIROMETRIA\nCVF 4,10 VEF1 3,40\nGRADAÇÃO : DISTÚRBIO VENTILATÓRIO PELO VEF1 (G1-G4)\n"
          "BRONCODILATADOR: BD COM 400 MCG DE SALBUTAMOL\n## CONCLUSÕES:\n## TESTE ESPIROMETRICO NORMAL\n")
    assert qual_espirometria.ler(md)["espirometria"] == "normal"


# --- 4. ECG: "limite" no singular --------------------------------------------------------------------------------------

def test_ecg_dentro_do_limite_da_normalidade():
    md = ("LAUDO DE ECG (ELETROCARDIOGRAMA)\nFINALIDADE DO EXAME: ADMISSIONAL\nDENTRO DO LIMITE DA NORMALIDADE.\n"
          "FC: 54 BPM\nDR. FULANO\nCRM 000000\n")
    assert qual_ecg.ler(md)["ecg"] == "normal"


# --- 5. Hemograma com o rótulo depois do valor e decimal partido pelo OCR -------------------------------------------

from app.services.conduta.leitores import normalidade_exames as ne  # noqa: E402


def test_hemograma_com_o_rotulo_depois_do_valor():
    md = ("## HEMOGRAMA COMPLETO\nValor de Referência\nResultados:\nHomens\nMulheres\n## ERITROGRAMA\n"
          "5.70 milhões/mm³\n4,50 a 5,50\n3,80 a 4,80\nHemácias:\n16.1\ng/dL\n13,0 a 17,0\n12,0 a 15,0\nHemoglobina:\n"
          "48.2 %\n40,0 a 50,0\n36,0 a 46,0\nHematócrito:\n83,0 a 101,0\n84.6 fl\n## VCM:\n27,0 a 32,0\n28,2 pg\n## HCM:\n"
          "## LEUCOGRAMA\n4.000 a 10.000\n5.902 /mm³\nLeucócitos:\n")
    v = ne.ler_valores(md)
    assert (v["eritrocitos"].valor, v["hemoglobina"].valor, v["hematocrito"].valor) == (5.7, 16.1, 48.2)
    assert (v["vcm"].valor, v["hcm"].valor, v["leucocitos"].valor) == (84.6, 28.2, 5902)


def test_hemograma_decimal_partido_pelo_ocr():
    md = ("## ERITROGRAMA\nValores de referência\nEritrócitos:\n4, 81 milhões /mm³\n4,50 a 6,20 milhões /mm³\n"
          "Hemoglobina:\n## 14, 81 /dL\n13,5 a 16,0 g/dL\nHematócrito:\n43,10%\n")
    v = ne.ler_valores(md)
    assert (v["eritrocitos"].valor, v["hemoglobina"].valor) == (4.81, 14.81)


def test_leucocitos_logo_depois_do_rotulo_sem_unidade_continua_lido():
    md = "010\n/mm3\n010\n/mm3\n## LEUCÓCITOS\n13.050\n100\n3.600 a 11.000\n"
    assert ne.ler_valores(md)["leucocitos"].valor == 13050


def test_faixa_sem_o_a_nao_vira_valor():
    md = "Leucograma\nValores de Referência\n:\n7.460 /mm³\n4.000 10.000 /mm³\nLeucócitos\nBlastos\n:\n0%\n"
    assert ne.ler_valores(md)["leucocitos"].valor == 7460


# --- 6. Pontos de atenção: exame de laudo alterado e regra ligada ao exame --------------------------------------------

def test_exame_de_laudo_alterado_vai_para_os_pontos_de_atencao():
    f = {"audiometria__conclusao": "alterado", "audiometria__tipo": "neurossensorial_outra", "audiometria__grau": "severa",
         "audiometria__lado": "bilateral", "ecg__conclusao": "normal", "ecg_achado_repolarizacao": "sim",
         "rx_coluna__conclusao": "normal", "espirometria__conclusao": "normal"}
    saida = {a["chave"]: a for a in cs.alteracoes_laudo(f, ["AUDIOMETRIA TONAL OCUPACIONAL", "ELETROCARDIOGRAMA"], [])}
    assert set(saida) == {"audiometria", "ecg"}
    assert saida["audiometria"]["texto"] == "perda neurossensorial, grau severo, bilateral"
    assert saida["audiometria"]["nomes"] == ["AUDIOMETRIA TONAL OCUPACIONAL"]
    assert saida["ecg"]["aviso"] == "o laudo conclui normal: conferir o laudo"


def test_regra_disparada_diz_quais_exames_le():
    partes = [{"regra_id": "empresa.modec.157", "origem": "empresa", "exame": "TRIGLICERÍDEOS", "motivo": "m",
               "acoes": ["reter_aso"], "campos": ["triglic__valor"]},
              {"regra_id": "empresa.modec.51", "origem": "empresa", "exame": "CLÍNICO OCUPACIONAL", "motivo": "m",
               "acoes": ["reter_aso"], "campos": ["ficha_pa_sistolica", "ficha_pa_diastolica"]}]
    chaves = [d["chaves"] for d in cs._regras_disparadas(partes, {"triglic__valor": 542})]
    assert chaves == [["triglic"], ["ficha_pa_sistolica", "ficha_pa_diastolica"]]


def test_regra_disparada_leva_as_orientacoes_para_a_observacao_do_medico():
    partes = [{"regra_id": "empresa.ikm.332", "origem": "empresa", "exame": "HIPERTENSÃO ARTERIAL", "motivo": "m",
               "acoes": ["encaminhar"], "campos": [], "orientacoes": ["Orientar ao cardiologista ou clínico."]},
              {"regra_id": "protocolo_brmed.pa", "origem": "protocolo_brmed", "exame": "Pressão arterial",
               "motivo": "m", "acoes": ["encaminhar"], "campos": []}]
    orientacoes = [d["orientacoes"] for d in cs._regras_disparadas(partes, None)]
    assert orientacoes == [["Orientar ao cardiologista ou clínico."], []]


# --- 7. Vistoria de 09/12: fila do médico, legenda da audiometria e resultados anteriores -----------------------------

from app.services.conduta import alteracao  # noqa: E402
from app.services.conduta import particularidades as part  # noqa: E402


def test_legenda_dos_criterios_nao_vira_perda_auditiva():
    md = ("RESULTADOS DE EXAMES -AUDIOMETRIA TONAL LIMIAR\n## RESULTADO:\nLiquare audition normais\n"
          "(TIPO PERDA AUDITIVA:SILMAN E SILVERMANN, 1997/GRAU PERDA AUDITIVA:LLOYD E KAPLAN,1978/CONFIGURAÇÃO DE CAHART,1945)\n"
          "Fonoaudióloga\n")
    assert qual_audiometria.ler(md)["audiometria"] == "normal"


def test_conclusao_que_cita_os_autores_continua_alterada():
    md = ("AUDIOMETRIA TONAL\n## PARECER AUDIOLÓGICO\nOD: Perda sensorioneural em 4k A 8k (Silman e Silverman, 1997) e "
          "configuração descendente\nOE: limiares auditivos dentro dos padrões de normalidade\n")
    assert qual_audiometria.ler(md)["audiometria"] == "alterado"


def test_resultado_anterior_datado_nao_e_o_valor_do_exame():
    md = ("## GAMA-GLUTAMIL TRANSFERASE GAMA GT\nMulheres\nHomens\n## 5-39 U/L\n## 7-58 U/L\nMaterial: Soro\n"
          "Resultados Anteriores\nResultado: 152 U/L Data: 19/12/2025 Hora: 07:07:29\n"
          "Resultado: 75 U/L Data: 04/02/2025 Hora: 15:47:57\n## RESULTADO:\n## 139 U/L\n## GLICOSE\nmg/dL\n"
          "Resultados Anteriores\nResultado: 101 mg/dL Data: 19/12/2025 Hora: 07:07:31\nCrianças e Adultos\n65 a 99\n"
          "Resultado: 93 mg/dL Data: 04/02/2025 Hora: 15:47:59\n## RESULTADO:\n95 mg/dL\n")
    v = ne.ler_valores(md, sexo_paciente="M")
    assert v["ggt"].valor == 139 and v["glicemia"].valor == 95


def test_resultados_anteriores_so_com_numeros_nao_tiram_o_atual():
    md = ("## HEMOGLOBINA GLICOSILADA -HBA1C\nMetodologia: HPLC\n**Resultado\n5,5 %\nResultados Anteriores:\n5,8%\n6,1%\n"
          "03/12/2025\n01/07/2025\nVALORES DE REFERÊNCIA: MENOR QUE 5,7%\n")
    assert ne.ler_valores(md)["hba1c"].valor == 5.5


def _regras_cmat() -> part.Regras:
    regra = part.RegraCondicao(
        id=365, empresa_id="cmat", ordem=1, exame="PRESSÃO ARTERIAL", alteracao="PA acima de 160x100",
        referencia="ACIMA DE 160X100 mmHg", observacao=None, reter_aso=True, encaminhar=None, comunicado=None,
        avaliar_individualmente=None, tipos_exame=(), atividades=(),
        condicao={"qualquer": [{"campo": "ficha_pa_sistolica", "op": ">", "valor": 160},
                               {"campo": "ficha_pa_diastolica", "op": ">", "valor": 100}]})
    empresa = part.EmpresaConduta(id="cmat", nome="Concremat", cnpj_raizes=("30744416",), nomes_documento=(),
                                  regras=(regra,), regras_manuais=())
    return part.Regras(limites=part.fluxos.limites_padrao(), desligados=(), empresas=(empresa,), versao="teste")


def test_regra_que_exige_reter_leva_o_documento_ao_medico(monkeypatch):
    """Vistoria de 09/12: PA 145x102 na CMAT retém o ASO, mas o documento não tinha laboratório nem laudo alterado e
    ficava fora da tela do médico."""
    linha = {"ficha_pa_sistolica": 145.0, "ficha_pa_diastolica": 102.0, "tipo_exame": "demissional"}
    monkeypatch.setattr(cs, "features_do_documento", lambda *a, **k: dict(linha))
    monkeypatch.setattr(part, "do_documento", lambda f, md, regras: {"particularidades": [
        {"origem": "empresa", "regra_id": "empresa.cmat.365", "exame": "PRESSÃO ARTERIAL",
         "motivo": "PA acima de 160x100 (ACIMA DE 160X100 mmHg)", "acoes": ["reter_aso"]},
        {"origem": "protocolo_brmed", "regra_id": "protocolo.pa", "exame": "Pressão arterial",
         "motivo": "PA 145x102 mmHg (< 180x110)", "acoes": ["encaminhar"]},
        {"origem": "empresa", "regra_id": "empresa.cmat.367", "exame": "PESO E IMC", "motivo": "Peso",
         "acoes": ["comunicado"]}]})
    saida = alteracao.alteracoes_das_regras("texto", None, [], [], _regras_cmat())
    assert saida == ["PRESSÃO ARTERIAL: regra da empresa (PA acima de 160x100 (ACIMA DE 160X100 mmHg))",
                     "Pressão arterial: protocolo BR MED (encaminhar)"]
    # O texto do protocolo não leva a PA lida; "comunicado" sozinho não leva o documento ao médico.
    assert not any("145" in s for s in saida)
    assert alteracao.alteracoes_das_regras("texto", None, [], [], None) == []


# --- 8. Trabalhador e ficha médica na tela do médico ------------------------------------------------------------------

def test_contexto_do_trabalhador_vem_das_features_em_texto():
    f = {"funcao": "OPERADOR DE SALA DE CONTROLE (CCR)", "tipo_exame": "periodico", "atividade_nr_35": "sim",
         "atividade_nr_33": "nao", "risco_ruido": "sim", "risco_altura": "nao", "ficha_pa_sistolica": 150.0,
         "ficha_pa_diastolica": 90.0, "ficha_peso": 112.0, "ficha_altura": 174.0, "ficha_doenca_hipertensao": "sim",
         "ficha_doenca_diabetes": "nao", "ficha_medicamento_anti_hipertensivo": "sim", "ficha_tabagismo": "ex",
         "ficha_afastamento_inss": "sim"}
    c = cs.contexto_do_trabalhador(f)
    assert c["funcao"] == "Operador de sala de controle (CCR)" and c["tipo_exame"] == "Periódico"
    assert c["atividades_criticas"] == ["NR-35 (altura)"] and c["riscos"] == ["ruído"]
    ficha = {x["campo"]: x["valor"] for x in c["ficha_medica"]}
    assert ficha["PA"] == "150x90 mmHg" and ficha["IMC"] == "37,0" and ficha["Tabagismo"] == "ex-fumante"
    assert ficha["Hipertensão"] == ficha["Usa anti-hipertensivo"] == ficha["Afastamento pelo INSS"] == "sim"
    assert "Diabetes" not in ficha  # o "não" fica de fora
    assert cs.contexto_do_trabalhador(None) is None
