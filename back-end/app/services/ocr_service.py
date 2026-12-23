import hashlib
import os
import asyncio
import time
import tempfile
import io
import re
import json
import unicodedata
import shutil
import subprocess
from openai import OpenAI
from typing import Dict, Any, List, Optional, Callable
import logging
import uuid
from datetime import datetime
import time
import math
import threading
import contextvars
from concurrent.futures import ThreadPoolExecutor, as_completed
from weakref import WeakKeyDictionary

# Importações do AWS Textract (para migração do OCR)
import boto3
from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError
from PyPDF2 import PdfReader, PdfWriter

# Importações condicionais do Docling/PyTorch (apenas se USE_TEXTRACT=false)
try:
    # Define variável de ambiente para gerenciamento de memória do PyTorch
    os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"
    from docling.document_converter import DocumentConverter
    import torch
    DOCLING_AVAILABLE = True
except ImportError:
    DOCLING_AVAILABLE = False
    DocumentConverter = None
    torch = None

from app.core.config import settings
from app.services.patient_name_extractor import extract_patient_name_from_markdown
from app.core import metrics
from app.core.pii import mask_cpf, mask_identifier, mask_name, mask_filename
from app.core import pii_redaction
from app.services import layout_ocr
from app.services import reordenacao_paginas

logger = logging.getLogger(__name__)

client = OpenAI(api_key=settings.OPENAI_API_KEY)

# Inicializar clientes AWS (Textract + S3) quando USE_TEXTRACT=true
textract_client = None
s3_client = None
if settings.USE_TEXTRACT:
    try:
        textract_client = boto3.client(
            'textract',
            region_name=settings.AWS_REGION,
            aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY
        )
        s3_client = boto3.client(
            's3',
            region_name=settings.AWS_REGION,
            aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY
        )
        logger.info("[OCR] Clientes AWS Textract e S3 inicializados com sucesso")
    except Exception as e:
        logger.error(f"[OCR] Erro ao inicializar clientes AWS: {e}")
        logger.warning("[OCR] Fallback para Docling será usado")

# Prompt detalhado para LLM
MODELO_GPT = settings.MODELO_GPT

# Prompt detalhado para LLM
PROMPT_EXTRAIR_EXAMES = """
Você é um assistente de extração de dados altamente preciso.
Sua tarefa é extrair a lista de nomes de exames de um texto.
Considere como exame qualquer linha que contenha uma lista clara de exames ou procedimentos realizados, linhas no formato 'NOME DO EXAME - DATA',
ou qualquer header do tipo '## NOME DO EXAME'. Extraia o nome do exame do header, ignorando o prefixo '##' e espaços.
Nesses casos, extraia apenas o nome antes do hífen como exame.
Se o texto não contiver uma lista clara de exames ou procedimentos, retorne uma lista vazia.
Não infira exames a partir de menções genéricas como 'exame de sangue'.
Ignore nomes de empresas, marcas, logos ou setores (ex: "BR MED", "SAUDE CORPORATIVA").
Responda APENAS com um objeto JSON válido, sem nenhum texto adicional antes ou depois.
O formato do JSON deve ser: {"exames": ["<exame1>", "<exame2>"]}.
Se nenhum exame for encontrado, use uma lista vazia [] para a chave "exames".
Não invente exames e ignore informações irrelevantes.
Retorne os nomes dos exames em caixa alta.
"""

NON_EXAM_TERMS = {
    "BR MED",
    "BRMED",
    "SAUDE CORPORATIVA",
    "SAUDE",
    "CORPORATIVA",
    "BR MED SAUDE CORPORATIVA",
    "FICHA MEDICA",
    "FICHA MEDICA PERIODICO",
}

def normalizar_texto(texto: str) -> str:
    texto_normalizado = unicodedata.normalize("NFKD", texto)
    texto_normalizado = "".join(
        c for c in texto_normalizado if not unicodedata.combining(c)
    )
    texto_normalizado = re.sub(r"\s+", " ", texto_normalizado).strip().upper()
    return texto_normalizado

def filtrar_exames(exames: List[str]) -> List[str]:
    filtrados = []
    vistos = set()
    for exame in exames:
        if not isinstance(exame, str):
            continue
        normalizado = normalizar_texto(exame)
        if not normalizado:
            continue
        if normalizado in NON_EXAM_TERMS:
            continue
        # Rede de segurança da redação: se o modelo ecoar um marcador ([NOME],
        # [CPF]...) como se fosse exame, ele morre aqui.
        if pii_redaction.contem_marcador(normalizado):
            continue
        if re.search(r"\bBR\s*MED\b", normalizado):
            continue
        if "SAUDE CORPORATIVA" in normalizado:
            continue
        if normalizado in vistos:
            continue
        vistos.add(normalizado)
        filtrados.append(exame)
    return filtrados

def processar_arquivo_docling(file) -> str:
    """Processa o arquivo com Docling e retorna o markdown extraído."""
    if not DOCLING_AVAILABLE:
        raise ImportError(
            "Docling não está instalado. "
            "Para usar Docling OCR, instale: pip install docling torch torchvision. "
            "Ou configure USE_TEXTRACT=true no .env para usar AWS Textract."
        )

    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import PdfFormatOption

    # Configurações otimizadas para velocidade
    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_ocr = True  # Habilita OCR
    pipeline_options.do_table_structure = False  # Desabilita detecção de tabelas (mais rápido)
    pipeline_options.table_structure_options.do_cell_matching = False

    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
        }
    )
    resultado = converter.convert(file)
    markdown = resultado.document.export_to_markdown()
    return markdown


# Confiança de leitura por página — gravada em sombra, ninguém lê ainda.
#
# Existe para medir página ilegível (scan apagado, borrado, torto) a partir do
# `ocr_markdown` já gravado, sem chamar o Textract de novo. Sai logo depois do
# marcador de página, numa linha própria e num comentário SEPARADO — o
# `_RE_PAGINA_MARKDOWN` de `workflow_service` casa `<!-- pagina N -->` exato e
# não pode passar a casar outra coisa. Formato estável, um campo por chave:
#
#     <!-- leitura pagina=3 confianca=91.4 palavras=812 baixa=0.12 -->
#
#   pagina     número da página (o mesmo do marcador logo acima).
#   confianca  média do `Confidence` das LINE da página, 1 casa decimal; sem
#              LINE com confiança, média das WORD. Página sem texto lido sai
#              com 0.0 — use `palavras=0` para separar esse caso, nunca o 0.0.
#   palavras   quantidade de blocos WORD da página.
#   baixa      fração das WORD com `Confidence` < LEITURA_CONFIANCA_BAIXA,
#              2 casas decimais; 0.00 quando `palavras=0`.
#
# Para parsear: `RE_LEITURA_PAGINA` abaixo. Os campos sempre vêm todos e na
# mesma ordem; campo novo, se um dia houver, entra no fim.
LEITURA_CONFIANCA_BAIXA = 80.0
RE_LEITURA_PAGINA = re.compile(
    r"<!--\s*leitura\s+pagina=(\d+)\s+confianca=([\d.]+)\s+"
    r"palavras=(\d+)\s+baixa=([\d.]+)\s*-->"
)
# Comentários que o OCR acrescenta ao markdown; saem antes do envio à OpenAI.
_RE_COMENTARIO_OCR = re.compile(r"<!--\s*(?:pagina|leitura)\b[^>]*-->")


def _estatistica_de_leitura(blocos: list[dict]) -> tuple[float, int, float]:
    """(confiança média, nº de WORD, fração de WORD abaixo do limiar)."""
    conf_linhas = [
        float(b['Confidence']) for b in blocos
        if b.get('BlockType') == 'LINE' and b.get('Confidence') is not None
    ]
    palavras = [b for b in blocos if b.get('BlockType') == 'WORD']
    conf_palavras = [
        float(b['Confidence']) for b in palavras if b.get('Confidence') is not None
    ]
    base = conf_linhas or conf_palavras
    confianca = sum(base) / len(base) if base else 0.0
    baixas = sum(1 for c in conf_palavras if c < LEITURA_CONFIANCA_BAIXA)
    fracao = baixas / len(palavras) if palavras else 0.0
    return confianca, len(palavras), fracao


def _comentario_de_leitura(pagina: int, blocos: list[dict]) -> str:
    confianca, palavras, fracao = _estatistica_de_leitura(blocos)
    return (
        f"<!-- leitura pagina={pagina} confianca={confianca:.1f} "
        f"palavras={palavras} baixa={fracao:.2f} -->"
    )


