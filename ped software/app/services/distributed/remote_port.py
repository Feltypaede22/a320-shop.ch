"""Virtueller COM-Port auf dem Master — Daten kommen vom Panel-Agent."""

from __future__ import annotations

import threading


class RemoteSerialPort:
    """Duck-Type für pyserial — schreibt an Agent, liest aus Puffer."""

    def __init__(self, board_id: str, send_bytes) -> None:
        self.port = f"REMOTE:{board_id}"
        self._board_id = board_id
        self._send_bytes = send_bytes
        self._rx = bytearray()
        self._lock = threading.Lock()
        self.is_open = True

    def feed_text(self, line: str) -> None:
        data = (line + "\n").encode("utf-8", errors="replace")
        with self._lock:
            self._rx.extend(data)

    def feed_bytes(self, data: bytes) -> None:
        with self._lock:
            self._rx.extend(data)

    @property
    def in_waiting(self) -> int:
        with self._lock:
            return len(self._rx)

    def read(self, size: int = 1) -> bytes:
        with self._lock:
            n = min(size, len(self._rx))
            chunk = bytes(self._rx[:n])
            del self._rx[:n]
            return chunk

    def reset_input_buffer(self) -> None:
        with self._lock:
            self._rx.clear()

    def write(self, data: bytes | str) -> int:
        if isinstance(data, str):
            payload = data.encode("utf-8")
        else:
            payload = bytes(data)
        if payload:
            self._send_bytes(self._board_id, payload)
        return len(payload)

    def flush(self) -> None:
        return

    def close(self) -> None:
        self.is_open = False
