"""SkyPanel Canon Print Bridge — Lieferschein & Rechnung automatisch.

Der Shop läuft auf dem Server; der Canon steht im WLAN.
Diese Bridge holt Druckjobs und druckt PDFs auf dem Windows-Drucker.

Aufruf:
  python brother_print_bridge.py
  python brother_print_bridge.py --ui
  python brother_print_bridge.py --list-printers

Config: %AppData%\\SkyPanelLager\\brother_print_bridge.json
  password, printer_name, enabled, print_lieferschein, print_rechnung
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None

SHOP = "https://a320-shop.ch"
TOKEN_URL = SHOP + "/admin/lager/scanner-token"
POLL_URL = SHOP + "/admin/lager/doc-print/poll"
from skypanel_paths import skypanel_cfg_dir

ACK_URL = SHOP + "/admin/lager/doc-print/ack"
PDF_URL = SHOP + "/admin/lager/doc-print/{job_id}/pdf"
CFG_DIR = skypanel_cfg_dir()
CFG_PATH = CFG_DIR / "brother_print_bridge.json"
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
POLL_SEC = 8


def load_cfg() -> dict:
    if CFG_PATH.exists():
        try:
            return json.loads(CFG_PATH.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}
    return {}


def save_cfg(data: dict) -> None:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    CFG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def http_json(url: str, payload: dict | None = None, token: str = "") -> dict:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    method = "GET" if payload is None else "POST"
    headers = {"Accept": "application/json"}
    if token:
        headers["X-Lager-Token"] = token
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_bytes(url: str, token: str) -> bytes:
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"Accept": "application/pdf", "X-Lager-Token": token},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def login_token(password: str) -> str:
    data = http_json(TOKEN_URL, {"password": password})
    if not data.get("ok") or not data.get("token"):
        raise RuntimeError(data.get("error") or "Token fehlgeschlagen")
    return str(data["token"])


def list_cups_printers() -> list[str]:
    """CUPS-Drucker (Linux / Raspberry Pi)."""
    try:
        out = subprocess.check_output(
            ["lpstat", "-a"], text=True, timeout=15, stderr=subprocess.DEVNULL
        )
        names = []
        for ln in out.splitlines():
            parts = ln.split()
            if parts:
                names.append(parts[0])
        return sorted(set(names))
    except Exception:
        return []


def list_windows_printers() -> list[str]:
    if sys.platform != "win32":
        return list_cups_printers()
    try:
        import win32print  # type: ignore

        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        return sorted({p[2] for p in win32print.EnumPrinters(flags)})
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command",
             "Get-Printer | Select-Object -ExpandProperty Name"],
            text=True,
            timeout=20,
        )
        return sorted({ln.strip() for ln in out.splitlines() if ln.strip()})
    except Exception:
        return []


def print_pdf_linux(path: Path, printer_name: str) -> str:
    printer = (printer_name or "").strip()
    if not path.is_file() or path.stat().st_size < 20:
        raise RuntimeError("PDF fehlt oder ist leer")
    cmd = ["lp"]
    if printer:
        cmd.extend(["-d", printer])
    cmd.extend(
        [
            "-o",
            "media=A4",
            "-o",
            "fit-to-page",
            "-t",
            path.stem[:40] or "SkyPanel",
            str(path),
        ]
    )
    try:
        out = subprocess.check_output(cmd, text=True, timeout=60, stderr=subprocess.STDOUT)
    except FileNotFoundError as exc:
        raise RuntimeError("CUPS fehlt (sudo apt install cups cups-client)") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError((exc.output or str(exc))[:300]) from exc
    return f"gedruckt (CUPS) -> {printer or 'default'} · {out.strip()}"


def print_pdf(path: Path, printer_name: str) -> str:
    """Druckt PDF: Windows GDI A4 Farbe, Linux/Raspi via CUPS."""
    if sys.platform != "win32":
        return print_pdf_linux(path, printer_name)
    printer = (printer_name or "").strip()
    if not path.is_file() or path.stat().st_size < 20:
        raise RuntimeError("PDF fehlt oder ist leer")
    try:
        import pypdfium2 as pdfium  # type: ignore
        import win32con  # type: ignore
        import win32gui  # type: ignore
        import win32print  # type: ignore
        import win32ui  # type: ignore
        from PIL import Image, ImageWin  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Druck-Module fehlen (pip install pypdfium2 pillow pywin32)"
        ) from exc

    if not printer:
        printer = win32print.GetDefaultPrinter() or ""
    if not printer:
        raise RuntimeError("Kein Druckernamen gesetzt")

    pdf = pdfium.PdfDocument(str(path))
    if len(pdf) < 1:
        raise RuntimeError("PDF hat keine Seiten")

    # DEVMODE: A4 + Farbe (kein Browser, kein ShellExecute)
    hprinter = win32print.OpenPrinter(printer)
    try:
        props = win32print.GetPrinter(hprinter, 2)
        devmode = props["pDevMode"]
        try:
            devmode.PaperSize = getattr(win32con, "DMPAPER_A4", 9)
            devmode.Color = getattr(win32con, "DMCOLOR_COLOR", 2)
            devmode.Orientation = getattr(win32con, "DMORIENT_PORTRAIT", 1)
            devmode.PrintQuality = getattr(win32con, "DMRES_HIGH", -4)
            fields = int(getattr(devmode, "Fields", 0) or 0)
            fields |= int(getattr(win32con, "DM_PAPERSIZE", 0x2))
            fields |= int(getattr(win32con, "DM_COLOR", 0x800))
            fields |= int(getattr(win32con, "DM_ORIENTATION", 0x1))
            fields |= int(getattr(win32con, "DM_PRINTQUALITY", 0x400))
            devmode.Fields = fields
        except Exception:
            pass
        # CreateDC mit DEVMODE
        hdc_handle = win32gui.CreateDC("WINSPOOL", printer, devmode)
        hdc = win32ui.CreateDCFromHandle(hdc_handle)
        hdc.StartDoc(path.stem[:40] or "SkyPanel")
        try:
            for i in range(len(pdf)):
                page = pdf[i]
                # ~200 dpi Render in Farbe
                bitmap = page.render(scale=2.8).to_pil().convert("RGB")
                hdc.StartPage()
                horz = max(1, int(hdc.GetDeviceCaps(win32con.HORZRES)))
                vert = max(1, int(hdc.GetDeviceCaps(win32con.VERTRES)))
                # Volle Druckseite (A4) — nicht mini-zentriert
                img = bitmap.resize((horz, vert), Image.Resampling.LANCZOS)
                dib = ImageWin.Dib(img)
                dib.draw(hdc.GetHandleOutput(), (0, 0, horz, vert))
                hdc.EndPage()
            hdc.EndDoc()
        finally:
            try:
                hdc.DeleteDC()
            except Exception:
                pass
    finally:
        try:
            win32print.ClosePrinter(hprinter)
        except Exception:
            pass
    return f"gedruckt -> {printer} A4 Farbe ({len(pdf)} Seite(n))"


def pick_default_printer(cfg: dict) -> str:
    """Bevorzugt Canon; sonst Config bzw. System-Standard (keine Virtuell-Drucker)."""
    skip = ("microsoft print to pdf", "onednote", "fax", "anydesk", "xps", "onenote")
    prefer = ("canon", "pixma", "i-sensys", "imageclass", "maxify", "gx6000", "brother")
    named = str(cfg.get("printer_name") or "").strip()
    printers = list_windows_printers()
    real = [p for p in printers if not any(s in p.lower() for s in skip)]
    lower_map = {p.lower(): p for p in printers}
    if named and named.lower() in lower_map and not any(s in named.lower() for s in skip):
        return lower_map[named.lower()]
    for needle in prefer:
        for p in real:
            if needle in p.lower():
                return p
    if named and not any(s in named.lower() for s in skip):
        return named
    if real:
        return real[0]
    if sys.platform == "win32":
        try:
            import win32print  # type: ignore

            d = win32print.GetDefaultPrinter() or ""
            if d and not any(s in d.lower() for s in skip):
                return d
        except Exception:
            pass
    return named


def install_autostart() -> Path:
    """Windows-Autostart ohne Fenster (wie P1S-Bridge)."""
    STARTUP_DIR.mkdir(parents=True, exist_ok=True)
    vbs = STARTUP_DIR / "SkyPanel-Canon-Print.vbs"
    script = Path(__file__).resolve()
    pyw = Path(sys.executable).with_name("pythonw.exe")
    if not pyw.exists():
        pyw = Path(sys.executable)
    content = (
        'Set sh=CreateObject("WScript.Shell")\r\n'
        f'sh.Run """{pyw}"" ""{script}"" --auto", 0, False\r\n'
    )
    vbs.write_text(content, encoding="utf-8")
    # Alten Brother-Autostart entfernen
    old = STARTUP_DIR / "SkyPanel-Brother-Print.vbs"
    try:
        if old.exists():
            old.unlink()
    except Exception:
        pass
    return vbs


