"""Fenix EFB GraphQL (Port 8083) — Tasten via persistente Session."""

from __future__ import annotations

from app.services.fenix_efb_session import (
    FENIX_GRAPHQL_WS,
    SYSTEM_SWITCHES_PREFIX,
    FenixEfbSession,
    get_fenix_efb_session,
    get_mcdu_efb_session,
)

__all__ = [
    "FENIX_GRAPHQL_WS",
    "SYSTEM_SWITCHES_PREFIX",
    "FenixEfbGraphqlClient",
    "get_fenix_efb_client",
    "get_mcdu_efb_client",
]


class FenixEfbGraphqlClient:
    """Kompatibilitäts-Wrapper um die persistente FenixEfbSession."""

    def __init__(self, session: FenixEfbSession | None = None) -> None:
        self._session = session or get_fenix_efb_session()

    @property
    def is_connected(self) -> bool:
        return self._session.is_connected

    @property
    def last_error(self) -> str:
        return self._session.last_error

    def ensure_running(self) -> None:
        self._session.ensure_running()

    def write_switch(self, switch_name: str, value: int) -> bool:
        """Schreibt z. B. S_CDU1_KEY_CLR oder S_FCU_AP1 via system.switches."""
        return self._session.write_switch(switch_name, value)

    def write_switch_async(self, switch_name: str, value: int) -> None:
        """Nicht blockierend — für MCDU Millisekunden-Tastenpfad."""
        self._session.write_switch_async(switch_name, value)

    def pulse_switch_async(self, switch_name: str) -> None:
        """Fenix CDU-Impuls 1→0 in einem Worker-Durchlauf."""
        self._session.pulse_switch_async(switch_name)


def get_fenix_efb_client() -> FenixEfbGraphqlClient:
    return FenixEfbGraphqlClient()


def get_mcdu_efb_client() -> FenixEfbGraphqlClient:
    return FenixEfbGraphqlClient(session=get_mcdu_efb_session())
