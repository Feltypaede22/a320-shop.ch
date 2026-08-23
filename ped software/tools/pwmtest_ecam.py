import serial, serial.tools.list_ports, time, sys, subprocess

TARGET_VID = {0x1B4F, 0x2341}
print("Warte auf ECAM USB...", flush=True)
print("Steck das ECAM-Kabel JETZT ein!", flush=True)

boot_port = None
# Warte bis zu 60 Sekunden
for _ in range(120):
    for p in serial.tools.list_ports.comports():
        if p.vid in TARGET_VID:
            boot_port = p.device
            print(f"Gefunden: {boot_port} VID={hex(p.vid)} PID={hex(p.pid)}", flush=True)
            break
    if boot_port:
        break
    time.sleep(0.5)

if not boot_port:
    print("TIMEOUT!", flush=True)
    sys.exit(1)

time.sleep(1.5)  # Firmware Zeit zum Booten

print(f"Oeffne {boot_port}...", flush=True)
for retry in range(5):
    try:
        s = serial.Serial()
        s.port = boot_port
        s.baudrate = 115200
        s.timeout = 0.5
        s.dtr = False
        s.open()
        print("OFFEN!", flush=True)
        break
    except Exception as e:
        print(f"Versuch {retry+1}: {e}", flush=True)
        time.sleep(1)
else:
    print("FEHLER: Port nicht oeffenbar", flush=True)
    sys.exit(1)

print("Sende Befehle...", flush=True)
s.write(b"BL:255;AN:255;LED1:11111111;LED2:00111111;LED3:11111111;LED4:00001111;\r\n")
s.flush()
time.sleep(0.3)
s.write(b"PWMTEST;\r\n")
s.flush()
print(">>> PWMTEST LAEUFT 12 SEKUNDEN - Schau aufs Panel! <<<", flush=True)

deadline = time.monotonic() + 14
while time.monotonic() < deadline:
    line = s.readline()
    if line:
        print(line.decode("utf-8", errors="ignore").strip(), flush=True)

s.close()
print("Test fertig.", flush=True)