class BrotherBridge:
    def __init__(self, cfg: dict, token: str, on_status=None):
        self.cfg = cfg
        self.token = token
        self.on_status = on_status or (lambda *_: None)
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def _log(self, text: str, ok: bool = True) -> None:
        self.on_status(text, ok)
        try:
            print(("[OK] " if ok else "[!] ") + text)
        except UnicodeEncodeError:
            safe = (("[OK] " if ok else "[!] ") + text).encode("ascii", "replace").decode("ascii")
            print(safe)

    def process_once(self) -> int:
        if not self.cfg.get("enabled", True):
            self._log("Pausiert (enabled=false)", True)
            return 0
        data = http_json(POLL_URL, {"limit": 4}, token=self.token)
        if not data.get("ok"):
            raise RuntimeError(data.get("error") or "Poll fehlgeschlagen")
        jobs = data.get("jobs") or []
        done = 0
        want_ls = bool(self.cfg.get("print_lieferschein", True))
        want_re = bool(self.cfg.get("print_rechnung", True))
        printer = pick_default_printer(self.cfg)
        if printer and self.cfg.get("printer_name") != printer:
            self.cfg["printer_name"] = printer
            save_cfg(self.cfg)
        for job in jobs:
            job_id = int(job["id"])
            doc_type = str(job.get("doc_type") or "")
            order_ref = job.get("order_number") or f"#{job.get('order_id')}"
            if doc_type == "lieferschein" and not want_ls:
                http_json(
                    ACK_URL,
                    {"job_id": job_id, "ok": True, "error": "übersprungen"},
                    token=self.token,
                )
                continue
            if doc_type == "rechnung" and not want_re:
                http_json(
                    ACK_URL,
                    {"job_id": job_id, "ok": True, "error": "übersprungen"},
                    token=self.token,
                )
                continue
            try:
                pdf = http_bytes(PDF_URL.format(job_id=job_id), self.token)
                suffix = "LS" if doc_type == "lieferschein" else "RE"
                tmp = Path(tempfile.gettempdir()) / f"SkyPanel_{suffix}_{job_id}.pdf"
                tmp.write_bytes(pdf)
                msg = print_pdf(tmp, printer)
                http_json(
                    ACK_URL,
                    {"job_id": job_id, "ok": True, "error": ""},
                    token=self.token,
                )
                self._log(f"{doc_type} {order_ref}: {msg}", True)
                done += 1
                time.sleep(2.5)  # Drucker-Spooler atmen lassen
            except Exception as exc:  # noqa: BLE001
                err = str(exc)[:400]
                try:
                    http_json(
                        ACK_URL,
                        {"job_id": job_id, "ok": False, "error": err},
                        token=self.token,
                    )
                except Exception:
                    pass
                self._log(f"{doc_type} {order_ref}: {err}", False)
        if not jobs:
            self._log("Warteschlange leer", True)
        return done

    def run_loop(self) -> None:
        self._log(f"Canon Bridge aktiv -> {self.cfg.get('printer_name') or 'Standard'}")
        while not self._stop.is_set():
            try:
                self.process_once()
            except urllib.error.HTTPError as exc:
                self._log(f"HTTP {exc.code}: {exc.reason}", False)
            except Exception as exc:  # noqa: BLE001
                self._log(str(exc), False)
            self._stop.wait(POLL_SEC)


