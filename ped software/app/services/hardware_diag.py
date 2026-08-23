"""Hardware-Diagnose — exklusive COM-Session, Backlight/LED-Test ohne Fenix Bridge."""
from __future__ import annotations

import threading
from dataclasses import dataclass
import json
import time

from PySide6.QtCore import QObject, QTimer, Signal

from app.services.feltypaede_ecam_protocol import mask_to_led_command
from app.services.maq_cpt_door_protocol import build_cpt_door_command
from app.services.maq_rmp_protocol import build_rmp_sr_command
from app.services.serial_devices import (
    acquire_port_ownership,
    mark_com_port_externally_busy,
    native_open_precheck,
    prepare_port_for_hardware_diag,
    probe_panel_identity,
    release_port_ownership,
    safe_close_serial,
)

_HW_DIAG_OWNER = "hardware_diag"

try:
    import serial
except ImportError:
    serial = None  # type: ignore

_FELTYPAEDE = frozenset({"PED-ECAM-SW", "PED-ENG-START", "FLOOD-LT", "ACP"})
ACP_BACKLIGHT_SR_MASK = 0x7F
ACP_ANNU_SR_BITS = 24


def _is_hyd_fuel_panel(panel: str) -> bool:
    norm = (panel or "").strip().upper().replace("-", " ")
    return norm.startswith("HYD FUEL")


@dataclass
class HwDiagSession:
    port: str
    panel: str
    description: str = ""
    handle: object = None
    led1: int = 0
    led2: int = 0
    bl: int = 0
    buffer: str = ""
    connected_at: float = 0.0
    last_rx_at: float = 0.0
    last_probe_at: float = 0.0
    no_rx_reported: bool = False


def build_acp_output(
    *,
    led1: int = 0,
    led2: int = 0,
    bl: int = 0,
    an: int | None = None,
) -> str:
    from app.services.feltypaede_ecam_protocol import byte_to_bin8

    bl_val = max(0, min(255, int(bl)))
    an_val = bl_val if an is None else max(0, min(255, int(an)))
    return (
        f"LED1:{byte_to_bin8(led1 & 0xFF)};"
        f"LED2:{byte_to_bin8(led2 & 0xFF)};"
        f"LED3:00000000;"
        f"LED4:00000000;"
        f"BL:{bl_val};"
        f"AN:{an_val};"
    )


def build_hw_output(
    panel: str,
    *,
    led1: int = 0,
    led2: int = 0,
    bl: int = 0,
    sr_mask: int | None = None,
) -> str:
    """Panel-spezifisches Ausgabe-Kommando bauen."""
    panel = (panel or "").strip().upper()
    bl_val = max(0, min(255, int(bl)))
    if _is_hyd_fuel_panel(panel):
        mask = sr_mask if sr_mask is not None else ((led1 & 0xFF) | ((led2 & 0xFF) << 8))
        return (
            f'{{"sr":{int(mask) & 0xFFFFFFFF}}}\n'
            f'{{"device":"Backlight Brt","state":{bl_val}}}\n'
            f'{{"device":"Annunciator Brt","state":{bl_val}}}\n'
        )
    if panel == "ACP":
        if sr_mask is not None:
            mask = int(sr_mask)
            return build_acp_output(
                led1=mask & 0xFF,
                led2=(mask >> 8) & 0xFF,
                bl=bl_val,
                an=bl_val,
            )
        return build_acp_output(led1=led1, led2=led2, bl=bl_val, an=bl_val)
    if panel == "CPT-DOOR":
        return build_cpt_door_command(led1=led1 & 0xFF, led2=0, bl=bl_val)
    if panel in _FELTYPAEDE:
        mask = sr_mask if sr_mask is not None else (led1 & 0xFF)
        return mask_to_led_command(mask, bl=bl_val, an=bl_val) + "\n"
    if panel == "RMP":
        mask = sr_mask if sr_mask is not None else (led1 & 0xFF)
        return build_rmp_sr_command(mask & 0xFFFF)
    mask = sr_mask if sr_mask is not None else (led1 & 0xFF)
    return f'{{"sr":{mask & 0xFF}}}\n'


