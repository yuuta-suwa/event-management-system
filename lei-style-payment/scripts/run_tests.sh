#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
export DEMO_MODE=1
export EMAIL_MODE=dry_run
export PYTHONPATH="$PWD"
if [ -d .venv ]; then exec .venv/bin/python -m pytest -q; else exec python3 -m pytest -q; fi
