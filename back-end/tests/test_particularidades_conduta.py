"""Particularidades da conduta (STC-1246, contrato v2 do ml-exams), sem banco.

**O que trava.**
- O motor do Protocolo BR MED (`protocolo_brmed_fluxos.py`) dá o mesmo desfecho, texto, especialidade, orientações e
  notas que o JavaScript do artifact "Conduta ASO por Empresa", numa amostra de 1.600 casos avaliados pelo próprio
  artifact (80 por achado). Mudou o artifact: gere o gabarito de novo, não ajuste o teste.
- A empresa do documento sai da raiz do CNPJ do ASO, de outro CNPJ do texto ou do nome numa linha com rótulo de
  empresa — nunca do nome solto no texto.
- Regra global: empresa cadastrada usa só as regras dela, nunca o protocolo; documento sem empresa usa o protocolo.
- Toda regra da carga 023 aponta para uma regra da 022 que existe, com o mesmo exame e alteração, e que retém,
  encaminha, avalia ou comunica (regra que não trava nada não ganha condição).

    PYTHONPATH=back-end pytest back-end/tests/test_particularidades_conduta.py -q --noconftest
"""
import json
from pathlib import Path

import pytest

from app.services.conduta import condicao_regra as cond
from app.services.conduta import particularidades as part
from app.services.conduta import protocolo_brmed_fluxos as fluxos
from app.services.conduta.empresa_documento import EmpresaConduta, identificar

RAIZ = Path(__file__).resolve().parents[1]
GABARITO = RAIZ / "tests" / "fixtures" / "protocolo_brmed" / "gabarito_artifact.json"


# ---------------------------------------------------------------------------
# Motor do protocolo = artifact
# ---------------------------------------------------------------------------

def test_motor_igual_ao_artifact():
    casos = json.loads(GABARITO.read_text(encoding="utf-8"))["casos"]
    p = fluxos.limites_padrao()
    diferencas = []
    for k in casos:
        r = fluxos.AVALIAR[k["flow"]](k["a"], fluxos.Contexto(k["tipo"], frozenset(k["ac"])), p)
        if (r.res, r.why, r.esp, r.extras, r.notas) != (k["res"], k["why"], k["esp"], k["extras"], k["notas"]):
            diferencas.append((k["flow"], k["tipo"], k["a"], k["res"], r.res))
    assert len(casos) == 1600
    assert not diferencas, diferencas[:5]


def test_limites_padrao_sao_os_da_carga_022():
    semente = json.loads((RAIZ / "migrations" / "022_protocolo_brmed.json").read_text(encoding="utf-8"))
    assert fluxos.limites_padrao() == {p["chave"]: float(p["padrao"]) for p in semente["parametros"]}


def test_fluxos_da_tela_sao_achados_do_motor():
    semente = json.loads((RAIZ / "migrations" / "022_protocolo_brmed.json").read_text(encoding="utf-8"))
    assert {f["id"] for f in semente["fluxos"]} <= set(fluxos.ACHADOS)


# ---------------------------------------------------------------------------
# Condição
# ---------------------------------------------------------------------------

PA = {"qualquer": [{"campo": "ficha_pa_sistolica", "op": ">=", "valor": 150},
                   {"campo": "ficha_pa_diastolica", "op": ">=", "valor": 100}]}


def test_condicao_numerica():
    assert cond.avaliar(PA, {"ficha_pa_sistolica": 152, "ficha_pa_diastolica": 80}) is True
    assert cond.avaliar(PA, {"ficha_pa_sistolica": 130, "ficha_pa_diastolica": 80}) is False
    # Sem a PA lida a regra não dispara: "não sei", não "sim".
    assert cond.avaliar(PA, {}) is None
    assert cond.avaliar(PA, {"ficha_pa_sistolica": 130}) is None
    assert cond.avaliar(PA, {"ficha_pa_sistolica": 160}) is True


