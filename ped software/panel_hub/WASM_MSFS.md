# Eigener WASM (fenix-panel-bridge)

Panel Hub nutzt **euren** Community-WASM — nicht MobiFlight als Hauptweg.

## Architektur

```
Hardware (USB Serial)  <->  Panel Hub
                               |
                     Bridge-Host TCP :28765
                     (python_bridge_host.py)
                               |
                     SimConnect CommBus
                     FCP_BRIDGE_REQ / RSP / PUSH
                               |
              Community\fenix-panel-bridge\FenixPanelBridge.wasm
                               |
                         Fenix LVars / H-Events
```

## Community (Pflicht)

```
%LOCALAPPDATA%\Packages\Microsoft.Limitless_8wekyb3d8bbwe\LocalCache\Packages\Community\fenix-panel-bridge\
```

Install/Update:

```powershell
.\scripts\install-msfs-wasm.ps1
```

Danach **MSFS neu starten**.

## Fallback

Wenn der eigene WASM nicht erreichbar ist, kann kurzzeitig `mobiflight-event-module` greifen. Ziel bleibt fenix-panel-bridge.
