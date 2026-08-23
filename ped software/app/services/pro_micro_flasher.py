from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from app.runtime_paths import pcbs_json_path
from app.services.firmware_updater import FirmwareUpdater


RESTART_TO_APP_HINT = (
    "USB-Kabel 5 Sekunden abziehen und wieder einstecken "
    "(PED-ECAM-Pro-Micro hat meist keinen Reset-Knopf), dann „Aktualisieren“."
)

FLASH_BOOTLOADER_HINT = (
    "Bootloader ohne Reset-Taste: einfach erneut „Flashen“ — die App wechselt "
    "automatisch per USB in den Bootloader. "
    "Optional: RST-Lötpad kurz mit GND verbinden (zwei kleine Pads am USB)."
)


@dataclass
class ProMicroDeviceInfo:
    serial_port: str
    description: str = ""
    vid: int | None = None
    pid: int | None = None


@dataclass
class ResetPortInfo:
    serial_port: str
    description: str = ""
    mode: str = ""
    usb_identity: str = ""


@dataclass
class PreflightResult:
    ok: bool
    message: str


@dataclass(frozen=True)
class FirmwareProfile:
    key: str
    label: str
    project_dir: str | None = None
    hex_name: str = "v2.0.hex"
    desktop_hex: str = ""


PRO_MICRO_VID_PIDS = {
    (0x2341, 0x0037),
    (0x2341, 0x8037),
    (0x2341, 0x8036),
    (0x2341, 0x0036),
    (0x1B4F, 0x9205),
    (0x1B4F, 0x9206),
}

PRO_MICRO_BOOTLOADER_VID_PIDS = {
    (0x2341, 0x0036),
    (0x2341, 0x0037),
    (0x2341, 0x8036),
    (0x2341, 0x8037),
    # SparkFun / Caterina Pro Micro (5V / 3.3V Bootloader)
    (0x1B4F, 0x9203),
    (0x1B4F, 0x9207),
}

PRO_MICRO_APPLICATION_PIDS = {
    (0x2341, 0x8036),
    (0x2341, 0x0036),
    (0x1B4F, 0x9205),
    # Viele SparkFun-Boards laufen mit 0x9206 im Application-Modus.
    (0x1B4F, 0x9206),
}

PRO_MICRO_BOOTLOADER_ONLY_PIDS = {
    (0x2341, 0x0037),
    (0x2341, 0x8037),
    (0x1B4F, 0x9203),
    (0x1B4F, 0x9207),
}

FIRMWARE_PROFILES: dict[str, FirmwareProfile] = {
    "rmp": FirmwareProfile(
        key="rmp",
        label="Captain RMP",
        project_dir="firmware-rmp",
    ),
    "rmp_fo": FirmwareProfile(
        key="rmp_fo",
        label="First Officer RMP",
        project_dir="firmware-rmp",
    ),
    "acp": FirmwareProfile(
        key="acp",
        label="Captain ACP",
        project_dir="firmware-acp",
    ),
    "acp_fo": FirmwareProfile(
        key="acp_fo",
        label="First Officer ACP",
        project_dir="firmware-acp",
    ),
    "tcas": FirmwareProfile(
        key="tcas",
        label="TCAS",
        project_dir="firmware-tcas",
        hex_name="1.0.hex",
    ),
    "wxr": FirmwareProfile(
        key="wxr",
        label="WXR",
        project_dir="firmware-wxr",
    ),
    "ecam": FirmwareProfile(
        key="ecam",
        label="ECAM",
        project_dir="firmware-ecam",
        hex_name="PED-ECAM-SW.hex",
    ),
    "speed_brake": FirmwareProfile(
        key="speed_brake",
        label="Speed Brake",
        project_dir="firmware-speed-brake",
    ),
    "flood_lt": FirmwareProfile(
        key="flood_lt",
        label="FLOOD/INTEG LT",
        project_dir="firmware-flood-lt",
    ),
    "cpt_door": FirmwareProfile(
        key="cpt_door",
        label="CPT DOOR",
        project_dir="firmware-cpt-door-test",
    ),
    "blank_promicro": FirmwareProfile(
        key="blank_promicro",
        label="Blank Pro Micro",
        project_dir="firmware-blank-promicro",
        hex_name="blank.hex",
    ),
    "accu_press": FirmwareProfile(
        key="accu_press",
        label="MIP ACCU PRESS",
        project_dir="firmware-accu-press",
        hex_name="ACCU_PRESS.hex",
    ),
    # Feltypaede-basierter MIP-Stack (gleiche Firmware-Basis wie andere Panels).
    "chrono": FirmwareProfile(
        key="chrono",
        label="Chrono",
        project_dir="firmware-ecam",
        hex_name="PED-ECAM-SW.hex",
    ),
    "autobrake": FirmwareProfile(
        key="autobrake",
        label="Autobrake",
        project_dir="firmware-ecam",
        hex_name="PED-ECAM-SW.hex",
    ),
    "ohp_air_cond": FirmwareProfile(
        key="ohp_air_cond",
        label="OHP AIR COND",
        # Relativ zum ped-software Root (nicht firmware/)
        project_dir="firmware/firmware-air-cond",
    ),
    "ohp_light": FirmwareProfile(
        key="ohp_light",
        label="OHP LIGHT",
        project_dir="firmware/firmware-ohp-light",
    ),
}


PROFILE_MODULE_NAMES: dict[str, str] = {
    "rmp": "RMP",
    "rmp_fo": "RMP-FO",
    "acp": "ACP",
    "acp_fo": "ACP-FO",
    "tcas": "ATC-TCAS",
    "wxr": "PED-WXR",
    "ecam": "PED-ECAM-SW",
    "speed_brake": "SPEED-BRAKE",
    "flood_lt": "FLOOD-LT",
    "cpt_door": "CPT-DOOR",
    "accu_press": "MIP-HYD-PRS",
    "chrono": "Chrono",
    "autobrake": "Autobrake",
    "ohp_air_cond": "OHP-AIR-COND",
    "ohp_light": "OHP-LIGHT",
}

_ECAM_VARIANT_HEADERS: dict[str, tuple[str, str]] = {
    "ecam": ("PED-ECAM-SW", "ECAM-"),
    "chrono": ("Chrono", "CHRONO-"),
    "autobrake": ("Autobrake", "AUTOBRAKE-"),
}


