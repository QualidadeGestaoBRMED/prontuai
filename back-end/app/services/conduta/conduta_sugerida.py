"""Conduta sugerida de um documento: features do texto do OCR → serviço de ML (ml-exams) → objeto Conduta da API.

- Features: os mesmos leitores da tabela de treino (pasta `leitores`, cópia de conduta_treino/features; versão em
  `leitores/montar_features.VERSAO`). Ficha pelas regras da produção (ficha_clinica.extrair_ficha, sem LLM) com as
  travas de coerência do treino (coerencia_ficha.py). Exames pedidos/realizados vêm do documento (exams_brnet/exams_ocr),
  como no casos_banco do treino.
- Modelo: serviço HTTP do ml-exams (ML_SERVICE_URL). Só as features saem daqui: nada de nome, CPF ou PDF.
- Zonas do modelo → situacao_aso: liberar → LIBERADO; encaminhar → LIBERADO_COM_ENCAMINHAMENTO; revisão → sem
  sugestão (CONFIANCA_BAIXA). O modelo atual não separa RETIDO de LIBERADO_COM_ENCAMINHAMENTO.
- Regras de uso da API (exame previsto ausente nunca libera; INAPTO nunca é sugerido) aplicadas no fim.
- Particularidades (contrato v2, STC-1246): o ProntuAI identifica a empresa do documento, aplica as regras dela ou o
  Protocolo BR MED (particularidades.py) e manda em `casos[].particularidades` só o que não libera, com a
  `particularidades_versao`. Se o ml-exams ainda não conhece o campo (resposta sem `particularidades_versao`), a
  regra de zona do contrato é aplicada aqui: reter/inapto → revisão; liberar com encaminhar/avaliar → revisão.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import os
import re
import time
import uuid
import sys
from datetime import date
from pathlib import Path
from typing import Any, Optional, Protocol

import httpx

_LEITORES = str(Path(__file__).with_name("leitores"))
if _LEITORES not in sys.path:
    sys.path.insert(0, _LEITORES)

import extrair_caso as _ec  # noqa: E402
import montar_features as _mf  # noqa: E402
import motivo_sem_resultado as _motivo  # noqa: E402
import paciente as _paciente  # noqa: E402
import qual_psico as _psico  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.services import ficha_clinica as _fc  # noqa: E402
from app.services.conduta import restricao_examinador as _restricao  # noqa: E402
from app.services.conduta import particularidades as _part  # noqa: E402

logger = logging.getLogger(__name__)

ML_SERVICE_URL = os.getenv("ML_SERVICE_URL", "").rstrip("/")
ML_SERVICE_TOKEN = os.getenv("ML_SERVICE_TOKEN", "")
ML_TIMEOUT = float(os.getenv("ML_TIMEOUT", "20"))
# Hoje faltam só as 6 psico_* (lidas na imagem no treino); acima disso, quebra de paridade.
# Ficha clínica com o 4o mini nas lacunas das regras (STC-1068): o caminho de produção. "false" volta a só regras.
CONDUTA_FICHA_LLM = os.getenv("CONDUTA_FICHA_LLM", "true").strip().lower() not in ("false", "0", "nao", "não", "no")
ML_MAX_FEATURES_AUSENTES = int(os.getenv("ML_MAX_FEATURES_AUSENTES", "10"))
ML_CONFIANCA_CALIBRADA = os.getenv("ML_CONFIANCA_CALIBRADA", "false").lower() == "true"
VERSAO_FEATURES = _mf.VERSAO

# Nome legível dos fatores (coluna da tabela → texto para o médico).
_NOMES = {
    "n_parametros_alterados": "Exames de laboratório alterados", "tipo_exame": "Tipo de exame", "funcao": "Função",
    "paciente_idade": "Idade", "risco_ausencia_declarada": "Ausência de risco declarada no ASO",
    "acuidade_pior_olho_faixa": "Acuidade visual (pior olho)",
    "ficha_imc": "IMC", "ficha_peso": "Peso (kg)", "ficha_altura": "Altura (cm)", "ficha_circ_abdominal": "Circunferência abdominal (cm)",
    "ficha_pa_sistolica": "PA sistólica", "ficha_pa_diastolica": "PA diastólica", "ficha_freq_cardiaca": "Frequência cardíaca",
    "ficha_tabagismo": "Tabagismo", "ficha_internacao": "Internação prévia", "ficha_queixa_atual": "Queixa atual",
    "ficha_medicamento_psicotropico": "Uso de psicotrópico", "ficha_acidente_trabalho": "Acidente de trabalho",
}
_ATIVIDADES = {"nr_35": "Trabalho em altura (NR-35)", "nr_33": "Espaço confinado (NR-33)", "nr_37": "Plataforma de petróleo (NR-37)",
               "nr_10": "Eletricidade (NR-10)", "nr_30": "Trabalho aquaviário (NR-30)", "nr_20": "Inflamáveis (NR-20)"}
_EXAMES = {
    "pa": "Pressão arterial", "imc": "IMC", "glicemia": "Glicemia", "hba1c": "Hemoglobina glicada", "colesterol": "Colesterol total",
    "ldl": "LDL", "hdl": "HDL", "triglic": "Triglicerídeos", "hemoglobina": "Hemoglobina", "leucocitos": "Leucócitos",
    "linfocitos": "Linfócitos", "plaquetas": "Plaquetas", "creatinina": "Creatinina", "urina": "Urina",
    "acuidade_visual": "Acuidade visual", "audiometria": "Audiometria", "espirometria": "Espirometria",
    "teste_ergometrico": "Teste ergométrico", "ecg": "Eletrocardiograma", "rx_coluna": "RX de coluna", "rx_torax": "RX de tórax",
    "senso_cromatico": "Senso cromático", "avaliacao_odontologica": "Avaliação odontológica", "eeg": "Eletroencefalograma",
}
_ATRIBUTOS = {"faixa": "", "status": "", "conclusao": "", "resultado": "", "fc_faixa": "frequência cardíaca",
              "oe_faixa": "olho esquerdo", "od_faixa": "olho direito", "padrao": "padrão", "urgencia": "urgência"}
_VALORES = {"sim": "sim", "nao": "não", "nao_informado": "não informado", "sem_alteracao": "sem alteração",
            "alterado": "alterado", "acima": "acima da referência", "abaixo": "abaixo da referência", "ex": "ex-fumante", "mudanca_risco": "mudança de risco", "periodico": "periódico", "retorno_ao_trabalho": "retorno ao trabalho",
            "retorno_trabalho": "retorno ao trabalho", "osteofitos": "osteófitos",
            # Achados de RX e ECG (colunas *_achado_*): o serviço manda só "sim", o nome vem daqui.
            "repolarizacao": "alteração da repolarização", "bloqueio_ramo_direito": "bloqueio de ramo direito",
            "bloqueio_ramo_esquerdo": "bloqueio de ramo esquerdo", "arritmia_outra": "outra arritmia",
            "alteracao_ossea": "alteração óssea", "bronquite_bronquiectasia": "bronquite ou bronquiectasia",
            "alteracao_curvatura": "alteração de curvatura", "anomalia_transicao": "anomalia de transição",
            "degenerativa": "alteração degenerativa", "schmorl_esclerose": "nódulo de Schmorl ou esclerose",
            # Acuidade visual em Snellen (faixas.py): 20/30–20/40, 20/50–20/100, pior que 20/100.
            "leve_20_30_40": "leve (20/30 a 20/40)", "moderada_20_50_100": "moderada (20/50 a 20/100)",
            "grave_20_100+": "grave (pior que 20/100)"}


def _texto_valor(valor: Any, col: str) -> str:
    if valor in (None, "", "nan"):
        return "não informado"
    try:
        n = float(valor)
        return f"{n:.1f}".replace(".", ",") if col == "ficha_imc" else f"{n:.0f}"
    except (TypeError, ValueError):
        pass
    v = str(valor)
    if v in _VALORES:
        return _VALORES[v]
    # Faixas que o serviço calcula (ml-exams faixas.py): "estagio2_160_179_100_109" → "estágio 2 (160–179 / 100–109)".
    v = re.sub(r"^estagio(\d)", r"estagio \1", v)
    m = re.match(r"^(.*?)_((?:\d[\d.]*k?_?)+[+-]?)$", v)
    nome, faixa = (m.group(1), m.group(2)) if m and m.group(1) else (v, "")
    nome = re.sub(r"([a-z])(\d)$", r"\1 \2", nome).replace("_", " ")
    for a, b in (("limitrofe", "limítrofe"), ("pre diabetes", "pré-diabetes"), ("estagio", "estágio"), ("muito alto", "muito alto")):
        nome = nome.replace(a, b)
    if not faixa:
        return nome
    faixa = faixa.replace("k", " mil")
    if faixa.endswith("+"):
        txt = "≥ " + faixa[:-1].replace("_", " / ≥ ")
    elif faixa.endswith("-"):
        txt = "< " + faixa[:-1]
    else:
        nums = faixa.split("_")
        pares = [f"{nums[i]}–{nums[i + 1]}" if i + 1 < len(nums) else nums[i] for i in range(0, len(nums), 2)]
        txt = " / ".join(pares)
    return f"{nome} ({txt})"


def _texto_fator(f: dict) -> str:
    col, valor = f["feature"], f.get("valor")
    pronto = f.get("valor_texto")
    if pronto not in (None, "") and "_achado_" not in col:
        # O serviço já traduz o valor (servico/textos.py do ml-exams): só falta o nome da feature.
        return f"{_nome_fator(col)}: {pronto}"
    if col in _NOMES:
        return f"{_NOMES[col]}: {_texto_valor(valor, col)}"
    if col.startswith("atividade_"):
        nome = _ATIVIDADES.get(col.removeprefix("atividade_"), col.removeprefix("atividade_").upper().replace("_", "-"))
        return f"{nome}: {_texto_valor(valor, col)}"
    if col.startswith("risco_"):
        return f"Risco {col.removeprefix('risco_').replace('_', ' ')}: {_texto_valor(valor, col)}"
    m = re.match(r"(.+?)_achado_(.+)", col)
    if m and m.group(1) in _EXAMES:
        achado = _VALORES.get(m.group(2), m.group(2).replace("_", " "))
        return f"{_EXAMES[m.group(1)]}: {achado}" if valor == "sim" else f"{_EXAMES[m.group(1)]}: sem {achado}"
    if "__" in col:
        exame, atributo = col.split("__", 1)
        nome = _EXAMES.get(exame, exame.replace("_", " ").capitalize())
        rot = _ATRIBUTOS.get(atributo, atributo.replace("_", " "))
        return f"{nome}{' (' + rot + ')' if rot else ''}: {_texto_valor(valor, col)}"
    return f"{col.replace('_', ' ').capitalize()}: {_texto_valor(valor, col)}"


def _nome_fator(col: str) -> str:
    if col in _NOMES:
        return _NOMES[col]
    if col.startswith("atividade_"):
        return _ATIVIDADES.get(col.removeprefix("atividade_"), col.removeprefix("atividade_").upper().replace("_", "-"))
    if col.startswith("risco_"):
        return f"Risco {col.removeprefix('risco_').replace('_', ' ')}"
    if "__" in col:
        exame, atributo = col.split("__", 1)
        nome = _EXAMES.get(exame, exame.replace("_", " ").capitalize())
        rot = _ATRIBUTOS.get(atributo, atributo.replace("_", " "))
        return f"{nome} ({rot})" if rot else nome
    return col.replace("_", " ").capitalize()


_LISTAS = {"rx_torax__achados": "rx_torax_achado_", "rx_coluna__achados": "rx_coluna_achado_",
           "ecg__achados": "ecg_achado_", "exame_fisico__achados": "exame_fisico_achado_"}


# O que decide as features além do documento: o código que as monta. Entra no hash da entrada, para um deploy que
# muda um leitor recalcular o que está guardado mesmo sem mudar a VERSAO.
_APP = Path(__file__).resolve().parents[2]
_FONTES_DO_EXTRATOR = sorted(Path(_LEITORES).glob("*.py")) + [
    Path(__file__).resolve(), _APP / "services" / "ficha_clinica.py", _APP / "services" / "ficha_clinica_regras.py",
    _APP / "models" / "ficha_clinica.py", _APP / "core" / "pii_redaction.py",
]
_HASH_EXTRATOR = hashlib.sha256(b"".join(p.read_bytes() for p in _FONTES_DO_EXTRATOR)).hexdigest()


def hash_entrada(markdown: str, data_documento: Optional[str], exames_ocr: Optional[list[str]] = None,
                 exames_brnet: Optional[list[str]] = None, regras_versao: Optional[str] = None,
                 correcoes: Optional[dict[str, Any]] = None) -> str:
    """Mesmo documento, mesmo extrator e mesma ficha = mesmas features: não remonta nem chama o 4o mini de novo.
    Os exames ausentes ficam de fora (aplicados a cada abertura); nome e CPF também (só reforçam a redação).
    A versão das regras (protocolo, empresas, condições) muda as particularidades, então entra no hash; sem regras,
    o hash é o de antes delas. O valor corrigido pelo revisor muda as features; sem correção, o hash é o de antes."""
    corpo = json.dumps({
        "versao_features": VERSAO_FEATURES, "extrator": _HASH_EXTRATOR, "markdown": markdown, "data": data_documento,
        "exames_ocr": list(exames_ocr or []), "exames_brnet": list(exames_brnet or []),
        "ficha_llm": [settings.MODELO_GPT, _fc.PROMPT_VERSAO] if CONDUTA_FICHA_LLM else None,
        **({"regras": regras_versao} if regras_versao else {}),
        **({"correcoes": correcoes} if correcoes else {}),
    }, sort_keys=True, default=str)
    return hashlib.sha256(corpo.encode("utf-8")).hexdigest()


def _ficha_plana(entrada: str, valores_conhecidos: tuple[str, ...] = (), usar_llm: Optional[bool] = None) -> dict[str, Any]:
    """Ficha da produção (regras + 4o mini nas lacunas, CONDUTA_FICHA_LLM) achatada nas chaves da tabela.
    `usar_llm=False`: só regras (a fila do médico decide sem 4o mini)."""
    llm = CONDUTA_FICHA_LLM if usar_llm is None else usar_llm
    try:
        return dict(_ficha_plana_cache(entrada, tuple(v for v in valores_conhecidos if v), llm))
    except _FichaComFalha as falha:
        return dict(falha.plano)


class _FichaComFalha(Exception):
    """A chamada ao 4o mini falhou: a ficha serve para agora, mas sai do `lru_cache` por exceção (que ele não guarda).
    Guardada, a nova tentativa da fila receberia a mesma ficha com falha sem chamar o 4o mini de novo (10/12/2026)."""

    def __init__(self, plano: dict[str, Any]):
        super().__init__("ficha com falha no 4o mini")
        self.plano = plano


@functools.lru_cache(maxsize=512)
def _ficha_plana_cache(entrada: str, valores_conhecidos: tuple[str, ...], usar_llm: bool) -> dict[str, Any]:
    # A abertura do documento remonta as features para achar a resposta guardada pelo hash: sem este cache, cada
    # abertura chamaria o 4o mini de novo (o cache em disco da ficha só existe com FICHA_CACHE_DIR).
    falhas: list[str] = []
    f = _fc.extrair_ficha(entrada, usar_llm=usar_llm, valores_conhecidos=valores_conhecidos, falhas=falhas)
    # Chamada ao 4o mini que falhou: o resultado serve para agora, mas não é guardado no banco nem neste cache.
    falhou = {"llm_falhou": True} if falhas else {}
    if f is None:
        if falhou:
            raise _FichaComFalha({"fonte": "sem_ficha", **falhou})
        return {"fonte": "sem_ficha"}
    f = f.model_dump()
    sv = f["sinais_vitais"]
    plano: dict[str, Any] = {
        "pa_sistolica": sv["pa_sistolica"], "pa_diastolica": sv["pa_diastolica"], "freq_cardiaca": sv["freq_cardiaca"],
        "peso": sv["peso_kg"], "altura": sv["altura_cm"], "imc": sv["imc"], "circ_abdominal": sv["circ_abdominal_cm"],
        "fonte": f["fonte"], "n_outros_achados": len(f["outros_achados_relevantes"]), **falhou,
    }
    for k, c in f["anamnese"].items():
        plano[k] = c["valor"]
    for k, c in f["condicoes"].items():
        plano[k if k == "doenca_neurologica" else f"doenca_{k}"] = c["valor"]
    for k, c in f["exame_fisico"].items():
        plano[f"exame_{k}"] = c["valor"]
    for k, c in f["historico_familiar"].items():
        plano[f"familiar_{k}"] = c["valor"]
    for k, c in f["medicamentos"].items():
        plano[f"medicamento_{k}"] = c["valor"]
    if falhou:
        raise _FichaComFalha(plano)
    return plano


def _travas_da_ficha(linha: dict[str, Any]) -> None:
    """As mesmas travas de coerencia_ficha.py aplicadas na tabela de treino (v23.15)."""
    fc = linha.get("ficha_freq_cardiaca")
    if fc is not None and fc > 130:
        linha["ficha_freq_cardiaca"] = None
    i = linha.get("ficha_imc")
    if i is not None and not 14 <= i <= 60:
        linha["ficha_imc"] = None
    p, a, i = linha.get("ficha_peso"), linha.get("ficha_altura"), linha.get("ficha_imc")
    if p and a and i and abs(p / (a / 100) ** 2 - i) > 1:
        linha["ficha_peso"] = linha["ficha_altura"] = linha["ficha_imc"] = None
    s, d = linha.get("ficha_pa_sistolica"), linha.get("ficha_pa_diastolica")
    if s and d and d >= s:
        linha["ficha_pa_sistolica"] = linha["ficha_pa_diastolica"] = None


def features_do_documento(markdown: str, data_documento: Optional[str], exames_ocr: Optional[list[str]] = None,
                          exames_brnet: Optional[list[str]] = None,
                          valores_conhecidos: tuple[str, ...] = (), usar_llm: Optional[bool] = None,
                          layout: Optional[dict] = None,
                          correcoes: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """A linha da tabela de features para um documento, a partir do texto do OCR e dos exames do documento.
    `layout`: o do OCR (documento_layout), para o leucograma em tabela sair pela posição. `correcoes`: os valores
    corrigidos pelo revisor na Checagem, no lugar dos lidos."""
    doc = {"document_id": "doc", "data": data_documento, "exams_ocr": list(exames_ocr or []),
           "exams_brnet": list(exames_brnet or []), "layout": layout, "correcoes": correcoes}
    caso, _ = _ec.extrair_caso(doc, markdown)
    entrada, _ = _ec.separar_rotulo(markdown)
    caso["ficha"] = (_ficha_plana(entrada, valores_conhecidos) if usar_llm is None
                     else _ficha_plana(entrada, valores_conhecidos, usar_llm))
    llm_falhou = caso["ficha"].pop("llm_falhou", False)
    linha = _mf.montar_features(caso)
    # A página com "Encaminhamento" sai inteira da entrada, e com ela ia a conclusão da psicológica: o "Não recomendado"
    # sumia e valia o "Apto" da psicossocial (22/12/2026). O resultado da avaliação não é conduta: lê o texto todo.
    for chave, resultado in _psico.ler(markdown).items():
        if resultado:
            linha[f"avaliacao_{chave}__resultado"] = resultado
    # Features 2026-12-01.19: laboratório feito sem valor lido diz por quê (nao_lido / nao_anexado).
    _motivo.aplicar(linha, entrada)
    # De onde veio a ficha (regras, regras+llm, llm, sem_ficha): fica na resposta, não vai ao modelo (_NUNCA_SAI).
    linha["ficha_fonte"] = caso["ficha"].get("fonte")
    linha["ficha_llm_falhou"] = llm_falhou
    _travas_da_ficha(linha)
    # Listas viram uma coluna sim/não por valor, como no gerar_parquet; o serviço de ML completa as ausentes com "nao".
    for col, prefixo in _LISTAS.items():
        for v in str(linha.get(col) or "").split("|"):
            if v:
                linha[prefixo + v] = "sim"
    linha["paciente_idade"] = _paciente.idade(markdown, data_documento)[0]
    linha["versao_features"] = VERSAO_FEATURES
    return linha


def referencias_do_documento(markdown: str, data_documento: Optional[str], exames_ocr: Optional[list[str]] = None,
                             exames_brnet: Optional[list[str]] = None,
                             regras: Optional["_part.Regras"] = None,
                             layout: Optional[dict] = None,
                             correcoes: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """{empresa, regras}: as regras da empresa do documento com a referência dela (particularidades.referencias_cliente);
    None no documento do Protocolo BR MED. À parte da sugestão porque a abertura com o cálculo guardado não remonta
    as features. Monta as do ASO e dos laudos sem a ficha: tipo de exame e atividades vêm do ASO, e assim nada vai
    ao 4o mini (~0,1 s)."""
    if regras is None or not (markdown or "").strip():
        return None
    ident = _part.identificar(markdown, regras.empresas)
    if ident.empresa is None:
        return None
    doc = {"document_id": "doc", "data": data_documento, "exams_ocr": list(exames_ocr or []),
           "exams_brnet": list(exames_brnet or []), "layout": layout, "correcoes": correcoes}
    caso, _ = _ec.extrair_caso(doc, markdown)
    caso["ficha"] = {}
    return {"empresa": ident.empresa.nome, "regras": _part.referencias_cliente(ident.empresa, _mf.montar_features(caso))}


_NUNCA_SAI = {"versao_features", "document_id", "data", "base_origem", "paciente_sexo", "paciente_sexo_fonte",
              "alertas_laboratorio", "ficha_fonte", "ficha_llm_falhou", "fonte"}


def _nunca_sai(coluna: str) -> bool:
    """Colunas que o contrato do ml-exams proíbe ou que o modelo não usa: nunca vão no POST /prever."""
    return coluna in _NUNCA_SAI or coluna.startswith("rotulo_") or coluna.endswith("_hash")


# O ngrok gratuito responde uma página de aviso a quem parece navegador; o header faz ele passar direto (contrato).
_HEADERS_TUNEL = {"ngrok-skip-browser-warning": "1"}


def _saude() -> str:
    """Estado do serviço para o log, chamado a cada falha (contrato: GET /saude)."""
    try:
        with httpx.Client(timeout=5) as cli:
            d = cli.get(f"{ML_SERVICE_URL}/saude", headers=_HEADERS_TUNEL).json()
        return f"ok={d.get('ok')} versao_modelo={d.get('versao_modelo')} versao_features={d.get('versao_features')}"
    except Exception as exc:  # noqa: BLE001
        return f"sem resposta ({type(exc).__name__})"


def corpo_prever(casos: list[dict], particularidades_versao: Optional[str] = None,
                 versao_features: Optional[str] = None) -> dict:
    """O corpo do POST /prever. Mesma função no envio e na tela "Ver o que foi enviado ao modelo"
    (`requisicao_guardada`), para a tela nunca mostrar outra coisa que não o que foi mandado."""
    return {"versao_features": versao_features or VERSAO_FEATURES, "casos": casos,
            **({"particularidades_versao": particularidades_versao} if particularidades_versao else {})}


def caso_prever(caso_id: Optional[str], features: dict, info: Optional[dict]) -> dict:
    """Um caso do POST /prever. Contrato v6: fonte_regras e particularidades vão sempre juntas, mesmo com a lista
    vazia; campos_regulados e regras_manuais só no documento de empresa. O serviço antigo (v13) ignora os campos que
    não conhece."""
    return {"caso_id": caso_id, "features": features,
            **({"fonte_regras": info["fonte_regras"], "particularidades": info["particularidades"]}
               if info else {}),
            **({k: info[k] for k in ("campos_regulados", "regras_manuais") if info.get(k) is not None}
               if info else {})}


def requisicao_guardada(chamada: Optional[dict]) -> Optional[dict]:
    """O corpo do POST /prever de uma chamada guardada em `conduta_sugestoes`, remontado pelos mesmos `caso_prever` e
    `corpo_prever` do envio. O caso_id é o que o ml-exams devolveu (ele ecoa o enviado); numa chamada que falhou não
    há resposta, e ele sai None. O token de acesso não entra: vai no header, não no corpo."""
    if not chamada or chamada.get("features") is None:
        return None
    resultado = ((chamada.get("resposta") or {}).get("resultados") or [{}])[0]
    info = None
    if chamada.get("particularidades_versao"):
        # Linha com particularidades = chamada do contrato v2 em diante. Só fonte_regras não é guardada: sai da
        # empresa identificada, pela mesma regra de `particularidades.do_documento`.
        info = {"fonte_regras": _part.fonte_regras(chamada.get("empresa_id")),
                "particularidades": chamada.get("particularidades") or [],
                "campos_regulados": chamada.get("campos_regulados"),
                "regras_manuais": chamada.get("regras_manuais")}
    return corpo_prever([caso_prever(resultado.get("caso_id"), chamada["features"], info)],
                        chamada.get("particularidades_versao"), chamada.get("versao_features"))


def _chamar_modelo(casos: list[dict], request_id: Optional[str] = None,
                   particularidades_versao: Optional[str] = None) -> dict:
    """POST /prever do contrato v2: {versao_features, particularidades_versao?, casos: [{caso_id, features,
    particularidades?}]}. Com as particularidades, quem aplica o protocolo e as regras da empresa é o ProntuAI (com
    os limites e fluxos da tela); o campo `protocolo` da v1 não vai mais (os dois juntos dão 422)."""
    if not ML_SERVICE_URL:
        raise RuntimeError("ML_SERVICE_URL não configurada")
    headers = dict(_HEADERS_TUNEL)
    if ML_SERVICE_TOKEN:
        headers["Authorization"] = f"Bearer {ML_SERVICE_TOKEN}"
    if request_id:
        headers["X-Request-Id"] = request_id
    with httpx.Client(timeout=ML_TIMEOUT) as cli:
        r = cli.post(f"{ML_SERVICE_URL}/prever", json=corpo_prever(casos, particularidades_versao), headers=headers)
        r.raise_for_status()
        return r.json()


_MOTIVOS = {"imc": "IMC", "pressao_arterial": "pressão arterial", "ecg": "ECG", "hba1c": "hemoglobina glicada",
            "funcao_hepatica": "função hepática", "acuidade_visual": "acuidade visual", "rx": "RX",
            "rx_torax": "RX de tórax", "rx_coluna": "RX de coluna", "eeg": "EEG", "funcao_renal": "função renal"}


def _texto_motivo(m: str) -> str:
    return _MOTIVOS.get(m, m.replace("_", " "))


def _explicacao(situacao: str, especialidades: dict[str, float], ausentes: list[str],
                motivos_por_especialidade: Optional[dict[str, list[str]]] = None,
                encaminha: Optional[bool] = None) -> Optional[str]:
    """Exame ausente e para onde encaminhar. `encaminha`: a sugestão leva encaminhamento (o modelo encaminha ou a
    regra que retém também encaminha); sem ele, só LIBERADO_COM_ENCAMINHAMENTO encaminha, como antes."""
    textos = []
    if ausentes:
        textos.append(f"Exame previsto não encontrado no documento ({', '.join(ausentes)}).")
    if encaminha is None:
        encaminha = situacao == "LIBERADO_COM_ENCAMINHAMENTO"
    if encaminha and especialidades:
        esp = sorted(especialidades.items(), key=lambda x: -x[1])
        partes = []
        for k, _v in esp:
            nome = _ESPECIALIDADES.get(k, k.replace("_", " "))
            motivos = (motivos_por_especialidade or {}).get(k) or []
            partes.append(f"{nome} ({', '.join(_texto_motivo(m) for m in motivos)})" if motivos else nome)
        textos.append("Encaminhar para " + "; ".join(partes) + ".")
    return " ".join(textos) or None


_ESPECIALIDADES = {"clinica_medica": "clínica médica", "otorrinolaringologia": "otorrinolaringologia",
                   "gastroenterologia": "gastroenterologia", "endocrinologia": "endocrinologia",
                   "cardiologia": "cardiologia", "oftalmologia": "oftalmologia", "odontologia": "odontologia",
                   "dermatologia": "dermatologia", "pneumologia": "pneumologia", "neurologia": "neurologia",
                   "ortopedia": "ortopedia", "urologia": "urologia", "hematologia": "hematologia",
                   "nutricao": "nutrição", "psiquiatria": "psiquiatria", "psicologia": "psicologia",
                   "fonoaudiologia": "fonoaudiologia", "ginecologia": "ginecologia", "hepatologia": "hepatologia"}


class Guardada(Protocol):
    """Trilha das chamadas ao ml-exams do documento (tabela conduta_sugestoes, só linhas novas) e o resultado de
    cada entrada já calculada (conduta_calculos)."""

    def ler(self, features_hash: str) -> Optional[dict]: ...
    def gravar(self, features_hash: str, features: dict, versao_modelo: Optional[str], resposta: Optional[dict],
               status_http: Optional[int], erro: Optional[str], duracao_ms: int, request_id: str) -> Optional[int]: ...
    def ler_calculo(self, entrada_hash: Optional[str]) -> Optional[dict]: ...
    def gravar_calculo(self, entrada_hash: str, sugestao_id: int, ficha_fonte: Optional[str]) -> None: ...


def hash_features(features: dict, particularidades: Optional[list] = None,
                  particularidades_versao: Optional[str] = None, fonte_regras: Optional[str] = None,
                  campos_regulados: Optional[list] = None, regras_manuais: Optional[list] = None) -> str:
    """Mesmas features (e mesma versão delas), mesma fonte de regras, mesmas particularidades, mesmos campos
    regulados e mesmas regras manuais = mesmo hash = não chama o ml-exams de novo. A fonte, os campos regulados e as
    regras manuais entram porque mudam a decisão do serviço mesmo com a lista de particularidades vazia (contrato
    v6). Sem particularidades (regras não lidas), o hash é o de antes delas."""
    extra = ({"particularidades": particularidades, "particularidades_versao": particularidades_versao,
              **({"fonte_regras": fonte_regras} if fonte_regras else {}),
              **({"campos_regulados": campos_regulados} if campos_regulados is not None else {}),
              **({"regras_manuais": regras_manuais} if regras_manuais is not None else {})}
             if particularidades_versao else {})
    corpo = json.dumps({"versao_features": VERSAO_FEATURES, "features": features, **extra},
                       sort_keys=True, default=str)
    return hashlib.sha256(corpo.encode("utf-8")).hexdigest()


def sugerir(markdown: str, data_documento: Optional[str], exames_ausentes: list[str],
            exames_ocr: Optional[list[str]] = None, exames_brnet: Optional[list[str]] = None,
            guardada: Optional[Guardada] = None, valores_conhecidos: tuple[str, ...] = (),
            regras: Optional["_part.Regras"] = None, layout: Optional[dict] = None,
            qualquer_guardado: bool = False, correcoes: Optional[dict[str, Any]] = None,
            so_guardado: bool = False) -> dict[str, Any]:
    """{conduta_sugerida, motivo_sem_sugestao, versao_modelo, confianca_calibrada, prob_encaminhamento, especialidades}.

    Com `guardada`, cada chamada ao ml-exams vira uma linha da trilha (resposta inteira ou falha, com tempo, código e
    request id), e a resposta bem-sucedida é reaproveitada. Com a mesma entrada (`hash_entrada`), abrir o documento
    de novo devolve o que está guardado sem remontar as features, sem 4o mini e sem POST /prever; com entrada nova e
    features iguais, só o POST /prever é poupado. Depois de uma falha (modelo ou 4o mini), a próxima abertura tenta
    de novo.

    `regras`: protocolo BR MED e regras das empresas lidos do banco (particularidades.carregar). Mudou alguma regra,
    muda a versão, muda o hash e o documento é recalculado na próxima abertura. Sem elas (banco fora), segue sem
    particularidades, como antes do contrato v2.

    `qualquer_guardado` (abertura da tela do médico): sem cálculo para esta entrada, vale o último guardado do
    documento, sem recalcular. A conduta é calculada uma vez (na aprovação, pela fila) e a abertura só lê: um deploy
    que mexe no leitor ou uma regra editada não refazem o que já foi calculado (decisão de 10/12/2026). Só o documento
    sem cálculo nenhum calcula na abertura.

    `so_guardado` (prévia da lista do médico): sem cálculo guardado, devolve `guardado` False sem calcular nada.

    `_features`: as features da sugestão, para as referências do cliente (`referencias_das_features`); quem responde
    à tela tira a chave antes.
    """
    base = {"conduta_sugerida": None, "motivo_sem_sugestao": None, "versao_modelo": None, "confianca_calibrada": False,
            "versao_features": VERSAO_FEATURES}
    if not (markdown or "").strip():
        return {**base, "motivo_sem_sugestao": "FALHA_NA_LEITURA"}
    # "Apto com restrições" escrito pelo examinador: lido do documento a cada abertura, nunca vai ao ml-exams.
    base["restricao_examinador"] = _restricao.trecho(markdown)
    entrada = hash_entrada(markdown, data_documento, exames_ocr, exames_brnet, regras.versao if regras else None,
                           correcoes)
    if guardada is not None:
        try:
            calculo = guardada.ler_calculo(entrada)
        except Exception as exc:  # noqa: BLE001 — sem a tabela, calcula como antes
            logger.warning(f"[CONDUTA] Falha ao ler o cálculo guardado: {type(exc).__name__}")
            calculo = None
        if calculo is None and qualquer_guardado:
            try:
                calculo = guardada.ler_calculo(None)
            except Exception as exc:  # noqa: BLE001 — sem o guardado, calcula agora
                logger.warning(f"[CONDUTA] Falha ao ler o cálculo guardado: {type(exc).__name__}")
        if so_guardado and not (calculo and isinstance(calculo.get("resposta"), dict)):
            return {**base, "guardado": False}
        if calculo and isinstance(calculo.get("resposta"), dict):
            if regras is not None and calculo.get("empresa_id"):
                calculo = {**calculo, "empresa_nome": next(
                    (e.nome for e in regras.empresas if e.id == calculo["empresa_id"]), None)}
            out = _saida_com_resposta(calculo["resposta"], exames_ausentes, base, calculo.get("criado_em"),
                                      calculo.get("id"), calculo.get("ficha_fonte"), calculo, calculo.get("features"))
            return {**out, "alteracoes_laudo": alteracoes_laudo(calculo.get("features"), exames_ocr, exames_brnet),
                    "contexto": contexto_do_trabalhador(calculo.get("features")),
                    "_features": calculo.get("features")}
    try:
        linha = features_do_documento(markdown, data_documento, exames_ocr, exames_brnet, valores_conhecidos,
                                      layout=layout, correcoes=correcoes)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[CONDUTA] Falha ao montar as features: {type(exc).__name__}")
        return {**base, "motivo_sem_sugestao": "FALHA_NA_LEITURA"}
    features = {k: v for k, v in linha.items() if not _nunca_sai(k)}
    info = _particularidades(features, markdown, regras)
    chave = hash_features(features, *((info["particularidades"], info["particularidades_versao"],
                                       info.get("fonte_regras"), info.get("campos_regulados"),
                                       info.get("regras_manuais")) if info else ()))
    anterior = None
    if guardada is not None:
        try:
            anterior = guardada.ler(chave)
        except Exception as exc:  # noqa: BLE001 — sem a tabela, segue chamando o modelo
            logger.warning(f"[CONDUTA] Falha ao ler a resposta guardada: {type(exc).__name__}")
    if anterior and isinstance(anterior.get("resposta"), dict):
        # Resposta vazia guardada (falha) não vale: chama o modelo de novo.
        resp, guardada_em, sugestao_id = anterior["resposta"], anterior.get("criado_em"), anterior.get("id")
        info = info or (anterior if anterior.get("particularidades_versao") else None)
    else:
        # caso_id: o id da chamada no ml-exams (aparece na tela para achar o caso no log do serviço).
        request_id, caso_id, inicio = uuid.uuid4().hex, uuid.uuid4().hex, time.monotonic()
        caso = caso_prever(caso_id, features, info)
        try:
            resp = _chamar_modelo([caso], request_id, info["particularidades_versao"] if info else None)
            status_http, erro = 200, None
        except Exception as exc:  # noqa: BLE001 — erro ou demora nunca bloqueiam: segue sem sugestão
            resp, erro = None, type(exc).__name__
            status_http = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            if status_http == 409:
                logger.error(f"[CONDUTA] versao_features {VERSAO_FEATURES} diferente da do modelo: treino e produção se "
                             f"descolaram ({_saude()})")
            else:
                logger.warning(f"[CONDUTA] Serviço de ML sem resposta válida: {status_http or erro} ({_saude()})")
        duracao_ms = int((time.monotonic() - inicio) * 1000)
        guardada_em = sugestao_id = None
        if guardada is not None:
            # Falha também fica na trilha; só a resposta bem-sucedida é reaproveitada na próxima abertura.
            # Sem particularidades, a chamada é a de antes (a Guardada dos testes antigos não conhece os campos).
            extra = {k: info.get(k) for k in ("particularidades", "particularidades_versao", "empresa_id",
                                              "empresa_fonte", "campos_regulados", "regras_manuais")} if info else {}
            try:
                sugestao_id = guardada.gravar(chave, features, (resp or {}).get("versao_modelo"), resp, status_http,
                                              erro, duracao_ms, request_id, **extra)
            except Exception as exc:  # noqa: BLE001 — não guardar só faz a próxima abertura chamar de novo
                logger.warning(f"[CONDUTA] Falha ao guardar a chamada ao modelo: {type(exc).__name__}")
        if resp is None:
            # Sem o modelo a regra continua valendo: o que retém ou dá inapto aparece como exigência, e o resumo das
            # regras (encaminhar, comunicar, regras manuais) sai igual.
            partes = (info or {}).get("particularidades") or []
            disparadas = _regras_disparadas(partes, features)
            acao = _acao_para_saida(acao_obrigatoria_local(partes)) if info else None
            if acao:
                acao["motivo"] = _motivo_nomeado(disparadas, acao["origem"]) or acao["motivo"]
            return {**base, "motivo_sem_sugestao": "CONFIANCA_BAIXA", "erro_modelo": erro, "sugestao_id": sugestao_id,
                    "caso_id": caso_id, "request_id": request_id, "acao_obrigatoria": acao,
                    "regras_disparadas": disparadas, "especialidades_sugeridas": _especialidades_sugeridas({}, partes),
                    "regras_manuais_do_caso": _regras_manuais_do_caso((info or {}).get("regras_manuais"), features),
                    "alteracoes_laudo": alteracoes_laudo(features, exames_ocr, exames_brnet),
                    "contexto": contexto_do_trabalhador(features),
                    **_info_para_saida(info), "_features": features}
    if guardada is not None and sugestao_id is not None and not linha.get("ficha_llm_falhou"):
        try:
            guardada.gravar_calculo(entrada, sugestao_id, linha.get("ficha_fonte"))
        except Exception as exc:  # noqa: BLE001 — não guardar só faz a próxima abertura recalcular
            logger.warning(f"[CONDUTA] Falha ao guardar o cálculo: {type(exc).__name__}")
    out = _saida_com_resposta(resp, exames_ausentes, base, guardada_em, sugestao_id, linha.get("ficha_fonte"), info,
                              features)
    # A ficha pelo 4o mini falhou: o cálculo não foi guardado, e a fila tenta de novo (fila_aprovacao).
    return {**out, "alteracoes_laudo": alteracoes_laudo(features, exames_ocr, exames_brnet),
            "contexto": contexto_do_trabalhador(features), "_features": features,
            "ficha_llm_falhou": bool(linha.get("ficha_llm_falhou"))}


def referencias_das_features(features: Optional[dict], empresa_id: Optional[str],
                             regras: Optional["_part.Regras"]) -> Optional[dict[str, Any]]:
    """{empresa, regras}: as regras da empresa da sugestão com a referência dela, das features que foram ao ml-exams
    (as guardadas com o cálculo). None no Protocolo BR MED. Substitui `referencias_do_documento` na abertura, que
    rodava o extrator inteiro de novo (~1 s no documento grande); de quebra, a regra que lê a ficha (PA, IMC) aparece
    disparada como na sugestão (10/12/2026)."""
    if regras is None or not empresa_id or not isinstance(features, dict):
        return None
    empresa = next((e for e in regras.empresas if e.id == empresa_id), None)
    if empresa is None:
        return None
    return {"empresa": empresa.nome, "regras": _part.referencias_cliente(empresa, features)}


# Trabalhador e ficha médica na tela do médico (09/12/2026): a extração já lia função, atividades críticas, riscos e a
# ficha, mas o bloco da tela mostrava "ainda não chegam ao ProntuAI". Vai já em texto; da ficha, os sinais vitais e só
# o que está marcado (os "não" não ajudam a decidir e poluem). Nada identifica o paciente: função é cargo.
_TIPO_EXAME = {"admissional": "Admissional", "periodico": "Periódico", "demissional": "Demissional",
               "retorno_trabalho": "Retorno ao trabalho", "retorno_ao_trabalho": "Retorno ao trabalho",
               "mudanca_risco": "Mudança de risco"}
_RISCOS = {"acidente": "acidente", "altura": "altura", "biologico": "biológico", "calor": "calor",
           "eletricidade": "eletricidade", "ergonomico": "ergonômico", "espaco_confinado": "espaço confinado",
           "frio": "frio", "quimico": "químico", "radiacao": "radiação", "ruido": "ruído", "vibracao": "vibração"}
_FICHA_TEXTO = {
    "ficha_tabagismo": ("Tabagismo", {"sim": "sim", "ex": "ex-fumante"}),
    "ficha_etilismo": ("Etilismo", {"sim": "sim", "eventual": "eventual"}),
    "ficha_atividade_fisica": ("Atividade física", {"sedentario": "sedentário", "ate_2x_semana": "até 2x por semana",
                                                   "3x_ou_mais_semana": "3x ou mais por semana"}),
}
_FICHA_SIM = {
    "ficha_afastamento_inss": "Afastamento pelo INSS", "ficha_acidente_trabalho": "Acidente de trabalho",
    "ficha_internacao": "Internação", "ficha_cirurgia_previa": "Cirurgia prévia",
    "ficha_cirurgia_ha_menos_de_4_meses": "Cirurgia há menos de 4 meses", "ficha_alergia": "Alergia",
    "ficha_queixa_atual": "Queixa atual", "ficha_usa_medicamento": "Usa medicamento", "ficha_uso_drogas": "Uso de drogas",
    "ficha_exame_romberg_positivo": "Romberg positivo", "ficha_exame_sinais_uso_substancia": "Sinais de uso de substância",
    "ficha_familiar_cancer": "Família: câncer", "ficha_familiar_cardiopatia": "Família: cardiopatia",
    "ficha_familiar_diabetes": "Família: diabetes", "ficha_familiar_hipertensao": "Família: hipertensão",
}


def _float(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return None if n != n else n  # NaN


def _num_br(v: Any, casas: int = 0) -> Optional[str]:
    n = _float(v)
    if not n:
        return None
    return f"{n:.{casas}f}".replace(".", ",") if casas else str(int(round(n)))


def contexto_do_trabalhador(features: Optional[dict]) -> Optional[dict]:
    """{funcao, tipo_exame, atividades_criticas, riscos, ficha_medica: [{campo, valor}]} para o bloco "Trabalhador e
    ficha médica"; None sem features."""
    if not features:
        return None
    from app.services.conduta.criterio_regra import ATIVIDADES, POR_ID

    f = features
    ficha: list[dict] = []
    s, d = _num_br(f.get("ficha_pa_sistolica")), _num_br(f.get("ficha_pa_diastolica"))
    if s and d:
        ficha.append({"campo": "PA", "valor": f"{s}x{d} mmHg"})
    for col, nome, un, casas in (("ficha_freq_cardiaca", "Pulso", "bpm", 0), ("ficha_peso", "Peso", "kg", 0),
                                 ("ficha_altura", "Altura", "cm", 0), ("ficha_circ_abdominal", "Circunferência abdominal", "cm", 0)):
        v = _num_br(f.get(col), casas)
        if v:
            ficha.append({"campo": nome, "valor": f"{v} {un}"})
    peso, alt = _float(f.get("ficha_peso")), _float(f.get("ficha_altura"))
    imc = round(peso / (alt / 100) ** 2, 1) if peso and alt else _float(f.get("ficha_imc"))
    if imc:
        ficha.append({"campo": "IMC", "valor": f"{imc:.1f}".replace(".", ",")})
    for col, (nome, valores) in _FICHA_TEXTO.items():
        if f.get(col) in valores:
            ficha.append({"campo": nome, "valor": valores[f[col]]})
    marcados = [POR_ID[k]["nome"].removeprefix("Ficha: ") for k in POR_ID
                if k.startswith(("ficha_doenca_", "ficha_medicamento_")) and f.get(k) == "sim"]
    marcados += [nome for col, nome in _FICHA_SIM.items() if f.get(col) == "sim"]
    ficha += [{"campo": m[:1].upper() + m[1:], "valor": "sim"} for m in dict.fromkeys(marcados)]
    funcao = f.get("funcao")
    return {
        # "OPERADOR DE SALA DE CONTROLE (CCR)" → "Operador de sala de controle (CCR)": a sigla entre parênteses fica.
        "funcao": re.sub(r"\((\w{1,6})\)", lambda m: f"({m.group(1).upper()})", funcao.strip().capitalize())
        if isinstance(funcao, str) and funcao.strip() else None,
        "tipo_exame": _TIPO_EXAME.get(str(f.get("tipo_exame") or "")),
        "atividades_criticas": [nome for k, nome in ATIVIDADES if f.get(f"atividade_{k}") == "sim"],
        "riscos": [nome for k, nome in _RISCOS.items() if f.get(f"risco_{k}") == "sim"],
        "ficha_medica": ficha,
    }


