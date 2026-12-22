"""
Resultado das avaliações PSICOLÓGICA e PSICOSSOCIAL no texto de OCR do prontuário (regex, sem LLM, sem rede).
STC-1065, 23/11. Só o RESULTADO: nenhum conteúdo clínico do laudo é lido ou devolvido (dado sensível).

Saída de ler(texto_entrada):
  psicologica    "favoravel" | "favoravel_com_ressalva" | "desfavoravel" | None
  psicossocial   "favoravel" | "favoravel_com_ressalva" | "desfavoravel" | None
None = não há laudo dessa avaliação no texto, ou o resultado não está legível.

Regras (amostra de 400 da base de 10 mil e 400 da nossa):
- Janela: título do laudo (LAUDO PSICOLÓGICO, AVALIAÇÃO/PARECER PSICOLÓGICO(A), RESULTADO DA AVALIAÇÃO PSICOLÓGICA;
  AVALIAÇÃO PSICOSSOCIAL, ATESTADO DE AVALIAÇÃO PSICOSSOCIAL, "## PSICOSSOCIAL") até o título de outro exame/ASO
  ou 150 linhas. Item da lista do ASO ("AVALIAÇÃO PSICOSSOCIAL - 15/09/2025"), "Histórico psicossocial" da ficha
  médica e o questionário de anamnese não abrem janela.
- Só linhas de resultado: "RECOMENDADO", "NÃO RECOMENDADO", "favorável", "apto/inapto (ao exercício
  profissional / para a função)", "considerado apto", "com ressalvas/restrições". Perguntas ("?", "em caso de
  sim, qual o resultado") nunca contam.
- Opção sem marca não conta: "( ) INAPTO ..." sai; linha com as duas opções impressas ("RECOMENDADO NÃO
  RECOMENDADO", "APTO / FIT ... INAPTO / UNFIT" do formulário bilíngue) não decide nada, salvo marca explícita.
- Precedência: com ressalva > favorável ("sem ressalvas/sem restrições" é favorável). Desfavorável só sem
  nenhuma afirmação favorável no mesmo laudo: as duas juntas são marca de formulário perdida -> None.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", t).strip().lstrip("#*>| ").strip()


_TITULO = {
    "psicologica": re.compile(r"LAUDO PSICOLOGIC|AVALIACAO PSICOLOGICA|PARECER PSICOLOGIC|RESULTADO DA AVALIACAO PSICOLOG"
                              r"|ATESTADO PSICOLOGIC|^PSICOLOGICO$"),
    "psicossocial": re.compile(r"AVALIACAO PSICOSSOCIAL|ATESTADO DE AVALIACAO PSICOSSOCIAL|^PSICOSSOCIAL\b|PARECER PSICOSSOCIAL"
                               r"|PSYCHOSOCIAL ASSESSMENT|LAUDO PSICOSSOCIAL"),
}
_DATA = re.compile(r"\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{2,4}")
_NAO_TITULO = re.compile(r"\?|HISTORICO|QUESTIONARIO|DEMANDA|PARTE INTEGRANTE|VISA INVESTIGAR|INSTRUMENTOS"
                         r"|PROCEDIMENTOS|FINALIDADE|TRATAMENTO|CONSELHO")
# Título de outro exame no começo da linha. O laudo ODONTOLÓGICO ("( ) APTO ao exercício profissional, sem risco
# iminente de dor", "RECOMENDADO para o trabalho marítimo") fechava mal e era lido como psicológico (23/11).
_FIM = re.compile(r"CONCLUSAO ?/ ?CONCLUSION|LAUDO ODONTOLOG|AVALIA\w{0,4}O ODONTOLOG|FICHA DE AVALIA\w* ODONTO"
                  r"|RISCO IMINENTE DE DOR|TRABALHO MARITIMO"
                  r"|^(?:\d+\W*)?(?:ATESTADO DE SAUDE OCUPACIONAL|AUDIOMETR|AVALIACAO AUDIOLOG|ACUIDADE VISUAL|ESPIROMETR|HEMOGRAMA"
                  r"|RADIOGRAF|ELETROCARDIOGRAM|LAUDO DE ELETRO|TESTE ERGOMETRICO|ELETROENCEFALO|FICHA MEDICA|FICHA CLINICA"
                  r"|EXAME CLINICO|GLICEMIA|PARASITOLOG|TOXICOLOG)")
JANELA = 150

_PERGUNTA = re.compile(r"\?|EM CASO DE SIM|QUAL O RESULTADO|RESULTADOS ANTERIORES|MUDANCA DE RISCO|RISCO IMINENTE A MINHA")
_CAIXA_VAZIA = re.compile(r"[\(\[\{]\s*[\)\]\}]\s*[A-Z][A-Z /.,-]{0,60}")
_FORM_BILINGUE = re.compile(r"\bUNFIT\b|/ ?FIT\b|APTO FIT|INAPTO / INAPTO")
_AMBAS = re.compile(r"\bRECOMENDAD\w*\W+NAO RECOMENDAD|NAO RECOMENDAD\w*\W+RECOMENDAD|\bAPTO\W+INAPTO|INAPTO\W+APTO\b"
                    r"|FAVORAVEL\W+DESFAVORAVEL|DESFAVORAVEL\W+FAVORAVEL")
_MARCA = re.compile(r"[\(\[]\s*X\s*[\)\]]\s*([A-Z][A-Z /.,-]{0,60})")

# "No momento, não está apto para o cargo" (21/12/2026): o "APTO" sozinho dava favorável.
_DESFAV = re.compile(r"NAO RECOMENDAD|DESFAVORAV|CONTRA-?INDICAD|NAO INDICAD|\bINAPTO\b"
                     r"|NAO (?:ESTA |SE ENCONTRA |ENCONTRA-SE )?(?:\w+\W+)?APT[OA]\b")
_RESSALVA = re.compile(r"(?<!SEM )RESSALVA|(?<!SEM )RESTRIC|RECOMENDADO COM|APTO COM (?:RECOMENDAC|RESTRIC|RESSALV|ACOMPANHAMENTO)"
                       r"|FAVORAVEL COM|COM ACOMPANHAMENTO|RECOMENDADO MEDIANTE")
# "No momento está NORMAL a exercer a função" (21/12/2026): o modelo do laudo deixa o espaço do parecer em branco e o
# psicólogo escreve "NORMAL" no lugar de "apto".
_NORMAL_PARA_FUNCAO = r"\bESTA (?:ATUALMENTE )?NORMAL (?:A|PARA) (?:O )?EXERC"
_FAV = re.compile(_NORMAL_PARA_FUNCAO + r"|SEM RESSALVAS|SEM RESTRICOES|(?<!NAO )\bRECOMENDAD[OA]\b|(?<!DES)FAVORAVEL|(?<!IN)\bAPTO\b|(?<!NAO )\bINDICAD[OA]\b|ADEQUAD[OA] (?:AO|PARA) (?:O |A )?(?:CARGO|FUNCAO|PERFIL)")
# Frase de resultado (evita "apto" solto em texto corrido que não é parecer).
_CONTEXTO = re.compile(r"^(?:IV\W*)?(?:CONCLUS|PARECER|RESULTADO|SINTESE|DIANTE|DE ACORDO|NO MOMENTO|CONSIDERA|RECOMEND|NAO RECOMEND"
                       r"|APTO|INAPTO|FAVORAV|DESFAVORAV|O COLABORADOR|O AVALIADO|A AVALIADA|ENCONTRA-SE|ESTA APTO|\(\s*X)"
                       r"|CONSIDERAD[OA] APTO|APTO (?:AO|PARA|A EXERCER)|EXERCICIO PROFISSIONAL"
                       r"|ENCONTRA-SE|ESTANDO APT|TORNAM? APT|SE APTO|CONCLUI-SE|CONCLUIMOS|SEM RESSALVAS|ESTA (?:ATUALMENTE )?APTO"
                       r"|" + _NORMAL_PARA_FUNCAO)


def _eh_titulo(l: str, chave: str) -> bool:
    return bool(_TITULO[chave].search(l)) and not _DATA.search(l) and not _NAO_TITULO.search(l) and len(l) <= 90


def _janelas(linhas: list[str], chave: str) -> list[list[str]]:
    out, i = [], 0
    while i < len(linhas):
        if not _eh_titulo(linhas[i], chave):
            i += 1
            continue
        outra = "psicologica" if chave == "psicossocial" else "psicossocial"
        j = i + 1
        while (j < len(linhas) and j - i <= JANELA and not _FIM.search(linhas[j])
               and not _eh_titulo(linhas[j], outra)):  # a outra avaliação tem a sua janela
            j += 1
        out.append(linhas[i:j])
        i = j
    return out


# Opção impressa sozinha na linha ("## APTO" / "## INAPTO"): o par sem marca não decide nada.
_OPCAO_SO = re.compile(r"(?:IN)?APTO|(?:NAO )?RECOMENDADO|(?:DES)?FAVORAVEL")


def _linhas_resultado(jan: list[str]) -> list[tuple[int, str]]:
    sos = [l for l in jan if _OPCAO_SO.fullmatch(l)]
    ambos = any(l.startswith(("IN", "NAO", "DES")) for l in sos) and any(not l.startswith(("IN", "NAO", "DES")) for l in sos)
    return [(k, l) for k, l in enumerate(jan) if k > 0 and not (ambos and _OPCAO_SO.fullmatch(l))]


def _resultado_linha(l: str) -> Optional[str]:
    # Pergunta; opção impressa em branco ("APTO COM RESTRIÇÃO (DEFINA A RESTRIÇÃO):"); "APTO / FIT" bilíngue com OCR torto.
    if _PERGUNTA.search(l) or re.search(r"DEFINA|:\s*$|\b(?:IN)?APTO ?/", l):
        return None
    # Opção sozinha na linha ("NAO RECOMENDADO" impresso no formulário, com o "RECOMENDADO" comido pelo OCR):
    # só vale logo abaixo de "CONCLUSÃO/PARECER/RESULTADO" (regra em _ler/_cabecalho).
    if _OPCAO_SO.fullmatch(l.strip(" .")):
        return None
    marcadas = _MARCA.findall(l)
    if marcadas:
        l = " ".join(marcadas)
    else:
        l = _CAIXA_VAZIA.sub(" ", l)
        if _FORM_BILINGUE.search(l) or _AMBAS.search(l):
            return None
    if not _CONTEXTO.search(l.strip()):
        return None
    if _DESFAV.search(l):
        return "desfavoravel"
    if _RESSALVA.search(l):
        return "favoravel_com_ressalva"
    if _FAV.search(l):
        return "favoravel"
    return None


def _cabecalho(jan: list[str], k: int) -> Optional[str]:
    """"IV - CONCLUSÃO" numa linha e a opção ("RECOMENDADO", "APTO"...) sozinha na seguinte."""
    l = jan[k].strip(" .")
    if not (re.fullmatch(r"(?:NAO )?RECOMENDAD[OA](?: COM RESSALVAS?)?|(?:IN)?APTO|(?:DES)?FAVORAVEL", l)
            and re.search(r"^(?:IV\W*|\d+\W*)?(?:CONCLUS|PARECER|RESULTADO|SINTESE)", jan[k - 1])):
        return None
    # A opção contrária impressa logo abaixo ("CONCLUSÃO / RECOMENDADO / NÃO RECOMENDADO") desfaz.
    seg = jan[k + 1].strip(" .") if k + 1 < len(jan) else ""
    if re.fullmatch(r"(?:NAO )?RECOMENDAD\w?|(?:IN)?APTO\w*|(?:DES)?FAVORAVEL", seg):
        return None
    if l.startswith(("NAO", "IN", "DES")):
        return "desfavoravel"
    return "favoravel_com_ressalva" if "RESSALV" in l else "favoravel"


# Marca de opção: "(X) APTO", "[X] ...", e o X colado pelo OCR ("XAPTO", "X>APTO").
_MARCADA = re.compile(r"^\W*(?:[\(\[\{]\s*[XK]\s*[\)\]\}]|X\W?(?=\s*(?:IN)?AP[TR]O|\s*NAO REC|\s*REC|\s*(?:DES)?FAVOR))\s*")
# Desfavorável sem marca só em frase ("encontra-se inapto", "não está apto", "não recomendado para..."):
# linha que começa pela opção é formulário impresso ("NAO RECOMENDADC", "INAPTO TEMPORARIO", "RECOMENDADONAO RECOMENDADO").
_DESFAV_FRASE = re.compile(r"(?:ENCONTRA-SE|ESTA|CONSIDERAD[OA]|CONCLUI-SE QUE|SE ENCONTRA|FOI CONSIDERAD[OA])\W+(?:\w+\W+){0,4}?"
                           r"(?:INAPTO|NAO APTO|NAO RECOMENDAD|CONTRA-?INDICAD|DESFAVORAV)"
                           r"|NAO (?:ESTA|SE ENCONTRA|ENCONTRA-SE)\W+(?:\w+\W+){0,2}?APT[OA]\b")


# Caixa depois da opção (Holos, 18/12/2026): "ENCONTRA-SE, NO MOMENTO APTO / (X) INAPTO ( ) A EXERCER A FUNCAO". A
# marca é do "APTO" de antes; lido como "(X) INAPTO", todo laudo da Holos saía desfavorável. Só quando a primeira
# opção não tem caixa antes dela (senão é "( ) APTO (X) INAPTO ( ) ...", caixa antes da opção).
_CAIXA_DEPOIS = re.compile(r"(?:^|[^\)\]\}\s])\s*\b(?P<o1>(?:IN)?APTO)\s*[\(\[\{]\s*(?P<m1>X?)\s*[\)\]\}]"
                           r"\s*(?P<o2>(?:IN)?APTO)\s*[\(\[\{]\s*(?P<m2>X?)\s*[\)\]\}]")


def _caixa_depois_da_opcao(jan: list[str]) -> Optional[str]:
    m = _CAIXA_DEPOIS.search(" ".join(jan[1:]))
    if not m or m.group("o1") == m.group("o2") or bool(m.group("m1")) == bool(m.group("m2")):
        return None
    marcada = m.group("o1") if m.group("m1") else m.group("o2")
    return "desfavoravel" if marcada == "INAPTO" else "favoravel"


def _resultados_janela(jan: list[str]) -> list[str]:
    depois = _caixa_depois_da_opcao(jan)
    if depois:
        return [depois]
    marcadas = [(k, l) for k, l in enumerate(jan) if k > 0 and _MARCADA.match(l)]
    if marcadas:
        out = []
        for _, l in marcadas:
            l = _MARCADA.sub("", l, count=1).replace("APRO ", "APTO ")
            # Só o texto da opção marcada: corta na próxima caixa/opção ("(X)APTO ( )INAPTO ( )APTO COM RESTRIÇÕES",
            # "XRECOMENDADO RECOMEN NAO RECOMENDADO").
            corte = re.search(r"[\(\[\{]|\bNAO RECOMEND|\bINAPTO|\bRECOMEN\b|\bAPTO COM", l[3:])
            if corte:
                l = l[:3 + corte.start()]
            r = (_DESFAV.search(l) and "desfavoravel") or (_RESSALVA.search(l) and "favoravel_com_ressalva") \
                or (_FAV.search(l) and "favoravel")
            if r:
                out.append(r)
        return out
    out = []
    for k, l in _linhas_resultado(jan):
        r = _resultado_linha(l) or _cabecalho(jan, k)
        if r == "desfavoravel" and not (_DESFAV_FRASE.search(l) or _cabecalho(jan, k)):
            continue
        if r == "favoravel_com_ressalva" and re.match(r"\W*APTO COM", l) and not _cabecalho(jan, k):
            continue  # "APTO COM RECOMENDAÇÕES" impresso na lista de opções
        if r:
            out.append(r)
    return out


# Conclusão em frase corrida, quebrada em várias linhas (21/12/2026): "...mostrando-se, neste" / "momento, APTO,
# conforme a finalidade do exame", "o examinado apresenta perfil psicológico adequado para o" / "cargo". Só quando
# nenhuma linha decidiu: o parágrafo que começa no rótulo da conclusão (ou numa abertura de conclusão) é lido junto.
_ABRE_PARAGRAFO = re.compile(r"^(?:[IVX]+|\d+)?\W*(?:CONCLUS\w*|PARECER\b|SINTESE\b|ANALISE:|COM BASE NOS RESULTADOS"
                             r"|DIANTE D[OA]S? (?:EXPOSTO|RESULTADOS|DADOS)|CONCLUI-SE|DESSA FORMA|PORTANTO)")
# Assinatura, data e outro bloco do laudo encerram o parágrafo.
_FECHA_PARAGRAFO = re.compile(r"\bCRP\b|\bCRM\b|PSICOLOG[OA]\b|ASSINATURA|ASSINO|^\d{1,2}\W+\d{1,2}\W+\d{2,4}|^(?:[IVX]+|\d+)\W+[A-Z]"
                              r"|^(?:OBSERVAC|RECOMENDACOES|ENCAMINHAMENTO)")
_PARAGRAFO_FAV = re.compile(
    r"(?<!IN)\bAPT[OA]\b|PERFIL (?:PSICOLOGICO |PSICOSSOCIAL )?ADEQUADO|ADEQUAD[OA] (?:AO|PARA|A) (?:O |A )?"
    r"(?:CARGO|FUNCAO|PERFIL|ATIVIDADE|EXERCICIO)|\bINDICAD[OA] PARA (?:EXERCER|O DESEMPENHO|A FUNCAO|O CARGO)"
    r"|NAO APRESENTA (?:NENHUM|QUALQUER) (?:TRANSTORNO|INDICATIVO|ALTERAC)|NAO FORAM (?:OBSERVAD|IDENTIFICAD|EVIDENCIAD)\w* "
    r"(?:INDICATIVOS|INDICIOS|SINAIS|ALTERAC)|NAO REVELA TRACOS PATOLOGICOS|POSSUI CONDICOES PSICO\w* (?:DE|PARA)"
    r"|SATISFATORIAS CONDICOES DE SAUDE MENTAL|CONDICOES (?:PSICOLOGICAS |EMOCIONAIS )?FAVORAVEIS"
    r"|(?<!DES)FAVORAVEL\b|(?<!NAO )\bRECOMENDAD[OA]\b")
_PARAGRAFO_DESFAV = re.compile(r"\bINAPT[OA]\b|NAO (?:ESTA )?APT[OA]\b|NAO RECOMENDAD|DESFAVORAV|CONTRA-?INDICAD"
                               r"|NAO (?:ESTA )?INDICAD[OA] PARA")
LINHAS_PARAGRAFO = 8


def _paragrafos(jan: list[str]) -> list[str]:
    out = []
    for k in range(1, len(jan)):
        if not _ABRE_PARAGRAFO.match(jan[k]) or _PERGUNTA.search(jan[k]):
            continue
        partes = [jan[k]]
        for l in jan[k + 1:k + 1 + LINHAS_PARAGRAFO]:
            if _FECHA_PARAGRAFO.search(l) or _ABRE_PARAGRAFO.match(l) or _FIM.search(l):
                break
            partes.append(l)
        out.append(" ".join(partes))
    return out


def _resultado_paragrafo(p: str) -> Optional[str]:
    # Formulário ("PARECER: [ ] APTO [ ] INAPTO", "( ) INAPTO a exercer a função"): a marca é lida por
    # `_resultados_janela`; aqui, opção impressa não decide nada.
    if (_PERGUNTA.search(p) or _AMBAS.search(p) or _FORM_BILINGUE.search(p)
            or re.search(r"[\(\[\{][^\)\]\}A-Z]{0,3}[A-Z]?\s*[\)\]\}]|\[\s*(?:IN)?APTO", p)):
        return None
    desfav, fav = _PARAGRAFO_DESFAV.search(p), _PARAGRAFO_FAV.search(_PARAGRAFO_DESFAV.sub(" ", p))
    if desfav and fav:
        return None
    if desfav:
        return "desfavoravel"
    if fav:
        return "favoravel_com_ressalva" if _RESSALVA.search(p) else "favoravel"
    return None


def _vistos(janelas: list[list[str]]) -> set[str]:
    """As conclusões achadas nas janelas: por linha e, quando nenhuma linha decide, por parágrafo."""
    vistos = set()
    for jan in janelas:
        for r in _resultados_janela(jan):
            vistos.add(r)
    if not vistos:
        for jan in janelas:
            for p in _paragrafos(jan):
                if (r := _resultado_paragrafo(p)):
                    vistos.add(r)
    return vistos


def _em_conflito(vistos: set[str]) -> bool:
    return "desfavoravel" in vistos and bool(vistos & {"favoravel", "favoravel_com_ressalva"})


def _conclusoes(linhas: list[str], chave: str) -> set[str]:
    """As conclusões do laudo pedido. "Laudo psicológico de avaliação psicossocial" serve de título para as duas
    avaliações: com um laudo só da psicológica no mesmo PDF, ele fica para a psicossocial. Somados, o "Não
    recomendado" de um e o "Apto" do outro se anulavam (22/12/2026)."""
    janelas = _janelas(linhas, chave)
    vistos = _vistos(janelas)
    if chave == "psicologica" and _em_conflito(vistos):
        proprias = _vistos([j for j in janelas if not _TITULO["psicossocial"].search(j[0])])
        return proprias or vistos
    return vistos


