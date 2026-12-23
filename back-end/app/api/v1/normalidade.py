"""
Normalidade e alteração de exames.

- `GET /documents/{id}/normalidade`: valores lidos no PDF para cada exame da
  Comparação Detalhada, com a situação (normal, acima, abaixo) pela faixa que o
  laboratório imprimiu no laudo. Calculado na hora sobre o `ocr_markdown` gravado:
  melhorar a leitura vale para documentos já processados, sem reprocessar.
  Sem Comparação Detalhada (expedição já fechada, pedido não encontrado,
  consulta fora do ar), só o documento enviado pelo médico na Conduta Médica
  (`origem = "medico"`) é lido pelos exames achados no próprio PDF e responde
  `origem="documento"`. O envio de clínica sem BRNET não traz valor: na Checagem
  fica só o aviso de expedição, como sempre (pedido de 15/12/2026).
- `GET /normalidade/parametros`: os parâmetros que o ProntuAI lê, só leitura.
  Decisão da Saúde em 28/10/2026: não se cadastra faixa de referência. A tela
  que os listava saiu em 09/12/2026 (#147), porque a faixa vem sempre do laudo;
  a rota fica para a tela poder voltar.

É só informação para quem checa: nada aqui muda status, faltantes ou decisão.
- `PUT /documents/{id}/normalidade/correcoes`: o revisor corrige o valor de laboratório que o OCR leu errado
  ou ajusta para normal o que veio alterado (10/12/2026). O corrigido substitui o lido aqui, na tela do médico, na
  fila do médico e na conduta; a faixa continua a do laudo. Documento já aprovado recalcula a alteração e volta para
  a fila da conduta.
`faltantes_encontrados` lista os faltantes com o laudo no documento (valor lido ou
parecer do revisor), que a tela do médico mostra como encontrados.
`laudos` traz a conclusão dos laudos que não são de laboratório (audiometria, ECG,
RX...), lida como na tela do médico (`resultado_laudos`), para a coluna da Checagem.
Fica fora de `itens`: a tela do médico e a fila da conduta seguem só com o laboratório.
O SENDER fica de fora: a leitura é apoio à checagem, não devolutiva à clínica.
"""
import hashlib
import json
import os
import logging
import math
import threading
from collections import OrderedDict
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.auth import require_roles
from app.core.database import user_db
from app.models.normalidade import CorrecaoValor, NormalidadeDocumento, ParametroLeitura
from app.models.user import User, UserRole
from app.services import faltantes_encontrados, layout_ocr, normalidade_exames as ne, resultado_laudos

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Normalidade de Exames"])

# Quem checa ou acompanha a checagem, e o MEDICO na tela Conduta Médica. Espelha o modal: CHECKER decide, CURATOR
# acompanha em modo leitura, gestão vê tudo.
_LEITORES = [UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.CURATOR, UserRole.MEDICO, UserRole.AUDITOR]
# Quem decide na Checagem corrige o valor lido; o CURATOR só acompanha.
_CORRETORES = [UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER]


def _correcoes(document_id: str) -> dict:
    """As correções do revisor; falhou, segue com o valor lido."""
    try:
        return user_db.correcoes_normalidade(document_id)
    except Exception as e:
        logger.warning(f"[NORMALIDADE] Correções não lidas no documento {document_id}: {type(e).__name__}")
        return {}


# Leitura já feita, por documento e pelo que ela usa (texto do OCR, tabela, exames lidos, correções, parecer). A
# lista da Conduta Médica pede a normalidade de cada linha ao abrir; na staging (1 CPU) as 7 leituras de ~0,3 s saíam
# em fila e os "Pontos de atenção" demoravam ~2,5 s (vistoria de 10/12/2026). Correção ou parecer novo mudam a chave;
# leitor novo só chega por deploy, que reinicia o processo e esvazia o cache.
_CACHE_MAX = 512
_cache: "OrderedDict[tuple[str, str], NormalidadeDocumento]" = OrderedDict()
_cache_trava = threading.Lock()


def _chave(document_id: str, markdown: str, tabela: list, exames_ocr: list, correcoes: dict,
           parecer: Optional[object]) -> tuple[str, str]:
    parecer_json = parecer.model_dump_json() if hasattr(parecer, "model_dump_json") else None
    corpo = json.dumps([markdown, tabela, exames_ocr, correcoes, parecer_json], sort_keys=True, default=str)
    return document_id, hashlib.sha256(corpo.encode("utf-8")).hexdigest()


def _do_cache(chave: tuple[str, str]) -> Optional[NormalidadeDocumento]:
    with _cache_trava:
        r = _cache.get(chave)
        if r is not None:
            _cache.move_to_end(chave)
        return r.model_copy(deep=True) if r is not None else None