# Exames de laudo (sem valor de laboratório) que a tela do médico mostra nos Pontos de atenção quando alterados
# (09/12/2026): a tela só olhava laboratório e a audiometria com perda severa aparecia como "sem alteração". As
# colunas e os valores alterados são os da fila do médico (alteracao.QUALITATIVOS); o texto é o de `_leitura`.
_EXAMES_DE_LAUDO = {
    "audiometria": "Audiometria", "ecg": "Eletrocardiograma", "rx_torax": "RX de tórax", "rx_coluna": "RX de coluna",
    "espirometria": "Espirometria", "acuidade_visual": "Acuidade visual", "senso_cromatico": "Senso cromático",
    "eeg": "Eletroencefalograma", "teste_ergometrico": "Teste ergométrico", "urina": "Urina tipo 1",
    "exame_fisico": "Exame físico", "avaliacao_psicologica": "Avaliação psicológica",
    "avaliacao_psicossocial": "Avaliação psicossocial", "avaliacao_odontologica": "Avaliação odontológica",
}
_AUDIO_TIPO = {"pair": "PAIR", "neurossensorial_outra": "neurossensorial", "condutiva": "condutiva", "mista": "mista"}
_AUDIO_LADO = {"bilateral": "bilateral", "od": "orelha direita", "oe": "orelha esquerda"}
_AUDIO_GRAU = {"leve": "leve", "moderada": "moderado", "severa": "severo", "profunda": "profundo"}


