# Home Cockpit — Deployment & Schnellstart

Fenix Control / PanelHub (optional):  
`C:\Users\skytycoon\Desktop\ped software`

Tür-Display (dieses Projekt):  
`C:\Users\skytycoon\Desktop\test rasperry`

---

## 1. Schnellstart lokaler PC-Test (ohne Pi & ohne Shelly)

### Variante A — Standalone (empfohlen, unabhängig von ped software)

**Terminal 1 — Tür-Display GUI:**

```bat
cd /d C:\Users\skytycoon\Desktop\test rasperry
python run_pc_test_environment.py
```

**Terminal 2 — Direct MSFS Bridge (jeder A320 + Fenix WASM + Tastatur):**

```bat
cd /d C:\Users\skytycoon\Desktop\test rasperry
pip install SimConnect
python direct_msfs_bridge.py
```

Ohne MSFS sofort UDP testen: im Bridge-Terminal Taste **`0`**, **`1`** oder **`2`** drücken.

`run_pc_test_environment.py` hat `SKIP_NETWORK_SCAN = True` (kein Shelly/mDNS-Scan).

### Variante B — über ped software / WASM

**Terminal 1 — Tür-Display GUI:**

```bat
cd /d C:\Users\skytycoon\Desktop\test rasperry
python run_pc_test_environment.py
```

**Terminal 2 — Live WASM / SimConnect Listener (Multi-A320):**

```bat
cd /d C:\Users\skytycoon\Desktop\ped software
python debug_fenix_live.py
```

### Variante C — nur Mock (ohne MSFS)

```bat
cd /d C:\Users\skytycoon\Desktop\test rasperry
python test_full_system_coupling.py
python run_pc_test_environment.py
```

---

## 2. Erwartetes Verhalten (Fenix DOME Kippschalter)

Beim Betätigen des DOME-Schalters (Fenix Overhead):

| dome_lt | Banner | Shelly Deckenlampe |
|--------:|--------|-------------------|
| **0** OFF | DOME OFF / STANDBY | **AUS** |
| **1** DIM | COCKPIT DIM / FLIGHT | **AN** |
| **2** BRT | BOARDING / PREPARATION | **AN** |

**Terminal Bridge / Listener zeigt z. B.:**

```text
[SIMVAR DETECTED] Quelle: (A:LIGHT POTENTIOMETER:86, Percent) | Rohwert: 40.0 -> Mapping: 1
```

oder (standalone Bridge):

```text
[DIRECT MSFS] Schalter geändert! Wert: 1 (LIGHT POTENTIOMETER:86 raw=40.0) -> Sende UDP an 127.0.0.1:5005
```

**GUI (Terminal 1)** wechselt das Banner synchron.

### Prozent-Mapping

| Rohwert | Mapping |
|---------|--------:|
| 0 % | 0 OFF |
| 1–50 % | 1 DIM |
| 51–100 % | 2 BRT |
| diskret 0/1/2 | unverändert |

### Unterstützte Quellen (Multi-A320)

| Flugzeug | Quelle |
|----------|--------|
| Fenix | `L:A320_Neo_Interior_INT_LT`, `L:S_OH_INT_LT`, `L:A324_INT_LT` |
| FlyByWire A32NX | `(A:LIGHT POTENTIOMETER:86, Percent)` (+ optionale LVars) |
| Asobo / IniBuilds | `LIGHT PANEL:1`, `LIGHT POTENTIOMETER:1`, `LIGHT DOME` |

---

## 3. Produktiv: Pi-Türdisplay + PC parallel bedienen

```
Fenix / MSFS
   -> Flusi-PC: main.py + Bridge (SimConnect)
   -> UDP :5005  →  Pi-IP  und  127.0.0.1  (beide GUIs)
   -> Pi: main.py  →  Shelly Deckenlampe
   -> FUNK-Frequenz antippen (Pi oder PC)
        → UDP :5006 an Flusi-PC → COM1 in MSFS
```

1. IPs in `deploy/cockpit-display.service` / `deploy/env.example` setzen  
   (`FLUSI_PC_IP`, `PI_DASHBOARD_IP`, `SHELLY_IP`).
2. **Pi** deployen (kein Bridge-Autostart):

```bash
cd /home/pi/cockpit-display
chmod +x setup.sh
sudo ./setup.sh
journalctl -u cockpit-display -f
```

3. **Flusi-PC** (GUI + Bridge, parallel zum Pi):

```bat
cd /d C:\Users\skytycoon\Desktop\test rasperry
set HOME_COCKPIT_OFFLINE=0
set DOOR_DISPLAY_HOSTS=192.168.1.118,127.0.0.1
set FLUSI_PC_IP=192.168.1.106
python main.py
```

Details: `deploy/README.md`.

Erwartete Pi-Logs bei Schalter:

```text
[RAW UDP RECEIVED] ... "dome_lt":2
[SHELLY] Deckenlampe AN -> http://192.168.1.50/rpc/Switch.Set?...
```

---

## Ports

| Dienst | Port |
|--------|------|
| Tür-Display UDP (`FenixUDPListener`) | **5005** |
| Bridge-CMD (EINFUNK COM1 / Kamera) | **5006** |
| Mock-Shelly HTTP (lokaler Test) | 8080 |
| fenix-panel-bridge WASM TCP (optional) | 28765 |

---

## Abhängigkeiten (PC Bridge)

```bat
pip install SimConnect
```

Optional im Projekt-venv:

```bat
cd /d C:\Users\skytycoon\Desktop\test rasperry
.\.venv\Scripts\pip install SimConnect
.\.venv\Scripts\python direct_msfs_bridge.py
```