def _guardar(chave: tuple[str, str], resposta: NormalidadeDocumento) -> None:
    with _cache_trava:
        _cache[chave] = resposta.model_copy(deep=True)
        _cache.move_to_end(chave)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)


def _linhas(document, document_id: str) -> list | None:
    try:
        return layout_ocr.alinhar(document.ocr_markdown or "", user_db.get_document_layout(document_id))
    except Exception as e:
        logger.warning(f"[NORMALIDADE] Layout indisponível no documento {document_id}: {type(e).__name__}")
        return None


def _laudos(document, document_id: str, markdown: str, tabela: list, exames_ocr: list, correcoes: dict,
            payload: dict, linhas: Optional[list]) -> list:
    """Conclusão dos laudos que não são de laboratório, para os exames encontrados da Comparação Detalhada ou, sem
    ela (envio do médico), os exames achados no PDF. A leitura é a da tela do médico (`resultado_laudos`)."""
    if tabela:
        exames = [i.get("exame") for i in tabela
                  if isinstance(i, dict) and i.get("status") in ("encontrado", "parcialmente_encontrado")]
    else:
        exames = list(exames_ocr)
    try:
        layout = user_db.get_document_layout(document_id)
    except Exception as e:
        logger.warning(f"[NORMALIDADE] Layout indisponível para os laudos do documento {document_id}: {type(e).__name__}")
        layout = None
    data = document.uploaded_at.date().isoformat() if getattr(document, "uploaded_at", None) else None
    # Onde está o laudo de cada exame: o mesmo do clique na linha, para a conclusão levar ao PDF.
    ocorrencias, paginas_lista = {}, set()
    if linhas and tabela:
        from app.api.v1.localizacao import _localizar_exames

        try:
            exames_pdf, paginas_lista = _localizar_exames(linhas, payload)
            ocorrencias = {e["exame"]: e["ocorrencias"] for e in exames_pdf}
        except Exception as e:
            logger.warning(f"[NORMALIDADE] Laudos sem posição no documento {document_id}: {type(e).__name__}")
    return resultado_laudos.avaliar(markdown, exames, exames_ocr, getattr(document, "exams_brnet", None) or [], data,
                                    layout, correcoes, ocorrencias, paginas_lista)


@router.get("/normalidade/parametros", response_model=List[ParametroLeitura])
def listar_parametros(current_user: User = Depends(require_roles(_LEITORES))) -> List[ParametroLeitura]:
    """O que o ProntuAI lê nos laudos. A faixa vem de cada laudo, não daqui."""
    return [
        ParametroLeitura(parametro=k, nome=p.nome, unidade=p.unidade, qualitativo=p.qualitativo,
                         normal_texto=p.normal_texto or None)
        for k, p in ne.PARAMETROS.items()
    ]


@router.get("/documents/{document_id}/normalidade", response_model=NormalidadeDocumento)
def normalidade_do_documento(
    document_id: str,
    current_user: User = Depends(require_roles(_LEITORES)),
) -> NormalidadeDocumento:
    """Valores lidos no PDF para os exames encontrados, com a situação de cada um."""
    if not ne.HABILITADA:
        return NormalidadeDocumento(habilitada=False)
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    payload = document.result_payload if isinstance(document.result_payload, dict) else {}
    correcoes = _correcoes(document_id)
    tabela = payload.get("tabela_comparacao") or []
    exames_ocr = getattr(document, "exams_ocr", None) or []
    markdown = document.ocr_markdown or ""
    # Sem BRNET, a leitura pelos exames do PDF é só do envio do médico (15/12/2026).
    pelo_pdf = not tabela and getattr(document, "origem", None) == "medico"
    origem = "documento" if pelo_pdf else "brnet"
    # O parecer só entra quando há faltante (é o que `faltantes_encontrados` usa); lido uma vez, vale para a chave e
    # para o cálculo.
    tem_faltante = bool(faltantes_encontrados.faltantes(tabela))
    parecer = None
    if tem_faltante:
        try:
            parecer = user_db.get_document_feedback(document_id)
        except Exception as e:
            logger.warning(f"[NORMALIDADE] Parecer não lido no documento {document_id}: {type(e).__name__}")
    chave = _chave(document_id, markdown, tabela, exames_ocr, correcoes, parecer)
    guardada = _do_cache(chave)
    if guardada is not None:
        return guardada
    # Posição no PDF de cada valor lido. Sem layout (documento antigo, OCR local), a leitura sai igual, só sem o
    # atalho até o valor.
    linhas = _linhas(document, document_id)
    try:
        if tabela or pelo_pdf:
            itens, origem = ne.avaliar(markdown, tabela, exames_ocr, linhas, correcoes)
        else:
            itens = []
    except Exception as e:
        # Leitura é informativa: falha aqui não pode travar a checagem. Só o tipo
        # do erro vai para o log; a mensagem pode carregar trecho do laudo. Falha não vai para o cache.
        logger.warning(f"[NORMALIDADE] Leitura falhou no documento {document_id}: {type(e).__name__}")
        return NormalidadeDocumento(habilitada=True, itens=[], origem=origem)
    encontrados = []
    completa = True
    if tem_faltante:
        try:
            encontrados = faltantes_encontrados.encontrados(markdown, tabela, parecer, linhas, correcoes)
        except Exception as e:
            completa = False
            logger.warning(f"[NORMALIDADE] Faltantes encontrados não avaliados no documento {document_id}: "
                           f"{type(e).__name__}")
    laudos = []
    if tabela or pelo_pdf:
        try:
            laudos = _laudos(document, document_id, markdown, tabela, exames_ocr, correcoes, payload, linhas)
        except Exception as e:
            # Como a leitura do laboratório: informativa, não trava a checagem; só o tipo do erro vai para o log.
            completa = False
            logger.warning(f"[NORMALIDADE] Conclusão dos laudos não lida no documento {document_id}: {type(e).__name__}")
    resposta = NormalidadeDocumento(habilitada=True, itens=itens, origem=origem, faltantes_encontrados=encontrados,
                                    laudos=laudos)
    if completa and linhas is not None:
        # Sem layout pode ser falha passageira do banco: não guarda, para a próxima tentar com a posição no PDF.
        _guardar(chave, resposta)
    return resposta