def _texto_audiometria(features: dict) -> Optional[str]:
    tipo, grau, lado = (features.get(f"audiometria__{k}") for k in ("tipo", "grau", "lado"))
    partes = [f"perda {_AUDIO_TIPO[tipo]}" if tipo in _AUDIO_TIPO else "perda auditiva",
              f"grau {_AUDIO_GRAU[grau]}" if grau in _AUDIO_GRAU else None,
              _AUDIO_LADO.get(lado)]
    return ", ".join(p for p in partes if p)


def alteracoes_laudo(features: Optional[dict], exames_ocr: Optional[list[str]] = None,
                     exames_brnet: Optional[list[str]] = None) -> list[dict]:
    """Cada exame de laudo alterado: {chave, exame, texto, aviso, nomes}. `nomes`: os exames do documento (OCR e BR NET)
    que são esse exame, para a tela achar a linha dele. Só nomes de exame e o que foi lido; nada do paciente."""
    if not features:
        return []
    from app.services.conduta.alteracao import QUALITATIVOS  # alteracao importa este módulo
    alterado_por_coluna = {col.split("__", 1)[0] for col, (_, valores) in QUALITATIVOS.items()
                           if str(features.get(col)) in valores}
    nomes = [n for n in dict.fromkeys([*(exames_brnet or []), *(exames_ocr or [])]) if isinstance(n, str) and n.strip()]
    saida = []
    for chave, exame in _EXAMES_DE_LAUDO.items():
        lido = _leitura(chave, features)
        if not ((lido and lido["alterado"]) or chave in alterado_por_coluna):
            continue
        texto = lido["texto"] if lido else "alterado"
        if chave == "audiometria" and features.get("audiometria__conclusao") == "alterado":
            texto = _texto_audiometria(features) or texto
        elif chave in alterado_por_coluna and texto == "conclusão alterada":
            col = next((c for c in QUALITATIVOS if c.startswith(f"{chave}__") and str(features.get(c)) in
                        QUALITATIVOS[c][1]), None)
            if col and features.get(col) != "alterado":
                texto = f"conclusão: {_VALORES.get(str(features[col]), str(features[col]).replace('_', ' '))}"
        saida.append({"chave": chave, "exame": exame, "texto": texto, "aviso": lido["aviso"] if lido else None,
                      "nomes": [n for n in nomes if chave in _mf._grupos([n])]})
    return saida