def run_ui(cfg: dict, token: str) -> None:
    if tk is None:
        raise SystemExit("tkinter fehlt")
    root = tk.Tk()
    root.title("SkyPanel Canon Print")
    root.geometry("520x420")
    status = tk.StringVar(value="Bereit…")
    printers = list_windows_printers()
    printer_var = tk.StringVar(value=str(cfg.get("printer_name") or ""))
    enabled_var = tk.BooleanVar(value=bool(cfg.get("enabled", True)))
    ls_var = tk.BooleanVar(value=bool(cfg.get("print_lieferschein", True)))
    re_var = tk.BooleanVar(value=bool(cfg.get("print_rechnung", True)))

    frm = ttk.Frame(root, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="Canon / Windows-Drucker").pack(anchor="w")
    if printers:
        cb = ttk.Combobox(frm, textvariable=printer_var, values=printers, width=58)
        cb.pack(fill="x", pady=4)
    else:
        ttk.Entry(frm, textvariable=printer_var, width=58).pack(fill="x", pady=4)
        ttk.Label(
            frm,
            text="Keine Drucker gefunden — Namen manuell eintragen "
            "(Einstellungen → Drucker).",
            wraplength=480,
        ).pack(anchor="w")
    ttk.Checkbutton(frm, text="Aktiv (automatisch drucken)", variable=enabled_var).pack(
        anchor="w", pady=2
    )
    ttk.Checkbutton(frm, text="Lieferschein", variable=ls_var).pack(anchor="w")
    ttk.Checkbutton(frm, text="Rechnung", variable=re_var).pack(anchor="w")
    log = tk.Text(frm, height=12, wrap="word")
    log.pack(fill="both", expand=True, pady=8)
    ttk.Label(frm, textvariable=status).pack(anchor="w")

    bridge_holder: dict = {"b": None}

    def append(msg: str, ok: bool = True) -> None:
        log.insert("end", ("✓ " if ok else "✗ ") + msg + "\n")
        log.see("end")
        status.set(msg)

    def persist() -> dict:
        cfg.update(
            {
                "printer_name": printer_var.get().strip(),
                "enabled": bool(enabled_var.get()),
                "print_lieferschein": bool(ls_var.get()),
                "print_rechnung": bool(re_var.get()),
            }
        )
        save_cfg(cfg)
        return cfg

    def start() -> None:
        persist()
        if bridge_holder["b"]:
            bridge_holder["b"].stop()
        b = BrotherBridge(cfg, token, on_status=lambda t, o=True: root.after(0, append, t, o))
        bridge_holder["b"] = b
        threading.Thread(target=b.run_loop, daemon=True).start()
        append("Bridge gestartet", True)

    def once() -> None:
        persist()
        b = BrotherBridge(cfg, token, on_status=append)
        try:
            n = b.process_once()
            append(f"Einmal-Lauf: {n} Dokument(e)", True)
        except Exception as exc:  # noqa: BLE001
            append(str(exc), False)

    def autostart() -> None:
        path = install_autostart()
        append(f"Autostart: {path}", True)

    btns = ttk.Frame(frm)
    btns.pack(fill="x")
    ttk.Button(btns, text="Start", command=start).pack(side="left", padx=2)
    ttk.Button(btns, text="Jetzt prüfen", command=once).pack(side="left", padx=2)
    ttk.Button(btns, text="Autostart", command=autostart).pack(side="left", padx=2)
    ttk.Button(btns, text="Speichern", command=lambda: (persist(), append("Gespeichert"))).pack(
        side="left", padx=2
    )
    root.protocol("WM_DELETE_WINDOW", lambda: (bridge_holder["b"] and bridge_holder["b"].stop(), root.destroy()))
    root.mainloop()


