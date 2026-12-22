"""
Limiares tonais de via aérea do laudo de audiometria, por orelha e por frequência, lidos no texto do OCR.

Vistoria de 18/12/2026 (10.069 documentos de 01/11 a 14/12): a tabela de limiares sai legível em 31% das audiometrias,
de 67 clínicas; em 64% o audiograma é só gráfico e o OCR devolve o eixo, não os pontos (ali não há o que ler). Onde a
tabela existe, "algum limiar acima de 25 dB" bate com a conclusão escrita em 97,6% dos laudos.

Formatos que o Textract entrega (cada número numa linha):

    Limiares Tonais Orelha Direita        Audiometria - Valores
    kHz                                   125 / 250 / 500 / ... / 8000      (11 frequências)
    .25 / .50 / 1 / 2 / 3 / 4 / 6 / 8     Dir
    ## V.A.                               Aérea
    20 / 20 / 20 / 15 / 15 / 20 / 20 / 15 15 / 10 / 10 / 10 / 10 / 35 / 40 / 50   (8 valores)

    Salud (duas tabelas lado a lado, OD à esquerda e OE à direita, com o rótulo "ÓSSEA AÉREA" girado):
    kHz / 0,25 / ... / 8 / kHz / 0,25 / ... / 8 / ## ÓSSEA AÉREA / ## dB / 15 / 10 / ... / ## dB / 10 / 5 / ...

Regras:
1. A coluna de limiares começa num rótulo de via aérea (V.A., VA, VIA AÉREA, AÉREA, OD/OE, DIR/ESQ) e tem de 6 a 11
   valores em dB, múltiplos de 5, de -10 a 120. Fora disso não é a tabela (a acuidade, por exemplo, é 20/20). O rótulo
   "dB" sozinho vale sob cabeçalho de 6 ou mais frequências; a via óssea tem 5, de 0,5 a 4 kHz (Salud: 86 laudos de
   01/11 a 14/12 que não eram lidos; o "ÓSSEA AÉREA" girado muda de lugar e o OCR o corrompe; 18/12/2026).
2. Só vale com o cabeçalho de frequências logo acima (até 40 linhas): sem ele, números soltos não viram limiar.
3. A orelha vem do rótulo ("V.A. OD") ou do último DIREITA/ESQUERDA/OD/OE/DIR/ESQ acima. Com layout, a posição
   decide em dois casos: o último título acima tem o da outra orelha ao lado, na mesma altura ("Medição Orelha
   Direita | Medição Orelha Esquerda"), e vale o dos dois mais perto na horizontal; ou não há título acima, e vale o
   título "OUVIDO/ORELHA DIREITO(A)/ESQUERDO(A)" da página mais perto, só com o rótulo "dB" (Salud: numa tabela
   empilhada, os títulos dos gráficos levavam a linha da OD para OE). Sem nada disso, a tabela fica sem
   orelha (não se supõe a ordem).
4. Frequência de cada valor: com o mesmo número de valores e de frequências, na ordem. Com menos valores (o SOC omite
   a 0,25 kHz em 28% dos laudos; a tabela de 11 frequências traz 8 valores), pela posição na página, quando há layout:
   o deslocamento que alinha os valores às frequências com a menor variação. Sem layout ou sem alinhamento claro, os
   valores ficam sem frequência (o pior limiar e o "acima de 25 dB" continuam valendo).
5. Sem tabela, vale a grade em que cada valor fica embaixo do próprio rótulo ("OD 250 VA", "OE 1000" / "VA"), que o OCR
   entrega com os números longe dos rótulos (Cisviver, 22/12/2026). Só com layout: a posição na página é o que liga o valor à frequência.
6. Alterado: algum limiar acima de 25 dB (Lloyd & Kaplan, NR-7). Uma tabela por orelha: a primeira (as repetidas de
   laudo em duas páginas são a mesma).
"""
from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Optional

from app.services import layout_ocr

LIMITE_NORMAL_DB = 25