def _particularidades(features: dict, markdown: str, regras: Optional["_part.Regras"]) -> Optional[dict]:
    """Empresa do documento e o que não libera (particularidades.do_documento). Falhou: segue sem particularidades,
    como antes do contrato v2 (o ml-exams decide sozinho)."""
    if regras is None:
        return None
    try:
        return _part.do_documento(features, markdown, regras)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[CONDUTA] Falha ao avaliar as particularidades, segue sem elas: {type(exc).__name__}")
        return None


def _info_para_saida(info: Optional[dict]) -> dict:
    info = info or {}
    return {"particularidades": info.get("particularidades") or [],
            "particularidades_versao": info.get("particularidades_versao"),
            "empresa": {"id": info.get("empresa_id"), "nome": info.get("empresa_nome"), "fonte": info.get("empresa_fonte")}
            if info.get("empresa_id") else None}


def _saida_com_resposta(resp: dict, exames_ausentes: list[str], base: dict, guardada_em: Any,
                        sugestao_id: Optional[int], ficha_fonte: Optional[str],
                        info: Optional[dict] = None, features: Optional[dict] = None) -> dict[str, Any]:
    out = _conduta_da_resposta(resp, exames_ausentes, base, info, features)
    out["sugestao_guardada_em"] = guardada_em.isoformat() if hasattr(guardada_em, "isoformat") else guardada_em
    out["sugestao_id"] = sugestao_id
    out["ficha_fonte"] = ficha_fonte
    out["caso_id"] = ((resp.get("resultados") or [{}])[0]).get("caso_id")
    return out