def test_condicao_todas_e_texto():
    c = {"todas": [{"qualquer": [{"campo": "glicemia__valor", "op": ">=", "valor": 126},
                                 {"campo": "hba1c__valor", "op": ">=", "valor": 6.5}]},
                   {"campo": "ficha_doenca_diabetes", "op": "!=", "valor": "sim"}]}
    assert cond.avaliar(c, {"glicemia__valor": 130}) is True  # sem ficha: "!= sim" vale
    assert cond.avaliar(c, {"glicemia__valor": 130, "ficha_doenca_diabetes": "sim"}) is False
    assert cond.avaliar(c, {"glicemia__valor": 100, "hba1c__valor": 5.0}) is False
    assert cond.avaliar({"campo": "espirometria__grau", "op": "em", "valor": ["moderado", "grave"]},
                        {"espirometria__grau": "grave"}) is True


def test_campos_calculados():
    # IMC recalculado do peso e da altura (o escrito na ficha erra).
    assert cond.valor_do_campo("calc.imc", {"ficha_peso": 100, "ficha_altura": 160, "ficha_imc": 20}) == 39.06
    assert cond.valor_do_campo("calc.imc", {"ficha_imc": 41}) == 41
    # Plaquetas e leucócitos em mil/mm³ viram por mm³.
    assert cond.valor_do_campo("calc.plaquetas", {"plaquetas__valor": 95}) == 95000
    assert cond.valor_do_campo("calc.plaquetas", {"plaquetas__valor": 95000}) == 95000
    assert cond.valor_do_campo("calc.leucocitos", {"leucocitos__valor": 3.2}) == 3200
    # Acuidade: denominador de Snellen; um olho só vale para os dois.
    f = {"acuidade_visual__od": 40, "acuidade_visual__oe": 200}
    assert cond.valor_do_campo("calc.av_pior_olho", f) == 200
    assert cond.valor_do_campo("calc.av_melhor_olho", f) == 40
    assert cond.valor_do_campo("calc.av_melhor_olho", {"acuidade_pior_olho": 70}) == 70


@pytest.mark.parametrize("ruim", [
    {"campo": "x", "op": ">", "valor": "10"},
    {"campo": "x", "op": "==", "valor": 1},
    {"campo": "x", "op": "~", "valor": 1},
    {"todas": []},
    {"todas": [PA], "qualquer": [PA]},
    {"campo": "x", "op": ">"},
])
def test_condicao_invalida(ruim):
    with pytest.raises(cond.CondicaoInvalida):
        cond.validar(ruim)


# ---------------------------------------------------------------------------
# Empresa do documento
# ---------------------------------------------------------------------------

MODEC = EmpresaConduta(id="modec", nome="Modec", cnpj_raizes=("05217376",), nomes_documento=("MODEC",))
LIGHT = EmpresaConduta(id="light", nome="Light", cnpj_raizes=("60444437",), nomes_documento=("LIGHT SESA",))
OGMO = EmpresaConduta(id="ogmo", nome="OGMO-RJ", nomes_documento=("OGMO",))
EMPRESAS = (MODEC, LIGHT, OGMO)


def _cnpj(raiz: str, filial: str = "0001") -> str:
    """CNPJ válido (dígitos verificadores) com a raiz dada."""
    base = raiz + filial

    def dv(numeros: str) -> str:
        pesos = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2][-len(numeros):]
        resto = sum(int(n) * p for n, p in zip(numeros, pesos)) % 11
        return "0" if resto < 2 else str(11 - resto)

    base += dv(base)
    base += dv(base)
    return f"{base[:2]}.{base[2:5]}.{base[5:8]}/{base[8:12]}-{base[12:]}"


def test_empresa_pela_raiz_do_cnpj_do_aso():
    md = f"ATESTADO DE SAÚDE OCUPACIONAL\nEmpresa: X\nCNPJ: {_cnpj('05217376', '0002')}\n"
    ident = identificar(md, EMPRESAS)
    assert (ident.empresa.id, ident.fonte) == ("modec", "cnpj")


