"""Probe Fenix GraphQL MCDU LED indicators."""

from __future__ import annotations

import json
import sys

from websockets.sync.client import connect

QUERY = """
subscription OnDataRefChanged($names: [String!]!) {
  dataRefs(names: $names) {
    name
    value
  }
}
""".strip()

NAMES = [
    "system.indicators.I_CDU1_FAIL",
    "system.indicators.I_CDU1_FM",
    "system.indicators.I_CDU1_FM1",
    "system.indicators.I_CDU1_FM2",
    "system.indicators.I_CDU1_IND",
    "system.indicators.I_CDU1_MCDU_MENU",
    "system.indicators.I_CDU1_RDY",
    "aircraft.mcdu1.display",
]


def main() -> int:
    with connect(
        "ws://localhost:8083/graphql",
        subprotocols=["graphql-transport-ws"],
        open_timeout=5,
    ) as websocket:
        websocket.send(json.dumps({"type": "connection_init"}))
        subscribed = False
        for _ in range(20):
            message = json.loads(websocket.recv(timeout=3))
            if message.get("type") == "connection_ack" and not subscribed:
                websocket.send(
                    json.dumps(
                        {
                            "id": "probe",
                            "type": "subscribe",
                            "payload": {
                                "query": QUERY,
                                "variables": {"names": NAMES},
                                "operationName": "OnDataRefChanged",
                            },
                        }
                    )
                )
                subscribed = True
            if message.get("type") == "next":
                data_ref = message["payload"]["data"]["dataRefs"]
                print(f"{data_ref['name']} = {data_ref.get('value')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
