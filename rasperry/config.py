"""
Zentrale Konfiguration – Home Cockpit Dashboard (Tür-Display 1024×600).

Signal-Kette Produktiv:
  Fenix DOME (PC Bridge/Control Panel)
    -> UDP :5005 an Raspberry Pi
    -> main.py auf dem Pi
    -> Shelly HTTP Switch.Set
    -> Deckenlampe
"""

from __future__ import annotations

import os
from pathlib import Path


def _is_raspberry_pi() -> bool:
    try:
        text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore")
        return "Raspberry Pi" in text or "BCM" in text
    except OSError:
        return False


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# =============================================================================
# Offline / lokaler PC-Test  vs. Raspberry Pi Produktiv
# =============================================================================
# Rolle: "pi" (Tür-Display) | "pc" (Flusi / Dev)
# PC-Test: OFFLINE=True (keine Shelly-HTTP). Pi: automatisch False.
# Override: HOME_COCKPIT_OFFLINE=0|1
_ON_PI = _is_raspberry_pi()
IS_RASPBERRY_PI = _ON_PI
ROLE = "pi" if _ON_PI else "pc"
OFFLINE_TEST_MODE = _env_flag("HOME_COCKPIT_OFFLINE", default=not _ON_PI)

# Bridge nur auf dem Flusi-PC (nicht auf dem Pi)
AUTO_START_LVAR_BRIDGE = _env_flag("HOME_COCKPIT_AUTO_BRIDGE", default=not _ON_PI)
# False = Bridge auch bei offenem Control Panel (empfohlen)
PREFER_FENIX_CONTROL_UDP = False
FENIX_CONTROL_PATH = r"C:\Users\skytycoon\Desktop\ped software"
FENIX_CONTROL_POLL_MS = 2000

# =============================================================================
# Geräte / LAN-IPs (Pi + PC gleichzeitig bedienen)
# =============================================================================
# Flusi-PC mit MSFS + Bridge. Lokal-Test auf dem PC: 127.0.0.1
# Auf dem Pi / produktiv: echte LAN-IP setzen, z. B. 192.168.1.10
FLUSI_PC_IP = os.environ.get(
    "FLUSI_PC_IP",
    "127.0.0.1" if not _ON_PI else "192.168.1.106",
)
PC_IP = os.environ.get("PC_IP", FLUSI_PC_IP)
PC_MAC = os.environ.get("PC_MAC", "AA:BB:CC:DD:EE:FF")
# Tür-Display (Pi) – Ziel für Flight-UDP / Status vom Flusi-PC
PI_DASHBOARD_IP = os.environ.get("PI_DASHBOARD_IP", "192.168.1.118")

SHELLY_IP = os.environ.get("SHELLY_IP", "192.168.1.50")
SHELLY_RELAY = int(os.environ.get("SHELLY_RELAY", "0"))
SHELLY_GEN = 2                      # 2 = Shelly Plus | 1 = Classic
# Wind-Simulator: USB-Luefter an Shelly Smart Plug (Packs ON/OFF)
SHELLY_FAN_IP = os.environ.get("SHELLY_FAN_IP", "192.168.1.51")
SHELLY_FAN_RELAY = int(os.environ.get("SHELLY_FAN_RELAY", "0"))
SHELLY_FAN_FOLLOW_PACKS = True
USB_SERIAL_PORT = os.environ.get("USB_SERIAL_PORT", "COM3")


def _host_list(raw: str) -> tuple[str, ...]:
    return tuple(h.strip() for h in (raw or "").split(",") if h.strip())