def test_empresa_por_outro_cnpj_do_texto():
    clinica = _cnpj("11222333")
    md = f"CLÍNICA PARCEIRA\nCNPJ: {clinica}\n...\nVoucher BR MED contratante {_cnpj('60444437')}\n"
    ident = identificar(md, EMPRESAS)
    assert (ident.empresa.id, ident.fonte) == ("light", "cnpj_texto")


def test_empresa_pelo_nome_so_com_rotulo():
    assert identificar("Razão Social: OGMO - Órgão Gestor\n", EMPRESAS).empresa.id == "ogmo"
    # Rótulo numa linha, nome na de baixo (tabela do cabeçalho).
    assert identificar("| Empresa |\n| MODEC SERVICOS DE PETROLEO |\n", EMPRESAS).empresa.id == "modec"
    assert identificar("## EMPRESA: MV 15 (MODEC)\n", EMPRESAS).empresa.id == "modec"
    assert identificar("EMPRESA / COMPANY: OB217 LIGHT SESA\n", EMPRESAS).empresa.id == "light"
    # Nome solto no texto não vale, nem rótulo no meio da frase (histórico ocupacional).
    assert identificar("Paciente trabalhou na MODEC e na OGMO.\n", EMPRESAS).empresa is None
    assert identificar("Encanador, na empresa OGMO.\n", EMPRESAS).empresa is None
    # "UNIDADE (GRUPO)" do BRNET: vale o grupo.
    assert identificar("EMPRESA: OGMO HUNTER (MARFOOD CATERING)\n", EMPRESAS).empresa is None
    # Palavra inteira: "OGMOS" não é OGMO.
    assert identificar("Empresa: OGMOS LTDA\n", EMPRESAS).empresa is None


def test_sem_empresa():
    assert identificar(f"Empresa: Outra\nCNPJ: {_cnpj('11222333')}\n", EMPRESAS).empresa is None
    assert identificar("", EMPRESAS).empresa is None


# ---------------------------------------------------------------------------
# Empresa ou protocolo
# ---------------------------------------------------------------------------

def _regra(ordem, condicao, **kw) -> part.RegraCondicao:
    base = dict(id=ordem, empresa_id="modec", ordem=ordem, exame="CLÍNICO OCUPACIONAL", alteracao="PA alterada",
                referencia="150X100 mmHg OU MAIS", observacao=None, reter_aso=True, encaminhar=True, comunicado=True,
                avaliar_individualmente=None, tipos_exame=(), atividades=(), condicao=condicao)
    return part.RegraCondicao(**{**base, **kw})


def _regras(*empresas) -> part.Regras:
    lim = fluxos.limites_padrao()
    return part.Regras(limites=lim, desligados=(), empresas=empresas, versao=part.versao(lim, (), empresas))


MD_MODEC = f"ASO\nCNPJ: {_cnpj('05217376')}\n"
F_PA = {"tipo_exame": "periodico", "ficha_pa_sistolica": 165.0, "ficha_pa_diastolica": 95.0,
        "atividade_nr_35": "sim", "glicemia__valor": 260.0}


def test_empresa_usa_so_as_regras_dela():
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (_regra(51, PA),)})
    out = part.do_documento(F_PA, MD_MODEC, _regras(modec))
    assert out["empresa_id"] == "modec" and out["empresa_fonte"] == "cnpj"
    assert [p["regra_id"] for p in out["particularidades"]] == ["empresa.modec.51"]
    p = out["particularidades"][0]
    assert p["origem"] == "empresa" and p["desfecho"] is None
    assert p["acoes"] == ["reter_aso", "encaminhar", "comunicado"]
    assert p["especialidades"] == ["cardiologia"]
    assert "ficha_pa_sistolica" in p["campos"]