class ProMicroFlasher:
    def __init__(self, project_root: str | Path | None = None) -> None:
        if project_root is None:
            from app.services.app_runtime import project_root as default_root

            project_root = default_root()
        self._project_root = Path(project_root)
        self._cancel_requested = False
        self._active_proc: subprocess.Popen[str] | None = None

    def _resolve_project_subdir(self, rel: str) -> Path:
        """Projektordner — z. B. firmware/firmware-rmp oder legacy firmware-rmp."""
        rel = (rel or "").replace("\\", "/").strip("/")
        candidates: list[Path] = []
        if rel:
            candidates.append(self._project_root / rel)
            if not rel.startswith("firmware/"):
                candidates.append(self._project_root / "firmware" / rel)
        for path in candidates:
            if path.is_dir():
                return path
        return candidates[0] if candidates else self._project_root

    def request_cancel(self) -> None:
        self._cancel_requested = True
        proc = self._active_proc
        if proc is not None and proc.poll() is None:
            proc.kill()

    @property
    def platformio_available(self) -> bool:
        return self._platformio_check()

    def module_name_for_profile(self, profile_key: str) -> str | None:
        return PROFILE_MODULE_NAMES.get(profile_key)

    def profiles(self) -> list[FirmwareProfile]:
        return list(FIRMWARE_PROFILES.values())

    def firmware_version_for_profile(self, profile_key: str) -> str:
        profile = FIRMWARE_PROFILES.get(profile_key)
        if profile is None or not profile.project_dir:
            return ""
        header = self._resolve_project_subdir(profile.project_dir) / "include" / "hardware_config.h"
        if not header.exists():
            return ""
        try:
            text = header.read_text(encoding="utf-8")
        except OSError:
            return ""
        match = re.search(r'#define\s+FW_VERSION\s+"([^"]+)"', text)
        return match.group(1).strip() if match else ""

    def firmware_status_label(self, profile_key: str, firmware_path: Path) -> str:
        try:
            mtime = firmware_path.stat().st_mtime
            stamp = time.strftime("%d.%m.%Y %H:%M", time.localtime(mtime))
        except OSError:
            stamp = "?"
        fw = self.firmware_version_for_profile(profile_key)
        version = f" v{fw}" if fw else ""
        suffix = firmware_path.suffix.lower()
        if suffix in {".ino", ".cpp", ".c"}:
            return (
                f"Quellcode{version}: {firmware_path.name} — "
                f"geändert {stamp} (wird beim Flashen gebaut)"
            )
        return f"Firmware{version}: {firmware_path.name} — gebaut {stamp}"

    @staticmethod
    def is_source_file(path: Path | str) -> bool:
        return Path(path).suffix.lower() in {".ino", ".cpp", ".c"}

    def resolve_firmware_path(self, profile_key: str) -> Path | None:
        profile = FIRMWARE_PROFILES.get(profile_key)
        if profile is None:
            return None

        if profile_key == "ecam":
            for ecam_hex in (
                self._resolve_project_subdir("firmware-ecam") / "PED-ECAM-SW.hex",
                self._project_root / "firmware-ecam" / "PED-ECAM-SW.hex",
            ):
                if ecam_hex.exists():
                    return ecam_hex

        if profile_key == "wxr":
            for wxr_hex in (
                self._resolve_project_subdir("firmware-wxr") / "PED-WXR.hex",
                self._project_root / "firmware-wxr" / "PED-WXR.hex",
            ):
                if wxr_hex.exists():
                    return wxr_hex

        updater = FirmwareUpdater(self._project_root)
        cached = updater.resolve_firmware_path(profile.label)
        if cached and cached.exists():
            return cached

        if profile.project_dir:
            firmware_dir = self._resolve_project_subdir(profile.project_dir)
            built = (
                firmware_dir
                / ".pio"
                / "build"
                / "promicro16"
                / "firmware.hex"
            )
            if built.exists():
                return built
            named_hex = firmware_dir / profile.hex_name
            if named_hex.exists():
                return named_hex

        if profile_key in ("acp", "tcas", "wxr"):
            firmware_dir = self._resolve_project_subdir(profile.project_dir or "")
            candidates = [
                firmware_dir / profile.hex_name,
                Path(profile.desktop_hex) if profile.desktop_hex else None,
            ]
            for candidate in candidates:
                if candidate and candidate.exists():
                    return candidate
        return None

    def resolve_source_path(self, profile_key: str) -> Path | None:
        """Standard-Quellcode pro Panel (.ino oder src/main.cpp)."""
        profile = FIRMWARE_PROFILES.get(profile_key)
        if profile is None or not profile.project_dir:
            return None
        firmware_dir = self.firmware_project_dir(profile_key)
        if not firmware_dir.is_dir():
            return None

        src_dir = self._read_pio_src_dir(firmware_dir)
        if src_dir:
            sketch_dir = firmware_dir / src_dir
            if sketch_dir.is_dir():
                ino = self._find_sketch_ino(sketch_dir)
                if ino is not None:
                    return ino

        for sub in sorted(firmware_dir.iterdir()):
            if (
                not sub.is_dir()
                or sub.name.startswith(".")
                or sub.name in {"src", "include", ".pio"}
            ):
                continue
            ino = sub / f"{sub.name}.ino"
            if ino.is_file():
                return ino

        main_cpp = firmware_dir / "src" / "main.cpp"
        return main_cpp if main_cpp.is_file() else None

    def default_firmware_display_path(self, profile_key: str) -> Path:
        """Pfad für UI — Quellcode bevorzugt, sonst gebaute Firmware."""
        source = self.resolve_source_path(profile_key)
        if source is not None:
            return source
        resolved = self.resolve_firmware_path(profile_key)
        if resolved:
            return resolved
        profile = FIRMWARE_PROFILES[profile_key]
        return self._resolve_project_subdir(profile.project_dir or "firmware-acp") / profile.hex_name

    def default_firmware_path(self, profile_key: str = "rmp") -> Path:
        return self.default_firmware_display_path(profile_key)

    def firmware_project_dir(self, profile_key: str = "rmp") -> Path:
        profile = FIRMWARE_PROFILES[profile_key]
        return self._resolve_project_subdir(profile.project_dir or "firmware-rmp")

    def detect_devices(self) -> list[ProMicroDeviceInfo]:
        from app.services.serial_devices import diagnose_com_ports, list_serial_ports

        devices: list[ProMicroDeviceInfo] = []
        seen: set[str] = set()
        for port in list_serial_ports():
            if port.controller not in {"pro_micro", "generic"}:
                continue
            if port.port in seen:
                continue
            seen.add(port.port)
            devices.append(
                ProMicroDeviceInfo(
                    serial_port=port.port,
                    description=port.description,
                    vid=port.vid,
                    pid=port.pid,
                )
            )

        if devices:
            return devices

        try:
            from serial.tools import list_ports
        except ImportError:
            return devices

        for entry in list_ports.comports():
            port_name = entry.device or ""
            if not port_name or port_name in seen:
                continue
            vid = getattr(entry, "vid", None)
            pid = getattr(entry, "pid", None)
            if vid is None and pid is None:
                continue
            hwid = entry.hwid or ""
            description = entry.description or ""
            if "ACPI" in hwid.upper() or "PNP0501" in hwid.upper():
                continue
            if (vid, pid) not in PRO_MICRO_VID_PIDS and (vid, pid) not in PRO_MICRO_BOOTLOADER_VID_PIDS:
                if vid not in (0x2341, 0x1B4F):
                    continue
            seen.add(port_name)
            devices.append(
                ProMicroDeviceInfo(
                    serial_port=port_name,
                    description=description,
                    vid=vid,
                    pid=pid,
                )
            )
        return devices

    def usb_identity_for_port(self, serial_port: str) -> str:
        return self._port_usb_serial(serial_port)

    def detect_reset_ports(self) -> list[ResetPortInfo]:
        """Wie detect_devices(), aber inkl. Modus (Bootloader/App) und USB-Identität —
        wird von der "Reset"-Werkzeugleiste (FirmwareToolsTab) benötigt."""
        from app.services.serial_devices import pro_micro_port_mode

        results: list[ResetPortInfo] = []
        for device in self.detect_devices():
            try:
                mode = pro_micro_port_mode(device.serial_port, fast=True)
            except Exception:
                mode = ""
            results.append(
                ResetPortInfo(
                    serial_port=device.serial_port,
                    description=device.description,
                    mode=mode,
                    usb_identity=self._port_usb_serial(device.serial_port),
                )
            )
        return results

    def preflight_flash(self, profile_key: str, serial_port: str) -> PreflightResult:
        """Prüft vor dem Flashen, ob COM-Port/Panel-Auswahl plausibel zusammenpassen."""
        profile = FIRMWARE_PROFILES.get(profile_key)
        label = profile.label if profile else profile_key
        if not serial_port.strip():
            return PreflightResult(False, "Bitte einen COM-Port auswählen.")

        ok_target, target_msg = self.check_flash_target(profile_key, serial_port)
        if not ok_target:
            return PreflightResult(False, target_msg)

        if profile and profile.project_dir:
            firmware_dir = self.firmware_project_dir(profile_key)
            has_pio = (firmware_dir / "platformio.ini").exists()
            if has_pio and not self.platformio_available:
                return PreflightResult(
                    False,
                    "PlatformIO nicht gefunden.\nInstalliere mit: pip install platformio",
                )

        port, mode = self.find_pro_micro_port(serial_port)
        if not port:
            return PreflightResult(
                True,
                f"{label}: kein Pro Micro auf {serial_port} erkannt — Flash-Versuch "
                "wechselt automatisch per USB in den Bootloader.",
            )
        if mode == "bootloader":
            return PreflightResult(
                True, f"{label}: {port} im Bootloader — bereit zum Flashen."
            )
        return PreflightResult(
            True, f"{label}: {port} erkannt (Firmware aktiv) — bereit zum Flashen."
        )

    def double_reset_to_bootloader(self, serial_port: str) -> tuple[bool, str]:
        """Manueller Bootloader-Wechsel (z. B. für "Board leer flashen")."""
        if not serial_port.strip():
            return False, "Bitte einen COM-Port auswählen."
        usb_serial = self._port_usb_serial(serial_port)
        bootloader_port = self._enter_bootloader(serial_port)
        port, mode = self._scan_pro_micro_state(usb_serial, bootloader_port)
        if mode == "bootloader" and port:
            return True, f"Bootloader aktiv auf {port} — jetzt innerhalb ~8s flashen."
        if bootloader_port and bootloader_port != serial_port:
            return True, f"Bootloader aktiv auf {bootloader_port} — jetzt flashen."
        return False, (
            f"Bootloader auf {serial_port} nicht erkannt. {RESTART_TO_APP_HINT}"
        )

    def clear_port_assignment(self, serial_port: str) -> tuple[bool, str]:
        """Entfernt die COM-Port-Zuordnung eines Boards aus data/pcbs.json."""
        port_key = serial_port.strip().upper()
        if not port_key:
            return False, "Bitte einen COM-Port auswählen."
        path = pcbs_json_path()
        if not path.is_file():
            return False, f"pcbs.json nicht gefunden: {path}"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return False, f"pcbs.json konnte nicht gelesen werden: {exc}"

        changed: list[str] = []
        for board in payload.get("boards", []):
            if not isinstance(board, dict):
                continue
            touched = False
            for key in ("serial_port", "last_serial_port"):
                if str(board.get(key) or "").strip().upper() == port_key:
                    board[key] = ""
                    touched = True
            if touched:
                board["usb_connected"] = False
                board["usb_serial"] = ""
                changed.append(str(board.get("name") or board.get("module_name") or "?"))

        if not changed:
            return True, f"{serial_port}: keine Zuordnung in pcbs.json gefunden."
        try:
            path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except OSError as exc:
            return False, f"pcbs.json konnte nicht geschrieben werden: {exc}"
        return True, f"{serial_port}: Zuordnung entfernt ({', '.join(changed)})."

    def missing_device_hint(self) -> str:
        from app.services.serial_devices import diagnose_com_ports

        port, mode = self.find_pro_micro_port()
        if port and mode == "bootloader":
            return (
                f"Pro Micro auf {port} noch im Bootloader (Flash-Modus). "
                f"{RESTART_TO_APP_HINT}"
            )
        if port and mode == "application":
            return (
                f"Pro Micro auf {port} sichtbar, Firmware antwortet nicht. "
                "Erneut flashen oder USB kurz abziehen und einstecken."
            )

        _lines, summary = diagnose_com_ports()
        return (
            f"{summary} "
            "USB-Kabel/Stecker prüfen, anderen USB-Port testen. "
            f"{RESTART_TO_APP_HINT} "
            f"{FLASH_BOOTLOADER_HINT}"
        )

    def restart_pro_micro(self, serial_port: str) -> tuple[bool, str]:
        """Software-Neustart ohne Reset-Taste; USB abziehen bleibt zuverlässigster Weg."""
        if not serial_port:
            return False, RESTART_TO_APP_HINT

        for _ in range(4):
            self._kick_application_firmware(serial_port)
            time.sleep(1.5)
            port, mode = self.find_pro_micro_port(serial_port)
            if port and mode == "application":
                return True, f"Pro Micro läuft auf {port} (Firmware aktiv)."

        port, mode = self.find_pro_micro_port(serial_port)
        if port and mode == "bootloader":
            return False, (
                f"Pro Micro auf {port} noch im Bootloader. {RESTART_TO_APP_HINT}"
            )
        return False, RESTART_TO_APP_HINT

    def find_pro_micro_port(self, preferred_port: str = "") -> tuple[str | None, str]:
        """Sucht Pro Micro — Rückgabe: (COM-Port, application|bootloader|missing)."""
        return self._scan_pro_micro_state("", preferred_port.strip())

    def find_port_for_profile(self, profile_key: str) -> tuple[str | None, str]:
        """Sucht COM-Port für ein Panel-Profil (USB-ID aus pcbs.json bevorzugt)."""
        module = PROFILE_MODULE_NAMES.get(profile_key, "")
        if not module:
            return None, "missing"

        board_info = self._board_record_for_module(module)
        usb_serial = str(board_info.get("usb_serial") or "").strip().upper()
        preferred = str(
            board_info.get("serial_port") or board_info.get("last_serial_port") or ""
        ).strip()

        try:
            from serial.tools import list_ports
        except ImportError:
            return self.find_pro_micro_port(preferred)

        from app.services.serial_devices import (
            panel_matches_board_module,
            pro_micro_port_mode,
            resolve_usb_identity,
        )

        if usb_serial:
            for entry in list_ports.comports():
                port = entry.device or ""
                if not port:
                    continue
                identity = resolve_usb_identity(
                    entry.hwid or "",
                    (getattr(entry, "serial_number", None) or ""),
                ).upper()
                if identity == usb_serial:
                    mode = pro_micro_port_mode(port)
                    return port, mode

        if preferred:
            pref = preferred.strip().upper()
            for entry in list_ports.comports():
                port = entry.device or ""
                if port.strip().upper() == pref:
                    mode = pro_micro_port_mode(port)
                    return port, mode

        # Bootloader meldet oft ohne die App-USB-ID — eindeutigen BL-Port zuerst nehmen.
        sparkfun_bl: list[str] = []
        for entry in list_ports.comports():
            port = entry.device or ""
            if not port:
                continue
            pid = getattr(entry, "pid", None)
            vid = getattr(entry, "vid", None)
            if (
                pid == 0x9205
                or (vid, pid) in PRO_MICRO_BOOTLOADER_ONLY_PIDS
                or (vid, pid) in PRO_MICRO_BOOTLOADER_VID_PIDS
            ):
                sparkfun_bl.append(port)
        if len(sparkfun_bl) == 1:
            return sparkfun_bl[0], "bootloader"

        assignments = self._pcb_port_assignments()
        bootloader_candidates: list[str] = []
        for entry in list_ports.comports():
            port = entry.device or ""
            if not port:
                continue
            vid = getattr(entry, "vid", None)
            pid = getattr(entry, "pid", None)
            if (vid, pid) not in PRO_MICRO_VID_PIDS and (
                vid,
                pid,
            ) not in PRO_MICRO_BOOTLOADER_VID_PIDS:
                continue
            assigned = assignments.get(port.strip().upper())
            if assigned and assigned != module:
                continue
            mode = pro_micro_port_mode(port)
            if mode == "bootloader":
                bootloader_candidates.append(port)
            elif mode == "application":
                panel = self._probe_module_on_port(port)
                if panel_matches_board_module(panel, module):
                    return port, mode

        if len(bootloader_candidates) == 1:
            return bootloader_candidates[0], "bootloader"

        return None, "missing"

    def list_bootloader_ports(self) -> list[str]:
        """Alle sichtbaren Pro-Micro/Arduino-Bootloader-COM-Ports."""
        from app.services.serial_devices import pro_micro_port_mode

        try:
            from serial.tools import list_ports
        except ImportError:
            return []
        ports: list[str] = []
        for entry in list_ports.comports():
            port = (entry.device or "").strip()
            if not port:
                continue
            vid = getattr(entry, "vid", None)
            pid = getattr(entry, "pid", None)
            if (vid, pid) not in PRO_MICRO_VID_PIDS and (
                vid,
                pid,
            ) not in PRO_MICRO_BOOTLOADER_VID_PIDS:
                continue
            if pro_micro_port_mode(port, fast=True) == "bootloader":
                ports.append(port)
        return sorted(ports)

    def _board_record_for_module(self, module_name: str) -> dict:
        path = pcbs_json_path()
        if not path.is_file():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        from app.services.serial_devices import normalize_panel_name

        for board in payload.get("boards", []):
            if normalize_panel_name(str(board.get("module_name") or "")) == module_name:
                return board if isinstance(board, dict) else {}
        return {}

    def _probe_module_on_port(self, port: str) -> str:
        from app.services.serial_devices import (
            normalize_panel_name,
            panel_matches_board_module,
            probe_panel_name,
        )

        panel = probe_panel_name(port, timeout=1.0)
        return normalize_panel_name(panel or "")

    def _read_pio_src_dir(self, firmware_dir: Path) -> str:
        ini_path = firmware_dir / "platformio.ini"
        if not ini_path.is_file():
            return ""
        try:
            text = ini_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("src_dir") and "=" in stripped:
                return stripped.split("=", 1)[1].strip()
        return ""

    @staticmethod
    def _find_sketch_ino(sketch_dir: Path) -> Path | None:
        preferred = sketch_dir / f"{sketch_dir.name}.ino"
        if preferred.is_file():
            return preferred
        matches = sorted(sketch_dir.glob("*.ino"))
        return matches[0] if matches else None

    def _build_source_dirs(self, firmware_dir: Path) -> list[Path]:
        dirs: list[Path] = []
        src_dir = self._read_pio_src_dir(firmware_dir)
        if src_dir:
            folder = firmware_dir / src_dir
            if folder.is_dir():
                dirs.append(folder)
        for name in ("src", "include"):
            folder = firmware_dir / name
            if folder.is_dir() and folder not in dirs:
                dirs.append(folder)
        return dirs

    def _hex_up_to_date(self, firmware_dir: Path, hex_path: Path) -> bool:
        if not hex_path.exists():
            return False
        try:
            hex_mtime = hex_path.stat().st_mtime
        except OSError:
            return False
        for folder in self._build_source_dirs(firmware_dir):
            for path in folder.rglob("*"):
                if path.is_file() and path.stat().st_mtime > hex_mtime:
                    return False
        for cfg_name in ("platformio.ini", "hardware.ini"):
            cfg = firmware_dir / cfg_name
            if cfg.is_file() and cfg.stat().st_mtime > hex_mtime:
                return False
        return True

    def _sync_custom_source(
        self,
        profile_key: str,
        firmware_dir: Path,
        source_path: Path,
    ) -> tuple[bool, str]:
        target = self.resolve_source_path(profile_key)
        if target is None:
            return False, f"Kein Standard-Quellpfad für {profile_key}."
        try:
            if source_path.resolve() == target.resolve():
                return True, ""
            target.parent.mkdir(parents=True, exist_ok=True)
            import shutil

            shutil.copy2(source_path, target)
            return True, f"Quellcode übernommen: {source_path.name} -> {target}"
        except OSError as exc:
            return False, f"Quellcode konnte nicht übernommen werden: {exc}"

    def _configure_ecam_variant(
        self,
        profile_key: str,
        firmware_dir: Path,
    ) -> tuple[bool, str, str | None]:
        if profile_key not in _ECAM_VARIANT_HEADERS:
            return True, "", None
        panel_name, sn_prefix = _ECAM_VARIANT_HEADERS[profile_key]
        header = firmware_dir / "include" / "hardware_config.h"
        if not header.exists():
            return False, f"hardware_config.h fehlt: {header}", None
        try:
            original = header.read_text(encoding="utf-8")
        except OSError as exc:
            return False, f"hardware_config.h konnte nicht gelesen werden: {exc}", None

        def _replace_define(text: str, key: str, value: str) -> str:
            pattern = rf'(?m)^#define\s+{re.escape(key)}\s+"[^"]*"\s*$'
            replacement = f'#define {key} "{value}"'
            if re.search(pattern, text):
                return re.sub(pattern, replacement, text, count=1)
            suffix = "" if text.endswith("\n") else "\n"
            return f"{text}{suffix}{replacement}\n"

        updated = original
        updated = _replace_define(updated, "PANEL_NAME", panel_name)
        updated = _replace_define(updated, "PANEL_SN_PREFIX", sn_prefix)
        if updated == original:
            return True, "", original
        try:
            header.write_text(updated, encoding="utf-8")
        except OSError as exc:
            return False, f"hardware_config.h konnte nicht geschrieben werden: {exc}", None
        return (
            True,
            f"Firmware-Identität gesetzt: {panel_name} ({sn_prefix}XXXXXXXX)",
            original,
        )

    def _restore_ecam_variant(
        self,
        profile_key: str,
        firmware_dir: Path,
        original_header: str | None,
    ) -> None:
        if profile_key not in _ECAM_VARIANT_HEADERS:
            return
        if original_header is None:
            return
        header = firmware_dir / "include" / "hardware_config.h"
        try:
            header.write_text(original_header, encoding="utf-8")
        except OSError:
            # Restore-Fehler darf Flash-Erfolg nicht zerstören.
            pass

    def _package_profile_hex(self, profile_key: str, firmware_dir: Path) -> Path | None:
        profile = FIRMWARE_PROFILES.get(profile_key)
        if profile is None:
            return None
        built_hex = firmware_dir / ".pio" / "build" / "promicro16" / "firmware.hex"
        packaged = firmware_dir / profile.hex_name
        if not built_hex.exists():
            return packaged if packaged.exists() else None
        try:
            import shutil

            shutil.copy2(built_hex, packaged)
            return packaged
        except OSError:
            return built_hex

    def _port_pid(self, serial_port: str) -> int | None:
        try:
            from serial.tools import list_ports
        except ImportError:
            return None
        target = serial_port.strip().upper()
        for entry in list_ports.comports():
            if (entry.device or "").strip().upper() != target:
                continue
            return getattr(entry, "pid", None)
        return None

    def _pcb_port_assignments(self) -> dict[str, str]:
        from app.services.serial_devices import normalize_panel_name

        path = pcbs_json_path()
        if not path.is_file():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        assignments: dict[str, str] = {}
        for board in payload.get("boards", []):
            module = normalize_panel_name(str(board.get("module_name") or ""))
            if not module:
                continue
            for key in ("serial_port", "last_serial_port"):
                port = str(board.get(key) or "").strip().upper()
                if port:
                    assignments[port] = module
        return assignments

    def check_flash_target(self, profile_key: str, serial_port: str) -> tuple[bool, str]:
        expected = PROFILE_MODULE_NAMES.get(profile_key)
        if not expected or not serial_port.strip():
            return True, ""

        port_key = serial_port.strip().upper()
        assignments = self._pcb_port_assignments()
        assigned = assignments.get(port_key)
        if assigned and assigned != expected:
            _active, mode = self.find_pro_micro_port(serial_port)
            if mode == "bootloader":
                # Bootloader meldet kein Panel — alte Fenix-COM-Zuordnung kann
                # veraltet sein (z. B. WXR ab, ECAM auf gleichem USB-Port).
                return True, ""
            return False, (
                f"Flash abgebrochen: {serial_port} ist in Fenix Connect als "
                f"„{assigned}“ eingetragen, gewählt ist aber „{expected}“.\n\n"
                "Bitte das richtige Panel anschließen oder die Panel-Auswahl "
                "anpassen — sonst wird die falsche Hardware überschrieben."
            )
        if assigned == expected:
            return True, ""

        active_port, mode = self.find_pro_micro_port(serial_port)
        check_port = active_port or serial_port
        if mode != "bootloader":
            from app.services.serial_devices import (
                normalize_panel_name,
                panel_matches_board_module,
                probe_panel_name,
            )

            panel = probe_panel_name(check_port, timeout=2.0)
            if panel:
                panel = normalize_panel_name(panel)
                expected_norm = normalize_panel_name(expected)
                if not panel_matches_board_module(panel, expected_norm):
                    fenix = f"Fenix Connect: {assigned}." if assigned else "Keine Fenix-Zuordnung."
                    return False, (
                        f"Flash abgebrochen: {check_port} meldet „{panel}“, "
                        f"gewählt ist „{expected}“.\n\n{fenix}"
                    )
        return True, ""

    def _verify_panel_firmware(
        self,
        profile_key: str,
        serial_port: str,
        timeout: float = 3.0,
    ) -> tuple[bool, str]:
        from app.services.serial_devices import (
            normalize_panel_name,
            panel_matches_board_module,
            probe_panel_name,
        )

        expected = PROFILE_MODULE_NAMES.get(profile_key)
        if not expected:
            return True, ""

        self._release_serial_port(serial_port)
        time.sleep(0.6)
        panel = probe_panel_name(serial_port, timeout=timeout, soft_reset=True)
        if panel:
            panel = normalize_panel_name(panel)
        if panel and not panel_matches_board_module(panel, expected):
            return (
                False,
                f"Verifikation: {serial_port} meldet "
                f"„{panel or '?'}“, erwartet „{expected}“.",
            )
        fw = self.firmware_version_for_profile(profile_key)
        ver = f" v{fw}" if fw else ""
        return True, f"Firmware OK — {expected}{ver} auf {serial_port}."

    def _finalize_flash_success(
        self,
        profile_key: str,
        check_port: str,
        body: str,
        profile_label: str,
        ver: str,
    ) -> tuple[bool, str]:
        ok, verify_msg = self._verify_panel_firmware(profile_key, check_port)
        if ok:
            body += f"\n\n{verify_msg}\n{profile_label}{ver} bereit."
            return True, body
        body += (
            f"\n\nFlash geschrieben, aber Verifikation fehlgeschlagen:\n{verify_msg}\n"
            "USB 5 s abziehen, einstecken, erneut flashen."
        )
        return False, body

    def _flash_promicro_profile(
        self,
        profile_key: str,
        serial_port: str,
        firmware_dir: Path,
        has_pio: bool,
        hex_path: Path | None,
        *,
        custom_source: str = "",
    ) -> tuple[bool, str]:
        profile = FIRMWARE_PROFILES.get(profile_key)
        profile_label = profile.label if profile else profile_key

        ok_target, target_msg = self.check_flash_target(profile_key, serial_port)
        if not ok_target:
            return False, target_msg

        self._stop_stale_avrdude()
        self._release_serial_port(serial_port)
        active_port, mode = self.find_pro_micro_port(serial_port)
        active_port = active_port or serial_port
        # SparkFun nutzt PID 0x9206 oft auch im Application-Modus.
        # Nicht erzwingen: sonst wird der 1200-Baud-Reset übersprungen und avrdude
        # spricht gegen laufende Firmware → Timeout.
        pid = self._port_pid(active_port)
        if pid == 0x9206 and mode not in {"application", "busy"}:
            mode = "bootloader"
        port_baud = 57600 if mode == "bootloader" else 115200

        build_note = ""
        force_build = bool(custom_source.strip())
        variant_ok, variant_msg, variant_original = self._configure_ecam_variant(profile_key, firmware_dir)
        try:
            if not variant_ok:
                return False, variant_msg
            if variant_msg:
                build_note = variant_msg
            if force_build:
                synced, sync_msg = self._sync_custom_source(
                    profile_key,
                    firmware_dir,
                    Path(custom_source),
                )
                if not synced:
                    return False, sync_msg
                if sync_msg:
                    build_note = f"{build_note}\n{sync_msg}".strip()

            build_log = ""
            if has_pio and self.platformio_available:
                if force_build or not hex_path or not self._hex_up_to_date(firmware_dir, hex_path):
                    build_result = self._pio_run(["run", "-d", str(firmware_dir)], timeout=120)
                    if not build_result[0]:
                        return False, (
                            f"{profile_label}: Build aus Quellcode fehlgeschlagen:\n"
                            + self._summarize_flash_output(build_result[1])
                        )
                    hex_path = self._package_profile_hex(profile_key, firmware_dir)
                    pio_output = self._summarize_flash_output(build_result[1])
                    build_log = f"{build_note}\n\n{pio_output}".strip() if build_note else pio_output
                elif build_note:
                    build_log = build_note

            if not hex_path or not hex_path.exists():
                return False, (
                    f"{profile_label}: HEX nicht gefunden — Build aus Quellcode fehlgeschlagen."
                )

            if not self.wait_for_port_free(active_port, timeout=20.0, baud=port_baud):
                return (
                    False,
                    f"COM-Port {active_port} blockiert.\n"
                    "Tab „PCBs“: Fenix Connect stoppen oder App schließen, "
                    "5 s warten, dann erneut flashen.\n"
                    f"(Aktuell: {mode} — Port kann wechseln, z. B. COM24 → COM26.)",
                )

            fw = self.firmware_version_for_profile(profile_key)
            ver = f" v{fw}" if fw else ""

            primary = self.flash_hex(
                hex_path,
                active_port,
                quick_recovery=True,
                fast_bootloader=(mode == "bootloader"),
            )
            if primary[0]:
                verify_port, _mode = self.find_pro_micro_port(active_port)
                check_port = verify_port or active_port
                body = primary[1]
                if build_log and build_log not in body:
                    body = f"{build_log}\n\n{body}"
                return self._finalize_flash_success(
                    profile_key, check_port, body, profile_label, ver
                )

            if has_pio and self.platformio_available:
                self._release_serial_port(active_port)
                pio_result = self._upload_pio(
                    firmware_dir,
                    active_port,
                    env_name=self._pio_env_for_profile(profile_key),
                )
                if pio_result[0]:
                    self._package_profile_hex(profile_key, firmware_dir)
                    recovered_port, note = self._recover_after_flash(active_port)
                    check_port = recovered_port or active_port
                    prefix = self._summarize_flash_output(pio_result[1])
                    if build_log:
                        prefix = f"{build_log}\n\n{prefix}"
                    if note:
                        prefix = f"{note}\n\n{prefix}"
                    if recovered_port and recovered_port != active_port:
                        prefix = f"Neuer COM-Port: {recovered_port}\n{prefix}"
                    return self._finalize_flash_success(
                        profile_key, check_port, prefix, profile_label, ver
                    )
                return False, (
                    self._summarize_flash_output(pio_result[1]) + "\n\n" + primary[1]
                )

            if build_log:
                return False, f"{build_log}\n\n{primary[1]}"
            return primary
        finally:
            self._restore_ecam_variant(profile_key, firmware_dir, variant_original)

    def flash_profile(
        self,
        profile_key: str,
        serial_port: str,
        *,
        custom_source: str = "",
    ) -> tuple[bool, str]:
        if not serial_port:
            return False, "Bitte einen COM-Port auswählen."

        profile = FIRMWARE_PROFILES.get(profile_key)
        if profile is None:
            return False, f"Unbekanntes Panel: {profile_key}"

        hex_path = self.resolve_firmware_path(profile_key)
        firmware_dir = self.firmware_project_dir(profile_key)
        has_pio = (firmware_dir / "platformio.ini").exists()

        return self._flash_promicro_profile(
            profile_key,
            serial_port,
            firmware_dir,
            has_pio,
            hex_path,
            custom_source=custom_source,
        )

    def _built_firmware_hex(self, profile_key: str) -> Path | None:
        profile = FIRMWARE_PROFILES.get(profile_key)
        if profile is None or not profile.project_dir:
            return None
        built = (
            self._project_root
            / profile.project_dir
            / ".pio"
            / "build"
            / "promicro16"
            / "firmware.hex"
        )
        return built if built.exists() else None

    def flash_from_source(self, serial_port: str, profile_key: str = "rmp") -> tuple[bool, str]:
        if not serial_port:
            return False, "Bitte einen COM-Port auswählen."
        if not self.platformio_available:
            return False, (
                "PlatformIO nicht gefunden.\n"
                "Installiere mit: pip install platformio"
            )

        profile = FIRMWARE_PROFILES.get(profile_key)
        if profile is None:
            return False, f"Unbekanntes Panel: {profile_key}"

        firmware_dir = self.firmware_project_dir(profile_key)
        if not (firmware_dir / "platformio.ini").exists():
            return False, f"PlatformIO-Projekt nicht gefunden: {firmware_dir}"

        self._release_serial_port(serial_port)
        env_name = self._pio_env_for_profile(profile_key)
        result = self._upload_pio(firmware_dir, serial_port, env_name=env_name)
        if result[0]:
            return True, self._summarize_flash_output(result[1])

        build_env = env_name or "promicro16"
        hex_path = firmware_dir / ".pio" / "build" / build_env / "firmware.hex"
        if hex_path.exists():
            bootloader_port = self._enter_bootloader(serial_port)
            avr_result = self._flash_with_avrdude(hex_path, bootloader_port)
            if avr_result[0]:
                return True, self._summarize_flash_output(
                    "Upload über avrdude (Fallback):\n" + avr_result[1]
                )
            return False, self._summarize_flash_output(avr_result[1])

        return False, self._summarize_flash_output(result[1])

    def flash_hex(
        self,
        hex_path: str | Path,
        serial_port: str,
        *,
        live_output: bool = False,
        quick_recovery: bool = False,
        fast_bootloader: bool = False,
    ) -> tuple[bool, str]:
        if not serial_port:
            return False, "Bitte einen COM-Port auswählen."
        return self._flash_hex_locked(
            hex_path,
            serial_port,
            live_output=live_output,
            quick_recovery=quick_recovery,
            fast_bootloader=fast_bootloader,
        )

    def _flash_hex_locked(
        self,
        hex_path: str | Path,
        serial_port: str,
        *,
        live_output: bool = False,
        quick_recovery: bool = False,
        fast_bootloader: bool = False,
    ) -> tuple[bool, str]:
        source = Path(hex_path)
        if not source.exists():
            return False, f"HEX-Datei nicht gefunden: {source}"

        _port, mode = self._scan_pro_micro_state(
            self._port_usb_serial(serial_port),
            serial_port,
        )

        if fast_bootloader and mode == "bootloader":
            self._stop_stale_avrdude()
            bootloader_port = _port or serial_port
            for attempt, baud in enumerate((57600, 19200, 57600), start=1):
                if live_output and attempt > 1:
                    print(
                        f"\n=== Schnellversuch {attempt} ({baud} Baud) ===",
                        flush=True,
                    )
                result = self._flash_with_avrdude(
                    source,
                    bootloader_port,
                    live_output=live_output,
                    baud=baud,
                    skip_port_prep=True,
                    timeout=15,
                )
                if result[0]:
                    recovered_port, recovery_note = self._recover_after_flash(
                        serial_port,
                        timeout=6.0 if quick_recovery else 22.0,
                    )
                    body = (
                        f"Firmware geflasht: {source.name}\n"
                        f"{recovery_note}\n{result[1]}"
                    ).strip()
                    if recovered_port and recovered_port != serial_port:
                        body = f"Neuer COM-Port: {recovered_port}\n{body}"
                    return True, body
            return result

        port_baud = 57600 if mode == "bootloader" else 115200
        port_ready = self.wait_for_port_free(
            serial_port,
            timeout=2.0 if fast_bootloader else 18.0,
            baud=port_baud,
        )
        if not port_ready:
            self._release_serial_port(serial_port, baud=port_baud)
            time.sleep(0.3 if fast_bootloader else 0.8)

        _port, mode = self._scan_pro_micro_state(
            self._port_usb_serial(serial_port),
            serial_port,
        )
        if mode == "application":
            bootloader_port = self._enter_bootloader(serial_port)
            time.sleep(0.6)
        else:
            bootloader_port = _port or serial_port

        self._stop_stale_avrdude()
        result = self._flash_with_avrdude(
            source,
            bootloader_port,
            live_output=live_output,
        )
        if not result[0] and (
            "not responding" in result[1].lower()
            or "timeout" in result[1].lower()
            or "can't open" in result[1].lower()
            or "zugriff" in result[1].lower()
        ):
            self._kick_stuck_bootloader(bootloader_port)
            self.wait_for_port_free(bootloader_port, timeout=8.0, baud=57600)
            time.sleep(0.8)
            refreshed = self._find_bootloader_port(
                usb_serial=self._port_usb_serial(serial_port),
                application_port=serial_port,
                timeout=2.0,
            )
            if refreshed:
                bootloader_port = refreshed
            if live_output:
                print(
                    f"\n=== Erneuter Versuch (19200 Baud) auf {bootloader_port} ===",
                    flush=True,
                )
            retry = self._flash_with_avrdude(
                source,
                bootloader_port,
                live_output=live_output,
                baud=19200,
            )
            if retry[0]:
                recovered_port, recovery_note = self._recover_after_flash(
                    serial_port,
                    timeout=6.0 if quick_recovery else 22.0,
                )
                body = (
                    f"Firmware geflasht: {source.name}\n"
                    f"{recovery_note}\n{retry[1]}"
                ).strip()
                if recovered_port and recovered_port != serial_port:
                    body = f"Neuer COM-Port: {recovered_port}\n{body}"
                return True, body
            result = retry
        if result[0]:
            port_note = ""
            if bootloader_port != serial_port:
                port_note = f"\nBootloader: {bootloader_port} (App: {serial_port})"
            recovered_port, recovery_note = self._recover_after_flash(
                serial_port,
                timeout=6.0 if quick_recovery else 22.0,
            )
            body = f"Firmware geflasht: {source.name}{port_note}\n{recovery_note}\n{result[1]}".strip()
            if recovered_port and recovered_port != serial_port:
                body = f"Neuer COM-Port: {recovered_port}\n{body}"
            return True, body

        output = result[1].lower()
        if (
            not port_ready
            or "zugriff" in output
            or "access" in output
            or "permission" in output
        ):
            time.sleep(1.0)
            bootloader_port = self._enter_bootloader(serial_port)
            retry = self._flash_with_avrdude(
                source,
                bootloader_port,
                live_output=live_output,
            )
            if retry[0]:
                recovered_port, recovery_note = self._recover_after_flash(
                    serial_port,
                    timeout=6.0 if quick_recovery else 22.0,
                )
                body = f"Firmware geflasht: {source.name}\n{recovery_note}\n{retry[1]}".strip()
                if recovered_port and recovered_port != serial_port:
                    body = f"Neuer COM-Port: {recovered_port}\n{body}"
                return True, body
            if not port_ready:
                return (
                    False,
                    f"COM-Port {serial_port} blockiert.\n"
                    "Fenix Connect stoppen, 5 Sekunden warten, USB abziehen & "
                    "einstecken, dann erneut flashen.\n\n"
                    + retry[1],
                )
            return False, retry[1]
        return result

    def _stop_stale_avrdude(self) -> None:
        """Beendet hängende avrdude-Prozesse, die COM11 blockieren können."""
        if sys.platform != "win32":
            return
        try:
            subprocess.run(
                ["taskkill", "/F", "/IM", "avrdude.exe"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        time.sleep(0.4)

    def _flash_with_avrdude(
        self,
        hex_path: Path,
        serial_port: str,
        *,
        live_output: bool = False,
        baud: int = 57600,
        skip_port_prep: bool = False,
        timeout: int = 45,
    ) -> tuple[bool, str]:
        if not self.platformio_available:
            return False, (
                "PlatformIO nicht gefunden.\n"
                "Installiere mit: pip install platformio"
            )

        self._ensure_avrdude()
        self._stop_stale_avrdude()
        if not skip_port_prep:
            self._release_serial_port(serial_port, baud=baud)
            time.sleep(0.15)
        avrdude = self._find_avrdude()
        conf = self._find_avrdude_conf()
        if not avrdude or not conf:
            return False, (
                "avrdude nicht gefunden.\n"
                "Installiere mit: python -m platformio pkg install -g tool-avrdude"
            )

        hex_arg = self._avrdude_hex_arg(hex_path)
        command = [
            str(avrdude),
            "-C",
            str(conf),
            "-p",
            "atmega32u4",
            "-c",
            "avr109",
            "-P",
            self._avrdude_port(serial_port),
            "-b",
            str(baud),
            "-D",
            "-U",
            f"flash:w:{hex_arg}:i",
        ]
        try:
            result = self._run_subprocess(
                command,
                timeout=timeout,
                live_output=live_output,
            )
        except subprocess.TimeoutExpired:
            self._stop_stale_avrdude()
            return False, (
                f"avrdude Timeout ({timeout} s).\n"
                "Bootloader antwortet nicht (oft nach altem Flash hängen geblieben).\n"
                "1) App schließen  2) USB 5 s abziehen  3) wieder einstecken\n"
                "4) Sofort erneut flashen (innerhalb ~8 s im Bootloader-Modus).\n"
                f"{FLASH_BOOTLOADER_HINT}"
            )
        except OSError as exc:
            return False, f"avrdude Fehler: {exc}"

        output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        if self._cancel_requested:
            return False, "Flash abgebrochen."
        if result.returncode == 0:
            return True, output

        hint = f"\n\nTipp: {FLASH_BOOTLOADER_HINT}"
        return False, (output or f"avrdude Exit-Code {result.returncode}") + hint

    def _ensure_avrdude(self) -> None:
        if self._find_avrdude():
            return
        self._pio_run(["pkg", "install", "-g", "tool-avrdude"])

    def _find_avrdude(self) -> Path | None:
        package_root = Path.home() / ".platformio" / "packages" / "tool-avrdude"
        if not package_root.exists():
            return None
        for candidate in package_root.rglob("avrdude.exe"):
            return candidate
        for candidate in package_root.rglob("avrdude"):
            if candidate.is_file():
                return candidate
        return None

    def _find_avrdude_conf(self) -> Path | None:
        package_root = Path.home() / ".platformio" / "packages" / "tool-avrdude"
        if not package_root.exists():
            return None
        for candidate in package_root.rglob("avrdude.conf"):
            return candidate
        return None

    def _retry_upload(
        self,
        firmware_dir: Path,
        serial_port: str,
        prefix: str,
        error: str,
        *,
        env_name: str = "",
    ) -> tuple[bool, str]:
        output = error.lower()
        if "zugriff" not in output and "access" not in output and "permission" not in output:
            return False, error

        time.sleep(1.0)
        retry = self._upload_pio(firmware_dir, serial_port, env_name=env_name)
        if retry[0]:
            combined = "\n".join(part for part in (prefix, retry[1]) if part).strip()
            return True, combined
        return False, retry[1]

    def _upload_pio(
        self,
        firmware_dir: Path,
        serial_port: str,
        *,
        env_name: str = "",
    ) -> tuple[bool, str]:
        args = ["run"]
        if env_name:
            args.extend(["-e", env_name])
        args.extend(
            [
                "-t",
                "upload",
                "-d",
                str(firmware_dir),
                "--upload-port",
                serial_port,
            ]
        )
        return self._pio_run(args, timeout=120)

    def _pio_env_for_profile(self, profile_key: str) -> str:
        """ACP hat CPT+FO Envs — ohne -e flasht PlatformIO oft das falsche (FO)."""
        key = (profile_key or "").strip().lower()
        if key in ("acp", "acp_cpt"):
            return "promicro16"
        if key in ("acp_fo", "acp-fo"):
            return "promicro16_fo"
        return ""

    @staticmethod
    def _summarize_flash_output(output: str, *, tail_lines: int = 18) -> str:
        lines = [line.rstrip() for line in output.splitlines() if line.strip()]
        if len(lines) <= tail_lines:
            return output.strip()
        omitted = len(lines) - tail_lines
        return "\n".join([f"... ({omitted} Zeilen ausgeblendet) ...", *lines[-tail_lines:]])

    def _avrdude_port(self, serial_port: str) -> str:
        if sys.platform == "win32":
            upper = serial_port.upper()
            if upper.startswith("COM") and not serial_port.startswith("\\\\.\\"):
                return f"\\\\.\\{serial_port}"
        return serial_port

    def _port_usb_serial(self, serial_port: str) -> str:
        from app.services.serial_devices import resolve_usb_identity

        try:
            from serial.tools import list_ports
        except ImportError:
            return ""
        for entry in list_ports.comports():
            if entry.device == serial_port:
                return resolve_usb_identity(
                    entry.hwid or "",
                    (getattr(entry, "serial_number", None) or ""),
                )
        return ""

    def _find_bootloader_port(
        self,
        *,
        usb_serial: str = "",
        application_port: str = "",
        timeout: float = 3.0,
    ) -> str | None:
        try:
            from serial.tools import list_ports
        except ImportError:
            return None

        deadline = time.time() + timeout
        while time.time() < deadline:
            candidates: list[str] = []
            for entry in list_ports.comports():
                vid = getattr(entry, "vid", None)
                pid = getattr(entry, "pid", None)
                if (vid, pid) not in PRO_MICRO_BOOTLOADER_VID_PIDS:
                    continue
                port = entry.device or ""
                if not port:
                    continue
                serial_no = (getattr(entry, "serial_number", None) or "").strip()
                if usb_serial and serial_no and serial_no.upper() == usb_serial.upper():
                    return port
                candidates.append(port)

            if len(candidates) == 1:
                return candidates[0]
            if candidates:
                for port in candidates:
                    if port != application_port:
                        return port
            time.sleep(0.1)
        return None

    def _promicro_ports_snapshot(self) -> dict[str, tuple[int | None, str]]:
        """COM → (pid, usb_serial) für alle Pro-Micro-ähnlichen Ports."""
        try:
            from serial.tools import list_ports
        except ImportError:
            return {}
        out: dict[str, tuple[int | None, str]] = {}
        for entry in list_ports.comports():
            vid = getattr(entry, "vid", None)
            pid = getattr(entry, "pid", None)
            port = (entry.device or "").strip().upper()
            if not port or vid is None:
                continue
            if (vid, pid) not in PRO_MICRO_VID_PIDS and (
                vid,
                pid,
            ) not in PRO_MICRO_BOOTLOADER_VID_PIDS:
                continue
            serial_no = (getattr(entry, "serial_number", None) or "").strip()
            out[port] = (pid, serial_no)
        return out

    def _try_panel_bootloader_jump(self, serial_port: str) -> None:
        """ACP FW >=2.2: BOOT; springt in Caterina — kein 1200-Baud nötig."""
        port = (serial_port or "").strip()
        if not port:
            return
        try:
            import serial
            from app.services.serial_devices import release_port_ownership
        except ImportError:
            return
        try:
            release_port_ownership(port, None, quarantine_ms=0)
        except Exception:
            pass
        time.sleep(0.15)
        try:
            handle = serial.Serial(
                port,
                115200,
                timeout=0.12,
                dsrdtr=False,
                rtscts=False,
                write_timeout=0.5,
            )
            try:
                handle.dtr = False
                handle.rts = False
                handle.write(b"BOOT;\n")
                handle.flush()
            finally:
                try:
                    handle.close()
                except Exception:
                    pass
        except (serial.SerialException, OSError, PermissionError):
            return
        time.sleep(0.35)

    def _enter_bootloader(self, serial_port: str) -> str:
        usb_serial = self._port_usb_serial(serial_port)
        self._release_serial_port(serial_port)
        preferred = serial_port.strip().upper()

        port, mode = self._scan_pro_micro_state(usb_serial, serial_port)
        if mode == "bootloader" and port:
            return port

        try:
            import serial
        except ImportError:
            return serial_port

        before = self._promicro_ports_snapshot()

        self._try_panel_bootloader_jump(preferred)

        touched = False
        for _ in range(4):
            try:
                # Klassischer Leonardo/Pro-Micro 1200-bps-Touch
                handle = serial.Serial(
                    preferred,
                    1200,
                    timeout=0.1,
                    dsrdtr=False,
                    rtscts=False,
                )
                handle.dtr = False
                time.sleep(0.1)
                handle.close()
                touched = True
                break
            except (serial.SerialException, OSError, PermissionError):
                time.sleep(0.25)

        if not touched:
            return serial_port

        # Warten bis App-Port verschwindet und/oder Bootloader-Port erscheint
        deadline = time.time() + 8.0
        while time.time() < deadline:
            now = self._promicro_ports_snapshot()
            # Neuer Bootloader-PID (SparkFun 0x9203/0x9207 oder Arduino)
            for p, (pid, sn) in now.items():
                if pid in {0x9203, 0x9207, 0x0037, 0x8037}:
                    if not usb_serial or not sn or sn.upper() == usb_serial.upper():
                        return p
                if (0x1B4F, pid) in PRO_MICRO_BOOTLOADER_VID_PIDS or (
                    0x2341,
                    pid,
                ) in PRO_MICRO_BOOTLOADER_VID_PIDS:
                    if p not in before or before.get(p, (None, ""))[0] != pid:
                        if not usb_serial or not sn or sn.upper() == usb_serial.upper():
                            return p
            # App-Port weg → kurz auf Re-Enumerate warten
            if preferred not in now:
                bl = self._find_bootloader_port(
                    usb_serial=usb_serial,
                    application_port=preferred,
                    timeout=2.5,
                )
                if bl:
                    return bl
                # Manche Boards behalten die COM-Nummer im Bootloader
                time.sleep(0.2)
                now2 = self._promicro_ports_snapshot()
                if preferred in now2:
                    return preferred
            time.sleep(0.1)

        bootloader_port = self._find_bootloader_port(
            usb_serial=usb_serial,
            application_port=serial_port,
            timeout=1.0,
        )
        return bootloader_port or serial_port

    def _scan_pro_micro_state(
        self,
        usb_serial: str,
        preferred_port: str,
    ) -> tuple[str | None, str]:
        try:
            from serial.tools import list_ports
        except ImportError:
            return None, "missing"

        from app.services.serial_devices import pro_micro_port_mode

        preferred = preferred_port.strip().upper()
        serial_key = usb_serial.strip().upper()
        candidates: list[tuple[str, str]] = []

        for entry in list_ports.comports():
            port = entry.device or ""
            if not port:
                continue
            vid = getattr(entry, "vid", None)
            pid = getattr(entry, "pid", None)
            if (vid, pid) not in PRO_MICRO_VID_PIDS:
                continue
            serial_no = (getattr(entry, "serial_number", None) or "").strip().upper()
            mode = pro_micro_port_mode(port)
            if serial_key and serial_no == serial_key:
                return port, mode
            if preferred and port.upper() == preferred:
                return port, mode
            candidates.append((port, mode))

        if not candidates:
            return None, "missing"
        if len(candidates) == 1:
            return candidates[0]
        for port, mode in candidates:
            if mode == "application":
                return port, mode
        return candidates[0]

    def _kick_stuck_bootloader(self, serial_port: str) -> None:
        """Weckt Caterina-Bootloader, der als COM sichtbar ist aber avrdude ignoriert."""
        self._release_serial_port(serial_port)
        try:
            import serial
        except ImportError:
            return
        for _ in range(3):
            try:
                handle = serial.Serial(
                    serial_port,
                    1200,
                    timeout=0.1,
                    dsrdtr=False,
                    rtscts=False,
                )
                handle.dtr = False
                time.sleep(0.05)
                handle.dtr = True
                time.sleep(0.05)
                handle.dtr = False
                handle.close()
                time.sleep(0.6)
                return
            except (serial.SerialException, OSError, PermissionError):
                time.sleep(0.3)

    def _kick_application_firmware(self, serial_port: str) -> None:
        try:
            import serial
        except ImportError:
            return
        for baud in (115200, 57600, 1200):
            try:
                handle = serial.Serial(
                    serial_port,
                    baud,
                    timeout=0.15,
                    dsrdtr=False,
                    rtscts=False,
                )
                handle.dtr = False
                time.sleep(0.08)
                handle.dtr = True
                time.sleep(0.08)
                handle.dtr = False
                handle.rts = False
                time.sleep(0.08)
                handle.rts = True
                time.sleep(0.08)
                handle.rts = False
                handle.close()
                time.sleep(0.6)
            except (serial.SerialException, OSError, PermissionError):
                time.sleep(0.25)

    def _recover_after_flash(self, serial_port: str, timeout: float = 22.0) -> tuple[str | None, str]:
        usb_serial = self._port_usb_serial(serial_port)
        deadline = time.monotonic() + max(2.0, timeout)
        saw_missing = False
        kicked = False
        last_boot_port: str | None = None

        while time.monotonic() < deadline:
            port, mode = self._scan_pro_micro_state(usb_serial, serial_port)
            if port is None:
                saw_missing = True
                time.sleep(0.4)
                continue
            if mode == "application":
                time.sleep(1.0)
                return port, f"Pro Micro bereit auf {port} (Firmware aktiv)."
            last_boot_port = port
            if not kicked:
                self._kick_application_firmware(port)
                kicked = True
            time.sleep(0.5)

        if last_boot_port:
            return last_boot_port, (
                f"Flash OK — Pro Micro auf {last_boot_port} noch im Bootloader. "
                f"{RESTART_TO_APP_HINT}"
            )
        if saw_missing:
            return None, (
                "Flash OK — USB-COM-Port kurz verschwunden (normal nach Flash). "
                f"{RESTART_TO_APP_HINT}"
            )
        return None, (
            "Flash OK — Pro Micro nicht gefunden. "
            f"USB-Kabel prüfen. {RESTART_TO_APP_HINT}"
        )

    def _wait_for_application_port(self, serial_port: str, timeout: float = 12.0) -> bool:
        port, _note = self._recover_after_flash(serial_port)
        return port is not None

    def _release_serial_port(self, serial_port: str, *, baud: int = 115200) -> None:
        try:
            import serial
        except ImportError:
            return
        for _ in range(12):
            try:
                handle = serial.Serial(
                    serial_port,
                    baud,
                    timeout=0.1,
                    dsrdtr=False,
                    rtscts=False,
                )
                handle.dtr = False
                handle.rts = False
                handle.reset_input_buffer()
                handle.close()
                time.sleep(0.08)
                return
            except (serial.SerialException, OSError, PermissionError):
                time.sleep(0.2)

    def _can_open_serial_port(self, serial_port: str, *, baud: int = 115200) -> bool:
        try:
            import serial
        except ImportError:
            return False
        try:
            open_kwargs: dict = {
                "port": serial_port,
                "baudrate": baud,
                "timeout": 0.1,
                "dsrdtr": False,
                "rtscts": False,
            }
            if hasattr(serial.Serial, "exclusive"):
                open_kwargs["exclusive"] = True
            handle = serial.Serial(**open_kwargs)
            handle.dtr = False
            handle.rts = False
            handle.close()
            time.sleep(0.05)
            return True
        except (serial.SerialException, OSError, PermissionError):
            return False

    def wait_for_port_free(
        self,
        serial_port: str,
        timeout: float = 5.0,
        *,
        baud: int = 115200,
    ) -> bool:
        deadline = time.monotonic() + max(1.0, timeout)
        while time.monotonic() < deadline:
            self._release_serial_port(serial_port, baud=baud)
            if self._can_open_serial_port(serial_port, baud=baud):
                return True
            time.sleep(0.25)
        return False

    def _pio_run(self, args: list[str], *, timeout: int = 90) -> tuple[bool, str]:
        command = [sys.executable, "-m", "platformio", *args]
        try:
            result = self._run_subprocess(command, timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, "PlatformIO Timeout — bitte Stopp oder erneut versuchen."
        except OSError as exc:
            return False, f"PlatformIO Fehler: {exc}"

        output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        if self._cancel_requested:
            return False, "Flash abgebrochen."
        if result.returncode == 0:
            return True, output

        hint = f"\n\nTipp: {FLASH_BOOTLOADER_HINT}"
        return False, (output or f"PlatformIO Exit-Code {result.returncode}") + hint

    def _run_subprocess(
        self,
        command: list[str],
        *,
        timeout: int,
        cwd: str | None = None,
        live_output: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        self._cancel_requested = False
        if live_output:
            print(f"> {' '.join(command)}", flush=True)
            proc = subprocess.Popen(
                command,
                cwd=cwd,
            )
            self._active_proc = proc
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise
            finally:
                self._active_proc = None
            return subprocess.CompletedProcess(command, proc.returncode or 0, "", "")

        proc = subprocess.Popen(
            command,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self._active_proc = proc
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise
        finally:
            self._active_proc = None
        return subprocess.CompletedProcess(
            command,
            proc.returncode if proc.returncode is not None else -1,
            stdout,
            stderr,
        )

    def _avrdude_hex_arg(self, hex_path: Path) -> str:
        return str(hex_path.resolve())

    def _platformio_check(self) -> bool:
        try:
            result = subprocess.run(
                [sys.executable, "-m", "platformio", "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            return result.returncode == 0
        except OSError:
            return False