# Bridge-UDP :5005 → Pi-GUI + lokale PC-GUI (Dual-Betrieb)
# WICHTIG: OFFLINE_TEST_MODE betrifft nur Shelly-HTTP — UDP geht IMMER auch an den Pi.
# Override: DOOR_DISPLAY_HOSTS=192.168.1.118,127.0.0.1
_default_door_hosts = f"{PI_DASHBOARD_IP},127.0.0.1"
DOOR_DISPLAY_HOSTS = _host_list(
    os.environ.get(
        "DOOR_DISPLAY_HOSTS",
        os.environ.get("DOOR_DISPLAY_HOST", _default_door_hosts),
    )
)
DOOR_DISPLAY_HOST = DOOR_DISPLAY_HOSTS[0] if DOOR_DISPLAY_HOSTS else "127.0.0.1"
DOOR_DISPLAY_PORT = int(os.environ.get("DOOR_DISPLAY_PORT", "5005"))

# Befehle Pi/PC → Flusi-Bridge (EINFUNK COM1, Kamera-Lock)
# Auf dem Pi: FLUSI_PC_IP | auf dem PC: 127.0.0.1
BRIDGE_CMD_HOST = os.environ.get(
    "BRIDGE_CMD_HOST",
    FLUSI_PC_IP if _ON_PI else "127.0.0.1",
)
BRIDGE_CMD_PORT = int(os.environ.get("BRIDGE_CMD_PORT", "5006"))
# Bridge lauscht LAN-weit, damit der Pi EINFUNK schicken kann
BRIDGE_CMD_BIND = os.environ.get("BRIDGE_CMD_BIND", "0.0.0.0")

# =============================================================================
# Netzwerk Auto-Discovery (Shelly + Raspberry Pi)
# =============================================================================
DISCOVERY_ENABLED = _env_flag("HOME_COCKPIT_DISCOVERY", default=True)
# Pi-Kiosk: kein Auto-Scan beim Start (belastet Touch-UI / kann Qt-Exceptions auslösen)
DISCOVERY_ON_STARTUP = _env_flag(
    "HOME_COCKPIT_DISCOVERY_STARTUP",
    default=not _ON_PI,
)
DISCOVERY_HTTP_SCAN = True          # False = nur mDNS/DNS (.local)
DISCOVERY_MDNS_TIMEOUT_S = 3.0
DISCOVERY_HTTP_WORKERS = 32
DISCOVERY_SUBNET = ""               # leer = lokale /24 automatisch
DISCOVERY_TTS_ANNOUNCE = _env_flag("HOME_COCKPIT_DISCOVERY_TTS", default=not _ON_PI)

# =============================================================================
# Architektur
# =============================================================================
USB_ON_MAIN_PC = True
USB_LOCAL_ENABLED = False
STATUS_SYNC_LISTEN = True
STATUS_SYNC_BIND = "0.0.0.0"
STATUS_SYNC_PORT = 37201

# =============================================================================
# MSFS
# =============================================================================
SIM_CHECK_ENABLED = False
SIM_PROCESS_NAMES = (
    "FlightSimulator.exe",
    "FlightSimulator2024.exe",
)
SIM_TCP_PORTS: tuple[int, ...] = ()
FLIGHT_UDP_LISTEN = True
FLIGHT_UDP_PORT = 37202
# PC → Pi Telemetrie-Ziele (kommagetrennt). Default: Pi-Türdisplay
FLIGHT_UDP_HOSTS = _host_list(
    os.environ.get("FLIGHT_UDP_HOSTS", PI_DASHBOARD_IP)
)
FLIGHT_DATA_INTERVAL_MS = 200
FLIGHT_PUBLISH_INTERVAL_S = 0.2
MSFS_WAIT_INTERVAL_S = 3.0
MSFS_RECONNECT_PAUSE_S = 2.0

