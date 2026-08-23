"""SkyPanel Bambu Bridge — P1S oder P1P.

Verbindet Bambu im WLAN mit a320-shop.ch (Montage-Lager).
Bei Druckende (Datei z. B. ACP ENCORDER 20+.stl) wird automatisch gebucht.

Aufruf:
  python bambu_bridge.py --printer p1s
  python bambu_bridge.py --printer p1p --ui

Config:
  %AppData%\\SkyPanelLager\\bambu_bridge.json       (P1S)
  %AppData%\\SkyPanelLager\\bambu_bridge_p1p.json   (P1P)

Felder: ip, access_code, serial, password (Admin)
"""
from __future__ import annotations

import json
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import paho.mqtt.client as mqtt
except ImportError:
    print("Bitte: pip install paho-mqtt")
    raise SystemExit(1)

try:
    import tkinter as tk
except ImportError:
    tk = None

from skypanel_paths import skypanel_cfg_dir

SHOP = "https://a320-shop.ch"
TOKEN_URL = SHOP + "/admin/lager/scanner-token"
CFG_DIR = skypanel_cfg_dir()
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


def parse_printer_arg(argv: list[str] | None = None) -> str:
    args = argv if argv is not None else sys.argv[1:]
    key = "p1s"
    for i, a in enumerate(args):
        if a == "--printer" and i + 1 < len(args):
            key = args[i + 1].strip().lower()
        elif a.startswith("--printer="):
            key = a.split("=", 1)[1].strip().lower()
    if key not in ("p1s", "p1p"):
        key = "p1s"
    return key


def cfg_path(printer_key: str) -> Path:
    if printer_key == "p1p":
        return CFG_DIR / "bambu_bridge_p1p.json"
    return CFG_DIR / "bambu_bridge.json"


def heartbeat_url(printer_key: str) -> str:
    return f"{SHOP}/admin/lager/printer/{printer_key}/heartbeat"


def finished_url(printer_key: str) -> str:
    return f"{SHOP}/admin/lager/printer/{printer_key}/finished"


def load_cfg(printer_key: str) -> dict:
    path = cfg_path(printer_key)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}
    return {}


def save_cfg(printer_key: str, data: dict) -> None:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    cfg_path(printer_key).write_text(json.dumps(data, indent=2), encoding="utf-8")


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


def pick_filename(print_obj: dict) -> str:
    for key in ("subtask_name", "gcode_file", "task_name"):
        val = (print_obj.get(key) or "").strip()
        if val:
            return val.replace("\\", "/").split("/")[-1]
    return ""


def install_autostart(printer_key: str) -> Path:
    """Autostart ohne CMD-Fenster (VBScript, WindowStyle 0)."""
    STARTUP_DIR.mkdir(parents=True, exist_ok=True)
    tag = "P1S" if printer_key == "p1s" else "P1P"
    vbs = STARTUP_DIR / f"SkyPanel-{tag}-Bridge.vbs"
    bat = STARTUP_DIR / f"SkyPanel-{tag}-Bridge.bat"
    script = Path(__file__).resolve()
    pyw = Path(sys.executable).with_name("pythonw.exe")
    if not pyw.exists():
        pyw = Path(sys.executable)
    if getattr(sys, "frozen", False):
        target = Path(sys.executable)
        content = (
            'Set sh=CreateObject("WScript.Shell")\r\n'
            f'sh.Run """{target}"" --printer {printer_key} --auto", 0, False\r\n'
        )
    else:
        content = (
            'Set sh=CreateObject("WScript.Shell")\r\n'
            f'sh.Run """{pyw}"" ""{script}"" --printer {printer_key} --auto", 0, False\r\n'
        )
    vbs.write_text(content, encoding="utf-8")
    try:
        if bat.exists():
            bat.unlink()
    except Exception:
        pass
    return vbs


