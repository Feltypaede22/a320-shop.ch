"""SkyPanel K40 / LightBurn Bridge — Ordner-Watcher für SVG-Gravuren.

Datei-Regel (wie P1S):  Name Stückzahl+.svg   z. B.  RMP 5+.svg
Nur MIP- und Pedestal-Teile → Lager + Shop-Sync auf a320-shop.ch

Ordner (automatisch angelegt):
  %UserProfile%\\Documents\\SkyPanelLaser\\aktiv\\   → Gravur läuft (Heartbeat)
  %UserProfile%\\Documents\\SkyPanelLaser\\fertig\\  → Job fertig → buchen
  %UserProfile%\\Documents\\SkyPanelLaser\\archiv\\  → verarbeitet

Config: %AppData%\\SkyPanelLager\\k40_bridge.json
Autostart: optional VBScript wie P1S.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import tkinter as tk
except ImportError:
    tk = None

SHOP = "https://a320-shop.ch"
TOKEN_URL = SHOP + "/admin/lager/scanner-token"
from skypanel_paths import skypanel_cfg_dir

HEARTBEAT_URL = SHOP + "/admin/lager/laser/heartbeat"
FINISHED_URL = SHOP + "/admin/lager/laser/finished"
CFG_DIR = skypanel_cfg_dir()
CFG_FILE = CFG_DIR / "k40_bridge.json"
DEFAULT_ROOT = Path.home() / "Documents" / "SkyPanelLaser"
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
NAME_RE = re.compile(
    r"^.+?(?:_|\s+)\d+\s*\+?\s*\.(?:svg|lbrn2?)$",
    re.I,
)


def load_cfg() -> dict:
    if CFG_FILE.exists():
        try:
            return json.loads(CFG_FILE.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}
    return {}


def save_cfg(data: dict) -> None:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    CFG_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def http_json(url: str, payload: dict, token: str = "") -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            **({"X-Lager-Token": token} if token else {}),
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def login_token(password: str) -> str:
    data = http_json(TOKEN_URL, {"password": password})
    if not data.get("ok") or not data.get("token"):
        raise RuntimeError(data.get("error") or "Token fehlgeschlagen")
    return str(data["token"])


def lightburn_running() -> bool:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq LightBurn.exe"],
            text=True,
            errors="ignore",
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "LightBurn.exe" in out
    except Exception:
        return False


def ensure_dirs(root: Path) -> tuple[Path, Path, Path]:
    aktiv = root / "aktiv"
    fertig = root / "fertig"
    archiv = root / "archiv"
    for d in (aktiv, fertig, archiv):
        d.mkdir(parents=True, exist_ok=True)
    readme = root / "LIESMICH.txt"
    if not readme.exists():
        readme.write_text(
            "SkyPanel K40 / LightBurn\n\n"
            "1) SVG so benennen: Name Stückzahl+.svg   z.B. RMP 5+.svg\n"
            "2) Vor/während der Gravur: Datei in 'aktiv' speichern oder kopieren\n"
            "3) Nach Gravur-Ende: Datei nach 'fertig' verschieben (oder speichern)\n"
            "   → Bridge bucht Lagerbestand MIP/Pedestal und Shop automatisch.\n",
            encoding="utf-8",
        )
    return aktiv, fertig, archiv


def list_job_svgs(folder: Path) -> list[Path]:
    files = []
    for p in folder.iterdir():
        if not p.is_file():
            continue
        if NAME_RE.match(p.name):
            files.append(p)
    return sorted(files, key=lambda x: x.stat().st_mtime, reverse=True)


def job_id_for(path: Path) -> str:
    st = path.stat()
    raw = f"{path.name}|{st.st_size}|{int(st.st_mtime)}"
    return "laser-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def install_autostart() -> Path:
    STARTUP_DIR.mkdir(parents=True, exist_ok=True)
    vbs = STARTUP_DIR / "SkyPanel-K40-Bridge.vbs"
    if getattr(sys, "frozen", False):
        target = Path(sys.executable)
        content = (
            'Set sh=CreateObject("WScript.Shell")\r\n'
            f'sh.Run """{target}""", 0, False\r\n'
        )
    else:
        script = Path(__file__).resolve()
        pyw = Path(sys.executable).with_name("pythonw.exe")
        if not pyw.exists():
            pyw = Path(sys.executable)
        content = (
            'Set sh=CreateObject("WScript.Shell")\r\n'
            f'sh.Run """{pyw}"" ""{script}"" --auto", 0, False\r\n'
        )
    vbs.write_text(content, encoding="utf-8")
    return vbs


