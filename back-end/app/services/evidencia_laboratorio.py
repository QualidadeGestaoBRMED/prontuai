"""
Evidência de resultado para exame de LABORATÓRIO dado como encontrado.

O erro medido: a comparação dá como encontrado um exame cujo nome só aparece na
lista "Procedimentos realizados / Exames complementares" do ASO, sem o laudo. O
markdown traz só `## URÉIA 15/10/2026` e Ureia sai encontrada — a varredura
aceitava a DATA como se fosse valor de resultado.

Para laboratório o laudo tem forma estável: o resultado vem perto do nome do
analito, com unidade ("UREIA ... 32 mg/dL") ou com o rótulo do laudo
("RESULTADO 93", "VALORES DE REFERÊNCIA"). Esta regra procura isso, depois de
APAGAR as datas da janela, e devolve:

  "com_resultado"  alguma ocorrência do nome tem resultado logo depois;
  "so_lista"       o nome aparece, mas nenhuma ocorrência tem resultado;
  None             o nome nem aparece no texto: a regra não opina.

O exame pedido que fica "so_lista" vira faltante ("Não encontrado" na tela), e o que
o BRNET nem pediu sai da comparação: ver `resolver_so_lista`. Até 23/12/2026 era só um
selo ("Só na lista do ASO"), que avisava o revisor sem mudar a decisão. Não chama API e
não envia dado a ninguém; roda sobre o markdown local.

Medido por replay no texto gravado da cópia de produção de 22/10/2026, contra o
modal de feedback: pega 7 de 7 exames de laboratório que o revisor marcou "Não
estava" (ENCONTRADO_INCORRETO) e sela à toa 63 exames em 40 de 545 documentos
aprovados corretamente. Mexer nas listas ou na janela sem medir de novo muda
esses números — `scripts/replay_evidencia_laboratorio.py` refaz a conta.
"""
from __future__ import annotations

import os
import re
import unicodedata
from bisect import bisect_right
from typing import Any, Callable, Iterable, Optional

from app.services import regras_identificacao

# Desliga a regra sem deploy de código: EVIDENCIA_LABORATORIO=false.
HABILITADA = os.getenv("EVIDENCIA_LABORATORIO", "true").strip().lower() not in ("0", "false", "nao", "no")

SO_LISTA = "so_lista"
COM_RESULTADO = "com_resultado"
# Justificativa do exame pedido que só está na lista, no lugar da frase da comparação.
JUSTIFICATIVA_SO_LISTA = (
    "O nome do exame só aparece na lista de procedimentos do ASO ou da guia; nenhum "
    "resultado foi encontrado no PDF."
)

# Caracteres do texto normalizado olhados depois de cada ocorrência do nome. O
# laudo de laboratório põe o resultado na mesma linha ou na seguinte; 250 cobre a
# tabela "EXAME / RESULTADO / UNIDADE / REFERÊNCIA" do OCR sem alcançar o exame
# vizinho na maioria dos laudos.
JANELA_RESULTADO = 250
LIMITE_LINHA_ORIGEM = 160
# Termo com menos de 3 caracteres casa por acidente em texto corrido.
MIN_TERMO = 3

# ---------------------------------------------------------------------------
# Quem é laboratório
# ---------------------------------------------------------------------------

# Quem é laboratório e os outros nomes com que o laudo imprime o analito vêm do
# Catálogo de Exames (`regras_identificacao`, papéis `laboratorio` e
# `termos_extras`). Os padrões casam no nome normalizado por `normalizar` daqui.

# ---------------------------------------------------------------------------
# O que é resultado
# ---------------------------------------------------------------------------

# Datas saem da janela antes de procurar resultado: "UREIA 15/10/2026" não pode
# virar "15" seguido de unidade nem número solto.
_DATA = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{1,2}/\d{2,4}\b")
# O texto normalizado só tem A-Z, 0-9, "/" e espaço. O "%" vira a palavra PCT em
# `normalizar`, senão o "5,6%" da hemoglobina glicada não seria resultado.
_RESULTADO = re.compile(
    r"RESULTADO\s+\d|VALOR(ES)? DE REFERENCIA|\bINDETECTAVEL\b|\bNAO DETECTAD[AO]\b"
    r"|\d+([.,]\d+)?\s*(MILHOES|MIL/MM3|/MM3|/UL|UI/ML|UI ML|MUI/L|UUI/ML|PUI/ML|UI|MG/DL|MG DL"
    r"|G/DL|G DL|U/L|U L|UI/L|MUI|NG/ML|NG ML|UG/DL|UG DL|%|MM3|MIL|MMOL|MEQ|PG|FL|UG/G|MG/G|PCT"
    r"|MG/L|UG/L|MCG/(?:L|G|DL)|MICROUI/ML)\b"
)