class Bridge:
    def __init__(self, cfg: dict, token: str, printer_key: str = "p1s", on_status=None):
        self.cfg = cfg
        self.token = token
        self.printer_key = printer_key if printer_key in ("p1s", "p1p") else "p1s"
        self.label = "P1S" if self.printer_key == "p1s" else "P1P"
        self.ip = cfg["ip"].strip()
        self.access_code = str(cfg["access_code"]).strip()
        self.serial = str(cfg["serial"]).strip()
        self.last_state = ""
        self.last_file = ""
        self.last_progress = 0
        self.run_started_at = 0.0
        self.booked_job = ""
        self._lock = threading.Lock()
        self.on_status = on_status or (lambda *_: None)
        self.connected = False

    def _ui(self, text: str, ok: bool = True) -> None:
        try:
            self.on_status(text, ok)
        except Exception:
            pass

    def post_heartbeat(
        self, state: str, filename: str, progress: int, message: str = ""
    ) -> None:
        try:
            http_json(
                heartbeat_url(self.printer_key),
                {
                    "online": True,
                    "printer_key": self.printer_key,
                    "gcode_state": state,
                    "filename": filename,
                    "progress": progress,
                    "message": message,
                },
                self.token,
            )
        except Exception as exc:
            self._ui(f"Shop offline: {exc}", False)

    def post_finished(self, filename: str, job_id: str) -> None:
        try:
            data = http_json(
                finished_url(self.printer_key),
                {
                    "filename": filename,
                    "job_id": job_id,
                    "printer_key": self.printer_key,
                },
                self.token,
            )
            msg = data.get("message") or data.get("error") or str(data)
            self._ui(f"Buchung: {msg}", bool(data.get("ok")))
        except Exception as exc:
            self._ui(f"Buchung Fehler: {exc}", False)

    def handle_print(self, print_obj: dict) -> None:
        raw_state = print_obj.get("gcode_state")
        if raw_state is None or str(raw_state).strip() == "":
            state = (self.last_state or "IDLE").upper()
        else:
            state = str(raw_state).strip().upper()

        filename = pick_filename(print_obj)
        if "mc_percent" in print_obj and print_obj.get("mc_percent") is not None:
            try:
                progress = int(print_obj.get("mc_percent") or 0)
            except (TypeError, ValueError):
                progress = getattr(self, "last_progress", 0)
        else:
            progress = getattr(self, "last_progress", 0)

        with self._lock:
            prev = self.last_state
            if state in ("RUNNING", "PREPARE", "SLICING") and prev not in (
                "RUNNING",
                "PREPARE",
                "SLICING",
            ):
                self.run_started_at = time.time()
                self.booked_job = ""
            if filename:
                self.last_file = filename
            if state:
                self.last_state = state
            self.last_progress = progress

            abort_states = {
                "FAILED",
                "FAIL",
                "STOP",
                "STOPPED",
                "CANCEL",
                "CANCELED",
                "CANCELLED",
            }
            if state in abort_states:
                self.run_started_at = 0.0
                self.booked_job = f"abort-{self.serial}-{int(time.time())}"
                self._ui(f"Abbruch: {state} — keine Lagerbuchung", False)

            print_err = print_obj.get("print_error")
            if print_err is None:
                print_err = print_obj.get("mc_print_error_code")
            try:
                err_code = int(print_err or 0)
            except (TypeError, ValueError):
                err_code = 0

            # Buchung bei FINISH — auch wenn der exakte
            # RUNNING→FINISH-Moment per MQTT verpasst wurde.
            # (Kein Orphan-Rebook alter FINISH-Schirme → sonst Doppelbuchung!)
            task_id = str(
                print_obj.get("task_id")
                or print_obj.get("subtask_id")
                or print_obj.get("job_id")
                or ""
            ).strip()
            edge_finish = prev in (
                "RUNNING",
                "PAUSE",
                "PAUSED",
                "PREPARE",
                "SLICING",
            )
            late_finish = (
                state == "FINISH"
                and bool(self.last_file)
                and self.run_started_at > 0
                and err_code == 0
                and not str(self.booked_job).startswith("abort-")
            )
            if state == "FINISH" and err_code != 0:
                self.run_started_at = 0.0
                self._ui(f"Druckfehler {err_code} — keine Buchung", False)
            elif state == "FINISH" and self.last_file and (edge_finish or late_finish):
                stamp = int(self.run_started_at) if self.run_started_at > 0 else int(time.time())
                job_id = f"{self.serial}:{self.last_file}:{task_id or stamp}"
                if job_id != self.booked_job:
                    self.booked_job = job_id
                    self._ui(f"Fertig: {self.last_file}", True)
                    threading.Thread(
                        target=self.post_finished,
                        args=(self.last_file, job_id),
                        daemon=True,
                    ).start()
                self.run_started_at = 0.0

            if state == "FINISH" and self.run_started_at <= 0:
                hb_state, hb_prog, hb_file = "IDLE", 0, self.last_file or ""
            else:
                hb_state = state or self.last_state or "IDLE"
                hb_prog = progress
                hb_file = self.last_file

        self.post_heartbeat(hb_state, hb_file, hb_prog)
        busy = hb_state in {
            "RUNNING",
            "PREPARE",
            "SLICING",
            "PAUSE",
            "PAUSED",
            "HEAT",
            "HEATING",
        }
        self._ui(
            ("Beschaeftigt" if busy else "Frei")
            + f" · {hb_state}"
            + (f" {hb_prog}%" if busy else "")
            + (f" · {hb_file}" if hb_file and busy else ""),
            True,
        )

    def on_connect(self, client, userdata, flags, reason_code, properties=None):
        rc = int(getattr(reason_code, "value", reason_code))
        if rc != 0:
            self._ui(f"MQTT Fehler: {reason_code}", False)
            return
        self.connected = True
        client.subscribe(f"device/{self.serial}/report")
        client.publish(
            f"device/{self.serial}/request",
            json.dumps({"pushing": {"sequence_id": "1", "command": "pushall"}}),
        )
        self.post_heartbeat("IDLE", "", 0, f"{self.label} Bridge verbunden")
        self._ui(f"{self.label} verbunden", True)

    def on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8", errors="replace"))
        except Exception:
            return
        print_obj = payload.get("print")
        if isinstance(print_obj, dict):
            self.handle_print(print_obj)

    def run_mqtt(self) -> None:
        client_id = f"skypanel-{self.printer_key}-{int(time.time())}"
        try:
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2, client_id=client_id
            )
            use_v2 = True
        except AttributeError:
            client = mqtt.Client(client_id=client_id)
            use_v2 = False

        def on_connect_v1(c, u, f, rc):
            self.on_connect(c, u, f, rc)

        def on_connect_v2(c, u, f, reason_code, properties=None):
            self.on_connect(c, u, f, reason_code, properties)

        client.username_pw_set("bblp", self.access_code)
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
        client.on_connect = on_connect_v2 if use_v2 else on_connect_v1
        client.on_message = self.on_message
        self._ui(f"Verbinde {self.label} {self.ip} …", True)
        client.connect(self.ip, 8883, keepalive=60)
        client.loop_forever()


