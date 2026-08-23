"""SkyPanel Hub — eine EXE für P1S, P1P, K40 und Canon-Druck.

Ersetzt separate Bridges. Autostart: SkyPanel-P1S.exe auf dem Desktop.

  python skypanel_hub.py              # systemd / Hintergrund (eine Instanz)
  python skypanel_hub.py --status     # nur Status (startet keine zweite Bridge)
  python skypanel_hub.py --ui         # wie --status, Bridge nur wenn noch keine läuft
"""
from __future__ import annotations

import sys
import threading
import time
import traceback
from pathlib import Path

try:
    import tkinter as tk
except ImportError:
    tk = None

from skypanel_paths import skypanel_cfg_dir

STARTUP_DIR = (
    Path.home()
    / "AppData"
    / "Roaming"
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Startup"
)
DESKTOP_EXE = Path.home() / "Desktop" / "SkyPanel-P1S.exe"
CFG_DIR = skypanel_cfg_dir()
LOCK_PATH = CFG_DIR / "skypanel_hub.lock"
LOG_PATH = CFG_DIR / "hub.log"
LOG: list[str] = []
_lock = threading.Lock()
_lock_fh = None


def acquire_single_instance() -> bool:
    """Nur eine Hub-Instanz — verhindert Dauerdruck durch Doppelstarts."""
    global _lock_fh
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        import fcntl

        _lock_fh = open(LOCK_PATH, "a+b")
        try:
            fcntl.flock(_lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            _lock_fh.write(b"1")
            _lock_fh.flush()
            return True
        except OSError:
            try:
                _lock_fh.close()
            except Exception:
                pass
            _lock_fh = None
            return False
    try:
        import msvcrt
    except ImportError:
        return True
    _lock_fh = open(LOCK_PATH, "a+b")
    try:
        _lock_fh.seek(0)
        msvcrt.locking(_lock_fh.fileno(), msvcrt.LK_NBLCK, 1)
        _lock_fh.write(b"1")
        _lock_fh.flush()
        return True
    except OSError:
        try:
            _lock_fh.close()
        except Exception:
            pass
        _lock_fh = None
    return False


def log(msg: str) -> None:
    line = time.strftime("%H:%M:%S ") + msg
    with _lock:
        LOG.append(line)
        if len(LOG) > 200:
            del LOG[:-120]
    try:
        print(line)
    except Exception:
        pass
    try:
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 500_000:
            old = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
            LOG_PATH.write_text("\n".join(old) + "\n", encoding="utf-8")
    except Exception:
        pass


def install_autostart() -> Path:
    """Nur Windows: Autostart-Datei — SkyPanel-P1S.exe."""
    if sys.platform != "win32":
        return Path()
    STARTUP_DIR.mkdir(parents=True, exist_ok=True)
    # Alte Einzel-Bridges entfernen
    for name in (
        "SkyPanel-Canon-Print.vbs",
        "SkyPanel-Brother-Print.vbs",
        "SkyPanel-P1P-Bridge.vbs",
        "SkyPanel-P1P-Bridge.bat",
        "SkyPanel-K40-Bridge.vbs",
        "SkyPanel-K40-Bridge.bat",
        "SkyPanel-P1S-Bridge.bat",
    ):
        p = STARTUP_DIR / name
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass

    if getattr(sys, "frozen", False):
        target = Path(sys.executable)
    elif DESKTOP_EXE.exists():
        target = DESKTOP_EXE
    else:
        script = Path(__file__).resolve()
        pyw = Path(sys.executable).with_name("pythonw.exe")
        if not pyw.exists():
            pyw = Path(sys.executable)
        vbs = STARTUP_DIR / "SkyPanel-P1S-Bridge.vbs"
        vbs.write_text(
            'Set sh=CreateObject("WScript.Shell")\r\n'
            f'sh.Run """{pyw}"" ""{script}"" --auto", 0, False\r\n',
            encoding="utf-8",
        )
        return vbs

    vbs = STARTUP_DIR / "SkyPanel-P1S-Bridge.vbs"
    vbs.write_text(
        'Set sh=CreateObject("WScript.Shell")\r\n'
        f'sh.Run """{target}""", 0, False\r\n',
        encoding="utf-8",
    )
    return vbs


def _cfg_ok_bambu(cfg: dict) -> bool:
    ip = str(cfg.get("ip") or "").strip()
    code = str(cfg.get("access_code") or "").strip()
    serial = str(cfg.get("serial") or "").strip()
    if not (ip and code and serial):
        return False
    if "x.x" in ip.lower() or ip.endswith(".0.0") or serial.startswith("01P00A000"):
        return False
    return True


def start_bambu(printer_key: str) -> None:
    import bambu_bridge as bb

    cfg = bb.load_cfg(printer_key)
    if not _cfg_ok_bambu(cfg):
        log(f"{printer_key.upper()}: Config fehlt/Platzhalter — übersprungen")
        return
    try:
        token = bb.login_token(cfg.get("password") or "skypanel")
    except Exception as exc:
        log(f"{printer_key.upper()}: Login fehlgeschlagen: {exc}")
        return

    def run() -> None:
        try:
            log(f"{printer_key.upper()}: MQTT starten → {cfg.get('ip')}")
            bb.Bridge(cfg, token, printer_key, on_status=lambda t, o=True: log(f"{printer_key.upper()}: {t}")).run_mqtt()
        except Exception:
            log(f"{printer_key.upper()}: Absturz\n{traceback.format_exc()}")

    threading.Thread(target=run, name=f"bambu-{printer_key}", daemon=True).start()


def start_k40() -> None:
    import k40_bridge as k40

    cfg = k40.load_cfg()
    if not cfg.get("admin_password"):
        cfg["admin_password"] = "skypanel"
        k40.save_cfg(cfg)
    try:
        token = k40.login_token(cfg["admin_password"])
    except Exception as exc:
        log(f"K40: Login fehlgeschlagen: {exc}")
        return

    def run() -> None:
        try:
            log("K40: Watcher starten")
            k40.Bridge(cfg, token, on_status=lambda kind, text: log(f"K40: {text}")).loop()
        except Exception:
            log(f"K40: Absturz\n{traceback.format_exc()}")

    threading.Thread(target=run, name="k40", daemon=True).start()


def start_canon() -> None:
    import brother_print_bridge as canon

    cfg = canon.load_cfg()
    cfg["password"] = cfg.get("password") or "skypanel"
    cfg["enabled"] = True
    cfg["print_lieferschein"] = bool(cfg.get("print_lieferschein", True))
    cfg["print_rechnung"] = bool(cfg.get("print_rechnung", True))
    picked = canon.pick_default_printer(cfg)
    if not picked or "canon" not in picked.lower():
        for name in canon.list_windows_printers():
            if "canon" in name.lower() or "gx6000" in name.lower():
                picked = name
                break
    if picked:
        cfg["printer_name"] = picked
    elif not cfg.get("printer_name"):
        cfg["printer_name"] = "Canon_GX6000"
    canon.save_cfg(cfg)
    if not cfg.get("printer_name"):
        log("Canon: kein CUPS-Drucker — setup_canon_cups.sh auf dem Pi ausführen")
        return
    try:
        token = canon.login_token(cfg["password"])
    except Exception as exc:
        log(f"Canon: Login fehlgeschlagen: {exc}")
        return

    def run() -> None:
        try:
            plat = "CUPS" if sys.platform != "win32" else "Windows"
            log(f"Canon ({plat}): Druck-Queue → {cfg.get('printer_name')}")
            canon.BrotherBridge(
                cfg, token, on_status=lambda t, o=True: log(f"Canon: {t}")
            ).run_loop()
        except Exception:
            log(f"Canon: Absturz\n{traceback.format_exc()}")

    threading.Thread(target=run, name="canon", daemon=True).start()


def start_labels() -> None:
    import brother_print_bridge as canon
    import label_print_bridge as labels

    cfg = labels.load_cfg()
    cfg["password"] = cfg.get("password") or "skypanel"
    cfg["enabled"] = True
    if not (cfg.get("printer_name") or "").strip():
        canon_cfg = canon.load_cfg()
        picked = canon.pick_default_printer(canon_cfg)
        cfg["printer_name"] = picked or canon_cfg.get("printer_name") or "Canon_GX6000"
    labels.save_cfg(cfg)

    def run() -> None:
        try:
            log(f"Etiketten: Queue → {cfg.get('printer_name') or 'Datei'}")
            labels.run_loop(on_status=lambda t, o=True: log(f"Etikett: {t}"))
        except Exception:
            log(f"Etikett: Absturz\n{traceback.format_exc()}")

    threading.Thread(target=run, name="labels", daemon=True).start()


def start_backup() -> None:
    import doc_backup_bridge as backup

    cfg = backup.load_cfg()
    cfg["password"] = cfg.get("password") or "skypanel"
    cfg["enabled"] = True
    backup.save_cfg(cfg)
    backup.ensure_dirs(
        {
            "pdf_backup": Path(cfg["pdf_backup_dir"]),
            "docs": Path(cfg["docs_dir"]),
        }
    )

    def run() -> None:
        try:
            log(
                f"Backup: {cfg.get('pdf_backup_dir')} | {cfg.get('docs_dir')}"
            )
            backup.run_loop(on_status=lambda t: log(f"Backup: {t}"))
        except Exception:
            log(f"Backup: Absturz\n{traceback.format_exc()}")

    threading.Thread(target=run, name="doc-backup", daemon=True).start()


def run_all() -> None:
    log("SkyPanel Hub startet (P1S / P1P / K40 / Canon / Etiketten / Backup)")
    start_bambu("p1s")
    start_bambu("p1p")
    start_k40()
    start_canon()
    start_labels()
    start_backup()


def _read_log_tail(n: int = 80) -> str:
    with _lock:
        mem = list(LOG[-n:])
    if mem:
        return "\n".join(mem)
    try:
        if LOG_PATH.exists():
            lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-n:]) or "(noch keine Log-Zeilen)"
    except Exception as exc:
        return f"Log lesbar? {exc}"
    return "Hub läuft als Dienst — warte auf Log…"


