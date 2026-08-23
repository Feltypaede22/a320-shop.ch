#!/usr/bin/env python3
"""
MSFS Add-on Sync: Pi (Samba) → Community-Ordner

1  Samba-Zugriff auf PI_SHARE
2  Netzverbindung zum Pi prüfen
3  Entpackte Add-on-Ordner suchen
4  Nach COMMUNITY_DIR verschieben
5  Vorhandene Add-ons sauber überschreiben
6  Nur Ordner mit manifest.json / layout.json
7  Log: Name + Zielpfad
8  Keine Add-ons → still beenden (Exit 0)
9  Nach Erfolg: leere Ordner + Archive (.zip/.rar/.7z) im Pi-Ordner löschen
10 Pfade oben konfigurierbar
11 Doppelklick via sync_addons_from_pi.bat
12 Am Ende auf Tastendruck warten (Fenster bleibt offen)
13 Kurze Zusammenfassung: wie viele Add-ons verschoben wurden
14 Robust bei Netzabbrüchen + klare Fehlermeldungen
15 Keine Administrator-Rechte nötig
16 Funktioniert auch bei laufendem MSFS (Warnung, kein Abbruch)
17 Leicht erweiterbar (Hooks / klare Abschnitte für neue Features)
"""

from __future__ import annotations

import os
import shutil
import socket
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

# =============================================================================
# KONFIGURATION (Punkt 10) — hier anpassen
# =============================================================================
PI_HOST = "192.168.1.50"
PI_SHARE = r"\\192.168.1.50\flusi_downloads"

# None = automatisch ersten vorhandenen Community-Ordner nehmen.
# Sonst festen Pfad setzen, z.B.:
# COMMUNITY_DIR = Path(r"D:\MSFS\Community")
COMMUNITY_DIR: Path | None = None

# Suchreihenfolge wenn COMMUNITY_DIR = None
_LOCAL = Path(os.environ.get("LOCALAPPDATA", ""))
COMMUNITY_CANDIDATES = (
    _LOCAL / "Packages" / "Microsoft.Limitless_8wekyb3d8bbwe" / "LocalCache" / "Packages" / "Community",  # MSFS 2024
    _LOCAL / "Packages" / "Microsoft.FlightSimulator_8wekyb3d8bbwe" / "LocalCache" / "Packages" / "Community",  # MSFS 2020
)

PING_TIMEOUT_S = 2.0
SHARE_WAIT_S = 8.0
# Punkt 14: Retries bei SMB-/Netzfehlern
RETRY_COUNT = 3
RETRY_DELAY_S = 2.0
ARCHIVE_SUFFIXES = {".zip", ".rar", ".7z"}
# =============================================================================
# ERWEITERUNGEN (Punkt 17) — hier später Features andocken
# Beispiele: Discord/Telegram-Notify, Dry-Run, Extra-Quellen, Filter …
# =============================================================================
DRY_RUN = False  # True = nur anzeigen, nichts verschieben/löschen


def on_addons_found(addons: list[Path]) -> None:
    """Hook: nach der Suche (z.B. Filter, UI, Log-Datei)."""
    return None


def on_addon_moved(name: str, dest: Path) -> None:
    """Hook: nach jedem erfolgreichen Verschieben."""
    return None


def on_sync_finished(moved: list[str], failed: list[str]) -> None:
    """Hook: am Ende (z.B. Benachrichtigung)."""
    return None


# =============================================================================

T = TypeVar("T")


def resolve_community_dir() -> Path | None:
    if COMMUNITY_DIR is not None:
        return COMMUNITY_DIR if COMMUNITY_DIR.is_dir() else None
    for cand in COMMUNITY_CANDIDATES:
        if cand.is_dir():
            return cand
    return None


def log(msg: str = "") -> None:
    print(msg, flush=True)


def wait_for_key() -> None:
    """Punkt 12: Fenster nach Doppelklick offen halten."""
    log()
    try:
        input("Fertig — Taste drücken zum Beenden …")
    except EOFError:
        pass


