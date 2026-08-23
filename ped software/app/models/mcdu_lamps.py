"""Winwing MCDU annunciator lamp state."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class McduLampState:
    fail: bool = False
    fm: bool = False
    fm1: bool = False
    fm2: bool = False
    ind: bool = False
    mcdu: bool = False
    menu: bool = False
    rdy: bool = False
