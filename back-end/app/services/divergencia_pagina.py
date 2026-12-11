"""
Em que página o CPF ou o nome do paciente não bate (11/12/2026).

A Checklist de Campos diz se o CPF e o nome aparecem em algum lugar do
documento; um PDF com o laudo de outra pessoa, ou com um laudo sem
identificação, passava como "Encontrado". Aqui a conferência é por página, em
dois sentidos:

- **diferente**: a página traz o CPF ou o nome de outra pessoa. Sai das pessoas
  que a análise já gravou em `analysis_details.outra_pessoa`
  (`identidade_laudo`), sem detectar de novo.
- **ausente**: o laudo de um exame da tabela não traz o nome do paciente
  (campo `nome_paciente`), ou não traz nem o nome nem o CPF (campo `cpf`).
  O laudo vai da página em que ele começa até a anterior ao próximo laudo.

O que ficou de fora, por medição em 500 documentos de produção (cópia de
09/12/2026):

- página a página, e não por laudo: a continuação da ficha, o questionário e o
  voucher não trazem nome por natureza (nome ausente em 20% das páginas). Por
  laudo, com a tolerância ao OCR, 14 de 500 documentos (2,8%) têm aviso;
- CPF ausente sozinho: laudo de laboratório não traz CPF (35% dos laudos, 40%
  dos documentos); fica só junto do nome (12 de 500 documentos);
- CRM ausente: o carimbo quase sempre é imagem que o OCR não lê (46% dos
  documentos).

O nome tolera o OCR (`nome_presente`): três quartos das palavras num trecho de
até 8 linhas, ou uma linha com a grafia parecida, pela mesma medida e limiar
que `identidade_laudo` usa para não acusar o próprio paciente. O que sobra é,
na maior parte, laudo de fato sem identificação (questionário, ficha com o nome
em branco) ou com outro nome; e algum nome que o OCR colou ou abreviou demais.
É aviso: o revisor confere na página.

Só informa: nada aqui muda status, faltantes ou decisão.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from app.services import identidade_laudo, layout_ocr

DIFERENTE = "diferente"
AUSENTE = "ausente"
CAMPO_CPF = "cpf"
CAMPO_NOME = "nome_paciente"

# Fração das palavras do nome do paciente que o trecho precisa ter.
FRACAO_NOME = 0.75
# Linhas seguidas em que o nome pode estar espalhado. A impressão da espirometria
# põe "Sobrenome" e "Nome" em campos separados, e a tabela de identificação põe
# o rótulo longe do valor: com duas linhas, 79 de 500 documentos tinham aviso;
# com 8, 60 (o laudo inteiro, 59). Com a grafia parecida (`_grafia_parecida`), 14.
JANELA_NOME = 8


def _digitos(texto: Optional[str]) -> str:
    return re.sub(r"\D", "", texto or "")


def _grafia_parecida(texto: str, nome_paciente: str) -> bool:
    """A linha (ou o valor depois do rótulo "Nome:", "Paciente:") soa como o nome
    do paciente: a medida de `identidade_laudo`, com o mesmo limiar que ela usa
    para não acusar o próprio paciente de outra pessoa. Só para trecho com
    tamanho de nome, para não casar com um parágrafo."""
    rotulado = identidade_laudo._ROTULO_NOME.match(texto)
    valor = rotulado.group("valor") if rotulado else texto
    palavras = " ".join(identidade_laudo._tokens(valor))
    alvo = " ".join(identidade_laudo._tokens(nome_paciente))
    if len(palavras.split()) < 2 or not (0.6 * len(alvo) <= len(palavras) <= 1.6 * len(alvo)):
        return False
    return identidade_laudo._semelhanca(valor, nome_paciente) >= identidade_laudo.LIMIAR_SEMELHANCA


def nome_presente(textos: Iterable[str], nome_paciente: Optional[str]) -> bool:
    """
    O nome do paciente aparece no trecho. Vale de dois jeitos:

    - as palavras: `FRACAO_NOME` delas, no mínimo duas, num trecho de até
      `JANELA_NOME` linhas seguidas, cada uma com a tolerância de
      `identidade_laudo._token_igual`;
    - a grafia: uma linha que soa como o nome (`_grafia_parecida`), para o nome
      que o OCR desfigura ("Mraia Fictuia da Sliva" por MARIA FICTICIA DA SILVA).

    Nome com menos de duas palavras não tem como ser conferido: conta como
    presente.
    """
    alvo = identidade_laudo._tokens(nome_paciente)
    if len(alvo) < 2:
        return True
    textos = list(textos)
    for inicio in range(len(textos)):
        palavras = identidade_laudo._tokens(" ".join(textos[inicio:inicio + JANELA_NOME]))
        casadas = sum(1 for t in alvo if any(identidade_laudo._token_igual(t, p) for p in palavras))
        if casadas >= 2 and casadas / len(alvo) >= FRACAO_NOME:
            return True
    return any(_grafia_parecida(texto, nome_paciente) for texto in textos)


def cpf_presente(textos: Iterable[str], cpf_paciente: str) -> bool:
    """O CPF do paciente, com a pontuação que o OCR der."""
    return any(
        _digitos(m.group(0)) == cpf_paciente
        for texto in textos
        for m in identidade_laudo._CPF.finditer(texto)
    )


def _cpf_da_pessoa(texto: str, final: str) -> Optional[tuple[int, int]]:
    """Onde está, na linha, o CPF da pessoa gravada (mascarado: só os dois
    últimos dígitos ficam), como `identidade_laudo.trecho_salvo`."""
    if not final:
        return None
    for m in identidade_laudo._CPF.finditer(texto):
        digitos = _digitos(m.group(0))
        if identidade_laudo._is_valid_cpf(digitos) and digitos.endswith(final):
            return m.span()
    return None


def _diferentes(linhas: list[layout_ocr.LinhaPosicionada], outras_pessoas: Iterable[dict]) -> list[dict]:
    textos = [linha.texto for linha in linhas]
    achados = []
    for pessoa in outras_pessoas or []:
        if not isinstance(pessoa, dict):
            continue
        final = _digitos(pessoa.get("cpf"))
        for i in identidade_laudo.linhas_salvas(pessoa, textos):
            linha = linhas[i]
            trecho = _cpf_da_pessoa(linha.texto, final)
            campo = CAMPO_CPF if trecho else CAMPO_NOME
            trecho = trecho or identidade_laudo.trecho_salvo(pessoa, linha.texto)
            caixa = layout_ocr.caixa_json(layout_ocr.caixa_do_trecho(linha, *trecho) if trecho else linha.caixa)
            achados.append({"campo": campo, "tipo": DIFERENTE, "pagina": linha.pagina, "caixa": caixa})
    return achados


def _ausentes(
    linhas: list[layout_ocr.LinhaPosicionada],
    inicios_laudo: dict[int, dict],
    paginas_lista: set[int],
    nome_paciente: Optional[str],
    cpf_paciente: str,
) -> list[dict]:
    if not inicios_laudo or not identidade_laudo._tokens(nome_paciente):
        return []
    por_pagina: dict[int, list[str]] = {}
    for linha in linhas:
        por_pagina.setdefault(linha.pagina, []).append(linha.texto)
    ultima = max(por_pagina)
    inicios = sorted(inicios_laudo)
    achados = []
    for n, inicio in enumerate(inicios):
        fim = inicios[n + 1] - 1 if n + 1 < len(inicios) else ultima
        textos = [t for p in range(inicio, fim + 1) if p not in paginas_lista for t in por_pagina.get(p, [])]
        if nome_presente(textos, nome_paciente):
            continue
        caixa = inicios_laudo[inicio]
        achados.append({"campo": CAMPO_NOME, "tipo": AUSENTE, "pagina": inicio, "caixa": caixa})
        if len(cpf_paciente) == 11 and not cpf_presente(textos, cpf_paciente):
            achados.append({"campo": CAMPO_CPF, "tipo": AUSENTE, "pagina": inicio, "caixa": caixa})
    return achados


def divergencias(
    linhas: list[layout_ocr.LinhaPosicionada],
    inicios_laudo: dict[int, dict],
    paginas_lista: set[int],
    nome_paciente: Optional[str],
    cpf_paciente: Optional[str],
    outras_pessoas: Optional[Iterable[dict]] = None,
) -> list[dict]:
    """
    Cada página em que o CPF ou o nome não bate: {campo, tipo, pagina, caixas}.

    `inicios_laudo` é a página em que começa o laudo de cada exame da tabela,
    com a caixa (já em fração da página, `layout_ocr.caixa_json`) da linha que
    o identifica (o título), fora das páginas de lista
    (`paginas_lista`: ASO, voucher). `outras_pessoas` é o
    `analysis_details.outra_pessoa` gravado. Uma entrada por campo, tipo e
    página, em ordem de campo (CPF, nome), tipo (diferente, ausente) e página.
    """
    cpf = _digitos(cpf_paciente)
    achados = _diferentes(linhas, outras_pessoas or []) + _ausentes(
        linhas, inicios_laudo, paginas_lista, nome_paciente, cpf
    )
    vistos: dict[tuple[str, str, int], dict] = {}
    for achado in achados:
        vistos.setdefault((achado["campo"], achado["tipo"], achado["pagina"]), achado)
    ordem_campo = {CAMPO_CPF: 0, CAMPO_NOME: 1}
    ordem_tipo = {DIFERENTE: 0, AUSENTE: 1}
    return [
        {
            "campo": campo,
            "tipo": tipo,
            "pagina": pagina,
            "caixas": [achado["caixa"]],
        }
        for (campo, tipo, pagina), achado in sorted(
            vistos.items(), key=lambda item: (ordem_campo[item[0][0]], ordem_tipo[item[0][1]], item[0][2])
        )
    ]
