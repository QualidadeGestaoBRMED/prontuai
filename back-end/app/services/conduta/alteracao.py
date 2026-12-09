"""Alteração do documento para a Conduta Médica: o médico só recebe o aprovado COM alteração (04/12/2026).

Aprovado na Checagem, o documento só vai para a tela do médico se tiver ao menos uma alteração:

- laboratório: valor fora da faixa impressa no laudo, pela mesma leitura que o modal mostra em vermelho
  (`normalidade_exames.avaliar`: situação acima, abaixo ou alterado). Sem Comparação Detalhada (expedição já
  fechada), lê pelos exames achados no próprio PDF, como o modal. O faltante com valor lido no laudo conta como
  encontrado (`faltantes_encontrados`, 09/12/2026);
- exames qualitativos: conclusão alterada no laudo, pelos leitores da conduta (`leitores/montar_features`):
  acuidade visual, audiometria, ECG, espirometria, RX de tórax (laudo ou OIT) e de coluna, EEG, teste ergométrico,
  urina tipo 1, senso cromático, exame físico, avaliação psicológica (desfavorável) e odontológica (inapto ou com
  restrição).

Sem leitura não é alteração: documento cujo laudo não foi lido fica fora da tela do médico (decisão de 04/12/2026).
Tudo local, sem LLM: o texto do OCR não sai daqui. O resultado guardado (`documento_alteracoes`) só tem nomes de
exame, nunca valor, nome ou CPF.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable

from app.services import normalidade_exames as ne
from app.services.conduta import conduta_sugerida as _cs  # põe a pasta `leitores` no sys.path

import extrair_caso as _ec  # noqa: E402
import montar_features as _mf  # noqa: E402

logger = logging.getLogger(__name__)

# Muda quando a regra muda; o leitor da conduta entra junto. Linha guardada com outra versão é recalculada pelo
# scripts/calcular_alteracoes_medico.py.
VERSAO = f"2026-12-09.4|{_mf.VERSAO}"

LAB_ALTERADO = {ne.ACIMA: "acima da faixa", ne.ABAIXO: "abaixo da faixa", ne.ALTERADO: "alterado"}

# Coluna dos leitores da conduta → (nome na tela, valores que são alteração). Os demais valores (normal, ausente,
# sem_laudo, sem_conclusao, sem_resultado, nao_informado, ilegivel...) não são alteração.
_ALTERADO = {"alterado"}
QUALITATIVOS: dict[str, tuple[str, set[str]]] = {
    "acuidade_visual__conclusao": ("Acuidade visual", _ALTERADO),
    "audiometria__conclusao": ("Audiometria", _ALTERADO),
    "ecg__conclusao": ("ECG", _ALTERADO),
    "espirometria__conclusao": ("Espirometria", _ALTERADO),
    "rx_torax__conclusao": ("RX de tórax", _ALTERADO),
    "rx_torax__oit": ("RX de tórax (OIT)", _ALTERADO),
    "rx_coluna__conclusao": ("RX de coluna", _ALTERADO),
    "eeg__conclusao": ("EEG", _ALTERADO),
    "teste_ergometrico__conclusao": ("Teste ergométrico", {"alterado_outro", "arritmia", "isquemia", "ineficaz"}),
    "urina__proteina": ("Urina tipo 1 (proteína)", _ALTERADO),
    "urina__glicose": ("Urina tipo 1 (glicose)", _ALTERADO),
    "urina__sangue": ("Urina tipo 1 (sangue)", _ALTERADO),
    "urina__leucocitos": ("Urina tipo 1 (leucócitos)", _ALTERADO),
    "urina__nitrito": ("Urina tipo 1 (nitrito)", _ALTERADO),
    "senso_cromatico__conclusao": ("Senso cromático", _ALTERADO),
    "exame_fisico__resultado": ("Exame físico", _ALTERADO),
    "avaliacao_psicologica__resultado": ("Avaliação psicológica", {"desfavoravel"}),
    "avaliacao_odontologica__resultado": ("Avaliação odontológica", {"inapto", "apto_com_restricao"}),
}


def alteracoes_do_laboratorio(itens: Iterable[dict[str, Any]]) -> list[str]:
    """"Glicemia: Glicemia acima da faixa" para cada parâmetro fora da faixa, na ordem da Comparação Detalhada."""
    saida = []
    for item in itens or []:
        for p in item.get("parametros") or []:
            if (texto := LAB_ALTERADO.get(p.get("situacao"))):
                saida.append(f"{item.get('exame')}: {p.get('nome')} {texto}")
    return saida


def alteracoes_qualitativas(linha: dict[str, Any]) -> list[str]:
    """"Audiometria: alterado" para cada exame qualitativo com conclusão alterada na linha de features."""
    return [f"{nome}: {linha[col]}" for col, (nome, valores) in QUALITATIVOS.items() if str(linha.get(col)) in valores]


def alteracoes(markdown: str, tabela_comparacao: Iterable[dict[str, Any]], exames_ocr: list[str] | None = None,
               exames_brnet: list[str] | None = None) -> list[str]:
    """Todas as alterações do documento; lista vazia = sem alteração (inclusive sem leitura)."""
    markdown = markdown or ""
    tabela = list(tabela_comparacao or [])
    itens, _ = ne.avaliar(markdown, tabela, exames_ocr or [])
    # Faltante com valor lido no laudo é exame encontrado para o médico (`faltantes_encontrados`, 09/12/2026): o
    # valor alterado dele também leva o documento à tela.
    itens = itens + ne.avaliar_faltantes(markdown, tabela)
    lab = alteracoes_do_laboratorio(itens)
    doc = {"document_id": "doc", "data": None, "exams_ocr": list(exames_ocr or []), "exams_brnet": list(exames_brnet or [])}
    caso, _ = _ec.extrair_caso(doc, markdown)
    caso["ficha"] = {}  # a ficha não entra na alteração: nada de LLM aqui
    return lab + alteracoes_qualitativas(_mf.montar_features(caso))


def alteracoes_do_documento(document) -> list[str]:
    payload = document.result_payload if isinstance(document.result_payload, dict) else {}
    return alteracoes(document.ocr_markdown or "", payload.get("tabela_comparacao") or [],
                      document.exams_ocr or [], document.exams_brnet or [])


def calcular_e_gravar(document_id: str) -> list[str] | None:
    """Calcula e guarda a alteração do documento. Falha não impede nada: sem linha guardada, o documento continua
    aparecendo para o médico (na dúvida, aparece)."""
    from app.core.database import user_db

    try:
        document = user_db.get_document_by_id(document_id)
        if document is None:
            return None
        lista = alteracoes_do_documento(document)
        user_db.registrar_alteracoes_documento(document_id, lista, VERSAO)
        logger.info(f"[MEDICO] Documento {document_id}: {len(lista)} alteração(ões)")
        return lista
    except Exception as e:  # noqa: BLE001 — só o tipo vai ao log: a mensagem pode carregar trecho do laudo
        logger.warning(f"[MEDICO] Alteração do documento {document_id} não calculada: {type(e).__name__}")
        return None
