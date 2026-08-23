# Overhead Light Panel – Firmware-Architektur (Vorlage)

Ziel: **latenzfrei, entkoppelt**, kein `delay()` im Hot-Path.

## Schichten

```
┌─────────────────────────────────────────────┐
│  loop() – kooperativ, nie blockierend       │
│  ├── InputScanner.poll(now_ms)              │
│  ├── EventQueue.drain() → Serial JSON       │
│  └── OutputApplier.apply(desired)           │
└─────────────────────────────────────────────┘
         ▲                      │
    GPIO / Shift-In        USB Serial (PC Hub)
```

| Schicht | Verantwortung | Nicht erlaubt |
|---------|---------------|---------------|
| **InputScanner** | Schalter/Encoder lesen (Debounce zeitbasiert) | `delay()`, lange Loops |
| **EventDispatcher** | Nur bei **Edge** Event in Queue legen | SimConnect / Netzwerk |
| **SerialTX** | JSON Zeilen non-blocking senden | Warten auf ACK |
| **OutputApplier** | LEDs/PWM aus Desired-State | Blocking I2C ohne Timeout |

## Prinzipien

1. **Zeitbasis:** `millis()` + Intervalle (`DEBOUNCE_MS`, `POLL_MS`).
2. **Edge-only:** Nur Zustandswechsel senden (wie `firmware-flood-lt`).
3. **Keine Sim-Logik auf MCU:** Panel kennt nur `device`/`value`; LVars setzt der PC-Hub.
4. **Watchdog-safe:** kurze `loop()`-Iterationen; Caterina-WDT wie bei Flood-LT early disable.
5. **Entkopplung:** Serial RX (LED-Befehle vom Hub) und Input TX teilen sich keinen kritischen Lock.

## Empfohlene Event-JSON (TX → Hub)

```json
{"device":"BEACON","value":1}
{"device":"SEATBELTS","value":0}
{"panel":"OHP_EXT_LT","status":"ready","fw":"0.1.0"}
```

## Empfohlene Command-JSON (RX ← Hub)

```json
{"led":"BEACON","on":1}
{"brightness":180}
```

## Dateistruktur (PlatformIO)

```
firmware-ohp-light/
  include/hardware_config.h
  include/input_scanner.h
  include/event_queue.h
  src/main.cpp
  src/input_scanner.cpp
  src/event_queue.cpp
```

Siehe `src/main.cpp` in diesem Ordner als Skelett.
