#!/bin/bash
# Start the Anomaly Command Center. Open http://localhost:8000 (or http://<mac-mini-name>.local:8000 from your laptop).
set -e
cd "$(dirname "$0")"
[ -f .env ] || cp .env.example .env
if [ ! -d .venv ]; then python3 -m venv .venv; fi
.venv/bin/pip install -q -r requirements.txt
exec .venv/bin/uvicorn server:app --host 0.0.0.0 --port "${PORT:-8000}"
