"""COM1 Active/STBY <-> ATC/OFP Frequenz-Abgleich."""

from __future__ import annotations

import re
from typing import Iterable, Literal, Optional

_FREQ_RE = re.compile(r"(\d{2,3}[.,]\d{1,3})")

# „In der Nähe“ beim Drehen am RMP (nicht exakt) → rot blinken
NEAR_MHZ = 0.050  # 50 kHz

MatchKind = Literal["exact", "near", "none"]


def normalize_freq(value: float | str | None) -> Optional[str]:
    """Normiert auf '121.500' (3 Nachkommastellen)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        mhz = float(value)
        # Manche Builds liefern Hz
        if mhz > 1000:
            mhz = mhz / 1_000_000.0
        if not (108.0 <= mhz <= 137.0):
            return None
        return f"{mhz:.3f}"
    text = str(value).strip().replace(",", ".")
    m = _FREQ_RE.search(text)
    if not m:
        return None
    try:
        return f"{float(m.group(1)):.3f}"
    except ValueError:
        return None


def freq_delta_mhz(a: str | None, b: str | None) -> Optional[float]:
    na, nb = normalize_freq(a), normalize_freq(b)
    if not na or not nb:
        return None
    return abs(float(na) - float(nb))


def freq_match_kind(
    com: str | None,
    targets: Iterable[str],
    *,
    near_mhz: float = NEAR_MHZ,
) -> MatchKind:
    """exact = RMP trifft Frequenz | near = nah dran | none."""
    n = normalize_freq(com)
    if not n:
        return "none"
    want = {normalize_freq(f) for f in targets}
    want.discard(None)
    if not want:
        return "none"
    if n in want:
        return "exact"
    c = float(n)
    for t in want:
        if abs(c - float(t)) <= near_mhz + 1e-9:
            return "near"
    return "none"


def freqs_match(com1: str | None, ofp_freqs: Iterable[str]) -> bool:
    return freq_match_kind(com1, ofp_freqs) == "exact"


def best_match_kind(
    active: str | None,
    stby: str | None,
    targets: Iterable[str],
    *,
    near_mhz: float = NEAR_MHZ,
) -> MatchKind:
    """Bester Status aus Active + STBY (exact > near > none)."""
    kinds = (
        freq_match_kind(active, targets, near_mhz=near_mhz),
        freq_match_kind(stby, targets, near_mhz=near_mhz),
    )
    if "exact" in kinds:
        return "exact"
    if "near" in kinds:
        return "near"
    return "none"


def collect_ofp_frequency_list(ofp) -> list[str]:
    """Sammelt alle OFP-/Lookup-Frequenzen als normierte Strings."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(raw: str | None) -> None:
        n = normalize_freq(raw)
        if n and n not in seen:
            seen.add(n)
            out.append(n)

    if ofp is None:
        return out
    for side in (getattr(ofp, "dep_freqs", None), getattr(ofp, "arr_freqs", None)):
        if side is None:
            continue
        for entry in getattr(side, "entries", []) or []:
            _add(getattr(entry, "frequency", None))
    for entry in getattr(ofp, "enroute_freqs", []) or []:
        _add(getattr(entry, "frequency", None))
    return out
