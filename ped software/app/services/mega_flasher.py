"""Arduino Mega 2560 — Erkennung und Firmware-Flash (Throttle)."""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from app.services.pro_micro_flasher import ProMicroFlasher

MEGA_VID_PIDS = {
    (0x2341, 0x0010),  # Arduino Mega 2560
    (0x2341, 0x0042),  # Arduino Mega 2560 R3
    (0x2341, 0x0013),  # Arduino Mega ADK
    (0x2A03, 0x0042),  # Arduino.org Mega 2560
}

MEGA_CH340_VID_PIDS = {
    (0x1A86, 0x7523),
    (0x1A86, 0x5523),
}

MEGA_CP2102_VID_PIDS = {
    (0x10C4, 0xEA60),
}

MEGA_PIO_ENVS = (
    "mega2560",
    "mega2560_ch340",
    "mega2560_cp2102",
    "mega2560_old_bl",
)

THROTTLE_MODULE_NAME = "PED-THROTTLE"
THROTTLE_FIRMWARE_DIR = "firmware-throttle"
THROTTLE_HEX_NAME = "PED-THROTTLE.hex"

RESTART_AFTER_FLASH_HINT = (
    "Nach Flash kann Windows einen anderen COM-Port vergeben — "
    "5 s warten, ggf. USB abziehen & einstecken, dann „Ports aktualisieren“."
)


@dataclass
class MegaDeviceInfo:
    serial_port: str
    description: str = ""
    vid: int | None = None
    pid: int | None = None


