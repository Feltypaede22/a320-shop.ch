"""QThread-Worker für Netzwerk, Stats, Prozesse, METAR."""

from __future__ import annotations

from PySide6.QtCore import QObject, QThread, Signal, Slot

import config
from modules.metar import fetch_metar, fetch_metar_info
from modules.network import get_local_ipv4, ping_host, wake_on_lan
from modules.processes import kill_process, sample_top_processes
from modules.shelly import ShellyController
from modules.sim_status import check_sim_running
from modules.flight_data import offline_flight_data
from modules.flight_udp import FlightUdpReceiver
from modules.msfs_simconnect import MsfsSimConnectReader
from modules.simbrief import fetch_simbrief_ofp
from modules.status_sync import UdpStatusListener
from modules.discovery import discover_network
from modules.system_info import ping_latency_ms, read_system_stats
from modules.tts_engine import speak_text
from modules.vatsim import fetch_vatsim_snapshot


class NetworkDiscoveryWorker(QObject):
    """
    Auto-Discovery für Shelly + Raspberry Pi (läuft in QThread).
    mDNS/Zeroconf, DNS (.local) und optionaler HTTP-/shelly-Subnet-Scan.
    """

    scan_requested = Signal()
    progress = Signal(str)
    finished_result = Signal(object)  # DiscoveryResult
    error = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._active = True
        self._busy = False
        self.scan_requested.connect(self.scan_once)

    @Slot()
    def scan_once(self) -> None:
        if not self._active or self._busy:
            return
        self._busy = True
        try:
            result = discover_network(
                subnet_hint=str(getattr(config, "DISCOVERY_SUBNET", "") or ""),
                mdns_timeout_s=float(
                    getattr(config, "DISCOVERY_MDNS_TIMEOUT_S", 3.0)
                ),
                http_workers=int(getattr(config, "DISCOVERY_HTTP_WORKERS", 32)),
                http_scan=bool(getattr(config, "DISCOVERY_HTTP_SCAN", True)),
                progress=lambda msg: self.progress.emit(str(msg)),
            )
            self.finished_result.emit(result)
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))
        finally:
            self._busy = False

    def stop(self) -> None:
        self._active = False


class PingWorker(QObject):
    result = Signal(bool)

    def __init__(self, ip: str) -> None:
        super().__init__()
        self.ip = ip
        self._active = True

    @Slot()
    def check_once(self) -> None:
        if not self._active:
            return
        try:
            online = ping_host(self.ip)
        except Exception:  # noqa: BLE001
            online = False
        self.result.emit(online)

    def stop(self) -> None:
        self._active = False


class ShellyWorker(QObject):
    set_light_requested = Signal(bool)
    toggle_requested = Signal()
    refresh_requested = Signal()
    state_changed = Signal(bool)
    error = Signal(str)

    def __init__(self, controller: ShellyController) -> None:
        super().__init__()
        self.controller = controller
        self.set_light_requested.connect(self._set_light)
        self.toggle_requested.connect(self._toggle_light)
        self.refresh_requested.connect(self._refresh_state)

    @Slot(bool)
    def _set_light(self, on: bool) -> None:
        try:
            ok = self.controller.turn(on)
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"Shelly-Fehler: {exc}")
            return
        if ok:
            self.state_changed.emit(on)
        else:
            self.error.emit("Shelly nicht erreichbar")

    @Slot()
    def _refresh_state(self) -> None:
        try:
            state = self.controller.get_state()
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"Shelly-Statusfehler: {exc}")
            return
        if state is None:
            self.error.emit("Shelly offline / keine Antwort")
            return
        self.state_changed.emit(state)

    @Slot()
    def _toggle_light(self) -> None:
        try:
            new_state = self.controller.toggle()
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"Shelly-Fehler: {exc}")
            return
        if new_state is None:
            self.error.emit("Shelly Toggle fehlgeschlagen")
            return
        self.state_changed.emit(new_state)


class WolWorker(QObject):
    wake_requested = Signal()
    sent = Signal(bool)

    def __init__(self, mac: str, ip: str | None = None) -> None:
        super().__init__()
        self.mac = mac
        self.ip = ip
        self.wake_requested.connect(self._wake)

    @Slot()
    def _wake(self) -> None:
        self.sent.emit(wake_on_lan(self.mac, self.ip))


class SystemStatsWorker(QObject):
    """Pi/Desktop Health – CPU/RAM/Temp/Disk (alle ~3 s via Timer)."""

    result = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._active = True
        try:
            import psutil

            psutil.cpu_percent(interval=None)
        except Exception:  # noqa: BLE001
            pass

    @Slot()
    def sample(self) -> None:
        if self._active:
            self.result.emit(read_system_stats())

    def stop(self) -> None:
        self._active = False


