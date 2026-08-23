#!/usr/bin/env bash
# Raspberry Pi 4 – Home Cockpit Door Display Setup (Bookworm)
# Usage (im Projektordner):
#   chmod +x setup.sh && ./setup.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
SERVICE_SRC="${APP_DIR}/deploy/cockpit-display.service"
SERVICE_DST="/etc/systemd/system/cockpit-display.service"
VENV="${APP_DIR}/.venv"
USER_NAME="${SUDO_USER:-$USER}"

echo "==> Home Cockpit Setup in ${APP_DIR}"
echo "==> User: ${USER_NAME}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Bitte mit sudo ausführen:  sudo ./setup.sh"
  exit 1
fi

echo "==> System-Updates & Abhängigkeiten"
apt-get update -y
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  python3 python3-venv python3-pip python3-dev \
  libgl1 libegl1 libxkbcommon0 libdbus-1-3 \
  libxcb-cursor0 libxcb-xinerama0 libxcb-icccm4 libxcb-image0 \
  libxcb-keysyms1 libxcb-render-util0 libxcb-shape0 \
  libgles2 libfontconfig1 libfreetype6 \
  fonts-dejavu-core \
  x11-xserver-utils \
  unclutter-xfixes \
  git curl

# Qt/PySide6 System-Libs (Bookworm)
apt-get install -y \
  libqt6core6 libqt6gui6 libqt6widgets6 libqt6network6 \
  qt6-wayland \
  || true

echo "==> Python venv"
sudo -u "${USER_NAME}" python3 -m venv "${VENV}"
sudo -u "${USER_NAME}" "${VENV}/bin/pip" install --upgrade pip wheel
sudo -u "${USER_NAME}" "${VENV}/bin/pip" install -r "${APP_DIR}/requirements.txt"

echo "==> Bildschirmschoner / HDMI-Blanking deaktivieren"
# Wayland/labwc oder X11 – mehrere Fallbacks
mkdir -p "/home/${USER_NAME}/.config/labwc" "/home/${USER_NAME}/.config/lxsession/LXDE-pi" || true
# X11 blanking (falls X)
if command -v xset >/dev/null 2>&1; then
  cat > "/home/${USER_NAME}/.xprofile" <<'EOF'
xset s off
xset -dpms
xset s noblank
EOF
  chown "${USER_NAME}:${USER_NAME}" "/home/${USER_NAME}/.xprofile"
fi
# Kernel / boot config Hinweis (manuell prüfen): disable blanking
if [[ -f /boot/firmware/cmdline.txt ]]; then
  if ! grep -q "consoleblank=0" /boot/firmware/cmdline.txt; then
    echo "Hinweis: consoleblank=0 kann in /boot/firmware/cmdline.txt ergänzt werden."
  fi
fi

echo "==> systemd Service installieren"
# Pfade im Service an tatsächlichen APP_DIR / User anpassen
TMP_SVC="$(mktemp)"
sed \
  -e "s|/home/pi/cockpit-display|${APP_DIR}|g" \
  -e "s|User=pi|User=${USER_NAME}|g" \
  -e "s|Group=pi|Group=${USER_NAME}|g" \
  -e "s|/home/pi/.Xauthority|/home/${USER_NAME}/.Xauthority|g" \
  "${SERVICE_SRC}" > "${TMP_SVC}"
install -m 644 "${TMP_SVC}" "${SERVICE_DST}"
rm -f "${TMP_SVC}"

systemctl daemon-reload
systemctl enable cockpit-display.service
systemctl restart cockpit-display.service || systemctl start cockpit-display.service

echo "==> Status"
systemctl --no-pager status cockpit-display.service || true

echo ""
echo "Fertig."
echo "Logs:   journalctl -u cockpit-display -f"
echo "Stop:   sudo systemctl stop cockpit-display"
echo "Config: ${APP_DIR}/config.py  (SHELLY_IP, FULLSCREEN_MODE=True)"
