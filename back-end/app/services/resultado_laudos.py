"""
Resultado dos laudos que não são de laboratório (audiometria, ECG, espirometria, RX, acuidade, EEG, teste ergométrico,
urina tipo 1, avaliações psicológica, psicossocial e odontológica) para a coluna "Normalidade" da Checagem.

O exame físico (clínico ocupacional) fica de fora: o leitor da ficha dá "normal" em 295 de 296 documentos de dezembro
(amostra de 18/12/2026) e a etiqueta "Normal" ali não diria nada ao revisor.

O laboratório tem valor e faixa (`normalidade_exames`); o laudo tem conclusão escrita. A leitura é a mesma da tela do
médico e da conduta: os leitores `conduta/leitores/qual_*.py`, sobre as features do documento montadas sem LLM
(`features_do_documento(usar_llm=False)`, como a fila do médico). Nada aqui muda as features nem o que vai ao ml-exams.

Cada exame de laudo vira um item como o do laboratório (`exame` + `parametros`), com um parâmetro "Conclusão do laudo"
(`chave` = `laudo_<exame>`): `situacao` normal | alterado | sem_resultado, `valor_texto` com o achado quando alterado
(o mesmo texto dos Pontos de atenção do médico) e `detalhe` com os valores que o leitor já tira do laudo (FC e
intervalos do ECG, Snellen por olho, METs...). Esses valores são informativos: não têm faixa e não decidem a situação.
Não há correção pelo revisor aqui (a rota de correções só aceita parâmetro de laboratório).

Na audiometria entram também os limiares de via aérea de cada orelha (`limiares_audiometria`), quando o laudo traz a
tabela: alterado com algum limiar acima de 25 dB, com a posição no PDF para o clique levar até a tabela.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

from app.services import layout_ocr, limiares_audiometria as la, normalidade_exames as ne

logger = logging.getLogger(__name__)

# Exame de laudo → nome na tela. Os exames de `conduta_sugerida._EXAMES_DE_LAUDO` (a tela do médico), sem o exame
# físico e com o senso cromático dentro da acuidade (o Ishihara sai do mesmo laudo).
EXAMES = {
    "audiometria": "Audiometria", "ecg": "Eletrocardiograma", "rx_torax": "RX de tórax", "rx_coluna": "RX de coluna",
    "espirometria": "Espirometria", "acuidade_visual": "Acuidade visual", "eeg": "Eletroencefalograma",
    "teste_ergometrico": "Teste ergométrico", "urina": "Urina tipo 1",
    "avaliacao_psicologica": "Avaliação psicológica", "avaliacao_psicossocial": "Avaliação psicossocial",
    "avaliacao_odontologica": "Avaliação odontológica",
}
# Grupo do nome do exame (`montar_features.EXAMES`) → exame de laudo.
_DO_GRUPO = {"urina_tipo1": "urina"}

# Coluna da conclusão de cada exame nas features.
_COLUNA = {
    "audiometria": "audiometria__conclusao", "ecg": "ecg__conclusao", "rx_torax": "rx_torax__conclusao",
    "rx_coluna": "rx_coluna__conclusao", "espirometria": "espirometria__conclusao",
    "acuidade_visual": "acuidade_visual__conclusao", "eeg": "eeg__conclusao",
    "teste_ergometrico": "teste_ergometrico__conclusao",
    "avaliacao_psicologica": "avaliacao_psicologica__resultado",
    "avaliacao_psicossocial": "avaliacao_psicossocial__resultado",
    "avaliacao_odontologica": "avaliacao_odontologica__resultado",
}
_URINA = (("proteina", "proteína"), ("glicose", "glicose"), ("sangue", "sangue"), ("leucocitos", "leucócitos"),
          ("nitrito", "nitrito"))

_NORMAL = {"normal", "favoravel", "apto"}
# Alterado para a tela. É o da fila do médico (`alteracao.QUALITATIVOS`) mais as conclusões com ressalva, que o
# revisor precisa ver na Checagem mesmo sem levar o documento ao médico sozinhas.
_ALTERADO = {"alterado", "isquemia", "arritmia", "ineficaz", "alterado_outro", "desfavoravel", "inapto",
             "apto_com_restricao", "favoravel_com_ressalva"}
# Conclusão que existe mas não se lê (marca perdida, sem frase de conclusão).
_SEM_CONCLUSAO = {"sem_conclusao", "ilegivel"}

_TEXTO = {
    "favoravel_com_ressalva": "favorável com ressalva", "desfavoravel": "desfavorável", "inapto": "inapto",
    "apto_com_restricao": "apto com restrição", "isquemia": "isquemia", "arritmia": "arritmia",
    "ineficaz": "teste ineficaz", "alterado_outro": "alterado",
}
_RITMO = {"sinusal": "ritmo sinusal"}
_CORRECAO = {"com_correcao": "com correção", "sem_correcao": "sem correção", "com": "com correção",
             "sem": "sem correção"}
_PADRAO = {"obstrutivo": "distúrbio obstrutivo", "restritivo": "distúrbio restritivo", "misto": "distúrbio misto"}
_RESPOSTA_PA = {"normal": "resposta pressórica normal", "hipertensiva": "resposta pressórica hipertensiva",
                "hipotensiva": "resposta pressórica hipotensiva"}

LAUDO_NAO_ACHADO = "Laudo não encontrado no PDF"
SEM_CONCLUSAO = "Laudo sem conclusão legível no PDF"
CONCLUSAO_ESCRITA = "Conclusão escrita no laudo"


def _num(v: Any) -> Optional[str]:
    """72.0 → "72"; 0.4 → "0,4"."""
    if not isinstance(v, (int, float)) or v != v:
        return None
    return f"{v:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def _texto(v: Any) -> Optional[str]:
    """Valor de texto das features; vazio e "nao_informado" não dizem nada."""
    return v if isinstance(v, str) and v and v != "nao_informado" else None


def exames_de_laudo(nome: str) -> list[str]:
    """Os exames de laudo que o nome do exame (BRNET ou OCR) é. Exame com parâmetro de laboratório fica de fora: o
    valor dele já sai em `normalidade_exames` (o Romberg, por exemplo)."""
    from app.services.conduta.leitores import montar_features as _mf

    if not isinstance(nome, str) or not nome.strip() or ne.parametros_do_exame(nome):
        return []
    grupos = _mf._grupos([nome])
    return [k for k in EXAMES if k in grupos or any(_DO_GRUPO.get(g) == k for g in grupos)]


def _detalhe(exame: str, f: dict) -> list[str]:
    """Os valores que o leitor já tira do laudo, para a linha de baixo da célula."""
    partes: list[str] = []
    if exame == "ecg":
        if (r := _texto(f.get("ecg__ritmo"))):
            partes.append(_RITMO.get(r, r.replace("_", " ")))
        if (fc := _num(f.get("ecg__fc"))):
            partes.append(f"FC {fc} bpm")
        for col, nome in (("pr_ms", "PR"), ("qrs_ms", "QRS"), ("qtc_ms", "QTc")):
            if (v := _num(f.get(f"ecg__{col}"))):
                partes.append(f"{nome} {v} ms")
    elif exame == "acuidade_visual":
        for lado, nome in (("od", "OD"), ("oe", "OE")):
            if (v := _num(f.get(f"acuidade_visual__{lado}"))):
                partes.append(f"{nome} 20/{v}")
        if (c := _texto(f.get("acuidade_visual__correcao"))):
            partes.append(_CORRECAO.get(c, c.replace("_", " ")))
    elif exame == "espirometria":
        if (p := _texto(f.get("espirometria__padrao"))) and p != "normal":
            partes.append(_PADRAO.get(p, p.replace("_", " ")))
        if (g := _texto(f.get("espirometria__grau"))):
            partes.append(f"grau {g.replace('_', ' ')}")
    elif exame == "teste_ergometrico":
        if (m := _num(f.get("teste_ergometrico__mets"))):
            partes.append(f"{m} METs")
        if (r := _texto(f.get("teste_ergometrico__resposta_pressorica"))):
            partes.append(_RESPOSTA_PA.get(r, r))
    elif exame == "eeg":
        if (t := _texto(f.get("eeg__tipo"))) and t != "normal":
            partes.append(t.replace("_", " "))
    return partes


def _situacao(exame: str, f: dict) -> tuple[str, Optional[str]]:
    """(situação da tela, texto do achado). `sem_resultado` quando o laudo não foi achado ou não tem conclusão."""
    if exame == "urina":
        valores = {k: f.get(f"urina__{k}") for k, _ in _URINA}
        alterados = [nome for k, nome in _URINA if valores[k] == "alterado"]
        if alterados:
            return "alterado", ", ".join(alterados)
        return ("normal", None) if any(v == "normal" for v in valores.values()) else ("sem_resultado", None)
    v = f.get(_COLUNA[exame])
    if exame == "rx_torax" and f.get("rx_torax__oit") == "alterado":
        v = "alterado"
    if v in _NORMAL:
        return "normal", None
    if v in _ALTERADO:
        return "alterado", _TEXTO.get(v)
    return "sem_resultado", None


_ORELHA = {"OD": "Orelha direita", "OE": "Orelha esquerda"}


def _db(valores: list[tuple[Optional[float], int]]) -> str:
    """[(4, 50), (6, 60)] → "4 kHz 50, 6 kHz 60 dB"; sem frequência, "50, 60 dB"."""
    return ", ".join(f"{la.texto_frequencia(k)} {v}" if k is not None else str(v) for k, v in valores) + " dB"


def _localizacao(indices: list[int], por_indice: dict) -> Optional[dict]:
    """Página e caixas das linhas dos limiares; None sem layout ou com a tabela em duas páginas."""
    linhas = [por_indice.get(i) for i in dict.fromkeys(indices)]
    if not linhas or any(l is None for l in linhas) or len({l.pagina for l in linhas}) != 1:
        return None
    return {"pagina": linhas[0].pagina, "caixas": [layout_ocr.caixa_json(l.caixa) for l in linhas]}


def _limiares(tabelas: list, por_indice: dict) -> list[dict[str, Any]]:
    """Um parâmetro por orelha: o que passa de 25 dB (ou o pior, quando nada passa) e, embaixo, a tabela inteira."""
    parametros = []
    for n, t in enumerate(tabelas, start=1):
        freqs = t.frequencias or [None] * len(t.valores)
        todos = list(zip(freqs, t.valores))
        texto = _db(t.acima()) if t.alterado else f"até {t.pior} dB"
        detalhe = "Via aérea: " + _db(todos)
        if t.frequencias is None:
            detalhe += " (frequência de cada valor não identificada)"
        parametros.append({
            "chave": f"laudo_limiares_{(t.lado or str(n)).lower()}",
            "nome": f"Limiares {_ORELHA[t.lado].lower()}" if t.lado else f"Limiares (tabela {n})",
            "unidade": "", "valor": None, "valor_texto": texto, "referencia": "",
            "situacao": "alterado" if t.alterado else "normal",
            "localizacao": _localizacao(t.linhas, por_indice), "detalhe": detalhe,
        })
    return parametros


def _parametros(exame: str, f: dict, laudo_medico: dict[str, dict]) -> list[dict[str, Any]]:
    situacao, achado = _situacao(exame, f)
    detalhe = _detalhe(exame, f)
    texto = None
    if situacao == "alterado":
        # O texto dos Pontos de atenção do médico ("perda neurossensorial, grau leve, orelha direita").
        do_medico = laudo_medico.get(exame)
        texto = (do_medico or {}).get("texto") or achado
        # O genérico do médico não vence o achado que a conclusão dá (urina: "proteína, leucócitos"; odonto: "inapto").
        if texto in ("alterado", "conclusão alterada"):
            texto = achado
        if do_medico and do_medico.get("aviso"):
            detalhe.append(do_medico["aviso"])
    elif situacao == "sem_resultado":
        v = f.get(_COLUNA.get(exame, ""))
        detalhe = [SEM_CONCLUSAO if v in _SEM_CONCLUSAO else LAUDO_NAO_ACHADO]
    parametros = [{
        "chave": f"laudo_{exame}", "nome": "Conclusão do laudo", "unidade": "", "valor": None,
        "valor_texto": texto, "referencia": "", "situacao": situacao, "localizacao": None,
        "detalhe": "; ".join(detalhe) if detalhe else CONCLUSAO_ESCRITA,
    }]
    # Ishihara: sai do laudo de acuidade.
    if exame == "acuidade_visual" and f.get("senso_cromatico__conclusao") in ("normal", "alterado"):
        erros = _num(f.get("senso_cromatico__erros"))
        parametros.append({
            "chave": "laudo_senso_cromatico", "nome": "Senso cromático", "unidade": "", "valor": None,
            "valor_texto": None, "referencia": "", "situacao": f["senso_cromatico__conclusao"], "localizacao": None,
            "detalhe": f"{erros} erros nas pranchas" if erros else CONCLUSAO_ESCRITA,
        })
    return parametros


def avaliar(markdown: str, exames: Iterable[str], exames_ocr: Optional[list[str]] = None,
            exames_brnet: Optional[list[str]] = None, data_documento: Optional[str] = None,
            layout: Optional[dict] = None, correcoes: Optional[dict] = None) -> list[dict[str, Any]]:
    """Um item por exame de laudo em `exames` (os encontrados da Comparação Detalhada ou, sem ela, os do PDF), na
    ordem deles. Cada exame de laudo aparece uma vez, no primeiro nome que o traz."""
    alvos: list[tuple[str, str]] = []
    vistos: set[str] = set()
    for nome in exames or []:
        for exame in exames_de_laudo(nome):
            if exame not in vistos:
                vistos.add(exame)
                alvos.append((nome, exame))
    if not alvos or not (markdown or "").strip():
        return []
    from app.services.conduta import conduta_sugerida as _cs

    f = _cs.features_do_documento(markdown, data_documento, exames_ocr, exames_brnet, usar_llm=False,
                                  layout=layout, correcoes=correcoes)
    laudo_medico = {a["chave"]: a for a in _cs.alteracoes_laudo(f, exames_ocr, exames_brnet)}
    linhas = layout_ocr.alinhar(markdown, layout) if layout else None
    por_indice = {l.linha_markdown: l for l in linhas or []}
    itens: list[dict[str, Any]] = []
    for nome, exame in alvos:
        parametros = _parametros(exame, f, laudo_medico)
        if exame == "audiometria":
            parametros += _limiares(la.ler(markdown, linhas), por_indice)
        if itens and itens[-1]["exame"] == nome:
            itens[-1]["parametros"].extend(parametros)
        else:
            itens.append({"exame": nome, "parametros": parametros})
    return itens
