#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if command -v python3 >/dev/null 2>&1; then
    exec python3 "${SCRIPT_DIR}/pipa-dualboot.py" "$@"
else
    echo "[ERROR] python3 was not found. Please install Python 3 (and python3-tk for GUI) and try again." >&2
    exit 1
fi