def textract_to_markdown(textract_response: dict, pagina: Optional[int] = None) -> str:
    """
    Converte resposta JSON do AWS Textract em formato markdown.
    Preserva formato compatível com a lógica de extração existente (regex CPF + LLM exames).

    Args:
        textract_response: Resposta completa do detect_document_text()
        pagina: Número da página quando a resposta é de UMA página só (Textract
            síncrono, chamado página a página). Vale para todos os blocos e
            prevalece sobre o `Page` que eles tragam.

    Returns:
        str: Texto em formato markdown compatível com o pipeline atual

    Estratégia de conversão:
    - Blocos do tipo LINE são convertidos em linhas de texto
    - Texto curto em maiúsculas (≤ 4 palavras) se torna cabeçalho markdown (##)
    - Preserva padrões UF/CPF para detecção via regex
    - Cada página abre com o comentário `<!-- pagina N -->`, seguido do
      comentário de leitura (ver `RE_LEITURA_PAGINA`)

    O marcador de página existe porque o nome de um exame aparecer no markdown
    não prova que o laudo veio junto: o ASO imprime a lista de exames
    complementares, e o nome lido dali é indistinguível do nome lido de um laudo
    de verdade. Com a página é possível perguntar se o exame aparece FORA da
    página do ASO — ver `_exames_sem_laudo` em `workflow_service`.

    Sai como comentário HTML para não virar conteúdo, e `extrair_exames_ia`
    retira os dois comentários antes do envio à OpenAI, para o prompt receber o
    mesmo texto de sempre.

    De onde vem o número da página:
    - síncrono por página (`processar_pdf_textract_sincrono_por_pagina`, o
      caminho principal): a resposta não traz `Page`, então quem chama passa
      `pagina`. Até out/2026 isso não acontecia e nenhum documento tinha o
      marcador (0 de 2.864 entre 28/09 e 18/10).
    - assíncrono: os blocos de todas as páginas vêm juntos, cada um com `Page`;
      um marcador por troca de página, nunca repetido.
    - sem `pagina` e sem `Page`: nenhum marcador, markdown como era.

    Página sem nenhum texto lido também recebe marcador — ela existe no PDF e
    conta para `_paginas_do_markdown` — com `palavras=0` no comentário de leitura.
    """
    blocos = textract_response.get('Blocks', []) or []

    def _pagina_do_bloco(block: dict) -> Optional[int]:
        return pagina if pagina is not None else block.get('Page')

    # Primeira passada: blocos por página, para a estatística de leitura.
    blocos_por_pagina: dict[int, list[dict]] = {}
    for block in blocos:
        numero = _pagina_do_bloco(block)
        if numero is not None:
            blocos_por_pagina.setdefault(numero, []).append(block)

    lines = []
    paginas_emitidas: set[int] = set()

    def _abrir_pagina(numero: Optional[int]) -> None:
        if numero is None or numero in paginas_emitidas:
            return
        paginas_emitidas.add(numero)
        lines.append(f"\n<!-- pagina {numero} -->")
        lines.append(_comentario_de_leitura(numero, blocos_por_pagina.get(numero, [])) + "\n")

    if pagina is not None:
        _abrir_pagina(pagina)

    for block in blocos:
        tipo = block.get('BlockType')
        if tipo == 'PAGE':
            # Abre a página mesmo que ela não tenha nenhuma LINE.
            _abrir_pagina(_pagina_do_bloco(block))
            continue
        if tipo == 'LINE':
            text = (block.get('Text') or '').strip()

            if not text:
                continue

            _abrir_pagina(_pagina_do_bloco(block))

            # Detectar possíveis cabeçalhos de exames:
            # - Texto curto (até 4 palavras)
            # - Maioria em maiúsculas (pelo menos 50% dos caracteres alfabéticos)
            words = text.split()
            if len(words) <= 4:
                alpha_chars = [c for c in text if c.isalpha()]
                upper_chars = [c for c in text if c.isupper()]

                # Se pelo menos 50% das letras são maiúsculas, considerar como cabeçalho
                if alpha_chars and len(upper_chars) / len(alpha_chars) >= 0.5:
                    lines.append(f"\n## {text}\n")
                    continue

            # Texto normal
            lines.append(text)

    markdown = '\n'.join(lines)
    return markdown


def reparar_pdf_para_textract(file_path: str) -> str:
    """
    Repara e reescreve PDF para garantir compatibilidade com AWS Textract.
    Remove proteções, criptografia e reescreve em formato padrão.

    Args:
        file_path: Caminho do PDF original

    Returns:
        str: Caminho do PDF reparado (arquivo temporário)
    """
    try:
        logger.info(f"[OCR] Reparando PDF para compatibilidade Textract: {mask_filename(file_path)}")

        # Ler o PDF original
        reader = PdfReader(file_path)
        writer = PdfWriter()

        # Copiar todas as páginas para um novo PDF limpo
        for page_num, page in enumerate(reader.pages):
            writer.add_page(page)
            logger.debug(f"[OCR] Página {page_num + 1}/{len(reader.pages)} processada")

        # Criar arquivo temporário para o PDF reparado
        fd, temp_repaired_path = tempfile.mkstemp(suffix='.pdf')
        os.close(fd)

        # Escrever PDF reparado
        with open(temp_repaired_path, 'wb') as output_file:
            writer.write(output_file)

        logger.info(f"[OCR] PDF reparado salvo em: {temp_repaired_path}")
        return temp_repaired_path

    except Exception as e:
        logger.error(f"[OCR] Erro ao reparar PDF: {e}")
        # Se falhar, retorna o original
        logger.warning(f"[OCR] Usando PDF original sem reparo")
        return file_path


def _resolver_objeto_pdf(obj):
    """
    Resolve referências indiretas do PDF (IndirectObject) para o objeto real.

    PDFs gerados por PDFium (e outros) apontam /Resources, /XObject etc. por
    referência indireta. O PyPDF2 não faz proxy transparente de `in`/`.get()`
    nesses objetos, então acessá-los sem resolver levanta TypeError/AttributeError
    e a página passa a ser lida como "sem imagem".
    """
    return obj.get_object() if hasattr(obj, "get_object") else obj


def _pagina_tem_imagem(page, depth: int = 0) -> bool:
    if depth > 2:
        return False
    try:
        resources = _resolver_objeto_pdf(page.get("/Resources")) if hasattr(page, "get") else None
        if resources is None:
            resources = page if isinstance(page, dict) else {}
        if "/XObject" not in resources:
            resources = _resolver_objeto_pdf(resources.get("/Resources")) if isinstance(resources, dict) else resources
            if resources is None:
                resources = {}
        xobject = _resolver_objeto_pdf(resources.get("/XObject")) or {}
        for obj in xobject.values():
            try:
                resolved = _resolver_objeto_pdf(obj)
                subtype = resolved.get("/Subtype")
                if subtype == "/Image":
                    return True
                if subtype == "/Form":
                    form_resources = _resolver_objeto_pdf(resolved.get("/Resources")) or {}
                    if form_resources.get("/XObject"):
                        if _pagina_tem_imagem(form_resources, depth + 1):
                            return True
            except Exception as e:
                logger.debug(f"[OCR] Falha ao inspecionar XObject da página: {e}")
                continue
    except Exception as e:
        logger.debug(f"[OCR] Falha ao inspecionar recursos da página: {e}")
        return False
    return False

def detectar_documento_digitalizado(file_path: str) -> bool:
    try:
        reader = PdfReader(file_path)
        total_pages = len(reader.pages)
        if total_pages == 0:
            return False

        max_pages = max(1, min(total_pages, settings.TEXTRACT_SCAN_DETECT_PAGES))
        texto_total = 0
        paginas_com_imagem = 0

        for idx in range(max_pages):
            page = reader.pages[idx]
            texto = page.extract_text() or ""
            texto_total += len(texto.strip())
            if _pagina_tem_imagem(page):
                paginas_com_imagem += 1

        avg_chars = texto_total / max_pages if max_pages else 0
        image_ratio = paginas_com_imagem / max_pages if max_pages else 0

        logger.info(
            f"[OCR] Heurística PDF: páginas={max_pages}, chars_medio={avg_chars:.1f}, imagens_ratio={image_ratio:.2f}"
        )

        if avg_chars < settings.TEXTRACT_SCAN_DETECT_MIN_CHARS_PER_PAGE:
            return True
        return image_ratio >= settings.TEXTRACT_SCAN_DETECT_MIN_IMAGE_RATIO
    except Exception as e:
        logger.warning(f"[OCR] Falha ao detectar documento digitalizado: {e}")
        return False

def otimizar_pdf_para_textract(file_path: str) -> str:
    """
    Tenta reduzir o tamanho do PDF para acelerar o Textract.
    Usa Ghostscript se disponivel. Se nao houver, retorna o original.
    """
    if not settings.TEXTRACT_PREPROCESS_PDF:
        return file_path

    try:
        tamanho_mb = os.path.getsize(file_path) / (1024 * 1024)
    except OSError:
        return file_path

    mode = settings.TEXTRACT_PREPROCESS_MODE
    is_scanned = False
    if mode == "auto":
        is_scanned = detectar_documento_digitalizado(file_path)
    elif mode == "scanned":
        is_scanned = True
    elif mode == "digital":
        is_scanned = False

    max_mb = settings.TEXTRACT_PREPROCESS_MAX_MB_SCANNED if is_scanned else settings.TEXTRACT_PREPROCESS_MAX_MB_DIGITAL
    gs_quality = settings.TEXTRACT_GS_PDFSETTINGS_SCANNED if is_scanned else settings.TEXTRACT_GS_PDFSETTINGS_DIGITAL

    if is_scanned and settings.TEXTRACT_PREPROCESS_SKIP_SCANNED:
        logger.info("[OCR] Documento escaneado detectado. Pulando compressao para evitar perda.")
        return file_path

    if tamanho_mb <= max_mb:
        return file_path

    gs_path = shutil.which("gs")
    if not gs_path:
        logger.info("[OCR] Ghostscript nao encontrado, pulando otimizacao do PDF")
        return file_path

    fd, temp_optimized_path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)

    logger.info(
        f"[OCR] Preprocessamento PDF: mode={mode}, scanned={is_scanned}, "
        f"max_mb={max_mb}, gs={gs_quality}"
    )
    cmd = [
        gs_path,
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.4",
        f"-dPDFSETTINGS=/{gs_quality}",
        "-dNOPAUSE",
        "-dQUIET",
        "-dBATCH",
        f"-sOutputFile={temp_optimized_path}",
        file_path,
    ]

    try:
        subprocess.run(cmd, check=True)
        otimizado_mb = os.path.getsize(temp_optimized_path) / (1024 * 1024)
        savings_mb = tamanho_mb - otimizado_mb
        savings_ratio = savings_mb / tamanho_mb if tamanho_mb else 0
        logger.info(
            f"[OCR] PDF otimizado via Ghostscript: {tamanho_mb:.2f} MB -> {otimizado_mb:.2f} MB"
        )
        if (
            savings_mb < settings.TEXTRACT_GS_MIN_SAVINGS_MB
            or savings_ratio < settings.TEXTRACT_GS_MIN_SAVINGS_RATIO
        ):
            logger.info("[OCR] Ganho pequeno na compressao. Mantendo PDF original.")
            if os.path.exists(temp_optimized_path):
                os.remove(temp_optimized_path)
            return file_path
        return temp_optimized_path
    except Exception as e:
        logger.warning(f"[OCR] Falha ao otimizar PDF: {e}")
        if os.path.exists(temp_optimized_path):
            os.remove(temp_optimized_path)
        return file_path


