"""
Onde cada linha do OCR está na página do PDF — para a checagem levar o revisor
direto ao exame no documento, com o trecho destacado.

O Textract devolve, para cada LINE e cada WORD, a caixa em coordenadas relativas
à página (0 a 1, origem no canto superior esquerdo). O markdown guarda só o
texto; este módulo guarda o resto, numa tabela à parte (`documento_layout`,
migração 018) para não pesar na listagem de documentos.

Formato gravado (versão 1), compacto porque são centenas de linhas por documento:

    {"versao": 1, "linhas": [[pagina, x, y, w, h, [[x, w], ...]], ...]}

- uma entrada por LINE com texto, na MESMA ordem e com o mesmo filtro de
  `ocr_service.textract_to_markdown`. É isso que permite parear cada linha do
  markdown com a sua caixa sem gravar o texto de novo: o texto tem nome e CPF,
  já está no `ocr_markdown` e não precisa de uma segunda cópia;
- coordenadas em décimos de milésimo da página (inteiro de 0 a 10000);
- `[[x, w], ...]` é a faixa horizontal de cada WORD da linha, na ordem do
  texto. Serve para destacar só um pedaço da linha (o valor de um exame) em vez
  dela inteira.

Só o Textract tem coordenada. Documento lido pelo Docling (fallback local) e
documento processado antes deste módulo não têm layout: a tela segue sem o
atalho, como era.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Collection, Iterable, Optional

from app.services import regras_identificacao

VERSAO = 1
ESCALA = 10000

# Comentários que o OCR acrescenta ao markdown (`<!-- pagina N -->`). Não são
# linha do documento e não têm caixa.
_RE_COMENTARIO = re.compile(r"^<!--.*-->$")
# Página de lista de exames, onde o nome do exame lido não é o laudo: a do ASO
# (o critério de `workflow_service._RE_ABERTURA_LISTA_ASO`) e o voucher.
#
# O rótulo do ASO só vale abrindo a linha ("Exames complementares",
# "1. PROCEDIMENTOS REALIZADOS / PERFORMED PROCEDURES", "Additional exams /
# Exames complementares"). No meio de frase ele é texto de laudo: "a correta
# interpretação dos exames complementares..." no rodapé do laboratório e do
# EEG, "como parte integrante de exames complementares" no atestado psicológico,
# a clínica que se chama "... Exames Complementares". Medido nos 726 documentos
# com layout de 30/10: 2.741 linhas com o rótulo, ~80 no meio de frase, e cada
# uma rebaixava o laudo inteiro para depois da lista.
_RE_LISTA = re.compile(
    r"^\W*(?:\w{1,2}\W+)?(?:Additional\s+Exams\W+)?(?:Procedimentos\s+Realizados|Exames\s+complementares)\b"
    r"|\bVoucher\b"
    # Orientação de preparo do e-mail de agendamento ("TGO (AST) / TGO (AST)" / "Não requer preparo prévio / No
    # previous preparation"): cita só os exames daquela página, às vezes menos de MIN_EXAMES_LISTA, e o clique do TGO
    # caía nela antes do laudo (21/12/2026). Nas 315 páginas com a frase desde 15/11, nenhuma tem resultado de
    # laboratório.
    r"|\bN[ãa]o\s+requer\s+preparo\b|\bNo\s+previous\s+preparation\b|\bPreparation\s+guidelines\b",
    re.I,
)
# Página que cita esse tanto de exames diferentes da tabela também é lista: a
# cópia do ASO sem o rótulo, a requisição, a guia. Laudo cita o próprio exame —
# menos o de laboratório, que traz vários analitos numa página só; por isso
# página com unidade de resultado (`_RE_UNIDADE_LABORATORIO`) nunca é lista por
# esse critério.
MIN_EXAMES_LISTA = 3
_RE_UNIDADE_LABORATORIO = re.compile(
    r"\b(?:[MNPU]?G|MCG)\s*/\s*(?:DL|ML|L)\b|\bU/L\b|/\s*MM3\b|\bMMOL\b|\bUI/", re.I
)

# Título de laudo que não é o nome do exame no BRNET nem sinônimo do catálogo
# (o laudo do Clínico se chama "Ficha Médica"; o da Audiometria, "Audiograma")
# vem do Catálogo de Exames, papel `titulo_laudo` de `regras_identificacao`. As
# medições que justificaram cada título estão nas notas de cada regra.
# Título é linha curta (texto normalizado) e não é pergunta de questionário
# ("Você já fez audiometria?", na anamnese psicossocial).
MAX_TITULO = 70
# O título principal (`titulos_principais_do_exame`) vale numa linha mais longa:
# "FOLHA DE LEITURA RADIOLOGICA CLASSIFICACAO INTERNACIONAL DE RADIOGRAFIAS DE
# PNEUMOCONIOSE OIT 2000" é uma linha só em alguns laudos (15/12/2026).
MAX_TITULO_PRINCIPAL = 160

# Quantas ocorrências de um exame a tela recebe. O revisor alterna entre elas
# clicando de novo; mais que isso é o nome repetido em cabeçalho de página.
MAX_OCORRENCIAS = 5


# ---------------------------------------------------------------------------
# Captura (no OCR)
# ---------------------------------------------------------------------------

def _caixa(bloco: dict) -> list[int]:
    bb = (bloco.get("Geometry") or {}).get("BoundingBox") or {}
    return [
        max(0, min(ESCALA, round(float(bb.get(k) or 0) * ESCALA)))
        for k in ("Left", "Top", "Width", "Height")
    ]


def linhas_textract(resposta: dict, pagina: Optional[int] = None) -> list[list]:
    """
    As linhas de uma resposta do Textract, no formato gravado.

    `pagina` vale para todos os blocos quando a resposta é de uma página só (o
    síncrono, chamado página a página, não traz `Page`); sem ela, vale o `Page`
    de cada bloco (assíncrono).
    """
    blocos = resposta.get("Blocks", []) or []
    palavras_por_id = {b.get("Id"): b for b in blocos if b.get("BlockType") == "WORD"}
    linhas: list[list] = []
    for bloco in blocos:
        if bloco.get("BlockType") != "LINE":
            continue
        # Mesmo filtro de `textract_to_markdown`: linha vazia não vira markdown.
        if not (bloco.get("Text") or "").strip():
            continue
        palavras = []
        for relacao in bloco.get("Relationships") or []:
            if relacao.get("Type") != "CHILD":
                continue
            for id_palavra in relacao.get("Ids") or []:
                palavra = palavras_por_id.get(id_palavra)
                if palavra:
                    x, _, w, _ = _caixa(palavra)
                    palavras.append([x, w])
        numero = pagina if pagina is not None else bloco.get("Page")
        linhas.append([int(numero or 1), *_caixa(bloco), palavras])
    return linhas


def montar(linhas: list[list]) -> Optional[dict]:
    """O layout a gravar, ou None quando não há nenhuma linha."""
    return {"versao": VERSAO, "linhas": linhas} if linhas else None


# Chave do layout no resultado do `workflow_service`. Ele viaja ali só até quem
# grava o documento, que o tira com `separar` ANTES de gravar o payload ou
# devolvê-lo ao cliente: são centenas de linhas que só a checagem lê, e o
# payload é carregado em toda listagem.
CHAVE_RESULTADO = "ocr_layout"


def separar(resultado: Any) -> Optional[dict]:
    """Tira o layout do resultado do processamento e o devolve."""
    if not isinstance(resultado, dict):
        return None
    return resultado.pop(CHAVE_RESULTADO, None)


# ---------------------------------------------------------------------------
# Leitura (na checagem)
# ---------------------------------------------------------------------------

@dataclass
class LinhaPosicionada:
    # Texto da linha como está no markdown, sem o "## " de cabeçalho.
    texto: str
    pagina: int
    caixa: tuple[int, int, int, int]
    palavras: list[list[int]] = field(default_factory=list)
    # `textract_to_markdown` marca como cabeçalho a linha curta em maiúsculas —
    # o título do laudo costuma ser uma.
    cabecalho: bool = False
    # Índice da linha em `markdown.split("\n")`: liga a caixa a quem lê o
    # markdown por posição (a normalidade).
    linha_markdown: int = -1


def alinhar(markdown: str, layout: Any) -> Optional[list[LinhaPosicionada]]:
    """
    Pareia as linhas do markdown com as caixas do layout, na ordem.

    None quando não dá para parear com segurança: sem layout, versão
    desconhecida ou quantidade de linhas diferente (markdown que não saiu do
    mesmo OCR). Nesse caso a tela não oferece o atalho — destacar a linha errada
    é pior do que não destacar.
    """
    if not markdown or not isinstance(layout, dict) or layout.get("versao") != VERSAO:
        return None
    caixas = layout.get("linhas") or []
    textos: list[tuple[str, bool, int]] = []
    for indice, bruta in enumerate(markdown.split("\n")):
        linha = bruta.strip()
        if not linha or _RE_COMENTARIO.match(linha):
            continue
        cabecalho = linha.startswith("## ")
        textos.append((linha[3:] if cabecalho else linha, cabecalho, indice))
    if not caixas or len(textos) != len(caixas):
        return None
    return [
        LinhaPosicionada(
            texto=texto,
            pagina=int(c[0]),
            caixa=(int(c[1]), int(c[2]), int(c[3]), int(c[4])),
            palavras=c[5] if len(c) > 5 and isinstance(c[5], list) else [],
            cabecalho=cabecalho,
            linha_markdown=indice,
        )
        for (texto, cabecalho, indice), c in zip(textos, caixas)
    ]


def caixa_do_trecho(linha: LinhaPosicionada, inicio: int, fim: int) -> tuple[int, int, int, int]:
    """
    Caixa do trecho [inicio, fim) do texto da linha: a união das palavras que ele
    toca. Sem as caixas das palavras (ou com contagem diferente do texto), estima
    pela proporção de caracteres.
    """
    x, y, w, h = linha.caixa
    tokens = [(m.start(), m.end()) for m in re.finditer(r"\S+", linha.texto)]
    if tokens and len(tokens) == len(linha.palavras):
        tocadas = [linha.palavras[i] for i, (a, b) in enumerate(tokens) if a < fim and b > inicio]
        if tocadas:
            x0 = min(p[0] for p in tocadas)
            x1 = max(p[0] + p[1] for p in tocadas)
            return (x0, y, max(x1 - x0, 1), h)
    n = max(len(linha.texto), 1)
    inicio, fim = max(0, min(inicio, n)), max(0, min(fim, n))
    return (x + w * inicio // n, y, max(w * (fim - inicio) // n, 1), h)


def caixa_json(caixa: tuple[int, int, int, int]) -> dict[str, float]:
    """Caixa para a API, em fração da página (0 a 1)."""
    x, y, w, h = caixa
    return {"x": x / ESCALA, "y": y / ESCALA, "w": w / ESCALA, "h": h / ESCALA}


def titulos_do_exame(exame_normalizado: str) -> list[re.Pattern]:
    """Os títulos de laudo do catálogo (papel `titulo_laudo`) que valem para o
    exame, pelo nome normalizado (`workflow_service._normalizar_busca`)."""
    return [
        regra.regex
        for regra in regras_identificacao.do_nome(regras_identificacao.TITULO_LAUDO, exame_normalizado)
        if regra.regex is not None
    ]


def titulos_principais_do_exame(exame_normalizado: str) -> list[re.Pattern]:
    """O título do laudo propriamente dito (`parametros.principal` da regra
    `titulo_laudo`), quando a regra também tem palavras de conteúdo do laudo: a
    "Folha de leitura radiológica" vale mais que "Pequenas opacidades", e o
    "Laudo Psicológico" mais que a linha do CRP (15/12/2026)."""
    return [
        re.compile(regra.parametros["principal"])
        for regra in regras_identificacao.do_nome(regras_identificacao.TITULO_LAUDO, exame_normalizado)
        if regra.parametros.get("principal")
    ]


def paginas_de_lista(
    linhas: list[LinhaPosicionada],
    normalizadas: list[str],
    termos_por_exame: Iterable[Iterable[str]],
) -> set[int]:
    """
    Páginas de lista de exames: as com rótulo de lista (ASO, voucher) e as que
    citam `MIN_EXAMES_LISTA` ou mais exames diferentes da tabela.
    `termos_por_exame` são os termos de cada exame, como em `localizar_termos`.
    """
    alvos = [[f" {t} " for t in termos if t and len(t) >= 3] for termos in termos_por_exame]
    citados: dict[int, set[int]] = {}
    paginas = {l.pagina for l in linhas if _RE_LISTA.search(l.texto)}
    laboratorio = {l.pagina for l in linhas if _RE_UNIDADE_LABORATORIO.search(l.texto)}
    for linha, texto in zip(linhas, normalizadas):
        if linha.pagina in laboratorio:
            continue
        for indice, exame in enumerate(alvos):
            if any(alvo in texto for alvo in exame):
                citados.setdefault(linha.pagina, set()).add(indice)
    return paginas | {pagina for pagina, exames in citados.items() if len(exames) >= MIN_EXAMES_LISTA}


def linhas_de_lista(
    normalizadas: list[str],
    exames: Iterable[tuple[Iterable[str], Iterable[re.Pattern]]],
) -> set[int]:
    """
    Índices das linhas que citam `MIN_EXAMES_LISTA` ou mais exames diferentes da
    tabela, pelo nome ou pelo título de laudo, cada um num trecho próprio da
    linha: a lista de exames escrita numa linha só, fora das páginas de lista.
    `exames` são os termos e os `titulos_do_exame` de cada exame.

    A ficha clínica traz "Exames: Audiometria, Espirometria, Exame Clínico. Raio
    X do Torax,", e a página não vira lista porque só a espirometria casa pelo
    nome. O título do RX casava nessa linha, e o primeiro clique caía na ficha
    antes da "Folha de leitura radiológica" (16/12/2026).

    O trecho precisa ser próprio porque exames da mesma família casam o mesmo
    texto: "LDL COLESTEROL" é LDL, colesterol total e lipidograma, e
    "AUDIOMETRIA" vale para as três audiometrias da tabela. Contados assim, o
    laudo de lipídios inteiro virava lista. O trecho mais longo fica com o
    exame dele, e o que cabe dentro de um trecho já tomado não conta.
    """
    alvos = [
        ([f" {t} " for t in termos if t and len(t) >= 3], list(titulos))
        for termos, titulos in exames
    ]
    resultado = set()
    for indice, texto in enumerate(normalizadas):
        trechos = []
        for exame, (nomes, titulos) in enumerate(alvos):
            for alvo in nomes:
                inicio = texto.find(alvo)
                while inicio >= 0:
                    trechos.append((inicio + 1, inicio + len(alvo) - 1, exame))
                    inicio = texto.find(alvo, inicio + 1)
            for titulo in titulos:
                trechos.extend((m.start(), m.end(), exame) for m in titulo.finditer(texto) if m.end() > m.start())
        if len({exame for *_, exame in trechos}) < MIN_EXAMES_LISTA:
            continue
        tomados: list[tuple[int, int]] = []
        citados = set()
        for inicio, fim, exame in sorted(trechos, key=lambda t: t[0] - t[1]):
            if exame in citados or any(inicio < f and i < fim for i, f in tomados):
                continue
            tomados.append((inicio, fim))
            citados.add(exame)
        if len(citados) >= MIN_EXAMES_LISTA:
            resultado.add(indice)
    return resultado


def normalizar_linhas(linhas: list[LinhaPosicionada], normalizar: Callable[[str], str]) -> list[str]:
    """O texto de cada linha normalizado e cercado de espaço, para a busca por
    palavra inteira de `localizar_termos`. Calculado uma vez por documento."""
    return [f" {normalizar(l.texto)} " for l in linhas]


def localizar_termos(
    linhas: list[LinhaPosicionada],
    normalizadas: list[str],
    termos: Iterable[str],
    paginas_lista: set[int],
    titulos: Iterable[re.Pattern] = (),
    principais: Iterable[re.Pattern] = (),
    linhas_lista: Collection[int] = (),
) -> list[dict[str, Any]]:
    """
    Linhas onde algum dos termos aparece como palavra inteira, ou que são um
    título de laudo do exame (`titulos_do_exame`), já na ordem em que a tela
    deve oferecer.

    `termos` e `normalizadas` passam pelo mesmo normalizador da comparação, para
    os sinônimos do catálogo casarem. A ordem põe primeiro o que tem mais cara
    de laudo: fora das páginas de lista (`paginas_de_lista`), depois a linha de
    título, depois a ordem do documento. A linha destacada é a linha inteira: o
    nome do exame costuma ser ela toda, e o objetivo é levar até o laudo.

    Fora das listas, a linha com o nome do exame ou com o título principal
    (`titulos_principais_do_exame`) vem antes da que só casa uma palavra de
    conteúdo do título: o OCR marca "Pequenas opacidades" e "Profusão" como
    cabeçalho, e elas passavam na frente da "Folha de leitura radiológica"
    (15/12/2026).

    A anamnese do exame ("ANAMNESE AUDIOLÓGICA") vem depois do laudo com o mesmo peso: é o questionário, e sendo
    cabeçalho passava na frente da "Avaliação Audiológica" com a conclusão (22/12/2026).

    As `linhas_lista` (`linhas_de_lista`) vêm depois das outras linhas e antes
    das páginas de lista: quando a única outra ocorrência é a lista do ASO, a
    linha na página do laudo ainda leva para mais perto dele.
    """
    # Termo de 1 ou 2 letras ("RX") casaria com qualquer abreviação solta.
    alvos = [f" {t} " for t in {t for t in termos if t and len(t) >= 3}]
    titulos = list(titulos)
    principais = list(principais)
    if not alvos and not titulos:
        return []
    achados = []
    for ordem, (linha, texto) in enumerate(zip(linhas, normalizadas)):
        e_titulo = (
            bool(titulos)
            and len(texto) <= MAX_TITULO
            and not linha.texto.rstrip().endswith("?")
            and any(t.search(texto) for t in titulos)
        )
        e_principal = (
            bool(principais)
            and len(texto) <= MAX_TITULO_PRINCIPAL
            and not linha.texto.rstrip().endswith("?")
            and any(t.search(texto) for t in principais)
        )
        e_nome = any(alvo in texto for alvo in alvos)
        if e_titulo or e_principal or e_nome:
            forte = e_nome or e_principal
            em_lista = 2 if linha.pagina in paginas_lista else int(ordem in linhas_lista)
            achados.append((em_lista, not forte, "ANAMNESE" in texto, not linha.cabecalho, ordem, linha))
    achados.sort(key=lambda a: a[:5])
    return [
        {"pagina": linha.pagina, "caixas": [caixa_json(linha.caixa)]}
        for *_, linha in achados[:MAX_OCORRENCIAS]
    ]