_ROTULO_VA = re.compile(
    r"^(?:V\.? ?A\.?|VIA AEREA|AEREA|V\. ?AEREA)(?:\s*[:\-]?\s*(OD|OE|DIREITA|ESQUERDA|DIR|ESQ))?\.?:?$"
    r"|^(OD|OE|O\.D\.?|O\.E\.?|DIR|ESQ|DIREITA|ESQUERDA)\.?:?$"
)
_ORELHA = re.compile(r"ORELHA DIREITA|ORELHA ESQUERDA|OUVIDO DIREITO|OUVIDO ESQUERDO|\bO\.? ?D\b|\bO\.? ?E\b|\bDIR\b|\bESQ\b"
                     r"|\bDIREITA\b|\bESQUERDA\b")
# Frequência em kHz (".25", "25.", "0,5", "1K", "8") ou em Hz ("125", "8000").
_KHZ = {".25": 0.25, "25.": 0.25, "0.25": 0.25, ".50": 0.5, ".5": 0.5, "50.": 0.5, "0.5": 0.5, ".75": 0.75,
        "0.75": 0.75, "1": 1, "1K": 1, "1.5": 1.5, "1.5K": 1.5, "2": 2, "2K": 2, "3": 3, "3K": 3, "4": 4, "4K": 4,
        "6": 6, "6K": 6, "8": 8, "8K": 8}
_HZ = {"125": 0.125, "250": 0.25, "500": 0.5, "750": 0.75, "1000": 1, "1500": 1.5, "2000": 2, "3000": 3,
       "4000": 4, "6000": 6, "8000": 8}
_TITULO_ORELHA = re.compile(r"(?:ORELHA|OUVIDO) (DIREIT[OA]|ESQUERD[OA])")
# Rótulo girado ao lado da tabela da Salud, que o OCR põe em qualquer ponto do cabeçalho: conta como linha vazia.
_ROTULO_GIRADO = re.compile(r"^(?:OSSEA|AEREA|OSSEA AEREA|AEREA OSSEA)$")
_UNIDADE_FREQ = re.compile(r"^(?:K ?HZ|HZ|FREQ\w*(?: \(?K?HZ\)?)?)$")
_NUMERO_DB = re.compile(r"^-?\d{1,3}$")
JANELA_CABECALHO = 40
# Distância horizontal mínima entre os títulos das orelhas, em fração da largura da página, para as tabelas
# contarem como lado a lado.
SEPARACAO_TITULOS = 0.2


@dataclass
class Limiares:
    lado: Optional[str]  # "OD" | "OE" | None
    valores: list[int]
    # kHz de cada valor, na ordem; None quando não deu para ligar valor e frequência.
    frequencias: Optional[list[float]]
    # Índices das linhas do markdown com os valores (para a posição no PDF).
    linhas: list[int] = field(default_factory=list)

    @property
    def pior(self) -> int:
        return max(self.valores)

    @property
    def alterado(self) -> bool:
        return self.pior > LIMITE_NORMAL_DB

    def acima(self) -> list[tuple[Optional[float], int]]:
        """(kHz, dB) dos limiares acima de 25 dB."""
        freqs = self.frequencias or [None] * len(self.valores)
        return [(f, v) for f, v in zip(freqs, self.valores) if v > LIMITE_NORMAL_DB]


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().upper()
    t = re.sub(r"\s+", " ", t).strip().lstrip("#*| ").strip()
    return t.replace(",", ".")


def _lado(texto: str) -> Optional[str]:
    if re.search(r"ESQ|\bOE\b|O\.E", texto):
        return "OE"
    if re.search(r"DIR|\bOD\b|O\.D", texto):
        return "OD"
    return None


def _frequencia(token: str) -> Optional[float]:
    return _HZ.get(token) or _KHZ.get(token)


def _cabecalho(linhas: list[str], fim: int, inicio: int) -> Optional[tuple[list[float], list[int]]]:
    """O cabeçalho de frequências mais perto acima de `fim` (sem passar de `inicio`): (kHz, índices das linhas).
    Precisa de 5+ frequências crescentes seguidas (uma por linha ou várias na mesma linha)."""
    i = fim - 1
    while i >= inicio:
        if _frequencia_da_linha(linhas[i]) is None:
            i -= 1
            continue
        # Achou o fim de um cabeçalho: volta até o começo dele.
        j = i
        while j - 1 >= inicio and (_frequencia_da_linha(linhas[j - 1]) is not None or not linhas[j - 1]
                                   or _ROTULO_GIRADO.match(linhas[j - 1])):
            j -= 1
        freqs, idx = [], []
        for k in range(j, i + 1):
            fs = _frequencia_da_linha(linhas[k])
            if fs:
                freqs.extend(fs)
                idx.extend([k] * len(fs))
        if len(freqs) >= 5 and all(a < b for a, b in zip(freqs, freqs[1:])):
            return freqs, idx
        i = j - 1
    return None


