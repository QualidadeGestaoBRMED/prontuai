"""
De qual empresa com regra de conduta própria é o documento (migração 023: conduta_empresas.cnpj_raizes e
nomes_documento).

Ordem, da mais firme para a mais frouxa:
1. `cnpj`: a raiz (8 primeiros dígitos) do CNPJ que o OCR já lê do ASO/voucher (`ocr_service.extrair_cnpj_regex`).
   Medido na cópia de produção de 01/12: Modec = raiz 05217376 em 233 de 233 documentos e em nenhum outro grupo do
   BRNET. Nunca o CNPJ da clínica (`cnpj_processado` cai nele quando o do documento não é lido): aqui só entra o que
   está escrito no documento.
2. `cnpj_texto`: qualquer outro CNPJ válido do texto com a raiz de uma empresa cadastrada (o cabeçalho do ASO não
   foi lido, mas o voucher ou outra página traz o CNPJ da empresa).
3. `nome`: o nome da empresa no valor de um rótulo de empresa no começo da linha ("EMPRESA:", "RAZÃO SOCIAL:",
   "EMPRESA / COMPANY:", ou o rótulo sozinho com o valor na linha de baixo), palavra inteira. Fora do rótulo o nome
   não vale: "light" e "prio" aparecem em qualquer texto, e "trabalhou na empresa Concremat" é histórico
   ocupacional. Valor no padrão do BRNET, "UNIDADE (GRUPO)", vale só o grupo: "PRIO HUNTER QUEEN (MARFOOD
   CATERING)" é da Marfood, "MV 15 (MODEC)" é da Modec (conferido na cópia de 30/10).

Sem empresa = o documento segue o Protocolo BR MED. Tudo local: nada sai do servidor e o CNPJ não vai para log.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, Optional

_CNPJ_RE = re.compile(r"\b\d{2}[.,\s-]?\d{3}[.,\s-]?\d{3}[/\s-]?\d{4}[-\s]?\d{2}\b")
_ROTULOS = r"EMPRESA(?: CONTRATANTE)?|RAZAO SOCIAL|EMPREGADOR|CONTRATANTE|COMPANY|EMPLOYER"
# Rótulo no começo da linha (depois de #, |, * ou espaço), com ":" "-" "|" ou o fim da linha logo em seguida.
_ROTULO_EMPRESA = re.compile(
    rf"^[\W_]*(?:{_ROTULOS})(?:\s*/\s*(?:{_ROTULOS}))?\s*(?:[:|\-]|$)(?P<valor>.*)$"
)
_GRUPO = re.compile(r"\(([^()]+)\)\W*$")


@dataclass(frozen=True)
class EmpresaConduta:
    id: str
    nome: str
    cnpj_raizes: tuple[str, ...] = ()
    nomes_documento: tuple[str, ...] = ()
    regras: tuple = field(default=(), compare=False)
    # Regras sem condição automática, com ação (contrato v6, casos[].regras_manuais).
    regras_manuais: tuple = field(default=(), compare=False)


@dataclass(frozen=True)
class Identificacao:
    empresa: Optional[EmpresaConduta]
    fonte: Optional[str]  # cnpj | cnpj_texto | nome | None


def _norm(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem_acento.upper())


def _digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto)


def _cnpj_valido(digitos: str) -> bool:
    from app.services.ocr_service import _is_valid_cnpj

    return _is_valid_cnpj(digitos)


def _cnpj_principal(markdown: str) -> Optional[str]:
    from app.services.ocr_service import extrair_cnpj_regex

    cnpj = extrair_cnpj_regex(markdown)
    return _digitos(cnpj) if cnpj else None


def _por_raiz(raiz: str, empresas: Iterable[EmpresaConduta]) -> Optional[EmpresaConduta]:
    for e in empresas:
        if raiz in e.cnpj_raizes:
            return e
    return None


def identificar(markdown: str, empresas: Iterable[EmpresaConduta]) -> Identificacao:
    empresas = [e for e in empresas if e.cnpj_raizes or e.nomes_documento]
    if not markdown or not empresas:
        return Identificacao(None, None)

    principal = _cnpj_principal(markdown)
    if principal and len(principal) == 14:
        e = _por_raiz(principal[:8], empresas)
        if e:
            return Identificacao(e, "cnpj")

    for m in _CNPJ_RE.finditer(markdown):
        digitos = _digitos(m.group(0))
        if len(digitos) == 14 and _cnpj_valido(digitos):
            e = _por_raiz(digitos[:8], empresas)
            if e:
                return Identificacao(e, "cnpj_texto")

    padroes = [
        (e, re.compile(r"\b(" + "|".join(re.escape(_norm(n)) for n in e.nomes_documento) + r")\b"))
        for e in empresas if e.nomes_documento
    ]
    linhas = [_norm(linha) for linha in markdown.splitlines()]
    for i, normal in enumerate(linhas):
        m = _ROTULO_EMPRESA.match(normal)
        if not m:
            continue
        valor = m.group("valor").strip(" |:-")
        if not valor and i + 1 < len(linhas):
            # O OCR às vezes põe o valor na linha de baixo do rótulo (tabela do cabeçalho do ASO).
            valor = linhas[i + 1].strip(" |:-")
        grupo = _GRUPO.search(valor)
        if grupo:
            valor = grupo.group(1)
        for e, padrao in padroes:
            if padrao.search(valor):
                return Identificacao(e, "nome")
    return Identificacao(None, None)