def aguardar_job_textract(
    job_id: str,
    max_attempts: int = 180,
    max_wait_seconds: int = 30,
    progress_hook: Optional[Callable[[str], None]] = None,
    heartbeat_seconds: int = 15,
    status_hook: Optional[Callable[[str], None]] = None
) -> str:
    """
    Aguarda a conclusão de um job do Textract (StartDocumentTextDetection).
    Usa polling adaptativo: começa com 1s e aumenta gradualmente até 5s.

    Args:
        job_id: ID do job retornado por start_document_text_detection
        max_attempts: Número máximo de tentativas (padrão: 180)
        max_wait_seconds: Tempo máximo total de espera (padrão: 30s)

    Returns:
        str: Status final do job ('SUCCEEDED', 'FAILED', etc)

    Raises:
        TimeoutError: Se o job não completar no tempo máximo
        ClientError: Se houver erro ao consultar status
    """
    logger.info(f"[OCR] Aguardando conclusão do job Textract: {job_id}")

    if textract_client is None:
        raise RuntimeError("Cliente Textract não foi inicializado")

    start_time = time.monotonic()
    last_heartbeat = start_time
    if progress_hook:
        progress_hook("OCR em andamento (job iniciado)")
    for attempt in range(1, max_attempts + 1):
        elapsed = time.monotonic() - start_time
        if elapsed >= max_wait_seconds:
            raise TimeoutError(
                f"Job Textract não completou após {max_wait_seconds} segundos"
            )

        try:
            response = textract_client.get_document_text_detection(JobId=job_id)
            status = response['JobStatus']

            logger.debug(f"[OCR] Tentativa {attempt}/{max_attempts} - Status: {status}")
            if status_hook:
                status_hook(status)

            if status == 'SUCCEEDED':
                logger.info(f"[OCR] Job concluído com sucesso após {attempt} tentativas")
                return status
            elif status == 'FAILED':
                status_message = response.get('StatusMessage', 'Sem detalhes')
                logger.error(f"[OCR] Job falhou: {status_message}")
                raise RuntimeError(f"Textract job falhou: {status_message}")
            elif status in ['IN_PROGRESS', 'PENDING']:
                # Polling adaptativo: 1s nas primeiras 10 tentativas, depois aumenta até 5s
                if attempt <= 10:
                    sleep_time = 1
                elif attempt <= 30:
                    sleep_time = 2
                else:
                    sleep_time = 5

                logger.debug(f"[OCR] Job ainda em progresso, aguardando {sleep_time}s...")
                time.sleep(sleep_time)
            else:
                logger.warning(f"[OCR] Status desconhecido: {status}, aguardando 2s...")
                time.sleep(2)

            if progress_hook and (time.monotonic() - last_heartbeat) >= heartbeat_seconds:
                progress_hook(f"OCR em andamento ({status.lower()})...")
                last_heartbeat = time.monotonic()

        except ClientError as e:
            logger.error(f"[OCR] Erro ao verificar status do job: {e}")
            raise
        except Exception as e:
            logger.error(f"[OCR] Erro inesperado ao verificar status: {e}")
            raise

    raise TimeoutError(f"Job Textract não completou após {max_attempts} tentativas")


def aguardar_job_textract_shadow(
    job_ids: List[str],
    max_wait_seconds: int,
    progress_hook: Optional[Callable[[str], None]] = None,
    heartbeat_seconds: int = 15,
) -> str:
    """
    Aguarda a conclusão de qualquer job Textract em paralelo (shadow jobs).
    Retorna o job_id que concluir com sucesso primeiro.
    """
    if textract_client is None:
        raise RuntimeError("Cliente Textract não foi inicializado")

    start_times = {job_id: time.monotonic() for job_id in job_ids}
    last_heartbeat = time.monotonic()
    last_errors: dict[str, str] = {}
    status_map: dict[str, str] = {job_id: "IN_PROGRESS" for job_id in job_ids}
    attempt = 0

    while True:
        attempt += 1
        now = time.monotonic()
        active_jobs = []

        for job_id in job_ids:
            status = status_map.get(job_id, "IN_PROGRESS")
            if status in {"SUCCEEDED", "FAILED", "TIMEOUT"}:
                continue
            if now - start_times[job_id] >= max_wait_seconds:
                status_map[job_id] = "TIMEOUT"
                continue
            active_jobs.append(job_id)

        if not active_jobs:
            if any(status == "FAILED" for status in status_map.values()):
                error_msg = next(iter(last_errors.values()), "Textract job falhou.")
                raise RuntimeError(error_msg)
            raise TimeoutError(
                f"Job Textract não completou após {max_wait_seconds} segundos"
            )

        for job_id in active_jobs:
            try:
                response = textract_client.get_document_text_detection(JobId=job_id)
                status = response["JobStatus"]
                status_map[job_id] = status
                logger.debug(
                    f"[OCR] Shadow job {job_id} tentativa {attempt} - Status: {status}"
                )

                if status == "SUCCEEDED":
                    logger.info(f"[OCR] Shadow job concluído com sucesso: {job_id}")
                    return job_id
                if status == "FAILED":
                    status_message = response.get("StatusMessage", "Sem detalhes")
                    last_errors[job_id] = f"Textract job falhou: {status_message}"
                    logger.error(f"[OCR] Shadow job falhou: {status_message}")
            except ClientError as e:
                last_errors[job_id] = str(e)
                logger.error(f"[OCR] Erro ao verificar status do shadow job: {e}")
                status_map[job_id] = "FAILED"

        if progress_hook and (time.monotonic() - last_heartbeat) >= heartbeat_seconds:
            progress_hook("OCR em andamento (shadow jobs)...")
            last_heartbeat = time.monotonic()

        # Polling adaptativo: 1s nas primeiras 10 tentativas, depois aumenta até 5s
        if attempt <= 10:
            sleep_time = 1
        elif attempt <= 30:
            sleep_time = 2
        else:
            sleep_time = 5
        time.sleep(sleep_time)


def calcular_timeout_textract(tamanho_mb: float) -> int:
    base = settings.TEXTRACT_MIN_WAIT_SECONDS
    per_mb = settings.TEXTRACT_WAIT_SECONDS_PER_MB
    max_wait = settings.TEXTRACT_MAX_WAIT_SECONDS
    if per_mb <= 0:
        per_mb = base
    if base <= 0:
        base = 60
    estimado = max(base, int(math.ceil(tamanho_mb * per_mb)))
    return min(estimado, max_wait)


def coletar_resultados_textract(job_id: str) -> List[dict]:
    """
    Coleta todos os blocos de texto de um job Textract paginado.

    Args:
        job_id: ID do job concluído

    Returns:
        List[dict]: Lista de todos os blocos de texto
    """
    logger.info(f"[OCR] Coletando resultados do job: {job_id}")

    all_blocks = []
    next_token = None
    page = 1

    while True:
        try:
            if next_token:
                response = textract_client.get_document_text_detection(
                    JobId=job_id,
                    NextToken=next_token
                )
            else:
                response = textract_client.get_document_text_detection(JobId=job_id)

            blocks = response.get('Blocks', [])
            all_blocks.extend(blocks)

            logger.debug(f"[OCR] Página {page}: {len(blocks)} blocos coletados")

            next_token = response.get('NextToken')
            if not next_token:
                break

            page += 1

        except ClientError as e:
            logger.error(f"[OCR] Erro ao coletar resultados: {e}")
            raise

    logger.info(f"[OCR] Total de blocos coletados: {len(all_blocks)}")
    return all_blocks


def aguardar_job_textract_com_backoff(job_id: str, max_wait_seconds: int) -> str:
    """
    Usa o waiter do boto3 com backoff apropriado para Textract.
    """
    if textract_client is None:
        raise RuntimeError("Cliente Textract não foi inicializado")
    waiter = textract_client.get_waiter("document_text_detection_complete")
    delay = 5
    max_attempts = max(1, int(max_wait_seconds / delay))
    waiter.wait(
        JobId=job_id,
        WaiterConfig={"Delay": delay, "MaxAttempts": max_attempts}
    )
    return "SUCCEEDED"


_TEXTRACT_RETRYABLE_ERROR_CODES = {
    "ProvisionedThroughputExceededException",
    "ThrottlingException",
    "Throttling",
    "TooManyRequestsException",
    "RequestTimeout",
    "InternalServerError",
}


def _is_retryable_textract_error(error: Exception) -> bool:
    if isinstance(error, (EndpointConnectionError, BotoCoreError, TimeoutError)):
        return True
    if isinstance(error, ClientError):
        error_code = error.response.get("Error", {}).get("Code", "")
        return error_code in _TEXTRACT_RETRYABLE_ERROR_CODES
    return False