def test_sem_empresa_usa_o_protocolo():
    out = part.do_documento(F_PA, "ASO sem empresa cadastrada\n", _regras(MODEC))
    assert out["empresa_id"] is None
    ids = [p["regra_id"] for p in out["particularidades"]]
    assert "protocolo_brmed.pa" in ids and "protocolo_brmed.gli" in ids
    assert all(p["origem"] == "protocolo_brmed" for p in out["particularidades"])


def test_empresa_cadastrada_nunca_usa_o_protocolo():
    # A Modec só tem a regra de PA aqui: a glicemia alta, que o protocolo pegaria, não vira particularidade.
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (_regra(51, PA),)})
    ids = [p["regra_id"] for p in part.do_documento(F_PA, MD_MODEC, _regras(modec))["particularidades"]]
    assert ids == ["empresa.modec.51"]
    # Nenhuma regra da empresa disparou: vai sem particularidades (o modelo decide), sem cair no protocolo.
    sem_regra = EmpresaConduta(**{**MODEC.__dict__, "regras": ()})
    assert part.do_documento(F_PA, MD_MODEC, _regras(sem_regra))["particularidades"] == []


def test_regra_respeita_tipo_de_exame_e_atividade():
    so_adm = _regra(1, PA, tipos_exame=("Admissional",))
    so_nr33 = _regra(2, PA, atividades=("nr_33",))
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (so_adm, so_nr33)})
    assert part.do_documento(F_PA, MD_MODEC, _regras(modec))["particularidades"] == []
    # Tipo de exame não lido: a regra vale, com a premissa registrada.
    out = part.do_documento({**F_PA, "tipo_exame": "nao_informado"}, MD_MODEC, _regras(modec))
    assert [p["regra_id"] for p in out["particularidades"]] == ["empresa.modec.1"]
    assert out["particularidades"][0]["premissas"] == ["contexto.tipo"]


def test_regra_sem_acao_nao_vai():
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (
        _regra(53, PA, reter_aso=None, encaminhar=None, comunicado=None),)})
    assert part.do_documento(F_PA, MD_MODEC, _regras(modec))["particularidades"] == []


def test_mais_grave_primeiro_e_no_maximo_30():
    regras = tuple(_regra(i, PA, reter_aso=None, encaminhar=None, comunicado=True) for i in range(40)) + (
        _regra(99, PA),)
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": regras})
    partes = part.do_documento(F_PA, MD_MODEC, _regras(modec))["particularidades"]
    assert len(partes) == part.MAXIMO
    assert partes[0]["regra_id"] == "empresa.modec.99"


def test_versao_muda_com_a_regra():
    a = EmpresaConduta(**{**MODEC.__dict__, "regras": (_regra(51, PA),)})
    b = EmpresaConduta(**{**MODEC.__dict__, "regras": (_regra(51, PA, comunicado=None),)})
    assert _regras(a).versao != _regras(b).versao
    assert _regras(a).versao.startswith("brmed-2026-01-08.")


# ---------------------------------------------------------------------------
# Carga 023
# ---------------------------------------------------------------------------

def test_carga_023_bate_com_a_022():
    carga = part.ler_carga()
    part.validar_carga(carga)
    semente = json.loads((RAIZ / "migrations" / "022_regras_conduta_empresa.json").read_text(encoding="utf-8"))
    regras = {(r["empresa_id"], r["ordem"]): r for r in semente["regras"]}
    empresas = {e["id"] for e in semente["empresas"]}
    assert set(carga["empresas"]) == empresas
    vistos = set()
    for item in carga["regras"]:
        chave = (item["empresa_id"], item["ordem"])
        assert chave not in vistos
        vistos.add(chave)
        r = regras[chave]
        assert (r["exame"], r["alteracao"]) == (item["exame"], item["alteracao"])
        assert any(r.get(k) for k in ("reter_aso", "encaminhar", "comunicado", "avaliar_individualmente")), chave
        for a in item.get("atividades") or []:
            assert f"atividade_{a}" in fluxos.ATIVIDADES.values(), (chave, a)


