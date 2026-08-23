"""Apply NVIDIA Control Panel / driver profile settings for MSFS."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NIP_PATH = ROOT / "nvidia" / "msfs2024_rtx3060_best.nip"
INSPECTOR_DIR = ROOT / "tools" / "nvidiaProfileInspector"
INSPECTOR_EXE = INSPECTOR_DIR / "nvidiaProfileInspector.exe"
INSPECTOR_ZIP_URL = (
    "https://github.com/Orbmu2k/nvidiaProfileInspector/releases/download/"
    "v3.0.2.1/nvidiaProfileInspector.zip"
)


NVIDIA_SETTING_SUMMARY = [
    ("Power management mode", "Prefer maximum performance"),
    ("Texture filtering - Quality", "High quality"),
    ("Anisotropic filtering", "Application-controlled (MSFS 16x)"),
    ("Antialiasing", "Application-controlled (DLSS in MSFS)"),
    ("Low Latency / Max pre-rendered frames", "On / 1 (niedrige Latenz)"),
    ("Vertical Sync", "Force off"),
    ("Maximum FPS", "Aus (kein Treiber-Cap – verhindert langsame Ladebildschirme)"),
    ("Preferred refresh rate", "Highest available"),
    ("Threaded optimization", "On"),
    ("Shader Cache", "On"),
]


@dataclass(frozen=True)
class NvidiaApplyResult:
    ok: bool
    message: str
    details: list[str]


def detect_nvidia_gpu() -> tuple[bool, str]:
    """Return (found, description)."""
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            result = subprocess.run(
                [
                    smi,
                    "--query-gpu=name,driver_version,memory.total",
                    "--format=csv,noheader",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            line = (result.stdout or "").strip().splitlines()
            if line:
                return True, line[0].strip()
        except (OSError, subprocess.TimeoutExpired):
            pass

    # Fallback via PowerShell CIM
    try:
        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_VideoController | "
                "Where-Object { $_.Name -match 'NVIDIA' } | "
                "Select-Object -First 1).Name",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        name = (result.stdout or "").strip()
        if name:
            return True, name
    except (OSError, subprocess.TimeoutExpired):
        pass
    return False, "Keine NVIDIA-GPU gefunden"


def ensure_inspector() -> Path:
    if INSPECTOR_EXE.exists():
        return INSPECTOR_EXE

    INSPECTOR_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = ROOT / "tools" / "nvidiaProfileInspector.zip"
    try:
        import urllib.request

        urllib.request.urlretrieve(INSPECTOR_ZIP_URL, zip_path)
    except Exception as exc:  # noqa: BLE001
        raise FileNotFoundError(
            "NVIDIA Profile Inspector fehlt und Download fehlgeschlagen: " + str(exc)
        ) from exc

    shutil.unpack_archive(str(zip_path), str(INSPECTOR_DIR))
    if not INSPECTOR_EXE.exists():
        raise FileNotFoundError(f"Inspector nach Download nicht gefunden: {INSPECTOR_EXE}")
    return INSPECTOR_EXE


def nvidia_settings_preview() -> str:
    lines = ["NVIDIA-Profil für MSFS (RTX 3060 optimiert):", ""]
    for label, value in NVIDIA_SETTING_SUMMARY:
        lines.append(f"• {label}: {value}")
    lines.append("")
    lines.append("Ziele: FlightSimulator2024.exe und FlightSimulator.exe")
    return "\n".join(lines)


def _run_inspector_import(exe: Path, nip: Path) -> tuple[int, str]:
    """
    Import .nip via NVIDIA Profile Inspector.
    Tries normal start first; on elevation requirement uses UAC (RunAs).
    """
    args = ["-silentImport", str(nip)]
    try:
        result = subprocess.run(
            [str(exe), *args],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        msg = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        return result.returncode, msg
    except OSError as exc:
        # WinError 740 = needs elevation
        if getattr(exc, "winerror", None) != 740 and "740" not in str(exc):
            raise

    # Elevated import (UAC prompt). -Wait so we know when it finished.
    ps = (
        f"$p = Start-Process -FilePath '{exe}' "
        f"-ArgumentList @('-silentImport','{nip}') "
        f"-Verb RunAs -Wait -PassThru; exit $p.ExitCode"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    msg = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
    # If user cancels UAC, PowerShell often returns non-zero.
    return result.returncode, msg or "Elevated import finished (check NVIDIA Control Panel)."


def apply_nvidia_msfs_profile() -> NvidiaApplyResult:
    found, gpu = detect_nvidia_gpu()
    if not found:
        return NvidiaApplyResult(False, gpu, [])

    if not NIP_PATH.exists():
        return NvidiaApplyResult(False, f".nip fehlt: {NIP_PATH}", [])

    try:
        exe = ensure_inspector()
    except FileNotFoundError as exc:
        return NvidiaApplyResult(False, str(exc), [])

    details = [f"GPU: {gpu}", f"Profil: {NIP_PATH.name}", f"Tool: {exe}"]
    try:
        code, msg = _run_inspector_import(exe, NIP_PATH)
    except subprocess.TimeoutExpired:
        return NvidiaApplyResult(False, "NVIDIA Profile Inspector Timeout", details)
    except OSError as exc:
        return NvidiaApplyResult(False, f"Konnte Inspector nicht starten: {exc}", details)

    details.append(f"Exit-Code: {code}")
    if msg:
        details.append(msg)

    if code != 0:
        return NvidiaApplyResult(
            False,
            "Import fehlgeschlagen oder UAC abgebrochen. Bitte erneut versuchen und Admin bestätigen.",
            details,
        )

    return NvidiaApplyResult(
        True,
        "NVIDIA-Profil für MSFS übernommen (Prefer Max Performance, Low Latency, DLSS app-controlled).",
        details + [f"{k}: {v}" for k, v in NVIDIA_SETTING_SUMMARY],
    )
