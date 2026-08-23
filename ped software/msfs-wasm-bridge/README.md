# Fenix Panel Bridge (MSFS WASM)

WASM-Modul für MSFS 2024 — ersetzt langsames externes SimConnect-Polling.

## Architektur

```
Hardware (USB Serial)  <->  Panel Hub (Python)
                                    |
                            wasm_interface / MobiFlight-WASM
                                    |
                         Fenix LVars / H-Events / SimVars
```

Die Panel-Firmware bleibt auf USB Serial. Fenix läuft über LVars (WASM).

## Voraussetzungen

- MSFS 2024 SDK (`C:\MSFS 2024 SDK`)
- Visual Studio 2022 mit **MSFS 2024 Platform Toolset**
- CMake (für Bridge Host)

## Build & Install

```powershell
.\scripts\install-msfs-wasm.ps1
```

Nur bauen:

```powershell
.\scripts\build-msfs-wasm.ps1
```

## Nach der Installation

1. MSFS starten (MobiFlight WASM / Event-Module geladen)
2. `python panel_hub_main.py` starten
3. Statuszeile: MSFS VERBUNDEN + Panels AKTIV

Backend ist WASM/LVars (kein SimConnect-Polling in der Panel Hub Main).
