"""FCU CalcCode → Fenix EFB GraphQL (nur explizite Zuweisungen N (>L:S_FCU_*))."""

from __future__ import annotations

import re

from app.services.fenix_efb_graphql import FenixEfbGraphqlClient

# GraphQL writeInt — nur feste Werte (Modus, Hold 1/0, Baro-Einheit)
_ASSIGN_RE = re.compile(r"^(?P<value>-?\d+) \(>L:(?P<switch>S_FCU_[^)]+)\)$")

# ++/-- sind LVar-Toggles/Inkremente — NICHT über write_switch (Fenix erwartet CalcCode)
_TOGGLE_RE = re.compile(r"^\(L:(?P<switch>S_FCU_[^)]+)\) (?:\+\+|--) \(>L:\1\)$")


def try_send_graphql(
    graphql: FenixEfbGraphqlClient,
    code: str,
    *,
    is_pressed: bool,
) -> bool | None:
    """GraphQL nur für Zuweisungen. None = CalcCode verwenden (++/--, E_FCU_*)."""
    text = code.strip()
    if not text:
        return None

    if _TOGGLE_RE.match(text):
        return None

    match = _ASSIGN_RE.match(text)
    if not match:
        return None

    switch = match.group("switch")
    value = int(match.group("value"))
    if not is_pressed:
        if value == 0:
            return graphql.write_switch(switch, 0)
        return True
    return graphql.write_switch(switch, value)