def _frequencia_da_linha(linha: str) -> Optional[list[float]]:
    """As frequências da linha ("1", "KHZ .25 .50 1 2", "125 250"); None quando a linha tem outra coisa."""
    tokens = [t for t in linha.split() if not _UNIDADE_FREQ.match(t)]
    if not tokens:
        return None
    fs = [_frequencia(t) for t in tokens]
    return fs if all(f is not None for f in fs) else None


def _valores(linhas: list[str], i: int, resto: str) -> tuple[list[int], list[int]]:
    """Os limiares depois do rótulo: na mesma linha ("V.A. 25 15 5 ...") ou um por linha, pulando linhas vazias."""
    if resto:
        toks = resto.split()
        if toks and all(_NUMERO_DB.match(t) for t in toks):
            return [int(t) for t in toks], [i] * len(toks)
        return [], []
    vals, idx = [], []
    j = i + 1
    while j < len(linhas) and len(vals) <= 11:
        t = linhas[j]
        if not t:
            j += 1
            continue
        if not _NUMERO_DB.match(t):
            break
        vals.append(int(t))
        idx.append(j)
        j += 1
    return vals, idx


def _anterior(linhas: list[str], i: int) -> str:
    """A linha não vazia antes de `i`."""
    return next((linhas[k] for k in range(i - 1, -1, -1) if linhas[k]), "")


def _eh_eixo(vals: list[int]) -> bool:
    """A escala do audiograma lida como valores: começa em -10 e só sobe de 10 em 10, às vezes repetida
    ("-10 -10 0 0 10 10 20 20 30 30": os eixos dos dois gráficos da Salud, intercalados)."""
    return vals[0] == -10 and all(b - a in (0, 10) for a, b in zip(vals, vals[1:]))


def _centro_x(linha) -> float:
    x, _, w, _ = linha.caixa
    return x + w / 2


def _alinhar_pela_posicao(freqs: list[float], idx_freqs: list[int], idx_vals: list[int],
                          por_indice: dict) -> Optional[list[float]]:
    """A frequência de cada valor quando há menos valores que frequências: o deslocamento que alinha as colunas com a
    menor variação de x. None sem posição de alguma linha, com valores e frequências na mesma linha ou sem um
    alinhamento claramente melhor."""
    if len(set(idx_freqs)) != len(idx_freqs) or len(set(idx_vals)) != len(idx_vals):
        return None
    lf = [por_indice.get(k) for k in idx_freqs]
    lv = [por_indice.get(k) for k in idx_vals]
    if any(l is None for l in lf + lv) or len({l.pagina for l in lf + lv}) != 1:
        return None
    xf, xv = [_centro_x(l) for l in lf], [_centro_x(l) for l in lv]
    passo = statistics.median(b - a for a, b in zip(xf, xf[1:]))
    if passo <= 0:
        return None
    # Com as colunas igualmente espaçadas, todo deslocamento tem a mesma variação: decide a distância média entre o
    # valor e a frequência. No SOC o valor fica ~0,4 coluna à esquerda da frequência dele (8 valores para 8
    # frequências); com 7, o deslocamento 1 (sem 0,25 kHz) dá ~0,4 e o 0 (sem 8 kHz) ~0,6 (vistoria de 18/12/2026).
    opcoes = []
    for k in range(len(xf) - len(xv) + 1):
        difs = [v - xf[i + k] for i, v in enumerate(xv)]
        opcoes.append((abs(statistics.fmean(difs)), statistics.pstdev(difs), k))
    opcoes.sort()
    distancia, desvio, k = opcoes[0]
    # As colunas precisam casar (desvio pequeno), o valor ficar a menos de meia coluna da frequência e a 2ª opção
    # ficar claramente mais longe.
    if desvio > 0.15 * passo or distancia >= 0.5 * passo:
        return None
    if len(opcoes) > 1 and opcoes[1][0] - distancia < 0.1 * passo:
        return None
    return freqs[k:k + len(xv)]


