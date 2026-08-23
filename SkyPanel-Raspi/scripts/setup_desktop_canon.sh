#!/usr/bin/env bash
# Desktop-Starter + Canon/CUPS Vorbereitung auf dem Pi
set -euo pipefail
ROOT="$HOME/SkyPanel-Raspi"
DESKTOP="$HOME/Desktop"
CFG="$HOME/.config/SkyPanelLager"
mkdir -p "$DESKTOP" "$CFG/docs" "$CFG/labels"

# Configs vom Upload
if [[ -f "$ROOT/secrets/bambu_bridge.json" ]]; then
  cp -f "$ROOT/secrets/bambu_bridge.json" "$CFG/" || true
fi
# Canon-Config
cat > "$CFG/brother_print_bridge.json" <<'EOF'
{
  "password": "skypanel",
  "enabled": true,
  "print_lieferschein": true,
  "print_rechnung": true,
  "printer_name": "Canon_GX6000"
}
EOF

# Desktop-Launcher (kein Windows-EXE — Linux Desktop-Eintrag)
cat > "$DESKTOP/SkyPanel-Hub.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=SkyPanel Hub
Comment=P1S / P1P / K40 / Canon / Etiketten
Exec=$ROOT/.venv/bin/python $ROOT/bridges/skypanel_hub.py --auto
Path=$ROOT/bridges
Icon=printer
Terminal=false
Categories=Utility;
StartupNotify=false
EOF

cat > "$DESKTOP/SkyPanel-Station.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=SkyPanel Werkstatt
Comment=Lager / Waren / Packen
Exec=xdg-open http://127.0.0.1:8080/
Icon=applications-internet
Terminal=false
Categories=Network;
EOF

chmod +x "$DESKTOP/SkyPanel-Hub.desktop" "$DESKTOP/SkyPanel-Station.desktop"
gio set "$DESKTOP/SkyPanel-Hub.desktop" metadata::trusted true 2>/dev/null || true
gio set "$DESKTOP/SkyPanel-Station.desktop" metadata::trusted true 2>/dev/null || true

# CUPS + ggf. Canon per USB/Netz
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y cups cups-client cups-bsd 2>/dev/null || true
sudo usermod -aG lpadmin "$USER" 2>/dev/null || true
sudo systemctl enable --now cups 2>/dev/null || true

echo "=== CUPS Drucker ==="
lpstat -a 2>/dev/null || echo "(noch keine)"
lpinfo -v 2>/dev/null | head -40 || true

# Dienste neu
sudo systemctl restart skypanel-bridge skypanel-station
sleep 2
systemctl is-active skypanel-bridge skypanel-station
echo "Desktop-Starter angelegt."
echo "Station: http://$(hostname -I | awk '{print $1}'):8080/"