def running_as_admin() -> bool:
    """Nur Info — Skript braucht keine Elevation (Punkt 15)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def msfs_running() -> list[str]:
    """Punkt 16: laufende MSFS-Prozesse erkennen (kein Abbruch)."""
    names = {
        "FlightSimulator.exe",
        "FlightSimulator2024.exe",
        "MicrosoftFlightSimulator.exe",
    }
    found: list[str] = []
    if sys.platform != "win32":
        return found
    try:
        import subprocess

        r = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in (r.stdout or "").splitlines():
            # "FlightSimulator.exe","1234",...
            part = line.split(",", 1)[0].strip().strip('"')
            if part in names and part not in found:
                found.append(part)
    except Exception:
        pass
    return found


def explain_error(exc: BaseException) -> str:
    """Punkt 14: verständliche Meldung statt roher WinError."""
    if isinstance(exc, TimeoutError):
        return "Zeitüberschreitung — Pi antwortet nicht (Netzwerk/WLAN prüfen)."
    if isinstance(exc, PermissionError):
        return f"Keine Berechtigung: {exc}"
    if isinstance(exc, FileNotFoundError):
        return f"Pfad nicht gefunden: {exc.filename or exc}"
    if isinstance(exc, ConnectionError):
        return f"Verbindung abgebrochen: {exc}"
    if isinstance(exc, OSError):
        win = getattr(exc, "winerror", None)
        # Häufige Windows/SMB-Codes
        hints = {
            53: "Netzwerkpfad nicht gefunden (Pi aus / falsche IP / Samba down).",
            64: "Netzwerkname nicht mehr verfügbar (Verbindung weggebrochen).",
            67: "Netzwerkname nicht gefunden (Freigabe-Name prüfen).",
            86: "Falsches Passwort für Netzwerkfreigabe.",
            1219: "Mehrfachverbindung zur Freigabe mit anderen Credentials — net use trennen.",
            1326: "Login fehlgeschlagen (Benutzer/Passwort für Samba).",
            59: "Unerwarteter Netzwerkfehler — erneut versuchen.",
            1231: "Netzwerkverbindung fehlgeschlagen.",
            32: "Datei belegt (MSFS hält das Add-on offen?) — Sync erneut oder MSFS neu starten.",
            33: "Datei gesperrt — MSFS neu starten und Sync wiederholen.",
            145: "Ordner nicht leer / gesperrt — oft durch laufendes MSFS.",
        }
        if win in hints:
            return f"{hints[win]} (WinError {win})"
        return f"Systemfehler: {exc}"
    return str(exc)


def is_network_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, OSError):
        win = getattr(exc, "winerror", None)
        if win in {53, 59, 64, 67, 1231, 10054, 10060}:
            return True
        if exc.errno in {errno for errno in (110, 113, 101, 104, 32)}:
            return True
    return False


def with_retry(action: str, fn: Callable[[], T], retries: int = RETRY_COUNT) -> T:
    """Punkt 14: bei Netzfehlern erneut versuchen."""
    last: BaseException | None = None
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            if not is_network_error(exc) or attempt >= retries:
                break
            log(f"  [Retry {attempt}/{retries}] {action}: {explain_error(exc)}")
            # Pi kurz erneut anpingen
            if not pi_reachable(PI_HOST):
                log(f"  … Pi {PI_HOST} gerade offline, warte {RETRY_DELAY_S:.0f}s …")
            time.sleep(RETRY_DELAY_S)
    assert last is not None
    raise last


def pi_reachable(host: str, timeout: float = PING_TIMEOUT_S) -> bool:
    """Punkt 2: Erreichbarkeit über SMB-Ports."""
    for port in (445, 139):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def wait_for_share(share: Path, seconds: float = SHARE_WAIT_S) -> bool:
    deadline = time.time() + seconds
    last_err: str | None = None
    while time.time() < deadline:
        try:
            if share.is_dir():
                next(share.iterdir(), None)
                return True
        except OSError as exc:
            last_err = explain_error(exc)
        time.sleep(0.5)
    if last_err:
        log(f"       Letzter Fehler: {last_err}")
    return False


def is_msfs_addon(folder: Path) -> bool:
    """Punkt 6: gültiges Community-Paket."""
    return (folder / "manifest.json").is_file() or (folder / "layout.json").is_file()


def find_addons(root: Path) -> list[Path]:
    """Punkt 3: entpackte Add-ons im Pi-Ordner."""
    found: list[Path] = []
    if not root.is_dir():
        return found

    if is_msfs_addon(root):
        return [root]

    def list_dirs(path: Path) -> list[Path]:
        return sorted(p for p in path.iterdir() if p.is_dir())

    try:
        children = with_retry("Ordnerliste lesen", lambda: list_dirs(root))
    except OSError as exc:
        log(f"[FEHLER] Pi-Ordner nicht lesbar: {explain_error(exc)}")
        return found

    for child in children:
        try:
            if is_msfs_addon(child):
                found.append(child)
                continue
            nested = [
                p
                for p in with_retry(f"Scan {child.name}", lambda c=child: list(c.iterdir()))
                if p.is_dir() and is_msfs_addon(p)
            ]
        except OSError as exc:
            log(f"  Warnung: {child.name} übersprungen — {explain_error(exc)}")
            continue
        if len(nested) == 1:
            found.append(nested[0])
        else:
            found.extend(nested)

    uniq: dict[str, Path] = {}
    for p in found:
        try:
            uniq[str(p.resolve())] = p
        except OSError:
            uniq[str(p)] = p
    return list(uniq.values())


def remove_tree(path: Path) -> None:
    if not path.exists():
        return
    shutil.rmtree(path, ignore_errors=False)


def move_addon(src: Path, community: Path) -> Path:
    """Punkt 4+5: verschieben, bei Konflikt Zielordner löschen dann move."""
    dest = community / src.name

    if DRY_RUN:
        log(f"  [DRY-RUN] würde verschieben → {dest}")
        return dest

    def _do() -> Path:
        if dest.exists():
            log(f"  Überschreibe bestehend: {dest}")
            remove_tree(dest)
        try:
            src.rename(dest)
        except OSError:
            # Über SMB oft robuster
            shutil.copytree(src, dest)
            remove_tree(src)
        return dest

    return with_retry(f"Verschieben {src.name}", _do)


def cleanup_pi_folder(root: Path, moved_sources: list[Path]) -> None:
    """Punkt 9: leere Ordner + Archive entfernen."""
    for src in moved_sources:
        parent = src.parent
        if parent == root or not str(parent).startswith(str(root)):
            continue
        try:
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                log(f"  Leerer Ordner entfernt: {parent}")
        except OSError as exc:
            log(f"  Cleanup Parent: {explain_error(exc)}")

    try:
        entries = with_retry("Cleanup-Liste", lambda: list(root.iterdir()))
    except OSError as exc:
        log(f"  Cleanup abgebrochen: {explain_error(exc)}")
        return

    for entry in entries:
        try:
            if entry.is_file() and entry.suffix.lower() in ARCHIVE_SUFFIXES:
                entry.unlink()
                log(f"  Archiv gelöscht: {entry.name}")
            elif entry.is_dir() and not any(entry.iterdir()):
                entry.rmdir()
                log(f"  Leerer Ordner entfernt: {entry.name}")
        except OSError as exc:
            log(f"  Cleanup übersprungen ({entry.name}): {explain_error(exc)}")


def main() -> int:
    community = resolve_community_dir()

    log("=== MSFS Add-on Sync (Pi → Community) ===")
    log(f"Pi-Share : {PI_SHARE}")
    log(f"Community: {community or '(nicht gefunden)'}")
    # Punkt 15: bewusst ohne Admin; Hinweis falls trotzdem elevated gestartet
    if running_as_admin():
        log("Hinweis  : Als Admin gestartet — normalerweise nicht nötig.")
    # Punkt 16: MSFS offen → trotzdem weiter, nur warnen
    running = msfs_running()
    if running:
        log(f"Hinweis  : MSFS läuft ({', '.join(running)}) — Sync geht weiter.")
        log("           Neue/ersetzte Add-ons oft erst nach MSFS-Neustart aktiv.")
    log()

    # Punkt 2
    log(f"[1/4] Prüfe Verbindung zu {PI_HOST} …")
    if not pi_reachable(PI_HOST):
        log(f"[FEHLER] Pi nicht erreichbar ({PI_HOST}).")
        log("         → Pi eingeschaltet? Gleiches WLAN/LAN? IP richtig?")
        return 1
    log("       OK — Pi erreichbar.")

    share = Path(PI_SHARE)
    if not wait_for_share(share):
        log(f"[FEHLER] Samba-Freigabe nicht erreichbar: {PI_SHARE}")
        log("         → Freigabe 'flusi_downloads' aktiv? Windows-Anmeldung (net use)?")
        return 1
    log("       OK — Freigabe erreichbar.")

    if community is None:
        log("[FEHLER] Community-Ordner fehlt.")
        log("         → Pfad oben in sync_addons_from_pi.py setzen (Punkt 10).")
        return 1

    # Punkt 3+6
    log("[2/4] Suche Add-ons …")
    try:
        addons = find_addons(share)
    except OSError as exc:
        log(f"[FEHLER] Suche fehlgeschlagen: {explain_error(exc)}")
        return 1

    if not addons:
        # Punkt 8 + 13
        log("Keine Add-ons gefunden — fertig.")
        log()
        log("--- Zusammenfassung ---")
        log("Verschoben: 0")
        return 0

    log(f"       {len(addons)} Add-on(s) gefunden.")
    on_addons_found(addons)

    log("[3/4] Verschiebe …")

    moved_names: list[str] = []
    moved_sources: list[Path] = []
    failed: list[str] = []
    for addon in addons:
        name = addon.name
        try:
            dest = move_addon(addon, community)
            # Punkt 7
            log(f"  OK  {name}")
            log(f"      → {dest}")
            moved_names.append(name)
            if not DRY_RUN:
                moved_sources.append(addon)
            on_addon_moved(name, dest)
        except OSError as exc:
            log(f"  FEHLER {name}: {explain_error(exc)}")
            failed.append(name)

    # Punkt 9
    log("[4/4] Cleanup Pi-Ordner …")
    if moved_sources and not DRY_RUN:
        cleanup_pi_folder(share, moved_sources)
    elif DRY_RUN:
        log("  [DRY-RUN] Cleanup übersprungen")
    else:
        log("  (nichts zu bereinigen)")

    # Punkt 13
    log()
    log("--- Zusammenfassung ---")
    log(f"Gefunden : {len(addons)}")
    log(f"Verschoben: {len(moved_names)}" + (" (dry-run)" if DRY_RUN else ""))
    if failed:
        log(f"Fehler   : {len(failed)} ({', '.join(failed)})")
    on_sync_finished(moved_names, failed)
    return 0 if not failed else 2


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except KeyboardInterrupt:
        log("\nAbgebrochen.")
        code = 130
    except Exception as exc:  # noqa: BLE001 — Doppelklick: Fehler sichtbar
        log(f"[FEHLER] {explain_error(exc)}")
        code = 1
    finally:
        wait_for_key()
    sys.exit(code)
