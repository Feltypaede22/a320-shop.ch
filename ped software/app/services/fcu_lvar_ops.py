"""Fenix FCU CalcCode-Snippets → direkte LVar-Operationen (SimConnect)."""

from __future__ import annotations

import re

from app.services.backend_lvar_client import BackendLvarClient

_ASSIGN_RE = re.compile(r"^(?P<value>-?\d+) \(>L:(?P<lvar>[^)]+)\)$")
_ENCODER_INC_RE = re.compile(r"^\(L:(?P<lvar>E_[^)]+)\) \+\+ \(>L:\1\)$")
_ENCODER_DEC_RE = re.compile(r"^\(L:(?P<lvar>E_[^)]+)\) -- \(>L:\1\)$")


def try_execute_lvar(lvar: BackendLvarClient | None, code: str) -> bool | None:
    """Führt einfache Fenix-CalcCodes per SimConnect-LVar aus.

    Returns:
        True/False wenn der Code erkannt und ausgeführt wurde,
        None wenn der Code nicht unterstützt wird.
    """
    if lvar is None:
        return None

    text = code.strip()
    if not text:
        return None

    match = _ASSIGN_RE.match(text)
    if match:
        return lvar.set(match.group("lvar"), float(match.group("value")))

    match = _ENCODER_INC_RE.match(text)
    if match:
        return lvar.increment(match.group("lvar"))

    match = _ENCODER_DEC_RE.match(text)
    if match:
        return lvar.decrement(match.group("lvar"))

    return None