def em_conflito(texto_entrada: str, chave: str) -> bool:
    """O laudo pedido tem conclusão favorável e desfavorável: existe e não foi decidido, então o resultado da outra
    avaliação não pode valer por ele."""
    linhas = [n for n in (_norm(l) for l in (texto_entrada or "").splitlines()) if n]
    return _em_conflito(_conclusoes(linhas, chave))


def _ler(linhas: list[str], chave: str) -> Optional[str]:
    vistos = _conclusoes(linhas, chave)
    # Favorável e desfavorável explícitos no mesmo laudo: marca de formulário perdida/deslocada no OCR
    # ("APTO(A) para a ocupação" / "INAPTO(A) para o risco"; "RECOMENDADO" + "(X) INAPTO"). Não decide.
    if _em_conflito(vistos):
        return None
    for r in ("desfavoravel", "favoravel_com_ressalva", "favoravel"):
        if r in vistos:
            return r
    return None


def ler(texto_entrada: str) -> dict[str, Optional[str]]:
    linhas = [n for n in (_norm(l) for l in (texto_entrada or "").splitlines()) if n]
    return {"psicossocial": _ler(linhas, "psicossocial"), "psicologica": _ler(linhas, "psicologica")}


def debug_resultados(texto_entrada: str) -> list[tuple[str, str]]:
    """Só as linhas que decidiram (para conferência), nunca o corpo do laudo."""
    linhas = [n for n in (_norm(l) for l in (texto_entrada or "").splitlines()) if n]
    out = []
    for chave in ("psicologica", "psicossocial"):
        for jan in _janelas(linhas, chave):
            marcadas = [l for k, l in enumerate(jan) if k > 0 and _MARCADA.match(l)]
            linhas_r = marcadas or [l for _, l in _linhas_resultado(jan)]
            for r, l in zip(_resultados_janela(jan), linhas_r):
                out.append((chave, f"{r}: {l[:90]}"))
    return out
