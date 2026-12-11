import hashlib
import os
import re
from typing import Optional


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
