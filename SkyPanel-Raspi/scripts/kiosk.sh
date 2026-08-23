#!/usr/bin/env bash
# Vollbild-Browser auf die Werkstatt-Station
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
URL="http://127.0.0.1:8080/"
if [[ -f "$ROOT/config.json" ]]; then
  URL="$(python3 - <<PY
import json
print(json.load(open("$ROOT/config.json")).get("kiosk_url","http://127.0.0.1:8080/"))
PY
)"
fi

# warten bis Station antwortet
for i in $(seq 1 60); do
  if curl -fsS "$URL" >/dev/null 2>&1; then break; fi
  sleep 1
done

CHROME=""
for c in chromium-browser chromium google-chrome; do
  if command -v "$c" >/dev/null 2>&1; then CHROME="$c"; break; fi
done
if [[ -z "$CHROME" ]]; then
  echo "Kein Chromium gefunden"; exit 1
fi

unclutter -idle 3 -root >/dev/null 2>&1 &
exec "$CHROME" --kiosk --noerrdialogs --disable-infobars --check-for-update-interval=31536000 "$URL"