# Laudo liberado antes do resultado: o que vem depois é do exame seguinte (22/12/2026).
_EM_ANDAMENTO = re.compile(r"\bEM ANDAMENTO\b.*")

_CPF = re.compile(r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)")


def normalizar(texto: str) -> str:
    """Sem acento, maiúsculo, só A-Z, 0-9 e "/" (para as unidades), espaço simples.
    O "%" vira " PCT " e o "µ" vira "U" ("224 µg/g") para continuarem contando como unidade."""
    texto = re.sub("[\u00b5\u03bc]", "u", texto or "")
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().upper()
    texto = texto.replace("%", " PCT ")
    return re.sub(r"[^A-Z0-9/]+", " ", texto).strip()


def chave_catalogo(texto: str) -> str:
    """Nome no formato de `name_normalized` do catálogo (sem a "/")."""
    return re.sub(r"\s+", " ", normalizar(texto).replace("/", " ")).strip()


def eh_laboratorio(exame: str) -> bool:
    nome = normalizar(exame)
    return any(r.casa_nome(nome) for r in regras_identificacao.regras(regras_identificacao.LABORATORIO))


def termos_do_exame(exame: str, sinonimos: Iterable[str] = ()) -> set[str]:
    """
    Termos de busca: o nome do BRNET, o nome sem parênteses, cada parte entre
    parênteses, as variações do catálogo e os termos extras do catálogo (papel
    `termos_extras`).
    """
    nome = normalizar(exame)
    termos = {nome, normalizar(re.sub(r"\(.*?\)", "", exame or ""))}
    termos |= {normalizar(p) for p in re.findall(r"\((.*?)\)", exame or "")}
    termos |= {normalizar(s) for s in sinonimos}
    for regra in regras_identificacao.do_nome(regras_identificacao.TERMOS_EXTRAS, nome):
        termos |= set(regra.parametros["termos"])
    return {t for t in termos if len(t) >= MIN_TERMO}


def termos_do_item(exame: str, sinonimos_de: Callable[[str], Iterable[str]] = lambda _chave: ()) -> set[str]:
    """Os termos do exame com as variações do catálogo, pela chave com e sem parênteses."""
    chaves = {chave_catalogo(exame), chave_catalogo(re.sub(r"\(.*?\)", "", exame))}
    sinonimos: set[str] = set()
    for chave in chaves:
        sinonimos |= set(sinonimos_de(chave) or ())
    return termos_do_exame(exame, sinonimos)


def mascarar_linha(linha: str) -> str:
    """Linha do markdown pronta para gravar: CPF mascarado, no máximo 160 caracteres."""
    linha = _CPF.sub("***.***.***-**", re.sub(r"\s+", " ", linha or "").strip())
    return linha[:LIMITE_LINHA_ORIGEM]


class MarkdownIndexado:
    """
    O markdown normalizado inteiro, com o mapa de volta para a linha crua.

    Normalizar linha a linha e juntar com espaço dá o mesmo texto que normalizar
    o documento de uma vez (quebra de linha também vira espaço), e permite saber
    de que linha veio cada ocorrência. Montado uma vez por documento.
    """

    def __init__(self, markdown: str):
        partes: list[str] = []
        self._inicios: list[int] = []
        self._linhas: list[str] = []
        posicao = 0
        for crua in (markdown or "").splitlines():
            norm = normalizar(crua)
            if not norm:
                continue
            self._inicios.append(posicao)
            self._linhas.append(crua)
            partes.append(norm)
            posicao += len(norm) + 1
        self.texto = " ".join(partes)

    def linha_em(self, posicao: int) -> str:
        return self._linhas[bisect_right(self._inicios, posicao) - 1]

    def ocorrencias(self, termos: Iterable[str]) -> list[re.Match]:
        """Ocorrências de qualquer termo, por palavra inteira, em ordem de posição."""
        achados = []
        for termo in sorted(termos):
            achados.extend(re.finditer(rf"(?<![A-Z0-9]){re.escape(termo)}(?![A-Z0-9])", self.texto))
        return sorted(achados, key=lambda m: (m.start(), -m.end()))


