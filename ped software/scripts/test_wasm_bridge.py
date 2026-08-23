"""Kurzer Diagnose-Test fuer WASM-Bridge (Bridge-Host + CommBus)."""
from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CPP = ROOT / "msfs-bridge-host" / "build" / "Release" / "fcp-bridge-host.exe"
PY = ROOT / "app" / "services" / "sim_backend" / "python_bridge_host.py"
WASM = Path.home() / (
    "AppData/Local/Packages/Microsoft.Limitless_8wekyb3d8bbwe/"
    "LocalCache/Packages/Community/fenix-panel-bridge/modules/FenixPanelBridge.wasm"
)


def probe(host_cmd: list[str], label: str) -> None:
    print(f"\n==> {label}")
    proc = subprocess.Popen(host_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(2.0)
    try:
        sock = socket.create_connection(("127.0.0.1", 28765), timeout=2)
        sock.settimeout(3)
        for op in ("ping", "wasm_ping"):
            sock.sendall((f'{{"op":"{op}"}}\n').encode())
            data = sock.recv(4096)
            print(f"  {op}: {data.decode('utf-8', errors='replace').strip()}")
        sock.close()
    except Exception as exc:
        print(f"  FEHLER: {exc}")
        if proc.stdout:
            out = proc.stdout.read(2000)
            if out:
                print(out)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except Exception:
            proc.kill()


def main() -> int:
    print(f"WASM-Datei: {WASM} ({'OK' if WASM.is_file() else 'FEHLT'})")
    if CPP.is_file():
        probe([str(CPP), "28765"], "C++ Bridge Host")
    else:
        print("C++ Bridge Host fehlt")
    if PY.is_file():
        probe([sys.executable, str(PY), "28765"], "Python Bridge Host")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
