"""
Marca da 1B do formulário OIT ("RADIOGRAFIA NORMAL: SIM / NÃO") lida na imagem do PDF (21/12/2026).

O OCR perde a caixa pintada (preta ou verde) e o ✓: o texto traz "Sim (finalizar leitura) Não (passe para a seção 2)"
sem marca e o leitor (`qual_rx`) fica em "ilegivel". Em 15/11–15/12/2026 eram ~115 RX de tórax sem conclusão só por
isso. Aqui, no processamento, quando o texto não decide: renderiza com o Ghostscript só a página da 1B e compara a
tinta na caixa à esquerda de cada opção. A caixa marcada tem muito mais tinta que a vazia.

Calibrado em 30 PDFs de produção conferidos um a um na imagem e conferido com este código (Ghostscript) nos 14 que
o texto não resolve: as 11 caixas pintadas (preta, verde, ✓ cinza grande) lidas certas, 0 erradas; o ✓ pequeno fica
"ilegivel" como antes. Nenhum dos 30 tinha o NÃO marcado: a regra
é simétrica, mas o lado "alterado" não foi visto em documento real.

Resultado gravado no layout do documento (`documento_layout`, chave `marcas`), que a tela, a fila do médico e as
features já recebem: `extrair_caso` usa a marca só quando o texto deu "ilegivel". Nada do documento sai da máquina.
"""
from __future__ import annotations

import logging
import re
import subprocess
from typing import Any, Optional

import numpy as np

from app.services import layout_ocr
from app.services.conduta.leitores import qual_rx

logger = logging.getLogger(__name__)

VERSAO = 1
DPI = 110
TIMEOUT_S = 20
# Pixel com cinza abaixo disso é tinta. Com 128 a caixa verde e o ✓ cinza quase somem no cinza do Ghostscript
# (0,01 de tinta); com 160 entram e o fundo dos escaneados ainda não.
_LIMIAR_TINTA = 160
# Caixa marcada: pelo menos 0,05 a mais de tinta que a outra e 1,8 vez a dela. Nos 11 PDFs com a caixa pintada
# (21/12/2026): marcadas 0,23–0,40, vazias 0,04–0,14.
_DIFERENCA_MINIMA = 0.05
_RAZAO_MINIMA = 1.8
# E a marcada precisa ter tinta de caixa pintada: no lote da staging (21/12/2026) uma folha escaneada com as duas
# caixas vazias deu SIM 0,14 × NÃO 0,07, só porque a borda do SIM saiu mais escura, e passava pela razão. Vazias vão
# até 0,14 e marcadas começam em 0,23. `extrair_caso._TINTA_MINIMA_OIT` repete este valor (o leitor roda fora do
# back-end no treino).
TINTA_MINIMA_MARCADA = 0.18

_RX_1B = re.compile(r"RADIO(?:GRAFIA|LOGIA) NORMAL")
_RX_FIM_1B = re.compile(r"\b2A\b|ALGUMA ANORMALIDADE")
_RX_INSTRUCAO = re.compile(r"FINALIZ|PASSE|SECAO")
_OPCOES = (("SIM", re.compile(r"\bSIM\b")), ("NAO", re.compile(r"\bNAO\b")))


def _opcoes_da_1b(linhas: list) -> Optional[tuple[int, dict[str, tuple[float, float, float]]]]:
    """(página, {"SIM": (x da palavra, y, h), "NAO": ...}) em coordenadas do layout (0–10000)."""
    k1 = next((k for k, l in enumerate(linhas) if _RX_1B.search(qual_rx._norm(l.texto))), None)
    if k1 is None:
        return None
    pagina = linhas[k1].pagina
    opcoes: dict[str, tuple[float, float, float]] = {}
    for l in linhas[max(0, k1 - 2):k1 + 12]:
        if l.pagina != pagina:
            continue
        t = qual_rx._norm(l.texto)
        if _RX_FIM_1B.search(t) and opcoes:
            break
        for nome, rx in _OPCOES:
            m = rx.search(t)
            # Linha da opção: traz a instrução ("finalizar a leitura", "passe para a seção 2") ou é só a palavra.
            if m and nome not in opcoes and (_RX_INSTRUCAO.search(t) or len(t) < 12):
                x, y, w, h = l.caixa
                opcoes[nome] = (x + w * m.start() / max(len(t), 1), y, h)
    return (pagina, opcoes) if len(opcoes) == 2 else None


