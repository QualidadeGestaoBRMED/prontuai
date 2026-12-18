"""
Reordenação das páginas do PDF no envio da clínica (STC-1347, só staging por ora).

O PDF chega na ordem em que a clínica escaneou. Este passo, logo depois do OCR
por página, classifica cada página pelo texto lido e regrava o documento com o
ASO primeiro, o voucher por último e o resto agrupado por tipo, mantendo a ordem
dentro de cada grupo.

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
from typing import Optional

VERSAO = 1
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


def tipo_da_pagina(texto: str, palavras: int) -> str:
    if palavras < MIN_PALAVRAS:
        return "em_branco"
    topo = "\n".join(texto.splitlines()[:LINHAS_TOPO])
    if len(set(m.group(1).lower() for m in _RE_CABECALHO_EMAIL.finditer(topo))) >= 2:
        return "outro"  # e-mail impresso: cita ASO, ficha e exames, mas não é nenhum deles
    no_topo = next((nome for nome, padrao in TIPOS if padrao.search(topo)), None)
    if no_topo in ("voucher", "aso"):
        return no_topo
    if _e_toxicologico(texto):
        return "toxicologico"  # laudo de laboratório: o topo diz "Laboratório", o painel prova o exame
    if no_topo:
        return no_topo
    # Fora do topo, o termo mais acima na página; empate fica com a ordem da lista.
    achados = [(m.start(), i, nome) for i, (nome, padrao) in enumerate(TIPOS) if (m := padrao.search(texto))]
    return min(achados)[2] if achados else "outro"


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


def ordem_por_tipo(tipos: list[str]) -> list[int]:
    """Números (a partir de 1) das páginas originais na ordem nova. Empate mantém a ordem de chegada."""
    posicao = {tipo: i for i, tipo in enumerate(ORDEM_TIPOS)}
    return sorted(range(1, len(tipos) + 1), key=lambda n: (posicao.get(tipos[n - 1], len(posicao)), n))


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

    tipos = [tipo_da_pagina(*_texto_e_palavras(trechos[n])) for n in range(1, total + 1)]
    ordem = ordem_por_tipo(tipos)
    alterada = ordem != list(range(1, total + 1))
    reordenacao = {"versao": VERSAO, "estrategia": ESTRATEGIA, "alterada": alterada, "ordem": ordem, "tipos": tipos}
    if not alterada:
        return markdown, layout, reordenacao

    # Confere que o PDF se deixa regravar antes de mexer na numeração: se a
    # numeração mudasse e o arquivo não, tudo apontaria para a página errada.
    reordenar_pdf(conteudo_pdf, ordem)
    return renumerar_markdown(markdown, ordem), renumerar_layout(layout, ordem), reordenacao
