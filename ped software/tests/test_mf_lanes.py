"""MF-Lanes: Queues getrennt, WASM-Write immer PanelHubRmp."""
from __future__ import annotations

import collections
import threading
import time
from unittest.mock import MagicMock

from app.services.mf_lanes import (
    FORCE_WRITE_LANE,
    MF_LANE_CLIENT,
    MF_LVARS_CLIENT,
    all_write_client_names,
    infer_mf_lane,
    lane_client_name,
    normalize_lane,
    write_channels_label,
)


def test_infer_mf_lane_families() -> None:
    assert FORCE_WRITE_LANE == "rmp"
    assert infer_mf_lane("L:E_PED_RMP1_OUTER") == "rmp"
    assert infer_mf_lane("L:S_PED_ATC_1") == "tcas"
    assert infer_mf_lane("L:A_ASP_VHF1_VOL") == "acp"
    assert infer_mf_lane("L:S_OH_SIGNS") == "other"
    assert infer_mf_lane("anything", explicit="acp") == "acp"
    assert normalize_lane("RMP") == "rmp"


def test_lane_client_names_all_rmp() -> None:
    assert all_write_client_names() == ("PanelHubRmp",)
    assert lane_client_name("rmp") == "PanelHubRmp"
    assert lane_client_name("acp") == "PanelHubRmp"
    assert lane_client_name("tcas") == "PanelHubRmp"
    assert MF_LVARS_CLIENT == "PanelHubRmp"
    assert set(MF_LANE_CLIENT.values()) == {"PanelHubRmp"}


def test_write_channels_label() -> None:
    assert "PanelHubRmp.Command" in write_channels_label()


def test_shared_cda_prefers_cmd_over_pot() -> None:
    from wasm_interface import WasmClientInterface

    client = WasmClientInterface.__new__(WasmClientInterface)
    client._lock = threading.RLock()
    client._lane_queues = {
        "tcas": collections.deque(),
        "rmp": collections.deque([("L:E_PED_RMP1_OUTER", 1.0)]),
        "acp": collections.deque(),
        "other": collections.deque([("__CMD__", "MF.ECAM")]),
    }
    client._lane_last_mf_cmd_at = {lane: 0.0 for lane in client._lane_queues}
    client._last_mf_cmd_at = 0.0
    client._lane_rr_index = 0
    client._flush_prefer_cmd = True
    client._queued_latest = {}
    client._queued_markers = set()
    client._lane_cmd_cda = {lane: 21 for lane in client._lane_queues}
    client._lane_cmd_def = {lane: 10 for lane in client._lane_queues}
    client._active_cmd_cda = 21
    client._active_cmd_def = 10
    client._dll = MagicMock()
    client._handle = MagicMock()
    sent: list[str] = []

    def _fake_send(text: str, *, lane: str | None = "other") -> None:
        sent.append(text)

    client._send_cmd = _fake_send  # type: ignore[method-assign]

    assert client.flush_write() is True
    assert sent == ["MF.ECAM"]
    # Nächster Tick bevorzugt Poti
    client._last_mf_cmd_at = 0.0
    assert client.flush_write() is True
    assert any("E_PED_RMP1_OUTER" in s for s in sent)


def test_lane_gap_shared_cda_uses_global() -> None:
    from wasm_interface import WasmClientInterface

    client = WasmClientInterface.__new__(WasmClientInterface)
    client._lock = threading.RLock()
    client._lane_queues = {
        "tcas": collections.deque(),
        "rmp": collections.deque([("__CMD__", "MF.RMP2")]),
        "acp": collections.deque(),
        "other": collections.deque(),
    }
    now = time.monotonic()
    client._lane_last_mf_cmd_at = {lane: 0.0 for lane in client._lane_queues}
    client._last_mf_cmd_at = now
    client._queued_latest = {}
    client._queued_markers = set()
    client._lane_cmd_cda = {lane: 21 for lane in client._lane_queues}
    client._lane_cmd_def = {lane: 10 for lane in client._lane_queues}
    client._active_cmd_cda = 21
    client._active_cmd_def = 10
    client._dll = MagicMock()
    client._handle = MagicMock()
    client._send_cmd = MagicMock()  # type: ignore[method-assign]

    assert client._flush_lane_write("rmp") is False
    client._last_mf_cmd_at = 0.0
    assert client._flush_lane_write("rmp") is True
