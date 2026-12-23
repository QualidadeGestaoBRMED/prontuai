"""
Reordenação das páginas do PDF no envio da clínica (STC-1347, só staging por ora).

O PDF chega na ordem em que a clínica escaneou. Este passo, logo depois do OCR
por página, classifica cada página pelo texto lido e regrava o documento com o
ASO primeiro, o voucher por último e o resto agrupado por tipo. Dentro do grupo
vale a numeração impressa no laudo ("Página 2/3"); sem ela, a ordem de chegada.

A numeração muda junto, ANTES de qualquer outra etapa ler o OCR: o markdown
(`<!-- pagina N -->`) e o layout (`[pagina, x, y, ...]`, pareado com o markdown
linha a linha) saem daqui já na ordem nova. Assim tudo o que aponta página
(localizar exame, divergência por página, outra pessoa, data do exame,
normalidade) bate com o arquivo regravado. O PDF em disco é trocado por quem o
guarda (`v1_brmed._reordenar_arquivo_guardado`), a partir da `ordem` gravada no
resultado — que é também o que a aba "Ordem das páginas" da Checagem mostra.

O classificador veio do protótipo do Gabriel (`reordena-pdf/`), com as correções
medidas em 3.359 documentos de dezembro (18/12/2026). A lista de tipos fica aqui
de propósito enquanto o passo é só de staging; antes de ir para produção ela
passa para o Catálogo de Exames, como o resto da identificação de laudo.

Qualquer dúvida (sem marcadores, páginas faltando, PDF que não abre) devolve
None: o documento segue na ordem em que chegou, como era antes.
"""
from __future__ import annotations

import io
import re
from itertools import groupby
from typing import Any, Optional

VERSAO = 3
ESTRATEGIA = "por_tipo"

# ---------------------------------------------------------------------------
# Páginas do markdown do OCR
# ---------------------------------------------------------------------------

# Formato de `ocr_service.textract_to_markdown`:
#   <!-- pagina 3 -->
#   <!-- leitura pagina=3 confianca=91.4 palavras=812 baixa=0.12 -->
_RE_PAGINA = re.compile(r"<!--\s*pagina\s+(\d+)\s*-->")
_RE_LEITURA = re.compile(
    r"<!--\s*leitura\s+pagina=(\d+)\s+confianca=([\d.]+)\s+palavras=(\d+)\s+baixa=([\d.]+)\s*-->"
)


def _dividir(markdown: str) -> Optional[tuple[str, dict[int, str]]]:
    """Preâmbulo e o trecho de cada página. None se a numeração não for 1..N sem repetir."""
    partes = _RE_PAGINA.split(markdown or "")
    numeros = [int(n) for n in partes[1::2]]
    if not numeros or sorted(numeros) != list(range(1, len(numeros) + 1)):
        return None
    return partes[0], dict(zip(numeros, partes[2::2]))


def _texto_e_palavras(trecho: str) -> tuple[str, int]:
    leitura = _RE_LEITURA.search(trecho)
    texto = _RE_LEITURA.sub("", trecho)
    texto = "\n".join(l for l in texto.splitlines() if l.strip()).strip()
    palavras = int(leitura.group(3)) if leitura else len(texto.split())
    return texto, palavras


# ---------------------------------------------------------------------------
# Tipo de cada página
# ---------------------------------------------------------------------------