@router.put("/documents/{document_id}/normalidade/correcoes", status_code=status.HTTP_204_NO_CONTENT)
def corrigir_valor(
    document_id: str,
    correcao: CorrecaoValor,
    request: Request,
    current_user: User = Depends(require_roles(_CORRETORES)),
) -> None:
    """Corrige o que o OCR leu num parâmetro de laboratório. Só os campos enviados mudam: `valor` (número; null volta
    ao lido) e `situacao` ("normal" ajusta o alterado lido; null desfaz o ajuste)."""
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    campos = {k: getattr(correcao, k) for k in ("valor", "situacao") if k in correcao.model_fields_set}
    p = ne.PARAMETROS.get(correcao.parametro)
    if p is None or not campos:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Correção inválida")
    if "valor" in campos and p.qualitativo:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Só valor numérico de laboratório pode ser corrigido")
    # Na trilha, só o parâmetro e o que mudou: o valor é dado de saúde (o middleware grava o audit_log).
    request.state.audit = {"action": "normalidade.correcao", "resource": "document", "resource_id": document_id,
                           "metadata": {"document_id": document_id, "parametro": correcao.parametro,
                                        "campos": sorted(campos),
                                        "desfez": all(v is None for v in campos.values())}}
    valor_lido = None
    if campos.get("valor") is not None or campos.get("situacao") is not None:
        lida = ne.ler_valores(document.ocr_markdown or "", linhas=_linhas(document, document_id)).get(correcao.parametro)
        if lida is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail=f"{p.nome} não tem valor lido no documento")
        if campos.get("valor") is not None:
            v = campos["valor"]
            if not math.isfinite(v) or not (p.plausivel[0] <= v <= p.plausivel[1]):
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                    detail=f"Valor fora do possível para {p.nome}")
            valor_lido = lida.valor_texto
    user_db.gravar_correcao_normalidade(document_id, correcao.parametro, campos, valor_lido,
                                        current_user.id, current_user.email)
    # Já aprovado: a fila do médico e a conduta foram calculadas com a leitura antiga.
    if document.validation_status == "validated" and getattr(document, "reviewed_by", None):
        from app.services.conduta import alteracao as alteracao_medico
        from app.services.conduta.fila_aprovacao import CONDUTA_NA_APROVACAO, pedir_recalculo

        alteracao_medico.calcular_e_gravar(document_id)
        if CONDUTA_NA_APROVACAO:
            pedir_recalculo(document_id, de_outra_thread=True)
    # Ainda na Checagem, com o ML rodando logo após o envio (CONDUTA_NO_ENVIO, desligado desde a STC-1286): a sugestão
    # foi calculada com a leitura antiga.
    elif document.validation_status in ("pending", "validated") and os.getenv("CONDUTA_NO_ENVIO", "false").lower() == "true":
        from app.services.conduta.fila_aprovacao import pedir_recalculo

        pedir_recalculo(document_id, de_outra_thread=True)