def run_gui(cfg: dict, token: str, printer_key: str) -> None:
    label = "P1S" if printer_key == "p1s" else "P1P"
    if tk is None:
        Bridge(cfg, token, printer_key).run_mqtt()
        return

    root = tk.Tk()
    root.title(f"SkyPanel {label}")
    root.geometry("320x140")
    root.resizable(False, False)
    root.configure(bg="#0f172a")

    title = tk.Label(
        root,
        text=f"SkyPanel {label} Bridge",
        fg="#f8fafc",
        bg="#0f172a",
        font=("Segoe UI", 11, "bold"),
    )
    title.pack(pady=(14, 4))
    status = tk.Label(
        root,
        text="Start…",
        fg="#94a3b8",
        bg="#0f172a",
        font=("Segoe UI", 10),
        wraplength=290,
        justify="center",
    )
    status.pack(pady=6)

    def set_status(text: str, ok: bool = True) -> None:
        def _():
            status.config(text=text, fg="#86efac" if ok else "#fca5a5")

        try:
            root.after(0, _)
        except Exception:
            pass

    def hide_to_tray_like():
        root.iconify()

    tk.Button(
        root,
        text="Minimieren",
        command=hide_to_tray_like,
        bg="#1e293b",
        fg="#e2e8f0",
        relief="flat",
        padx=10,
        pady=4,
    ).pack(pady=8)

    bridge = Bridge(cfg, token, printer_key, on_status=set_status)
    threading.Thread(target=bridge.run_mqtt, daemon=True).start()

    def poke():
        if bridge.connected and bridge.last_state in ("", "IDLE"):
            bridge.post_heartbeat("IDLE", "", 0)
        root.after(45000, poke)

    root.after(45000, poke)
    root.protocol("WM_DELETE_WINDOW", root.iconify)
    root.mainloop()


def main() -> None:
    auto = "--auto" in sys.argv or "--yes" in sys.argv
    show_ui = "--ui" in sys.argv or not auto
    printer_key = parse_printer_arg()
    cfg = load_cfg(printer_key)
    if not all(cfg.get(k) for k in ("ip", "access_code", "serial")):
        label = "P1S" if printer_key == "p1s" else "P1P"
        path = cfg_path(printer_key)
        raise SystemExit(
            f"Config fehlt für {label}: {path}\n"
            'Erwartet JSON: {"ip":"...","access_code":"...","serial":"...","password":"skypanel"}'
        )
    try:
        token = login_token(cfg.get("password") or "skypanel")
    except Exception:
        raise SystemExit(1)

    try:
        install_autostart(printer_key)
    except Exception:
        pass

    if show_ui and tk is not None:
        run_gui(cfg, token, printer_key)
    else:
        Bridge(cfg, token, printer_key).run_mqtt()


if __name__ == "__main__":
    main()