def test_raizes_nao_se_repetem_entre_empresas():
    carga = part.ler_carga()
    raizes = [r for e in carga["empresas"].values() for r in e["cnpj_raizes"]]
    assert len(raizes) == len(set(raizes))


# ---------------------------------------------------------------------------
# Contrato v6: campos sem filtros, calc.* convertido e campos_regulados
# ---------------------------------------------------------------------------

IMC = {"campo": "calc.imc", "op": ">=", "valor": 40}


def test_campos_da_particularidade_sem_filtros():
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (_regra(51, PA, atividades=("nr_35",)),)})
    p = part.do_documento(F_PA, MD_MODEC, _regras(modec))["particularidades"][0]
    # A PA diastólica (95) foi lida com valor e também vai; tipo de exame e atividade, nunca.
    assert p["campos"] == ["ficha_pa_sistolica", "ficha_pa_diastolica"]
    for q in part.do_documento(F_PA, "ASO sem empresa cadastrada\n", _regras(MODEC))["particularidades"]:
        assert not [c for c in q["campos"] if c == "tipo_exame" or c.startswith(("atividade_", "risco_"))], q


def test_campo_calculado_vai_como_features_de_origem():
    assert part.features_dos_campos(["calc.imc", "ficha_peso", "tipo_exame", "atividade_nr_35", "risco_quimico"]) == [
        "ficha_peso", "ficha_altura", "ficha_imc"]
    assert part.features_dos_campos(["calc.av_pior_olho", "calc.av_melhor_olho"]) == [
        "acuidade_visual__od", "acuidade_visual__oe"]
    assert part.features_dos_campos(["calc.plaquetas", "calc.leucocitos"]) == ["plaquetas__valor", "leucocitos__valor"]
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (_regra(60, IMC, alteracao="Obesidade"),)})
    f = {**F_PA, "ficha_peso": 130.0, "ficha_altura": 170.0}
    p = part.do_documento(f, MD_MODEC, _regras(modec))["particularidades"][0]
    assert p["campos"] == ["ficha_peso", "ficha_altura", "ficha_imc"]


def test_campos_regulados_disparando_ou_nao():
    # A regra de PA dispara; a de IMC não (peso e altura normais) e mesmo assim regula o IMC.
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (_regra(51, PA), _regra(60, IMC, alteracao="Obesidade"))})
    f = {**F_PA, "ficha_peso": 70.0, "ficha_altura": 175.0}
    out = part.do_documento(f, MD_MODEC, _regras(modec))
    assert [p["regra_id"] for p in out["particularidades"]] == ["empresa.modec.51"]
    assert out["campos_regulados"] == sorted(["ficha_pa_sistolica", "ficha_pa_diastolica",
                                              "ficha_peso", "ficha_altura", "ficha_imc"])


def test_campo_sem_valor_ou_regra_que_nao_se_aplica_nao_e_regulado():
    so_adm = _regra(1, IMC, tipos_exame=("Admissional",))
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (_regra(51, PA), so_adm)})
    # PA não lida: a regra não leu valor, a PA fica com o modelo. IMC: a regra é só de admissional.
    f = {"tipo_exame": "periodico", "ficha_peso": 130.0, "ficha_altura": 170.0}
    out = part.do_documento(f, MD_MODEC, _regras(modec))
    assert out["particularidades"] == [] and out["campos_regulados"] == []


def test_documento_do_protocolo_nao_tem_campos_regulados():
    out = part.do_documento(F_PA, "ASO sem empresa cadastrada\n", _regras(MODEC))
    assert out["fonte_regras"] == "protocolo_brmed" and out["campos_regulados"] is None


# ---------------------------------------------------------------------------
# Contrato v6: regras manuais
# ---------------------------------------------------------------------------

def _manual(rid, exame, alteracao, **kw) -> part.RegraCondicao:
    base = dict(exame=exame, alteracao=alteracao, referencia=None, reter_aso=None, encaminhar=None, comunicado=None,
                avaliar_individualmente=True)
    return _regra(rid, None, **{**base, **kw})


