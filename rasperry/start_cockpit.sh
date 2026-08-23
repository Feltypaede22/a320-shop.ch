#!/usr/bin/env bash
# =============================================================================
# Home Cockpit Starter für Raspberry Pi (Touchscreen / Desktop Session)
# Aufruf auf dem Pi:  ./start_cockpit.sh
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

# --- Display: GUI auf dem lokalen Bildschirm (auch bei Start per SSH) ---
export DISPLAY="${DISPLAY:-:0}"
# Falls Wayland-Desktop aktiv ist (Bookworm), optional entkommentieren:
# export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
# export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

# --- Qt Platform ---
# Mit Desktop (Raspberry Pi OS): xcb
# Ohne Desktop / kiosk framebuffer: eglfs oder linuxfb
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"

# Touch / DPI (optional)
export QT_AUTO_SCREEN_SCALE_FACTOR="${QT_AUTO_SCREEN_SCALE_FACTOR:-0}"

# Virtualenv
if [[ -f "$ROOT/.venv/bin/activate" ]]; then
  # shellcheck disable=SC1091
  source "$ROOT/.venv/bin/activate"
else
  echo "[Warnung] Kein .venv gefunden – nutze System-Python."
  echo "          Empfohlen: python3 -m venv .venv && pip install -r requirements.txt"
fi

# X-Zugriff für den aktuellen User (falls per SSH gestartet)
if command -v xhost >/dev/null 2>&1; then
  xhost +local: 2>/dev/null || true
fi

echo "[Cockpit] DISPLAY=$DISPLAY  QT_QPA_PLATFORM=$QT_QPA_PLATFORM"
exec python "$ROOT/main.py"
