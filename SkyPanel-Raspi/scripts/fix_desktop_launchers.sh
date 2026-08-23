#!/usr/bin/env bash
# Starter auf dem Raspi-Desktop: ohne stummes Beenden, mit Scanner
set -euo pipefail
ROOT="$HOME/SkyPanel-Raspi"
PY="$ROOT/.venv/bin/python"
BRIDGES="$ROOT/bridges"
DESK="$HOME/Desktop"
APPS="$HOME/.local/share/applications"
mkdir -p "$DESK" "$APPS" "$HOME/.config/SkyPanelLager"

# Wrapper-Skripte (Doppelklick → Execute ist normal; danach startet App)
cat > "$ROOT/scripts/start-hub-ui.sh" <<EOF
#!/usr/bin/env bash
export DISPLAY="\${DISPLAY:-:0}"
cd "$BRIDGES"
exec "$PY" "$BRIDGES/skypanel_hub.py" --status
EOF

cat > "$ROOT/scripts/start-scanner.sh" <<EOF
#!/usr/bin/env bash
export DISPLAY="\${DISPLAY:-:0}"
cd "$BRIDGES"
exec "$PY" "$BRIDGES/lager_scanner.py"
EOF

cat > "$ROOT/scripts/start-station.sh" <<'EOF'
#!/usr/bin/env bash
xdg-open "http://127.0.0.1:8080/" >/dev/null 2>&1 || \
  chromium-browser --app=http://127.0.0.1:8080/ >/dev/null 2>&1 || \
  firefox http://127.0.0.1:8080/ >/dev/null 2>&1
EOF

chmod +x "$ROOT/scripts/start-hub-ui.sh" "$ROOT/scripts/start-scanner.sh" "$ROOT/scripts/start-station.sh"

make_desktop() {
  local name="$1" title="$2" exec_cmd="$3" icon="$4" out="$5"
  cat > "$out" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=$title
Comment=$title
Exec=$exec_cmd
Path=$BRIDGES
Icon=$icon
Terminal=false
Categories=Utility;
StartupNotify=true
EOF
  chmod +x "$out"
  # Raspberry Pi OS: „Execute?“ / Allow Launching
  gio set "$out" metadata::trusted true 2>/dev/null || true
  dbus-launch gio set "$out" metadata::trusted true 2>/dev/null || true
}

HUB_EXEC="$ROOT/scripts/start-hub-ui.sh"
SCAN_EXEC="$ROOT/scripts/start-scanner.sh"
STAT_EXEC="$ROOT/scripts/start-station.sh"

make_desktop hub "SkyPanel Hub" "$HUB_EXEC" printer "$DESK/SkyPanel-Hub.desktop"
make_desktop scan "SkyPanel Scanner" "$SCAN_EXEC" input-keyboard "$DESK/SkyPanel-Scanner.desktop"
make_desktop station "SkyPanel Werkstatt" "$STAT_EXEC" applications-internet "$DESK/SkyPanel-Station.desktop"

# Auch im Anwendungsmenü
cp -f "$DESK/SkyPanel-Hub.desktop" "$APPS/"
cp -f "$DESK/SkyPanel-Scanner.desktop" "$APPS/"
cp -f "$DESK/SkyPanel-Station.desktop" "$APPS/"
update-desktop-database "$APPS" 2>/dev/null || true

# Token vorausfüllen wenn möglich
if [[ ! -f "$HOME/.config/SkyPanelLager/scanner.json" ]]; then
  cat > "$HOME/.config/SkyPanelLager/scanner.json" <<'EOF'
{
  "password": "skypanel",
  "mode": "auto"
}
EOF
fi

# Hub-Dienst neu (schreibt hub.log)
sudo systemctl restart skypanel-bridge
sleep 2
systemctl is-active skypanel-bridge

echo ""
echo "Desktop-Icons:"
ls -la "$DESK"/SkyPanel-*.desktop
echo ""
echo "WICHTIG auf dem Pi-Desktop:"
echo "  1) Rechtsklick auf jedes Icon → «Allow Launching» / «Als Programm starten zulassen»"
echo "  2) Danach Doppelklick: Hub = Statusfenster, Scanner = Scan-App"
echo "  «Execute?» kommt einmal von Raspberry Pi OS — danach «Execute» wählen, dann Allow Launching."
