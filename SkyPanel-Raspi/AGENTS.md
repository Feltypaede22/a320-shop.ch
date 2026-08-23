# AGENTS.md — SkyPanel Raspi Auto-Einrichtung

Du bist in Cursor mit einem **Raspberry Pi** verbunden (SSH/Remote).  
Ziel: SkyPanel Werkstatt-Station automatisch einrichten.

## Kontext

- Shop: https://a320-shop.ch  
- Admin-Passwort Standard: `skypanel`  
- Dieser Ordner `SkyPanel-Raspi` enthält Bridge + Station-UI + install.sh  
- Canon-Druck bleibt am Windows-PC; auf dem Pi nur P1S/P1P/K40 + Lager-UI  

## Wenn der User sagt: Richte den Raspi ein / installiere SkyPanel

Führe **der Reihe nach** aus (nicht überspringen):

1. Prüfe, dass wir auf Linux/ARM sind: `uname -a`
2. Finde diesen Ordner (oder kopiere ihn nach `~/SkyPanel-Raspi` falls er fehlt)
3. Falls `secrets/bambu_bridge.json` fehlt: sag dem User, am PC `scripts/Copy-SecretsFromPC.ps1` zu starten und den Ordner erneut zu syncen — **ohne P1S-Config keine Bridge**
4. `chmod +x install.sh scripts/kiosk.sh`
5. `./install.sh` (braucht sudo/apt — User ggf. um Passwort bitten)
6. `systemctl status skypanel-bridge --no-pager` und `skypanel-station`
7. Zeige die Station-URL: `hostname -I` → `http://IP:8080/`
8. Erinnere: **Windows SkyPanel-P1S.exe stoppen** (nur eine Bridge)

## Station-Funktionen prüfen

- `curl -s http://127.0.0.1:8080/api/status` → Druckerstatus  
- `curl -s http://127.0.0.1:8080/api/parts` → Lagerliste  

## Nicht tun

- Keine zweite Bridge parallel zum Windows-Hub starten lassen ohne Warnung  
- `shop.db` nicht vom VPS überschreiben  
- Secrets nicht in Git committen  
- Canon-Bridge auf dem Pi nicht erzwingen  

## Optional Kiosk (Monitor am Pi)

```bash
sudo systemctl enable --now skypanel-kiosk
```
(Braucht Desktop/Wayland/X11 mit DISPLAY=:0)

## PC weiterhin nutzen

Admin, Shop, Bambu Studio, Canon: alles weiter am PC.  
Nur die **Drucker-Bridge** sollte dann auf dem Pi laufen, nicht doppelt.
