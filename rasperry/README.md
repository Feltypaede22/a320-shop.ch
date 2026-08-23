# Home Cockpit Dashboard

PySide6 Avionik-Dashboard für Raspberry Pi (10″ / 1024×600): Overhead-Panel, Shelly-Licht, Ping/WoL, Telemetrie, METAR, Prozesse.

## Projektstruktur

```text
home-cockpit/
├── main.py                 # Einstieg
├── config.py               # IPs, Ports, Feature-Flags
├── requirements.txt
├── start_cockpit.sh        # Pi-Starter (DISPLAY + Qt)
├── deploy.bat / deploy.sh  # Upload per scp
├── gui/
│   ├── main_window.py      # Tab-Shell + Worker
│   ├── styles.py
│   ├── workers.py
│   ├── tabs/
│   │   ├── dashboard_tab.py
│   │   └── processes_tab.py
│   └── widgets/
│       └── status.py       # LED / StatusCard
├── modules/                # Backend (Shelly, USB, Ping, …)
└── firmware/               # Pico-Beispiel
```

Neue Anzeigen: eigenen Tab unter `gui/tabs/` anlegen und in `main_window.py` registrieren.  
Neue Hardware-Logik: Modul unter `modules/`.

## Lokal starten (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

`Esc` = Fenster-Modus · `Ctrl+Q` = Beenden

## Deploy auf den Raspberry Pi

1. In `deploy.bat` (oder `deploy.sh`) `PI_HOST` / `PI_USER` setzen  
2. Skript ausführen  
3. Auf dem Pi:

```bash
cd ~/home-cockpit
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
chmod +x start_cockpit.sh
./start_cockpit.sh
```

---

## Raspberry Pi: Display schwarz / GUI startet nicht

### 1) Desktop Auto-Login

```bash
sudo raspi-config
```

**System Options → Boot / Auto Login → Desktop Autologin**  
Neustart. Ohne laufende Desktop-Session gibt es oft keinen `:0`-Display.

### 2) Start per SSH – DISPLAY setzen

```bash
export DISPLAY=:0
# optional Wayland (Bookworm):
# export WAYLAND_DISPLAY=wayland-0
# export XDG_RUNTIME_DIR=/run/user/$(id -u)

cd ~/home-cockpit
source .venv/bin/activate
python main.py
```

Oder einfach:

```bash
./start_cockpit.sh
```

Falls „cannot open display“:

```bash
# einmalig in der Desktop-Session (oder im Autostart):
xhost +local:
```

### 3) Qt Platform Plugin

| Umgebung | Variable |
|----------|----------|
| Raspberry Pi OS **mit Desktop** (empfohlen) | `export QT_QPA_PLATFORM=xcb` |
| Lite / ohne Desktop (Kiosk) | `export QT_QPA_PLATFORM=eglfs` oder `linuxfb` |

In `start_cockpit.sh` ist Standard **`xcb`**.  
Für eglfs z. B.:

```bash
QT_QPA_PLATFORM=eglfs ./start_cockpit.sh
```

### 4) Schnelltest

```bash
echo $DISPLAY          # sollte :0 sein
echo $XDG_SESSION_TYPE # x11 oder wayland
./start_cockpit.sh
```

### 5) Autostart (optional)

Desktop → Autostart-Eintrag oder `~/.config/autostart/cockpit.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=Home Cockpit
Exec=/home/pi/home-cockpit/start_cockpit.sh
X-GNOME-Autostart-enabled=true
```

---

## Architektur: Panel am PC, GUI auf dem Pi

```text
[Overhead USB] → Windows-PC (pc_overhead_bridge.py)
                      ├─ HTTP → Shelly Plus Plug S (Licht)
                      └─ UDP  → Raspberry Pi GUI (Status-Sync)
[Touch GUI]    → Raspberry Pi
                      └─ HTTP → Shelly (manuelles Schalten)
```

### Config (wichtig)

| Variable | Bedeutung |
|----------|-----------|
| `SHELLY_IP` | Shelly Plus Plug S |
| `SHELLY_GEN = 2` | Plus-Serie (RPC-API) |
| `USB_SERIAL_PORT = "COM3"` | USB-Port am **Windows-PC** |
| `PI_DASHBOARD_IP` | IP des Raspberry Pi |
| `USB_ON_MAIN_PC = True` | Pi öffnet kein USB |
| `STATUS_SYNC_LISTEN = True` | Pi empfängt UDP |
| `STATUS_SYNC_PORT = 37201` | gemeinsamer UDP-Port |

### Auf dem Haupt-PC

```powershell
.\.venv\Scripts\activate
# config.py: COM-Port + PI_DASHBOARD_IP + SHELLY_IP setzen
python pc_overhead_bridge.py
# oder: start_bridge.bat

# Optional: MSFS Flug-Telemetrie an den Pi senden
pip install SimConnect
python pc_msfs_telemetry.py
```

### MSFS-Telemetrie lautlos + Autostart (Windows)

```text
1) pip install SimConnect psutil
2) Doppelklick: install_autostart.bat
   → legt Shortcut in shell:startup an
3) Oder manuell: Win+R → shell:startup
   → start_hidden.vbs dort verlinken/kopieren
4) Test: wscript.exe start_hidden.vbs   (kein CMD-Fenster)
5) Log: logs\msfs_telemetry.log
```

Alternativ ohne VBS: `pythonw.exe pc_msfs_telemetry.py`  
Entfernen: `uninstall_autostart.bat`

Die Bridge wartet im Hintergrund auf MSFS, verbindet/trennt SimConnect automatisch.

Tab **FLUG-TELEMETRIE** zeigt ALT / SPD / HDG / VS, Autopilot-LEDs und Flugphase (nur MSFS). Ohne Verbindung: OFFLINE / `---`.

Windows-Firewall: UDP-Port **37201** für ausgehend/eingehend im LAN freigeben, falls Sync ausbleibt.

### Auf dem Pi

```bash
./start_cockpit.sh
```

Dashboard zeigt Panel-Status über UDP (`via PC-Bridge`). Touch-Buttons schalten weiter direkt die Shelly.

---

## Wichtige Config-Flags

| Variable | Bedeutung |
|----------|-----------|
| `SHELLY_IP` / `PC_IP` / `PC_MAC` | Geräte |
| `PC_IP = "127.0.0.1"` | Lokaler Ping-Test (grün) |
| `SIM_CHECK_ENABLED = False` | Flight-Sim auf **STANDBY** (kein Port-Zwang) |
| `METAR_ICAO` | Flughafen-METAR |
| `FULLSCREEN` / `HIDE_CURSOR` | Kiosk |
