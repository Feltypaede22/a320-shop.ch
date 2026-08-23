"""Versandetikett-Bridge — holt Jobs vom Shop, speichert Datei, druckt wenn konfiguriert.

Config: %AppData%\\SkyPanelLager\\label_bridge.json  bzw. ~/.config/SkyPanelLager/
  password, enabled, printer_name (leer = nur Datei speichern)

  python label_print_bridge.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from skypanel_paths import skypanel_cfg_dir

SHOP = "https://a320-shop.ch"
TOKEN_URL = SHOP + "/admin/lager/scanner-token"
POLL_URL = SHOP + "/admin/lager/label-print/poll"
ACK_URL = SHOP + "/admin/lager/label-print/ack"
TEXT_URL = SHOP + "/admin/lager/label-print/{job_id}/text"
PDF_URL = SHOP + "/admin/lager/label-print/{job_id}/pdf"
CFG_DIR = skypanel_cfg_dir()
CFG_FILE = CFG_DIR / "label_bridge.json"
OUT_DIR = CFG_DIR / "labels"


def load_cfg() -> dict:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if CFG_FILE.exists():
        return json.loads(CFG_FILE.read_text(encoding="utf-8"))
    cfg = {
        "password": "skypanel",
        "enabled": True,
        "printer_name": "",
        "poll_seconds": 5,
    }
    CFG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def save_cfg(cfg: dict) -> None:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    CFG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def http_json(url: str, data: dict | None = None, token: str = "") -> dict:
    body = None
    headers = {"Accept": "application/json", "User-Agent": "SkyPanel-LabelBridge/1.0"}
    if token:
        headers["X-Lager-Token"] = token
    method = "GET"
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode("utf-8"))


def login_token(password: str) -> str:
    data = http_json(TOKEN_URL, {"password": password})
    if not data.get("ok") or not data.get("token"):
        raise RuntimeError(data.get("error") or "Token fehlgeschlagen")
    return str(data["token"])


def fetch_pdf(job_id: int, token: str) -> bytes:
    url = PDF_URL.format(job_id=job_id)
    req = urllib.request.Request(
        url,
        headers={"X-Lager-Token": token, "User-Agent": "SkyPanel-LabelBridge/1.0"},
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        return resp.read()


def fetch_text(job_id: int, token: str) -> str:
    url = TEXT_URL.format(job_id=job_id)
    req = urllib.request.Request(
        url,
        headers={"X-Lager-Token": token, "User-Agent": "SkyPanel-LabelBridge/1.0"},
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        return resp.read().decode("utf-8", "replace")


def try_print(path: Path, printer_name: str) -> tuple[bool, str]:
    printer_name = (printer_name or "").strip()
    if not printer_name:
        return False, "no_printer"
    try:
        if sys.platform == "win32":
            return False, "waiting_windows_driver"
        cmd = ["lp", "-d", printer_name]
        if path.suffix.lower() == ".pdf":
            cmd += ["-o", "fit-to-page"]
        else:
            cmd += ["-o", "document-format=text/plain"]
        cmd.append(str(path))
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        return True, "printed"
    except Exception as exc:
        return False, str(exc)


def process_once(cfg: dict, token: str) -> None:
    data = http_json(POLL_URL, {"limit": 4}, token=token)
    for job in data.get("jobs") or []:
        jid = int(job["id"])
        oid = int(job["order_id"])
        try:
            path = OUT_DIR / f"etikett-{oid}-job{jid}.pdf"
            try:
                path.write_bytes(fetch_pdf(jid, token))
            except Exception:
                text = fetch_text(jid, token)
                path = OUT_DIR / f"etikett-{oid}-job{jid}.txt"
                path.write_text(text, encoding="utf-8")
            printed, detail = try_print(path, cfg.get("printer_name") or "")
            if printed:
                http_json(
                    ACK_URL,
                    {"job_id": jid, "ok": True},
                    token=token,
                )
                print(f"OK Job {jid} Auftrag #{oid} gedruckt → {path.name}")
            else:
                http_json(
                    ACK_URL,
                    {
                        "job_id": jid,
                        "ok": True,
                        "waiting_printer": True,
                        "error": f"Datei gespeichert ({detail}): {path}",
                    },
                    token=token,
                )
                print(f"WAIT Job {jid} Auftrag #{oid} → {path} ({detail})")
        except Exception as exc:
            try:
                http_json(
                    ACK_URL,
                    {"job_id": jid, "ok": False, "error": str(exc)[:400]},
                    token=token,
                )
            except Exception:
                pass
            print(f"ERR Job {jid}: {exc}")


def run_loop(on_status=None) -> None:
    cfg = load_cfg()
    if not cfg.get("enabled", True):
        msg = "Label-Bridge deaktiviert in Config"
        print(msg)
        if on_status:
            on_status(msg, False)
        return
    token = login_token(cfg.get("password") or "skypanel")
    msg = "Label-Bridge verbunden (Etiketten-Queue)"
    print(msg)
    if on_status:
        on_status(msg, True)
    interval = max(3, int(cfg.get("poll_seconds") or 5))
    while True:
        try:
            process_once(cfg, token)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                token = login_token(cfg.get("password") or "skypanel")
            print(f"HTTP {exc.code}")
            if on_status:
                on_status(f"HTTP {exc.code}", False)
        except Exception as exc:
            print(f"Poll: {exc}")
            if on_status:
                on_status(str(exc), False)
        time.sleep(interval)


if __name__ == "__main__":
    run_loop()
