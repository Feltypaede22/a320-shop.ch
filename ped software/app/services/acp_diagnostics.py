"""ACP diagnostics, health overlay state and short event recorder."""

from __future__ import annotations

import json
import tempfile
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path


@dataclass
class AclHealthState:
    source: str
    board_id: str = ""
    encoder_id: str = ""
    raw_value: int | None = None
    direction: int = 0
    target: str = ""
    written_lvar: str = ""
    last_result: str = ""
    last_response_at: float = 0.0
    last_event_at: float = 0.0


class AcpDiagnosticsStore:
    def __init__(self) -> None:
        self._health: dict[str, AclHealthState] = {
            "ACP": AclHealthState(source="ACP"),
            "ACP-FO": AclHealthState(source="ACP-FO"),
        }
        self._events: deque[dict] = deque()
        self._max_age_sec = 30.0
        self._quick_test_until: dict[str, float] = {"ACP": 0.0, "ACP-FO": 0.0}
        self._quick_test_stats: dict[str, dict] = {
            "ACP": {"events": 0, "routed": 0, "sim_write": 0, "blocked": 0, "encoders": {}},
            "ACP-FO": {"events": 0, "routed": 0, "sim_write": 0, "blocked": 0, "encoders": {}},
        }

    @staticmethod
    def _norm_source(source: str) -> str:
        text = (source or "").strip().upper()
        return "ACP-FO" if text == "ACP-FO" else "ACP"

    def _trim(self) -> None:
        now = time.monotonic()
        while self._events and (now - float(self._events[0].get("t_mono", 0.0))) > self._max_age_sec:
            self._events.popleft()

    def start_quick_test(self, source: str, duration_sec: float = 20.0) -> None:
        key = self._norm_source(source)
        self._quick_test_until[key] = time.monotonic() + max(1.0, float(duration_sec))
        self._quick_test_stats[key] = {"events": 0, "routed": 0, "sim_write": 0, "blocked": 0, "encoders": {}}

    def quick_test_status(self, source: str) -> tuple[bool, dict, float]:
        key = self._norm_source(source)
        left = max(0.0, self._quick_test_until[key] - time.monotonic())
        return left > 0.0, dict(self._quick_test_stats[key]), left

    def record_event(
        self,
        *,
        source: str,
        board_id: str = "",
        encoder_id: str = "",
        raw_value: int | None = None,
        direction: int = 0,
        target: str = "",
        written_lvar: str = "",
        result: str = "",
    ) -> None:
        key = self._norm_source(source)
        now = time.monotonic()
        wall = time.time()
        self._events.append(
            {
                "t": wall,
                "t_mono": now,
                "source": key,
                "board_id": board_id,
                "encoder_id": encoder_id,
                "raw_value": raw_value,
                "direction": direction,
                "target": target,
                "written_lvar": written_lvar,
                "result": result,
            }
        )
        self._trim()
        hs = self._health[key]
        hs.board_id = board_id or hs.board_id
        hs.encoder_id = encoder_id or hs.encoder_id
        hs.raw_value = raw_value if raw_value is not None else hs.raw_value
        hs.direction = direction
        hs.target = target or hs.target
        hs.written_lvar = written_lvar or hs.written_lvar
        hs.last_result = result
        hs.last_event_at = now
        hs.last_response_at = wall

        active, _stats, _left = self.quick_test_status(key)
        if active:
            stats = self._quick_test_stats[key]
            enc_key = str(encoder_id or "").upper() or "-"
            enc_stats = stats["encoders"].setdefault(
                enc_key,
                {"events": 0, "routed": 0, "sim_write": 0},
            )
            stats["events"] += 1
            enc_stats["events"] += 1
            if result == "routed":
                stats["routed"] += 1
                enc_stats["routed"] += 1
            elif result == "sim_write":
                stats["sim_write"] += 1
                enc_stats["sim_write"] += 1
            elif result.startswith("blocked"):
                stats["blocked"] += 1

    def health_snapshot(self) -> dict[str, AclHealthState]:
        return {k: AclHealthState(**vars(v)) for k, v in self._health.items()}

    def export_recent_jsonl(self) -> str:
        self._trim()
        out_dir = Path(tempfile.gettempdir()) / "fenix_acp_diag"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"acp_events_{int(time.time())}.jsonl"
        lines = [json.dumps(item, ensure_ascii=False) for item in list(self._events)]
        path.write_text("\n".join(lines), encoding="utf-8")
        return str(path)


_STORE = AcpDiagnosticsStore()


def acp_diag_store() -> AcpDiagnosticsStore:
    return _STORE

