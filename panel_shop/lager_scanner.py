"""SkyPanel Scanner — Montage-Lager und Paket-Versand im Hintergrund.

USB-Handscanner sendet Zeichen wie eine Tastatur. Dieses Programm erkennt
schnelle Barcode-Impulse und bucht sofort auf a320-shop.ch, auch wenn der
Browser nicht offen ist.

Kein Mitschreiben normaler Tastatur — nur sehr schnelle Scanner-Folgen.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import tkinter as tk
from tkinter import messagebox, simpledialog

IS_WIN = sys.platform == "win32"
if IS_WIN:
    import ctypes

SHOP = "https://a320-shop.ch"
LAGER_SCAN_URL = SHOP + "/admin/lager/scan"
VERSAND_SCAN_URL = SHOP + "/admin/versand/scan"
FERTIGUNG_SCAN_URL = SHOP + "/admin/fertigung/scan"
LOGIN_URL = SHOP + "/admin/login"
TOKEN_URL = SHOP + "/admin/lager/scanner-token"
CREATE_URL = SHOP + "/admin/lager/teil"
LAGER_TABS = [
    ("led", "LED"),
    ("3d", "3D-Druck"),
    ("mip", "MIP"),
    ("pedestal", "Pedestal"),
    ("pcb", "PCB"),
    ("elektronik", "Elektronik"),
    ("schrauben", "Schrauben"),
    ("sonstiges", "Sonstiges"),
]
from skypanel_paths import skypanel_cfg_dir

CFG_DIR = skypanel_cfg_dir()
CFG_FILE = CFG_DIR / "scanner.json"

if IS_WIN:
    user32 = ctypes.windll.user32
    WH_KEYBOARD_LL = 13
    WM_KEYDOWN = 0x0100
    VK_RETURN = 0x0D
    LLKHF_INJECTED = 0x10

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", ctypes.c_uint32),
            ("scanCode", ctypes.c_uint32),
            ("flags", ctypes.c_uint32),
            ("time", ctypes.c_uint32),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    HOOKPROC = ctypes.WINFUNCTYPE(
        ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long,
        ctypes.c_int,
        ctypes.c_size_t,
        ctypes.c_void_p,
    )
else:
    user32 = None
    WH_KEYBOARD_LL = 0
    WM_KEYDOWN = 0
    VK_RETURN = 0
    LLKHF_INJECTED = 0
    KBDLLHOOKSTRUCT = None  # type: ignore[misc, assignment]
    HOOKPROC = None  # type: ignore[misc, assignment]


def load_cfg() -> dict:
    if CFG_FILE.exists():
        try:
            return json.loads(CFG_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_cfg(data: dict) -> None:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    old = load_cfg()
    old.update(data)
    CFG_FILE.write_text(json.dumps(old, indent=2), encoding="utf-8")


def foreground_title() -> str:
    if not IS_WIN or user32 is None:
        return ""
    hwnd = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value or ""


def should_skip_global() -> bool:
    if not IS_WIN:
        return False
    title = foreground_title().lower()
    needles = (
        "montage-lager",
        "etiketten",
        "versand scannen",
        "paket-versand",
        "paket versenden",
        "scanner-fenster",
        "lieferschein",
        "wareneingang",
    )
    return any(n in title for n in needles)


def _post_json(url: str, token: str, payload: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Lager-Token": token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            data = json.loads(raw)
        except Exception:
            data = {"ok": False, "error": raw[:200] or f"HTTP {exc.code}"}
        data["http"] = exc.code
        return data


def post_scan(token: str, barcode: str, mode: str, qty: int = 1) -> dict:
    return _post_json(
        LAGER_SCAN_URL,
        token,
        {"barcode": barcode, "mode": mode, "qty": int(qty), "token": token},
    )


def post_versand(token: str, barcode: str, pending_id: int | None) -> dict:
    payload = {"code": barcode, "token": token}
    if pending_id:
        payload["pending_id"] = pending_id
    return _post_json(VERSAND_SCAN_URL, token, payload)


def classify_barcode(code: str) -> str:
    """auto: job sheet, post tracking, or warehouse part."""
    c = re.sub(r"\s+", "", code or "").upper()
    if re.fullmatch(r"K\d+A\d+", c) or re.fullmatch(r"(ORD|A)-?\d+", c):
        return "job"
    if c.startswith("99") or (
        c.replace(".", "").isdigit() and len(c.replace(".", "")) >= 12
    ):
        return "post"
    return "lager"


def post_create(token: str, name: str, barcode: str, qty: int, category: str) -> dict:
    return _post_json(
        CREATE_URL,
        token,
        {
            "name": name,
            "barcode": barcode,
            "qty": int(qty),
            "category": category,
            "token": token,
        },
    )


def post_fertigung(token: str, barcode: str) -> dict:
    return _post_json(
        FERTIGUNG_SCAN_URL,
        token,
        {"code": barcode, "token": token},
    )


def fetch_token(password: str) -> str:
    body = json.dumps({"password": password or "skypanel"}).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            data = json.loads(raw)
        except Exception:
            data = {"error": raw[:200] or f"HTTP {exc.code}"}
        raise RuntimeError(data.get("error") or "Login fehlgeschlagen") from exc
    if not data.get("token"):
        raise RuntimeError(data.get("error") or "Kein Token")
    return data["token"]


DARK_BG = "#0b1220"
FIELD_BG = "#1e293b"
FIELD_FG = "#ffffff"
MUTED = "#94a3b8"


def style_entry(widget: tk.Entry) -> tk.Entry:
    widget.configure(
        bg=FIELD_BG,
        fg=FIELD_FG,
        insertbackground=FIELD_FG,
        relief="flat",
        highlightthickness=1,
        highlightbackground="#334155",
        highlightcolor="#f59e0b",
        disabledbackground=FIELD_BG,
        disabledforeground=MUTED,
    )
    return widget


def style_option(menu: tk.OptionMenu) -> tk.OptionMenu:
    menu.configure(
        bg=FIELD_BG,
        fg=FIELD_FG,
        activebackground="#334155",
        activeforeground=FIELD_FG,
        highlightthickness=0,
        relief="flat",
        bd=0,
    )
    menu["menu"].configure(
        bg=FIELD_BG,
        fg=FIELD_FG,
        activebackground="#334155",
        activeforeground=FIELD_FG,
    )
    return menu


def style_btn(widget: tk.Button, accent: bool = False) -> tk.Button:
    if accent:
        widget.configure(
            bg="#f59e0b",
            fg="#111111",
            activebackground="#fbbf24",
            activeforeground="#111111",
            relief="flat",
            bd=0,
        )
    else:
        widget.configure(
            bg=FIELD_BG,
            fg=FIELD_FG,
            activebackground="#334155",
            activeforeground=FIELD_FG,
            relief="flat",
        )
    return widget


class ScannerApp:
    def __init__(self) -> None:
        start_ship = "--versand" in sys.argv or "-v" in sys.argv
        start_job = "--fertigung" in sys.argv or "-f" in sys.argv
        if start_job:
            self.mode = "job"
        elif start_ship:
            self.mode = "ship"
        else:
            self.mode = "auto"
        self.intake = False
        self.pending_id = None
        self.busy = False
        self.token = load_cfg().get("token") or ""
        self.buf = ""
        self.last = 0.0
        self.hook = None
        self.proc = None
        self.root = tk.Tk()
        self.root.geometry("600x700")
        self.root.minsize(420, 480)
        self.root.configure(bg="#0b1220")
        fg = "#e2e8f0"

        # Oben fix: Scan-Feld (auf kleinem Pi-Bildschirm immer sichtbar)
        top = tk.Frame(self.root, bg="#0b1220")
        top.pack(fill="x", padx=12, pady=(10, 4))
        self.title_lbl = tk.Label(
            top, text="", bg="#0b1220", fg=fg, font=("Segoe UI", 15, "bold"),
        )
        self.title_lbl.pack(anchor="w")
        self.hint = tk.Label(
            top, text="", bg="#0b1220", fg="#94a3b8", justify="left", wraplength=560,
        )
        self.hint.pack(anchor="w", pady=(2, 6))

        scan_box = tk.LabelFrame(
            top,
            text="Scan hier (USB-Scanner → Enter)",
            bg="#0b1220",
            fg="#86efac",
            padx=10,
            pady=6,
        )
        scan_box.pack(fill="x")
        self.scan_entry = style_entry(tk.Entry(scan_box, font=("Segoe UI", 18), width=28))
        self.scan_entry.pack(fill="x", pady=2)
        self.scan_entry.bind("<Return>", self._on_scan_entry)
        if not IS_WIN:
            tk.Label(
                scan_box,
                text="Fenster offen lassen und hier scannen.",
                bg="#0b1220",
                fg="#64748b",
            ).pack(anchor="w")

        self.status = tk.Label(
            top, text="Bereit", bg="#142a1a", fg="#86efac",
            wraplength=540, pady=8, padx=10, font=("Segoe UI", 11, "bold"),
        )
        self.status.pack(fill="x", pady=(8, 4))

        # Scrollbarer Rest
        wrap = tk.Frame(self.root, bg="#0b1220")
        wrap.pack(fill="both", expand=True)
        self._canvas = tk.Canvas(wrap, bg="#0b1220", highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        body = tk.Frame(self._canvas, bg="#0b1220")
        self._body_id = self._canvas.create_window((0, 0), window=body, anchor="nw")

        def _on_body_configure(_event=None) -> None:
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))

        def _on_canvas_configure(event) -> None:
            self._canvas.itemconfigure(self._body_id, width=event.width)

        body.bind("<Configure>", _on_body_configure)
        self._canvas.bind("<Configure>", _on_canvas_configure)

        def _wheel(event) -> None:
            # Linux: Button-4/5, Windows: delta
            if getattr(event, "num", None) == 4 or getattr(event, "delta", 0) > 0:
                self._canvas.yview_scroll(-1, "units")
            elif getattr(event, "num", None) == 5 or getattr(event, "delta", 0) < 0:
                self._canvas.yview_scroll(1, "units")

        self._canvas.bind_all("<MouseWheel>", _wheel)
        self._canvas.bind_all("<Button-4>", _wheel)
        self._canvas.bind_all("<Button-5>", _wheel)

        bar = tk.Frame(body, bg="#0b1220")
        bar.pack(pady=8, padx=12, anchor="w")
        self.mode_var = tk.StringVar(value=self.mode)
        tk.Radiobutton(
            bar, text="Auto (empfohlen)", variable=self.mode_var, value="auto",
            bg="#0b1220", fg="#fde68a", selectcolor="#1e293b",
            activebackground="#0b1220", command=self._sync_mode,
        ).pack(side="left", padx=6)
        tk.Radiobutton(
            bar, text="Nur Fertigung", variable=self.mode_var, value="job",
            bg="#0b1220", fg="#e2e8f0", selectcolor="#1e293b",
            activebackground="#0b1220", command=self._sync_mode,
        ).pack(side="left", padx=6)
        tk.Radiobutton(
            bar, text="Nur Versand", variable=self.mode_var, value="ship",
            bg="#0b1220", fg="#93c5fd", selectcolor="#1e293b",
            activebackground="#0b1220", command=self._sync_mode,
        ).pack(side="left", padx=6)

        lager = tk.LabelFrame(
            body, text="Montage-Lager  (wie auf der Website)",
            bg="#0b1220", fg="#fde68a", padx=12, pady=10,
        )
        lager.pack(fill="x", padx=12, pady=8)
        self.lager_dir_var = tk.StringVar(value="out")
        self.intake_var = tk.BooleanVar(value=False)
        row_dir = tk.Frame(lager, bg="#0b1220")
        row_dir.pack(anchor="w")
        tk.Radiobutton(
            row_dir, text="Raus (Verbrauch, Alltag)", variable=self.lager_dir_var, value="out",
            bg="#0b1220", fg="#fca5a5", selectcolor="#1e293b",
            activebackground="#0b1220", command=self._sync_lager,
        ).pack(side="left", padx=(0, 14))
        tk.Radiobutton(
            row_dir, text="Wareneingang (neue Lieferung)", variable=self.lager_dir_var, value="in",
            bg="#0b1220", fg="#86efac", selectcolor="#1e293b",
            activebackground="#0b1220", command=self._sync_lager,
        ).pack(side="left")
        qty_row = tk.Frame(lager, bg="#0b1220")
        qty_row.pack(anchor="w", pady=(10, 4))
        tk.Label(qty_row, text="Stückzahl", bg="#0b1220", fg="#e2e8f0", font=("Segoe UI", 11, "bold")).pack(side="left", padx=(0, 8))
        self.qty_var = tk.StringVar(value="1")
        self.qty_entry = style_entry(tk.Entry(
            qty_row, textvariable=self.qty_var, width=10, font=("Segoe UI", 16),
        ))
        self.qty_entry.pack(side="left")
        tk.Label(
            qty_row, text="z. B. 100 LEDs: Wareneingang, 100, einmal scannen",
            bg="#0b1220", fg="#64748b", wraplength=320, justify="left",
        ).pack(side="left", padx=8)

        neu = tk.LabelFrame(
            body, text="Neues Teil / Startbestand",
            bg="#0b1220", fg="#93c5fd", padx=12, pady=10,
        )
        neu.pack(fill="x", padx=12, pady=4)
        self.new_name = style_entry(tk.Entry(neu, width=36, font=("Segoe UI", 11)))
        self.new_barcode = style_entry(tk.Entry(neu, width=22, font=("Segoe UI", 11)))
        self.new_qty = style_entry(tk.Entry(neu, width=8, font=("Segoe UI", 11)))
        self.new_qty.insert(0, "0")
        tk.Label(neu, text="Name", bg="#0b1220", fg="#94a3b8").grid(row=0, column=0, sticky="w")
        self.new_name.grid(row=0, column=1, columnspan=3, sticky="we", pady=2, padx=6)
        tk.Label(neu, text="Reiter", bg="#0b1220", fg="#94a3b8").grid(row=1, column=0, sticky="w")
        self.new_cat_label = tk.StringVar(value="Sonstiges")
        style_option(tk.OptionMenu(neu, self.new_cat_label, *[n for _k, n in LAGER_TABS])).grid(row=1, column=1, sticky="w", padx=6)
        tk.Label(neu, text="Barcode (leer = auto)", bg="#0b1220", fg="#94a3b8").grid(row=2, column=0, sticky="w")
        self.new_barcode.grid(row=2, column=1, sticky="w", padx=6, pady=2)
        tk.Label(neu, text="Startbestand", bg="#0b1220", fg="#94a3b8").grid(row=2, column=2, sticky="w")
        self.new_qty.grid(row=2, column=3, sticky="w", padx=6)
        style_btn(tk.Button(neu, text="Teil speichern", command=self.save_new_part), accent=True).grid(row=3, column=1, sticky="w", pady=8)

        btns = tk.Frame(body, bg="#0b1220")
        btns.pack(fill="x", padx=12, pady=12)
        style_btn(tk.Button(btns, text="Anmelden / Token holen", command=self.login)).pack(pady=4)
        style_btn(tk.Button(btns, text="Versand zurücksetzen", command=self.reset_ship)).pack(pady=2)
        style_btn(tk.Button(btns, text="Scanner schließen", command=self.stop)).pack(pady=8)
        tk.Label(
            body,
            text="Mausrad / Scrollleiste rechts zum Scrollen",
            bg="#0b1220",
            fg="#475569",
        ).pack(pady=(0, 16))

        self.root.protocol("WM_DELETE_WINDOW", self.stop)
        self._sync_mode()
        if "--autostart" in sys.argv:
            self.root.after(400, self.root.iconify)
        # Token still holen — kein Passwort-Dialog bei jedem Start
        self.root.after(100, self._ensure_token_silent)

    def _ready_status(self) -> None:
        ready = (
            "Verbunden — Scanner bereit (auch minimiert)"
            if IS_WIN
            else "Verbunden — Scanner-Feld fokussieren und scannen"
        )
        self.status.config(text=ready, bg="#142a1a", fg="#86efac")
        if not IS_WIN:
            self.root.after(200, self.scan_entry.focus_set)

    def _ensure_token_silent(self) -> None:
        """Passwort aus Config (Standard skypanel) — kein nerviger Dialog."""
        if self.token:
            self._ready_status()
            return
        pw = str(load_cfg().get("password") or "skypanel")
        self.status.config(text="Verbinde mit Shop…", bg="#1e3a5f", fg="#93c5fd")

        def work() -> None:
            try:
                token = fetch_token(pw)
                save_cfg({"token": token, "password": pw})
                def ok() -> None:
                    self.token = token
                    self._ready_status()
                self.root.after(0, ok)
            except Exception as exc:
                def fail() -> None:
                    self.status.config(
                        text=f"Login fehlgeschlagen: {exc}",
                        bg="#2a1414",
                        fg="#fca5a5",
                    )
                    # Nur bei Fehler manuell nachfragen
                    self.login()
                self.root.after(0, fail)

        threading.Thread(target=work, daemon=True).start()

    def reset_ship(self) -> None:
        self.pending_id = None
        self.status.config(text="Versand zurückgesetzt — zuerst ORD-Packzettel scannen")

    def _sync_lager(self) -> None:
        self.intake_var.set(self.lager_dir_var.get() == "in")
        self.root.focus_set()
        self._sync_mode()

    def _cat_key(self) -> str:
        label = self.new_cat_label.get()
        for key, name in LAGER_TABS:
            if name == label:
                return key
        return "sonstiges"

    def save_new_part(self) -> None:
        if not self.token:
            self.login()
            if not self.token:
                return
        name = self.new_name.get().strip()
        if not name:
            messagebox.showerror("Lager", "Bitte einen Namen eingeben.", parent=self.root)
            return
        try:
            qty = int(self.new_qty.get().strip() or "0")
        except ValueError:
            qty = 0
        barcode = self.new_barcode.get().strip()
        self.status.config(text="Teil wird gespeichert …", bg="#1e3a5f", fg="#93c5fd")
        self.root.update_idletasks()

        def work() -> None:
            data = post_create(self.token, name, barcode, max(0, qty), self._cat_key())
            ok = bool(data.get("ok"))
            msg = data.get("message") or data.get("error") or "Fehler"
            def ui() -> None:
                self.status.config(
                    text=msg,
                    bg="#142a1a" if ok else "#2a1414",
                    fg="#86efac" if ok else "#fca5a5",
                )
                if ok:
                    self.new_name.delete(0, "end")
                    self.new_barcode.delete(0, "end")
                    self.new_qty.delete(0, "end")
                    self.new_qty.insert(0, "0")
                    self.qty_var.set("1")
                    self.root.focus_set()
            self.root.after(0, ui)

        threading.Thread(target=work, daemon=True).start()

    def _sync_mode(self) -> None:
        self.mode = self.mode_var.get()
        self.intake = bool(self.intake_var.get())
        save_cfg({"mode": self.mode})
        if self.mode == "ship":
            self.root.title("SkyPanel Paket-Scanner")
            self.title_lbl.config(text="Paket-Scanner")
            self.hint.config(
                text="1. Lieferschein  2. Post-Strichcode auf dem Paket"
            )
        elif self.mode == "job":
            self.root.title("SkyPanel Fertigung-Scanner")
            self.title_lbl.config(text="Fertigung-Scanner")
            self.hint.config(
                text="1. Scan → In Bearbeitung   2. gleicher Lieferschein → Verpackt"
            )
        else:
            self.root.title("SkyPanel Scanner")
            self.title_lbl.config(text="Auto-Scanner")
            extra = (
                "WARNEINGANG + Stückzahl, dann 1× scannen."
                if self.lager_dir_var.get() == "in"
                else "Verbrauch: Stückzahl (meist 1), dann scannen."
            )
            self.hint.config(
                text=(
                    "Code wird erkannt, Fenster darf minimiert sein.\n"
                    if IS_WIN
                    else "In das Scan-Feld tippen/scannen (Fenster offen lassen).\n"
                )
                + "Lieferschein → Bearbeitung, nochmals → Verpackt,\n"
                "Post-Etikett → Versendet, SP… → Lager.  " + extra
            )

    def login(self) -> None:
        pw = simpledialog.askstring(
            "Admin",
            "Passwort: skypanel  (einmalig, danach gespeichert)",
            show="*",
            parent=self.root,
            initialvalue="skypanel",
        )
        if not pw:
            return
        self.status.config(text="Verbinden mit a320-shop.ch …", bg="#1e3a5f", fg="#93c5fd")
        self.root.update_idletasks()
        try:
            token = fetch_token(pw)
        except Exception as exc:
            messagebox.showerror("Fehler", str(exc), parent=self.root)
            return
        self.token = token
        save_cfg({"token": token})
        self.status.config(text="Verbunden — Scanner bereit")

    def _read_qty(self) -> int:
        try:
            n = int(str(self.qty_var.get()).strip() or "1")
        except ValueError:
            n = 1
        return max(1, min(n, 99999))

    def _ask_intake_qty(self, code: str) -> int | None:
        preset = self._read_qty()
        self.root.deiconify()
        self.root.lift()
        self.busy = True
        try:
            n = simpledialog.askinteger(
                "Wareneingang",
                f"{code}\nWie viele Stück kommen dazu?\n(einmal scannen, Zahl eingeben — nicht 100× scannen)",
                parent=self.root,
                minvalue=1,
                maxvalue=99999,
                initialvalue=preset,
            )
        finally:
            self.busy = False
        return n

    def on_barcode(self, code: str) -> None:
        if not self.token:
            self.root.after(0, lambda: self.status.config(text="Bitte zuerst anmelden"))
            return
        if should_skip_global():
            return

        mode = self.mode_var.get()
        kind = classify_barcode(code)
        if mode == "auto":
            route = kind
        elif mode == "ship":
            route = "job" if kind == "job" else "post"
        elif mode == "job":
            route = "job"
        else:
            route = "lager"

        lager_qty = 1
        lager_mode = "out"
        if route == "lager":
            lager_mode = self.lager_dir_var.get() if hasattr(self, "lager_dir_var") else "out"
            lager_qty = self._read_qty()

        def work() -> None:
            if route == "job":
                data = post_fertigung(self.token, code)
                if data.get("ok") and data.get("order_id"):
                    self.pending_id = int(data["order_id"])
                if data.get("ok"):
                    msg = data.get("message") or "Auftrag aktualisiert"
                    ok = True
                else:
                    msg = data.get("error") or data.get("message") or "Scan fehlgeschlagen"
                    ok = False
            elif route == "post":
                data = post_versand(self.token, code, self.pending_id)
                if data.get("step") == "need_tracking" and data.get("order_id"):
                    self.pending_id = int(data["order_id"])
                    msg = data.get("message") or f"#{self.pending_id} — jetzt Post scannen"
                    ok = True
                elif data.get("step") == "shipped":
                    self.pending_id = None
                    msg = data.get("message") or "Versendet"
                    ok = True
                else:
                    msg = data.get("error") or data.get("message") or "Scan fehlgeschlagen"
                    ok = False
            else:
                data = post_scan(self.token, code, lager_mode, lager_qty)
                if data.get("error") == "unknown" or data.get("http") == 404:
                    msg = f"Unbekannt: {code} — unten Name + Startbestand speichern"
                    ok = False
                    def fill() -> None:
                        self.new_barcode.delete(0, "end")
                        self.new_barcode.insert(0, code)
                        self.root.deiconify()
                        self.root.lift()
                    self.root.after(0, fill)
                elif data.get("ok") is False and data.get("error"):
                    msg = data["error"]
                    ok = False
                elif data.get("name"):
                    booked = int(data.get("booked") or lager_qty)
                    verb = "Rein" if data.get("kind") == "in" else "Raus"
                    msg = f"{verb} {booked}× {data['name']} → {data['qty']} Stück"
                    ok = True
                    if data.get("kind") == "in":
                        self.root.after(0, lambda: self.qty_var.set("1"))
                else:
                    msg = str(data.get("error") or "Scan fehlgeschlagen")
                    ok = False

            def ui() -> None:
                self.status.config(
                    text=msg,
                    bg="#142a1a" if ok else "#2a1414",
                    fg="#86efac" if ok else "#fca5a5",
                )

            self.root.after(0, ui)

        threading.Thread(target=work, daemon=True).start()

    def _on_scan_entry(self, _event=None) -> None:
        code = (self.scan_entry.get() or "").strip()
        self.scan_entry.delete(0, "end")
        if len(code) >= 3:
            self.on_barcode(code)
        self.root.after(50, self.scan_entry.focus_set)

    def low_level(self, nCode, wParam, lParam):
        if not IS_WIN or user32 is None:
            return 0
        if nCode >= 0 and wParam == WM_KEYDOWN:
            info = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if info.flags & LLKHF_INJECTED:
                return user32.CallNextHookEx(self.hook, nCode, wParam, lParam)
            if getattr(self, "busy", False):
                return user32.CallNextHookEx(self.hook, nCode, wParam, lParam)
            try:
                focused = self.root.focus_get()
                if focused is not None and focused.winfo_class() in ("Entry", "Spinbox", "TEntry", "Text"):
                    return user32.CallNextHookEx(self.hook, nCode, wParam, lParam)
            except Exception:
                pass
            now = time.perf_counter()
            gap = now - self.last
            self.last = now
            vk = info.vkCode
            if vk == VK_RETURN:
                if len(self.buf) >= 3:
                    code = self.buf
                    self.buf = ""
                    self.on_barcode(code)
                else:
                    self.buf = ""
            else:
                ch = vk_to_char(vk)
                if ch:
                    if gap > 0.08:
                        self.buf = ""
                    self.buf += ch
        return user32.CallNextHookEx(self.hook, nCode, wParam, lParam)

    def start_hook(self) -> None:
        if not IS_WIN:
            return
        self.proc = HOOKPROC(self.low_level)
        self.hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self.proc, None, 0)
        if not self.hook:
            messagebox.showerror("Scanner", "Tastatur-Hook fehlgeschlagen.")

    def stop(self) -> None:
        try:
            self._canvas.unbind_all("<MouseWheel>")
            self._canvas.unbind_all("<Button-4>")
            self._canvas.unbind_all("<Button-5>")
        except Exception:
            pass
        if IS_WIN and self.hook and user32 is not None:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None
        self.root.destroy()

    def run(self) -> None:
        self.start_hook()
        # Kein Dauer-Topmost — blockiert sonst das Schließen auf dem Pi-Desktop
        if not IS_WIN:
            self.root.after(200, self.scan_entry.focus_set)
        self.root.mainloop()


def vk_to_char(vk: int) -> str:
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x60 <= vk <= 0x69:
        return chr(ord("0") + (vk - 0x60))
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    if vk == 0xBD or vk == 0x6D:
        return "-"
    extra = {
        0xBA: "",
        0xBB: "",
        0xBC: "",
        0xBE: "",
        0xBF: "",
        0xC0: "",
        0xDB: "",
        0xDC: "",
        0xDD: "",
        0xDE: "",
    }
    if vk in extra:
        return extra[vk]
    return ""


def main() -> int:
    ScannerApp().run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