def _renderizar(pdf: str, pagina: int) -> Optional[np.ndarray]:
    """A página em tons de cinza (0–255), pelo Ghostscript. CropBox: a mesma área que o Textract leu."""
    cmd = ["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dUseCropBox", "-sDEVICE=pgmraw", f"-r{DPI}",
           f"-dFirstPage={pagina}", f"-dLastPage={pagina}", "-sOutputFile=-", pdf]
    saida = subprocess.run(cmd, capture_output=True, timeout=TIMEOUT_S, check=True).stdout
    # Cabeçalho PGM: "P5", largura, altura, máximo, cada um seguido de espaço; o Ghostscript põe um "# comentário".
    m = re.match(rb"P5\s+(?:#[^\n]*\n\s*)*(\d+)\s+(?:#[^\n]*\n\s*)*(\d+)\s+(?:#[^\n]*\n\s*)*(\d+)\s", saida)
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    dados = saida[m.end():m.end() + w * h]
    if len(dados) < w * h:
        return None
    return np.frombuffer(dados, dtype=np.uint8).reshape(h, w)


def _tinta(img: np.ndarray, x0: float, x1: float, y0: float, y1: float) -> float:
    H, W = img.shape
    reg = img[max(0, int(y0 / 1e4 * H)):max(0, int(y1 / 1e4 * H)) + 1,
              max(0, int(x0 / 1e4 * W)):max(0, int(x1 / 1e4 * W)) + 1]
    return float((reg < _LIMIAR_TINTA).mean()) if reg.size else 0.0


def decidir(tinta_sim: float, tinta_nao: float) -> Optional[str]:
    """normal (SIM marcado), alterado (NÃO marcado) ou None (sem diferença clara)."""
    for marcada, vazia, resultado in ((tinta_sim, tinta_nao, "normal"), (tinta_nao, tinta_sim, "alterado")):
        if (marcada >= TINTA_MINIMA_MARCADA and marcada - vazia >= _DIFERENCA_MINIMA
                and marcada >= _RAZAO_MINIMA * vazia):
            return resultado
    return None


def ler(pdf: str, markdown: str, layout: Any) -> Optional[dict[str, Any]]:
    """{"resultado": normal|alterado|None, "pagina", "tinta_sim", "tinta_nao", "versao"}; None quando não se aplica
    (o texto já decide, sem formulário OIT com 1B, sem layout)."""
    if qual_rx.ler(markdown or "").get("rx_torax_oit") != "ilegivel":
        return None
    linhas = layout_ocr.alinhar(markdown or "", layout)
    achado = _opcoes_da_1b(linhas) if linhas else None
    if achado is None:
        return None
    pagina, opcoes = achado
    img = _renderizar(pdf, pagina)
    if img is None:
        return None
    H, W = img.shape
    tinta = {}
    for nome, (x, y, h) in opcoes.items():
        lado = h * H / W  # a caixa é quadrada: a altura da linha em unidades da largura
        tinta[nome] = round(_tinta(img, x - 2.4 * lado, x - 0.1 * lado, y - 0.3 * h, y + 1.3 * h), 4)
    return {"resultado": decidir(tinta["SIM"], tinta["NAO"]), "pagina": pagina, "tinta_sim": tinta["SIM"],
            "tinta_nao": tinta["NAO"], "versao": VERSAO}


def anotar_layout(layout: Optional[dict], pdf: Optional[str], markdown: str) -> None:
    """Grava em `layout["marcas"]["oit_1b"]` a leitura da imagem. Nunca levanta: falha só deixa a 1B como estava."""
    if not isinstance(layout, dict) or not pdf or "oit_1b" in (layout.get("marcas") or {}):
        return
    try:
        marca = ler(pdf, markdown, layout)
    except Exception as erro:  # noqa: BLE001 — o processamento do documento não depende disto
        logger.warning("[OIT] Marca da 1B não lida na imagem: %s", type(erro).__name__)
        return
    if marca is not None:
        layout.setdefault("marcas", {})["oit_1b"] = marca


def resultado(layout: Any) -> Optional[str]:
    """A marca da 1B gravada no layout: normal, alterado ou None. Com a tinta gravada, decide de novo pela regra
    atual: a marca gravada antes do piso de tinta não precisa ser refeita."""
    marcas = layout.get("marcas") if isinstance(layout, dict) else None
    marca = marcas.get("oit_1b") if isinstance(marcas, dict) else None
    if not isinstance(marca, dict):
        return None
    sim, nao = marca.get("tinta_sim"), marca.get("tinta_nao")
    if isinstance(sim, (int, float)) and isinstance(nao, (int, float)):
        return decidir(float(sim), float(nao))
    v = marca.get("resultado")
    return v if v in ("normal", "alterado") else None
