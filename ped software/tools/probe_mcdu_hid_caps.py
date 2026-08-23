"""Print Winwing MCDU HID capabilities and test write encodings."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import hid

from app.services.winwing_mcdu_protocol import build_control_packet

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3


def open_win32(path: bytes):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    hid_dll = ctypes.WinDLL("hid", use_last_error=True)

    class HIDP_CAPS(ctypes.Structure):
        _fields_ = [
            ("Usage", ctypes.c_ushort),
            ("UsagePage", ctypes.c_ushort),
            ("InputReportByteLength", ctypes.c_ushort),
            ("OutputReportByteLength", ctypes.c_ushort),
            ("FeatureReportByteLength", ctypes.c_ushort),
            ("Reserved", ctypes.c_ushort * 17),
            ("NumberLinkCollectionNodes", ctypes.c_ushort),
            ("NumberInputButtonCaps", ctypes.c_ushort),
            ("NumberInputValueCaps", ctypes.c_ushort),
            ("NumberInputDataIndices", ctypes.c_ushort),
            ("NumberOutputButtonCaps", ctypes.c_ushort),
            ("NumberOutputValueCaps", ctypes.c_ushort),
            ("NumberOutputDataIndices", ctypes.c_ushort),
            ("NumberFeatureButtonCaps", ctypes.c_ushort),
            ("NumberFeatureValueCaps", ctypes.c_ushort),
            ("NumberFeatureDataIndices", ctypes.c_ushort),
        ]

    HidD_GetPreparsedData = hid_dll.HidD_GetPreparsedData
    HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    HidD_GetPreparsedData.restype = wintypes.BOOL
    HidD_FreePreparsedData = hid_dll.HidD_FreePreparsedData
    HidP_GetCaps = hid_dll.HidP_GetCaps
    HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
    HidP_GetCaps.restype = ctypes.c_uint

    handle = kernel32.CreateFileW(
        path.decode("utf-8"),
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    preparsed = ctypes.c_void_p()
    HidD_GetPreparsedData(handle, ctypes.byref(preparsed))
    caps = HIDP_CAPS()
    HidP_GetCaps(preparsed, ctypes.byref(caps))
    HidD_FreePreparsedData(preparsed)
    kernel32.CloseHandle(handle)
    return caps


def main() -> int:
    path = None
    for entry in hid.enumerate(0x4098, 0):
        if entry.get("product_id") == 0xBB36:
            path = entry["path"]
            break
    if not path:
        print("MCDU not found")
        return 1

    caps = open_win32(path)
    print(f"InputReportByteLength:  {caps.InputReportByteLength}")
    print(f"OutputReportByteLength: {caps.OutputReportByteLength}")
    print(f"FeatureReportByteLength:{caps.FeatureReportByteLength}")
    print(f"UsagePage/Usage: {caps.UsagePage:#06x} / {caps.Usage:#06x}")

    device = hid.device()
    device.open_path(path)

    packet = build_control_packet(0x01, 255)
    variants = {
        "64-exact": packet,
        "65-leading-zero": bytes([0x00]) + packet[:63],
        "64-no-report-id": packet[1:] + bytes([0]),
    }
    for name, payload in variants.items():
        try:
            written = device.write(payload)
            print(f"hidapi write [{name}] len={len(payload)} -> {written}")
        except OSError as exc:
            print(f"hidapi write [{name}] ERROR {exc}")

    device.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