_ACOES_TEXTO = {"inapto": "inapto", "reter_aso": "reter o ASO", "encaminhar": "encaminhar",
                "avaliar_individualmente": "avaliar individualmente", "comunicado": "comunicado à empresa"}


def zona_com_particularidades(zona_modelo: str, particularidades: list[dict]) -> tuple[str, list[str]]:
    """Regra de zona do contrato v2, para quando o ml-exams ainda não a aplica. Nunca libera nem encaminha sozinha:
    reter/inapto → revisão em qualquer zona; liberar com encaminhar/avaliar → revisão; só comunicado não muda."""
    acoes = {a for p in particularidades for a in p.get("acoes") or []}
    alertas = []
    zona = zona_modelo
    if acoes & {"reter_aso", "inapto"}:
        zona = "revisao"
        alertas.append("particularidade_reter")
    elif zona_modelo == "liberar" and acoes & {"encaminhar", "avaliar_individualmente"}:
        zona = "revisao"
        alertas.append("regra_particularidade")
    if "comunicado" in acoes:
        alertas.append("particularidade_comunicado")
    return zona, alertas


_SITUACAO_DA_ACAO = {"inapto": "INAPTO", "reter_aso": "RETIDO"}


def acao_obrigatoria_local(particularidades: list[dict]) -> Optional[dict]:
    """A `acao_obrigatoria` do contrato v6, para quando o ml-exams ainda não a devolve: inapto > reter o ASO."""
    for acao in ("inapto", "reter_aso"):
        disparadas = [p for p in particularidades if acao in (p.get("acoes") or [])]
        if disparadas:
            return {"acao": acao, "origem": [p["regra_id"] for p in disparadas],
                    "motivo": "; ".join(f"{p['exame']}: {p['motivo']}" for p in disparadas)}
    return None


