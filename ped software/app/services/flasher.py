from __future__ import annotations

import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from app.services.firmware_updater import FirmwareUpdater


@dataclass(frozen=True)
class OverheadFirmwareProfile:
    key: str
    label: str
    project_dir: str
    uf2_name: str = "hyd_fuel_firmware.uf2"


OVERHEAD_FIRMWARE_PROFILES: dict[str, OverheadFirmwareProfile] = {
    "hyd_fuel": OverheadFirmwareProfile(
        key="hyd_fuel",
        label="Hyd Fuel (Overhead)",
        project_dir="firmware",
        uf2_name="hyd_fuel_firmware.uf2",
    ),
    "ohp_air_cond": OverheadFirmwareProfile(
        key="ohp_air_cond",
        label="OHP AIR COND (Overhead)",
        project_dir="firmware/firmware-air-cond",
        uf2_name="ohp_air_cond_firmware.uf2",
    ),
    "ohp_light": OverheadFirmwareProfile(
        key="ohp_light",
        label="OHP LIGHT (Overhead)",
        project_dir="firmware/firmware-ohp-light",
        uf2_name="ohp_light_firmware.uf2",
    ),
}


PRO_MICRO_VID_PIDS = {
    (0x2341, 0x0037),
    (0x2341, 0x8037),
    (0x2341, 0x8036),
    (0x2341, 0x0036),
    (0x1B4F, 0x9205),
    (0x1B4F, 0x9206),
}

PRO_MICRO_APPLICATION_PIDS = {
    (0x2341, 0x8036),
    (0x2341, 0x0036),
    (0x1B4F, 0x9205),
    # SparkFun Pro Micro: 0x9206 ist Application (nicht Bootloader).
    # Falsch als Bootloader → pro_micro_firmware_alive() Open/Close → DTR-Reset
    # → Windows-USB-„Doing“ und echte Bootloader-Einstiege.
    (0x1B4F, 0x9206),
}

PRO_MICRO_BOOTLOADER_PIDS = {
    (0x2341, 0x0037),
    (0x2341, 0x8037),
    # Echter Caterina-Bootloader (SparkFun), nicht 0x9206.
    (0x1B4F, 0x9203),
    (0x1B4F, 0x9207),
}

PICO_VID_PIDS = {
    (0x2E8A, 0x000A),
    (0x2E8A, 0x0005),
    (0x2E8A, 0x0003),
    (0x2E8A, 0x0009),
    (0x2E8A, 0x0100),
    (0x2E8A, 0x000F),
    (0x2E8A, 0x0105),
}


@dataclass
class PicoDeviceInfo:
    mode: str
    path: str
    label: str = ""
    serial_port: str = ""
    vid: int | None = None
    pid: int | None = None

    @property
    def is_pro_micro(self) -> bool:
        return (self.vid, self.pid) in PRO_MICRO_VID_PIDS

    @property
    def is_pico(self) -> bool:
        if (self.vid, self.pid) in PICO_VID_PIDS:
            return True
        label = self.label.upper()
        return "PICO" in label or "RP2" in label


