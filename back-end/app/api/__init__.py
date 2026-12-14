from fastapi import APIRouter
from app.api import v1_ocr, v1_brmed, v1_validacao, v1_jobs, v1_notifications
from app.api.v1 import audit_logs
from app.api.v1 import auth, users, documents, clinics, admin, maintenance, exams, dashboard, feedback, normalidade
from app.api.v1 import localizacao
from app.api.v1 import analises, conduta, conduta_regras
from app.staging import rotas as rotas_de_staging

api_router = APIRouter()
api_router.include_router(v1_ocr.router, prefix="/v1")
api_router.include_router(v1_brmed.router, prefix="/v1")
api_router.include_router(v1_validacao.router, prefix="/v1")
# FAQ desativado por segurança.
# api_router.include_router(v1_faq.router, prefix="/v1")
api_router.include_router(v1_jobs.router, prefix="/v1")
api_router.include_router(v1_notifications.router, prefix="/v1")
api_router.include_router(auth.router, prefix="/v1")
api_router.include_router(users.router, prefix="/v1")
api_router.include_router(documents.router, prefix="/v1")
api_router.include_router(clinics.router, prefix="/v1")
api_router.include_router(admin.router, prefix="/v1")
api_router.include_router(audit_logs.router, prefix="/v1")
api_router.include_router(maintenance.router, prefix="/v1")
api_router.include_router(exams.router, prefix="/v1")
api_router.include_router(dashboard.router, prefix="/v1")
# Depois de documents: mesmo prefixo, rotas mais específicas (/{id}/feedback).
api_router.include_router(feedback.router, prefix="/v1")
# Também depois de documents: /documents/{id}/normalidade.
api_router.include_router(normalidade.router, prefix="/v1")
api_router.include_router(localizacao.router, prefix="/v1")
api_router.include_router(analises.router, prefix="/v1")
api_router.include_router(conduta.router, prefix="/v1")
api_router.include_router(conduta_regras.router, prefix="/v1")
# Ferramentas só de staging (`app/staging`): fora de lá, 404. Ver `app.staging.ativo`.
api_router.include_router(rotas_de_staging.router, prefix="/v1")