# Tipo pelo título. Cada padrão é procurado primeiro no topo da página (onde
# fica o título); ali a ordem da lista desempata: o ASO cita os exames
# complementares, então é testado antes deles; o voucher costuma citar o próprio
# ASO, então vem antes do ASO. Sem título no topo, vale o termo que aparece
# PRIMEIRO no texto, não o primeiro da lista: o rodapé do laboratório cita
# "estados psicológicos" e a DB Diagnósticos lista o "R.T. Unidade
# Toxicológico", e pela ordem da lista esses rodapés venciam o conteúdo.
TIPOS: tuple[tuple[str, re.Pattern], ...] = tuple(
    (nome, re.compile(padrao, re.IGNORECASE | re.MULTILINE))
    for nome, padrao in (
        ("voucher", r"\bVOUCHER\b"),
        # A sigla sozinha só vale como título da linha ("## ASO", "ASO - Atestado...").
        # Solta no texto ela é e-mail ("imprimir o KIT (ASO e ficha médica)"),
        # comprovante de recebimento ou laudo que pede para anexar ao ASO.
        # "OCUPAC" tolera o OCR que troca o fim da palavra ("OCUPACIOHAL").
        ("aso", r"ATESTADO DE SA[ÚU]DE OCUPAC|MEDICAL HEALTH CERTIFICATE|^\W*ASO\W*(?:ATESTADO\b.*)?$"),
        ("ficha_clinica", r"FICHA (?:M[ÉE]DICA|CL[ÍI]NICA)|ANAMNESE|EXAME CL[ÍI]NICO"),
        ("audiometria", r"AUDIOMETRIA|AUDIOGRAMA"),
        ("acuidade_visual", r"ACUIDADE VISUAL|SNELLEN"),
        ("espirometria", r"ESPIROMETRIA|ESPIROGRAMA"),
        ("eletrocardiograma", r"ELETROCARDIOGRAMA|\bECG\b"),
        ("eletroencefalograma", r"ELETROENCEFALOGRAMA|\bEEG\b"),
        ("imagem", r"RAIO[\s-]?X|RADIOGRAFIA|\bRX\b|ULTRASSONOGRAFIA|TOMOGRAFIA"),
        ("toxicologico", r"TOXICOL[ÓO]GICO"),
        ("psicologico", r"PSICOL[ÓO]GIC|PSICOSSOCIAL"),
        # Além dos analitos, o que todo laudo de laboratório tem: o nome
        # "Laboratório", a faixa de referência e as linhas de material e método.
        # Sem isso hepatite, grupo sanguíneo e parasitológico caíam em "outro".
        ("laboratorio", r"HEMOGRAMA|LEUCOGRAMA|GLICOSE|\b(?:[MNPU]?G|MCG)\s*/\s*(?:DL|ML|L)\b|\bU/L\b"
                        r"|\bLABORAT[ÓO]RIO\b|VALOR(?:ES)?\s+DE\s+REFER[ÊE]NCIA|AN[ÁA]LISES\s+CL[ÍI]NICAS"
                        r"|PATOLOGIA\s+CL[ÍI]NICA|^\W*MATERIAL\s*\.*:|^\W*M[ÉE]TODO\s*\.*:"),
        ("encaminhamento", r"GUIA DE ENCAMINHAMENTO|REQUISI[ÇC][ÃA]O"),
    )
)
LINHAS_TOPO = 12
MIN_PALAVRAS = 5  # abaixo disso a página é tratada como em branco

# Cabeçalho de e-mail impresso (Outlook, Gmail): "De:", "Para:", "Enviado em:", "Assunto:".
_RE_CABECALHO_EMAIL = re.compile(
    r"^\W*(De|Para|Enviado em|Assunto|From|To|Sent|Subject)\s*:", re.IGNORECASE | re.MULTILINE
)

# O que prova um laudo toxicológico: o painel de drogas. A palavra "toxicológico"
# sozinha não prova, porque aparece no rodapé de laboratório (responsável técnico
# da unidade) e na lista de exames do pedido.
_DROGAS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (r"COCA[ÍI]NA", r"MACONHA|CANAB|\bTHC\b", r"ANFETAMINA", r"OPI[ÁA]CEO|MORFINA|CODE[ÍI]NA")
)
_RE_CUSTODIA = re.compile(r"JANELA DE DETEC|CADEIA DE CUST[ÓO]DIA", re.IGNORECASE)


def _e_toxicologico(texto: str) -> bool:
    drogas = sum(1 for p in _DROGAS if p.search(texto))
    return drogas >= 3 or (drogas >= 1 and bool(_RE_CUSTODIA.search(texto)))