# Alias laut Spezifikation
PiHealthWorker = SystemStatsWorker


class SimStatusWorker(QObject):
    """Emit: running(bool), detail(str), kind(str)."""

    result = Signal(bool, str, str)

    def __init__(self) -> None:
        super().__init__()
        self._active = True

    @Slot()
    def check_once(self) -> None:
        if not self._active:
            return
        try:
            running, detail, kind = check_sim_running(
                config.PC_IP,
                config.SIM_PROCESS_NAMES,
                config.SIM_TCP_PORTS,
                enabled=config.SIM_CHECK_ENABLED,
            )
        except Exception as exc:  # noqa: BLE001
            self.result.emit(False, str(exc), "unknown")
            return
        self.result.emit(running, detail, kind)

    def stop(self) -> None:
        self._active = False


class MetarWorker(QObject):
    result = Signal(str)
    error = Signal(str)

    def __init__(self, icao: str) -> None:
        super().__init__()
        self.icao = icao
        self._active = True

    @Slot()
    def fetch_once(self) -> None:
        if not self._active:
            return
        text = fetch_metar(self.icao)
        if text:
            self.result.emit(text)
        else:
            self.error.emit(f"METAR {self.icao} nicht verfügbar")

    def stop(self) -> None:
        self._active = False


class RouteMetarWorker(QObject):
    """METAR für Departure + Arrival (SimBrief-Route)."""

    result = Signal(object, object)  # MetarInfo, MetarInfo

    def __init__(self) -> None:
        super().__init__()
        self.dep = ""
        self.arr = ""
        self._active = True

    @Slot(str, str)
    def set_airports(self, dep: str, arr: str) -> None:
        self.dep = (dep or "").strip().upper()
        self.arr = (arr or "").strip().upper()

    @Slot()
    def fetch_once(self) -> None:
        if not self._active:
            return
        dep_info = fetch_metar_info(self.dep) if self.dep else None
        arr_info = fetch_metar_info(self.arr) if self.arr else None
        self.result.emit(dep_info, arr_info)

    def stop(self) -> None:
        self._active = False


class VatsimWorker(QObject):
    """VATSIM Live-ATC entlang SimBrief-Route (DEP / FIR / ARR)."""

    result = Signal(object)  # VatsimSnapshot

    def __init__(self, callsign: str = "") -> None:
        super().__init__()
        self.callsign = callsign
        self.airports: list[str] = []
        self.fir_codes: list[str] = []
        self._active = True

    @Slot(str)
    def set_callsign(self, callsign: str) -> None:
        self.callsign = callsign or ""

    @Slot(object)
    def set_airports(self, airports: object) -> None:
        if isinstance(airports, (list, tuple)):
            self.airports = [str(a).upper() for a in airports]
        else:
            self.airports = []

    @Slot(object)
    def set_firs(self, firs: object) -> None:
        if isinstance(firs, (list, tuple)):
            self.fir_codes = [str(f).upper()[:4] for f in firs if f]
        else:
            self.fir_codes = []

    @Slot()
    def fetch_once(self) -> None:
        if not self._active:
            return
        snap = fetch_vatsim_snapshot(
            self.airports,
            own_callsign=self.callsign,
            fir_codes=self.fir_codes,
        )
        self.result.emit(snap)

    def stop(self) -> None:
        self._active = False


class LocalIpWorker(QObject):
    result = Signal(str)

    @Slot()
    def fetch_once(self) -> None:
        self.result.emit(get_local_ipv4())


class ProcessListWorker(QObject):
    result = Signal(object)
    kill_done = Signal(bool, str)
    request_kill = Signal(int)

    def __init__(self, top_n: int = 10) -> None:
        super().__init__()
        self.top_n = top_n
        self._active = True
        self.request_kill.connect(self._kill)

    @Slot()
    def sample(self) -> None:
        if not self._active:
            return
        try:
            snap = sample_top_processes(self.top_n)
        except Exception as exc:  # noqa: BLE001
            self.kill_done.emit(False, f"Prozessliste: {exc}")
            return
        self.result.emit(snap)

    @Slot(int)
    def _kill(self, pid: int) -> None:
        ok, msg = kill_process(pid)
        self.kill_done.emit(ok, msg)

    def stop(self) -> None:
        self._active = False


