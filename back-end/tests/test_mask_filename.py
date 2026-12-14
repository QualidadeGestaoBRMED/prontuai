"""
Nome de arquivo no log sem o nome do paciente (alerta de 11/12/2026).

O PDF chega com o nome do paciente ("FULANO_DE_TAL_ASO.pdf") e é guardado como `<job_id>_<nome>`; a linha
"Arquivo salvo para visualização" levava esse caminho inteiro para o Loki.

`PYTHONPATH=back-end pytest back-end/tests/test_mask_filename.py -q --noconftest`
"""
from app.core.pii import mask_filename

JOB = "b2c3051b-c70f-48f8-b0f2-e050b0a740d2"


def test_caminho_guardado_mantem_pasta_job_e_extensao_e_some_com_o_nome():
    caminho = f"/app/data/uploads/{JOB}_FULANO_DE_TAL_DA_SILVA-_ASO.PDF"

    mascarado = mask_filename(caminho)

    assert "FULANO" not in mascarado and "SILVA" not in mascarado
    assert mascarado.startswith(f"/app/data/uploads/{JOB}_arquivo#")
    assert mascarado.endswith(".pdf")


def test_nome_original_sem_pasta():
    mascarado = mask_filename("Fulano de Tal - ASO admissional.pdf")

    assert "Fulano" not in mascarado
    assert mascarado.startswith("arquivo#") and mascarado.endswith(".pdf")


def test_mesmo_nome_gera_o_mesmo_resumo_para_correlacionar_linhas():
    assert mask_filename("FULANO.pdf") == mask_filename("FULANO.pdf")
    assert mask_filename("FULANO.pdf") != mask_filename("BELTRANO.pdf")


def test_arquivo_temporario_aleatorio_fica_como_esta():
    assert mask_filename("/tmp/tmp4j0gqnza.pdf") == "/tmp/tmp4j0gqnza.pdf"


def test_vazio_e_none():
    assert mask_filename(None) is None
    assert mask_filename("") == ""


def test_aceita_path():
    from pathlib import Path

    mascarado = mask_filename(Path(f"/app/data/uploads/{JOB}_FULANO.pdf"))

    assert "FULANO" not in mascarado