class PicoFlasher:
    BOOTSEL_LABELS = {"RPI-RP2", "RP2350"}
    BOOTSEL_MARKERS = ("INFO_UF2.TXT", "INDEX.HTM")

    def __init__(self, project_root: str | Path | None = None) -> None:
        self._project_root = Path(project_root or Path.cwd())
        self._picotool_path = self._find_picotool()
        self._cancel_requested = False
        self._active_proc: subprocess.Popen[str] | None = None

    def request_cancel(self) -> None:
        self._cancel_requested = True
        proc = self._active_proc
        if proc is not None and proc.poll() is None:
            proc.kill()

    def overhead_profiles(self) -> list[OverheadFirmwareProfile]:
        return list(OVERHEAD_FIRMWARE_PROFILES.values())

    def resolve_firmware_path(self, profile_key: str) -> Path | None:
        profile = OVERHEAD_FIRMWARE_PROFILES.get(profile_key)
        if profile is None:
            return None
        if profile_key == "hyd_fuel":
            for pio_built in (
                self._project_root
                / "firmware"
                / "firmware-hyd-fuel"
                / ".pio"
                / "build"
                / "pico"
                / "firmware.uf2",
                self._project_root
                / "firmware-hyd-fuel"
                / ".pio"
                / "build"
                / "pico"
                / "firmware.uf2",
            ):
                if pio_built.exists():
                    return pio_built
        if profile_key == "ohp_air_cond":
            for pio_built in (
                self._project_root
                / "firmware"
                / "firmware-air-cond"
                / ".pio"
                / "build"
                / "pico"
                / "firmware.uf2",
                self._project_root
                / "firmware-air-cond"
                / ".pio"
                / "build"
                / "pico"
                / "firmware.uf2",
            ):
                if pio_built.exists():
                    return pio_built
        if profile_key == "ohp_light":
            for pio_built in (
                self._project_root
                / "firmware"
                / "firmware-ohp-light"
                / ".pio"
                / "build"
                / "pico"
                / "firmware.uf2",
                self._project_root
                / "firmware-ohp-light"
                / ".pio"
                / "build"
                / "pico"
                / "firmware.uf2",
            ):
                if pio_built.exists():
                    return pio_built
        built = (
            self._project_root
            / profile.project_dir
            / "build"
            / profile.uf2_name
        )
        if built.exists():
            return built
        if profile_key == "hyd_fuel":
            repo_path = FirmwareUpdater(self._project_root).resolve_firmware_path(
                "Hyd Fuel"
            )
            if repo_path is not None and repo_path.exists():
                return repo_path
        if profile_key == "ohp_air_cond":
            repo_path = FirmwareUpdater(self._project_root).resolve_firmware_path(
                "OHP-AIR-COND"
            )
            if repo_path is not None and repo_path.exists():
                return repo_path
        if profile_key == "ohp_light":
            repo_path = FirmwareUpdater(self._project_root).resolve_firmware_path(
                "OHP-LIGHT"
            )
            if repo_path is not None and repo_path.exists():
                return repo_path
        return None

    def resolve_source_path(self, profile_key: str) -> Path | None:
        profile = OVERHEAD_FIRMWARE_PROFILES.get(profile_key)
        if profile is None:
            return None
        candidates = []
        if profile_key == "hyd_fuel":
            candidates = [
                self._project_root
                / "firmware"
                / "firmware-hyd-fuel"
                / "HydFuel"
                / "HydFuel.ino",
                self._project_root / "firmware-hyd-fuel" / "HydFuel" / "HydFuel.ino",
            ]
        elif profile_key == "ohp_air_cond":
            candidates = [
                self._project_root
                / "firmware"
                / "firmware-air-cond"
                / "AIR_COND"
                / "AIR_COND.ino",
                self._project_root
                / "firmware-air-cond"
                / "AIR_COND"
                / "AIR_COND.ino",
            ]
        elif profile_key == "ohp_light":
            candidates = [
                self._project_root
                / "firmware"
                / "firmware-ohp-light"
                / "OHP_LIGHT"
                / "OHP_LIGHT.ino",
                self._project_root
                / "firmware-ohp-light"
                / "OHP_LIGHT"
                / "OHP_LIGHT.ino",
            ]
        for ino in candidates:
            if ino.is_file():
                return ino
        main_cpp = self._project_root / profile.project_dir / "src" / "main.cpp"
        return main_cpp if main_cpp.is_file() else None

    def default_firmware_display_path(self, profile_key: str) -> Path:
        source = self.resolve_source_path(profile_key)
        if source is not None:
            return source
        built = self.resolve_firmware_path(profile_key)
        if built is not None:
            return built
        profile = OVERHEAD_FIRMWARE_PROFILES[profile_key]
        return self._project_root / profile.project_dir / profile.uf2_name

    def firmware_status_label(self, profile_key: str, path: Path) -> str:
        try:
            mtime = path.stat().st_mtime
            stamp = time.strftime("%d.%m.%Y %H:%M", time.localtime(mtime))
        except OSError:
            stamp = "?"
        suffix = path.suffix.lower()
        if suffix in {".cpp", ".c", ".ino"}:
            return f"Quellcode: {path.name} — geändert {stamp} (wird beim Flashen gebaut)"
        return f"Firmware: {path.name} — gebaut {stamp}"

    def _sync_custom_source(self, profile_key: str, source_path: Path) -> tuple[bool, str]:
        target = self.resolve_source_path(profile_key)
        if target is None:
            return False, "Kein Standard-Quellpfad für dieses Overhead-Panel."
        try:
            if source_path.resolve() == target.resolve():
                return True, ""
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, target)
            return True, f"Quellcode übernommen: {source_path.name} → {target.name}"
        except OSError as exc:
            return False, f"Quellcode konnte nicht übernommen werden: {exc}"

    def _artifact_up_to_date(self, profile_key: str, artifact: Path) -> bool:
        if not artifact.is_file():
            return False
        try:
            artifact_mtime = artifact.stat().st_mtime
        except OSError:
            return False
        firmware_dir = self.firmware_project_dir(profile_key)
        for folder in (
            firmware_dir / "src",
            firmware_dir / "include",
            self._project_root / "firmware" / "firmware-hyd-fuel" / "HydFuel",
            self._project_root / "firmware-hyd-fuel" / "HydFuel",
            self._project_root / "firmware" / "firmware-air-cond" / "AIR_COND",
            self._project_root / "firmware-air-cond" / "AIR_COND",
            self._project_root / "firmware" / "firmware-ohp-light" / "OHP_LIGHT",
            self._project_root / "firmware-ohp-light" / "OHP_LIGHT",
        ):
            if not folder.is_dir():
                continue
            for path in folder.rglob("*"):
                if path.is_file() and path.stat().st_mtime > artifact_mtime:
                    return False
        for cfg in (firmware_dir / "CMakeLists.txt", firmware_dir / "build.ps1"):
            if cfg.is_file() and cfg.stat().st_mtime > artifact_mtime:
                return False
        return True

    def firmware_project_dir(self, profile_key: str) -> Path:
        profile = OVERHEAD_FIRMWARE_PROFILES[profile_key]
        return self._project_root / profile.project_dir

    def build_profile(
        self,
        profile_key: str,
        *,
        custom_source: str = "",
        force: bool = False,
    ) -> tuple[bool, str]:
        profile = OVERHEAD_FIRMWARE_PROFILES.get(profile_key)
        if profile is None:
            return False, f"Unbekanntes Overhead-Panel: {profile_key}"

        firmware_dir = self.firmware_project_dir(profile_key)
        build_note = ""
        if custom_source.strip():
            synced, sync_msg = self._sync_custom_source(profile_key, Path(custom_source))
            if not synced:
                return False, sync_msg
            if sync_msg:
                build_note = sync_msg
            force = True

        uf2 = self.resolve_firmware_path(profile_key)
        if not force and uf2 and self._artifact_up_to_date(profile_key, uf2):
            return True, (build_note + f"\n\nFirmware aktuell: {uf2}").strip()

        if profile_key in ("hyd_fuel", "ohp_air_cond", "ohp_light"):
            if profile_key == "hyd_fuel":
                pio_candidates = (
                    self._project_root / "firmware" / "firmware-hyd-fuel",
                    self._project_root / "firmware-hyd-fuel",
                )
            elif profile_key == "ohp_air_cond":
                pio_candidates = (
                    self._project_root / "firmware" / "firmware-air-cond",
                    self._project_root / "firmware-air-cond",
                )
            else:
                pio_candidates = (
                    self._project_root / "firmware" / "firmware-ohp-light",
                    self._project_root / "firmware-ohp-light",
                )
            pio_dir = next(
                (p for p in pio_candidates if (p / "platformio.ini").exists()),
                None,
            )
            if pio_dir is not None:
                cmd = [sys.executable, "-m", "platformio", "run"]
                try:
                    result = self._run_subprocess(cmd, cwd=str(pio_dir), timeout=600)
                except subprocess.TimeoutExpired:
                    return False, "PlatformIO-Build Timeout (10 Minuten) — Stopp gedrückt?"
                except OSError as exc:
                    return False, f"PlatformIO-Build-Fehler: {exc}"

                output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
                if self._cancel_requested:
                    return False, "Build/Flash abgebrochen."

                uf2_path = self.resolve_firmware_path(profile_key)
                if result.returncode == 0 and uf2_path and uf2_path.exists():
                    body = (output + f"\n\nFirmware: {uf2_path}").strip()
                    if build_note:
                        body = f"{build_note}\n\n{body}"
                    return True, body
                if uf2_path and uf2_path.exists():
                    body = (output + f"\n\nFirmware: {uf2_path}").strip()
                    if build_note:
                        body = f"{build_note}\n\n{body}"
                    return True, body
                return False, output or f"PlatformIO Build fehlgeschlagen (Exit {result.returncode})"

        build_script = firmware_dir / "build.ps1"
        if not build_script.exists():
            return False, f"Build-Skript nicht gefunden: {build_script}"

        command = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(build_script),
        ]
        try:
            result = self._run_subprocess(command, cwd=str(firmware_dir), timeout=600)
        except subprocess.TimeoutExpired:
            return False, "CMake-Build Timeout (10 Minuten) — Stopp gedrückt?"
        except OSError as exc:
            return False, f"Build-Fehler: {exc}"

        output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        if self._cancel_requested:
            return False, "Build/Flash abgebrochen."
        uf2 = self.resolve_firmware_path(profile_key)
        if result.returncode == 0 and uf2 and uf2.exists():
            body = (output + f"\n\nFirmware: {uf2}").strip()
            if build_note:
                body = f"{build_note}\n\n{body}"
            return True, body
        if uf2 and uf2.exists():
            body = (output + f"\n\nFirmware: {uf2}").strip()
            if build_note:
                body = f"{build_note}\n\n{body}"
            return True, body
        return False, output or f"Build fehlgeschlagen (Exit {result.returncode})"

    def build_and_flash_profile(
        self,
        profile_key: str,
        target_drive: str | None = None,
        *,
        custom_source: str = "",
    ) -> tuple[bool, str]:
        build_ok, build_out = self.build_profile(
            profile_key,
            custom_source=custom_source,
            force=bool(custom_source.strip()),
        )
        if not build_ok:
            return False, build_out

        uf2 = self.resolve_firmware_path(profile_key)
        if uf2 is None:
            return False, build_out + "\n\nUF2 nach Build nicht gefunden."

        flash_ok, flash_out = self.flash_uf2(uf2, target_drive)
        if flash_ok:
            return True, (build_out + "\n" + flash_out).strip()
        return False, (build_out + "\n" + flash_out).strip()

    @property
    def picotool_available(self) -> bool:
        return self._picotool_path is not None

    def detect_devices(self) -> list[PicoDeviceInfo]:
        devices: list[PicoDeviceInfo] = []
        devices.extend(self._detect_bootsel_drives())
        devices.extend(self._detect_serial_ports())
        return devices

    def detect_bootsel_devices(self) -> list[PicoDeviceInfo]:
        return self._detect_bootsel_drives()

    def flash_uf2(self, uf2_path: str | Path, target_drive: str | None = None) -> tuple[bool, str]:
        uf2 = Path(uf2_path)
        if not uf2.exists():
            return False, f"Datei nicht gefunden: {uf2}"

        if uf2.suffix.lower() != ".uf2":
            return False, "Bitte eine .uf2-Datei auswählen."

        if target_drive and _looks_like_serial_port(target_drive):
            return False, (
                f"'{target_drive}' ist ein COM-Port, kein BOOTSEL-Laufwerk.\n"
                "Halte BOOTSEL gedrückt, verbinde USB, lasse BOOTSEL los — "
                "dann erscheint RPI-RP2 als Laufwerk."
            )

        drive = target_drive
        if not drive:
            devices = self._detect_bootsel_drives()
            if not devices:
                return False, (
                    "Kein Pico im BOOTSEL-Modus gefunden.\n"
                    "Halte BOOTSEL gedrückt, verbinde USB, lasse BOOTSEL los."
                )
            drive = devices[0].path

        if not drive.endswith("\\") and not drive.endswith("/"):
            drive = drive + ("\\" if sys.platform == "win32" else "/")

        return self._copy_to_drive(uf2, drive)

    def flash_with_picotool(self, uf2_path: str | Path) -> tuple[bool, str]:
        if not self._picotool_path:
            return False, "picotool wurde nicht gefunden. Nutze BOOTSEL-Modus."

        uf2 = Path(uf2_path)
        if not uf2.exists():
            return False, f"Datei nicht gefunden: {uf2}"

        try:
            result = self._run_subprocess(
                [self._picotool_path, "load", str(uf2), "-f"],
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            return False, "picotool Timeout — Verbindung prüfen oder Stopp drücken."
        except OSError as exc:
            return False, f"picotool Fehler: {exc}"

        output = (result.stdout or "") + (result.stderr or "")
        if self._cancel_requested:
            return False, "Flash abgebrochen."
        if result.returncode == 0:
            return True, output.strip() or "Firmware erfolgreich geflasht."

        return False, output.strip() or f"picotool Exit-Code {result.returncode}"

    def _copy_to_drive(self, uf2: Path, drive: str) -> tuple[bool, str]:
        destination = Path(drive)
        if not destination.exists():
            return False, f"Laufwerk nicht gefunden: {drive}"

        if not self._is_bootsel_drive(destination):
            return False, (
                f"{drive} ist kein BOOTSEL-Laufwerk (RPI-RP2).\n"
                "Pico muss im BOOTSEL-Modus sein zum Flashen."
            )

        target = destination / uf2.name
        try:
            shutil.copy2(uf2, target)
        except OSError as exc:
            return False, f"Kopieren fehlgeschlagen: {exc}"

        time.sleep(1.5)
        if target.exists():
            return True, (
                f"Firmware kopiert nach {target}. Pico startet neu…\n"
                "→ Serial-Tab: „Ports aktualisieren“, [Pico] wählen (oft gleiche Nummer wie vorher)."
            )
        return True, (
            f"Firmware nach {target} geschrieben. Pico startet neu…\n"
            "→ Serial-Tab: „Ports aktualisieren“, [Pico] wählen (oft gleiche Nummer wie vorher)."
        )

    def _detect_bootsel_drives(self) -> list[PicoDeviceInfo]:
        devices: list[PicoDeviceInfo] = []
        seen_paths: set[str] = set()

        if sys.platform == "win32":
            try:
                import win32api
                import win32file
            except ImportError:
                return self._detect_bootsel_by_markers()

            drive_bits = win32file.GetLogicalDrives()
            for index in range(26):
                if not (drive_bits & (1 << index)):
                    continue
                letter = chr(ord("A") + index)
                root = f"{letter}:\\"
                if root in seen_paths:
                    continue

                label = ""
                try:
                    volume_info = win32api.GetVolumeInformation(root)
                    label = volume_info[0]
                except win32api.error:
                    pass

                if label in self.BOOTSEL_LABELS or self._is_bootsel_drive(Path(root)):
                    devices.append(PicoDeviceInfo(mode="BOOTSEL", path=root, label=label or "RPI-RP2"))
                    seen_paths.add(root)
            return devices

        return self._detect_bootsel_by_markers()

    def _detect_bootsel_by_markers(self) -> list[PicoDeviceInfo]:
        devices: list[PicoDeviceInfo] = []
        if sys.platform == "win32":
            for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                root = Path(f"{letter}:\\")
                if root.exists() and self._is_bootsel_drive(root):
                    devices.append(PicoDeviceInfo(mode="BOOTSEL", path=str(root), label="RPI-RP2"))
        return devices

    def _is_bootsel_drive(self, root: Path) -> bool:
        for marker in self.BOOTSEL_MARKERS:
            if (root / marker).exists():
                return True
        return False

    def _detect_serial_ports(self) -> list[PicoDeviceInfo]:
        from app.services.serial_devices import list_serial_ports

        devices: list[PicoDeviceInfo] = []
        for port in list_serial_ports():
            devices.append(
                PicoDeviceInfo(
                    mode="Serial",
                    path=port.port,
                    label=port.description or port.port,
                    serial_port=port.port,
                    vid=port.vid,
                    pid=port.pid,
                )
            )
        return devices

    def _find_picotool(self) -> str | None:
        found = shutil.which("picotool")
        if found:
            return found

        common_paths = [
            Path.home() / ".pico-sdk" / "picotool" / "picotool.exe",
            Path("C:/Program Files/Raspberry Pi/Pico SDK v1.5.1/picotool/picotool.exe"),
        ]
        for candidate in common_paths:
            if candidate.exists():
                return str(candidate)
        return None

    def _run_subprocess(
        self,
        command: list[str],
        *,
        timeout: int,
        cwd: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        self._cancel_requested = False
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


def _looks_like_serial_port(path: str) -> bool:
    upper = path.upper()
    return upper.startswith("COM") or "SERIAL" in upper