# Títulos e marcas que o título principal (`TIPOS`) não cobre (STC-1377). Medido em
# 2.000 documentos de dezembro: sem eles, um em cada dez ficava com páginas do
# mesmo exame separadas, porque uma delas caía em "outro" e ia para o fim. Valem
# depois de `TIPOS` no mesmo trecho; "radiologia" fica por último porque também é
# nome de clínica no cabeçalho de outros exames.
TITULOS_ALTERNATIVOS: tuple[tuple[str, re.Pattern], ...] = tuple(
    (nome, re.compile(padrao, re.IGNORECASE))
    for nome, padrao in (
        ("audiometria", r"AUDIOM[ÉE]TRIC|AUDIOL[ÓO]GIC|LOGOAUDIOMETR|IMITANCIOMETR|\bAUDI[ÔO]METRO\b|LIMIARES\s+TONA"),
        ("espirometria", r"ESPIROM[ÉE]TRIC|(?:PROVAS?|TESTES?|RELAT[ÓO]RIO)\s+(?:DE\s+)?FUN\w+\s+PULMONAR|PROVA\s+VENTILAT[ÓO]RIA"),
        ("eletrocardiograma", r"ELETROCARDIOGR[ÁA]F|\bECG|ERGOM[ÉE]TRIC"),
        ("eletroencefalograma", r"ELETROENCEFALOGR[ÁA]F|\bNEUROMAP|\bNEUROTEC|\bNEUROVIRTUAL|MAPEAMENTO\s+CEREBRAL"),
        ("acuidade_visual", r"\bISHIHARA|\bVISI[ÔO]METR|\bDALTONISMO|SENSO\s+CROM[ÁA]TICO|TESTE\s+DE\s+CORES"),
        ("psicologico", r"\bPALOGR[ÁA]F|ATEN[ÇC][ÃA]O\s+CONCENTRADA"),
        ("imagem", r"\bRAIOS[\s-]*X\b|\bRADIOL[ÓO]GI[CA]|PNEUMOCONIOSE"),
    )
)

# Traçado sem título: o que o OCR lê nele são os nomes das derivações.
_DERIVACOES = (
    ("eletrocardiograma", re.compile(r"\b(AVR|AVL|AVF|V[1-6])\b", re.IGNORECASE)),
    ("eletroencefalograma", re.compile(r"\b(FP[12]|F[3478]|C[34]|P[34]|O[12]|T[3-6])\b", re.IGNORECASE)),
)
MIN_DERIVACOES = 4
# A folha da curva da espirometria só traz as siglas das medidas.
_RE_CURVA_ESPIROMETRIA = (re.compile(r"\b(?:CVF|FVC)\b", re.IGNORECASE), re.compile(r"\b(?:VEF|FEV)\s*1?\b", re.IGNORECASE))
# Cabeçalho que o programa do EEG imprime em cada folha do traçado.
_RE_FOLHA_EEG = re.compile(r"REALIZA[ÇC][ÃA]O:.{0,30}ARQUIVO:\s*\d+_\d+", re.IGNORECASE | re.DOTALL)

# Fora do topo, o ASO só vale quando a linha é o título. Em frase, é citação: o
# comprovante de recebimento ("recebi a via correspondente ao meu Atestado de
# Saúde Ocupacional") e o protocolo de exames iam para o começo do documento.
_RE_TITULO_ASO = re.compile(
    r"^\W*(?:ASO\W*)?ATESTADO DE SA[ÚU]DE OCUPAC\w*\W*(?:ASO\W*)?(?:/.*)?$|^\W*ASO\W*$|^\W*MEDICAL HEALTH CERTIFICATE\W*$",
    re.IGNORECASE | re.MULTILINE,
)
_RE_COMPROVANTE = re.compile(r"\b(?:COMPROVANTE|PROTOCOLO|RECIBO)\s+DE\s+(?:RECEBIMENTO|ENTREGA)", re.IGNORECASE)
# Segunda folha do e-mail de agendamento da BR MED: cita um exame por parágrafo.
_RE_ORIENTACOES = re.compile(
    r"ORIENTA[ÇC][ÕO]ES\s+DE\s+PREPARO|FA[ÇC]A\s+USO\s+DE\s+[ÓO]CULOS,?\s+[ÉE]\s+NECESS[ÁA]RIO|SE\s+EXPOR\s+A\s+SONS\s+FORTES",
    re.IGNORECASE,
)
_RE_GMAIL = re.compile(r"^\W*(?:M\s+)?GMAIL\b", re.IGNORECASE | re.MULTILINE)

