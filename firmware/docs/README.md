# SkyPanel Firmware — Dokumentation

Alle Firmware-Dateien und Anleitungen liegen unter **`firmware/`** (nicht „Paneele“ oder andere Ordner).

```
firmware/
  manifest.json          ← Index aller Panels
  panels/                ← je Panel ein Unterordner mit .hex / .uf2
    rmp/RMP.hex
    acp/ACP.hex
    ...
  docs/                  ← PDF-Anleitungen + Screenshots
    SkyPanel_Flash_Guide_DE.pdf
    SkyPanel_Flash_Guide_EN.pdf
    images/              ← Screenshots Firmware Updater
```

## Wichtig: Fenix A320

SkyPanel Hardware und Software funktionieren **ausschliesslich mit Fenix A320 (MSFS)**.

## PDF neu erzeugen

```powershell
python firmware/docs/generate_flash_guides.py
```

Screenshots aktualisieren:

```powershell
cd "ped software"
python tools/capture_firmware_updater_screenshots.py
```