# Teto de chamadas síncronas ao Textract em voo no processo inteiro, somando
# todos os documentos (WORKERS=1, então um processo só). Não temos acesso à
# cota da conta na AWS: o teto foi escolhido pelo que a produção já sustentou
# sem nenhum erro de limite — 2 chamadas/s por 10 s, 4 num mesmo segundo
# (Loki, 17/11 a 15/12/2026). Com ~1,5 s por página, 3 em voo dão ~2/s.
_TEXTRACT_EM_VOO = threading.BoundedSemaphore(max(1, settings.TEXTRACT_SYNC_PAGE_CONCURRENCY))


def _detect_document_text_with_retry(document_bytes: bytes, context: str) -> dict:
    if textract_client is None:
        raise RuntimeError("Cliente Textract não foi inicializado")

    max_retries = max(0, settings.TEXTRACT_SYNC_PAGE_RETRY_MAX)
    base_delay = max(0.0, settings.TEXTRACT_SYNC_RETRY_BASE_DELAY_SECONDS)
    attempts = max_retries + 1
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        try:
            if attempt > 1:
                logger.info("[OCR] Retry Textract síncrono %s/%s (%s)", attempt, attempts, context)
            with _TEXTRACT_EM_VOO:
                return textract_client.detect_document_text(
                    Document={"Bytes": document_bytes}
                )
        except ClientError as error:
            last_error = error
            error_info = error.response.get("Error", {})
            error_code = error_info.get("Code", "Unknown")
            error_message = error_info.get("Message", str(error))
            logger.warning(
                "[OCR] Textract síncrono falhou (%s) tentativa %s/%s code=%s message=%s",
                context,
                attempt,
                attempts,
                error_code,
                error_message,
            )
            if attempt >= attempts or not _is_retryable_textract_error(error):
                raise
        except (EndpointConnectionError, BotoCoreError, TimeoutError) as error:
            last_error = error
            logger.warning(
                "[OCR] Textract síncrono falhou (%s) tentativa %s/%s type=%s message=%s",
                context,
                attempt,
                attempts,
                type(error).__name__,
                error,
            )
            if attempt >= attempts:
                raise

        sleep_seconds = base_delay * (2 ** (attempt - 1))
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    if last_error:
        raise last_error
    raise RuntimeError(f"Textract síncrono falhou sem erro explícito ({context})")


def processar_arquivo_textract_sincrono(file_path: str, layout: Optional[list] = None) -> str:
    """
    Processa documento via AWS Textract usando API síncrona (DetectDocumentText).
    Muito mais rápido (15-30s) mas limitado a arquivos de até 5MB.

    Args:
        file_path: Caminho absoluto do arquivo no disco
        layout: Quando passada, recebe as linhas com a posição na página
            (`layout_ocr.linhas_textract`).

    Returns:
        str: Conteúdo em formato markdown

    Raises:
        ClientError: Erro na chamada da API Textract
        Exception: Outros erros inesperados
    """
    logger.info(f"[OCR] Processando com AWS Textract (Síncrono): {mask_filename(file_path)}")

    try:
        # Reparar PDF para melhorar compatibilidade com Textract
        pdf_reparado = reparar_pdf_para_textract(file_path)
        arquivo_temporario_reparo = pdf_reparado != file_path

        # Otimizar PDF para reduzir tamanho (se necessario)
        pdf_otimizado = otimizar_pdf_para_textract(pdf_reparado)
        arquivo_temporario_otimizado = pdf_otimizado != pdf_reparado

        # Ler o arquivo em bytes
        with open(pdf_otimizado, 'rb') as document:
            document_bytes = document.read()

        file_size = len(document_bytes)
        tamanho_mb = file_size / (1024 * 1024)
        logger.info(f"[OCR] Tamanho do arquivo: {tamanho_mb:.2f} MB")

        # Validar tamanho (limite de 5MB para API síncrona)
        if file_size > 5 * 1024 * 1024:
            raise ValueError(
                f"Arquivo muito grande para API síncrona ({tamanho_mb:.2f} MB). Use API assíncrona."
            )

        # Chamar API síncrona do Textract
        logger.info(f"[OCR] Chamando detect_document_text (síncrono)...")
        response = _detect_document_text_with_retry(
            document_bytes,
            context=f"arquivo={os.path.basename(file_path)} size={tamanho_mb:.2f}MB",
        )

        logger.info(f"[OCR] Resposta recebida. Total de blocos: {len(response.get('Blocks', []))}")

        # Converter para markdown. A API síncrona só aceita documento de uma
        # página (imagem), então ele é a página 1.
        markdown = textract_to_markdown(response, pagina=1)
        if layout is not None:
            layout.extend(layout_ocr.linhas_textract(response, pagina=1))
        logger.info(f"[OCR] Conversão concluída. Markdown gerado: {len(markdown)} caracteres")

        return markdown

    except ClientError as e:
        error_code = e.response['Error']['Code']
        error_message = e.response['Error']['Message']
        logger.error(f"[OCR] Erro AWS [{error_code}]: {error_message}")
        raise
    except FileNotFoundError as e:
        logger.error(f"[OCR] Arquivo não encontrado: {mask_filename(file_path)}")
        raise
    except Exception as e:
        logger.error(f"[OCR] Erro inesperado ao processar com Textract síncrono: {e}")
        raise
    finally:
        if 'arquivo_temporario_otimizado' in locals() and arquivo_temporario_otimizado:
            if os.path.exists(pdf_otimizado):
                try:
                    os.remove(pdf_otimizado)
                except Exception as e:
                    logger.warning(f"[OCR] Nao foi possivel remover arquivo temporario: {e}")

        if 'arquivo_temporario_reparo' in locals() and arquivo_temporario_reparo:
            if os.path.exists(pdf_reparado):
                try:
                    os.remove(pdf_reparado)
                except Exception as e:
                    logger.warning(f"[OCR] Nao foi possivel remover arquivo temporario: {e}")


def _detectar_paginas_em_paralelo(
    paginas: list[bytes],
    progress_hook: Optional[Callable[[str], None]] = None,
) -> list[dict]:
    """
    Manda as páginas ao Textract síncrono em paralelo e devolve as respostas
    na ordem das páginas.

    O tempo do OCR é quase todo espera de rede (~1,5 s por página): em série,
    um PDF de 25 páginas levava ~50 s. `TEXTRACT_SYNC_PAGE_CONCURRENCY` limita
    as páginas simultâneas do documento e, por `_TEXTRACT_EM_VOO`, também as do
    processo inteiro; `TEXTRACT_SYNC_PAGE_DELAY_SECONDS` vira o intervalo mínimo
    entre dois envios do documento. Erro de limite continua no retry de
    `_detect_document_text_with_retry`; qualquer página que falhe de vez
    derruba o documento, como antes.
    """
    total = len(paginas)
    paralelo = max(1, min(settings.TEXTRACT_SYNC_PAGE_CONCURRENCY, total))
    intervalo = max(0.0, settings.TEXTRACT_SYNC_PAGE_DELAY_SECONDS)
    respostas: list[Optional[dict]] = [None] * total

    def _detectar(idx: int, page_bytes: bytes) -> dict:
        tamanho_mb = len(page_bytes) / (1024 * 1024)
        logger.info(f"[OCR] Textract síncrono página {idx}/{total} ({tamanho_mb:.2f} MB)")
        return _detect_document_text_with_retry(
            page_bytes,
            context=f"pagina={idx}/{total} size={tamanho_mb:.2f}MB",
        )

    executor = ThreadPoolExecutor(max_workers=paralelo, thread_name_prefix="textract-pagina")
    try:
        futuros = {}
        for idx, page_bytes in enumerate(paginas, start=1):
            if idx > 1 and intervalo > 0:
                time.sleep(intervalo)
            # copy_context leva request_id/user_email e o trace para os logs
            # da thread do pool.
            futuro = executor.submit(contextvars.copy_context().run, _detectar, idx, page_bytes)
            futuros[futuro] = idx

        prontas = 0
        for futuro in as_completed(futuros):
            respostas[futuros[futuro] - 1] = futuro.result()
            prontas += 1
            if progress_hook:
                progress_hook(f"Processando documento com OCR... Página {prontas}/{total}")
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    return respostas  # type: ignore[return-value]


def processar_pdf_textract_sincrono_por_pagina(
    file_path: str,
    progress_hook: Optional[Callable[[str], None]] = None,
    layout: Optional[list] = None,
) -> str:
    """
    Processa PDF página a página usando Textract síncrono.
    Útil para evitar fila do Textract assíncrono.

    `layout`, quando passada, recebe as linhas com a posição na página
    (`layout_ocr.linhas_textract`).
    """
    logger.info(f"[OCR] Processando PDF por pagina com Textract (Síncrono): {mask_filename(file_path)}")

    # Reparar PDF para melhorar compatibilidade com Textract
    pdf_reparado = reparar_pdf_para_textract(file_path)
    arquivo_temporario_reparo = pdf_reparado != file_path

    # Otimizar PDF para reduzir tamanho (se necessario)
    pdf_otimizado = otimizar_pdf_para_textract(pdf_reparado)
    arquivo_temporario_otimizado = pdf_otimizado != pdf_reparado

    markdown_parts: list[str] = []
    try:
        reader = PdfReader(pdf_otimizado)
        total_pages = len(reader.pages)
        if total_pages == 0:
            raise ValueError("PDF sem páginas")

        logger.info(f"[OCR] PDF possui {total_pages} pagina(s)")

        # Uma página por chamada: a API síncrona só aceita PDF de uma página.
        # O recorte fica nesta thread (o PdfReader não é thread-safe); só a
        # espera pelo Textract vai para o pool.
        paginas: list[bytes] = []
        for idx, page in enumerate(reader.pages, start=1):
            writer = PdfWriter()
            writer.add_page(page)
            buffer = io.BytesIO()
            writer.write(buffer)
            page_bytes = buffer.getvalue()
            buffer.close()

            file_size = len(page_bytes)
            if file_size > 5 * 1024 * 1024:
                raise ValueError(
                    f"Pagina {idx} muito grande para Textract síncrono ({file_size / (1024 * 1024):.2f} MB)."
                )
            paginas.append(page_bytes)

        respostas = _detectar_paginas_em_paralelo(paginas, progress_hook)

        # Markdown e layout montados na ordem das páginas, qualquer que tenha
        # sido a ordem de chegada das respostas.
        for idx, response in enumerate(respostas, start=1):
            markdown_parts.append(textract_to_markdown(response, pagina=idx))
            if layout is not None:
                layout.extend(layout_ocr.linhas_textract(response, pagina=idx))

        markdown = "\n\n".join(markdown_parts)
        logger.info(f"[OCR] PDF por página concluído. Markdown: {len(markdown)} caracteres")
        return markdown
    except Exception:
        raise
    finally:
        if 'arquivo_temporario_otimizado' in locals() and arquivo_temporario_otimizado:
            if os.path.exists(pdf_otimizado):
                try:
                    os.remove(pdf_otimizado)
                except Exception as e:
                    logger.warning(f"[OCR] Nao foi possivel remover arquivo temporario: {e}")

        if 'arquivo_temporario_reparo' in locals() and arquivo_temporario_reparo:
            if os.path.exists(pdf_reparado):
                try:
                    os.remove(pdf_reparado)
                except Exception as e:
                    logger.warning(f"[OCR] Nao foi possivel remover arquivo temporario: {e}")


