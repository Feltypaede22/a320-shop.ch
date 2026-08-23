"""UDP-Befehl an die Bridge: Kamera-Lock erneut auslösen."""

from __future__ import annotations

import json
import socket
from typing import Optional


def request_camera_lock(
    *,
    host: str = "127.0.0.1",
    port: int = 5006,
    camera_id: Optional[int] = None,
    cmd: str = "lock_camera",
) -> bool:
    payload: dict = {"cmd": cmd}
    if camera_id is not None:
        payload["camera_id"] = int(camera_id)
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    try:
        sock.sendto(data, (host, int(port)))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass
