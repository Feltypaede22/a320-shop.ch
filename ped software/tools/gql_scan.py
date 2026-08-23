"""
Scannt Fenix EFB GraphQL API: findet welche dataRefs echte Werte liefern.
dataRefs-Subscription liefert Updates einzeln (one per next-message).
"""
import asyncio, json, sys
sys.path.insert(0, r'C:\Users\skytycoon\Neuer Ordner')

GQL_URL = "ws://localhost:8083/graphql"

SUBSCRIPTION_QUERY = """
subscription OnDataRefChanged($names: [String!]!) {
  dataRefs(names: $names) {
    name
    value
  }
}
""".strip()

async def scan_batch(ws, names: list[str], timeout: float = 4.0) -> dict[str, object]:
    """Sendet Subscription und sammelt ALLE Updates bis Timeout."""
    msg_id = "scan_" + str(id(names))
    sub = {
        "id": msg_id,
        "type": "subscribe",
        "payload": {
            "query": SUBSCRIPTION_QUERY,
            "variables": {"names": names}
        }
    }
    await ws.send(json.dumps(sub))
    results = {}
    deadline = asyncio.get_event_loop().time() + timeout
    try:
        while asyncio.get_event_loop().time() < deadline:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                break
            try:
                async with asyncio.timeout(remaining):
                    raw = await ws.recv()
            except asyncio.TimeoutError:
                break
            msg = json.loads(raw)
            if msg.get("id") != msg_id:
                continue
            t = msg.get("type")
            if t == "next":
                data = msg.get("payload", {}).get("data", {}).get("dataRefs")
                if isinstance(data, dict):
                    name = data.get("name")
                    val = data.get("value")
                    if name:
                        results[name] = val
                elif isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict):
                            name = item.get("name")
                            if name:
                                results[name] = item.get("value")
            elif t == "error":
                errs = msg.get("payload", [])
                err = errs[0].get("message", "?") if errs else "?"
                print(f"  GraphQL Fehler: {err[:80]}")
                break
            elif t == "complete":
                break
    finally:
        stop = {"id": msg_id, "type": "complete"}
        try:
            await ws.send(json.dumps(stop))
        except Exception:
            pass
    return results


async def main():
    import websockets

    all_candidates = [
        # MCDU (bekannt funktioniert)
        "aircraft.mcdu1.display",
        "system.indicators.I_CDU1_FAIL",
        # FCU System Indicators
        "system.indicators.I_FCU_AP1",
        "system.indicators.I_FCU_AP2",
        "system.indicators.I_FCU_ATHR",
        "system.indicators.I_FCU_FD1",
        "system.indicators.I_FCU_FD2",
        "system.indicators.I_FCU_LOC",
        "system.indicators.I_FCU_APPR",
        "system.indicators.I_FCU_EXPED",
        "system.indicators.I_FCU_SPD_MANAGED",
        "system.indicators.I_FCU_HDG_MANAGED",
        "system.indicators.I_FCU_ALT_MANAGED",
        "system.indicators.I_FCU_VS_MANAGED",
        "system.indicators.I_FCU_SPD_DASHES",
        "system.indicators.I_FCU_HDG_DASHES",
        "system.indicators.I_FCU_METRIC_ALT",
        # EFIS indicators
        "system.indicators.I_EFIS1_BARO_STD",
        "system.indicators.I_EFIS2_BARO_STD",
        "system.indicators.I_EFIS1_ADF1",
        "system.indicators.I_EFIS2_ADF1",
        "system.indicators.I_EFIS1_VOR1",
        "system.indicators.I_EFIS2_VOR1",
        "system.indicators.I_EFIS1_AIRPORT",
        "system.indicators.I_EFIS2_AIRPORT",
        "system.indicators.I_EFIS1_WPT",
        "system.indicators.I_EFIS2_WPT",
        # FCU display values (aircraft.fcu.*)
        "aircraft.fcu.speed", "aircraft.fcu.spd",
        "aircraft.fcu.heading", "aircraft.fcu.hdg",
        "aircraft.fcu.altitude", "aircraft.fcu.alt",
        "aircraft.fcu.vs", "aircraft.fcu.verticalSpeed",
        "aircraft.fcu.mach", "aircraft.fcu.trk",
        "aircraft.fcu.display",
        "aircraft.fcu.ap1", "aircraft.fcu.ap2", "aircraft.fcu.athr",
        "aircraft.fcu.fd1", "aircraft.fcu.fd2",
        # H_ und N_ prefixes
        "H_FCU_SPD", "H_FCU_HDG", "H_FCU_ALT", "H_FCU_VS",
        "N_FCU_SPD", "N_FCU_HDG", "N_FCU_ALT", "N_FCU_VS",
        "N_FCU_BARO1", "N_FCU_BARO2",
        # FNX2PLD
        "FNX2PLD_FCU_SPD", "FNX2PLD_FCU_HDG", "FNX2PLD_FCU_ALT", "FNX2PLD_FCU_VS",
        "FNX2PLD_EFIS1_BARO", "FNX2PLD_EFIS2_BARO",
        # EFIS aircraft paths
        "aircraft.efis1.baro", "aircraft.efis2.baro",
        "aircraft.efis1.baroValue", "aircraft.efis2.baroValue",
        "aircraft.efis1.mode", "aircraft.efis2.mode",
        "aircraft.efis1.range", "aircraft.efis2.range",
        # Autopilot
        "aircraft.autopilot.speed", "aircraft.autopilot.heading",
        "aircraft.autopilot.altitude", "aircraft.autopilot.vs",
        # System switches FCU
        "system.switches.S_FCU_SPD_MACH",
        "system.switches.S_FCU_HDG_TRK",
        "system.switches.S_FCU_ALT_INCREMENT",
        "system.switches.S_FCU_EXPED",
        "system.switches.S_FCU_METRIC_ALT",
    ]

    print(f"Verbinde zu {GQL_URL}...")
    print(f"Prüfe {len(all_candidates)} Kandidaten...")
    async with websockets.connect(
        GQL_URL,
        subprotocols=["graphql-transport-ws"],
        additional_headers={"Origin": "http://localhost:8083"},
        open_timeout=5,
    ) as ws:
        await ws.send(json.dumps({"type": "connection_init", "payload": {}}))
        ack = json.loads(await ws.recv())
        print(f"Server ack: {ack.get('type')}\n")

        # Alle auf einmal abonnieren (großes Batch)
        print("Starte Haupt-Subscription...")
        results = await scan_batch(ws, all_candidates, timeout=6.0)
        
        print(f"\nEmpfangene Antworten: {len(results)}")

    print("\n\n=== WERTE NICHT None ===")
    for name, val in sorted(results.items()):
        if val is not None:
            vstr = str(val)[:80]
            print(f"  {name}: {vstr!r}")

    print("\n=== ALLE NAMEN (None = nicht unterstützt) ===")
    none_count = sum(1 for v in results.values() if v is None)
    notnone_count = len(results) - none_count
    print(f"  Gesamt: {len(results)}, Nicht-None: {notnone_count}, None: {none_count}")
    for name in sorted(results.keys()):
        val = results[name]
        if val is None:
            print(f"  NULL  {name}")
        else:
            print(f"  OK    {name}: {str(val)[:60]!r}")

asyncio.run(main())
print("SCAN ABGESCHLOSSEN")
