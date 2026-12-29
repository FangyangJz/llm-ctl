#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
web/.venv/bin/python -m PyInstaller --noconfirm --clean --onedir --name llm-ctl-server \
    --paths . --add-data web/dist:web/dist --collect-submodules uvicorn \
    --exclude-module IPython --exclude-module matplotlib --exclude-module PyQt6 \
    --exclude-module numpy --exclude-module pytest desktop/backend.py