def _indexar(markdown: "str | MarkdownIndexado") -> MarkdownIndexado:
    return markdown if isinstance(markdown, MarkdownIndexado) else MarkdownIndexado(markdown)


def avaliar(
    markdown: "str | MarkdownIndexado", exame: str, termos: Optional[Iterable[str]] = None
) -> tuple[Optional[str], Optional[str]]:
    """
    Evidência do exame de laboratório no markdown e a linha de origem.

    A linha de origem é a da primeira ocorrência com resultado; sem resultado,
    a da primeira ocorrência. `(None, None)` quando o nome não aparece.
    """
    doc = _indexar(markdown)
    ocorrencias = doc.ocorrencias(termos if termos is not None else termos_do_exame(exame))
    if not ocorrencias:
        return None, None
    for m in ocorrencias:
        janela = _EM_ANDAMENTO.sub(" ", _DATA.sub(" ", doc.texto[m.end():m.end() + JANELA_RESULTADO]))
        if _RESULTADO.search(janela):
            return COM_RESULTADO, mascarar_linha(doc.linha_em(m.start()))
    return SO_LISTA, mascarar_linha(doc.linha_em(ocorrencias[0].start()))


def linha_de_origem(markdown: "str | MarkdownIndexado", termos: Iterable[str]) -> Optional[str]:
    """Linha da primeira ocorrência do nome, para exame que não é laboratório."""
    doc = _indexar(markdown)
    ocorrencias = doc.ocorrencias(termos)
    return mascarar_linha(doc.linha_em(ocorrencias[0].start())) if ocorrencias else None


def anotar_comparativo(
    comparativo: list[dict[str, Any]],
    markdown: str,
    sinonimos_de: Callable[[str], Iterable[str]] = lambda _chave: (),
) -> list[str]:
    """
    Grava a evidência nos itens "encontrado" do comparativo, no próprio dict.

    Laboratório ganha `evidencia` ("so_lista" | "com_resultado") e `linha_origem`;
    os demais, só `linha_origem`, quando o nome aparece. Item cujo nome não
    aparece fica sem nada. `sinonimos_de` recebe a chave do catálogo
    (`chave_catalogo`) e devolve as variações. Devolve os nomes "so_lista".
    """
    doc = MarkdownIndexado(markdown)
    so_lista: list[str] = []
    for item in comparativo:
        if item.get("status") != "encontrado" or not item.get("exame"):
            continue
        exame = item["exame"]
        termos = termos_do_item(exame, sinonimos_de)
        if eh_laboratorio(exame):
            evidencia, linha = avaliar(doc, exame, termos)
            if evidencia is None:
                continue
            item["evidencia"] = evidencia
            item["linha_origem"] = linha
            if evidencia == SO_LISTA:
                so_lista.append(exame)
        else:
            linha = linha_de_origem(doc, termos)
            if linha is not None:
                item["linha_origem"] = linha
    return so_lista


def reconhecer_pelo_valor_lido(comparativo: list[dict[str, Any]], markdown: str) -> list[str]:
    """
    Troca o "so_lista" por "com_resultado" no exame com o valor lido no laudo pelo leitor da coluna Normalidade. Devolve os
    exames. Roda depois de `anotar_comparativo`.

    O laudo imprime o analito com um nome que a busca não conhece ("Hormônio Tireoestimulante" / "1,11" / "Ultrassensível
    (TSH)"): era o caso de 436 de 829 exames "so_lista" de 01/11 a 22/12/2026; dos 33 que o revisor marcou como
    ausentes, só 1 sai daqui, e o laudo dele está no PDF. Exame de vários parâmetros precisa de um terço deles: um "Eritrócitos" solto é da urina, não o hemograma.
    """
    pendentes = [i for i in comparativo if i.get("evidencia") == SO_LISTA and i.get("exame")]
    if not pendentes:
        return []
    # Import aqui: o leitor de laboratório é pesado e só entra quando algum exame ficou só na lista.
    from app.services import normalidade_exames

    lidos = set()
    for item in normalidade_exames.avaliar_documento(markdown or "", pendentes):
        com_valor = sum(1 for p in item["parametros"] if p["situacao"] != normalidade_exames.SEM_RESULTADO)
        if com_valor and com_valor * 3 >= len(item["parametros"]):
            lidos.add(item["exame"])
    for item in pendentes:
        if item["exame"] in lidos:
            item["evidencia"] = COM_RESULTADO
    return sorted(lidos)


