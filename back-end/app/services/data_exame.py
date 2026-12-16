"""
Exame de laboratório com coleta muito anterior ao ASO: aviso no exame e rejeição pela IA.

O erro relatado pela operação: a clínica anexa exame do ano anterior e a IA aprova,
porque a comparação olha só o nome do exame, e a checklist de campos só diz se existe
alguma data no documento.

O chamador grava `data_antiga` no item e, com `REJEITA`, a IA rejeita o documento
(decisão de 05/11/2026, STC-991): coleta 180 dias ou mais antes do ASO. Há exame antigo
aceito de propósito, e é o revisor quem libera, com o motivo externo "cliente autorizou".
Não muda faltantes nem confiança. Não chama API e não envia dado a ninguém; roda sobre o
markdown local.

Por que 180: na cópia de produção de 03/11, dos 4.553 documentos com coleta lida, 99%
têm a coleta até 16 dias antes do ASO, 17 ficam entre 31 e 102 dias, nenhum entre 103 e
316, e 5 entre 317 e 371. Qualquer corte entre 103 e 316 separa os mesmos 5.

Só olha o exame com resultado no PDF (`evidencia == "com_resultado"`) e só a data com
o rótulo "coleta": data solta é frágil, o histórico de resultados do laudo traz anos
anteriores na mesma página e o OCR erra dígito. Havendo mais de um laudo do exame, vale
a coleta mais recente: um laudo novo no PDF basta para não avisar.

Medido por replay no texto gravado dos envios desde 14/09/2026 (cópia de produção de
03/11): ver os números em `tests/test_data_exame.py`.
"""
from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any, Optional

from app.services import evidencia_laboratorio

# Desliga o aviso sem deploy de código: DATA_EXAME_AVISO=false.
HABILITADA = os.getenv("DATA_EXAME_AVISO", "true").strip().lower() not in ("0", "false", "nao", "no")
# Mantém o aviso e volta a só avisar, sem rejeitar: DATA_EXAME_REJEITA=false.
REJEITA = os.getenv("DATA_EXAME_REJEITA", "true").strip().lower() not in ("0", "false", "nao", "no")

try:
    LIMITE_DIAS = int(os.getenv("DATA_EXAME_LIMITE_DIAS", "180"))
except ValueError:
    LIMITE_DIAS = 180

# Mais velho que isso é data de outra coisa mal associada ao rótulo, não coleta.
MAX_IDADE = timedelta(days=5 * 365)

REFERENCIA_ASO = "aso"
REFERENCIA_PROCESSAMENTO = "processamento"

_PAGINA = re.compile(r"<!--\s*pagina\s+\d+\s*-->")
_DATA = r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})\b"
# O rótulo e a data podem vir separados por "Data:" ou por coluna de tabela do OCR.
# A coluna seguinte pode ser a de nascimento: a data dela não é a da coleta.
_COLETA = re.compile(r"\bCOLET(?:A|ADO|ADA)\b((?:(?!NASC)[^0-9]){0,25})" + _DATA)
_DATA_SOLTA = re.compile(r"(?<![\d/.-])" + _DATA)
_ASO = re.compile(r"\bATESTADO\s+DE\s+SAUDE\s+OCUPACIONAL\b|\bA\.?S\.?O\.?\b")
_LINHA_NAO_E_DO_ASO = re.compile(r"NASC|VALIDADE|ADMISS")


def _sem_acento(texto: str) -> str:
    """Maiúsculo e sem acento, mantendo a pontuação de que as datas dependem."""
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)).upper()


def _data(dia: str, mes: str, ano: str) -> Optional[date]:
    numero = int(ano)
    try:
        return date(numero + 2000 if numero < 100 else numero, int(mes), int(dia))
    except ValueError:
        return None


def _paginas(markdown: str) -> list[str]:
    """As páginas do markdown; sem marcador, o documento inteiro é uma página só."""
    return [p for p in _PAGINA.split(markdown) if p.strip()]


def coletas(texto: str, hoje: date) -> list[date]:
    """As datas de coleta plausíveis do texto: nem futuras, nem velhas demais."""
    normalizado = _sem_acento(texto)
    datas = (_data(*m.group(2, 3, 4)) for m in _COLETA.finditer(normalizado))
    return [d for d in datas if d and hoje - MAX_IDADE <= d <= hoje]


