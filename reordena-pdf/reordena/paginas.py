"""
O que se sabe de cada página: a leitura do OCR (cara, guardada em disco) e as
pistas derivadas dela (baratas, recalculadas a cada consulta).

A separação é proposital: mudar uma heurística de tipo ou de paginação não pede
outra ida ao Textract, só recarregar a página.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Optional

# Formato do markdown do ProntuAI (ver `ocr_service.textract_to_markdown`):
#   <!-- pagina 3 -->
#   <!-- leitura pagina=3 confianca=91.4 palavras=812 baixa=0.12 -->
_RE_PAGINA = re.compile(r"<!--\s*pagina\s+(\d+)\s*-->")
_RE_LEITURA = re.compile(
    r"<!--\s*leitura\s+pagina=(\d+)\s+confianca=([\d.]+)\s+palavras=(\d+)\s+baixa=([\d.]+)\s*-->"
)


@dataclass
class Leitura:
    numero: int  # posição no PDF original, a partir de 1
    texto: str = ""
    confianca: float = 0.0
    palavras: int = 0
    baixa: float = 0.0
    # Linhas com posição, no formato de `layout_ocr.linhas_textract`:
    # [pagina, x, y, w, h, [[x, w], ...]] em décimos de milésimo da página.
    linhas: list[list] = field(default_factory=list)

    def para_json(self) -> dict:
        return asdict(self)

    @classmethod
    def de_json(cls, dados: dict) -> "Leitura":
        return cls(**dados)


def dividir_markdown(markdown: str, layout: list[list], total_paginas: int) -> list[Leitura]:
    """
    Quebra o markdown do OCR em uma `Leitura` por página. Página que o OCR não
    marcou (não deveria acontecer no caminho síncrono) sai vazia, para a lista
    ter sempre o tamanho do PDF.
    """
    leituras = {n: Leitura(numero=n) for n in range(1, total_paginas + 1)}

    partes = _RE_PAGINA.split(markdown)
    # split com grupo: [antes, n1, texto1, n2, texto2, ...]
    for numero, trecho in zip(partes[1::2], partes[2::2]):
        leitura = leituras.get(int(numero))
        if leitura is None:
            continue
        if m := _RE_LEITURA.search(trecho):
            leitura.confianca = float(m.group(2))
            leitura.palavras = int(m.group(3))
            leitura.baixa = float(m.group(4))
        texto = _RE_LEITURA.sub("", trecho)
        leitura.texto = "\n".join(l for l in texto.splitlines() if l.strip()).strip()

    for linha in layout:
        if (leitura := leituras.get(linha[0])) is not None:
            leitura.linhas.append(linha)

    return [leituras[n] for n in sorted(leituras)]


# ---------------------------------------------------------------------------
# Pistas para ordenar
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

_RE_PAGINACAO = re.compile(
    r"\b(?:P[ÁA]G(?:INA)?|FOLHA|FL)\.?\s*(\d{1,3})\s*(?:DE|/)\s*(\d{1,3})\b", re.IGNORECASE
)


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


def tipo_da_pagina(leitura: Leitura) -> str:
    if leitura.palavras < MIN_PALAVRAS:
        return "em_branco"
    topo = "\n".join(leitura.texto.splitlines()[:LINHAS_TOPO])
    if len(set(m.group(1).lower() for m in _RE_CABECALHO_EMAIL.finditer(topo))) >= 2:
        return "outro"  # e-mail impresso: cita ASO, ficha e exames, mas não é nenhum deles
    no_topo = next((nome for nome, padrao in TIPOS if padrao.search(topo)), None)
    if no_topo in ("voucher", "aso"):
        return no_topo
    if _e_toxicologico(leitura.texto):
        return "toxicologico"  # laudo de laboratório: o topo diz "Laboratório", o painel prova o exame
    if no_topo:
        return no_topo
    # Fora do topo, o termo mais acima na página; empate fica com a ordem da lista.
    achados = [(m.start(), i, nome) for i, (nome, padrao) in enumerate(TIPOS) if (m := padrao.search(leitura.texto))]
    return min(achados)[2] if achados else "outro"


def paginacao(leitura: Leitura) -> Optional[tuple[int, int]]:
    """'Página 2 de 3' impresso na página, quando há e faz sentido."""
    for m in _RE_PAGINACAO.finditer(leitura.texto):
        atual, total = int(m.group(1)), int(m.group(2))
        if 1 <= atual <= total:
            return atual, total
    return None


@dataclass
class Pagina:
    """Leitura + pistas. É o que as estratégias de ordenação recebem."""

    leitura: Leitura
    tipo: str
    paginacao: Optional[tuple[int, int]]

    @property
    def numero(self) -> int:
        return self.leitura.numero

    @classmethod
    def de_leitura(cls, leitura: Leitura) -> "Pagina":
        return cls(leitura=leitura, tipo=tipo_da_pagina(leitura), paginacao=paginacao(leitura))

    def resumo(self) -> dict:
        linhas = [l.lstrip("# ").strip() for l in self.leitura.texto.splitlines()]
        return {
            "numero": self.numero,
            "tipo": self.tipo,
            "paginacao": self.paginacao,
            "confianca": self.leitura.confianca,
            "palavras": self.leitura.palavras,
            "baixa": self.leitura.baixa,
            "titulo": next((l for l in linhas if l), ""),
            "trecho": "\n".join(linhas[:8]),
        }
