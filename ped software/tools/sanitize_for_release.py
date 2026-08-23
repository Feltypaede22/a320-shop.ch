"""Kunden-Release: COM-Ports und EEPROM-SNs aus Versanddaten entfernen.

ZWINGEND vor Inno/PyInstaller: sonst landen Entwickler-COMs und EEPROM-SNs
beim Kunden. Ports/SNs kommen erst beim ersten Einstecken des Panels.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_EEPROM_SN_RE = re.compile(r"^[A-F0-9]{8,}$", re.IGNORECASE)
# z.B. "ACP/ SN-E462…", "Chrono/ SN-8e8-992", "RMP/SN-ABC"
_MODULE_SN_TAIL_RE = re.compile(r"\s*/\s*SN[-:].*$", re.IGNORECASE)
_COM_PORT_RE = re.compile(r"^COM\d+$", re.IGNORECASE)


def _is_eeprom_sn(value: str) -> bool:
    text = (value or "").strip().upper()
    if text.startswith("SN-"):
        text = text[3:]
    return bool(text and _EEPROM_SN_RE.match(text))


def _strip_module_sn(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    cleaned = _MODULE_SN_TAIL_RE.sub("", text).strip()
    return cleaned or text


def sanitize_pcbs_payload(data: dict) -> int:
    changed = 0
    boards = data.get("boards")
    if not isinstance(boards, list):
        return 0
    for board in boards:
        if not isinstance(board, dict):
            continue
        for key in ("serial_port", "last_serial_port", "usb_serial"):
            if str(board.get(key) or "").strip():
                board[key] = ""
                changed += 1
        if board.get("usb_connected"):
            board["usb_connected"] = False
            changed += 1
        if board.get("msfs_active"):
            board["msfs_active"] = False
            changed += 1
        module_serial = str(board.get("module_serial") or "").strip()
        module_name = str(board.get("module_name") or board.get("name") or "").strip()
        # EEPROM-SN darf im Versand nie vorkommmen — erst beim ersten Einstecken.
        if _is_eeprom_sn(module_serial) or "/ SN-" in module_serial.upper() or "/SN-" in module_serial.upper():
            board["module_serial"] = ""
            changed += 1
        elif module_serial and module_serial.upper() != module_name.upper():
            # Fremde Werte (alte SN-Reste) entfernen; Panel-Name darf bleiben.
            if any(ch.isdigit() for ch in module_serial) and len(module_serial) >= 6:
                board["module_serial"] = ""
                changed += 1
    return changed


def sanitize_mapping_payload(data: dict) -> int:
    changed = 0

    def _walk(node: object) -> None:
        nonlocal changed
        if isinstance(node, dict):
            if "module" in node and isinstance(node["module"], str):
                cleaned = _strip_module_sn(node["module"])
                if cleaned != node["module"]:
                    node["module"] = cleaned
                    changed += 1
            for value in node.values():
                _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(data)
    return changed


def _load_json(path: Path) -> object | None:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"WARN: {path}: {exc}")
        return None


def _save_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def sanitize_tree(root: Path) -> dict[str, int]:
    stats = {"pcbs": 0, "mappings": 0, "flash_history": 0, "files": 0}

    pcbs_candidates = [
        root / "data" / "pcbs.json",
        root / "_internal" / "data" / "pcbs.json",
    ]
    for path in pcbs_candidates:
        if not path.is_file():
            continue
        payload = _load_json(path)
        if not isinstance(payload, dict):
            continue
        n = sanitize_pcbs_payload(payload)
        _save_json(path, payload)
        stats["pcbs"] += n
        stats["files"] += 1
        print(f"OK pcbs: {path} ({n} Felder geleert)")

    mapping_dirs = [
        root / "config" / "mappings",
        root / "_internal" / "config" / "mappings",
        root / "config",
        root / "_internal" / "config",
    ]
    seen: set[Path] = set()
    for folder in mapping_dirs:
        if not folder.is_dir():
            continue
        for path in folder.glob("*.json"):
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            payload = _load_json(path)
            if not isinstance(payload, dict):
                continue
            # Nur Mapping-/Fenix-Dateien mit module-Feldern anfassen.
            name = path.name.lower()
            if name in {"pcbs.json", "flash_history.json"}:
                continue
            n = sanitize_mapping_payload(payload)
            if n:
                _save_json(path, payload)
                stats["mappings"] += n
                stats["files"] += 1
                print(f"OK mapping: {path} ({n} SN-Eintraege entfernt)")

    flash_candidates = [
        root / "data" / "flash_history.json",
        root / "_internal" / "data" / "flash_history.json",
    ]
    for path in flash_candidates:
        if not path.is_file():
            continue
        _save_json(path, [])
        stats["flash_history"] += 1
        stats["files"] += 1
        print(f"OK flash_history geleert: {path}")

    return stats


def verify_tree(root: Path) -> list[str]:
    """Findet verbliebene COM/EEPROM-Spuren in Versanddaten."""
    problems: list[str] = []
    scan_roots = [
        root / "data",
        root / "_internal" / "data",
        root / "config",
        root / "_internal" / "config",
    ]
    for folder in scan_roots:
        if not folder.is_dir():
            continue
        for path in folder.rglob("*.json"):
            try:
                text = path.read_text(encoding="utf-8-sig")
            except OSError:
                continue
            # COM-Ports nur in data/ kritisch (Mappings enthalten keine echten Ports)
            rel = str(path).replace("\\", "/").lower()
            if "/data/" in rel:
                if _COM_PORT_RE.search(text) or re.search(r'"COM\d+"', text, re.I):
                    problems.append(f"{path}: COM-Port gefunden")
                if re.search(r'"usb_serial"\s*:\s*"[^"]+"', text):
                    problems.append(f"{path}: usb_serial nicht leer")
                if re.search(r'"last_serial_port"\s*:\s*"[^"]+"', text):
                    problems.append(f"{path}: last_serial_port nicht leer")
                if re.search(r'"serial_port"\s*:\s*"COM\d+"', text, re.I):
                    problems.append(f"{path}: serial_port gesetzt")
            if re.search(r"/\s*SN[-:]", text, re.I):
                problems.append(f"{path}: Mapping enthaelt EEPROM-SN")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sanitize SkyPanel release data")
    parser.add_argument(
        "roots",
        nargs="*",
        type=Path,
        help="Zielordner (Repo-Root und/oder Staging)",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Nur pruefen, nichts schreiben",
    )
    args = parser.parse_args(argv)
    roots = args.roots or [Path.cwd()]
    total_files = 0
    for root in roots:
        root = root.resolve()
        if not root.exists():
            print(f"FEHLER: Ordner fehlt: {root}")
            return 1
        print(f"=== Sanitize: {root}")
        if args.verify_only:
            problems = verify_tree(root)
        else:
            stats = sanitize_tree(root)
            total_files += stats["files"]
            problems = verify_tree(root)
        if problems:
            print("FEHLER: Versanddaten noch nicht sauber:")
            for item in problems:
                print(f"  - {item}")
            return 2
        print("Verify OK — keine COM-Ports / EEPROM-SNs in Versanddaten.")
    print(f"Fertig ({total_files} Dateien bearbeitet).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
