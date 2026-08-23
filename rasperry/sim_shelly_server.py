#!/usr/bin/env python3
"""
Lokaler Mock-Shelly (Gen2 RPC) für Windows-Tests.

    python sim_shelly_server.py
    → http://127.0.0.1:8080/rpc/Switch.Set?id=0&on=true|false
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse


HOST = "127.0.0.1"
PORT = 8080


class ShellyMockHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:  # quieter default
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        qs = parse_qs(parsed.query)

        if path.endswith("/rpc/Switch.Set") or path == "/rpc/Switch.Set":
            on_raw = (qs.get("on") or ["false"])[0].lower()
            turn_on = on_raw in ("1", "true", "on", "yes")
            if turn_on:
                print("[MOCK SHELLY] LAMPEN EINGESCHALTET (ON)", flush=True)
            else:
                print("[MOCK SHELLY] LAMPEN AUSGESCHALTET (OFF)", flush=True)
            body = b'{"was_on":false,"source":"mock"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path.endswith("/rpc/Switch.GetStatus") or "shelly" in path.lower():
            body = b'{"id":0,"source":"mock","output":false,"name":"MockShelly"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()
        self.wfile.write(b'{"error":"not found"}')


def main() -> int:
    server = HTTPServer((HOST, PORT), ShellyMockHandler)
    print(f"Mock-Shelly lauscht auf http://{HOST}:{PORT}", flush=True)
    print("Erwartet: /rpc/Switch.Set?id=0&on=true|false", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nMock-Shelly beendet.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
