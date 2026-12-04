#!/usr/bin/env bash
set -euo pipefail
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"
export NEXORA_ENV=development PROVIDER=disabled
uvicorn nexora.api:app --reload