def test_campos_da_regra_manual_pelo_exame():
    audio = part.campos_da_regra_manual("AUDIOMETRIA TONAL", "Perda auditiva condutiva bilateral")
    assert audio and all(c.startswith("audiometria__") for c in audio)
    te = part.campos_da_regra_manual("TESTE ERGOMÉTRICO E ELETROCARDIOGRAMA", "Arritmia ventricular")
    assert {c.split("__")[0].split("_achado_")[0] for c in te} == {"teste_ergometrico", "ecg"}
    av = part.campos_da_regra_manual("ACUIDADE VISUAL COM SENSO CROMÁTICO", "Discromatopsia")
    assert "senso_cromatico__conclusao" in av and "acuidade_visual__od" in av


def test_painel_usa_o_analito_da_alteracao():
    assert part.campos_da_regra_manual("HEMOGRAMA COMPLETO E PLAQUETAS", "Plaquetopenia com sangramento") == [
        f for g in ("plaquetas", "vpm") for f in part._features_por_grupo()[g]]
    assert set(part.campos_da_regra_manual("HEMOGLOBINA GLICADA E GLICEMIA", "Hipoglicemia grave")) == set(
        part._features_por_grupo()["glicemia"])
    leuco = part.campos_da_regra_manual("ALTERAÇÕES HEMATOLÓGICAS", "Leucocitose entre 10.000 e 20.000")
    assert "leucocitos__valor" in leuco and "plaquetas__valor" not in leuco
    # Alteração que não aponta analito: o painel inteiro.
    todo = part.campos_da_regra_manual("HEMOGRAMA COMPLETO E PLAQUETAS", "Resultado incompatível com a clínica")
    assert "plaquetas__valor" in todo and "hemoglobina__valor" in todo


@pytest.mark.parametrize("exame", ["CARDIOLÓGICOS", "PULMONARES", "ALERTAS PARA ENCAMINHAMENTO IMEDIATO",
                                   "EXAME CLÍNICO / PRESSÃO ARTERIAL", "OBESIDADE", "HÉRNIAS", "USO DE MEDICAMENTOS",
                                   "ÁCIDO HIPÚRICO", "ANTI-HCV", "SUBSTÂNCIAS PSICOATIVAS"])
def test_categoria_ficha_e_indicador_biologico_vao_sem_campos(exame):
    assert part.campos_da_regra_manual(exame, "Qualquer alteração") == []


def test_campos_mapeados_sao_features_do_ml_exams():
    por_grupo = part._features_por_grupo()
    conhecidas = {f for fs in por_grupo.values() for f in fs}
    semente = json.loads((RAIZ / "migrations" / "022_regras_conduta_empresa.json").read_text(encoding="utf-8"))
    for r in semente["regras"]:
        assert set(part.campos_da_regra_manual(r["exame"], r["alteracao"])) <= conhecidas, r["exame"]


def test_regras_manuais_do_caso():
    psico = _manual(112, "AVALIAÇÃO PSICOLÓGICA", "Síndrome do pânico", observacao="Avaliar com o psiquiatra")
    so_adm = _manual(113, "AUDIOMETRIA TONAL", "Perda auditiva", tipos_exame=("Admissional",))
    sem_acao = _manual(114, "CARDIOLÓGICOS", "Flutter atrial", avaliar_individualmente=None)
    cardio = _manual(115, "CARDIOLÓGICOS", "Flutter atrial", encaminhar=True, avaliar_individualmente=None)
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (_regra(51, PA),),
                              "regras_manuais": (psico, so_adm, sem_acao, cardio)})
    out = part.do_documento(F_PA, MD_MODEC, _regras(modec))
    assert [m["regra_id"] for m in out["regras_manuais"]] == ["empresa.modec.112", "empresa.modec.115"]
    m = out["regras_manuais"][0]
    assert m == {"regra_id": "empresa.modec.112", "exame": "AVALIAÇÃO PSICOLÓGICA",
                 "campos": ["avaliacao_psicologica__resultado"], "acoes": ["avaliar_individualmente"],
                 "texto": "Síndrome do pânico. Avaliar com o psiquiatra"}
    assert out["regras_manuais"][1]["campos"] == [] and out["regras_manuais"][1]["acoes"] == ["encaminhar"]
    # Documento do protocolo não leva regra manual.
    assert part.do_documento(F_PA, "ASO sem empresa cadastrada\n", _regras(modec))["regras_manuais"] is None