class Bridge:
    def __init__(self, cfg: dict, token: str, on_status=None):
        self.cfg = cfg
        self.token = token
        self.root = Path(cfg.get("watch_dir") or DEFAULT_ROOT)
        self.aktiv, self.fertig, self.archiv = ensure_dirs(self.root)
        self.booked: set[str] = set()
        self.on_status = on_status or (lambda *_: None)
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def _hb(self, state: str, filename: str = "", progress: int = 0, msg: str = "") -> None:
        try:
            http_json(
                HEARTBEAT_URL,
                {
                    "online": True,
                    "gcode_state": state,
                    "filename": filename,
                    "progress": progress,
                    "message": msg,
                },
                self.token,
            )
        except Exception as exc:
            self.on_status("error", f"Heartbeat: {exc}")

    def _book(self, path: Path) -> None:
        jid = job_id_for(path)
        if jid in self.booked:
            return
        try:
            data = http_json(
                FINISHED_URL,
                {"filename": path.name, "job_id": jid},
                self.token,
            )
            self.booked.add(jid)
            msg = data.get("message") or data.get("error") or "ok"
            self.on_status("booked" if data.get("ok") else "warn", f"{path.name}: {msg}")
            # nach Archiv verschieben
            dest = self.archiv / path.name
            if dest.exists():
                dest = self.archiv / f"{path.stem}_{int(time.time())}{path.suffix}"
            shutil.move(str(path), str(dest))
        except Exception as exc:
            self.on_status("error", f"Buchung {path.name}: {exc}")

    def loop(self) -> None:
        self.on_status("ok", f"Überwache {self.root}")
        while not self._stop.is_set():
            lb = lightburn_running()
            aktiv_files = list_job_svgs(self.aktiv)
            fertig_files = list_job_svgs(self.fertig)

            if fertig_files:
                for path in list(fertig_files):
                    self._book(path)
                self._hb("FINISH", fertig_files[0].name if fertig_files else "", 100, "gebucht")
            elif aktiv_files and lb:
                cur = aktiv_files[0]
                self._hb("RUNNING", cur.name, 50, "Gravur / LightBurn aktiv")
                self.on_status("busy", f"Gravur: {cur.name}")
            elif lb:
                self._hb("IDLE", "", 0, "LightBurn offen")
                self.on_status("ok", "LightBurn offen — warte auf SVG in aktiv/fertig")
            elif aktiv_files:
                # Datei in aktiv, LightBurn noch nicht gestartet
                self._hb("IDLE", aktiv_files[0].name, 0, "bereit")
                self.on_status("ok", f"Bereit: {aktiv_files[0].name}")
            else:
                self._hb("IDLE", "", 0, "")
                self.on_status("ok", "Bereit — LightBurn + SVG in aktiv/fertig")

            self._stop.wait(2.5)


def run_gui(cfg: dict) -> None:
    if tk is None:
        raise SystemExit("tkinter fehlt")

    root = tk.Tk()
    root.title("SkyPanel K40 Bridge")
    root.geometry("420x280")
    root.resizable(False, False)

    status = tk.StringVar(value="Passwort eingeben und Start.")
    pw = tk.StringVar(value=cfg.get("admin_password") or "skypanel")
    watch = tk.StringVar(value=cfg.get("watch_dir") or str(DEFAULT_ROOT))
    bridge_holder: list[Bridge | None] = [None]
    thread_holder: list[threading.Thread | None] = [None]

    def set_status(kind: str, text: str) -> None:
        status.set(text)

    def start() -> None:
        password = pw.get().strip()
        watch_dir = watch.get().strip() or str(DEFAULT_ROOT)
        if not password:
            status.set("Admin-Passwort fehlt.")
            return
        try:
            token = login_token(password)
        except Exception as exc:
            status.set(f"Login fehlgeschlagen: {exc}")
            return
        cfg.update({"admin_password": password, "watch_dir": watch_dir})
        save_cfg(cfg)
        if bridge_holder[0]:
            bridge_holder[0].stop()
        br = Bridge(cfg, token, on_status=set_status)
        bridge_holder[0] = br
        t = threading.Thread(target=br.loop, daemon=True)
        thread_holder[0] = t
        t.start()
        status.set(f"Läuft — {watch_dir}")

    def autostart() -> None:
        path = install_autostart()
        status.set(f"Autostart: {path}")

    frm = tk.Frame(root, padx=12, pady=12)
    frm.pack(fill="both", expand=True)
    tk.Label(frm, text="Admin-Passwort (Shop)").pack(anchor="w")
    tk.Entry(frm, textvariable=pw, show="*", width=48).pack(anchor="w", pady=4)
    tk.Label(frm, text="Watch-Ordner").pack(anchor="w")
    tk.Entry(frm, textvariable=watch, width=48).pack(anchor="w", pady=4)
    btns = tk.Frame(frm)
    btns.pack(fill="x", pady=10)
    tk.Button(btns, text="Start", command=start, width=12).pack(side="left", padx=4)
    tk.Button(btns, text="Autostart", command=autostart, width=12).pack(side="left", padx=4)
    tk.Label(frm, textvariable=status, wraplength=380, justify="left").pack(anchor="w", pady=8)
    tk.Label(
        frm,
        text="aktiv\\ = Gravur · fertig\\ = buchen (Name Stückzahl+.svg)",
        fg="#555",
    ).pack(anchor="w")

    def on_close() -> None:
        if bridge_holder[0]:
            bridge_holder[0].stop()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    if "--auto" in sys.argv and (cfg.get("admin_password") or pw.get()):
        root.after(400, start)
    root.mainloop()


def main() -> int:
    cfg = load_cfg()
    if "--auto" in sys.argv and not cfg.get("admin_password"):
        # still show GUI to enter password once
        pass
    run_gui(cfg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
