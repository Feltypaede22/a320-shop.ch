#!/usr/bin/env bash
# Desktop-Backup-Ordner auf dem Raspberry Pi anlegen
set -euo pipefail
DESK="${HOME}/Desktop"
if [ ! -d "$DESK" ]; then
  DESK="${HOME}/Schreibtisch"
fi
mkdir -p "$DESK/PDF BACKUP"
mkdir -p "$DESK/Lieferung Rechnung Backup/Lieferscheine"
mkdir -p "$DESK/Lieferung Rechnung Backup/Rechnungen"
echo "OK:"
ls -la "$DESK" | grep -E 'PDF BACKUP|Lieferung' || true
ls -la "$DESK/Lieferung Rechnung Backup" || true
