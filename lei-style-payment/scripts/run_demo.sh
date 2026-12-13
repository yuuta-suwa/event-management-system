#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt -c constraints-tested.txt
fi
export DEMO_MODE=1
export PYTHONPATH="$PWD"
export PAYMENT_DB_PATH="${PAYMENT_DB_PATH:-$PWD/storage/demo.sqlite3}"
export EMAIL_MODE="${EMAIL_MODE:-dry_run}"
echo '--- LEI STYLE PAYMENT VER.3.5 DEMO ---'
echo 'Local URL: http://127.0.0.1:8765'
echo 'Demo account: staff01 / Demo-Only!2026'
echo 'Do not make this service public or store real employee data.'
exec .venv/bin/python -m uvicorn server.main:app --host 127.0.0.1 --port 8765