def _acao_para_saida(acao: Optional[dict]) -> Optional[dict]:
    """A ação obrigatória com a situação do ASO que ela exige (a tela marca a opção e pede justificativa para mudar)."""
    if not isinstance(acao, dict) or acao.get("acao") not in _SITUACAO_DA_ACAO:
        return None
    return {"acao": acao["acao"], "situacao_aso": _SITUACAO_DA_ACAO[acao["acao"]],
            "origem": list(acao.get("origem") or []), "motivo": acao.get("motivo") or ""}


def _regras_cliente(particularidades: list[dict], situacao: str) -> list[dict]:
    """As regras da empresa que valeram, no formato RegraCliente da tela do médico. O efeito é o da ação mais forte
    da própria regra (uma regra que retém mostra "Retido" mesmo com a sugestão do modelo de encaminhar)."""
    def efeito(acoes: list) -> str:
        if "inapto" in acoes:
            return "INAPTO"
        if "reter_aso" in acoes or situacao == "RETIDO":
            return "RETIDO"
        if "encaminhar" in acoes and situacao == "LIBERADO":
            return "LIBERADO_COM_ENCAMINHAMENTO"
        return situacao
    return [{"exame_id": p["regra_id"],
             "regra": f"{p['exame']}: {p['motivo']} — {', '.join(_ACOES_TEXTO.get(a, a) for a in p['acoes'])}",
             "efeito": efeito(p.get("acoes") or [])}
            for p in particularidades if p.get("origem") == "empresa"]