# Folha que só traz a assinatura da fonoaudióloga, com o carimbo digital: é a última do
# laudo de audiometria e ia para o fim do documento (23/12/2026).
_RE_FONOAUDIOLOGO = re.compile(r"FONOAUDI[ÓO]LOG[OA]|\bCRFA\b", re.IGNORECASE)
MAX_PALAVRAS_ASSINATURA = 100

# "FICHA MÉDICA" também é o cabeçalho que algumas clínicas põem em todo exame.
_RE_CABECALHO_FICHA = re.compile(r"FICHA (?:M[ÉE]DICA|CL[ÍI]NICA)", re.IGNORECASE)
_RE_CONTEUDO_FICHA = re.compile(
    r"ANAMNESE|EXAME\s+(?:F[ÍI]SICO|CL[ÍI]NICO)|PRESS[ÃA]O\s+ARTERIAL|ANTECEDENTES|HIST[ÓO]RI|MEDICAMENTO|\bFUMA",
    re.IGNORECASE,
)
_RE_TITULO_EXAME = re.compile(
    r"^\W*(?:TESTE|EXAME|LAUDO|AVALIA[ÇC][ÃA]O|RESULTADO)\s+(?:D[EO]\s+)?[^\n]{3,60}$", re.IGNORECASE | re.MULTILINE
)


def _primeiro(padroes: tuple[tuple[str, re.Pattern], ...], texto: str) -> Optional[str]:
    return next((nome for nome, padrao in padroes if padrao.search(texto)), None)


def _exame_sob_cabecalho_de_ficha(texto: str) -> Optional[str]:
    """O exame da página que só traz "FICHA MÉDICA" como cabeçalho. None se for ficha de verdade."""
    if not _RE_CABECALHO_FICHA.search(texto) or _RE_CONTEUDO_FICHA.search(texto):
        return None
    titulos = "\n".join(m.group(0) for m in _RE_TITULO_EXAME.finditer(texto))
    exames = tuple(t for t in TIPOS if t[0] not in ("voucher", "aso", "ficha_clinica", "encaminhamento"))
    return _primeiro(exames, titulos) or _primeiro(TITULOS_ALTERNATIVOS, titulos)


def _tracado(texto: str) -> Optional[str]:
    if _RE_FOLHA_EEG.search(texto):
        return "eletroencefalograma"
    for nome, padrao in _DERIVACOES:
        if len({m.group(1).upper() for m in padrao.finditer(texto)}) >= MIN_DERIVACOES:
            return nome
    if all(padrao.search(texto) for padrao in _RE_CURVA_ESPIROMETRIA):
        return "espirometria"
    return None


def _topo(texto: str) -> str:
    return "\n".join(texto.splitlines()[:LINHAS_TOPO])


def _papel_avulso(topo: str) -> bool:
    """E-mail impresso (cita ASO, ficha e exames, mas não é nenhum deles) ou recibo de entrega do ASO."""
    campos = {m.group(1).lower() for m in _RE_CABECALHO_EMAIL.finditer(topo)}
    return len(campos) >= 2 or bool(_RE_GMAIL.search(topo) or _RE_COMPROVANTE.search(topo))


