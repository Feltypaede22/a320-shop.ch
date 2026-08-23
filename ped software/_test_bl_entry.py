# -*- coding: utf-8 -*-
import time
import serial
from serial.tools import list_ports


def snap():
    return {e.device: hex(e.pid) for e in list_ports.comports() if e.vid == 0x1B4F}


print("Ports", snap())
for port in ["COM23", "COM25", "COM26", "COM17", "COM16"]:
    before = snap()
    if port not in before:
        print(port, "fehlt")
        continue
    try:
        s = serial.Serial(port, 1200, timeout=0.2)
        s.dtr = False
        time.sleep(0.15)
        s.close()
    except Exception as e:
        print(port, "fail", e)
        continue
    time.sleep(1.2)
    after = snap()
    gone = port not in after
    print(f"{port}: bootloader={'JA' if gone else 'NEIN'}  after={after}")
    if gone:
        time.sleep(9)
