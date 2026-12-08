"""
Condição de uma regra de conduta de empresa (conduta_regras_empresa.condicao, migração 023) avaliada nas features do
documento.

A regra da empresa está em texto ("PA de 170x100 ou mais", "Glicemia entre 100 e 150"); a condição é a tradução dela
para os campos que a extração lê. Formato (JSON):

    {"campo": "ficha_pa_sistolica", "op": ">=", "valor": 170}        folha
    {"todas": [<condição>, ...]}                                      todas verdadeiras
    {"qualquer": [<condição>, ...]}                                   alguma verdadeira

Operadores: ">", ">=", "<", "<=" (número), "==", "!=" (texto), "em" (texto numa lista).

Dado que falta:
- comparação numérica sem o número → "não sei" (None). A regra só dispara com verdadeiro: sem a PA lida, regra de PA
  não dispara (o modelo decide, como em qualquer documento sem PA).
- comparação de texto sem o campo → o campo vale "" ("!= sim" é verdadeiro sem ficha; "== sim" é falso).
- todas: falso se alguma é falsa; senão "não sei" se alguma é "não sei". qualquer: verdadeiro se alguma é verdadeira.

Campos calculados (`calc.*`), para a regra não depender de como cada leitor grava:
- calc.imc: recalculado do peso e da altura como no artifact; sem os dois, o IMC escrito na ficha.
- calc.plaquetas, calc.leucocitos: por mm³ (laudo em mil/mm³ é multiplicado por mil).
- calc.av_pior_olho, calc.av_melhor_olho: denominador de Snellen (20/40 → 40) do pior e do melhor olho; com um olho
  só lido, os dois valem ele.

Nenhuma condição sai do documento: só olha as features que já vão ao ml-exams.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional

OPERADORES_NUMERO = (">", ">=", "<", "<=")
OPERADORES_TEXTO = ("==", "!=", "em")


class CondicaoInvalida(ValueError):
    pass


def _numero(valor: Any) -> Optional[float]:
    if valor is None or valor == "" or isinstance(valor, bool):
        return None
    try:
        n = float(valor)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(n) else n


def _por_mm3(valor: Optional[float], limite_mil: float) -> Optional[float]:
    """Contagem em mil/mm³ (7,5 leucócitos; 250 plaquetas) vira por mm³."""
    if valor is None:
        return None
    return valor * 1000 if valor < limite_mil else valor


def _olhos(f: Mapping[str, Any]) -> list[float]:
    olhos = [v for v in (_numero(f.get("acuidade_visual__od")), _numero(f.get("acuidade_visual__oe"))) if v is not None]
    if not olhos:
        pior = _numero(f.get("acuidade_pior_olho"))
        olhos = [pior] if pior is not None else []
    return olhos


def valor_do_campo(campo: str, f: Mapping[str, Any]) -> Any:
    if campo == "calc.imc":
        peso, alt = _numero(f.get("ficha_peso")), _numero(f.get("ficha_altura"))
        if peso and alt:
            return round(peso / (alt / 100) ** 2, 2)
        return _numero(f.get("ficha_imc"))
    if campo == "calc.plaquetas":
        return _por_mm3(_numero(f.get("plaquetas__valor")), 1000)
    if campo == "calc.leucocitos":
        return _por_mm3(_numero(f.get("leucocitos__valor")), 100)
    if campo == "calc.av_pior_olho":
        olhos = _olhos(f)
        return max(olhos) if olhos else None
    if campo == "calc.av_melhor_olho":
        olhos = _olhos(f)
        return min(olhos) if olhos else None
    return f.get(campo)


def _texto(valor: Any) -> str:
    if valor is None or (isinstance(valor, float) and math.isnan(valor)):
        return ""
    return str(valor)


def avaliar(condicao: Mapping[str, Any], f: Mapping[str, Any], campos: Optional[list[str]] = None) -> Optional[bool]:
    """True, False ou None ("não sei": falta o número). `campos` recebe os campos olhados que tinham valor."""
    if "todas" in condicao or "qualquer" in condicao:
        chave = "todas" if "todas" in condicao else "qualquer"
        resultados = [avaliar(c, f, campos) for c in condicao[chave]]
        if chave == "todas":
            if any(r is False for r in resultados):
                return False
            return None if any(r is None for r in resultados) else True
        if any(r is True for r in resultados):
            return True
        return None if any(r is None for r in resultados) else False

    campo, op, alvo = condicao["campo"], condicao["op"], condicao.get("valor")
    valor = valor_do_campo(campo, f)
    if op in OPERADORES_NUMERO:
        n = _numero(valor)
        if n is None:
            return None
        if campos is not None:
            campos.append(campo)
        return {">": n > alvo, ">=": n >= alvo, "<": n < alvo, "<=": n <= alvo}[op]
    texto = _texto(valor)
    if campos is not None and texto not in ("", "nao_informado"):
        campos.append(campo)
    if op == "==":
        return texto == alvo
    if op == "!=":
        return texto != alvo
    return texto in alvo


def validar(condicao: Any) -> None:
    """Recusa condição mal formada antes de ir ao banco (carga da 023)."""
    if not isinstance(condicao, dict):
        raise CondicaoInvalida("A condição precisa ser um objeto")
    if "todas" in condicao or "qualquer" in condicao:
        chave = "todas" if "todas" in condicao else "qualquer"
        if set(condicao) != {chave} or not isinstance(condicao[chave], list) or not condicao[chave]:
            raise CondicaoInvalida(f"'{chave}' precisa ser uma lista não vazia e única chave do objeto")
        for c in condicao[chave]:
            validar(c)
        return
    if set(condicao) != {"campo", "op", "valor"}:
        raise CondicaoInvalida(f"Folha precisa de campo, op e valor: {condicao}")
    op, valor = condicao["op"], condicao["valor"]
    if not isinstance(condicao["campo"], str) or not condicao["campo"]:
        raise CondicaoInvalida("campo precisa ser texto")
    if op in OPERADORES_NUMERO:
        if isinstance(valor, bool) or not isinstance(valor, (int, float)):
            raise CondicaoInvalida(f"{op} precisa de número: {condicao}")
    elif op in ("==", "!="):
        if not isinstance(valor, str):
            raise CondicaoInvalida(f"{op} precisa de texto: {condicao}")
    elif op == "em":
        if not isinstance(valor, list) or not all(isinstance(v, str) for v in valor):
            raise CondicaoInvalida(f"'em' precisa de lista de textos: {condicao}")
    else:
        raise CondicaoInvalida(f"Operador desconhecido: {op}")


def campos_da_condicao(condicao: Mapping[str, Any]) -> list[str]:
    """Todos os campos que a condição olha (para ligar a regra às especialidades)."""
    if "todas" in condicao or "qualquer" in condicao:
        return [c for sub in condicao.get("todas") or condicao.get("qualquer") for c in campos_da_condicao(sub)]
    return [condicao["campo"]]