class FlightDataThread(QObject):
    """
    MSFS-Telemetrie im Hintergrund:
      1) frische UDP-Pakete vom PC (Pi-Dashboard)
      2) lokales SimConnect (wenn GUI auf dem MSFS-PC läuft)
      3) Offline-Standby (---), nie blockierend/abstürzend
    """

    updated = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._active = True
        self._udp: FlightUdpReceiver | None = None
        self._sim = MsfsSimConnectReader()
        if getattr(config, "FLIGHT_UDP_LISTEN", True):
            self._udp = FlightUdpReceiver(
                getattr(config, "STATUS_SYNC_BIND", "0.0.0.0"),
                int(getattr(config, "FLIGHT_UDP_PORT", 37202)),
            )
            self._udp.start()

    @Slot()
    def sample(self) -> None:
        if not self._active:
            return
        data = None
        try:
            if self._udp is not None:
                data = self._udp.latest(max_age_s=1.5)
            if data is None:
                data = self._sim.read()
            if data is None:
                data = offline_flight_data()
        except Exception:  # noqa: BLE001
            data = offline_flight_data()
        self.updated.emit(data)

    def stop(self) -> None:
        self._active = False
        if self._udp is not None:
            self._udp.stop()
            self._udp.join(timeout=1.0)
            self._udp = None
        self._sim.close()


class SimBriefWorker(QObject):
    result = Signal(object)
    error = Signal(str)

    def __init__(self, username: str = "") -> None:
        super().__init__()
        self.username = username
        self._active = True

    @Slot(str)
    def set_username(self, username: str) -> None:
        self.username = (username or "").strip()

    @Slot()
    def fetch_once(self) -> None:
        if not self._active:
            return
        try:
            ofp = fetch_simbrief_ofp(self.username)
            self.result.emit(ofp)
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))

    def stop(self) -> None:
        self._active = False


class ShellyPingWorker(QObject):
    result = Signal(object)  # float | None

    def __init__(self, host: str) -> None:
        super().__init__()
        self.host = host
        self._active = True

    @Slot()
    def check_once(self) -> None:
        if not self._active:
            return
        try:
            self.result.emit(ping_latency_ms(self.host))
        except Exception:  # noqa: BLE001
            self.result.emit(None)

    def stop(self) -> None:
        self._active = False


class TtsWorker(QObject):
    """
    TTS im eigenen QThread – Windows: nur PowerShell System.Speech
    (kein pyttsx3). GUI blockiert nie.
    """

    speak_requested = Signal(str)
    finished_utterance = Signal()

    def __init__(self, language: str = "en") -> None:
        super().__init__()
        self.language = language
        self._active = True
        self.speak_requested.connect(self._speak)

    @Slot()
    def prepare(self) -> None:
        """Kurzer Beep beim Thread-Start (Audio-Gerät vorhanden?)."""
        try:
            import winsound

            winsound.Beep(880, 90)
            print("[TTS] Beep-Test OK")
        except Exception as exc:  # noqa: BLE001
            print(f"[TTS] Beep-Test: {exc}")

    @Slot(str)
    def _speak(self, text: str) -> None:
        if not self._active:
            return
        try:
            ok = speak_text(text, language=self.language)
            if not ok:
                print("[TTS] PowerShell Speech fehlgeschlagen")
        except Exception as exc:  # noqa: BLE001
            print(f"[TTS] Worker Fehler abgefangen: {exc}")
        try:
            self.finished_utterance.emit()
        except Exception:  # noqa: BLE001
            pass

    def stop(self) -> None:
        self._active = False


class StatusSyncHub(QObject):
    """
    Läuft im GUI-Thread; UDP-Empfang in eigenem Python-Thread.
    Signale sind thread-sicher (QueuedConnection).
    """

    light_received = Signal(bool, str)   # on, source
    panel_received = Signal(bool)        # connected

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._listener: UdpStatusListener | None = None

    def start(self) -> None:
        if self._listener is not None:
            return
        self._listener = UdpStatusListener(
            bind_host=config.STATUS_SYNC_BIND,
            port=config.STATUS_SYNC_PORT,
            on_message=self._on_message,
        )
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener.join(timeout=1.5)
            self._listener = None

    def _on_message(self, msg: dict) -> None:
        msg_type = msg.get("type")
        if msg_type == "light":
            on = bool(msg.get("on"))
            source = str(msg.get("source") or "remote")
            self.light_received.emit(on, source)
        elif msg_type == "panel":
            self.panel_received.emit(bool(msg.get("connected")))


def start_worker(worker: QObject) -> QThread:
    thread = QThread()
    worker.moveToThread(thread)
    thread.start()
    return thread


def stop_worker(worker: QObject | None, thread: QThread | None, timeout_ms: int = 3000) -> None:
    """Worker sauber stoppen – verhindert 'QThread: Destroyed while still running'."""
    if worker is None or thread is None:
        return
    try:
        if hasattr(worker, "stop"):
            worker.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        thread.quit()
        if not thread.wait(timeout_ms):
            thread.terminate()
            thread.wait(1000)
    except Exception:  # noqa: BLE001
        pass
