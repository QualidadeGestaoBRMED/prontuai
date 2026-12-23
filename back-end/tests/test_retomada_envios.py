"""Retomada dos envios interrompidos pela troca do container (STC-1252). Usa o Postgres do `DATABASE_URL`."""
import json
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from app.api import v1_brmed
from app.core.config import settings
from app.core.database import user_db
from app.core.db.models import JobModel, NotificationModel, UserModel
from app.core.job_manager import job_manager
from app.services import retomada_envios


@pytest.fixture
def pasta(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DOCUMENT_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("RETOMAR_ENVIOS_NO_STARTUP", "true")
    monkeypatch.setenv("WORKERS", "1")
    session = user_db._get_session()
    try:
        # Um job ativo de outro teste entraria na retomada.
        session.query(JobModel).filter(JobModel.status.in_(["pending", "in_progress"])).delete()
        if not session.get(UserModel, "u1"):
            session.add(UserModel(id="u1", email="a@exemplo.com", name="Clínica Teste", role="SENDER"))
        session.commit()
    finally:
        session.close()
    return tmp_path


@pytest.fixture
def processados(monkeypatch):
    """Troca o processamento de verdade (OCR, BRNET e IA) por um registro do que ele receberia."""
    chamadas = []

    def falso(**kwargs):
        with open(kwargs["file_path"], "rb") as f:
            chamadas.append({**kwargs, "conteudo": f.read()})
        user_db.update_job_record(kwargs["job_id"], status="completed", completed_at=datetime.utcnow())

    monkeypatch.setattr(v1_brmed, "_run_background_job_in_thread", falso)
    return chamadas


def _job(status="in_progress", minutos=1, **metadata):
    job_id = str(uuid4())
    base = {"filename": "Laudo João.pdf", "uploaded_by_user_id": "u1", "uploaded_by_user_email": "a@exemplo.com",
            "clinic_id": None, "exames_obrigatorios": ["Hemograma"], "origem": None}
    user_db.create_job_record(job_id, "document_processing", metadata={**base, **metadata})
    session = user_db._get_session()
    try:
        model = session.get(JobModel, job_id)
        model.status = status
        model.created_at = model.updated_at = datetime.utcnow() - timedelta(minutes=minutos)
        session.commit()
    finally:
        session.close()
    return job_id


def _retomar():
    for t in retomada_envios.retomar_no_startup(v1_brmed.refazer_envio):
        t.join(timeout=30)
        assert not t.is_alive()


def _avisos(job_id):
    session = user_db._get_session()
    try:
        return [n.title for n in session.query(NotificationModel).all()
                if (json.loads(n.metadata_json) if n.metadata_json else {}).get("job_id") == job_id]
    finally:
        session.close()


@pytest.mark.parametrize("status", ["pending", "in_progress"])
def test_refaz_o_envio_com_o_mesmo_job_e_os_mesmos_dados(pasta, processados, status):
    job_id = _job(status)
    guardado = pasta / f"{job_id}_Laudo_Jo_o.pdf"
    guardado.write_bytes(b"%PDF original")

    _retomar()

    [chamada] = processados
    assert chamada["job_id"] == job_id
    assert chamada["conteudo"] == b"%PDF original"
    assert chamada["stored_path"] == str(guardado)
    assert chamada["exames_obrigatorios"] == ["Hemograma"]
    assert user_db.get_job_record(job_id)["metadata"]["retomadas"] == 1


def test_o_caminho_refeito_e_o_mesmo_do_envio(pasta, tmp_path):
    origem = tmp_path / "temporario.pdf"
    origem.write_bytes(b"%PDF")
    gravado = v1_brmed._store_upload_file(str(origem), "Laudo João (1).pdf", "job-1")
    assert gravado == str(v1_brmed._caminho_guardado("Laudo João (1).pdf", "job-1"))


def test_job_terminado_e_job_antigo_ficam_de_fora(pasta, processados):
    for status in ("completed", "failed", "cancelled"):
        _job(status)
    antigo = _job(minutos=60 * 25)
    _retomar()
    assert processados == []
    assert user_db.get_job_record(antigo)["status"] == "in_progress"  # o watchdog encerra


def test_paginas_ja_reordenadas_voltam_ao_pdf_como_chegou(pasta, processados):
    job_id = _job()
    (pasta / f"{job_id}_Laudo_Jo_o.pdf").write_bytes(b"%PDF reordenado")
    (pasta / f"original_{job_id}_Laudo_Jo_o.pdf").write_bytes(b"%PDF como chegou")
    _retomar()
    assert processados[0]["conteudo"] == b"%PDF como chegou"
    assert (pasta / f"{job_id}_Laudo_Jo_o.pdf").read_bytes() == b"%PDF como chegou"


def test_documento_ja_gravado_nao_e_refeito(pasta, processados):
    job_id = _job()
    guardado = pasta / f"{job_id}_Laudo_Jo_o.pdf"
    guardado.write_bytes(b"%PDF")
    clinica = user_db.create_clinic(name=f"Clinica {job_id[:8]}")
    documento = user_db.create_document(
        clinic_id=clinica.id, uploaded_by_user_id="u1", filename="Laudo João.pdf", file_path=str(guardado),
        validation_status="pending", result_payload={"status": "success"},
    )
    _retomar()
    assert processados == []
    job = user_db.get_job_record(job_id)
    assert job["status"] == "completed"
    assert job["result"] == {"status": "success", "document_id": documento.id}


def test_envio_do_medico_continua_sem_clinica(pasta, processados):
    job_id = _job(origem="medico", clinic_id="clinica-do-usuario")
    (pasta / f"{job_id}_Laudo_Jo_o.pdf").write_bytes(b"%PDF")
    _retomar()
    assert processados[0]["origem"] == "medico"
    assert processados[0]["clinic_id"] is None


@pytest.mark.parametrize("caso", ["sem_pdf", "sem_dados", "tentativas"])
def test_o_que_nao_da_para_retomar_falha_na_hora_com_aviso(pasta, processados, caso):
    extra = {"sem_pdf": {}, "sem_dados": {"exames_obrigatorios": None}, "tentativas": {"retomadas": 2}}[caso]
    job_id = _job(**extra)
    if caso != "sem_pdf":
        (pasta / f"{job_id}_Laudo_Jo_o.pdf").write_bytes(b"%PDF")
    _retomar()
    assert processados == []
    job = user_db.get_job_record(job_id)
    assert (job["status"], job["error"]) == ("failed", retomada_envios.MENSAGEM_FALHA)
    assert _avisos(job_id) == ["Processamento interrompido"]


def test_um_envio_com_erro_nao_impede_os_outros(pasta, processados):
    ruim, bom = _job(minutos=5), _job()
    (pasta / f"{bom}_Laudo_Jo_o.pdf").write_bytes(b"%PDF")
    _retomar()
    assert [c["job_id"] for c in processados] == [bom]
    assert user_db.get_job_record(ruim)["status"] == "failed"


@pytest.mark.parametrize("chave,workers", [("false", "1"), ("true", "2")])
def test_desligada_nao_toca_nos_jobs(pasta, processados, monkeypatch, chave, workers):
    monkeypatch.setenv("RETOMAR_ENVIOS_NO_STARTUP", chave)
    monkeypatch.setenv("WORKERS", workers)
    job_id = _job()
    _retomar()
    assert user_db.get_job_record(job_id)["status"] == "in_progress"


def test_job_retomado_fica_na_memoria_e_fora_da_mira_do_watchdog(pasta, monkeypatch):
    job_id = _job(minutos=30)
    (pasta / f"{job_id}_Laudo_Jo_o.pdf").write_bytes(b"%PDF")
    vistos = []
    monkeypatch.setattr(v1_brmed, "_run_background_job_in_thread", lambda **k: vistos.append(job_manager._jobs[job_id]))
    _retomar()
    assert datetime.utcnow() - vistos[0].updated_at < timedelta(minutes=1)
