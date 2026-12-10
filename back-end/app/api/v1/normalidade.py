"""
Normalidade e alteração de exames.

- `GET /documents/{id}/normalidade`: valores lidos no PDF para cada exame da
  Comparação Detalhada, com a situação (normal, acima, abaixo) pela faixa que o
  laboratório imprimiu no laudo. Calculado na hora sobre o `ocr_markdown` gravado:
  melhorar a leitura vale para documentos já processados, sem reprocessar.
  Não depende do BRNET: sem Comparação Detalhada (expedição já fechada, pedido
  não encontrado, consulta fora do ar), lê pelos exames achados no próprio PDF
  e responde `origem="documento"`.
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
O SENDER fica de fora: a leitura é apoio à checagem, não devolutiva à clínica.
"""
import logging
import math
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.auth import require_roles
from app.core.database import user_db
from app.models.normalidade import CorrecaoValor, NormalidadeDocumento, ParametroLeitura
from app.models.user import User, UserRole
from app.services import faltantes_encontrados, layout_ocr, normalidade_exames as ne

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Normalidade de Exames"])

# Quem checa ou acompanha a checagem, e o MEDICO na tela Conduta Médica. Espelha o modal: CHECKER decide, CURATOR
# acompanha em modo leitura, gestão vê tudo.
_LEITORES = [UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.CURATOR, UserRole.MEDICO]
# A FILIAL usa o mesmo modal, mas só lê a normalidade do que enviou. As faixas de
# referência (Administração › Normalidade) seguem fora do alcance dela.
_LEITORES_DO_DOCUMENTO = [*_LEITORES, UserRole.FILIAL]
# Quem decide na Checagem corrige o valor lido; o CURATOR só acompanha.
_CORRETORES = [UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER]


def _correcoes(document_id: str) -> dict:
    """As correções do revisor; falhou, segue com o valor lido."""
    try:
        return user_db.correcoes_normalidade(document_id)
    except Exception as e:
        logger.warning(f"[NORMALIDADE] Correções não lidas no documento {document_id}: {type(e).__name__}")
        return {}


def _linhas(document, document_id: str) -> list | None:
    try:
        return layout_ocr.alinhar(document.ocr_markdown or "", user_db.get_document_layout(document_id))
    except Exception as e:
        logger.warning(f"[NORMALIDADE] Layout indisponível no documento {document_id}: {type(e).__name__}")
        return None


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
    current_user: User = Depends(require_roles(_LEITORES_DO_DOCUMENTO)),
) -> NormalidadeDocumento:
    """Valores lidos no PDF para os exames encontrados, com a situação de cada um."""
    if not ne.HABILITADA:
        return NormalidadeDocumento(habilitada=False)
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    # Principal SENDER aqui só pode ser a filial: o SENDER puro nem chega à rota.
    if current_user.role == UserRole.SENDER and document.uploaded_by_user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Você não tem permissão para acessar este documento",
        )
    payload = document.result_payload if isinstance(document.result_payload, dict) else {}
    # Posição no PDF de cada valor lido. Sem layout (documento antigo, OCR local), a leitura sai igual, só sem o
    # atalho até o valor.
    linhas = _linhas(document, document_id)
    correcoes = _correcoes(document_id)
    tabela = payload.get("tabela_comparacao") or []
    origem = "brnet" if tabela else "documento"
    try:
        itens, origem = ne.avaliar(
            document.ocr_markdown or "", tabela, getattr(document, "exams_ocr", None) or [], linhas, correcoes
        )
    except Exception as e:
        # Leitura é informativa: falha aqui não pode travar a checagem. Só o tipo
        # do erro vai para o log; a mensagem pode carregar trecho do laudo.
        logger.warning(f"[NORMALIDADE] Leitura falhou no documento {document_id}: {type(e).__name__}")
        return NormalidadeDocumento(habilitada=True, itens=[], origem=origem)
    encontrados = []
    if faltantes_encontrados.faltantes(tabela):
        try:
            encontrados = faltantes_encontrados.encontrados(
                document.ocr_markdown or "", tabela, user_db.get_document_feedback(document_id), linhas, correcoes
            )
        except Exception as e:
            logger.warning(f"[NORMALIDADE] Faltantes encontrados não avaliados no documento {document_id}: "
                           f"{type(e).__name__}")
    return NormalidadeDocumento(habilitada=True, itens=itens, origem=origem, faltantes_encontrados=encontrados)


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
        from app.services.conduta.fila_aprovacao import CONDUTA_NA_APROVACAO, fila as fila_conduta

        alteracao_medico.calcular_e_gravar(document_id)
        if CONDUTA_NA_APROVACAO:
            fila_conduta.enfileirar(document_id)
