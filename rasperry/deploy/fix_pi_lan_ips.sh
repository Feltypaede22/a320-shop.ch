#!/usr/bin/env bash
# Auf dem Raspberry Pi ausführen (einmal nach IP-Korrektur):
#   cd ~/cockpit-display && bash deploy/fix_pi_lan_ips.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SVC_SRC="$ROOT/deploy/cockpit-display.service"
SVC_DST="/etc/systemd/system/cockpit-display.service"

PC_IP="${FLUSI_PC_IP:-192.168.1.106}"
PI_IP="${PI_DASHBOARD_IP:-$(hostname -I | awk '{print $1}')}"

echo "Flusi-PC : $PC_IP"
echo "Pi       : $PI_IP"

# Service-Datei im Repo anpassen (falls noch alte .10/.20 drin)
sed -i \
  -e "s/^Environment=FLUSI_PC_IP=.*/Environment=FLUSI_PC_IP=${PC_IP}/" \
  -e "s/^Environment=BRIDGE_CMD_HOST=.*/Environment=BRIDGE_CMD_HOST=${PC_IP}/" \
  -e "s/^Environment=PI_DASHBOARD_IP=.*/Environment=PI_DASHBOARD_IP=${PI_IP}/" \
  "$SVC_SRC"

# Optional: DOOR_DISPLAY_HOSTS-Zeile setzen/ersetzen
if grep -q '^Environment=DOOR_DISPLAY_HOSTS=' "$SVC_SRC"; then
  sed -i "s/^Environment=DOOR_DISPLAY_HOSTS=.*/Environment=DOOR_DISPLAY_HOSTS=${PI_IP},127.0.0.1/" "$SVC_SRC"
else
  sed -i "/^Environment=PI_DASHBOARD_IP=/a Environment=DOOR_DISPLAY_HOSTS=${PI_IP},127.0.0.1" "$SVC_SRC"
fi

sudo cp "$SVC_SRC" "$SVC_DST"
sudo systemctl daemon-reload
sudo systemctl restart cockpit-display
sleep 1
systemctl --no-pager --full status cockpit-display | head -n 20
echo
echo "OK — Pi-GUI neu gestartet. FUNK/EINFUNK Ziel: ${PC_IP}:5006"