class MegaFlasher:
    def __init__(self, project_root: str | Path | None = None) -> None:
        self._project_root = Path(project_root or Path.cwd())
        self._pio = ProMicroFlasher(self._project_root)
        self._cancel_requested = False

    @property
    def platformio_available(self) -> bool:
        return self._pio.platformio_available

    def request_cancel(self) -> None:
        self._cancel_requested = True
        self._pio.request_cancel()

    def pio_env_for_device(
        self,
        *,
        vid: int | None = None,
        pid: int | None = None,
        description: str = "",
    ) -> str:
        if vid is not None and pid is not None:
            if (vid, pid) in MEGA_CH340_VID_PIDS:
                return "mega2560_ch340"
            if (vid, pid) in MEGA_CP2102_VID_PIDS:
                return "mega2560_cp2102"
        upper = description.upper()
        if "CH340" in upper or "CH341" in upper:
            return "mega2560_ch340"
        if "CP210" in upper:
            return "mega2560_cp2102"
        return "mega2560"

    def pio_env_candidates(
        self,
        *,
        vid: int | None = None,
        pid: int | None = None,
        description: str = "",
    ) -> list[str]:
        primary = self.pio_env_for_device(vid=vid, pid=pid, description=description)
        ordered = [primary]
        for env in MEGA_PIO_ENVS:
            if env not in ordered:
                ordered.append(env)
        return ordered

    def detect_devices(self) -> list[MegaDeviceInfo]:
        try:
            from serial.tools import list_ports
        except ImportError:
            return []

        devices: list[MegaDeviceInfo] = []
        for entry in list_ports.comports():
            port = (entry.device or "").strip()
            if not port:
                continue
            vid = getattr(entry, "vid", None)
            pid = getattr(entry, "pid", None)
            description = (entry.description or "").strip()
            upper = description.upper()
            is_mega = (
                (vid, pid) in MEGA_VID_PIDS
                or (vid, pid) in MEGA_CH340_VID_PIDS
                or (vid, pid) in MEGA_CP2102_VID_PIDS
                or "MEGA" in upper
            )
            if not is_mega:
                continue
            devices.append(
                MegaDeviceInfo(
                    serial_port=port,
                    description=description,
                    vid=vid,
                    pid=pid,
                )
            )
        return sorted(devices, key=lambda item: item.serial_port)

    def find_device(self, serial_port: str) -> MegaDeviceInfo | None:
        target = serial_port.strip().upper()
        for device in self.detect_devices():
            if device.serial_port.upper() == target:
                return device
        return None

    def default_firmware_path(self) -> Path:
        return self._project_root / THROTTLE_FIRMWARE_DIR / THROTTLE_HEX_NAME

    def resolve_source_path(self) -> Path | None:
        main_cpp = self._project_root / THROTTLE_FIRMWARE_DIR / "src" / "main.cpp"
        return main_cpp if main_cpp.is_file() else None

    def default_firmware_display_path(self) -> Path:
        source = self.resolve_source_path()
        if source is not None:
            return source
        built = self.resolve_firmware_path()
        if built is not None:
            return built
        return self.default_firmware_path()

    def firmware_status_label(self, path: Path | None) -> str:
        if not path or not path.is_file():
            return "Keine Firmware — zuerst bauen oder Quellcode/HEX wählen"
        try:
            mtime = path.stat().st_mtime
            stamp = time.strftime("%d.%m.%Y %H:%M", time.localtime(mtime))
        except OSError:
            stamp = "?"
        suffix = path.suffix.lower()
        if suffix in {".cpp", ".c", ".ino"}:
            return (
                f"Quellcode: {path.name} — geändert {stamp} "
                "(wird beim Flashen gebaut)"
            )
        return f"Firmware: {path.name} — gebaut {stamp}"

    def _sync_custom_source(self, source_path: Path) -> tuple[bool, str]:
        target = self.resolve_source_path()
        if target is None:
            return False, "Kein Standard-Quellpfad für Throttle."
        try:
            if source_path.resolve() == target.resolve():
                return True, ""
            target.parent.mkdir(parents=True, exist_ok=True)
            import shutil

            shutil.copy2(source_path, target)
            return True, f"Quellcode übernommen: {source_path.name} → {target.name}"
        except OSError as exc:
            return False, f"Quellcode konnte nicht übernommen werden: {exc}"

    def _build_profile_hex(self, *, force: bool = False) -> tuple[bool, str, Path | None]:
        firmware_dir = self._project_root / THROTTLE_FIRMWARE_DIR
        packaged = self.default_firmware_path()
        if (
            not force
            and packaged.is_file()
            and self._pio._hex_up_to_date(firmware_dir, packaged)
        ):
            return True, f"Firmware aktuell: {packaged.name}", packaged

        build_ok, build_out = self._pio._pio_run(
            ["run", "-d", str(firmware_dir), "-e", "mega2560"],
            timeout=180,
        )
        if not build_ok:
            return False, build_out, None

        built = firmware_dir / ".pio" / "build" / "mega2560" / "firmware.hex"
        if not built.is_file():
            return False, build_out + "\n\nBuild-HEX nicht gefunden.", None
        try:
            import shutil

            shutil.copy2(built, packaged)
        except OSError:
            packaged = built
        return True, build_out, packaged

    def missing_device_hint(self) -> str:
        return (
            "Arduino Mega nicht am USB erkannt. "
            "USB-Datenkabel prüfen, Mega einstecken, dann „Ports aktualisieren“."
        )

    def resolve_firmware_path(self, custom_path: str = "") -> Path | None:
        if custom_path.strip():
            path = Path(custom_path.strip())
            return path if path.is_file() else None
        built = (
            self._project_root
            / THROTTLE_FIRMWARE_DIR
            / ".pio"
            / "build"
            / "mega2560"
            / "firmware.hex"
        )
        if built.is_file():
            return built
        packaged = self.default_firmware_path()
        return packaged if packaged.is_file() else None

    def flash_device(
        self,
        serial_port: str,
        *,
        custom_path: str = "",
        vid: int | None = None,
        pid: int | None = None,
        description: str = "",
    ) -> tuple[bool, str]:
        entered = custom_path.strip()
        build_note = ""
        force_build = False

        if entered:
            entered_path = Path(entered)
            default_display = self.default_firmware_display_path()
            try:
                same_as_default = entered_path.resolve() == default_display.resolve()
            except OSError:
                same_as_default = False

            if ProMicroFlasher.is_source_file(entered_path):
                if not same_as_default:
                    synced, sync_msg = self._sync_custom_source(entered_path)
                    if not synced:
                        return False, sync_msg
                    if sync_msg:
                        build_note = sync_msg
                force_build = True
            elif entered_path.suffix.lower() == ".hex":
                return self.flash_hex(
                    entered_path,
                    serial_port,
                    vid=vid,
                    pid=pid,
                    description=description,
                )
        else:
            force_build = True

        build_ok, build_out, hex_path = self._build_profile_hex(force=force_build)
        if not build_ok or hex_path is None:
            return False, build_out
        body_prefix = build_out
        if build_note:
            body_prefix = f"{build_note}\n\n{build_out}".strip()

        flash_ok, flash_out = self.flash_hex(
            hex_path,
            serial_port,
            vid=vid,
            pid=pid,
            description=description,
        )
        if flash_ok:
            return True, f"{body_prefix}\n{flash_out}".strip()
        return False, f"{body_prefix}\n{flash_out}".strip()

    def flash_build(
        self,
        serial_port: str,
        *,
        custom_source: str = "",
        vid: int | None = None,
        pid: int | None = None,
        description: str = "",
    ) -> tuple[bool, str]:
        firmware_dir = self._project_root / THROTTLE_FIRMWARE_DIR
        if not (firmware_dir / "platformio.ini").is_file():
            return False, f"Projekt fehlt: {firmware_dir}"
        if not self.platformio_available:
            return False, "PlatformIO nicht gefunden — pip install platformio"

        return self.flash_device(
            serial_port,
            custom_path=custom_source or str(self.default_firmware_display_path()),
            vid=vid,
            pid=pid,
            description=description,
        )

    def _flash_build_env(self, serial_port: str, env: str) -> tuple[bool, str]:
        firmware_dir = self._project_root / THROTTLE_FIRMWARE_DIR
        command = [
            sys.executable,
            "-m",
            "platformio",
            "run",
            "-d",
            str(firmware_dir),
            "-e",
            env,
            "-t",
            "upload",
            "--upload-port",
            serial_port,
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=180,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            return False, "PlatformIO Upload Timeout (180 s)."
        except OSError as exc:
            return False, f"Upload-Fehler: {exc}"
        output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        if result.returncode == 0:
            label = f"Upload erfolgreich ({env})."
            return True, f"{label}\n{output}".strip() if output else label
        return False, output or f"PlatformIO Exit-Code {result.returncode}"

    def flash_hex(
        self,
        hex_path: str | Path,
        serial_port: str,
        *,
        vid: int | None = None,
        pid: int | None = None,
        description: str = "",
    ) -> tuple[bool, str]:
        source = Path(hex_path)
        if not source.is_file():
            return False, f"HEX nicht gefunden: {source}"
        self._cancel_requested = False
        usb_serial = self._port_usb_serial(serial_port)
        self._pio._stop_stale_avrdude()
        self._pio._release_serial_port(serial_port, baud=115200)
        time.sleep(0.2)

        baud_rates = [115200]
        primary_env = self.pio_env_for_device(vid=vid, pid=pid, description=description)
        if primary_env != "mega2560":
            baud_rates.append(57600)
        if primary_env == "mega2560_old_bl":
            baud_rates.append(19200)

        errors: list[str] = []
        for baud in baud_rates:
            ok, message = self._flash_mega_avrdude(source, serial_port, baud=baud)
            if ok:
                recovered, note = self._recover_after_flash(serial_port, usb_serial=usb_serial)
                body = message
                if note:
                    body = f"{body}\n{note}".strip()
                if recovered and recovered.upper() != serial_port.upper():
                    body = f"Neuer COM-Port: {recovered}\n{body}"
                return True, body
            errors.append(f"{baud} baud: {message}")

        return False, "\n\n".join(errors)

    def _flash_mega_avrdude(
        self,
        hex_path: Path,
        serial_port: str,
        *,
        baud: int = 115200,
    ) -> tuple[bool, str]:
        if not self.platformio_available:
            return False, "PlatformIO nicht gefunden — pip install platformio"
        self._pio._ensure_avrdude()
        avrdude = self._pio._find_avrdude()
        conf = self._pio._find_avrdude_conf()
        if not avrdude or not conf:
            return False, "avrdude nicht gefunden — python -m platformio pkg install -g tool-avrdude"

        hex_arg = self._pio._avrdude_hex_arg(hex_path)
        command = [
            str(avrdude),
            "-C",
            str(conf),
            "-p",
            "atmega2560",
            "-c",
            "wiring",
            "-P",
            self._pio._avrdude_port(serial_port),
            "-b",
            str(baud),
            "-D",
            "-U",
            f"flash:w:{hex_arg}:i",
        ]
        try:
            result = self._pio._run_subprocess(command, timeout=90, live_output=False)
        except subprocess.TimeoutExpired:
            self._pio._stop_stale_avrdude()
            return False, "avrdude Timeout — USB kurz abziehen & erneut flashen."
        except OSError as exc:
            return False, f"avrdude Fehler: {exc}"

        output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        if self._cancel_requested:
            return False, "Flash abgebrochen."
        if result.returncode == 0:
            return True, output or f"Firmware geflasht: {hex_path.name} @ {baud} baud"
        return False, output or f"avrdude Exit-Code {result.returncode}"

    def _port_usb_serial(self, serial_port: str) -> str:
        try:
            from serial.tools import list_ports
        except ImportError:
            return ""
        target = serial_port.strip().upper()
        for entry in list_ports.comports():
            if (entry.device or "").strip().upper() != target:
                continue
            return str(getattr(entry, "serial_number", "") or "").strip()
        return ""

    def _recover_after_flash(
        self,
        serial_port: str,
        *,
        usb_serial: str = "",
        timeout: float = 20.0,
    ) -> tuple[str | None, str]:
        deadline = time.monotonic() + max(3.0, timeout)
        saw_missing = False
        old = serial_port.strip().upper()

        while time.monotonic() < deadline:
            devices = self.detect_devices()
            if not devices:
                saw_missing = True
                time.sleep(0.45)
                continue

            if usb_serial:
                for device in devices:
                    if self._port_usb_serial(device.serial_port) == usb_serial:
                        time.sleep(0.8)
                        return (
                            device.serial_port,
                            f"Arduino Mega bereit auf {device.serial_port} "
                            f"(USB-Serial unverändert).",
                        )

            for device in devices:
                if device.serial_port.upper() == old:
                    time.sleep(0.8)
                    return device.serial_port, f"Arduino Mega bereit auf {device.serial_port}."

            if len(devices) == 1:
                port = devices[0].serial_port
                return (
                    port,
                    f"Arduino Mega auf {port} erkannt (vorher {serial_port}). "
                    f"{RESTART_AFTER_FLASH_HINT}",
                )

            ports = ", ".join(device.serial_port for device in devices)
            return (
                devices[0].serial_port,
                f"Mehrere Mega-Ports sichtbar ({ports}) — {devices[0].serial_port} gewählt. "
                f"{RESTART_AFTER_FLASH_HINT}",
            )

        if saw_missing:
            return None, f"Flash OK — USB kurz verschwunden (normal). {RESTART_AFTER_FLASH_HINT}"
        return None, f"Flash OK — Mega nicht gefunden. {RESTART_AFTER_FLASH_HINT}"
