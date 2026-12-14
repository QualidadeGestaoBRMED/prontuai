"""
Motivo do parâmetro de laboratório feito e sem valor lido (features 2026-12-01.19, tabela mista v.29).

Até a 2026-11-23.18, `<parâmetro>__status` era `sem_resultado` sempre que o exame foi feito e o leitor não tirou o
valor. A partir da .19 ele diz por quê, como na tabela de treino (conduta_treino/ocr_lote/v29/motivo.py):

  nao_lido       o laudo do parâmetro está no texto (bloco com Resultado/Método/Material, ou número com a unidade
                 do parâmetro) e o leitor não tirou o valor.
  nao_anexado    nenhuma página tem o laudo do parâmetro (só a lista do ASO, o pedido, a carta do médico citando o
                 valor, ou página em branco): o resultado não veio no PDF.
  indeterminado  no treino, documento com página que não passou no OCR. No ProntuAI toda página passa pelo OCR do
                 documento, então ele não aparece aqui.

Exames que não são de laboratório (`<exame>__resultado`) continuam com `sem_resultado`.
"""
from __future__ import annotations

import re

import normalidade_exames as ne  # leitores/ está no sys.path, como em extrair_caso

SEM_RESULTADO = ne.SEM_RESULTADO

# Marca de laudo depois do nome: resultado, método ou material. "Referência" sozinha não vale: nota de outro exame
# ("glicemia de jejum maior ou igual a 126 mg/dL" no laudo da HbA1c) e "resultado da hemoglobina" contavam como laudo.
_MARCA = re.compile(r"\bRESULTADO\b(?!\s+(?:DA|DO|DE|DAS|DOS|FINAL|EM|ANTERIOR)\b)|\bMETODO\b|\bMATERIAL\b")
# Creatinina, ureia e glicose da urina (toxicológico, EAS) não são o laudo do sangue.
_URINA = re.compile(r"\bURINA\b|\bDROGAS\b")
_DO_SANGUE = {"creatinina", "ureia", "glicemia"}
# Creatinina urinária da toxicologia ("ATE 1,5 G/G DE CREATININA", "MG/G CREATININA") não é o laudo da creatinina.
_RAZAO_URINARIA = re.compile(r"(?:/\s?G|MG/G|G/G)(?:\s+DE)?\s*$")
ALCANCE = 300
_ITEM_DO_ASO = re.compile(r"\s*-?\s*\d{1,2}/\d{1,2}/\d{2,4}")
_APTIDAO = re.compile(r"\bRESULTADO\b\s*:?\s*(?:APTO|INAPTO|FINAL)")


def laudo_presente(norm: str, chave: str) -> bool:
    """O texto normalizado tem o laudo do parâmetro (e não só o nome dele numa lista)."""
    p = ne.PARAMETROS[chave]
    for m in ne._RX_NOME[chave].finditer(norm):
        if p.exclui_antes and norm[max(0, m.start() - 20):m.start()].rstrip().endswith(p.exclui_antes):
            continue
        if _RAZAO_URINARIA.search(norm[max(0, m.start() - 12):m.start()]):
            continue
        # Item da lista do ASO ("CREATININA - 19/01/2026") não é laudo.
        if _ITEM_DO_ASO.match(norm, m.end()):
            continue
        jan = _APTIDAO.sub(" ", norm[m.end():m.end() + ALCANCE])
        if chave in _DO_SANGUE and _URINA.search(jan):
            continue
        if _MARCA.search(jan):
            return True
        # Número com a unidade que não seja faixa nem referência ("A 126 MG/DL", "70 A 99 MG/DL").
        for n in re.finditer(rf"{ne._NUMERO}\s*(?:{p.unidade_rx})", jan):
            if not ne._referencia_antes(jan, n.start()) and not re.match(r"\s*(?:A|ATE|-)\s*\d", jan[n.end():]):
                return True
    return False


def aplicar(linha: dict, texto: str) -> None:
    """Troca `sem_resultado` dos parâmetros de laboratório da linha por `nao_lido` ou `nao_anexado`. `texto` é o
    markdown sem o rótulo (extrair_caso.separar_rotulo), o mesmo que os leitores usam."""
    chaves = [k for k in ne.PARAMETROS if linha.get(f"{k}__status") == SEM_RESULTADO]
    if not chaves:
        return
    norm, _ = ne._texto_normalizado(texto)
    for k in chaves:
        linha[f"{k}__status"] = "nao_lido" if laudo_presente(norm, k) else "nao_anexado"