def _lado_pelo_texto(linhas: list[str], i: int, por_indice: dict) -> tuple[Optional[str], Optional[dict[str, int]]]:
    """(orelha, títulos lado a lado): o último DIREITA/ESQUERDA/OD/OE/DIR/ESQ acima da tabela. Quando a outra orelha
    está até 2 linhas acima, na mesma altura da página e longe na horizontal, os dois títulos estão lado a lado
    ("Medição Orelha Direita | Medição Orelha Esquerda") e o último acima da tabela da esquerda é o da direita: volta
    {orelha: linha} dos dois, para a posição decidir (`_lado_pela_posicao`)."""
    for k in range(i - 1, max(-1, i - 30), -1):
        achados = _ORELHA.findall(linhas[k])
        if not achados:
            continue
        lado = _lado(achados[-1])
        for j in range(k - 1, max(-1, k - 3), -1):
            outros = [_lado(a) for a in _ORELHA.findall(linhas[j])]
            if lado is None or not outros or outros[-1] in (None, lado):
                continue
            lk, lj = por_indice.get(k), por_indice.get(j)
            if (lk and lj and lk.pagina == lj.pagina and abs(lk.caixa[1] - lj.caixa[1]) < max(lk.caixa[3], lj.caixa[3])
                    and abs(_centro_x(lk) - _centro_x(lj)) >= SEPARACAO_TITULOS * layout_ocr.ESCALA):
                return lado, {lado: k, outros[-1]: j}
        return lado, None
    return None, None


def _titulos_da_pagina(idx_vals: list[int], linhas: list[str], por_indice: dict) -> Optional[dict[str, int]]:
    """O primeiro título "OUVIDO/ORELHA DIREITO/ESQUERDO" de cada orelha na página da tabela (Salud: os títulos dos
    gráficos, longe da tabela)."""
    l0 = por_indice.get(idx_vals[0])
    if l0 is None:
        return None
    titulos: dict[str, int] = {}
    for k, l in sorted(por_indice.items()):
        m = _TITULO_ORELHA.search(linhas[k]) if l.pagina == l0.pagina and k < len(linhas) else None
        if m:
            titulos.setdefault(_lado(m.group(1)), k)
    return titulos if set(titulos) == {"OD", "OE"} else None


def _lado_pela_posicao(idx_vals: list[int], titulos: Optional[dict[str, int]], por_indice: dict) -> Optional[str]:
    """A orelha do título mais perto, na horizontal, do meio da coluna de valores. Só com os dois títulos na página da
    tabela e separados na horizontal (empilhados, com o mesmo x, não dizem nada).

    Decide quando o texto não diz (Salud) ou tem os títulos lado a lado: aí a OD saía como OE (12 laudos de 01/11 a
    14/12; 18/12/2026). Na frente do texto em todos os casos, errava 249 laudos em que o texto acertava."""
    if not titulos:
        return None
    lv = [por_indice.get(k) for k in idx_vals]
    lt = {lado: por_indice.get(k) for lado, k in titulos.items()}
    if any(l is None for l in lv + list(lt.values())) or len({l.pagina for l in lv + list(lt.values())}) != 1:
        return None
    xs = {lado: _centro_x(l) for lado, l in lt.items()}
    if abs(xs["OD"] - xs["OE"]) < SEPARACAO_TITULOS * layout_ocr.ESCALA:
        return None
    meio = statistics.fmean(_centro_x(l) for l in lv)
    return min(xs, key=lambda lado: abs(xs[lado] - meio))


_ROTULO_GRADE = re.compile(r"^(OD|OE) (\d{3,4})( VA)?$")
MIN_FREQUENCIAS_GRADE = 6


def _embaixo(alvo, candidatas: list, distancia: float):
    """A linha logo abaixo de `alvo`, na mesma página e alinhada à esquerda com ela; None se não houver."""
    x, y, _, h = alvo.caixa
    perto = [l for l in candidatas if l.pagina == alvo.pagina and abs(l.caixa[0] - x) <= 0.015 * layout_ocr.ESCALA
             and 0 < l.caixa[1] - y <= distancia * h]
    return min(perto, key=lambda l: l.caixa[1], default=None)