def resolver_so_lista(
    comparativo: list[dict[str, Any]],
    foi_pedido: Callable[[str], bool],
    prova_pelo_conteudo: Callable[[str], Optional[str]] = lambda _exame: None,
) -> tuple[list[str], list[str]]:
    """
    Decide o exame que ficou "so_lista", no lugar. Devolve (faltantes, descartados). Roda depois de `anotar_comparativo` e
    `reconhecer_pelo_valor_lido`.

    Pedido pelo BRNET: vira faltante, como na exigência de laudo (`laudo_evidencia`). Não pedido: sai da comparação — a
    comparação dava como "encontrado" o hemograma impresso na ficha de recepção de quem só fez o clínico (22 documentos
    de 01/11 a 23/12/2026, todos aprovados pelo revisor), e virar faltante seria cobrar exame que ninguém pediu.
    `prova_pelo_conteudo` é a mesma prova que recupera faltante pelo catálogo: com ela, o exame segue encontrado.
    """
    faltantes: list[str] = []
    descartados: list[str] = []
    ficam: list[dict[str, Any]] = []
    for item in comparativo:
        if item.get("evidencia") != SO_LISTA:
            ficam.append(item)
            continue
        exame = item["exame"]
        if prova_pelo_conteudo(exame):
            item["evidencia"] = COM_RESULTADO
        elif not foi_pedido(exame):
            descartados.append(exame)
            continue
        else:
            item.pop("evidencia")
            item.pop("linha_origem", None)
            item["status"] = "faltante"
            item["justificativa"] = JUSTIFICATIVA_SO_LISTA
            item["ajuste"] = {"regra": "exigir_laudo", "tipo": "LABORATORIO", "antes": "encontrado"}
            faltantes.append(exame)
        ficam.append(item)
    comparativo[:] = ficam
    return faltantes, descartados


def descartar_extras_do_mesmo_resultado(
    comparativo: list[dict[str, Any]],
    markdown: str,
    sinonimos_de: Callable[[str], Iterable[str]] = lambda _chave: (),
) -> list[dict[str, str]]:
    """
    Tira do comparativo, no lugar, o extra de laboratório cujo resultado é o mesmo de um exame pedido e encontrado:
    a mesma linha de origem com resultado. Devolve [{"exame", "mesmo_que"}].

    O laudo imprime "GLICOSE 95 mg/dL" para a GLICEMIA DE JEJUM pedida: a glicemia saía encontrada e a "GLICOSE"
    sobrava como extra não previsto no BRNET, com o clique no mesmo resultado (228 de 2.868 documentos com glicemia de
    jejum desde 01/11; 15/12/2026). Glicose e glicemia de jejum continuam exames diferentes no catálogo: quando o
    documento traz os dois resultados, as linhas são outras e o extra fica.
    """
    achados = {
        item["linha_origem"]: item["exame"]
        for item in comparativo
        if item.get("status") == "encontrado" and item.get("evidencia") == COM_RESULTADO and item.get("linha_origem")
    }
    if not achados:
        return []
    doc = MarkdownIndexado(markdown)
    descartados: list[dict[str, str]] = []
    for item in list(comparativo):
        exame = item.get("exame")
        if item.get("status") != "extra_no_ocr" or not exame or not eh_laboratorio(exame):
            continue
        evidencia, linha = avaliar(doc, exame, termos_do_item(exame, sinonimos_de))
        pedido = achados.get(linha) if evidencia == COM_RESULTADO else None
        if pedido and pedido != exame:
            comparativo.remove(item)
            descartados.append({"exame": exame, "mesmo_que": pedido})
    return descartados
