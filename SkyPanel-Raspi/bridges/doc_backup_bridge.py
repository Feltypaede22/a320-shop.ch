"""SkyPanel Doc-Backup Bridge — PDFs vom Shop auf Raspi-Desktop / PC-Ordner.

Holt automatisch:
  - Lieferschein + Rechnung  →  Lieferung/Rechnung-Backup-Ordner
  - Lagerbestand-PDF         →  PDF BACKUP

Laeuft auf dem Raspberry Pi (Hub) und optional auf dem Windows-PC
(damit Desktop\\a320-shop.ch\\… auch gefuellt wird).

Der Shop speichert PDFs nur kurz in einer Queue; nach Abholung durch
Raspi + PC wird der Server wieder geleert. Dauerhaft nur hier lokal.
"""
from __future__ import annotations

import json
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SHOP = "https://a320-shop.ch"
TOKEN_URL = SHOP + "/admin/lager/scanner-token"
POLL_URL = SHOP + "/admin/lager/doc-backup/poll"
ACK_URL = SHOP + "/admin/lager/doc-backup/ack"
PDF_URL = SHOP + "/admin/lager/doc-backup/{job_id}/pdf"

try:
    from skypanel_paths import skypanel_cfg_dir

    CFG_DIR = skypanel_cfg_dir()
except Exception:
    CFG_DIR = Path.home() / ".skypanel"
CFG_PATH = CFG_DIR / "doc_backup_bridge.json"
POLL_SEC = 10


def default_dirs() -> dict[str, Path]:
    """Zielordner je nach OS."""
    home = Path.home()
    if sys.platform == "win32":
        root = home / "Desktop" / "a320-shop.ch"
        return {
            "pdf_backup": root / "PDF BACKUP",
            "docs": root / "Liefe rechnung backup",
        }
    desk = home / "Desktop"
    if not desk.is_dir():
        desk = home / "Schreibtisch"
    if not desk.is_dir():
        desk = home
    return {
        "pdf_backup": desk / "PDF BACKUP",
        "docs": desk / "Lieferung Rechnung Backup",
    }


def ensure_dirs(dirs: dict[str, Path]) -> None:
    dirs["pdf_backup"].mkdir(parents=True, exist_ok=True)
    docs = dirs["docs"]
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "Lieferscheine").mkdir(parents=True, exist_ok=True)
    (docs / "Rechnungen").mkdir(parents=True, exist_ok=True)


def load_cfg() -> dict:
    cfg: dict = {}
    if CFG_PATH.exists():
        try:
            cfg = json.loads(CFG_PATH.read_text(encoding="utf-8-sig"))
        except Exception:
            cfg = {}
    dirs = default_dirs()
    cfg.setdefault("password", "skypanel")
    cfg.setdefault("enabled", True)
    cfg.setdefault("poll_seconds", POLL_SEC)
    # Feste Client-IDs: Server loescht erst wenn raspi + pc beide geholt haben
    cfg["client_id"] = "pc" if sys.platform == "win32" else "raspi"
    cfg.setdefault("pdf_backup_dir", str(dirs["pdf_backup"]))
    cfg.setdefault("docs_dir", str(dirs["docs"]))
    return cfg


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
    with urllib.request.urlopen(req, timeout=90) as resp:
        return resp.read()


def login_token(password: str) -> str:
    data = http_json(TOKEN_URL, {"password": password})
    if not data.get("ok") or not data.get("token"):
        raise RuntimeError(data.get("error") or "Token fehlgeschlagen")
    return str(data["token"])


def target_for_kind(cfg: dict, kind: str) -> Path:
    docs = Path(cfg["docs_dir"])
    if kind == "lagerbestand":
        return Path(cfg["pdf_backup_dir"])
    if kind == "lieferschein":
        return docs / "Lieferscheine"
    if kind == "rechnung":
        return docs / "Rechnungen"
    return docs


def process_jobs(cfg: dict, token: str, on_status=None) -> int:
    def status(msg: str) -> None:
        if on_status:
            on_status(msg)

    data = http_json(
        POLL_URL,
        {"client_id": cfg["client_id"], "limit": 20},
        token=token,
    )
    jobs = data.get("jobs") or []
    if not jobs:
        return 0
    n = 0
    for job in jobs:
        jid = int(job["id"])
        kind = str(job.get("kind") or "")
        filename = Path(str(job.get("filename") or f"job_{jid}.pdf")).name
        dest_dir = target_for_kind(cfg, kind)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        try:
            pdf = http_bytes(PDF_URL.format(job_id=jid), token)
            if len(pdf) < 100 or not pdf.startswith(b"%PDF"):
                raise RuntimeError("Ungueltige PDF")
            dest.write_bytes(pdf)
            http_json(
                ACK_URL,
                {"job_id": jid, "client_id": cfg["client_id"]},
                token=token,
            )
            n += 1
            status(f"OK {kind}: {filename}")
        except Exception as exc:
            status(f"Fehler job {jid}: {exc}")
    return n


def run_loop(on_status=None) -> None:
    cfg = load_cfg()
    ensure_dirs(
        {
            "pdf_backup": Path(cfg["pdf_backup_dir"]),
            "docs": Path(cfg["docs_dir"]),
        }
    )
    save_cfg(cfg)
    if not cfg.get("enabled", True):
        if on_status:
            on_status("Backup-Bridge deaktiviert")
        return
    password = str(cfg.get("password") or "skypanel")
    interval = max(5, int(cfg.get("poll_seconds") or POLL_SEC))
    token = ""
    if on_status:
        on_status(
            f"Backup aktiv → PDF: {cfg['pdf_backup_dir']} | Docs: {cfg['docs_dir']}"
        )
    while True:
        try:
            if not token:
                token = login_token(password)
            process_jobs(cfg, token, on_status=on_status)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                token = ""
            if on_status:
                on_status(f"HTTP {exc.code}")
        except Exception as exc:
            token = ""
            if on_status:
                on_status(f"Warte… {exc}")
        time.sleep(interval)


if __name__ == "__main__":
    print(f"host={socket.gethostname()} platform={sys.platform}")
    run_loop(on_status=print)