def _numero(v: Any) -> Optional[str]:
    """542.0 → "542"; 1.32 → "1,32". None quando não é número."""
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    if n != n:  # NaN
        return None
    return f"{n:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _prefixo_do_campo(col: str) -> str:
    """triglic__valor → triglic; ecg_achado_repolarizacao → ecg."""
    return col.split("__")[0].split("_achado_")[0]


def _leitura(prefixo: str, features: dict) -> Optional[dict]:
    """O que o ProntuAI leu de um exame nas features: valor de laboratório com a referência, ou os achados e a
    conclusão do laudo. `alterado` segue a leitura do ml-exams (laboratório acima/abaixo; laudo com achado ou
    conclusão alterada). `aviso` quando o laudo tem achado e conclui "normal": o médico confere o laudo."""
    valor = _numero(features.get(f"{prefixo}__valor"))
    status = features.get(f"{prefixo}__status")
    if valor is not None:
        rmin, rmax = _numero(features.get(f"{prefixo}__ref_min")), _numero(features.get(f"{prefixo}__ref_max"))
        ref = f"{rmin}–{rmax}" if rmin and rmax else f"até {rmax}" if rmax else f"a partir de {rmin}" if rmin else ""
        return {"texto": f"{valor} (referência {ref})" if ref else valor, "alterado": status in ("acima", "abaixo"),
                "aviso": None}
    if status in ("acima", "abaixo"):
        return {"texto": _VALORES[status], "alterado": True, "aviso": None}
    achados = [k.split("_achado_", 1)[1] for k, v in features.items()
               if k.startswith(f"{prefixo}_achado_") and v == "sim"]
    conclusao = features.get(f"{prefixo}__conclusao")
    if achados:
        return {"texto": "achado: " + ", ".join(_VALORES.get(a, a.replace("_", " ")) for a in achados),
                "alterado": True,
                "aviso": "o laudo conclui normal: conferir o laudo" if conclusao == "normal" else None}
    if conclusao == "alterado":
        return {"texto": "conclusão alterada", "alterado": True, "aviso": None}
    return None


def _leitura_dos_campos(campos: list, features: Optional[dict]) -> Optional[dict]:
    """Junta a leitura de cada exame dos campos da regra (uma regra de ECG lê também o teste ergométrico)."""
    if not features:
        return None
    prefixos = list(dict.fromkeys(map(_prefixo_do_campo, campos or [])))
    leituras = [(p, l) for p, l in ((p, _leitura(p, features)) for p in prefixos) if l]
    if not leituras:
        return None
    alterado = any(l["alterado"] for _, l in leituras)
    if len(leituras) > 1:
        # Regra que lê vários exames (o hemograma inteiro): só os alterados, cada um com o nome e a unidade. Antes saía
        # "5902 (referência 4000–10000); 0 (referência 0–1); ..." com os normais e sem dizer qual era qual (10/12/2026).
        if alterado:
            leituras = [(p, l) for p, l in leituras if l["alterado"]]
        leituras = [(p, {**l, "texto": _com_nome(p, l["texto"])}) for p, l in leituras]
    textos = list(dict.fromkeys(l["texto"] for _, l in leituras))
    return {"texto": "; ".join(textos), "alterado": alterado,
            "aviso": "; ".join(dict.fromkeys(l["aviso"] for _, l in leituras if l["aviso"])) or None}


def _com_nome(prefixo: str, texto: str) -> str:
    """"1653 (referência 1000–3000)" → "Linfócitos 1653 /mm³ (referência 1000–3000)"; o laudo leva o nome do exame."""
    p = _ec.ne.PARAMETROS.get(prefixo)
    if p is None:
        return f"{_EXAMES.get(prefixo, prefixo.replace('_', ' ').capitalize())}: {texto}"
    valor, _, resto = texto.partition(" (")
    return f"{p.nome} {valor} {p.unidade}" + (f" ({resto}" if resto else "")


def _regras_disparadas(particularidades: list[dict], features: Optional[dict]) -> list[dict]:
    """As regras automáticas que dispararam, com o exame, o que foi lido nele e o que a regra pede, para o médico."""
    saida = []
    for p in particularidades:
        lido = _leitura_dos_campos(p.get("campos") or [], features)
        saida.append({"regra_id": p.get("regra_id"), "origem": p.get("origem"), "exame": p.get("exame") or "",
                      "motivo": p.get("motivo") or "", "lido": lido["texto"] if lido else None,
                      "aviso": lido["aviso"] if lido else None, "acoes": list(p.get("acoes") or []),
                      # Exames que a regra lê (triglic, ecg, ficha_pa_sistolica): a tela liga a regra ao exame dos
                      # Pontos de atenção e mostra à parte a que não é de nenhum exame (PA, IMC, doença da ficha).
                      "chaves": list(dict.fromkeys(map(_prefixo_do_campo, p.get("campos") or []))),
                      "especialidades": list(p.get("especialidades") or []),
                      # A observação do cadastro da empresa ou a providência do Protocolo BR MED: a tela monta com
                      # elas o texto pré-preenchido da Observação do médico (14/12/2026).
                      "orientacoes": list(p.get("orientacoes") or [])})
    return saida


def _regras_manuais_do_caso(regras_manuais: Optional[list], features: Optional[dict]) -> list[dict]:
    """As regras manuais da empresa agrupadas por exame, com o que foi lido nele. `avaliavel` false: a regra não tem
    campos mapeados (só aparece para consulta). Exame mapeado, feito e normal não aparece: a regra não se aplica."""
    grupos: dict[tuple, dict] = {}
    for rm in regras_manuais or []:
        campos = rm.get("campos") or []
        if campos:
            lido = _leitura_dos_campos(campos, features)
            if not lido or not lido["alterado"]:
                continue
        else:
            lido = None
        chave = (rm.get("exame") or "", bool(campos))
        g = grupos.setdefault(chave, {"exame": chave[0], "avaliavel": chave[1], "lido": lido["texto"] if lido else None,
                                      "aviso": lido["aviso"] if lido else None, "regras": []})
        if rm.get("texto") and rm["texto"] not in g["regras"]:
            g["regras"].append(rm["texto"])
    return sorted(grupos.values(), key=lambda g: not g["avaliavel"])


