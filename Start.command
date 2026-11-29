#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != Darwin ]]; then echo 'Этот запуск предназначен для macOS.'; exit 1; fi
if ! command -v python3 >/dev/null || ! python3 -c 'import sys; assert sys.version_info >= (3,11)' 2>/dev/null; then
  echo 'Установите Python 3.11 или новее с python.org, затем повторите запуск.'; exit 1
fi
umask 077
RUNTIME="$HOME/Library/Application Support/ContractsIP-Mac-runtime"
mkdir -p "$RUNTIME"
if [[ ! -x "$RUNTIME/venv/bin/python" ]]; then python3 -m venv "$RUNTIME/venv"; fi
PY="$RUNTIME/venv/bin/python"
if ! "$PY" -c 'import openpyxl, reportlab' 2>/dev/null; then "$PY" -m pip install -r program/requirements.txt; fi
exec "$PY" -B install.py "$@"