class HardwareDiagService(QObject):
    """Exklusiver Hardware-Test — Bridge muss gestoppt sein."""

    log = Signal(str, str)  # message, level
    session_changed = Signal()
    rx_line = Signal(str, str)  # port, line

    def __init__(self, parent=None, *, bridge_running_cb=None) -> None:
        super().__init__(parent)
        self._sessions: dict[str, HwDiagSession] = {}
        self._lock = threading.Lock()
        self._bridge_running_cb = bridge_running_cb or (lambda: False)
        self._walk_timer = QTimer(self)
        self._walk_timer.timeout.connect(self._walk_tick)
        self._walk_bit = 0
        self._walk_bl = 255
        self._walk_interval_ms = 50
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(40)
        self._poll_timer.timeout.connect(self._poll_rx)

    @property
    def sessions(self) -> list[HwDiagSession]:
        with self._lock:
            return list(self._sessions.values())

    def is_connected(self, port: str) -> bool:
        return port.strip().upper() in self._sessions

    def _bridge_running(self) -> bool:
        try:
            return bool(self._bridge_running_cb())
        except Exception:
            return False

    def connect_port(
        self,
        port_name: str,
        *,
        panel_hint: str = "",
        description: str = "",
    ) -> tuple[bool, str]:
        if serial is None:
            return False, "pyserial fehlt"
        port = port_name.strip().upper()
        if not port:
            return False, "Kein COM-Port"
        if port in self._sessions:
            return True, f"{port} bereits verbunden"
        if self._bridge_running():
            self.log.emit(
                f"{port}: Fenix Connect läuft noch — HW-Diag versucht trotzdem den Port zu übernehmen.",
                "warn",
            )

        hint = (panel_hint or "").strip().upper()
        identity = None
        if not hint:
            identity = probe_panel_identity(port, timeout=0.3)
        panel = hint or (identity.panel if identity else "") or "?"
        handle = None
        is_hyd_fuel = _is_hyd_fuel_panel(panel)
        deadline = time.monotonic() + 2.0
        last_error = f"{port} nicht verfügbar"
        while True:
            access = prepare_port_for_hardware_diag(port)
            if access.status != "available":
                last_error = access.message or f"{port} nicht verfügbar"
                if time.monotonic() >= deadline:
                    return False, last_error
                time.sleep(0.12)
                continue

            owner_ok, owner_msg = acquire_port_ownership(
                port,
                _HW_DIAG_OWNER,
                force=True,
            )
            if not owner_ok:
                last_error = owner_msg or f"{port} blockiert"
                if time.monotonic() >= deadline:
                    return False, last_error
                time.sleep(0.12)
                continue

            try:
                # allow_owner: Ownership schon gesetzt — sonst blockiert der
                # Precheck den eigenen Diag-Owner und kein Panel öffnet.
                blocked = native_open_precheck(port, allow_owner=_HW_DIAG_OWNER)
                if blocked is not None:
                    last_error = blocked.message or f"{port} belegt"
                    release_port_ownership(port, _HW_DIAG_OWNER, quarantine_ms=0)
                    if time.monotonic() >= deadline:
                        return False, last_error
                    time.sleep(0.12)
                    continue
                handle = serial.Serial()
                handle.port = port
                handle.baudrate = 115200
                handle.timeout = 0.05
                handle.dsrdtr = False
                handle.rtscts = False
                # Pico-CDC (Hyd Fuel) kann DTR/RTS für aktive Datenübertragung verlangen.
                # Andere Panels behalten das bisherige Verhalten (kein DTR-Trigger).
                handle.dtr = bool(is_hyd_fuel)
                handle.open()
                try:
                    handle.rts = bool(is_hyd_fuel)
                except Exception:
                    pass
                handle.reset_input_buffer()
                if _is_hyd_fuel_panel(panel):
                    handle.write(b'{"probe":1}\n')
                    handle.write(b"REQ;\nVER;\n")
                else:
                    handle.write(b"REQ;\nVER;\n")
                handle.flush()
                break
            except Exception as exc:
                if isinstance(exc, PermissionError) or "Zugriff" in str(exc) or "denied" in str(exc).lower():
                    mark_com_port_externally_busy(port)
                last_error = f"{port}: {exc}"
                release_port_ownership(port, _HW_DIAG_OWNER, quarantine_ms=0)
                safe_close_serial(handle)
                handle = None
                if time.monotonic() >= deadline:
                    return False, last_error
                time.sleep(0.12)
                continue

        session = HwDiagSession(
            port=port,
            panel=panel,
            description=description,
            handle=handle,
            connected_at=time.monotonic(),
            last_rx_at=time.monotonic(),
            last_probe_at=time.monotonic(),
        )
        with self._lock:
            self._sessions[port] = session
        if not self._poll_timer.isActive():
            self._poll_timer.start()
        self.log.emit(
            f"Verbunden: {port} → {panel}"
            + (f" SN:{identity.hardware_sn}" if identity and identity.hardware_sn else ""),
            "ok",
        )
        # Sofortige Bootstrap-Abfrage (hilft bei Pico-CDC, wenn IDENT/READY
        # während Port-Öffnung verloren ging).
        try:
            end = time.monotonic() + 0.35
            while time.monotonic() < end:
                waiting = int(getattr(handle, "in_waiting", 0) or 0)
                if waiting <= 0:
                    time.sleep(0.02)
                    continue
                chunk = handle.read(waiting).decode("utf-8", errors="replace")
                if not chunk:
                    continue
                session.last_rx_at = time.monotonic()
                session.no_rx_reported = False
                session.buffer += chunk
                while "\n" in session.buffer:
                    line, session.buffer = session.buffer.split("\n", 1)
                    line = line.strip()
                    if not line:
                        continue
                    self.rx_line.emit(port, line)
        except Exception:
            pass
        self.session_changed.emit()
        return True, f"OK {port} ({panel})"

    def disconnect_port(self, port_name: str) -> None:
        port = port_name.strip().upper()
        with self._lock:
            session = self._sessions.pop(port, None)
        if session is None:
            return
        try:
            off = build_hw_output(session.panel, led1=0, bl=0).encode("utf-8")
            if session.handle and getattr(session.handle, "is_open", False):
                session.handle.write(off)
                session.handle.flush()
        except Exception:
            pass
        safe_close_serial(session.handle)
        release_port_ownership(port, _HW_DIAG_OWNER, quarantine_ms=0)
        self.log.emit(f"Getrennt: {port}", "info")
        self.session_changed.emit()
        if not self._sessions:
            self._poll_timer.stop()
            self.stop_walk()

    def disconnect_all(self) -> None:
        for port in list(self._sessions.keys()):
            self.disconnect_port(port)

    def send_output(
        self,
        port_name: str,
        *,
        led1: int | None = None,
        led2: int | None = None,
        bl: int | None = None,
        sr_mask: int | None = None,
    ) -> bool:
        port = port_name.strip().upper()
        with self._lock:
            session = self._sessions.get(port)
        if session is None or session.handle is None:
            return False
        if led1 is not None:
            session.led1 = led1 & 0xFF
        if led2 is not None:
            session.led2 = led2 & 0xFF
        if bl is not None:
            session.bl = max(0, min(255, int(bl)))
        payload = build_hw_output(
            session.panel,
            led1=session.led1,
            led2=session.led2,
            bl=session.bl,
            sr_mask=sr_mask,
        )
        try:
            session.handle.write(payload.encode("utf-8"))
            session.handle.flush()
            self.log.emit(f"TX {port}: {payload.strip()}", "info")
            return True
        except Exception as exc:
            self.log.emit(f"TX {port} Fehler: {exc}", "error")
            return False

    def backlight_on(self, port_name: str, bl: int = 255) -> None:
        port = port_name.strip().upper()
        with self._lock:
            session = self._sessions.get(port)
        if session is None:
            return
        if session.panel == "CPT-DOOR":
            from app.services.maq_cpt_door_protocol import cpt_door_bl_all_panels_mask

            self.send_output(port, led1=cpt_door_bl_all_panels_mask(), bl=bl)
        elif session.panel == "ACP":
            self.send_output(
                port,
                sr_mask=ACP_BACKLIGHT_SR_MASK,
                bl=bl,
            )
        elif _is_hyd_fuel_panel(session.panel):
            self.send_output(port, sr_mask=0xFFFFFFFF, bl=bl)
        elif session.panel in _FELTYPAEDE:
            self.send_output(port, led1=0xFF, bl=bl)
        elif session.panel == "RMP":
            self.send_output(port, led1=0xFF, bl=bl)
        else:
            self.send_output(port, led1=0xFF, bl=bl)

    def backlight_off(self, port_name: str) -> None:
        port = port_name.strip().upper()
        with self._lock:
            session = self._sessions.get(port)
        if session and session.panel == "ACP":
            self.send_output(port, sr_mask=0, bl=0)
            return
        self.send_output(port_name, led1=0, led2=0, bl=0, sr_mask=0)

    def all_backlight_on(self, bl: int = 255) -> None:
        for session in self.sessions:
            self.backlight_on(session.port, bl=bl)

    def all_backlight_off(self) -> None:
        for session in self.sessions:
            self.backlight_off(session.port)

    def start_walk(self, interval_ms: int, bl: int = 255) -> None:
        if not self._sessions:
            self.log.emit("Walk: kein Panel verbunden", "warn")
            return
        self._walk_interval_ms = max(0, min(100, int(interval_ms)))
        self._walk_bl = max(0, min(255, int(bl)))
        self._walk_bit = 0
        self._walk_timer.start(max(1, self._walk_interval_ms))
        self.log.emit(
            f"LED-Walk gestartet — Intervall {self._walk_interval_ms} ms, BL={self._walk_bl}",
            "ok",
        )

    def stop_walk(self) -> None:
        self._walk_timer.stop()
        for session in self.sessions:
            self.backlight_off(session.port)
        self.log.emit("LED-Walk gestoppt", "info")

    def _walk_tick(self) -> None:
        bit_val = 1 << (self._walk_bit % 8)
        self._walk_bit += 1
        for session in self.sessions:
            if session.panel == "ACP":
                annu_bit = (self._walk_bit - 1) % ACP_ANNU_SR_BITS
                led1 = ACP_BACKLIGHT_SR_MASK
                led2 = 0
                if annu_bit < 8:
                    if annu_bit >= 7:
                        led1 |= 1 << annu_bit
                else:
                    led1 = ACP_BACKLIGHT_SR_MASK
                    led2 = 1 << (annu_bit - 8)
                self.send_output(
                    session.port,
                    sr_mask=led1 | (led2 << 8),
                    bl=self._walk_bl,
                )
                continue
            if _is_hyd_fuel_panel(session.panel):
                hyd_bit = (self._walk_bit - 1) % 32
                self.send_output(session.port, sr_mask=(1 << hyd_bit), bl=self._walk_bl)
                continue
            self.send_output(session.port, led1=bit_val, bl=self._walk_bl)

    def _poll_rx(self) -> None:
        with self._lock:
            items = list(self._sessions.items())
        for port, session in items:
            handle = session.handle
            if handle is None or not getattr(handle, "is_open", False):
                continue
            try:
                waiting = handle.in_waiting
                if not waiting:
                    if _is_hyd_fuel_panel(session.panel):
                        now = time.monotonic()
                        # Keepalive/Probe für Hyd Fuel: erzwingt READY/IDENT falls
                        # Firmware nur sporadisch von sich aus sendet.
                        if (
                            (now - session.last_probe_at >= 1.2)
                            and (now - session.last_rx_at >= 1.2)
                        ):
                            try:
                                handle.write(b'{"probe":1}\n')
                                handle.write(b"REQ;\nVER;\n")
                                handle.flush()
                                session.last_probe_at = now
                            except Exception:
                                pass
                        if (not session.no_rx_reported) and (now - session.last_rx_at >= 4.0):
                            session.no_rx_reported = True
                            self.log.emit(
                                f"{port}: keine RX-Daten vom Panel seit Connect "
                                "(Probe läuft) — USB-Kabel/Pico-CDC prüfen.",
                                "warn",
                            )
                    continue
                chunk = handle.read(waiting).decode("utf-8", errors="replace")
            except Exception:
                continue
            if not chunk:
                continue
            session.last_rx_at = time.monotonic()
            session.no_rx_reported = False
            session.buffer += chunk
            while "\n" in session.buffer:
                line, session.buffer = session.buffer.split("\n", 1)
                line = line.strip()
                if not line:
                    continue
                if line.startswith("IDENT:"):
                    ident = line.split(":", 1)[1].split(",", 1)[0].strip()
                    if ident and session.panel != ident:
                        session.panel = ident
                        self.session_changed.emit()
                elif '"panel"' in line and line.startswith("{"):
                    try:
                        payload = json.loads(line)
                        ident = str(payload.get("panel", "")).strip()
                        if ident and session.panel != ident:
                            session.panel = ident
                            self.session_changed.emit()
                    except Exception:
                        pass
                self.rx_line.emit(port, line)
