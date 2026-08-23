"""Filter/deduplicate bridge messages before they hit the Qt UI thread."""

from __future__ import annotations

import time


class LiveLogPolicy:
    """Drop repetitive bridge noise; never drop errors.

    Sim >>> for panel buttons/encoders must stay visible — otherwise the Live
    Dialog looks “dead” while bridge_run.log still shows working WASM writes.
    Volume/MUX spam is still suppressed.
    """

    SUPPRESS_SUBSTR = (
        "[TCAS-BL]",
        "[ACP-BL]",
        "[RMP-BL]",
        "[CPT-DOOR-BL]",
        "[WXR-BL]",
        "Sim <<<",
        "Output Live-Push",
        "ACP RAW:",
        "DISP >>>",
        "DISP <<<",
        "HW <<<",
    )

    # High-rate volume / pot noise — keep out of the Live Dialog.
    SUPPRESS_SIM_SUBSTR = (
        "VOL-",
        "-MUX:",
        "raw=",
        "GSX ",
        "SWR Ansagen",
    )

    def __init__(self) -> None:
        self._last_at: dict[str, float] = {}
        self._bridge_message = ""
        self._bridge_at = 0.0

    def allow(self, message: str, level: str) -> bool:
        if level == "error":
            return True

        if any(token in message for token in self.SUPPRESS_SUBSTR):
            return False

        if message.startswith("Sim >>>") and any(
            token in message for token in self.SUPPRESS_SIM_SUBSTR
        ):
            return False

        if message.startswith("Bridge:"):
            now = time.monotonic()
            if message == self._bridge_message and (now - self._bridge_at) < 8.0:
                return False
            self._bridge_message = message
            self._bridge_at = now
            return True

        now = time.monotonic()
        # Button/encoder Sim-acks: short dedupe so rapid VHF/XFER stays visible.
        if message.startswith("Sim >>>"):
            min_gap = 0.35
        elif level == "warn":
            min_gap = 2.0
        else:
            min_gap = 4.0
        key = f"{level}:{message[:160]}"
        last = self._last_at.get(key, 0.0)
        if (now - last) < min_gap:
            return False
        self._last_at[key] = now
        if len(self._last_at) > 500:
            cutoff = now - 60.0
            self._last_at = {k: v for k, v in self._last_at.items() if v >= cutoff}
        return True