def main(argv: list[str] | None = None) -> None:
    args = argv if argv is not None else sys.argv[1:]
    if "--list-printers" in args:
        for name in list_windows_printers():
            print(name)
        return
    if "--install-autostart" in args:
        path = install_autostart()
        print(f"Autostart gesetzt: {path}")
        return
    cfg = load_cfg()
    password = str(cfg.get("password") or "").strip()
    if not password:
        password = os.environ.get("SKYPANEL_ADMIN_PASSWORD", "").strip()
    if not password and "--ui" not in args and "--auto" not in args:
        password = input("Admin-Passwort: ").strip()
    if "--ui" in args and tk is not None and not password:
        root = tk.Tk()
        root.title("Login")
        pw = tk.StringVar()
        ttk.Label(root, text="Admin-Passwort").pack(padx=12, pady=8)
        ttk.Entry(root, textvariable=pw, show="*").pack(padx=12)
        result: dict = {}

        def go() -> None:
            result["p"] = pw.get()
            root.destroy()

        ttk.Button(root, text="OK", command=go).pack(pady=10)
        root.mainloop()
        password = str(result.get("p") or "")
    if not password:
        # Autostart: Standard-Admin wie Shop
        password = "skypanel"
    cfg["password"] = password
    cfg["enabled"] = True
    if not str(cfg.get("printer_name") or "").strip():
        cfg["printer_name"] = pick_default_printer(cfg)
    save_cfg(cfg)
    # Immer Autostart pflegen — du musst nichts manuell starten
    install_autostart()
    token = login_token(password)
    if "--ui" in args:
        run_ui(cfg, token)
        return
    bridge = BrotherBridge(cfg, token)
    if "--once" in args:
        bridge.process_once()
        return
    bridge.run_loop()


if __name__ == "__main__":
    main()