def run_status_ui(start_bridges: bool = True) -> None:
    """Statusfenster. start_bridges=False wenn systemd-Dienst schon läuft."""
    if tk is None:
        if start_bridges:
            run_all()
            while True:
                time.sleep(3600)
        return
    root = tk.Tk()
    title = "SkyPanel Hub — Status"
    if not start_bridges:
        title += " (Dienst aktiv)"
    root.title(title)
    root.geometry("640x440")
    tip = tk.Label(
        root,
        text=(
            "Nur Status — Bridge läuft bereits als Dienst (systemd)."
            if not start_bridges
            else "Hub gestartet — Fenster schließen beendet nur diese Ansicht."
        ),
        bg="#0f172a",
        fg="#94a3b8",
        anchor="w",
        padx=8,
        pady=4,
    )
    tip.pack(fill="x")
    root.configure(bg="#0f172a")
    txt = tk.Text(root, wrap="word", bg="#0f172a", fg="#e2e8f0")
    txt.pack(fill="both", expand=True, padx=8, pady=8)

    def refresh() -> None:
        body = _read_log_tail(100)
        at_end = txt.yview()[1] >= 0.95
        txt.delete("1.0", "end")
        txt.insert("end", body or "…")
        if at_end:
            txt.see("end")
        root.after(1200, refresh)

    if start_bridges:
        run_all()
    btn = tk.Button(
        root,
        text="Fenster schließen",
        command=root.destroy,
        bg="#334155",
        fg="#e2e8f0",
        activebackground="#475569",
        relief="flat",
        padx=10,
        pady=6,
    )
    btn.pack(fill="x", padx=8, pady=(0, 8))
    root.after(200, refresh)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()


def run_ui() -> None:
    run_status_ui(start_bridges=True)


def main() -> None:
    want_ui = "--ui" in sys.argv or "--status" in sys.argv
    if not acquire_single_instance():
        if want_ui:
            run_status_ui(start_bridges=False)
        return
    try:
        install_autostart()
    except Exception as exc:
        log(f"Autostart: {exc}")
    if want_ui:
        run_ui()
        return
    run_all()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