def tipo_da_pagina(texto: str, palavras: int) -> str:
    if palavras < MIN_PALAVRAS:
        return "em_branco"
    topo = _topo(texto)
    if _papel_avulso(topo):
        return "outro"
    no_topo = _primeiro(TIPOS, topo)
    if no_topo in ("voucher", "aso"):
        return no_topo
    if _RE_ORIENTACOES.search(texto):
        return "outro"
    if _e_toxicologico(texto):
        return "toxicologico"  # laudo de laboratório: o topo diz "Laboratório", o painel prova o exame
    if no_topo == "ficha_clinica":
        return _exame_sob_cabecalho_de_ficha(texto) or no_topo
    if no_topo:
        return no_topo
    alternativo = _primeiro(TITULOS_ALTERNATIVOS, topo)
    if alternativo:
        return alternativo
    # Fora do topo, o termo mais acima na página; empate fica com a ordem da lista.
    achados = []
    for i, (nome, padrao) in enumerate(TIPOS):
        m = (_RE_TITULO_ASO if nome == "aso" else padrao).search(texto)
        if m:
            achados.append((m.start(), i, nome))
    if achados:
        return min(achados)[2]
    tipo = _tracado(texto) or _primeiro(TITULOS_ALTERNATIVOS, texto)
    if tipo is None and palavras <= MAX_PALAVRAS_ASSINATURA and _RE_FONOAUDIOLOGO.search(texto):
        tipo = "audiometria"
    return tipo or "outro"


# Regra (definida em 10/12/2026): ASO sempre primeiro, voucher sempre por último.
# O meio ainda é provisório.
ORDEM_TIPOS = (
    "aso",
    "ficha_clinica",
    "audiometria",
    "acuidade_visual",
    "espirometria",
    "eletrocardiograma",
    "eletroencefalograma",
    "imagem",
    "laboratorio",
    "toxicologico",
    "psicologico",
    "outro",
    "encaminhamento",
    "em_branco",
    "voucher",
)


# "Página 2/3", "Pág. 2 de 3", "Folha: 2/3". A data ("folha 10/12/2026") não conta.
_RE_NUMERACAO = re.compile(
    r"\b(?:P[ÁA]GINA|P[ÁA]G|FOLHA|FL)\b\.?\s*:?\s*(\d{1,2})\s*(?:/|DE\b)\s*(\d{1,2})(?!\d|\s*/)", re.IGNORECASE
)
# Resultado impresso do navegador: o rodapé é o endereço e, na linha de baixo, "9/10".
_RE_NUMERACAO_NAVEGADOR = re.compile(r"https?://\S+\s*\n\W*(\d{1,2})/(\d{1,2})\W*\Z", re.IGNORECASE)
Numeracao = Optional[tuple[int, int]]


def numeracao_impressa(texto: str) -> Numeracao:
    """(folha, total) que o próprio laudo imprime. None em laudo de folha única ou sem numeração."""
    m = _RE_NUMERACAO.search(texto) or _RE_NUMERACAO_NAVEGADOR.search(texto)
    if not m:
        return None
    folha, total = int(m.group(1)), int(m.group(2))
    return (folha, total) if total > 1 and 1 <= folha <= total else None


def herdar_da_continuacao(tipos: list[str], numeracoes: list[Numeracao]) -> list[str]:
    """A folha sem tipo ("outro") que continua a numeração da vizinha é do mesmo laudo que ela."""
    tipos = list(tipos)

    def _herda(i: int, vizinha: int) -> None:
        if not 0 <= vizinha < len(tipos) or tipos[i] != "outro" or tipos[vizinha] in ("outro", "em_branco"):
            return
        a, b = numeracoes[i], numeracoes[vizinha]
        if a and b and a[1] == b[1] and abs(a[0] - b[0]) == 1:
            tipos[i] = tipos[vizinha]

    for i in range(len(tipos)):
        _herda(i, i - 1)
    for i in reversed(range(len(tipos))):
        _herda(i, i + 1)
    return tipos


