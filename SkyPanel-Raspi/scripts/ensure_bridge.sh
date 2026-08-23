#!/usr/bin/env bash
# Eine SkyPanel-Bridge auf dem Pi — Doppelstarts vermeiden.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
HUB="$ROOT/bridges/skypanel_hub.py"
LOCK="$HOME/.config/SkyPanelLager/skypanel_hub.lock"

echo "==> SkyPanel Bridge (nur Pi, eine Instanz)"

mapfile -t PIDS < <(pgrep -f "skypanel_hub.py" || true)
if ((${#PIDS[@]} > 1)); then
  echo "Stoppe ${#PIDS[@]} Hub-Prozesse — behalte systemd (PID ${PIDS[0]})"
  kill "${PIDS[@]:1}" 2>/dev/null || true
  sleep 2
elif ((${#PIDS[@]} == 1)); then
  echo "Ein Hub-Prozess aktiv (PID ${PIDS[0]})"
fi

rm -f "$LOCK" 2>/dev/null || true

if [[ ! -f "$HOME/.config/SkyPanelLager/bambu_bridge.json" ]]; then
  if [[ -f "$ROOT/secrets/bambu_bridge.json" ]]; then
    mkdir -p "$HOME/.config/SkyPanelLager"
    cp "$ROOT/secrets/bambu_bridge.json" "$HOME/.config/SkyPanelLager/"
    echo "P1S-Config aus secrets/ übernommen"
  else
    echo "FEHLER: bambu_bridge.json fehlt — am PC Copy-SecretsFromPC.ps1, dann Ordner syncen."
    exit 1
  fi
fi

sudo systemctl enable skypanel-bridge skypanel-station
bash "$ROOT/scripts/setup_canon_cups.sh" || echo "Canon CUPS: manuell prüfen (CANON_IP=… setup_canon_cups.sh)"
sudo systemctl restart skypanel-bridge skypanel-station
sleep 3

echo ""
echo "Dienst skypanel-bridge: $(systemctl is-active skypanel-bridge)"
echo "Dienst skypanel-station: $(systemctl is-active skypanel-station)"
echo "Hub-Prozesse: $(pgrep -fc 'skypanel_hub.py' || echo 0)"
echo "Station: http://$(hostname -I | awk '{print $1}'):8080/"
echo ""
echo "Log (letzte Zeilen):"
journalctl -u skypanel-bridge -n 12 --no-pager 2>/dev/null || tail -12 "$HOME/.config/SkyPanelLager/hub.log" 2>/dev/null || true
