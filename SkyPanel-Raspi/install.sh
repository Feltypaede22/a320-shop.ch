#!/usr/bin/env bash
# SkyPanel Raspi — einmalige Einrichtung
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
CFG_DIR="$HOME_DIR/.config/SkyPanelLager"
VENV="$ROOT/.venv"

echo "==> SkyPanel Raspi Setup in $ROOT"

if [[ ! -f "$ROOT/config.json" ]]; then
  cp "$ROOT/config.example.json" "$ROOT/config.json"
  echo "config.json angelegt — Passwort prüfen"
fi

sudo apt-get update
sudo apt-get install -y python3-venv python3-pip chromium-browser xdotool unclutter cups cups-client cups-bsd || \
  sudo apt-get install -y python3-venv python3-pip chromium xdotool unclutter cups cups-client cups-bsd

python3 -m venv "$VENV"
"$VENV/bin/pip" install --upgrade pip
"$VENV/bin/pip" install -r "$ROOT/requirements.txt"

mkdir -p "$CFG_DIR"
# P1S-Config vom PC (falls schon kopiert)
if [[ -f "$ROOT/secrets/bambu_bridge.json" ]]; then
  cp "$ROOT/secrets/bambu_bridge.json" "$CFG_DIR/bambu_bridge.json"
  echo "P1S Config übernommen"
fi
if [[ -f "$ROOT/secrets/bambu_bridge_p1p.json" ]]; then
  cp "$ROOT/secrets/bambu_bridge_p1p.json" "$CFG_DIR/bambu_bridge_p1p.json"
fi
if [[ -f "$ROOT/secrets/k40_bridge.json" ]]; then
  cp "$ROOT/secrets/k40_bridge.json" "$CFG_DIR/k40_bridge.json"
fi
chown -R "$USER_NAME:$USER_NAME" "$CFG_DIR" "$ROOT"

# systemd units
UNIT_DIR="/etc/systemd/system"
sudo tee "$UNIT_DIR/skypanel-bridge.service" >/dev/null <<EOF
[Unit]
Description=SkyPanel Hub (P1S / P1P / K40 / Canon / Etiketten)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$ROOT/bridges
Environment=PYTHONUNBUFFERED=1
ExecStart=$VENV/bin/python $ROOT/bridges/skypanel_hub.py --auto
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo tee "$UNIT_DIR/skypanel-station.service" >/dev/null <<EOF
[Unit]
Description=SkyPanel Werkstatt-Station (Lager/Waren/Dashboard)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$ROOT/station
Environment=PYTHONUNBUFFERED=1
Environment=SKYPANEL_CFG=$ROOT/config.json
ExecStart=$VENV/bin/python $ROOT/station/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo tee "$UNIT_DIR/skypanel-kiosk.service" >/dev/null <<EOF
[Unit]
Description=SkyPanel Kiosk Browser
After=skypanel-station.service graphical.target
Wants=skypanel-station.service

[Service]
Type=simple
User=$USER_NAME
Environment=DISPLAY=:0
Environment=XAUTHORITY=$HOME_DIR/.Xauthority
ExecStart=/bin/bash $ROOT/scripts/kiosk.sh
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical.target
EOF

sudo systemctl daemon-reload
bash "$ROOT/scripts/setup_canon_cups.sh" || echo "Canon: CANON_IP=… setup_canon_cups.sh falls Drucker fehlt"
sudo systemctl enable skypanel-bridge.service skypanel-station.service
sudo systemctl restart skypanel-bridge.service skypanel-station.service || true

# Kiosk nur wenn Desktop-Session existiert
if [[ -n "${DISPLAY:-}" ]] || systemctl is-enabled lightdm >/dev/null 2>&1 || systemctl is-enabled gdm3 >/dev/null 2>&1; then
  sudo systemctl enable skypanel-kiosk.service || true
fi

echo ""
echo "Fertig."
echo "  Station:  http://$(hostname -I | awk '{print $1}'):8080/"
echo "  Bridge:   systemctl status skypanel-bridge"
echo "  Am PC:    SkyPanel-P1S.exe STOPPEN (nur eine Bridge!)"
echo "  Canon:    im Hub (CUPS Canon_GX6000) — PC-Hub aus!"
