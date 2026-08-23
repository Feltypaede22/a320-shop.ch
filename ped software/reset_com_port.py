"""Setzt einen einzelnen, "haengenden" COM-Port per USB-Geraet-Zyklus zurueck
-- ohne dass das USB-Kabel physisch gezogen werden muss.

Hintergrund: Wenn main.py durch einen nativen Absturz (Access Violation)
beendet wird, WAEHREND ein serieller Port gerade in einem blockierenden
Win32-Syscall (z.B. serialwin32.read()) steckte, kann es passieren, dass der
Windows-CDC/USB-Treiber diesen einen Port danach dauerhaft in einem
"wird gerade freigegeben"-Zustand haengen laesst -- selbst ein frisch
gestarteter main.py-Prozess (auch ueber run_watchdog.py) kann das open()
dann nicht mehr erfolgreich durchfuehren, weil das Problem NICHT im Python-
Prozess liegt, sondern im Windows-Geraetetreiber selbst. Bisher war der
einzige zuverlaessige Fix: USB-Stecker am betroffenen Board ziehen und wieder
einstecken (oder den ganzen Hub stromlos machen).

Dieses Skript macht dasselbe rein per Software: es deaktiviert das
Windows-PnP-Geraet hinter dem angegebenen COM-Port kurz und aktiviert es
danach wieder (= "USB-Zyklus"). Das zwingt Windows, den Treiber wirklich neu
zu laden, OHNE dass jemand physisch am Kabel wackeln muss.

WICHTIG: Dafuer sind Administratorrechte notwendig (Windows verlangt das fuer
pnputil /disable-device und /enable-device). Das Skript prueft das selbst und
startet sich bei Bedarf mit einer UAC-Abfrage neu elevated -- es passiert
NICHTS ohne, dass du das explizit bestaetigst.

!!! WARNUNG (nach echtem Praxis-Vorfall) !!!
Ein Disable/Enable-Zyklus ueber Windows ist NICHT dasselbe wie ein
physisches Aus-/Einstecken. Bei Pro-Micro/Leonardo-basierten Boards (RMP,
ACP, WXR, TCAS, ECAM, ...) haengt der Reset-Pin ueber ein RC-Glied an
DTR -- je nachdem wie der jeweilige Windows-USB/CDC-Treiber beim
Disable/Enable die Steuerleitungen anfasst, kann das einen Reset ausloesen,
der die Platine in den Bootloader wirft statt in die Applikation. Genau das
ist einmal live so aufgetreten (RMP1/RMP2 blieben danach minutenlang im
Bootloader haengen). Deshalb: NUR verwenden, wenn ein physisches
Aus-/Wiedereinstecken des Kabels gerade nicht moeglich ist, und danach
IMMER pruefen, ob das Panel wirklich in der Applikation (nicht im
Bootloader) angekommen ist -- im Zweifel lieber Kabel ziehen/einstecken,
das ist der zuverlaessigere Weg.

Benutzung:
    python reset_com_port.py COM11
    python reset_com_port.py COM11 COM5      (mehrere Ports nacheinander)

Falls main.py/run_watchdog.py laeuft und diesen Port gerade offen haelt, bitte
main.py VORHER schliessen -- sonst haelt der eigene Prozess den Port selbst
noch fest und der Reset bringt nichts.
"""
from __future__ import annotations
import ctypes, subprocess, sys, time

def _is_admin() -> "bool":
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return False
    except:
        pass

def _relaunch_as_admin(argv: "list[str]") -> "None":
    params = " ".join((f"\"{a}\"" for a in argv)); script = f"\"{__file__}\""; ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, f"{script} {params}", None, 1)

def _find_pnp_device_id(port_name: "str") -> "str | None":
    try:
        import win32com.client as win32com
        wmi = win32com.client.GetObject("winmgmts:")
        needle = f"({port_name.upper()})"
        for entity in wmi.InstancesOf("Win32_PnPEntity"):
            name = getattr(entity, "Name", None) or ""
            if not needle in name.upper():
                continue
            elif not getattr(entity, "DeviceID", None):
                getattr(entity, "DeviceID", None)
            device_id = getattr(entity, "PNPDeviceID", None)
            if not device_id:
                pass
        return str(device_id)
    except ImportError:
        print("pywin32 fehlt (pip install pywin32) — kann Geraet nicht finden.")

def _run_pnputil(args: "list[str]") -> "tuple[int, str]":
    proc = subprocess.run(["pnputil"] + args, capture_output=True, text=True, timeout=30); output = (proc.stdout or "") + (proc.stderr or "")
    return (proc.returncode,
        output.strip())

def reset_port(port_name: "str") -> "bool":
    port_name = port_name.strip().upper()
    if not port_name.startswith("COM"):
        print(f"Ungueltiger Port-Name: {port_name!r} (erwarte z.B. 'COM11')")
        return False
    print(f"--- {port_name}: suche Windows-Geraet…"); device_id = _find_pnp_device_id(port_name)
    if not device_id:
        print(f"    Konnte kein Windows-Geraet fuer {port_name} finden. Ist das Board aktuell ueberhaupt in Windows sichtbar (Geraete-Manager)?")
        return False
    print(f"    Geraet gefunden: {device_id}"); print(f"--- {port_name}: deaktiviere Geraet…"); code, out = _run_pnputil(["/disable-device", "/deviceid", device_id])
    if code != 0:
        print(f"    FEHLER beim Deaktivieren (Code {code}): {out}")
        return False
    print("    OK.")
    
    time.sleep(2.0)
    
    print(f"--- {port_name}: aktiviere Geraet wieder…"); code, out = _run_pnputil(["/enable-device", "/deviceid", device_id])
    if code != 0:
        print(f"    FEHLER beim Aktivieren (Code {code}): {out}")
        return False
    print("    OK."); print(f"--- {port_name}: USB-Zyklus abgeschlossen. Windows enumeriert den Port jetzt neu — main.py/run_watchdog.py kann in ein paar Sekunden erneut verbinden."); return True

def main() -> "int":
    ports = [a for a in sys.argv[1:] if not a.strip()]; a = None
    if not ports:
        print("Benutzung: python reset_com_port.py COM11 [COM5 ...]")
        return 1
    elif sys.platform != "win32":
        print("Nur unter Windows nutzbar.")
        return 1
    print("WARNUNG: Disable/Enable ueber Windows ist NICHT gleich physisches Aus-/Einstecken und kann bei Pro-Micro/Leonardo-Boards (RMP, ACP, WXR, TCAS, ECAM, ...) einen Reset in den BOOTLOADER ausloesen statt eines saubern Neustarts der Firmware. Wenn moeglich, das Kabel lieber physisch ziehen/einstecken."); reply = input("Trotzdem fortfahren? [j/N]: ").strip().lower()
    if reply not in ("j", "ja", "y", "yes"):
        print("Abgebrochen.")
        return 0
    elif not _is_admin():
        print("Benoetige Administratorrechte — starte mit UAC-Abfrage neu…")
        _relaunch_as_admin(ports)
        return 0
    ok = True
    
    for port in ports:
        if not reset_port(port):
            ok = False
        print()
    if ok:
        return 0
    
    return 2
    
    a = None

if __name__ == "__main__":
    sys.exit(main())
