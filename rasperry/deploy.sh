#!/usr/bin/env bash
# =============================================================================
# Home Cockpit → Raspberry Pi Deploy (Linux/macOS/Git Bash)
# PI_HOST unten anpassen, dann:  bash deploy.sh
# =============================================================================
set -euo pipefail

PI_USER="${PI_USER:-pi}"
PI_HOST="${PI_HOST:-192.168.1.20}"
PI_DIR="${PI_DIR:-~/home-cockpit}"

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

echo "[Deploy] Ziel: ${PI_USER}@${PI_HOST}:${PI_DIR}"

ssh "${PI_USER}@${PI_HOST}" "mkdir -p ${PI_DIR}"

scp -r \
  main.py \
  config.py \
  requirements.txt \
  start_cockpit.sh \
  gui \
  modules \
  firmware \
  "${PI_USER}@${PI_HOST}:${PI_DIR}/"

echo "[OK] Upload fertig."
echo "Auf dem Pi:"
echo "  cd ${PI_DIR}"
echo "  python3 -m venv .venv && source .venv/bin/activate"
echo "  pip install -r requirements.txt"
echo "  chmod +x start_cockpit.sh && ./start_cockpit.sh"
