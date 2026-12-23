import hashlib
import os
import re
from typing import Optional


_NOME_JA_MASCARADO = re.compile(r"^(?:[0-9a-f-]{36}_)?arquivo#[0-9a-f]{8}(?:\.\w+)?$")


def mask_cpf(value: Optional[str]) -> Optional[str]:
    """Mascara um CPF mantendo apenas os últimos 2 dígitos: ***.***.***-72"""
    if not value:
        return value
    digits = re.sub(r"\D", "", value)
    if len(digits) != 11:
        return "***"
    return f"***.***.***-{digits[-2:]}"


def mask_identifier(value: Optional[str]) -> Optional[str]:
    """Mascara um identificador genérico (CPF, passaporte, CNPJ), preservando só os últimos 2 caracteres."""
    if not value:
        return value
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11:
        return mask_cpf(value)
    if len(digits) >= 4:
        return f"{'*' * (len(value) - 2)}{value[-2:]}"
    return "***"


def mask_name(value: Optional[str]) -> Optional[str]:
    """Mascara um nome mantendo apenas a primeira letra de cada palavra."""
    if not value:
        return value
    parts = value.split()
    return " ".join(f"{p[0]}{'*' * (len(p) - 1)}" if p else p for p in parts)


def mask_filename(value) -> Optional[str]:
    """Nome de arquivo ou caminho para log, sem o nome original.

    O nome do PDF enviado pela clínica costuma ser o nome do paciente ("SANDRA_..._ASO.pdf"), e o arquivo guardado
    para visualização leva esse nome atrás do job_id. No log ficam a pasta, o prefixo de job_id (quando existe), a
    extensão e um hash curto do nome, que basta para correlacionar duas linhas do mesmo arquivo.
    """
    if value is None:
        return None
    texto = str(value)
    if not texto:
        return texto
    pasta, nome = os.path.split(texto)
    if _NOME_JA_MASCARADO.match(nome):
        return texto
    raiz, extensao = os.path.splitext(nome)
    prefixo = ""
    job = re.match(r"^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})_", raiz)
    if job:
        prefixo = job.group(1) + "_"
    elif re.fullmatch(r"tmp[\w-]{4,12}", raiz):
        return texto  # tempfile.NamedTemporaryFile: nome aleatório, sem dado do paciente
    resumo = hashlib.sha256(nome.encode("utf-8")).hexdigest()[:8]
    mascarado = f"{prefixo}arquivo#{resumo}{extensao.lower()}"
    return os.path.join(pasta, mascarado) if pasta else mascarado


# ---------------------------------------------------------------------------
# Rede de proteção: redação de texto livre (linha de log, traceback, trace)
# ---------------------------------------------------------------------------

_CNPJ = re.compile(r"(?<!\w)(?<!\d\.)\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?!\w)")
_CPF = re.compile(r"(?<!\w)(?<!\d\.)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\w)")
# `?cpf=...&passport=...`: o passaporte não tem formato que o identifique sozinho.
_PARAMETRO_DE_URL = re.compile(
    r"(?i)(^|[?&])(cpf|cnpj|passport|passaporte|nome|name|patient_name|search|token|access_token|key|password)=[^&\s\"'#]*"
)
# {"patient_name": "FULANO"} dentro de mensagem de erro ou de payload impresso.
_CAMPO_DE_PACIENTE = re.compile(
    r"""(?i)(["'])(patient_name|nome|nome_paciente|paciente|passport|passaporte|cpf|cnpj)\1(\s*[:=]\s*)(["'])(?!\*{3})(?:(?!\4).)*\4"""
)
# Erro de arquivo traz o caminho, e o PDF costuma ter o nome do paciente.
_CAMINHO_ENTRE_ASPAS = re.compile(r"""(["'])([^"'\n]{1,400}\.(?:pdf|md|png|jpe?g|tiff?|docx?))\1""", re.IGNORECASE)
# O Postgres imprime a linha inteira da tabela quando uma restrição falha.
_LINHA_DO_BANCO = re.compile(r"(Failing row contains )\(.*?\)\.?(?=\n|$)", re.DOTALL)


def _cnpj_valido(digitos: str) -> bool:
    if len(set(digitos)) == 1:
        return False
    for tamanho in (12, 13):
        pesos = [(tamanho - 1 - i) % 8 + 2 for i in range(tamanho)]
        resto = sum(int(d) * p for d, p in zip(digitos, pesos)) % 11
        if int(digitos[tamanho]) != (0 if resto < 2 else 11 - resto):
            return False
    return True


def _trocar_cnpj(m: re.Match) -> str:
    # 14 dígitos corridos também são data e hora (20261223144840): sem pontuação, só o CNPJ válido.
    if m.group(0).isdigit() and not _cnpj_valido(m.group(0)):
        return m.group(0)
    return f"**.***.***/****-{m.group(0)[-2:]}"


def redigir(texto: str) -> str:
    """
    Tira de um texto livre o que identifica o paciente: CPF, CNPJ, passaporte e
    nome em campo ou URL, caminho com o nome do PDF e a linha do banco impressa em
    erro. Aplicar duas vezes dá o mesmo resultado.

    É a rede de proteção dos logs e dos traces, não a defesa principal: nome solto
    no meio da frase não tem formato que o denuncie. Quem loga continua usando
    `mask_cpf`, `mask_identifier`, `mask_name` e `mask_filename`.
    """
    if not texto:
        return texto
    if "=" in texto:
        texto = _PARAMETRO_DE_URL.sub(r"\1\2=***", texto)
    if '"' in texto or "'" in texto:
        texto = _CAMPO_DE_PACIENTE.sub(r"\1\2\1\3\4***\4", texto)
        texto = _CAMINHO_ENTRE_ASPAS.sub(lambda m: f"{m.group(1)}{mask_filename(m.group(2))}{m.group(1)}", texto)
    if "Failing row" in texto:
        texto = _LINHA_DO_BANCO.sub(r"\1(***)", texto)
    texto = _CNPJ.sub(_trocar_cnpj, texto)
    return _CPF.sub(lambda m: f"***.***.***-{m.group(0)[-2:]}", texto)


def redigir_estrutura(valor):
    """`redigir` em toda string de um dicionário ou lista (evento do Sentry, atributos de trace)."""
    if isinstance(valor, str):
        return redigir(valor)
    if isinstance(valor, dict):
        return {chave: redigir_estrutura(item) for chave, item in valor.items()}
    if isinstance(valor, (list, tuple)):
        return type(valor)(redigir_estrutura(item) for item in valor)
    return valor
