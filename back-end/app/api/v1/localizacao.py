"""
Onde cada exame da Comparação Detalhada aparece no PDF.

- `GET /documents/{id}/localizacoes`: para cada exame da tabela de comparação,
  as linhas do documento onde ele aparece (página e caixa), na ordem em que a
  tela deve oferecer: primeiro o laudo — pelo nome, pelo sinônimo ou pelo
  título de laudo do exame ("Ficha Médica" para o Clínico) —, por último as
  páginas de lista (ASO, voucher). O revisor clica no exame e o visualizador
  rola até lá, com a linha destacada. Traz também os campos da Checklist de Campos (CPF,
  nome, data, CRM, assinatura), com as mesmas linhas que a checklist achou, e
  as pessoas do alerta de dados de outra pessoa (`identidade_laudo`).
- `GET /documents/{id}/texto`: o texto lido pelo OCR, linha a linha, com a
  posição na página. É o que a busca do visualizador usa: PDF escaneado não tem
  texto próprio, e a busca do navegador não acha nada nele.

Calculado na hora sobre o `ocr_markdown` e o layout gravados (ver
`app/services/layout_ocr.py`): melhorar o catálogo de sinônimos vale também para
documentos já processados. Documento sem layout responde `disponivel: false`.

É só navegação: nada aqui muda status, faltantes ou decisão. O SENDER puro fica
de fora, como na leitura de normalidade: é apoio à checagem.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.auth import require_roles
from app.core.database import user_db
from app.models.localizacao import DivergenciasDocumento, LocalizacoesDocumento, TextoDocumento
from app.models.user import User, UserRole
from app.services import divergencia_pagina, identidade_laudo, layout_ocr, normalidade_exames, workflow_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Localização no PDF"])

# Quem checa ou acompanha a checagem, e o MEDICO na tela Conduta Médica. Espelha o modal: CHECKER decide, CURATOR
# acompanha em modo leitura, gestão vê tudo. A FILIAL usa o mesmo modal, mas só
# nos documentos que enviou (`_garantir_leitura`).
_LEITORES = [UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.CURATOR, UserRole.MEDICO, UserRole.FILIAL]
# A divergência por página vai também à clínica, no Histórico e nos Pendentes: é
# o PDF que ela mesma enviou (`_garantir_leitura` a prende aos próprios envios).
_LEITORES_DIVERGENCIA = [*_LEITORES, UserRole.SENDER]


def _garantir_leitura(current_user: User, document) -> None:
    """Principal SENDER aqui só pode ser a filial: o SENDER puro nem chega à rota."""
    if current_user.role == UserRole.SENDER and document.uploaded_by_user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Você não tem permissão para acessar este documento",
        )


def _localizar_campos(
    linhas: list[layout_ocr.LinhaPosicionada],
    patient_name: str | None,
    patient_cpf: str | None = None,
    outras_pessoas: list[dict] | None = None,
) -> list[dict]:
    """
    Onde está cada campo da Checklist de Campos. Aplica as regras da própria
    checklist (`workflow_service.linhas_dos_campos`) às linhas pareadas com o
    PDF, na mesma ordem: as ocorrências são as linhas que a checklist mostra como
    evidência. A caixa é a do trecho que casou (o número do CPF, a data, o CRM
    com o número), ou a linha inteira quando não dá para apontar.

    Cada pessoa do alerta de dados de outra pessoa (`outras_pessoas`, como a
    análise gravou em `analysis_details.outra_pessoa`) entra também, com a chave
    gravada: o CPF e o nome dela no PDF. Não detecta de novo — a chave e as
    pessoas são as que a tela recebeu no payload.
    """
    pares = [(linha.texto, workflow_service._normalizar_busca(linha.texto)) for linha in linhas]
    campos = []
    for campo, _rotulo, indices in workflow_service.linhas_dos_campos(pares, patient_name, patient_cpf):
        ocorrencias = []
        for i in indices:
            linha = linhas[i]
            trecho = workflow_service.trecho_do_campo(campo, linha.texto, patient_name, patient_cpf)
            caixa = layout_ocr.caixa_do_trecho(linha, *trecho) if trecho else linha.caixa
            ocorrencias.append({"pagina": linha.pagina, "caixas": [layout_ocr.caixa_json(caixa)]})
        if ocorrencias:
            campos.append({"campo": campo, "ocorrencias": ocorrencias})

    textos = [linha.texto for linha in linhas]
    for pessoa in outras_pessoas or []:
        if not isinstance(pessoa, dict) or not pessoa.get("chave"):
            continue
        ocorrencias = []
        for i in identidade_laudo.linhas_salvas(pessoa, textos):
            linha = linhas[i]
            trecho = identidade_laudo.trecho_salvo(pessoa, linha.texto)
            caixa = layout_ocr.caixa_do_trecho(linha, *trecho) if trecho else linha.caixa
            ocorrencias.append({"pagina": linha.pagina, "caixas": [layout_ocr.caixa_json(caixa)]})
        if ocorrencias:
            campos.append({"campo": pessoa["chave"], "ocorrencias": ocorrencias})
    return campos


def _nomes_do_resultado(exame: str) -> set[str]:
    """Os nomes com que o laudo imprime o resultado do exame de um parâmetro só, como a leitura de valores os procura:
    o laudo de TRIGLICERÍDEOS se chama "TRIGLICÉRIDES", e o clique caía só na lista do ASO (15/12/2026)."""
    chaves = normalidade_exames.parametros_do_exame(exame)
    if len(chaves) != 1:
        return set()
    return {workflow_service._normalizar_busca(nome) for nome in normalidade_exames.PARAMETROS[chaves[0]].nomes}


def _localizar_exames(
    linhas: list[layout_ocr.LinhaPosicionada],
    payload: dict,
) -> tuple[list[dict], set[int]]:
    """Onde cada exame da tabela de comparação aparece, na ordem da tela, e as
    páginas de lista (ASO, voucher)."""
    detalhes = (payload.get("analysis_details") or {}).get("match_confidence") or []
    lido_no_ocr = {d.get("exame"): d.get("ocr_match") for d in detalhes if isinstance(d, dict)}

    normalizadas = layout_ocr.normalizar_linhas(linhas, workflow_service._normalizar_busca)
    termos = {}
    for item in payload.get("tabela_comparacao") or []:
        exame = item.get("exame") if isinstance(item, dict) else None
        if exame and exame not in termos:
            termos[exame] = workflow_service.termos_do_exame(exame, lido_no_ocr.get(exame)) | _nomes_do_resultado(exame)
    paginas_lista = layout_ocr.paginas_de_lista(linhas, normalizadas, termos.values())
    titulos = {exame: layout_ocr.titulos_do_exame(workflow_service._normalizar_busca(exame)) for exame in termos}
    linhas_lista = layout_ocr.linhas_de_lista(normalizadas, [(termos[e], titulos[e]) for e in termos])
    exames = []
    for exame, termos_do_exame in termos.items():
        ocorrencias = layout_ocr.localizar_termos(
            linhas,
            normalizadas,
            termos_do_exame,
            paginas_lista,
            titulos[exame],
            layout_ocr.titulos_principais_do_exame(workflow_service._normalizar_busca(exame)),
            linhas_lista,
        )
        if ocorrencias:
            exames.append({"exame": exame, "ocorrencias": ocorrencias})
    return exames, paginas_lista


def _inicios_de_laudo(
    linhas: list[layout_ocr.LinhaPosicionada],
    payload: dict,
) -> tuple[dict[int, dict], set[int]]:
    """A página em que começa o laudo de cada exame da tabela — a primeira
    ocorrência dele fora das páginas de lista, que `localizar_termos` já põe na
    frente —, com a caixa da linha que o identifica; e as páginas de lista."""
    exames, paginas_lista = _localizar_exames(linhas, payload)
    inicios: dict[int, dict] = {}
    for exame in exames:
        laudo = next((o for o in exame["ocorrencias"] if o["pagina"] not in paginas_lista), None)
        if laudo and laudo["pagina"] not in inicios:
            inicios[laudo["pagina"]] = laudo["caixas"][0]
    return inicios, paginas_lista


@router.get("/documents/{document_id}/localizacoes", response_model=LocalizacoesDocumento)
def localizacoes_do_documento(
    document_id: str,
    current_user: User = Depends(require_roles(_LEITORES)),
) -> LocalizacoesDocumento:
    """Para cada exame da Comparação Detalhada, onde ele aparece no PDF."""
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    _garantir_leitura(current_user, document)
    try:
        linhas = layout_ocr.alinhar(document.ocr_markdown or "", user_db.get_document_layout(document_id))
        if linhas is None:
            return LocalizacoesDocumento(disponivel=False)

        payload = document.result_payload if isinstance(document.result_payload, dict) else {}
        exames, _paginas_lista = _localizar_exames(linhas, payload)
        cpf_paciente = payload.get("cpf_processado") or document.cpf
        campos = _localizar_campos(
            linhas,
            payload.get("patient_name"),
            cpf_paciente,
            (payload.get("analysis_details") or {}).get("outra_pessoa"),
        )
    except Exception as e:
        # Navegação é apoio: falha aqui não pode travar a checagem. Só o tipo do
        # erro vai para o log; a mensagem pode carregar trecho do documento.
        logger.warning(f"[LOCALIZACAO] Falhou no documento {document_id}: {type(e).__name__}")
        return LocalizacoesDocumento(disponivel=False)
    return LocalizacoesDocumento(disponivel=True, exames=exames, campos=campos)


@router.get("/documents/{document_id}/divergencias-pagina", response_model=DivergenciasDocumento)
def divergencias_do_documento(
    document_id: str,
    current_user: User = Depends(require_roles(_LEITORES_DIVERGENCIA)),
) -> DivergenciasDocumento:
    """Em que página o CPF ou o nome do paciente não bate: de outra pessoa, ou
    ausente do laudo (`app/services/divergencia_pagina.py`). Calculado na hora,
    como `/localizacoes`: vale também para documentos já processados."""
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    _garantir_leitura(current_user, document)
    try:
        linhas = layout_ocr.alinhar(document.ocr_markdown or "", user_db.get_document_layout(document_id))
        if not linhas:
            return DivergenciasDocumento(disponivel=False)
        payload = document.result_payload if isinstance(document.result_payload, dict) else {}
        inicios, paginas_lista = _inicios_de_laudo(linhas, payload)
        divergencias = divergencia_pagina.divergencias(
            linhas,
            inicios,
            paginas_lista,
            payload.get("patient_name"),
            payload.get("cpf_processado") or document.cpf,
            (payload.get("analysis_details") or {}).get("outra_pessoa"),
        )
    except Exception as e:
        # Informativo: falha aqui não trava a tela. Só o tipo do erro vai para o log.
        logger.warning(f"[LOCALIZACAO] Divergência por página falhou no documento {document_id}: {type(e).__name__}")
        return DivergenciasDocumento(disponivel=False)
    return DivergenciasDocumento(disponivel=True, divergencias=divergencias)


@router.get("/documents/{document_id}/texto", response_model=TextoDocumento)
def texto_do_documento(
    document_id: str,
    current_user: User = Depends(require_roles(_LEITORES)),
) -> TextoDocumento:
    """O texto do OCR com a posição de cada linha, para a busca no documento.

    É o mesmo texto que o revisor já vê no PDF; nada sai do que a checagem mostra.
    """
    document = user_db.get_document_by_id(document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento não encontrado")
    _garantir_leitura(current_user, document)
    try:
        linhas = layout_ocr.alinhar(document.ocr_markdown or "", user_db.get_document_layout(document_id))
    except Exception as e:
        logger.warning(f"[LOCALIZACAO] Texto indisponível no documento {document_id}: {type(e).__name__}")
        linhas = None
    if not linhas:
        return TextoDocumento(disponivel=False)
    escala = layout_ocr.ESCALA
    return TextoDocumento(
        disponivel=True,
        linhas=[
            {
                "pagina": linha.pagina,
                "texto": linha.texto,
                **layout_ocr.caixa_json(linha.caixa),
                "palavras": [[x / escala, w / escala] for x, w in linha.palavras],
            }
            for linha in linhas
        ],
    )
