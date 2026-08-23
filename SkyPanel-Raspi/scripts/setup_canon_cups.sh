#!/usr/bin/env bash
# Canon GX6000 im LAN für CUPS auf dem Raspberry Pi einrichten.
set -euo pipefail

CANON_IP="${CANON_IP:-192.168.1.199}"
PRINTER_NAME="${CANON_CUPS_NAME:-Canon_GX6000}"
CFG_DIR="$HOME/.config/SkyPanelLager"
CFG="$CFG_DIR/brother_print_bridge.json"

echo "==> Canon CUPS (IP ${CANON_IP}, Name ${PRINTER_NAME})"
mkdir -p "$CFG_DIR"

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y cups cups-client cups-bsd 2>/dev/null || true
sudo usermod -aG lpadmin "$USER" 2>/dev/null || true
sudo systemctl enable --now cups 2>/dev/null || true

if lpstat -p "$PRINTER_NAME" &>/dev/null; then
  echo "Drucker $PRINTER_NAME existiert bereits"
else
  added=0
  for uri in \
    "ipp://$CANON_IP/ipp/print" \
    "ipp://$CANON_IP/ipp/printer" \
    "ipps://$CANON_IP/ipp/print" \
    "socket://$CANON_IP:9100"; do
    echo "Versuche $uri …"
    if sudo lpadmin -p "$PRINTER_NAME" -E -v "$uri" -m everywhere 2>/dev/null; then
      echo "OK: $uri"
      added=1
      break
    fi
    sudo lpadmin -x "$PRINTER_NAME" 2>/dev/null || true
  done
  if [[ "$added" -eq 0 ]]; then
    echo "WARNUNG: Canon nicht automatisch gefunden — manuell:"
    echo "  CANON_IP=… sudo -E $0"
    echo "  oder: sudo lpadmin -p $PRINTER_NAME -E -v ipp://IP/ipp/print -m everywhere"
  fi
fi

sudo lpadmin -d "$PRINTER_NAME" 2>/dev/null || true

python3 - <<PY
import json
from pathlib import Path
p = Path("$CFG")
data = {}
if p.exists():
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
data.update({
    "password": data.get("password") or "skypanel",
    "enabled": True,
    "print_lieferschein": True,
    "print_rechnung": True,
    "printer_name": "$PRINTER_NAME",
})
p.write_text(json.dumps(data, indent=2), encoding="utf-8")
print("Config:", p)
PY

echo ""
echo "=== CUPS Drucker ==="
lpstat -a 2>/dev/null || echo "(noch keine)"
echo "Standard: $(lpstat -d 2>/dev/null | tail -1 || echo —)"