def data_do_aso(markdown: str, hoje: date) -> Optional[date]:
    """
    A data mais recente da página do ASO, sem contar nascimento e validade.

    O ASO também imprime a data de cada exame da lista, sempre iguais ou anteriores à
    dele; por isso a mais recente. Em dúvida o erro é para menos: uma data do ASO mal
    lida como antiga encurta a diferença e deixa de avisar, em vez de avisar à toa.
    """
    candidatas: list[date] = []
    for pagina in _paginas(markdown):
        normalizada = _sem_acento(pagina)
        if not _ASO.search(normalizada):
            continue
        for linha in normalizada.splitlines():
            if _LINHA_NAO_E_DO_ASO.search(linha):
                continue
            for m in _DATA_SOLTA.finditer(linha):
                data = _data(*m.groups())
                if data and hoje - MAX_IDADE <= data <= hoje:
                    candidatas.append(data)
        if candidatas:
            break  # a primeira página do ASO; as seguintes podem ser laudos que o citam
    return max(candidatas) if candidatas else None


def coleta_do_exame(
    paginas: list[tuple[str, "evidencia_laboratorio.MarkdownIndexado"]],
    exame: str,
    termos: Iterable[str],
    hoje: date,
) -> Optional[date]:
    """Coleta mais recente entre as páginas onde o exame tem resultado."""
    achadas: list[date] = []
    for texto, indexada in paginas:
        evidencia, _linha = evidencia_laboratorio.avaliar(indexada, exame, termos)
        if evidencia == evidencia_laboratorio.COM_RESULTADO:
            achadas.extend(coletas(texto, hoje))
    return max(achadas) if achadas else None


def anotar_comparativo(
    comparativo: list[dict[str, Any]],
    markdown: str,
    sinonimos_de: Callable[[str], Iterable[str]] = lambda _chave: (),
    hoje: Optional[date] = None,
    limite_dias: Optional[int] = None,
) -> list[str]:
    """
    Grava `data_antiga` nos exames com coleta antiga, no próprio dict, e devolve os
    nomes. Precisa rodar depois de `evidencia_laboratorio.anotar_comparativo`, que diz
    quais exames têm resultado no PDF. `hoje` e `limite_dias` existem para o replay.
    """
    candidatos = [
        item for item in comparativo
        if item.get("status") == "encontrado"
        and item.get("evidencia") == evidencia_laboratorio.COM_RESULTADO
        and item.get("exame")
    ]
    if not candidatos or not markdown:
        return []
    hoje = hoje or date.today()
    limite = LIMITE_DIAS if limite_dias is None else limite_dias
    aso = data_do_aso(markdown, hoje)
    referencia = aso or hoje
    paginas = [(p, evidencia_laboratorio.MarkdownIndexado(p)) for p in _paginas(markdown)]

    antigos: list[str] = []
    for item in candidatos:
        termos = evidencia_laboratorio.termos_do_item(item["exame"], sinonimos_de)
        coleta = coleta_do_exame(paginas, item["exame"], termos, hoje)
        if coleta is None:
            continue
        dias = (referencia - coleta).days
        if dias >= limite:
            item["data_antiga"] = {
                "data_exame": coleta.strftime("%d/%m/%Y"),
                "data_referencia": referencia.strftime("%d/%m/%Y"),
                "referencia": REFERENCIA_ASO if aso else REFERENCIA_PROCESSAMENTO,
                "dias": dias,
            }
            antigos.append(item["exame"])
    return antigos


def motivo_rejeicao(comparativo: Iterable[dict[str, Any]]) -> str:
    """A frase que vai na mensagem da IA. Só nome do exame e dias: a data é do exame,
    não identifica o paciente, mas a mensagem também vai ao log."""
    partes = [
        f"{item['exame']} ({item['data_antiga']['dias']} dias)"
        for item in comparativo
        if isinstance(item, dict) and item.get("data_antiga")
    ]
    if not partes:
        return ""
    rotulo = "Exame coletado" if len(partes) == 1 else "Exames coletados"
    # Sem a data do ASO, a conta foi feita contra a data da análise.
    sem_aso = any(
        item.get("data_antiga", {}).get("referencia") == REFERENCIA_PROCESSAMENTO
        for item in comparativo
        if isinstance(item, dict)
    )
    referencia = "antes da análise do documento" if sem_aso else "antes do ASO"
    return f"{rotulo} {LIMITE_DIAS} dias ou mais {referencia}: {', '.join(partes)}."