def test_versao_muda_com_a_regra_manual():
    a = EmpresaConduta(**{**MODEC.__dict__, "regras_manuais": (_manual(112, "AVALIAÇÃO PSICOLÓGICA", "Pânico"),)})
    b = EmpresaConduta(**{**MODEC.__dict__, "regras_manuais": (
        _manual(112, "AVALIAÇÃO PSICOLÓGICA", "Pânico", observacao="Nova orientação"),)})
    assert _regras(a).versao != _regras(b).versao


# ---------------------------------------------------------------------------
# Referência do cliente ao lado da faixa do laudo (tela do médico)
# ---------------------------------------------------------------------------

TRIGLIC = {"campo": "triglic__valor", "op": ">", "valor": 350}


def test_referencia_do_cliente_pela_chave_do_analito_disparando_ou_nao():
    regra = _regra(157, TRIGLIC, exame="TRIGLICERÍDEOS", alteracao="Acima do valor de referência",
                   referencia="ACIMA DE 350 mg/dL")
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (regra,)})
    abaixo = part.referencias_cliente(modec, {"tipo_exame": "periodico", "triglic__valor": 210.0})
    assert abaixo == [{"regra_id": "empresa.modec.157", "exame": "TRIGLICERÍDEOS",
                       "alteracao": "Acima do valor de referência", "referencia": "ACIMA DE 350 mg/dL",
                       "acoes": ["reter_aso", "encaminhar", "comunicado"], "chaves": ["triglic"], "disparou": False}]
    acima = part.referencias_cliente(modec, {"tipo_exame": "periodico", "triglic__valor": 420.0})
    assert acima[0]["disparou"] is True


def test_referencia_do_cliente_respeita_tipo_de_exame_e_traz_a_manual():
    so_admissional = _regra(1, TRIGLIC, tipos_exame=("Admissional",))
    manual = _manual(2, "AUDIOMETRIA TONAL", "Perda auditiva")
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (so_admissional,), "regras_manuais": (manual,)})
    out = part.referencias_cliente(modec, {"tipo_exame": "periodico", "triglic__valor": 420.0})
    assert [r["regra_id"] for r in out] == ["empresa.modec.2"]
    assert out[0]["disparou"] is None and out[0]["chaves"] == ["audiometria"]


def test_referencias_do_documento_so_para_empresa_e_sem_ficha(monkeypatch):
    regra = _regra(157, TRIGLIC, exame="TRIGLICERÍDEOS", referencia="ACIMA DE 350 mg/dL")
    modec = EmpresaConduta(**{**MODEC.__dict__, "regras": (regra,)})
    from app.services.conduta import conduta_sugerida as cs

    def sem_ficha(*a, **kw):
        raise AssertionError("a referência do cliente não lê a ficha")

    monkeypatch.setattr(cs, "_ficha_plana", sem_ficha)
    out = cs.referencias_do_documento(MD_MODEC + "TRIGLICERÍDEOS: 210 mg/dL\n", None, regras=_regras(modec))
    assert out["empresa"] == MODEC.nome and [r["regra_id"] for r in out["regras"]] == ["empresa.modec.157"]
    assert cs.referencias_do_documento("ASO sem CNPJ de empresa cadastrada", None, regras=_regras(modec)) is None
    assert cs.referencias_do_documento(MD_MODEC, None, regras=None) is None