# =============================================================================
# MSFS Passagier-/Wing Pop-out (nativ, ohne OBS) — nur Flusi-PC / Windows
# =============================================================================
# Zweites MSFS-Fenster auf Monitor 2 legen + rahmenlos.
PASSENGER_WINDOW_ENABLED = _env_flag(
    "HOME_COCKPIT_PASSENGER_WINDOW", default=not _ON_PI
)
PASSENGER_WINDOW_TARGET_X = int(os.environ.get("PASSENGER_WINDOW_X", "1920"))
PASSENGER_WINDOW_TARGET_Y = int(os.environ.get("PASSENGER_WINDOW_Y", "0"))
PASSENGER_WINDOW_WIDTH = int(os.environ.get("PASSENGER_WINDOW_W", "1920"))
PASSENGER_WINDOW_HEIGHT = int(os.environ.get("PASSENGER_WINDOW_H", "1080"))
PASSENGER_WINDOW_BORDERLESS = True
PASSENGER_WINDOW_RETRY_MS = 2000
PASSENGER_WINDOW_MAX_ATTEMPTS = 90
# SimConnect: View-Linking aus + Custom-Camera wählen (Bridge)
CAMERA_LOCK_ENABLED = _env_flag("HOME_COCKPIT_CAMERA_LOCK", default=not _ON_PI)
CAMERA_LOCK_ID = int(os.environ.get("CAMERA_LOCK_ID", "0"))
# Alias → Bridge-CMD (EINFUNK / Kamera)
CAMERA_LOCK_CMD_HOST = os.environ.get("CAMERA_LOCK_CMD_HOST", BRIDGE_CMD_HOST)
CAMERA_LOCK_CMD_PORT = int(os.environ.get("CAMERA_LOCK_CMD_PORT", str(BRIDGE_CMD_PORT)))
CAMERA_LOCK_REAPPLY_S = float(os.environ.get("CAMERA_LOCK_REAPPLY_S", "8.0"))

# =============================================================================
# SimBrief
# =============================================================================
# Default; UI speichert zusätzlich in data/user_settings.json
SIMBRIEF_USERNAME = "DeinUsername"
SIMBRIEF_ENABLED = True
SIMBRIEF_INTERVAL_MS = 5 * 60 * 1000

# =============================================================================
# Sound & TTS
# =============================================================================
SOUND_ENABLED = True
TTS_ENABLED = True
TTS_VOICE_LANGUAGE = "en"
TTS_MASTER_ON = (
    "Welcome aboard. Systems online, PC booting, overhead light activated."
)
TTS_MASTER_OFF = "Systems shutting down. Goodbye, Captain."

# =============================================================================
# TP-Link / Tapo Kamera (RTSP)
# =============================================================================
CAMERA_ENABLED = True
CAMERA_RTSP_URL = "rtsp://admin:PASSWORT@192.168.1.XX:554/stream1"
CAMERA_PREVIEW_FPS = 8


def camera_url_ready() -> bool:
    """True nur wenn RTSP-URL echt konfiguriert ist (kein Platzhalter)."""
    if not CAMERA_ENABLED:
        return False
    url = (CAMERA_RTSP_URL or "").strip()
    if not url.startswith("rtsp://"):
        return False
    bad = ("XX", "PASSWORT", "PASSWORD", "DeinUsername")
    return not any(token in url for token in bad)

# =============================================================================
# Tür-Display
# =============================================================================
DOOR_SAVER_ENABLED = True
DOOR_IDLE_TIMEOUT_MS = 3 * 60 * 1000

# =============================================================================
# Nachtmodus / Auto-Dimming
# =============================================================================
NIGHT_MODE_ENABLED = True
NIGHT_MODE_START_HOUR = 23          # inkl. 23:00
NIGHT_MODE_END_HOUR = 6             # exkl. bis 06:00
NIGHT_MODE_WAKE_SECONDS = 30
NIGHT_MODE_CHECK_MS = 60_000