# ---------------------------------------------------------------------------
# Data do laudo × data do exame na lista do ASO: só aviso ao revisor (15/12/2026)
# ---------------------------------------------------------------------------
#
# O ASO lista cada exame com a data em que foi feito ("AUDIOMETRIA TONAL 10/12/2026"); o laudo do exame traz a sua
# ("Data do exame: 10/12/2026"). Quando as duas se afastam mais que `LIMITE_DIAS_LISTA`, o laudo anexado pode ser de
# outro atendimento. Não muda status, decisão nem confiança.
#
# Medido na cópia de produção de 14/12 (nov–dez, 9.275 documentos): 17.236 exames com as duas datas, 96% no mesmo
# dia; 107 documentos com algum exame a mais de 7 dias, 57 a mais de 30. O laudo de EEG, RX e psicológico costuma
# ser assinado 1 a 3 dias depois do exame, daí a folga.
#
# Só vale data com rótulo de data do exame. Ficam de fora as armadilhas medidas: calibração do audiômetro e do
# espirômetro, admissão, última menstruação, "Resolução CFM de", emissão e liberação do laboratório, e no
# laboratório qualquer "Data" que não seja de coleta ou cadastro (é o quadro de resultados anteriores). Ano trocado
# pelo OCR (2026 lido como 2020) e dia/mês invertidos são erro de leitura, não aviso. O clínico fica de fora: a
# data da ficha é a do próprio ASO.

AVISO_LISTA = os.getenv("DATA_LISTA_AVISO", "true").strip().lower() not in ("0", "false", "nao", "no")
try:
    LIMITE_DIAS_LISTA = int(os.getenv("DATA_LISTA_LIMITE_DIAS", "7"))
except ValueError:
    LIMITE_DIAS_LISTA = 7

_MESES = {m: i for i, m in enumerate("JAN FEV MAR ABR MAI JUN JUL AGO SET OUT NOV DEZ".split(), 1)}
# "10/12/2026", "10.12.26", "07 / 12 / 26" e "14 DEZ. 2026" (ASO bilíngue).
_DATA_LISTA = re.compile(
    r"(?<![\d/.-])(\d{1,2})\s?[/.-]\s?(\d{1,2})\s?[/.-]\s?(\d{4}|\d{2})(?!\d)"
    r"|(?<!\d)(\d{1,2})\s*(?:DE\s+)?(JAN|FEV|MAR|ABR|MAI|JUN|JUL|AGO|SET|OUT|NOV|DEZ)[A-Z]*\.?\s*(?:DE\s+)?(\d{4})"
)
_VOUCHER = re.compile(r"\bVOUCHER\b|\b04 EXAMES\b|TODOS OS EXAMES LISTADOS")
_PALAVRA = re.compile(r"[A-Z]{2,}")
_ROTULO_EXAME = re.compile(
    r"^(?:DATA(?: DO| DA| DE)? ?(?:EXAME|COLETA|CURVA|ENSAIO|VISITA|AVALIACAO|APLICACAO|LEITURA|RX|LAUDO|FICHA|"
    r"REALIZACAO)?|DT CADASTRO|CADASTRO|(?:PACIENTE )?COLETADO EM|COLETA|REALIZADO EM|EMITIDO EM)$"
)
_ROTULO_LABORATORIO = re.compile(r"^(?:DATA(?: DA)? COLETA|(?:PACIENTE )?COLETADO EM|COLETA|DT CADASTRO|CADASTRO)$")
_SEM_DATA_PROPRIA = re.compile(r"\bCLINICO\b")
_DATA_MINIMA = date(2020, 1, 1)


def _datas_da_linha(linha: str, hoje: date):
    for m in _DATA_LISTA.finditer(linha):
        if m.group(1):
            data = _data(m.group(1), m.group(2), m.group(3))
        else:
            try:
                data = date(int(m.group(6)), _MESES[m.group(5)], int(m.group(4)))
            except ValueError:
                data = None
        if data and _DATA_MINIMA <= data <= hoje:
            yield m, data


def _rotulo(linhas: list[str], indice: int, inicio: int) -> str:
    """As até três palavras antes da data na linha; com a data no começo da linha, as da linha anterior."""
    palavras = _PALAVRA.findall(linhas[indice][:inicio])
    if palavras:
        return " ".join(palavras[-3:])
    anterior = indice - 1
    while anterior >= 0 and not linhas[anterior].strip():
        anterior -= 1
    return " ".join(_PALAVRA.findall(linhas[anterior])[-3:]) if anterior >= 0 else ""


def _erro_de_leitura(a: date, b: date) -> bool:
    """Ano trocado pelo OCR (mesmo dia e mês) ou dia e mês invertidos."""
    return (a.day == b.day and a.month == b.month) or (a.day == b.month and a.month == b.day and a.year == b.year)


def _termos_regex(termos: Iterable[str]) -> Optional[re.Pattern]:
    chaves = sorted({evidencia_laboratorio.chave_catalogo(t) for t in termos} - {""}, key=len, reverse=True)
    chaves = [t for t in chaves if len(t) >= 4]
    if not chaves:
        return None
    return re.compile(r"(?<![A-Z0-9])(?:" + "|".join(re.escape(t) for t in chaves) + r")(?![A-Z0-9])")


