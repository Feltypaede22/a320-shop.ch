"""JSON-Zeilen-Protokoll Master ↔ Panel-Agent."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentBoardInfo:
    board_id: str
    module_name: str
    serial_port: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "board_id": self.board_id,
            "module_name": self.module_name,
            "serial_port": self.serial_port,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AgentBoardInfo:
        return cls(
            board_id=str(data.get("board_id", "")),
            module_name=str(data.get("module_name", "")),
            serial_port=str(data.get("serial_port", "")),
        )


@dataclass
class DistributedMessage:
    type: str
    payload: dict[str, Any] = field(default_factory=dict)

    def encode(self) -> bytes:
        body = {"type": self.type, **self.payload}
        return (json.dumps(body, separators=(",", ":")) + "\n").encode("utf-8")

    @classmethod
    def decode_line(cls, line: str) -> DistributedMessage | None:
        line = line.strip()
        if not line:
            return None
        try:
            data = json.loads(line)
        except (json.JSONDecodeError, TypeError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        msg_type = str(data.pop("type", "")).strip()
        if not msg_type:
            return None
        return cls(type=msg_type, payload=data)


def encode_serial_in(module_name: str, board_id: str, line: str) -> bytes:
    return DistributedMessage(
        "serial_in",
        {"module_name": module_name, "board_id": board_id, "line": line},
    ).encode()


def encode_serial_out_bytes(board_id: str, data: bytes) -> bytes:
    return DistributedMessage(
        "serial_out",
        {"board_id": board_id, "data": base64.b64encode(data).decode("ascii")},
    ).encode()
