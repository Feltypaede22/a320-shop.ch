"""Sole RMP writer: deactivate OHP-RMP* entries in MobiFlight .mcc projects.

MobiFlight WASM cannot stop Connector modules. When this bridge owns the
pedestal RMP COM ports, active OHP-RMP1/OHP-RMP2 InputConfigItems in
PED-Fenix.mcc still compete for the same Fenix LVars if Connector runs that
project. Patching Active=false once (with backup) makes the bridge the sole
writer without a manual UI toggle each session.
"""
from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

_log = logging.getLogger(__name__)

_OHP_RMP_PREFIXES = ("OHP-RMP1", "OHP-RMP2", "OHP-RMP")

_DEFAULT_MCC_CANDIDATES = (
    Path(r"E:\MSFS\Dateien msfs\config mobi\Ped\PED-Fenix.mcc"),
    Path(r"E:\MSFS\Dateien msfs\neues backup\config mobi\Ped\PED-Fenix.mcc"),
)


@dataclass
class RmpGuardResult:
    ok: bool
    path: str = ""
    disabled: int = 0
    already_off: int = 0
    backup_path: str = ""
    changed: bool = False
    connector_running: bool = False
    message: str = ""
    errors: list[str] = field(default_factory=list)


def _module_is_ohp_rmp(serial: str) -> bool:
    text = (serial or "").strip().upper()
    if not text:
        return False
    return any(text.startswith(prefix.upper()) for prefix in _OHP_RMP_PREFIXES)


def _candidate_paths(explicit: str | None = None) -> list[Path]:
    out: list[Path] = []
    if explicit and str(explicit).strip():
        out.append(Path(str(explicit).strip()))
    out.extend(_DEFAULT_MCC_CANDIDATES)
    # Deduplicate while preserving order.
    seen: set[str] = set()
    unique: list[Path] = []
    for path in out:
        key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def find_ped_fenix_mcc(explicit: str | None = None) -> Path | None:
    for path in _candidate_paths(explicit):
        if path.is_file():
            return path
    return None


def is_mobiflight_connector_running() -> bool:
    try:
        import psutil  # type: ignore
    except Exception:
        psutil = None
    if psutil is not None:
        try:
            for proc in psutil.process_iter(["name"]):
                name = str(proc.info.get("name") or "").lower()
                if "mobiflight" in name and "connector" in name:
                    return True
                if name in {"mobiflightconnector.exe", "mobiflight connector.exe"}:
                    return True
        except Exception:
            pass
    # Fallback without psutil.
    try:
        import subprocess

        completed = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq MobiFlightConnector.exe", "/NH"],
            capture_output=True,
            timeout=3,
            check=False,
        )
        text = (completed.stdout or b"").decode("utf-8", errors="ignore").lower()
        return "mobiflightconnector.exe" in text
    except Exception:
        return False


def disable_ohp_rmp_in_mcc(
    path: Path,
    *,
    create_backup: bool = True,
) -> RmpGuardResult:
    """Set Active=false on every ConfigItem bound to OHP-RMP1/OHP-RMP2."""
    result = RmpGuardResult(ok=False, path=str(path))
    if not path.is_file():
        result.errors.append(f"Datei fehlt: {path}")
        result.message = result.errors[0]
        return result

    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception as exc:
        result.errors.append(f"MCC lesen fehlgeschlagen: {exc}")
        result.message = result.errors[0]
        return result

    config_files = data.get("ConfigFiles")
    if not isinstance(config_files, list):
        result.errors.append("Ungültiges MCC: kein ConfigFiles[]")
        result.message = result.errors[0]
        return result

    disabled = 0
    already_off = 0
    for cfg in config_files:
        if not isinstance(cfg, dict):
            continue
        items = cfg.get("ConfigItems")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            serial = str(item.get("ModuleSerial") or "")
            if not _module_is_ohp_rmp(serial):
                continue
            if item.get("Active"):
                item["Active"] = False
                disabled += 1
            else:
                already_off += 1

    result.disabled = disabled
    result.already_off = already_off
    result.changed = disabled > 0

    if result.changed and create_backup:
        backup = path.with_suffix(path.suffix + ".bak-bridge-rmp")
        if not backup.exists():
            try:
                shutil.copy2(path, backup)
                result.backup_path = str(backup)
            except Exception as exc:
                result.errors.append(f"Backup fehlgeschlagen: {exc}")
        else:
            result.backup_path = str(backup)

    if result.changed:
        try:
            path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except Exception as exc:
            result.errors.append(f"MCC schreiben fehlgeschlagen: {exc}")
            result.message = result.errors[-1]
            return result

    result.ok = True
    result.connector_running = is_mobiflight_connector_running()
    if result.changed:
        result.message = (
            f"OHP-RMP in {path.name}: {disabled} Einträge AUS "
            f"({already_off} waren schon aus)"
        )
        if result.connector_running:
            result.message += (
                " — MobiFlight Connector läuft: Projekt einmal neu laden "
                "oder Connector neu starten, sonst bleibt der alte Stand im Speicher."
            )
    else:
        result.message = (
            f"OHP-RMP in {path.name}: bereits AUS ({already_off} Einträge)"
        )
        if result.connector_running:
            result.message += (
                " — Connector läuft; bei Chaos Projekt neu laden."
            )
    return result