def _data_na_lista(linhas_aso: list[str], termos: re.Pattern, hoje: date) -> Optional[date]:
    """A data ao lado do exame na lista do ASO: a primeira depois do nome na mesma linha, ou a linha seguinte quando
    ela é só a data."""
    for i, linha in enumerate(linhas_aso):
        chave = f" {evidencia_laboratorio.chave_catalogo(linha)} "
        if not termos.search(chave):
            continue
        datas = list(_datas_da_linha(linha, hoje))
        if datas:
            return datas[0][1]
        if i + 1 < len(linhas_aso):
            seguinte = linhas_aso[i + 1]
            datas = list(_datas_da_linha(seguinte, hoje))
            if datas and not _PALAVRA.search(_DATA_LISTA.sub(" ", seguinte)):
                return datas[0][1]
    return None


def anotar_divergencia_da_lista(
    comparativo: list[dict[str, Any]],
    markdown: str,
    sinonimos_de: Callable[[str], Iterable[str]] = lambda _chave: (),
    hoje: Optional[date] = None,
    limite_dias: Optional[int] = None,
) -> list[str]:
    """
    Grava `data_divergente` nos exames encontrados cujo laudo tem data afastada mais de `limite_dias` da data do
    exame na lista do ASO, e devolve os nomes. Roda depois de `anotar_comparativo` (exame com `data_antiga` já tem
    aviso de data e fica de fora). `hoje` e `limite_dias` existem para o replay.
    """
    from app.services import layout_ocr  # import tardio: layout_ocr carrega o catálogo de regras

    candidatos = [
        item for item in comparativo
        if item.get("status") == "encontrado" and item.get("exame") and not item.get("data_antiga")
        and not _SEM_DATA_PROPRIA.search(evidencia_laboratorio.chave_catalogo(item["exame"]))
    ]
    if not candidatos or not markdown:
        return []
    hoje = hoje or date.today()
    limite = LIMITE_DIAS_LISTA if limite_dias is None else limite_dias
    paginas = _paginas(markdown)
    sem_acento = [_sem_acento(p) for p in paginas]
    chaves = [f" {evidencia_laboratorio.chave_catalogo(p)} " for p in paginas]
    paginas_aso = [i for i, s in enumerate(sem_acento) if _ASO.search(s) and not _VOUCHER.search(chaves[i])]
    if not paginas_aso:
        return []
    linhas_aso = sem_acento[paginas_aso[0]].splitlines()

    divergentes: list[str] = []
    for item in candidatos:
        exame = item["exame"]
        termos = evidencia_laboratorio.termos_do_item(exame, sinonimos_de)
        rx_termos = _termos_regex(termos)
        if rx_termos is None:
            continue
        data_lista = _data_na_lista(linhas_aso, rx_termos, hoje)
        if data_lista is None:
            continue
        laboratorio = evidencia_laboratorio.eh_laboratorio(exame)
        rotulo_bom = _ROTULO_LABORATORIO if laboratorio else _ROTULO_EXAME
        titulos = layout_ocr.titulos_do_exame(f" {evidencia_laboratorio.chave_catalogo(exame)} ")
        achadas: list[tuple[date, int]] = []
        perto_da_lista = False
        for i, pagina in enumerate(paginas):
            if i in paginas_aso or _VOUCHER.search(chaves[i]):
                continue
            if not any(t.search(chaves[i]) for t in titulos):
                if not (laboratorio and rx_termos.search(chaves[i])):
                    continue
                evidencia, _linha = evidencia_laboratorio.avaliar(pagina, exame, termos)
                if evidencia != evidencia_laboratorio.COM_RESULTADO:
                    continue
            linhas = sem_acento[i].splitlines()
            for j, linha in enumerate(linhas):
                for m, data in _datas_da_linha(linha, hoje):
                    if abs((data_lista - data).days) <= limite:
                        # Qualquer data do laudo perto da lista basta (título "AUDIOMETRIA TONAL 04/12/2026",
                        # carimbo, rodapé): o laudo é deste atendimento, e a outra data é de outra coisa.
                        perto_da_lista = True
                    elif rotulo_bom.match(_rotulo(linhas, j, m.start())):
                        achadas.append((data, i + 1))
        if perto_da_lista or not achadas:
            continue
        data_laudo, pagina_laudo = min(achadas, key=lambda a: abs((data_lista - a[0]).days))
        dias = (data_lista - data_laudo).days
        if _erro_de_leitura(data_lista, data_laudo):
            continue
        item["data_divergente"] = {
            "data_lista": data_lista.strftime("%d/%m/%Y"),
            "data_laudo": data_laudo.strftime("%d/%m/%Y"),
            # Positivo: o laudo é de antes da data da lista.
            "dias": dias,
            "pagina": pagina_laudo,
        }
        divergentes.append(exame)
    return divergentes
