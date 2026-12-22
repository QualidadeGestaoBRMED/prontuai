"""Marca da 1B do RX OIT lida na imagem do PDF (app/services/marca_oit_imagem.py, 21/12/2026).

PDF sintético: uma página com a caixa do SIM pintada (ou a do NÃO) e a outra só com a borda, nas posições que o layout
dá às linhas "SIM (finalizar a leitura)" e "NÃO (passe para a seção 2)".
"""
import shutil

import pytest

from app.services import marca_oit_imagem as moi

pytestmark = pytest.mark.skipif(shutil.which("gs") is None, reason="Ghostscript ausente")

LARG, ALT = 612, 792
MARKDOWN = ("RADIOGRAFIA DE TORAX PADRAO OIT\nLEITURA OIT\n1B RADIOGRAFIA NORMAL\nSIM (finalizar a leitura)\n"
            "NÃO (passe para a seção 2)\n2A ALGUMA ANORMALIDADE DE PARÊNQUIMA CONSISTENTE COM PNEUMOCONIOSE\n")
# Uma caixa (página, x, y, w, h, em 1/10000 da página) por linha do markdown, na ordem.
SIM, NAO = (2000, 1700, 2000, 100), (5000, 1700, 2200, 100)
LAYOUT = {"versao": 1, "linhas": [[1, 1000, 900, 4000, 100, []], [1, 1000, 1100, 2000, 100, []],
                                  [1, 1000, 1500, 3000, 100, []],
                                  [1, *SIM, []], [1, *NAO, []], [1, 1000, 2100, 7000, 100, []]]}


def _caixa_pdf(caixa_linha, preenchida: bool) -> str:
    """A caixa de marcar à esquerda da opção, em pontos do PDF (origem embaixo)."""
    x, y, _, h = caixa_linha
    x0, x1 = (x - 230) / 1e4 * LARG, (x - 40) / 1e4 * LARG
    topo, base = (y - 10) / 1e4 * ALT, (y + 110) / 1e4 * ALT
    ret = f"{x0:.1f} {ALT - base:.1f} {x1 - x0:.1f} {base - topo:.1f} re"
    return f"{ret} f" if preenchida else f"0.8 w {ret} S"


def _pdf(tmp_path, marcada: str) -> str:
    conteudo = "\n".join([_caixa_pdf(SIM, marcada == "SIM"), _caixa_pdf(NAO, marcada == "NAO")]).encode()
    objetos = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {LARG} {ALT}] /Contents 4 0 R >>".encode(),
               b"<< /Length %d >>\nstream\n" % len(conteudo) + conteudo + b"\nendstream"]
    saida, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, obj in enumerate(objetos, 1):
        offsets.append(len(saida))
        saida += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(saida)
    saida += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    saida += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    saida += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, xref)
    arq = tmp_path / "oit.pdf"
    arq.write_bytes(bytes(saida))
    return str(arq)


@pytest.mark.parametrize("marcada, esperado", [("SIM", "normal"), ("NAO", "alterado")])
def test_caixa_pintada_decide_a_1b(tmp_path, marcada, esperado):
    r = moi.ler(_pdf(tmp_path, marcada), MARKDOWN, LAYOUT)
    assert r["resultado"] == esperado and r["pagina"] == 1


def test_duas_caixas_vazias_nao_decidem(tmp_path):
    assert moi.ler(_pdf(tmp_path, "nenhuma"), MARKDOWN, LAYOUT)["resultado"] is None


def test_texto_que_ja_decide_nao_abre_o_pdf(tmp_path):
    md = MARKDOWN.replace("SIM (finalizar", "(X) SIM (finalizar")
    assert moi.ler(str(tmp_path / "nao_existe.pdf"), md, LAYOUT) is None


def test_falha_no_pdf_nao_quebra_o_processamento(tmp_path):
    layout = {**LAYOUT}
    moi.anotar_layout(layout, str(tmp_path / "nao_existe.pdf"), MARKDOWN)
    assert "marcas" not in layout


@pytest.mark.parametrize("tinta_sim, tinta_nao, esperado", [
    # medidas reais da calibração (21/12/2026)
    (0.342, 0.077, "normal"), (0.227, 0.036, "normal"), (0.364, 0.141, "normal"),
    (0.124, 0.111, None), (0.095, 0.101, None), (0.030, 0.046, None),
    # lote da staging: as duas caixas vazias, a borda do SIM mais escura
    (0.1404, 0.0653, None), (0.066, 0.0, None),
])
def test_decisao_pela_tinta(tinta_sim, tinta_nao, esperado):
    assert moi.decidir(tinta_sim, tinta_nao) == esperado


def test_marca_gravada_chega_nas_features_e_na_tela(tmp_path):
    layout = {**LAYOUT}
    moi.anotar_layout(layout, _pdf(tmp_path, "SIM"), MARKDOWN)
    assert layout["marcas"]["oit_1b"]["resultado"] == "normal"

    from app.services import resultado_laudos as rl
    from app.services.conduta import conduta_sugerida as cs
    f = cs.features_do_documento(MARKDOWN, None, usar_llm=False, layout=layout)
    assert (f["rx_torax__oit"], f["rx_torax__conclusao"]) == ("normal", "normal")
    # Sem a marca gravada, como antes.
    f = cs.features_do_documento(MARKDOWN, None, usar_llm=False, layout=LAYOUT)
    assert (f["rx_torax__oit"], f["rx_torax__conclusao"]) == ("ilegivel", "sem_conclusao")

    p = rl.avaliar(MARKDOWN, ["RADIOGRAFIA DE TÓRAX - PADRÃO OIT"], layout=layout)[0]["parametros"][0]
    assert p["situacao"] == "normal" and rl.MARCA_OIT_NA_IMAGEM in p["detalhe"]


def test_marca_gravada_antes_do_piso_de_tinta_nao_vale():
    """Marca gravada como "normal" antes do piso (caixas vazias): a tela e as features decidem de novo pela tinta."""
    marca = {"resultado": "normal", "pagina": 1, "tinta_sim": 0.1404, "tinta_nao": 0.0653, "versao": 1}
    layout = {**LAYOUT, "marcas": {"oit_1b": marca}}
    assert moi.resultado(layout) is None

    from app.services.conduta import conduta_sugerida as cs
    f = cs.features_do_documento(MARKDOWN, None, usar_llm=False, layout=layout)
    assert f["rx_torax__oit"] == "ilegivel"


def test_piso_de_tinta_igual_no_leitor_do_treino():
    from app.services.conduta.leitores import extrair_caso
    assert extrair_caso._TINTA_MINIMA_OIT == moi.TINTA_MINIMA_MARCADA