# Título de outro documento: a folha não é continuação da anterior.
_RE_OUTRO_DOCUMENTO = re.compile(
    r"^\W*(?:DECLARA[ÇC][ÃA]O|TERMO|QUESTION[ÁA]RIO|FORMUL[ÁA]RIO|RECEITU[ÁA]RIO|CHECK\s*-?LIST|CARTEIRA|CART[ÃA]O|FICHA|GUIA)\b"
    r"|ODONTOL|\bROMBERG|REP[ÚU]BLICA\s+FEDERATIVA|SEGURO\s+SOCIAL|COMUNICA[ÇC][ÃA]O\s+DE\s+DECIS[ÃA]O",
    re.IGNORECASE | re.MULTILINE,
)
_TIPOS_SEM_CONTINUACAO = ("outro", "em_branco", "aso", "voucher", "encaminhamento")
_RE_RESULTADO = re.compile(r"\b(?:RESULTADO|REFER[ÊE]NCIA|M[ÉE]TODO)\s*:", re.IGNORECASE)


def herdar_do_laudo_em_volta(tipos: list[str], paginas: list[tuple[str, int]], numeracoes: list[Numeracao]) -> list[str]:
    """
    A folha que não se identifica sozinha e está no meio de um laudo (23/12/2026):
    - sem título, entre duas folhas do mesmo exame: a 2ª de três da avaliação
      psicológica ia para o fim do documento;
    - só com as assinaturas, impressa do navegador: a 10/10 é do exame da 9/10,
      e não do laboratório que o cabeçalho cita.
    """
    tipos = list(tipos)
    for i in range(1, len(tipos)):
        texto, palavras = paginas[i]
        anterior, a, b = tipos[i - 1], numeracoes[i - 1], numeracoes[i]
        if anterior in _TIPOS_SEM_CONTINUACAO:
            continue
        if (tipos[i] == "laboratorio" and palavras <= MAX_PALAVRAS_ASSINATURA and _RE_NUMERACAO_NAVEGADOR.search(texto)
                and not _RE_RESULTADO.search(texto) and a and b and a[1] == b[1] and b[0] == a[0] + 1):
            tipos[i] = anterior
        elif tipos[i] == "outro" and i + 1 < len(tipos) and tipos[i + 1] == anterior:
            topo = _topo(texto)
            if not (_papel_avulso(topo) or _RE_ORIENTACOES.search(texto) or _RE_TITULO_EXAME.search(topo)
                    or _RE_OUTRO_DOCUMENTO.search(topo)):
                tipos[i] = anterior
    return tipos


def classificar_paginas(paginas: list[tuple[str, int]], numeracoes: list[Numeracao]) -> list[str]:
    """O tipo de cada página (texto, nº de palavras), com o que ela herda das vizinhas."""
    # O comprovante de recebimento sai do navegador junto com o ASO ("1/2" e "2/2") e continua não sendo ele.
    de_laudo = [None if _papel_avulso(_topo(texto)) else n for (texto, _), n in zip(paginas, numeracoes)]
    tipos = herdar_da_continuacao([tipo_da_pagina(*pagina) for pagina in paginas], de_laudo)
    return herdar_do_laudo_em_volta(tipos, paginas, de_laudo)


def _ordenar_folhas(paginas: list[int], numeracoes: list[Numeracao]) -> list[int]:
    """
    Põe em ordem as folhas numeradas de um mesmo grupo. Trabalha por trecho de
    folhas seguidas com o mesmo total: sem folha repetida, segue a numeração; com
    repetida (dois laudos de 2 folhas, ou número mal lido), só desvira o trecho
    que chegou de trás para a frente. Página sem número não sai do lugar.
    """
    saida: list[int] = []
    for total, trecho in groupby(paginas, key=lambda n: (numeracoes[n - 1] or (0, 0))[1]):
        trecho = list(trecho)
        folhas = [(numeracoes[n - 1] or (0, 0))[0] for n in trecho]
        if total and len(set(folhas)) == len(folhas):
            trecho = [n for _, n in sorted(zip(folhas, trecho))]
        elif total:
            passos = [b - a for a, b in zip(folhas, folhas[1:])]
            if sum(p < 0 for p in passos) > sum(p > 0 for p in passos):
                trecho.reverse()
        saida.extend(trecho)
    return saida


