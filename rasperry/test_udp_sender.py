#!/usr/bin/env python3
"""
Test-UDP-Sender (PC → Raspberry Pi Tür-Display).

Usage:
    python test_udp_sender.py                 # sendet 0 → 1 → 2
    python test_udp_sender.py 192.168.1.20
    python test_udp_sender.py 192.168.1.20 1  # nur DIM
"""

from __future__ import annotations

import json
import socket
import sys
import time


def send_int_lt(host: str, value: int, port: int = 5005) -> None:
    payload = {"int_lt": int(value)}
    raw = json.dumps(payload).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(raw, (host, port))
        print(f"→ {host}:{port}  {payload}")
    finally:
        sock.close()


def main() -> int:
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    if len(sys.argv) > 2:
        send_int_lt(host, int(sys.argv[2]))
        return 0

    for value, label in ((0, "OFF"), (1, "DIM"), (2, "BRT")):
        print(f"--- INT LT {value} ({label}) ---")
        send_int_lt(host, value)
        time.sleep(2.5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
