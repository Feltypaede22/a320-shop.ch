"""SkyPanel Werkstatt-Station für Raspberry Pi.

Dashboard · Waren Ein/Aus · Lager Bestand
Daten kommen live von https://a320-shop.ch (Token).
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from flask import Flask, jsonify, render_template, request

ROOT = Path(__file__).resolve().parent.parent
CFG_PATH = Path(os.environ.get("SKYPANEL_CFG", str(ROOT / "config.json")))
SHOP = "https://a320-shop.ch"
STATIC_DIR = Path(__file__).resolve().parent / "static"

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")

_token_cache: dict[str, str] = {"token": "", "ts": "0"}


def load_cfg() -> dict:
    if CFG_PATH.exists():
        return json.loads(CFG_PATH.read_text(encoding="utf-8"))
    return {
        "shop_url": SHOP,
        "admin_password": "skypanel",
        "station_host": "0.0.0.0",
        "station_port": 8080,
    }


def http_json(url: str, data: dict | None = None, token: str = "", method: str = "GET") -> dict:
    body = None
    headers = {"Accept": "application/json", "User-Agent": "SkyPanel-Raspi/1.0"}
    if token:
        headers["X-Lager-Token"] = token
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_token(cfg: dict) -> str:
    """Einmal anmelden, Token merken — kein Passwort-Prompt im Browser."""
    import time

    cached = _token_cache.get("token") or ""
    try:
        age = time.time() - float(_token_cache.get("ts") or 0)
    except Exception:
        age = 99999
    if cached and age < 6 * 3600:
        return cached
    shop = (cfg.get("shop_url") or SHOP).rstrip("/")
    data = http_json(
        f"{shop}/admin/lager/scanner-token",
        {"password": cfg.get("admin_password") or "skypanel"},
    )
    if not data.get("ok") or not data.get("token"):
        raise RuntimeError(data.get("error") or "Token fehlgeschlagen")
    tok = str(data["token"])
    _token_cache["token"] = tok
    _token_cache["ts"] = str(time.time())
    return tok


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/status")
def api_status():
    cfg = load_cfg()
    shop = (cfg.get("shop_url") or SHOP).rstrip("/")
    try:
        token = get_token(cfg)
        data = http_json(f"{shop}/admin/lager/api/status", token=token)
        return jsonify(data)
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.get("/api/parts")
def api_parts():
    cfg = load_cfg()
    shop = (cfg.get("shop_url") or SHOP).rstrip("/")
    q = (request.args.get("q") or "").strip()
    try:
        token = get_token(cfg)
        url = f"{shop}/admin/lager/api/parts"
        if q:
            url += "?" + urllib.parse.urlencode({"q": q})
        data = http_json(url, token=token)
        return jsonify(data)
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.post("/api/scan")
def api_scan():
    cfg = load_cfg()
    shop = (cfg.get("shop_url") or SHOP).rstrip("/")
    payload = request.get_json(silent=True) or {}
    try:
        token = get_token(cfg)
        data = http_json(
            f"{shop}/admin/lager/scan",
            {
                "barcode": payload.get("barcode") or "",
                "mode": payload.get("mode") or "out",
                "qty": int(payload.get("qty") or 1),
            },
            token=token,
        )
        return jsonify(data)
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {"ok": False, "error": str(exc)}
        return jsonify(body), exc.code
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.post("/api/fertigung")
def api_fertigung():
    """Auftrag scannen: Bestätigt→In Bearbeitung, In Bearbeitung→Verpackt (+ Etikett-Queue)."""
    cfg = load_cfg()
    shop = (cfg.get("shop_url") or SHOP).rstrip("/")
    payload = request.get_json(silent=True) or {}
    try:
        token = get_token(cfg)
        data = http_json(
            f"{shop}/admin/fertigung/scan",
            {"code": payload.get("code") or payload.get("barcode") or ""},
            token=token,
        )
        return jsonify(data)
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {"ok": False, "error": str(exc)}
        return jsonify(body), exc.code
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.post("/api/versand")
def api_versand():
    """1) Packzettel/ORD scannen 2) Post-Tracking scannen → Versendet."""
    cfg = load_cfg()
    shop = (cfg.get("shop_url") or SHOP).rstrip("/")
    payload = request.get_json(silent=True) or {}
    body = {"code": payload.get("code") or payload.get("barcode") or ""}
    if payload.get("pending_id") not in (None, ""):
        body["pending_id"] = payload.get("pending_id")
    try:
        token = get_token(cfg)
        data = http_json(f"{shop}/admin/versand/scan", body, token=token)
        return jsonify(data)
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read().decode("utf-8"))
        except Exception:
            err = {"ok": False, "error": str(exc)}
        return jsonify(err), exc.code
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


def main() -> None:
    cfg = load_cfg()
    host = cfg.get("station_host") or "0.0.0.0"
    port = int(cfg.get("station_port") or 8080)
    app.run(host=host, port=port, debug=False)


if __name__ == "__main__":
    main()
