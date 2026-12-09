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
`faltantes_encontrados` lista os faltantes com o laudo no documento (valor lido ou
parecer do revisor), que a tela do médico mostra como encontrados.
O SENDER fica de fora: a leitura é apoio à checagem, não devolutiva à clínica.
"""
import logging
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.auth import require_roles
from app.core.database import user_db
from app.models.normalidade import NormalidadeDocumento, ParametroLeitura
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
    try:
        # Posição no PDF de cada valor lido. Sem layout (documento antigo, OCR
        # local), a leitura sai igual, só sem o atalho até o valor.
        linhas = layout_ocr.alinhar(document.ocr_markdown or "", user_db.get_document_layout(document_id))
    except Exception as e:
        logger.warning(f"[NORMALIDADE] Layout indisponível no documento {document_id}: {type(e).__name__}")
        linhas = None
    tabela = payload.get("tabela_comparacao") or []
    origem = "brnet" if tabela else "documento"
    try:
        itens, origem = ne.avaliar(
            document.ocr_markdown or "", tabela, getattr(document, "exams_ocr", None) or [], linhas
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
                document.ocr_markdown or "", tabela, user_db.get_document_feedback(document_id), linhas
            )
        except Exception as e:
            logger.warning(f"[NORMALIDADE] Faltantes encontrados não avaliados no documento {document_id}: "
                           f"{type(e).__name__}")
    return NormalidadeDocumento(habilitada=True, itens=itens, origem=origem, faltantes_encontrados=encontrados)