def ensure_bridge_owns_rmp(*, mcc_path: str | None = None) -> RmpGuardResult:
    """Find PED-Fenix.mcc and deactivate OHP-RMP* so the bridge is sole writer."""
    path = find_ped_fenix_mcc(mcc_path)
    if path is None:
        result = RmpGuardResult(
            ok=False,
            message=(
                "PED-Fenix.mcc nicht gefunden — OHP-RMP1/2 können nicht "
                "automatisch deaktiviert werden. Pfad unter Einstellungen setzen "
                "oder Datei nach E:\\MSFS\\Dateien msfs\\config mobi\\Ped\\ legen."
            ),
        )
        result.errors.append(result.message)
        _log.warning("%s", result.message)
        return result

    result = disable_ohp_rmp_in_mcc(path)
    if result.ok:
        _log.info("[RMP-Guard] %s", result.message)
    else:
        _log.warning("[RMP-Guard] %s", result.message)
    return result


def enable_ohp_rmp_in_mcc(path: Path) -> RmpGuardResult:
    """Set Active=true on OHP-RMP* items — MobiFlight wieder alleiniger Writer."""
    result = RmpGuardResult(ok=False, path=str(path))
    if not path.is_file():
        result.errors.append(f"Datei fehlt: {path}")
        result.message = result.errors[0]
        return result
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        result.errors.append(f"MCC lesen fehlgeschlagen: {exc}")
        result.message = result.errors[0]
        return result

    config_files = data.get("ConfigFiles")
    if not isinstance(config_files, list):
        result.errors.append("Ungültiges MCC: kein ConfigFiles[]")
        result.message = result.errors[0]
        return result

    enabled = 0
    already_on = 0
    for cfg in config_files:
        if not isinstance(cfg, dict):
            continue
        items = cfg.get("ConfigItems")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            serial = str(item.get("ModuleSerial") or "")
            if not _module_is_ohp_rmp(serial):
                continue
            if item.get("Active"):
                already_on += 1
            else:
                item["Active"] = True
                enabled += 1

    result.disabled = 0
    result.already_off = already_on
    result.changed = enabled > 0
    if result.changed:
        try:
            path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except Exception as exc:
            result.errors.append(f"MCC schreiben fehlgeschlagen: {exc}")
            result.message = result.errors[-1]
            return result

    result.ok = True
    result.connector_running = is_mobiflight_connector_running()
    if result.changed:
        result.message = (
            f"OHP-RMP in {path.name}: {enabled} Einträge wieder AN "
            f"(Bridge zu — MobiFlight darf RMP wieder übernehmen)"
        )
        if result.connector_running:
            result.message += " — Connector: Projekt einmal neu laden."
    else:
        result.message = (
            f"OHP-RMP in {path.name}: bereits AN ({already_on} Einträge)"
        )
    return result


def restore_ohp_rmp_for_mobiflight(*, mcc_path: str | None = None) -> RmpGuardResult:
    """Beim App-/Bridge-Stopp: OHP-RMP wieder aktivieren."""
    path = find_ped_fenix_mcc(mcc_path)
    if path is None:
        return RmpGuardResult(
            ok=False,
            message="PED-Fenix.mcc nicht gefunden — OHP-RMP nicht wiederhergestellt.",
        )
    result = enable_ohp_rmp_in_mcc(path)
    if result.ok:
        _log.info("[RMP-Guard] %s", result.message)
    else:
        _log.warning("[RMP-Guard] %s", result.message)
    return result
