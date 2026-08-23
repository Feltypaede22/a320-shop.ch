"""Probe Fenix GraphQL datarefs for MCDU state."""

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


def main() -> int:
    names: list[str] = []
    for index in (1, 2):
        for suffix in (
            "display",
            "annunciators",
            "leds",
            "backlight",
            "brightness",
            "keyboard",
            "status",
            "power",
            "annunciator",
            "keyboard_brightness",
            "display_brightness",
        ):
            names.append(f"aircraft.mcdu{index}.{suffix}")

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
                                "variables": {"names": names},
                                "operationName": "OnDataRefChanged",
                            },
                        }
                    )
                )
                subscribed = True
            if message.get("type") == "next":
                data_ref = message["payload"]["data"]["dataRefs"]
                value = data_ref.get("value")
                preview = str(value)[:160] if value is not None else "null"
                print(f"{data_ref['name']} = {preview}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
