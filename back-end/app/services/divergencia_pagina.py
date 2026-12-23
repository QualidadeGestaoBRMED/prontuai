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
  O laudo vai da página em que ele começa até a anterior ao próximo laudo; a
  folha que continua o laudo da anterior vale pelo nome que está nela
  (`_nome_na_folha_anterior`).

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

from app.services import identidade_laudo, layout_ocr, reordenacao_paginas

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


def _nome_rotulado_do_paciente(texto: str, nome_paciente: str) -> bool:
    """O valor depois de "Nome:", "Paciente:" é o paciente pela mesma regra que
    `identidade_laudo` usa para não acusá-lo de outra pessoa: o nome abreviado
    ("Nome: Marcos A L Pinheiro" por MARCOS ANTONIO LEMES PINHEIRO) é o paciente
    lá, e não pode ser "laudo sem o nome" aqui (21/12/2026). Só linha rotulada e
    com duas palavras de nome, no mínimo."""
    valor = identidade_laudo._nome_rotulado(texto)
    if not valor or len(identidade_laudo._tokens(valor)) < 2:
        return False
    return identidade_laudo.mesma_pessoa(valor, nome_paciente)


def nome_presente(textos: Iterable[str], nome_paciente: Optional[str]) -> bool:
    """
    O nome do paciente aparece no trecho. Vale de dois jeitos:

    - as palavras: `FRACAO_NOME` delas, no mínimo duas, num trecho de até
      `JANELA_NOME` linhas seguidas, cada uma com a tolerância de
      `identidade_laudo._token_igual`;
    - a grafia: uma linha que soa como o nome (`_grafia_parecida`), para o nome
      que o OCR desfigura ("Mraia Fictuia da Sliva" por MARIA FICTICIA DA SILVA);
    - o rótulo: "Nome: Maria F da Silva", o nome abreviado que
      `identidade_laudo.mesma_pessoa` aceita (`_nome_rotulado_do_paciente`).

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
    return any(
        _grafia_parecida(texto, nome_paciente) or _nome_rotulado_do_paciente(texto, nome_paciente) for texto in textos
    )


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


def _linhas_de_outras_pessoas(linhas: list[layout_ocr.LinhaPosicionada], outras_pessoas: Iterable[dict]) -> set[int]:
    """Índices, em `linhas`, das linhas gravadas de cada outra pessoa."""
    textos = [linha.texto for linha in linhas]
    return {
        i
        for pessoa in outras_pessoas or []
        if isinstance(pessoa, dict)
        for i in identidade_laudo.linhas_salvas(pessoa, textos)
    }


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
            achados.append(
                {"campo": campo, "tipo": DIFERENTE, "pagina": linha.pagina, "caixa": caixa, "nome": pessoa.get("nome")}
            )
    return achados


# Rótulo de identificação sozinho na linha, com o valor em outra (tabela de cabeçalho: "Paciente", "Idade", "ID").
# Os rótulos são os de `identidade_laudo._ROTULO_NOME`, mais o "Sobrenome" da impressão do espirômetro.
_ROTULO_NOME_SOZINHO = re.compile(
    r"(?i)^[\s#*>|-]*(?:nome(?:\s+do\s+paciente|\s+completo)?|paciente|patient(?:\s+name)?|"
    r"colaborador[a]?|funcion[aá]ri[oa]|trabalhador[a]?|sobrenome)\s*:?\s*$"
)
# Qualquer campo do cabeçalho em que um formulário identifica o paciente, com ou sem valor. Exige o rótulo sozinho
# ou seguido de dois-pontos: "Paciente orientado e corado" é frase do exame físico, não cabeçalho.
_ROTULO_IDENTIFICACAO = re.compile(
    r"(?i)^[\s#*>|-]*(?:nome(?:\s+d[oa]\s+\w+|\s+completo)?|paciente|patient(?:\s+name)?|colaborador[a]?|"
    r"funcion[aá]ri[oa]|trabalhador[a]?|sobrenome|idade|(?:data\s+de\s+)?nascimento|data\s+nasc\.?|c\.?p\.?f\.?|r\.?g\.?)"
    r"\s*(?::.*)?$"
)
_ROTULO_CPF = re.compile(r"(?i)\bC\.?P\.?F\b")


def _campo_do_nome(linhas: list[layout_ocr.LinhaPosicionada]) -> Optional[tuple]:
    """Onde o laudo põe o nome do paciente: o valor depois do rótulo ("Nome: ..." —
    o que o OCR leu ali, mesmo desfigurado) ou, sem valor na linha, o próprio
    rótulo. Linha de profissional ("Médico: Dr. ...") não conta."""
    sozinho = None
    for linha in linhas:
        if identidade_laudo._PROFISSIONAL.search(linha.texto):
            continue
        rotulado = identidade_laudo._ROTULO_NOME.match(linha.texto)
        if rotulado:
            return linha, rotulado.span("valor")
        if sozinho is None and _ROTULO_NOME_SOZINHO.match(linha.texto):
            sozinho = (linha, None)
    return sozinho


def _campo_do_cpf(linhas: list[layout_ocr.LinhaPosicionada]) -> Optional[tuple]:
    """O rótulo "CPF" do laudo, fora de linha de profissional."""
    for linha in linhas:
        m = _ROTULO_CPF.search(linha.texto)
        if m and not identidade_laudo._PROFISSIONAL.search(linha.texto):
            return linha, m.span()
    return None


def _apontar(campo: Optional[tuple], titulo: tuple[int, dict]) -> tuple[int, dict]:
    """Página e caixa do aviso: o campo de identificação quando o laudo tem um, senão o título do laudo."""
    if not campo:
        return titulo
    linha, trecho = campo
    caixa = layout_ocr.caixa_do_trecho(linha, *trecho) if trecho else linha.caixa
    return linha.pagina, layout_ocr.caixa_json(caixa)


def _folhas_de_continuacao(
    por_pagina: dict[int, list[layout_ocr.LinhaPosicionada]], reordenacao: Optional[dict]
) -> set[int]:
    """
    Páginas que são do mesmo tipo da anterior e chegaram do lado dela no PDF da
    clínica: a segunda folha da ficha, a do laboratório. Página do mesmo tipo que
    a reordenação aproximou não conta, pode ser outro laudo.
    """
    ultima = max(por_pagina, default=0)
    ordem = (reordenacao or {}).get("ordem") or []
    tipos_originais = (reordenacao or {}).get("tipos") or []
    if len(ordem) == len(tipos_originais) and len(ordem) >= ultima:
        tipos = [tipos_originais[original - 1] for original in ordem]
    else:
        ordem = list(range(1, ultima + 1))
        tipos = []
        for pagina in ordem:
            texto = "\n".join(linha.texto for linha in por_pagina.get(pagina, []))
            tipos.append(reordenacao_paginas.tipo_da_pagina(texto, len(texto.split())))
    return {
        i + 1
        for i in range(1, len(ordem))
        if tipos[i] == tipos[i - 1] and tipos[i] not in ("outro", "em_branco") and abs(ordem[i] - ordem[i - 1]) == 1
    }


def _tem_cabecalho_proprio(linhas: list[layout_ocr.LinhaPosicionada]) -> bool:
    """A página tem campo de identificação na metade de cima. No rodapé, "Paciente" é a linha da assinatura."""
    return any(
        linha.caixa[1] < layout_ocr.ESCALA / 2 and _ROTULO_IDENTIFICACAO.match(linha.texto) for linha in linhas
    )


def _nome_na_folha_anterior(
    inicio: int,
    por_pagina: dict[int, list[layout_ocr.LinhaPosicionada]],
    continuacoes: set[int],
    paginas_lista: set[int],
    nome_paciente: Optional[str],
) -> bool:
    """
    O exame aparece na segunda folha do laudo (o "Exame Físico" da ficha, o
    hemograma do laboratório) e o nome do paciente só na primeira (23/12/2026).
    Folha com cabeçalho de identificação próprio, mesmo em branco, é outro
    formulário e não herda: o campo vazio é justamente o aviso.
    """
    pagina = inicio
    while pagina in continuacoes and pagina - 1 not in paginas_lista:
        if _tem_cabecalho_proprio(por_pagina.get(pagina, [])):
            return False
        pagina -= 1
        if nome_presente([linha.texto for linha in por_pagina.get(pagina, [])], nome_paciente):
            return True
    return False


def _ausentes(
    linhas: list[layout_ocr.LinhaPosicionada],
    inicios_laudo: dict[int, dict],
    paginas_lista: set[int],
    nome_paciente: Optional[str],
    cpf_paciente: str,
    de_outras_pessoas: set[int] = frozenset(),
    reordenacao: Optional[dict] = None,
) -> list[dict]:
    """
    O laudo sem o nome do paciente, ou sem o nome e sem o CPF. O aviso aponta o
    campo em que o laudo identifica o paciente — o valor depois de "Nome:", o
    rótulo "Paciente" sozinho, o rótulo "CPF" —, onde o revisor confere se o
    nome está lá e o OCR não leu; sem campo nenhum, o título do laudo.
    """
    if not inicios_laudo or not identidade_laudo._tokens(nome_paciente):
        return []
    por_pagina: dict[int, list[layout_ocr.LinhaPosicionada]] = {}
    for linha in linhas:
        por_pagina.setdefault(linha.pagina, []).append(linha)
    alheias = {id(linhas[i]) for i in de_outras_pessoas}
    ultima = max(por_pagina)
    inicios = sorted(inicios_laudo)
    continuacoes = _folhas_de_continuacao(por_pagina, reordenacao)
    achados = []
    for n, inicio in enumerate(inicios):
        fim = inicios[n + 1] - 1 if n + 1 < len(inicios) else ultima
        do_laudo = [l for p in range(inicio, fim + 1) if p not in paginas_lista for l in por_pagina.get(p, [])]
        textos = [l.texto for l in do_laudo]
        if nome_presente(textos, nome_paciente):
            continue
        if _nome_na_folha_anterior(inicio, por_pagina, continuacoes, paginas_lista, nome_paciente):
            continue
        titulo = (inicio, inicios_laudo[inicio])
        proprias = [l for l in do_laudo if id(l) not in alheias]
        campo_nome = _campo_do_nome(proprias)
        pagina, caixa = _apontar(campo_nome, titulo)
        achados.append({"campo": CAMPO_NOME, "tipo": AUSENTE, "pagina": pagina, "caixa": caixa})
        if len(cpf_paciente) == 11 and not cpf_presente(textos, cpf_paciente):
            pagina, caixa = _apontar(_campo_do_cpf(proprias) or campo_nome, titulo)
            achados.append({"campo": CAMPO_CPF, "tipo": AUSENTE, "pagina": pagina, "caixa": caixa})
    return achados


def divergencias(
    linhas: list[layout_ocr.LinhaPosicionada],
    inicios_laudo: dict[int, dict],
    paginas_lista: set[int],
    nome_paciente: Optional[str],
    cpf_paciente: Optional[str],
    outras_pessoas: Optional[Iterable[dict]] = None,
    reordenacao: Optional[dict] = None,
) -> list[dict]:
    """
    Cada página em que o CPF ou o nome não bate: {campo, tipo, pagina, caixas, nome}.
    `nome` é o da outra pessoa (só em diferente), para a Checagem pôr lado a lado
    com o do pedido na conferência antes de aprovar.

    `inicios_laudo` é a página em que começa o laudo de cada exame da tabela,
    com a caixa (já em fração da página, `layout_ocr.caixa_json`) da linha que
    o identifica (o título), fora das páginas de lista
    (`paginas_lista`: ASO, voucher). `outras_pessoas` é o
    `analysis_details.outra_pessoa` gravado e `reordenacao`, o
    `reordenacao_paginas` (sem ele, os tipos saem do texto). Uma entrada por campo, tipo e
    página, em ordem de campo (CPF, nome), tipo (diferente, ausente) e página.
    A página do aviso de ausente é a do campo que ele aponta (ver `_ausentes`).
    """
    cpf = _digitos(cpf_paciente)
    achados = _diferentes(linhas, outras_pessoas or []) + _ausentes(
        linhas, inicios_laudo, paginas_lista, nome_paciente, cpf, _linhas_de_outras_pessoas(linhas, outras_pessoas), reordenacao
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
            "nome": achado.get("nome") or None,
        }
        for (campo, tipo, pagina), achado in sorted(
            vistos.items(), key=lambda item: (ordem_campo[item[0][0]], ordem_tipo[item[0][1]], item[0][2])
        )
    ]
