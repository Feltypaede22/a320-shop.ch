#!/usr/bin/env python3
"""
INT LT Schalter-Tester (UDP → 127.0.0.1:5005).

    python test_int_lt_gui.py
"""

from __future__ import annotations

import json
import socket
import sys

from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


HOST = "127.0.0.1"
PORT = 5005


def send_udp(payload: dict) -> None:
    raw = json.dumps(payload).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(raw, (HOST, PORT))
        print(f"→ {HOST}:{PORT}  {payload}", flush=True)
    finally:
        sock.close()


class Tester(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("INT LT / Beacon Tester")
        self.resize(320, 280)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"UDP Ziel: {HOST}:{PORT}"))

        buttons = [
            ("OFF (0) — Cold & Dark", {"int_lt": 0}),
            ("DIM (1) — Boarding", {"int_lt": 1}),
            ("BRT (2) — Flight", {"int_lt": 2}),
            ("BEACON ON", {"beacon": True, "engines": True}),
            ("BEACON OFF + INT LT 0", {"beacon": False, "engines": False, "int_lt": 0}),
        ]
        for label, payload in buttons:
            btn = QPushButton(label)
            btn.setMinimumHeight(40)
            btn.clicked.connect(lambda _=False, p=payload: send_udp(p))
            layout.addWidget(btn)


def main() -> int:
    app = QApplication(sys.argv)
    w = Tester()
    w.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