def _pela_grade(linhas: list[str], por_indice: dict) -> list[Limiares]:
    """Os limiares da grade de rótulos (regra 5), por orelha. Orelha com menos de 6 frequências fica de fora."""
    rotulos = [(por_indice[k], m) for k in por_indice if k < len(linhas) and (m := _ROTULO_GRADE.match(linhas[k]))]
    if len(rotulos) < MIN_FREQUENCIAS_GRADE:
        return []
    numeros = [l for k, l in por_indice.items() if k < len(linhas) and _NUMERO_DB.match(linhas[k])]
    vas = [l for k, l in por_indice.items() if k < len(linhas) and linhas[k] == "VA"]
    achados: dict[str, dict[float, Any]] = {}
    for rotulo, m in rotulos:
        khz = _HZ.get(m.group(2))
        topo = rotulo if m.group(3) else _embaixo(rotulo, vas, 3)
        valor = _embaixo(topo, numeros, 3) if topo is not None and khz is not None else None
        if valor is not None:
            achados.setdefault(m.group(1), {}).setdefault(khz, valor)
    out = []
    for lado, por_khz in sorted(achados.items()):
        freqs = sorted(por_khz)
        vals = [int(linhas[por_khz[f].linha_markdown]) for f in freqs]
        if (len(freqs) >= MIN_FREQUENCIAS_GRADE and len({l.pagina for l in por_khz.values()}) == 1
                and all(v % 5 == 0 and -10 <= v <= 120 for v in vals)):
            out.append(Limiares(lado=lado, valores=vals, frequencias=freqs,
                                linhas=[por_khz[f].linha_markdown for f in freqs]))
    return out


def ler(markdown: str, linhas_layout: Optional[list] = None) -> list[Limiares]:
    """Uma tabela de limiares por orelha (a primeira de cada), na ordem do laudo."""
    brutas = (markdown or "").split("\n")
    linhas = [_norm(l) for l in brutas]
    por_indice = {l.linha_markdown: l for l in linhas_layout or []}
    achadas: list[Limiares] = []
    vistos: set[tuple] = set()
    for i, linha in enumerate(linhas):
        m = re.match(r"^(V\.? ?A\.?|VIA AEREA|AEREA)\s+(-?\d{1,3}(?:\s+-?\d{1,3}){5,10})$", linha)
        if m:
            rotulo, resto = m.group(1), m.group(2)
        elif _ROTULO_VA.match(linha) or linha == "DB":
            rotulo, resto = linha, ""
        else:
            continue
        vals, idx_vals = _valores(linhas, i, resto)
        if not (6 <= len(vals) <= 11) or not all(v % 5 == 0 and -10 <= v <= 120 for v in vals):
            continue
        cab = _cabecalho(linhas, i, max(0, i - JANELA_CABECALHO))
        if cab is None:
            continue
        freqs, idx_freqs = cab
        if len(freqs) < len(vals):
            continue
        # "dB" sozinho: só sob cabeçalho de 6+ frequências. A via óssea vai de 0,5 a 4 kHz (5 colunas). Dois "dB"
        # seguidos são os títulos dos eixos dos dois gráficos da Salud, e o que vem depois é o eixo.
        if rotulo == "DB" and (len(freqs) < 6 or _anterior(linhas, i) == "DB"):
            continue
        if _eh_eixo(vals):
            continue
        if len(freqs) == len(vals):
            mapeadas: Optional[list[float]] = freqs
        else:
            mapeadas = _alinhar_pela_posicao(freqs, idx_freqs, idx_vals, por_indice) if por_indice else None
        lado = None if rotulo == "DB" else _lado(rotulo)
        if lado is None:
            lado, lado_a_lado = _lado_pelo_texto(linhas, i, por_indice)
            if lado_a_lado:
                lado = _lado_pela_posicao(idx_vals, lado_a_lado, por_indice) or lado
            elif lado is None and rotulo == "DB" and por_indice:
                lado = _lado_pela_posicao(idx_vals, _titulos_da_pagina(idx_vals, linhas, por_indice), por_indice)
        chave = (lado, tuple(vals))
        if chave in vistos or (lado is not None and any(a.lado == lado for a in achadas)):
            continue
        vistos.add(chave)
        achadas.append(Limiares(lado=lado, valores=vals, frequencias=mapeadas, linhas=idx_vals))
    return achadas or _pela_grade(linhas, por_indice)


def texto_frequencia(khz: float) -> str:
    """0.25 → "0,25 kHz"; 4 → "4 kHz"."""
    return f"{khz:g}".replace(".", ",") + " kHz"