# =============================================================================
# Fenix / MSFS Tür-Status (UDP vom PC)
# =============================================================================
# Fenix DOME via UDP {"dome_lt":0|1|2} — Listener in modules/fenix_udp.py
FENIX_UDP_ENABLED = True
FENIX_UDP_BIND = "0.0.0.0"
FENIX_UDP_PORT = DOOR_DISPLAY_PORT
FENIX_DOME_LVAR = "L:S_OH_INT_LT_DOME"
FENIX_INT_LT_LVAR = FENIX_DOME_LVAR
# Shelly steuert der UDP-Listener (kein Doppel-Call aus main_window)
FENIX_DOME_CONTROLS_SHELLY = False
FENIX_INT_LT_CONTROLS_SHELLY = False
# Deckenlampe: DOME 0=AUS, DOME 1/2=AN (plus Beacon/Engines Override)
SHELLY_FOLLOW_DOME = True

PC_SHUTDOWN_ENABLED = True
PC_COMMAND_PORT = 37203
PC_SHUTDOWN_DELAY_S = 30

# =============================================================================
# METAR
# =============================================================================
METAR_ICAO = "EDDF"                 # Screensaver-Fallback
METAR_ENABLED = True
METAR_INTERVAL_MS = 10 * 60 * 1000
METAR_AUTO_REFRESH_MINUTES = 10

# =============================================================================
# VATSIM / Online-Netzwerk
# =============================================================================
VATSIM_ENABLED = True
VATSIM_CALLSIGN = ""                # Optional z. B. "DLH123"
VATSIM_INTERVAL_MS = 60 * 1000      # Auto-Refresh Live-ATC

# =============================================================================
# USB Overhead Panel
# =============================================================================
USB_BACKEND = "serial"
USB_BAUDRATE = 115200
USB_LIGHT_ON_TOKEN = "LIGHT:ON"
USB_LIGHT_OFF_TOKEN = "LIGHT:OFF"
EVDEV_DEVICE_MATCH = "Pico"
EVDEV_LIGHT_ON_KEY = 2
EVDEV_LIGHT_OFF_KEY = 3

# =============================================================================
# Timing
# =============================================================================
PING_INTERVAL_MS = 5000
USB_POLL_INTERVAL_MS = 100
SHELLY_TIMEOUT_S = 2.0
SHELLY_POLL_INTERVAL_MS = 15000
SYSTEM_STATS_INTERVAL_MS = 3000      # PiHealthWorker / Tab 6
SIM_CHECK_INTERVAL_MS = 5000
PROCESS_LIST_INTERVAL_MS = 2500
PROCESS_LIST_TOP_N = 8
SHELLY_PING_INTERVAL_MS = 10000

# =============================================================================
# Funk-Presets (FUNK & NOTIZEN)
# =============================================================================
RADIO_SQUAWK_VFR = "7000"
RADIO_SQUAWK_IFR = "2000"
RADIO_FREQ_ATIS = "125.725"
RADIO_FREQ_TWR = "118.100"
RADIO_FREQ_RADAR = "136.250"

# =============================================================================
# Display / Skalierung
# =============================================================================
# Design-Ziel PC/Dev: 1024×600 | Pi DSI-Touch oft 800×480 → COMPACT_UI
WINDOW_WIDTH = 1024
WINDOW_HEIGHT = 600
WINDOW_TITLE = "Home Cockpit"
# Pi: Kiosk Vollbild | PC: Fenster (Override: HOME_COCKPIT_FULLSCREEN=0|1)
FULLSCREEN_MODE = _env_flag("HOME_COCKPIT_FULLSCREEN", default=_ON_PI)
FULLSCREEN = FULLSCREEN_MODE
HIDE_CURSOR = _env_flag("HOME_COCKPIT_HIDE_CURSOR", default=_ON_PI)
# Kompaktes Layout (enge Tabs, kleinere Buttons). Default: an auf dem Pi.
# Override: HOME_COCKPIT_COMPACT=0|1
COMPACT_UI = _env_flag("HOME_COCKPIT_COMPACT", default=_ON_PI)
CPU_TEMP_WARN_C = 70.0
CPU_TEMP_CRIT_C = 80.0
