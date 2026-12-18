#!/usr/bin/env bash
# Sobe a API + tela em http://localhost:${PORT:-8010}, usando o venv e o .env do ProntuAI.
set -euo pipefail
cd "$(dirname "$0")"
export PRONTUAI_BACKEND="${PRONTUAI_BACKEND:-$(cd ../back-end && pwd)}"
exec "$PRONTUAI_BACKEND/venv/bin/python" -m uvicorn reordena.api:app --port "${PORT:-8010}" --reload --reload-dir reordena