def ordem_por_tipo(tipos: list[str], numeracoes: Optional[list[Numeracao]] = None) -> list[int]:
    """
    Números (a partir de 1) das páginas originais na ordem nova. Dentro do tipo
    vale a numeração impressa no laudo; sem ela, a ordem de chegada.
    """
    posicao = {tipo: i for i, tipo in enumerate(ORDEM_TIPOS)}
    grupos: dict[int, list[int]] = {}
    for n, tipo in enumerate(tipos, start=1):
        grupos.setdefault(posicao.get(tipo, len(posicao)), []).append(n)
    numeracoes = numeracoes or [None] * len(tipos)
    return [n for grupo in sorted(grupos) for n in _ordenar_folhas(grupos[grupo], numeracoes)]


# ---------------------------------------------------------------------------
# Aplicar a ordem
# ---------------------------------------------------------------------------

def renumerar_markdown(markdown: str, ordem: list[int]) -> str:
    """O markdown com as páginas na `ordem`, numeradas de novo a partir de 1."""
    divisao = _dividir(markdown)
    if divisao is None or sorted(ordem) != sorted(divisao[1]):
        raise ValueError("ordem não corresponde às páginas do markdown")
    preambulo, trechos = divisao

    def _corpo(numero_novo: int, trecho: str) -> str:
        corpo = _RE_LEITURA.sub(lambda m: m.group(0).replace(f"pagina={m.group(1)}", f"pagina={numero_novo}", 1), trecho)
        # Sem as quebras das pontas: a última página não termina em quebra e,
        # levada para o meio, colaria o marcador seguinte na sua última linha.
        return f"\n<!-- pagina {numero_novo} -->\n{corpo.strip(chr(10))}"

    paginas = [_corpo(novo, trechos[original]) for novo, original in enumerate(ordem, start=1)]
    return "\n\n".join([preambulo.rstrip("\n"), *paginas]) if preambulo.strip() else "\n\n".join(paginas)


def renumerar_layout(linhas: list[list], ordem: list[int]) -> list[list]:
    """
    As linhas do layout agrupadas na `ordem` e com a página nova. A ordem das
    linhas dentro da página não muda: `layout_ocr.alinhar` pareia o layout com
    o markdown linha a linha.
    """
    nova_posicao = {original: novo for novo, original in enumerate(ordem, start=1)}
    por_pagina: dict[int, list[list]] = {}
    for linha in linhas:
        por_pagina.setdefault(int(linha[0]), []).append(linha)
    if set(por_pagina) - set(nova_posicao):
        raise ValueError("layout com página fora da ordem")
    return [[nova_posicao[original], *linha[1:]] for original in ordem for linha in por_pagina.get(original, [])]


def contar_paginas(conteudo: bytes) -> int:
    from PyPDF2 import PdfReader

    return len(PdfReader(io.BytesIO(conteudo)).pages)


def reordenar_pdf(conteudo: bytes, ordem: list[int]) -> bytes:
    """O PDF com as páginas na `ordem` (números do original, a partir de 1)."""
    from PyPDF2 import PdfReader, PdfWriter

    leitor = PdfReader(io.BytesIO(conteudo))
    if sorted(ordem) != list(range(1, len(leitor.pages) + 1)):
        raise ValueError("ordem não corresponde às páginas do PDF")
    escritor = PdfWriter()
    for numero in ordem:
        escritor.add_page(leitor.pages[numero - 1])
    saida = io.BytesIO()
    escritor.write(saida)
    return saida.getvalue()


