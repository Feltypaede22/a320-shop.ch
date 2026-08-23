#!/usr/bin/env bash
set -euo pipefail
ROOT="$HOME/SkyPanel-Raspi"
PY="$ROOT/.venv/bin/python"
BRIDGES="$ROOT/bridges"
ICON="$ROOT/assets/skypanel-icon.png"
DESK="$HOME/Desktop"
APPS="$HOME/.local/share/applications"
STAT="$ROOT/station"
mkdir -p "$DESK" "$APPS" "$STAT/static" "$ROOT/assets"

# Logo für Station-UI + Desktop-Icons
if [[ -f "$ROOT/assets/skypanel-logo.png" ]]; then
  cp -f "$ROOT/assets/skypanel-logo.png" "$STAT/static/skypanel-logo.png"
fi
if [[ ! -f "$ICON" && -f "$ROOT/assets/skypanel-logo.png" ]]; then
  cp -f "$ROOT/assets/skypanel-logo.png" "$ICON"
fi

# Chromium App-Modus: kein Schlüsselbund-/Passwort-Dialog
CHROME=""
for c in chromium-browser chromium google-chrome; do
  if command -v "$c" >/dev/null 2>&1; then CHROME="$c"; break; fi
done
if [[ -n "$CHROME" ]]; then
  STATION_EXEC="$CHROME --new-window --app=http://127.0.0.1:8080/ --password-store=basic --noerrdialogs"
else
  STATION_EXEC="xdg-open http://127.0.0.1:8080/"
fi

make_app() {
  local file="$1" name="$2" exec_line="$3"
  cat > "$file" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=$name
Comment=$name
Exec=$exec_line
Path=$BRIDGES
Icon=$ICON
Terminal=false
StartupNotify=true
Categories=Utility;
EOF
  chmod +x "$file"
  gio set "$file" metadata::trusted true 2>/dev/null || true
}

make_app "$DESK/SkyPanel-Hub.desktop" "SkyPanel Hub" \
  "\"$PY\" \"$BRIDGES/skypanel_hub.py\" --status"
make_app "$DESK/SkyPanel-Scanner.desktop" "SkyPanel Scanner" \
  "\"$PY\" \"$BRIDGES/lager_scanner.py\""
make_app "$DESK/SkyPanel-Station.desktop" "SkyPanel Werkstatt" \
  "$STATION_EXEC"

cp -f "$DESK"/SkyPanel-*.desktop "$APPS/"
update-desktop-database "$APPS" 2>/dev/null || true

# Scanner: Passwort vorausfüllen, Token leeren → still neu holen
python3 - <<'PY'
import json
from pathlib import Path
p = Path.home() / ".config/SkyPanelLager/scanner.json"
p.parent.mkdir(parents=True, exist_ok=True)
data = {}
if p.exists():
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        data = {}
data["password"] = data.get("password") or "skypanel"
# Token behalten wenn vorhanden — sonst still mit Passwort holen
p.write_text(json.dumps(data, indent=2), encoding="utf-8")
print("scanner.json", data.keys())
PY

sudo systemctl restart skypanel-station
sleep 1
systemctl is-active skypanel-station
echo "Icons:"
ls -la "$ICON" "$STAT/static/skypanel-logo.png" 2>/dev/null
grep -E '^(Name|Icon|Terminal|Exec)=' "$DESK"/SkyPanel-Scanner.desktop "$DESK"/SkyPanel-Station.desktop