def processar_arquivo_textract(
    file_path: str,
    progress_hook: Optional[Callable[[str], None]] = None,
    layout: Optional[list] = None,
) -> str:
    """
    Processa documento via AWS Textract usando API assíncrona (StartDocumentTextDetection).
    Fluxo: Repara PDF → Upload S3 → Start Job → Aguardar → Coletar Resultados → Limpeza S3

    Args:
        file_path: Caminho absoluto do arquivo no disco
        layout: Quando passada, recebe as linhas com a posição na página
            (`layout_ocr.linhas_textract`).

    Returns:
        str: Conteúdo em formato markdown

    Raises:
        ClientError: Erro na chamada da API Textract ou S3
        Exception: Outros erros inesperados
    """
    logger.info(f"[OCR] Processando com AWS Textract (Assíncrono) via S3: {mask_filename(file_path)}")
    start_total = time.perf_counter()

    # Reparar PDF para garantir compatibilidade com Textract
    pdf_reparado = reparar_pdf_para_textract(file_path)
    arquivo_temporario_reparo = pdf_reparado != file_path

    # Otimizar PDF para reduzir tamanho (se necessario)
    pdf_otimizado = otimizar_pdf_para_textract(pdf_reparado)
    arquivo_temporario_otimizado = pdf_otimizado != pdf_reparado

    # Gerar nome único para o arquivo no S3
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    unique_id = str(uuid.uuid4())[:8]
    original_filename = os.path.basename(file_path)
    s3_key = f"textract-temp/{timestamp}_{unique_id}_{original_filename}"

    bucket_name = settings.AWS_S3_BUCKET

    try:
        # 1. Upload do PDF reparado para S3
        t_upload = time.perf_counter()
        logger.info(f"[OCR] Fazendo upload para S3: s3://{bucket_name}/{s3_key}")

        with open(pdf_otimizado, 'rb') as file_data:
            s3_client.upload_fileobj(file_data, bucket_name, s3_key)

        # Verificar tamanho do arquivo
        file_size = os.path.getsize(pdf_otimizado)
        tamanho_mb = file_size / (1024 * 1024)
        logger.info(f"[OCR] Upload concluído. Tamanho: {tamanho_mb:.2f} MB (em {time.perf_counter() - t_upload:.2f}s)")

        # 2. Iniciar processamento assíncrono com Textract (com retry em timeout)
        max_wait_seconds = calcular_timeout_textract(tamanho_mb)
        if settings.TEXTRACT_FALLBACK_TO_LOCAL:
            max_wait_seconds = min(max_wait_seconds, settings.TEXTRACT_FALLBACK_AFTER_SECONDS)
        logger.info(f"[OCR] Timeout maximo do Textract: {max_wait_seconds}s")

        max_retries = settings.TEXTRACT_RETRY_MAX if settings.TEXTRACT_RETRY_ON_TIMEOUT else 0
        attempt = 0
        last_status = {"value": "IN_PROGRESS"}

        while True:
            attempt += 1
            t_start = time.perf_counter()
            logger.info(
                f"[OCR] Iniciando job Textract assíncrono (StartDocumentTextDetection)... tentativa {attempt}"
            )

            response = textract_client.start_document_text_detection(
                DocumentLocation={
                    "S3Object": {
                        "Bucket": bucket_name,
                        "Name": s3_key,
                    }
                }
            )

            job_id = response["JobId"]
            logger.info(
                f"[OCR] Job iniciado com sucesso. JobId: {job_id} (em {time.perf_counter() - t_start:.2f}s)"
            )

            # 3. Aguardar conclusão do job
            t_wait = time.perf_counter()
            last_status["value"] = "IN_PROGRESS"
            job_ids = [job_id]

            if settings.TEXTRACT_SHADOW_JOB_ENABLED:
                shadow_delay = max(settings.TEXTRACT_SHADOW_JOB_DELAY_SECONDS, 0)
                if shadow_delay > 0:
                    logger.info(f"[OCR] Agendando shadow job em {shadow_delay}s")
                    if progress_hook:
                        progress_hook("OCR em andamento (shadow job agendado)...")
                    time.sleep(shadow_delay)
                logger.info("[OCR] Iniciando shadow job Textract")
                shadow_response = textract_client.start_document_text_detection(
                    DocumentLocation={
                        "S3Object": {
                            "Bucket": bucket_name,
                            "Name": s3_key,
                        }
                    }
                )
                shadow_job_id = shadow_response["JobId"]
                job_ids.append(shadow_job_id)
                logger.info(f"[OCR] Shadow job iniciado. JobId: {shadow_job_id}")

            try:
                winner_job_id = aguardar_job_textract_shadow(
                    job_ids,
                    max_wait_seconds=max_wait_seconds,
                    progress_hook=progress_hook,
                )
                job_id = winner_job_id
                logger.info(f"[OCR] Shadow jobs concluídos. Vencedor: {job_id}")
                last_status["value"] = "SUCCEEDED"
            except TimeoutError:
                if attempt <= max_retries:
                    logger.warning(
                        f"[OCR] Timeout Textract na tentativa {attempt}/{max_retries + 1}. Reenviando job."
                    )
                    continue
                extra_wait = settings.TEXTRACT_EXTRA_WAIT_SECONDS
                remaining = max(settings.TEXTRACT_MAX_WAIT_SECONDS - max_wait_seconds, 0)
                extra_wait = min(extra_wait, remaining)
                if extra_wait > 0:
                    logger.warning(
                        f"[OCR] Timeout atingido, estendendo espera por mais {extra_wait}s"
                    )
                    winner_job_id = aguardar_job_textract_shadow(
                        job_ids,
                        max_wait_seconds=extra_wait,
                        progress_hook=progress_hook,
                    )
                    job_id = winner_job_id
                    logger.info(f"[OCR] Shadow jobs concluídos. Vencedor: {job_id}")
                    last_status["value"] = "SUCCEEDED"
                else:
                    raise

            if last_status["value"] in ["IN_PROGRESS", "PENDING"]:
                logger.info("[OCR] Status ainda pendente, usando waiter do boto3")
                aguardar_job_textract_com_backoff(job_id, settings.TEXTRACT_MAX_WAIT_SECONDS)
            logger.info(
                f"[OCR] Job Textract finalizado em {time.perf_counter() - t_wait:.2f}s (status={last_status['value']})"
            )
            break

        # 4. Coletar resultados paginados
        t_collect = time.perf_counter()
        all_blocks = coletar_resultados_textract(job_id)
        logger.info(f"[OCR] Resultados coletados em {time.perf_counter() - t_collect:.2f}s")

        # 5. Converter blocos em markdown
        t_conv = time.perf_counter()
        logger.info(f"[OCR] Convertendo {len(all_blocks)} blocos em markdown...")
        markdown = textract_to_markdown({'Blocks': all_blocks})
        if layout is not None:
            layout.extend(layout_ocr.linhas_textract({'Blocks': all_blocks}))

        logger.info(f"[OCR] Conversão concluída em {time.perf_counter() - t_conv:.2f}s. Markdown gerado: {len(markdown)} caracteres")
        return markdown

    except ClientError as e:
        error_code = e.response['Error']['Code']
        error_message = e.response['Error']['Message']
        logger.error(f"[OCR] Erro AWS [{error_code}]: {error_message}")
        raise
    except TimeoutError as e:
        logger.error(f"[OCR] Timeout ao aguardar job Textract: {e}")
        raise
    except FileNotFoundError as e:
        logger.error(f"[OCR] Arquivo não encontrado: {mask_filename(file_path)}")
        raise
    except Exception as e:
        logger.error(f"[OCR] Erro inesperado ao processar com Textract: {e}")
        raise
    finally:
        # 6. Limpeza: remover arquivo do S3
        try:
            logger.info(f"[OCR] Removendo arquivo do S3: {s3_key}")
            s3_client.delete_object(Bucket=bucket_name, Key=s3_key)
            logger.info(f"[OCR] Arquivo removido do S3 com sucesso")
        except Exception as e:
            logger.warning(f"[OCR] Erro ao remover arquivo do S3: {e}")

        # 7. Limpeza: remover arquivo temporário reparado
        if arquivo_temporario_otimizado and os.path.exists(pdf_otimizado):
            try:
                os.remove(pdf_otimizado)
                logger.debug(f"[OCR] Arquivo temporario otimizado removido: {pdf_otimizado}")
            except Exception as e:
                logger.warning(f"[OCR] Nao foi possivel remover arquivo temporario: {e}")

        if arquivo_temporario_reparo and os.path.exists(pdf_reparado):
            try:
                os.remove(pdf_reparado)
                logger.debug(f"[OCR] Arquivo temporário reparado removido: {pdf_reparado}")
            except Exception as e:
                logger.warning(f"[OCR] Não foi possível remover arquivo temporário: {e}")
        logger.info(f"[OCR] Fluxo Textract assíncrono completo em {time.perf_counter() - start_total:.2f}s")


