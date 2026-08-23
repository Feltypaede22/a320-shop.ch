#!/usr/bin/env bash
# Desktop-Icons ohne Terminal-Dialog und ohne .sh-Abfrage
set -euo pipefail
ROOT="$HOME/SkyPanel-Raspi"
PY="$ROOT/.venv/bin/python"
BRIDGES="$ROOT/bridges"
DESK="$HOME/Desktop"
APPS="$HOME/.local/share/applications"
mkdir -p "$DESK" "$APPS"

# Keine sichtbaren .sh auf dem Desktop
rm -f "$DESK"/start-*.sh "$DESK"/*scanner*.sh "$DESK"/SkyPanel*.sh 2>/dev/null || true

make_app() {
  local file="$1" name="$2" exec_line="$3" icon="$4"
  cat > "$file" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=$name
Comment=$name
Exec=$exec_line
Path=$BRIDGES
Icon=$icon
Terminal=false
StartupNotify=true
Categories=Utility;
EOF
  chmod +x "$file"
  gio set "$file" metadata::trusted true 2>/dev/null || true
  # Raspberry Pi OS / pcmanfm
  if command -v dbus-launch >/dev/null; then
    dbus-launch gio set "$file" metadata::trusted true 2>/dev/null || true
  fi
}

# Direkt Python — kein bash-Skript → kein «Im Terminal ausführen?»
make_app "$DESK/SkyPanel-Hub.desktop" "SkyPanel Hub" \
  "\"$PY\" \"$BRIDGES/skypanel_hub.py\" --ui" printer
make_app "$DESK/SkyPanel-Scanner.desktop" "SkyPanel Scanner" \
  "\"$PY\" \"$BRIDGES/lager_scanner.py\"" input-keyboard
make_app "$DESK/SkyPanel-Station.desktop" "SkyPanel Werkstatt" \
  "xdg-open http://127.0.0.1:8080/" applications-internet

cp -f "$DESK"/SkyPanel-*.desktop "$APPS/"
update-desktop-database "$APPS" 2>/dev/null || true

echo "Desktop-Dateien (Terminal=false):"
grep -H '^Terminal=\|^Exec=' "$DESK"/SkyPanel-*.desktop
echo "OK — einmal Rechtsklick → «Als Programm starten zulassen», dann Doppelklick ohne Terminal-Frage."
