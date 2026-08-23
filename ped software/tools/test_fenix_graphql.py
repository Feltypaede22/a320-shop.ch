import json
import sys

try:
    from websockets.sync.client import connect
except ImportError:
    print("websockets missing")
    sys.exit(1)

QUERY = (
    "subscription OnDataRefChanged($names: [String!]!) "
    "{ dataRefs(names: $names) { name value } }"
)

try:
    with connect(
        "ws://localhost:8083/graphql",
        subprotocols=["graphql-transport-ws"],
        open_timeout=5,
    ) as ws:
        ws.send(json.dumps({"type": "connection_init"}))
        for _ in range(10):
            raw = ws.recv(timeout=3)
            msg = json.loads(raw)
            print(msg.get("type"), str(msg)[:120])
            if msg.get("type") == "connection_ack":
                ws.send(
                    json.dumps(
                        {
                            "id": "t",
                            "type": "subscribe",
                            "payload": {
                                "query": QUERY,
                                "variables": {"names": ["aircraft.mcdu1.display"]},
                                "operationName": "OnDataRefChanged",
                            },
                        }
                    )
                )
            if msg.get("type") == "next":
                print("OK display data received")
                sys.exit(0)
except Exception as exc:
    print("FAIL", exc)
    sys.exit(1)
print("FAIL no data")
sys.exit(1)