def _especialidades_sugeridas(r: dict, particularidades: list[dict]) -> list[dict]:
    """Para onde encaminhar: as da regra primeiro, depois as do modelo. Do ml-exams v6 quando vierem
    (`especialidades_sugeridas`); senão das particularidades que encaminham e das especialidades do modelo."""
    itens: dict[str, dict] = {}
    if isinstance(r.get("especialidades_sugeridas"), list):
        for e in r["especialidades_sugeridas"]:
            if isinstance(e, dict) and e.get("especialidade"):
                origem = list(e.get("origem") or [])
                itens[e["especialidade"]] = {"pela_regra": any(o != "modelo" for o in origem),
                                             "prob_modelo": e.get("prob_modelo")}
    else:
        for p in particularidades:
            if "encaminhar" in (p.get("acoes") or []):
                for e in p.get("especialidades") or []:
                    itens[e] = {"pela_regra": True, "prob_modelo": None}
        for e, prob in (r.get("especialidades") or {}).items():
            itens.setdefault(e, {"pela_regra": False, "prob_modelo": None})["prob_modelo"] = prob
    ordem = sorted(itens.items(), key=lambda kv: (not kv[1]["pela_regra"], -(kv[1]["prob_modelo"] or 0)))
    return [{"especialidade": k, "nome": _ESPECIALIDADES.get(k, k.replace("_", " ")), **v} for k, v in ordem]


def _motivo_nomeado(disparadas: list[dict], origem: list[str]) -> Optional[str]:
    """O motivo da exigência com o exame e o valor lido de cada regra ("TRIGLICERÍDEOS: 542 (referência até 150) —
    regra: ..."), no lugar do motivo solto da regra, que sozinho não diz de qual exame é."""
    partes = []
    for d in disparadas:
        if d["regra_id"] in origem:
            partes.append(f"{d['exame']}: {d['lido']} — regra: {d['motivo']}" if d["lido"]
                          else f"{d['exame']}: {d['motivo']}")
    return "; ".join(partes) or None


def _conduta_da_resposta(resp: dict, exames_ausentes: list[str], base: dict,
                         info: Optional[dict] = None, features: Optional[dict] = None) -> dict[str, Any]:
    """Resposta do POST /prever → objeto Conduta da API. Roda a cada abertura: exame ausente pode mudar na Checagem."""
    r = resp["resultados"][0]
    p = float(r["prob_encaminhamento"])
    partes = (info or {}).get("particularidades") or []
    zona, zona_modelo = r["zona"], r.get("zona_modelo") or r["zona"]
    alertas_modelo = list(r.get("alertas") or [])
    if resp.get("particularidades_versao"):
        # ml-exams com o contrato v6: a zona, a ação obrigatória e a origem da decisão vêm prontas e valem como
        # vêm; o ProntuAI não reaplica a ordem de prevalência.
        acao = r.get("acao_obrigatoria")
        decisao_origem = list(r.get("decisao_origem") or ["modelo"])
    else:
        acao = acao_obrigatoria_local(partes)
        if partes:
            # ml-exams sem o contrato: ignora as particularidades; a regra de zona é aplicada aqui.
            zona, extras = zona_com_particularidades(r["zona"], partes)
            alertas_modelo += [a for a in extras if a not in alertas_modelo]
        if acao:
            decisao_origem = list(acao["origem"])
        elif zona != zona_modelo:
            decisao_origem = [p["regra_id"] for p in partes
                              if set(p.get("acoes") or []) & {"encaminhar", "avaliar_individualmente"}]
        else:
            decisao_origem = ["modelo"]
    # Contrato da API: confianca_calibrada fica false enquanto o modelo não for validado (ML_CONFIANCA_CALIBRADA=true depois).
    out = {**base, "versao_modelo": resp.get("versao_modelo"), "confianca_calibrada": ML_CONFIANCA_CALIBRADA,
           "prob_encaminhamento": p,
           "zona_modelo": zona_modelo, "zona": zona, "especialidades": r.get("especialidades") or {},
           "motivos": r.get("motivos") or {}, "features_ausentes": r.get("features_ausentes"),
           "alertas_modelo": alertas_modelo, "acao_obrigatoria": _acao_para_saida(acao),
           "decisao_origem": decisao_origem, **_info_para_saida(info)}
    # O que as regras pedem, legível para o médico em qualquer zona: cada regra com o exame e o valor lido, para onde
    # encaminhar, o que comunicar à empresa e as regras manuais do exame alterado (contrato v6).
    out["regras_disparadas"] = _regras_disparadas(partes, features)
    out["especialidades_sugeridas"] = _especialidades_sugeridas(r, partes)
    out["regras_manuais_do_caso"] = _regras_manuais_do_caso((info or {}).get("regras_manuais"), features)
    if out["acao_obrigatoria"]:
        nomeado = _motivo_nomeado(out["regras_disparadas"], out["acao_obrigatoria"]["origem"])
        if nomeado:
            out["acao_obrigatoria"]["motivo"] = nomeado
    # Salto de features_ausentes = quebra de paridade entre o ProntuAI e o treino (contrato do ml-exams).
    if (r.get("features_ausentes") or 0) > ML_MAX_FEATURES_AUSENTES:
        logger.warning(f"[CONDUTA] {r['features_ausentes']} features ausentes no modelo {resp.get('versao_modelo')}")
    # A Sugestão do ProntuAI é o que o sistema decide (decisão de 09/12, como no artifact das regras por empresa):
    # regra que exige (reter o ASO, inapto) → a sugestão é a exigência, com o encaminhamento da regra e do modelo;
    # revisão por regra com o modelo encaminhando → liberado com encaminhamento. Liberar do modelo numa revisão não
    # vira sugestão: a revisão existe para não liberar.
    exigida = (out["acao_obrigatoria"] or {}).get("situacao_aso")
    if base.get("restricao_examinador") and not exigida:
        # O examinador registrou "apto com restrições": o ProntuAI não libera nem libera com encaminhamento sozinho
        # (restricao_examinador.py). A exigência de regra (reter o ASO, inapto) continua valendo como sugestão.
        out["zona"] = "revisao"
        out["decisao_origem"] = [*out["decisao_origem"], "restricao_examinador"]
        return {**out, "motivo_sem_sugestao": "APTO_COM_RESTRICAO"}
    zona_sugerida = zona
    if zona == "revisao" and not exigida:
        # Revisão por regra (protocolo ou empresa) e não por incerteza do modelo: a tela diz "fora do protocolo".
        por_regra = (zona_modelo != "revisao" and partes) or out["acao_obrigatoria"]
        if zona_modelo != "encaminhar":
            return {**out, "motivo_sem_sugestao": "FORA_DO_PROTOCOLO" if por_regra else "CONFIANCA_BAIXA"}
        zona_sugerida = zona_modelo
    if exigida:
        situacao = exigida
    else:
        situacao = "LIBERADO_COM_ENCAMINHAMENTO" if zona_sugerida == "encaminhar" else "LIBERADO"
    da_regra = [e for p_ in partes if "encaminhar" in p_["acoes"] for e in p_.get("especialidades") or []]
    encaminha = zona_sugerida == "encaminhar" or zona_modelo == "encaminhar" or bool(da_regra)
    alertas = [f"{e} previsto e não encontrado no documento" for e in exames_ausentes]
    alertas += [f"{p_['exame']}: comunicar a empresa ({p_['motivo']})" for p_ in partes if "comunicado" in p_["acoes"]]
    # Exame previsto ausente nunca libera.
    if exames_ausentes and situacao in ("LIBERADO", "LIBERADO_COM_ENCAMINHAMENTO"):
        situacao = "RETIDO"
    # Achado é motivo; contexto (tipo de exame, função, idade, NR, riscos) aparece à parte (contrato v13).
    fatores = r.get("fatores") or []
    achados = [_texto_fator(f) for f in fatores if f.get("tipo", "achado") == "achado"][:5]
    contexto = [_texto_fator(f) for f in fatores if f.get("tipo") == "contexto"][:5]
    # Confiança = acerto do modelo no teste congelado quando decidiu essa zona sozinho (confianca_zona);
    # sem ela (serviço antigo), a probabilidade do lado sugerido.
    confianca = r.get("confianca_zona")
    if confianca is None:
        confianca = p if p >= 0.5 else 1 - p
    especialidades = dict(out["especialidades"])
    if situacao == "LIBERADO_COM_ENCAMINHAMENTO" or exigida:
        # Especialidade de regra entra primeiro (contrato v2, especialidades_sugeridas), mesmo sem o modelo indicar.
        especialidades = {**{e: 1.0 for e in da_regra}, **{k: v for k, v in especialidades.items() if k not in da_regra}}
        if exigida and zona_modelo != "encaminhar":
            # O modelo não encaminha: só as especialidades da regra.
            especialidades = {e: 1.0 for e in da_regra}
    out["conduta_sugerida"] = {
        "situacao_aso": situacao,
        "confianca": round(float(confianca), 3),
        "fatores": achados,
        "contexto": contexto,
        "explicacao": _explicacao(situacao, especialidades, exames_ausentes, r.get("motivos_por_especialidade"),
                                  encaminha if exigida else None),
        "alertas": alertas,
        "regras_cliente": _regras_cliente(partes, situacao),
    }
    return out