def aplicar(markdown: str, layout: list[list], conteudo_pdf: bytes) -> Optional[tuple[str, list[list], dict]]:
    """
    Classifica as páginas e devolve (markdown, layout, reordenacao) já na ordem
    nova. `reordenacao` vai para o resultado do documento:

        {"versao": 1, "estrategia": "por_tipo", "alterada": bool,
         "ordem": [nº original da 1ª página nova, ...],
         "tipos": [tipo da página original 1, 2, ...]}

    None quando não dá para reordenar com segurança. Quando a ordem não muda, o
    markdown e o layout voltam intactos e `alterada` é False (a aba mostra a
    classificação mesmo assim).
    """
    divisao = _dividir(markdown)
    if divisao is None:
        return None
    _, trechos = divisao
    total = len(trechos)
    if contar_paginas(conteudo_pdf) != total:
        return None

    paginas = [_texto_e_palavras(trechos[n]) for n in range(1, total + 1)]
    numeracoes = [numeracao_impressa(texto) for texto, _ in paginas]
    tipos = classificar_paginas(paginas, numeracoes)
    ordem = ordem_por_tipo(tipos, numeracoes)
    alterada = ordem != list(range(1, total + 1))
    reordenacao = {"versao": VERSAO, "estrategia": ESTRATEGIA, "alterada": alterada, "ordem": ordem, "tipos": tipos}
    if not alterada:
        return markdown, layout, reordenacao

    # Confere que o PDF se deixa regravar antes de mexer na numeração: se a
    # numeração mudasse e o arquivo não, tudo apontaria para a página errada.
    reordenar_pdf(conteudo_pdf, ordem)
    return renumerar_markdown(markdown, ordem), renumerar_layout(layout, ordem), reordenacao


# ---------------------------------------------------------------------------
# Reenvio do mesmo arquivo: refazer só a ordem
# ---------------------------------------------------------------------------

def _trocar_paginas(valor: Any, nova_posicao: dict[int, int]) -> Any:
    """Cópia de `valor` com os números de página trocados (`pagina` e `paginas_sem_exame`)."""
    if isinstance(valor, list):
        return [_trocar_paginas(item, nova_posicao) for item in valor]
    if not isinstance(valor, dict):
        return valor
    saida = {}
    for chave, item in valor.items():
        if chave == "pagina" and isinstance(item, int):
            saida[chave] = nova_posicao[item]
        elif chave == "paginas_sem_exame" and isinstance(item, list):
            trocadas = [nova_posicao[p] if isinstance(p, int) else p for p in item]
            saida[chave] = sorted(trocadas, key=lambda p: (p is None, p or 0))
        else:
            saida[chave] = _trocar_paginas(item, nova_posicao)
    return saida


def refazer(resultado: dict, layout: Optional[dict], conteudo_pdf: bytes) -> Optional[tuple[dict, Optional[dict]]]:
    """
    (resultado, layout) reaproveitados de um envio anterior do mesmo arquivo, com
    as páginas na ordem da regra atual e sem refazer OCR nem IA. `conteudo_pdf` é
    o arquivo como a clínica mandou.

    Volta primeiro à ordem de chegada, que é a base da classificação e do
    desempate, e troca junto as páginas que a análise já gravou (outra pessoa,
    data do exame). None quando a ordem já é a da regra atual ou não dá para
    refazer: quem chama segue com o resultado como estava.
    """
    anterior = resultado.get("reordenacao_paginas") or {}
    if anterior.get("versao") == VERSAO:
        return None
    ocr = resultado.get("ocr_result") or {}
    divisao = _dividir(ocr.get("text") or "")
    if divisao is None:
        return None
    chegada = list(range(1, len(divisao[1]) + 1))
    ordem_anterior = (anterior.get("ordem") if anterior.get("alterada") else None) or chegada
    volta = [ordem_anterior.index(n) + 1 for n in chegada]
    linhas = (layout or {}).get("linhas") or []
    aplicado = aplicar(renumerar_markdown(ocr["text"], volta), renumerar_layout(linhas, volta), conteudo_pdf)
    if aplicado is None:
        return None
    markdown, linhas, reordenacao = aplicado

    # Página do resultado anterior -> página original -> página na ordem nova.
    nova_posicao = {n: reordenacao["ordem"].index(original) + 1 for n, original in enumerate(ordem_anterior, start=1)}
    resultado = _trocar_paginas({k: v for k, v in resultado.items() if k != "reordenacao_paginas"}, nova_posicao)
    resultado["ocr_result"] = {**resultado["ocr_result"], "text": markdown}
    resultado["reordenacao_paginas"] = reordenacao
    if layout:
        layout = {**_trocar_paginas({k: v for k, v in layout.items() if k != "linhas"}, nova_posicao), "linhas": linhas}
    return resultado, layout
