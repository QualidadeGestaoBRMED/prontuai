"""Alteração do documento para a Conduta Médica: o médico só recebe o aprovado COM alteração (04/12/2026).

Aprovado na Checagem, o documento só vai para a tela do médico se tiver ao menos uma alteração:

- laboratório: valor fora da faixa impressa no laudo, pela mesma leitura que o modal mostra em vermelho
  (`normalidade_exames.avaliar`: situação acima, abaixo ou alterado). Sem Comparação Detalhada (expedição já
  fechada), lê pelos exames achados no próprio PDF, como o modal. O faltante com valor lido no laudo conta como
  encontrado (`faltantes_encontrados`, 09/12/2026);
- regra que pede o médico (09/12/2026): regra da empresa do documento ou do Protocolo BR MED que retém, dá inapto,
  encaminha ou pede avaliação individual (particularidades.do_documento). A vistoria de 09/12 achou documento que a
  regra mandava reter o ASO (PA, visão monocular, doença crônica) fora da tela do médico, porque só laboratório e
  laudo contavam. A ficha é lida só por regras, sem 4o mini; o texto guardado é o da regra do cliente ou só a ação
  do protocolo (a mensagem do protocolo traz a PA lida);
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
VERSAO = f"2026-12-10.1|{_mf.VERSAO}"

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


# Ações de regra que pedem o médico; "comunicado" sozinho não (é aviso à empresa).
ACOES_DO_MEDICO = ("inapto", "reter_aso", "encaminhar", "avaliar_individualmente")


def alteracoes_das_regras(markdown: str, data_documento: str | None, exames_ocr: list[str] | None,
                          exames_brnet: list[str] | None, regras, layout: dict | None = None,
                          correcoes: dict | None = None) -> list[str]:
    """"PRESSÃO ARTERIAL: regra da empresa (PA acima de 160x100)" / "Pressão arterial: protocolo BR MED (encaminhar)"
    para cada regra que pede o médico. Sem regras (banco fora), lista vazia: a fila segue pelo laboratório e laudo."""
    if regras is None:
        return []
    from app.services.conduta import particularidades as _part

    linha = _cs.features_do_documento(markdown, data_documento, exames_ocr, exames_brnet, usar_llm=False,
                                      layout=layout, correcoes=correcoes)
    f = {k: v for k, v in linha.items() if not _cs._nunca_sai(k)}
    saida = []
    for p in _part.do_documento(f, markdown, regras)["particularidades"]:
        acoes = [a for a in ACOES_DO_MEDICO if a in (p.get("acoes") or [])]
        if not acoes:
            continue
        if p.get("origem") == "empresa":
            saida.append(f"{p.get('exame')}: regra da empresa ({p.get('motivo')})")
        else:
            saida.append(f"{p.get('exame')}: protocolo BR MED ({', '.join(a.replace('_', ' ') for a in acoes)})")
    return list(dict.fromkeys(saida))


def alteracoes(markdown: str, tabela_comparacao: Iterable[dict[str, Any]], exames_ocr: list[str] | None = None,
               exames_brnet: list[str] | None = None, data_documento: str | None = None, regras=None,
               layout: dict | None = None, correcoes: dict | None = None, pelo_pdf: bool = True) -> list[str]:
    """Todas as alterações do documento; lista vazia = sem alteração (inclusive sem leitura). `layout`: o do OCR,
    para o leucograma em tabela sair pela posição, como na tela do médico. `pelo_pdf=False`: sem Comparação
    Detalhada, os valores de laboratório não são lidos pelos exames do PDF (envio de clínica, 15/12/2026)."""
    markdown = markdown or ""
    tabela = list(tabela_comparacao or [])
    linhas = _ec._linhas_do_layout(markdown, layout)
    # O valor corrigido pelo revisor na Checagem vale no lugar do lido (10/12/2026).
    itens = ne.avaliar(markdown, tabela, exames_ocr or [], linhas, correcoes)[0] if tabela or pelo_pdf else []
    # Faltante com valor lido no laudo é exame encontrado para o médico (`faltantes_encontrados`, 09/12/2026): o
    # valor alterado dele também leva o documento à tela.
    itens = itens + ne.avaliar_faltantes(markdown, tabela, linhas, correcoes)
    lab = alteracoes_do_laboratorio(itens)
    doc = {"document_id": "doc", "data": None, "exams_ocr": list(exames_ocr or []), "exams_brnet": list(exames_brnet or []),
           "layout": layout, "correcoes": correcoes}
    caso, _ = _ec.extrair_caso(doc, markdown)
    caso["ficha"] = {}  # a ficha não entra na alteração: nada de LLM aqui
    qualitativas = alteracoes_qualitativas(_mf.montar_features(caso))
    return lab + qualitativas + alteracoes_das_regras(markdown, data_documento, exames_ocr, exames_brnet, regras,
                                                      layout, correcoes)


def alteracoes_do_documento(document, regras=None) -> list[str]:
    """`regras`: as de particularidades.carregar; sem elas, lidas agora do banco (fila_aprovacao.regras_atuais)."""
    if regras is None:
        from app.services.conduta.fila_aprovacao import regras_atuais

        regras = regras_atuais()
    from app.services.conduta.fila_aprovacao import correcoes_do_documento, layout_do_documento

    payload = document.result_payload if isinstance(document.result_payload, dict) else {}
    data = document.uploaded_at.date().isoformat() if getattr(document, "uploaded_at", None) else None
    # Sem BRNET, a leitura pelos exames do PDF é só do envio do médico, como na rota da normalidade (15/12/2026).
    return alteracoes(document.ocr_markdown or "", payload.get("tabela_comparacao") or [],
                      document.exams_ocr or [], document.exams_brnet or [], data, regras,
                      layout_do_documento(document.id), correcoes_do_documento(document.id),
                      pelo_pdf=getattr(document, "origem", None) == "medico")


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
