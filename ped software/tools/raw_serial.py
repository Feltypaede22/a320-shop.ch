import time

import serial


def main() -> None:
    port = "COM20"
    print(f"Opening {port}")
    handle = serial.Serial(port, 115200, timeout=0.2, dsrdtr=False, rtscts=False)
    handle.dtr = False
    handle.rts = False
    handle.reset_input_buffer()
    handle.write(b'{"probe":1}\n')
    handle.flush()
    print("Waiting 6s for data...")
    end = time.time() + 6.0
    got = False
    while time.time() < end:
        raw = handle.readline()
        if raw:
            got = True
            print("RAW:", repr(raw))
    if not got:
        print("NO DATA")
    handle.close()


if __name__ == "__main__":
    main()
