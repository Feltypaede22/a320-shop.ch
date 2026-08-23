# SkyPanel Raspberry Pi — Werkstatt-Station

Ordner auf dem PC: `Desktop\Test ordner\SkyPanel-Raspi\`

## Was der Pi macht

| Funktion | Auf dem Pi | Am PC trotzdem möglich? |
|----------|------------|-------------------------|
| P1S/P1P Bridge → Lagerbuchung | ja (24/7) | ja, aber **nur eine** Bridge gleichzeitig |
| Dashboard (Drucker + Etiketten-Queue + niedriger Bestand) | ja | ja, im Admin |
| Packen / Versand (Scan → Verpackt → Etikett-Queue → Tracking) | ja | ja |
| Waren Ein- und Ausgang (Scanner) | ja | ja, Admin oder Scanner-EXE |
| Lager Bestand ansehen | ja | ja, Admin |
| Canon Lieferschein-Druck | nein (Windows) | ja, Hub am PC / Canon-Bridge |
| Versandetikett | Queue + Datei speichern; echter Druck wenn `printer_name` gesetzt | Admin → Drucker → Versandetikett |

## Ablauf Packen (jetzt live)

1. Auftrag scannen → In Bearbeitung  
2. Nochmal scannen → **Verpackt** → Versandetikett (Absender/Empfänger) in Queue  
3. Bridge speichert Datei unter `~/.config/SkyPanelLager/labels/` (ohne Drucker)  
4. Post-Strichcode scannen → Versendet + Mail  

Wenn du einen Etikettendrucker hast: in `label_bridge.json` den `printer_name` setzen (CUPS-Name am Pi).

## Vorbereitung am PC (jetzt, Pi noch aus)

1. PowerShell:
   ```powershell
   cd "C:\Users\skytycoon\Desktop\Test ordner\SkyPanel-Raspi\scripts"
   .\Copy-SecretsFromPC.ps1
   ```
2. Wenn der Raspi an und im WLAN ist → Ordner auf den Pi kopieren (USB, scp, oder Cursor Remote).

## Einrichtung auf dem Pi

```bash
cd ~/SkyPanel-Raspi   # oder wohin der Ordner liegt
chmod +x install.sh scripts/kiosk.sh
./install.sh
```

Danach:

- Station im Browser: `http://<PI-IP>:8080/`
- Tabs: **Dashboard** · **Waren Ein/Aus** · **Lager Bestand**
- Am Windows-PC: **SkyPanel-P1S.exe beenden** und Autostart-VBS entfernen/deaktivieren, sonst doppelte Buchungen.

## Cursor Auto-Setup

Siehe `AGENTS.md` — wenn Cursor per SSH mit dem Pi verbunden ist, dieser Anleitung folgen.