def extrair_exames_ia(
    markdown: str,
    valores_cadastrais: Optional[List[Optional[str]]] = None,
) -> Dict[str, Any]:
    """Extrai apenas exames do markdown usando LLM, sem enviar dados cadastrais.

    O que a chamada devolve é só a lista de exames, então nada do cabeçalho
    cadastral precisa sair do ambiente. `valores_cadastrais` recebe o que o
    pipeline local já extraiu (nome, CPF, CNPJ, passaporte) para que essas
    ocorrências sejam apagadas até onde não há rótulo de campo — cabeçalho e
    rodapé repetidos em cada página, por exemplo.

    A redação fica *dentro* da função, e não no chamador, para que uma chamada
    nova escrita no futuro herde a proteção sem depender de lembrete.
    """
    # Os comentários do OCR (marcador de página e confiança de leitura) não são
    # texto do documento: saem aqui para o prompt receber o que sempre recebeu.
    # A extração foi medida sem eles, e os números do comentário de leitura não
    # têm por que passar pela redação e pela conferência de PII.
    texto = _RE_COMENTARIO_OCR.sub("", markdown) if markdown else markdown
    texto = pii_redaction.redigir_para_llm(
        texto,
        valores_conhecidos=valores_cadastrais or (),
        # A data de realização fica: sem ela o modelo perde a âncora
        # "NOME DO EXAME - DATA" e descarta a linha do exame junto.
        preservar_datas=True,
    )

    # Conferência antes de enviar. A redação é heurística; esta checagem é o que
    # dá garantia por chamada, inclusive em layout nunca visto. Falha fechada: o
    # `except` abaixo devolve "sem exames", e o filtro determinístico do
    # workflow recupera os exames do markdown cru, que nunca sai do ambiente.
    try:
        pii_redaction.verificar_payload(texto, valores_cadastrais or ())
    except pii_redaction.VazamentoDeDadoCadastral as e:
        logger.error("[OCR] Envio à OpenAI bloqueado: %s", e)
        metrics.PII_EGRESSO_BLOQUEADO.add(1)
        return {"exames": [], "erro": f"Envio bloqueado pela conferência de PII: {e}"}

    user_prompt = f"""Texto:
{texto}"""
    try:
        response = client.chat.completions.create(
            model=MODELO_GPT,
            messages=[
                {"role": "system", "content": PROMPT_EXTRAIR_EXAMES},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0,
            response_format={"type": "json_object"}
        )
        data = json.loads(response.choices[0].message.content)
        if "exames" not in data:
            return {"exames": [], "erro": "Resposta da IA não contém a chave 'exames'."}
        data["exames"] = filtrar_exames(data.get("exames", []))
        return data
    except json.JSONDecodeError:
        return {"exames": [], "erro": "Falha ao decodificar o JSON da resposta da IA."}
    except Exception as e:
        return {"exames": [], "erro": f"Ocorreu um erro inesperado: {e}"}

def _digits_only(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def _is_valid_cpf(value: str | None) -> bool:
    digits = _digits_only(value)
    if len(digits) != 11 or len(set(digits)) == 1:
        return False

    numbers = [int(digit) for digit in digits]
    for index in (9, 10):
        checksum = sum(numbers[pos] * (index + 1 - pos) for pos in range(index))
        expected = (checksum * 10) % 11
        if expected == 10:
            expected = 0
        if numbers[index] != expected:
            return False
    return True


def _is_valid_cnpj(value: str | None) -> bool:
    digits = _digits_only(value)
    if len(digits) != 14 or len(set(digits)) == 1:
        return False

    def _check_digit(numbers: list[int], weights: list[int]) -> int:
        total = sum(number * weight for number, weight in zip(numbers, weights))
        remainder = total % 11
        return 0 if remainder < 2 else 11 - remainder

    numbers = [int(digit) for digit in digits]
    first = _check_digit(numbers[:12], [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    second = _check_digit(numbers[:13], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return numbers[12] == first and numbers[13] == second


def _line_mentions_any(line: str, labels: tuple[str, ...]) -> bool:
    upper = line.upper()
    return any(label in upper for label in labels)


# Termo do rótulo de passaporte nas duas línguas usadas nos documentos da BR MED.
_PASSPORT_WORD = r"PASSPORT|PASSAPORTE"


def extrair_cpf_regex(markdown: str) -> str:
    if not markdown:
        return None

    # 1) Padrão UF/CPF (ex: CE/12345678900) com tolerância a espaços/pontuação
    # (captura restrita à mesma linha: \s cruzaria quebras de linha do
    # markdown e vazaria para o conteúdo seguinte, corrompendo o valor)
    uf_cpf_match = re.search(r"\b[A-Z]{2}[ \t]*/[ \t]*([0-9.\- ]{11,20})\b", markdown)
    if uf_cpf_match:
        digits = _digits_only(uf_cpf_match.group(1))
        if _is_valid_cpf(digits):
            return digits

    # 2) Rótulo bilíngue "CPF / Passport" (voucher e ASO da BR MED). O campo é
    # único e o valor impresso é o CPF do paciente; sem este passo o rótulo não
    # cabe na tolerância de 10 caracteres do passo 3 e a captura só sobrevive
    # por acidente (linha isolada), quebrando quando o OCR junta colunas.
    cpf_passport_label_match = re.search(
        rf"CPF[ \t]*/[ \t]*(?:{_PASSPORT_WORD})[^0-9]{{0,6}}([0-9.\- ]{{11,20}})",
        markdown,
        flags=re.IGNORECASE,
    )
    if cpf_passport_label_match:
        digits = _digits_only(cpf_passport_label_match.group(1))
        if _is_valid_cpf(digits):
            return digits

    # 3) Linhas contendo "CPF" com tolerância a separadores variados
    # (captura restrita à mesma linha: \s cruzaria quebras de linha do
    # markdown e vazaria para o conteúdo seguinte, corrompendo o valor)
    cpf_label_match = re.search(r"CPF[^0-9]{0,10}([0-9.\- ]{11,20})", markdown, flags=re.IGNORECASE)
    if cpf_label_match:
        digits = _digits_only(cpf_label_match.group(1))
        if _is_valid_cpf(digits):
            return digits

    # 4) Fallback por linha: pega 11 dígitos em linhas que citam CPF
    for line in markdown.splitlines():
        if "CPF" not in line.upper():
            continue
        digits = _digits_only(line)
        if _is_valid_cpf(digits):
            return digits

    # 5) Padrão genérico, mas nunca em linhas de passaporte/CNPJ.
    for line in markdown.splitlines():
        if _line_mentions_any(line, ("PASSAPORTE", "PASSPORT", "CNPJ")):
            continue
        generic_cpf_match = re.search(r"\b\d{3}[\.\s-]{0,5}\d{3}[\.\s-]{0,5}\d{3}[\.\s-]{0,5}\d{2}\b", line)
        if generic_cpf_match:
            digits = _digits_only(generic_cpf_match.group(0))
            if _is_valid_cpf(digits):
                return digits

    return None


# Cabeçalho da página de voucher da BR MED. O Textract transforma texto curto em
# maiúsculas em header markdown ("## VOUCHER"), daí a tolerância a "#" e ênfase.
_VOUCHER_ANCHOR_RE = re.compile(r"^[#>*\s]*VOUCHER\b", flags=re.IGNORECASE)
# O CNPJ do voucher fica entre o cabeçalho e a seção "1. Identificação".
_VOUCHER_CNPJ_MAX_LINES = 25
_VOUCHER_CNPJ_STOP_RE = re.compile(r"IDENTIFICA[ÇC][ÃA]O|IDENTIFICATION", flags=re.IGNORECASE)
_CNPJ_LABEL_RE = re.compile(r"CNPJ[^0-9]{0,10}([0-9.,\-/ ]{14,24})", flags=re.IGNORECASE)

# Título do ASO: "Atestado de Saúde Ocupacional" / "Medical Health Certificate"
# (BR MED) ou "ASO Atestado de Saúde Ocupacional" (formulário da VIX). Só vale
# como título a linha curta: o recibo do ASO repete o nome no meio da frase
# ("Recebi a Segunda via deste ASO (Atestado de Saúde Ocupacional)") e a
# janela aberta ali cairia no CNPJ do laudo da página seguinte.
_ASO_ANCHOR_RE = re.compile(
    r"^[#>*\s]*(?:ASO\b[\s\-–:]*)?"
    r"(?:ATESTADO\s+DE\s+SA[ÚU]DE\s+OCUPACIONAL|MEDICAL\s+HEALTH\s+CERTIFICATE)\b",
    flags=re.IGNORECASE,
)
_ASO_ANCHOR_MAX_CHARS = 70
# No ASO o CNPJ da empresa fica entre o título e a seção "1. Identificação":
# medido nos 13 mil ASOs do texto gravado até 30/10/2026, a 7–12 linhas do título.
_ASO_CNPJ_MAX_LINES = 15
# Formulário da VIX: o rótulo vem sozinho e o valor na linha de baixo
# ("## CNPJ :" / "09.452.900/0028-64").
_CNPJ_SO_ROTULO_RE = re.compile(r"^[#>*\s]*CNPJ\s*[:.]?\s*$", flags=re.IGNORECASE)
_CNPJ_VALOR_LINHA_RE = re.compile(
    r"^[#>*\s]*(\d{2}[.\s]?\d{3}[.\s]?\d{3}\s*/\s*\d{4}\s*-?\s*\d{2})\b"
)


def _extrair_cnpj_do_aso(markdown: str) -> Optional[str]:
    """CNPJ da empresa impresso no cabeçalho do ASO.

    É sempre este o CNPJ da consulta: o ASO é emitido para a empresa do pedido no
    BR NET. Os outros documentos do kit imprimem o CNPJ de quem os emitiu — o
    audiograma da clínica parceira, o laudo do laboratório — e, quando o PDF é
    juntado com eles antes do ASO, o CNPJ da clínica ganhava por ordem de
    aparição e a consulta voltava "Paciente não encontrado". Medido no texto
    gravado até 30/10/2026: 232 documentos com essa falha tinham o CNPJ do ASO
    diferente do consultado, e nenhum documento que achou o pedido mudaria.
    """
    linhas = markdown.splitlines()
    for idx, linha in enumerate(linhas):
        if len(linha.strip()) > _ASO_ANCHOR_MAX_CHARS or not _ASO_ANCHOR_RE.match(linha):
            continue
        fim = min(idx + 1 + _ASO_CNPJ_MAX_LINES, len(linhas))
        for pos in range(idx + 1, fim):
            linha_janela = linhas[pos]
            if _VOUCHER_CNPJ_STOP_RE.search(linha_janela):
                break
            match = _CNPJ_LABEL_RE.search(linha_janela)
            if match and _is_valid_cnpj(match.group(1)):
                return _digits_only(match.group(1))
            if _CNPJ_SO_ROTULO_RE.match(linha_janela) and pos + 1 < len(linhas):
                valor = _CNPJ_VALOR_LINHA_RE.match(linhas[pos + 1])
                if valor and _is_valid_cnpj(valor.group(1)):
                    return _digits_only(valor.group(1))
    return None


def _extrair_cnpj_do_voucher(markdown: str) -> Optional[str]:
    """CNPJ impresso na página de voucher da BR MED.

    O voucher é o documento que origina o agendamento no BR NET, então o CNPJ
    dele é o cadastro que a API externa reconhece. Laudos de terceiros anexados
    ao mesmo PDF (laboratório, clínica parceira) imprimem outro CNPJ — o do
    contratante ou o da própria clínica — e costumam vir antes no markdown, de
    modo que o CNPJ errado ganhava por ordem de aparição e a consulta falhava
    com "Paciente não encontrado".
    """
    linhas = markdown.splitlines()
    for idx, linha in enumerate(linhas):
        if not _VOUCHER_ANCHOR_RE.match(linha):
            continue
        for linha_janela in linhas[idx:idx + _VOUCHER_CNPJ_MAX_LINES]:
            if _VOUCHER_CNPJ_STOP_RE.search(linha_janela):
                break
            match = _CNPJ_LABEL_RE.search(linha_janela)
            if match:
                digits = _digits_only(match.group(1))
                if _is_valid_cnpj(digits):
                    return digits
    return None


def _log_cnpj_extraido(cnpj: str, fonte: str) -> str:
    """Registra de onde saiu o CNPJ, para validar a prioridade do ASO.

    fonte=aso: cabeçalho do ASO (a empresa do pedido). fonte=voucher: cabeçalho
    da página de voucher da BR MED, quando não há ASO legível.
    fonte=documento_*: fallback por ordem de aparição, que pode trazer o CNPJ de
    um laudo de terceiro anexado ao mesmo PDF.
    """
    logger.info("[OCR] CNPJ extraído via regex: %s fonte=%s", mask_identifier(cnpj), fonte)
    return cnpj


def extrair_cnpj_regex(markdown: str) -> str:
    if not markdown:
        return None

    # O CNPJ da consulta é sempre o do ASO; voucher e ordem de aparição só
    # entram quando o cabeçalho do ASO não foi lido.
    cnpj_aso = _extrair_cnpj_do_aso(markdown)
    if cnpj_aso:
        return _log_cnpj_extraido(cnpj_aso, "aso")

    cnpj_voucher = _extrair_cnpj_do_voucher(markdown)
    if cnpj_voucher:
        return _log_cnpj_extraido(cnpj_voucher, "voucher")

    # Captura restrita à mesma linha: \s cruzaria quebras de linha do markdown
    # e vazaria para o conteúdo seguinte, corrompendo o valor (dígito
    # verificador passa a falhar e o rótulo correto acaba descartado, caindo
    # no fallback genérico que pode pegar o CNPJ de outra empresa citada
    # antes no documento).
    cnpj_label_match = re.search(r"CNPJ[^0-9]{0,10}([0-9.,\-/ ]{14,24})", markdown, flags=re.IGNORECASE)
    if cnpj_label_match:
        digits = _digits_only(cnpj_label_match.group(1))
        if _is_valid_cnpj(digits):
            return _log_cnpj_extraido(digits, "documento_rotulo")

    for line in markdown.splitlines():
        if _line_mentions_any(line, ("PASSAPORTE", "PASSPORT", "CPF")):
            continue
        generic_cnpj_match = re.search(r"\b\d{2}[.,\s-]?\d{3}[.,\s-]?\d{3}[/\s-]?\d{4}[-\s]?\d{2}\b", line)
        if generic_cnpj_match:
            digits = _digits_only(generic_cnpj_match.group(0))
            if _is_valid_cnpj(digits):
                return _log_cnpj_extraido(digits, "documento_generico")

    return None


def extrair_passaporte_regex(markdown: str) -> str:
    if not markdown:
        return None

    for match in re.finditer(
        rf"(?P<rotulo_cpf>CPF[ \t]*/[ \t]*)?"
        rf"(?:PASSAPORTE\s*/\s*PASSPORT|PASSPORT\s*/\s*PASSAPORTE|PASSAPORTE|PASSPORT)"
        rf"\s*[:\-]?\s*(?P<valor>[A-Z0-9]{{5,20}})",
        markdown,
        flags=re.IGNORECASE,
    ):
        valor = match.group("valor").upper()
        # O voucher/ASO da BR MED imprime um campo único "CPF / Passport", então
        # o valor pode ser CPF ou passaporte. Quando é um CPF válido, tratá-lo
        # como passaporte faz a consulta externa sair por ?passport= e o paciente
        # nunca é encontrado (o desempate abaixo descartava o CPF correto).
        if match.group("rotulo_cpf") and _is_valid_cpf(valor):
            continue
        return valor

    return None


def _same_identifier_value(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    left_clean = re.sub(r"[^A-Z0-9]", "", str(left).upper())
    right_clean = re.sub(r"[^A-Z0-9]", "", str(right).upper())
    return bool(left_clean and right_clean and left_clean == right_clean)


_OCR_SEMAPHORES_BY_LOOP: "WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = WeakKeyDictionary()
_OCR_SEMAPHORES_LOCK = threading.Lock()


def _get_ocr_semaphore() -> asyncio.Semaphore | None:
    concurrency = int(getattr(settings, "OCR_CONCURRENCY", 0) or 0)
    if concurrency <= 0:
        return None

    loop = asyncio.get_running_loop()
    with _OCR_SEMAPHORES_LOCK:
        semaphore = _OCR_SEMAPHORES_BY_LOOP.get(loop)
        if semaphore is None:
            semaphore = asyncio.Semaphore(concurrency)
            _OCR_SEMAPHORES_BY_LOOP[loop] = semaphore
        return semaphore


async def _ocr_pipeline_impl(
    file,
    salvar_markdown=True,
    progress_hook: Optional[Callable[[str], None]] = None,
    reordenar_paginas: bool = False,
) -> Dict[str, Any]:
    """
    Pipeline completo: processa arquivo, extrai info, aplica fallbacks, salva markdown.

    Suporta dois motores de OCR via feature toggle (USE_TEXTRACT):
    - Textract (AWS): quando USE_TEXTRACT=true
    - Docling (local): quando USE_TEXTRACT=false (padrão)
    """
    logger.info(f"[OCR] Iniciando pipeline OCR para arquivo: {mask_filename(file.filename)}")
    start_total = time.perf_counter()

    # Determinar qual motor usar
    usar_textract = settings.USE_TEXTRACT and textract_client is not None
    motor_ocr = "AWS Textract" if usar_textract else "Docling (local)"
    motor_metrica = "textract" if usar_textract else "docling"
    logger.info(f"[OCR] Motor selecionado: {motor_ocr}")

    # Corrige o manuseio de UploadFile do FastAPI
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(file.filename)[-1]) as temp:
        content = await file.read()  # Lê o conteúdo do UploadFile de forma assíncrona
        temp.write(content)    # Escreve o conteúdo no arquivo temporário
        temp_path = temp.name

    logger.info(f"[OCR] Iniciando conversão com {motor_ocr} para: {mask_filename(file.filename)}")

    # Posição de cada linha na página, para a checagem levar ao exame no PDF.
    # Cada fallback recomeça do zero: a tentativa que falhou pode ter deixado
    # páginas pela metade, e o layout precisa casar 1:1 com o markdown final.
    layout: list = []

    try:
        # Feature Toggle: escolher motor de OCR
        if usar_textract:
            file_size = os.path.getsize(temp_path)
            try:
                if file.filename.lower().endswith(".pdf"):
                    markdown = await asyncio.to_thread(
                        processar_pdf_textract_sincrono_por_pagina,
                        temp_path,
                        progress_hook,
                        layout,
                    )
                elif file_size <= 5 * 1024 * 1024:
                    markdown = await asyncio.to_thread(
                        processar_arquivo_textract_sincrono,
                        temp_path,
                        layout,
                    )
                else:
                    markdown = await asyncio.to_thread(
                        processar_arquivo_textract,
                        temp_path,
                        progress_hook,
                        layout,
                    )
            except ClientError as e:
                layout.clear()
                error_code = e.response.get('Error', {}).get('Code')
                if error_code == 'UnsupportedDocumentException':
                    logger.warning(
                        "[OCR] Documento nao suportado no modo sincrono, usando assincrono"
                    )
                    markdown = await asyncio.to_thread(
                        processar_arquivo_textract,
                        temp_path,
                        progress_hook,
                        layout,
                    )
                else:
                    raise
            except ValueError as e:
                layout.clear()
                logger.warning(f"[OCR] {e} Fallback para modo assincrono.")
                markdown = await asyncio.to_thread(
                    processar_arquivo_textract,
                    temp_path,
                    progress_hook,
                    layout,
                )
            except TimeoutError as e:
                layout.clear()
                metrics.TEXTRACT_TIMEOUT.add(1)
                if settings.TEXTRACT_FALLBACK_TO_LOCAL:
                    logger.warning(f"[OCR] {e}. Fallback para OCR local (Docling).")
                    if progress_hook:
                        progress_hook("Fila Textract, usando OCR local.")
                    metrics.OCR_FALLBACK_DOCLING.add(1)
                    motor_metrica = "docling_fallback"
                    markdown = await asyncio.to_thread(
                        processar_arquivo_docling,
                        temp_path
                    )
                else:
                    raise
            except (EndpointConnectionError, BotoCoreError) as e:
                layout.clear()
                if settings.TEXTRACT_FALLBACK_TO_LOCAL:
                    logger.warning(f"[OCR] Falha de conexão Textract: {e}. Fallback para OCR local (Docling).")
                    if progress_hook:
                        progress_hook("Falha temporária no Textract, usando OCR local.")
                    metrics.OCR_FALLBACK_DOCLING.add(1)
                    motor_metrica = "docling_fallback"
                    markdown = await asyncio.to_thread(
                        processar_arquivo_docling,
                        temp_path
                    )
                else:
                    raise
        else:
            markdown = await asyncio.to_thread(
                processar_arquivo_docling,
                temp_path
            )

        logger.info(f"[OCR] Conversão concluída. Markdown gerado: {len(markdown)} caracteres")
    finally:
        # Remover arquivo temporário original
        if os.path.exists(temp_path):
            os.remove(temp_path)
        metrics.OCR_DURACAO.record(time.perf_counter() - start_total, {"motor": motor_metrica})
        logger.info(f"[OCR] Pipeline OCR finalizado em {time.perf_counter() - start_total:.2f}s")

    # Reordenação das páginas (envio da clínica, só staging): antes de tudo o que
    # lê o markdown, para a numeração nova valer em todas as etapas seguintes.
    # Falhou, segue na ordem em que chegou.
    reordenacao = None
    if reordenar_paginas:
        try:
            aplicado = reordenacao_paginas.aplicar(markdown, layout, content)
            if aplicado is not None:
                markdown, layout, reordenacao = aplicado
                logger.info(
                    "[OCR] Reordenação de páginas: %s",
                    "ordem alterada" if reordenacao["alterada"] else "ordem mantida",
                )
            else:
                logger.info("[OCR] Reordenação de páginas não aplicada: páginas do OCR não batem com o PDF")
        except Exception as erro_reordenacao:
            logger.warning("[OCR] Reordenação de páginas ignorada: %s", type(erro_reordenacao).__name__)

    # Salvar markdown
    caminho_md = None
    # O texto inteiro do prontuário em arquivo: só para depuração, e nunca com o nome do PDF.
    if salvar_markdown and settings.SALVAR_ARQUIVOS_DE_DEPURACAO:
        os.makedirs("ocr_resultados", exist_ok=True)
        from datetime import datetime
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        resumo = hashlib.sha256((file.filename or "").encode("utf-8")).hexdigest()[:8]
        caminho_md = f"ocr_resultados/ocr_{resumo}_{timestamp}.md"
        with open(caminho_md, "w", encoding="utf-8") as f:
            f.write(markdown)
        logger.info(f"[OCR] Markdown salvo em: {caminho_md}")

    # Extrair CPF localmente
    logger.info("[OCR] Extraindo CPF via regex...")
    # Só extração local: CPF é dado cadastral e não sai do ambiente. Quando o
    # regex não acha, o documento segue sem CPF e cai na checagem humana — que
    # é o desfecho correto, e não um CPF adivinhado por um serviço externo.
    cpf_extraido = extrair_cpf_regex(markdown)
    logger.info(f"[OCR] CPF extraído: {mask_cpf(cpf_extraido) if cpf_extraido else 'Nenhum CPF encontrado'}")

    # Extrair passaporte e CNPJ via regex
    passaporte_extraido = extrair_passaporte_regex(markdown)
    if _same_identifier_value(cpf_extraido, passaporte_extraido):
        # Rede de segurança para rótulos combinados que escapem do extrator:
        # um valor que passa no dígito verificador é CPF, não passaporte.
        if _is_valid_cpf(cpf_extraido):
            logger.info("[OCR] Valor extraído como passaporte é um CPF válido; mantendo como CPF.")
            passaporte_extraido = None
        else:
            logger.info("[OCR] Valor extraído como CPF também aparece como passaporte; usando como passaporte.")
            cpf_extraido = None
    cnpj_extraido = extrair_cnpj_regex(markdown)
    logger.info(f"[OCR] Passaporte extraído: {mask_identifier(passaporte_extraido) if passaporte_extraido else 'Nenhum passaporte encontrado'}")
    logger.info(f"[OCR] CNPJ extraído: {mask_identifier(cnpj_extraido) if cnpj_extraido else 'Nenhum CNPJ encontrado'}")

    patient_name = extract_patient_name_from_markdown(markdown)
    logger.info(
        f"[OCR] Nome do paciente extraído: {mask_name(patient_name) if patient_name else 'Nenhum nome encontrado'}"
    )

    # Extrair exames via IA
    logger.info("[OCR] Iniciando extração de exames via OpenAI GPT...")
    exames_info = await asyncio.to_thread(
        extrair_exames_ia,
        markdown,
        [patient_name, cpf_extraido, cnpj_extraido, passaporte_extraido],
    )
    exames_extraidos = exames_info.get("exames", [])
    logger.info(f"[OCR] Exames extraídos: {len(exames_extraidos)} encontrados - {exames_extraidos}")

    info = {
        "cpf": cpf_extraido,
        "passaporte": passaporte_extraido,
        "passport": passaporte_extraido,  # alias para compatibilidade com integração externa
        "cnpj": cnpj_extraido,
        "patient_name": patient_name,
        "exames": exames_extraidos,
        "markdown_content": markdown,  # Adiciona o markdown para o orquestrador usar
        # Só o Textract dá posição; Docling sai sem layout. Não vai para o
        # payload do documento: quem grava separa (ver `layout_ocr`).
        "layout": layout_ocr.montar(layout),
        "reordenacao_paginas": reordenacao,
    }

    if "erro" in exames_info:
        info["erro"] = exames_info["erro"]

    if caminho_md:
        info["markdown_salvo_em"] = caminho_md

    # Libera memória da GPU após cada processamento (apenas para Docling)
    if not usar_textract and torch is not None and torch.cuda.is_available():
        torch.cuda.empty_cache()
        logger.info(f"[OCR] Memória GPU liberada (Docling)")

    logger.info(f"[OCR] Pipeline OCR concluído para: {mask_filename(file.filename)}")

    return info


async def ocr_pipeline(
    file,
    salvar_markdown=True,
    progress_hook: Optional[Callable[[str], None]] = None,
    reordenar_paginas: bool = False,
) -> Dict[str, Any]:
    """
    Wrapper com limite de concorrência para OCR.
    """
    semaphore = _get_ocr_semaphore()
    argumentos = dict(salvar_markdown=salvar_markdown, progress_hook=progress_hook, reordenar_paginas=reordenar_paginas)
    if semaphore is None:
        return await _ocr_pipeline_impl(file, **argumentos)
    async with semaphore:
        return await _ocr_pipeline_impl(file, **argumentos)

def extrair_todos_cpfs_regex(markdown: str, exclude_cpf: Optional[str] = None) -> List[str]:
    """Todos os CPFs válidos do texto, na ordem em que aparecem.

    Substitui a antiga extração por LLM, que mandava o documento inteiro para
    fora. CPF tem dígito verificador: a checagem local é mais confiável que o
    modelo — e determinística, enquanto o LLM variava entre execuções sobre o
    mesmo texto. Linhas de CNPJ e passaporte são puladas para não capturar
    número de outro tipo que por acaso passe no cálculo.
    """
    if not markdown:
        return []

    excluir = _digits_only(exclude_cpf)
    encontrados: List[str] = []
    vistos = set()

    for linha in markdown.splitlines():
        if _line_mentions_any(linha, ("PASSAPORTE", "PASSPORT", "CNPJ")):
            continue
        for match in re.finditer(
            r"\b\d{3}[\.\s-]{0,5}\d{3}[\.\s-]{0,5}\d{3}[\.\s-]{0,5}\d{2}\b", linha
        ):
            digitos = _digits_only(match.group(0))
            if not _is_valid_cpf(digitos) or digitos == excluir or digitos in vistos:
                continue
            vistos.add(digitos)
            encontrados.append(digitos)

    return encontrados

