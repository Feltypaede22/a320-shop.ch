# Raspberry Pi + Flusi-PC (Dual-Betrieb)

Gleiche `main.py` auf **Pi (Tür-Display)** und optional parallel auf dem **PC**.

```
MSFS / Bridge  (Flusi-PC)
   │  UDP :5005  →  Pi + localhost (beide GUIs)
   │  CMD  :5006 ←  EINFUNK von Pi oder PC
   ▼
main.py auf Pi (Kiosk)     main.py auf PC (Fenster)
   └─ Shelly Lampe
```

## 1. IPs eintragen

In `deploy/cockpit-display.service` (Pi) und ggf. PC-Umgebung:

| Variable | Beispiel | Bedeutung |
|----------|----------|-----------|
| `FLUSI_PC_IP` | `192.168.1.106` | PC mit MSFS |
| `PI_DASHBOARD_IP` | `192.168.1.118` | Pi |
| `SHELLY_IP` | `192.168.1.50` | Deckenlampe |
| `DOOR_DISPLAY_HOSTS` | `192.168.1.118,127.0.0.1` | Bridge-Ziele (Pi + lokale GUI) |

Vorlage: `deploy/env.example`

## 2. Pi deployen

1. Projekt nach `/home/pi/cockpit-display` kopieren.
2. In `deploy/cockpit-display.service` echte IPs setzen.
3. Setup:

```bash
cd /home/pi/cockpit-display
chmod +x setup.sh
sudo ./setup.sh
journalctl -u cockpit-display -f
```

Pi startet **ohne** Bridge (`AUTO_BRIDGE=0`), Vollbild, Shelly an.

## 3. Flusi-PC starten (parallel bedienen)

```bat
cd /d C:\Users\skytycoon\Desktop\test rasperry
set HOME_COCKPIT_OFFLINE=0
set DOOR_DISPLAY_HOSTS=192.168.1.118,127.0.0.1
set FLUSI_PC_IP=192.168.1.106
set PI_DASHBOARD_IP=192.168.1.118
python main.py
```

Bridge startet auf dem PC und schickt Status an **Pi und lokale GUI**.  
Frequenz im FUNK-Tab antippen → COM1 in MSFS (auch vom Pi über UDP `:5006`).

## 4. Firewall (PC)

UDP **5005** (eingehend von Bridge lokal ok) und **5006** (eingehend vom Pi für EINFUNK) freigeben.
