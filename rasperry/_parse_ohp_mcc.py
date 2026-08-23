import re
from pathlib import Path

paths = [
    Path(r"E:\MSFS allgemein\Dateien msfs\mobi fenix\ovdh ligths fenix.mcc"),
    Path(
        r"E:\MSFS allgemein\Dateien msfs\neues backup\airbus-a32x\overhead\lights"
        r"\Overhead Lights Fenix.mcc"
    ),
    Path(
        r"E:\MSFS allgemein\Dateien msfs\neues backup\airbus-a32x\overhead\lights"
        r"\Overhead Lights.mfmc"
    ),
]
keys = (
    "seat",
    "smok",
    "emer",
    "man",
    "mode",
    "ditch",
    "compass",
    "dome",
    "ann",
    "apu",
    "press",
)

for p in paths:
    if not p.exists():
        print("MISSING", p)
        continue
    print("===", p, "===")
    text = p.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"<config guid=", text)
    rows = []
    for b in blocks:
        desc_m = re.search(r"<description>([^<]+)</description>", b)
        ext_m = re.search(r'inputShiftRegister ExtPin="(\d+)"', b)
        pin_m = re.search(r'pin="(\d+)"', b)
        btn_m = re.search(r'name="([^"]+)" type="Button"', b)
        d = desc_m.group(1) if desc_m else ""
        n = btn_m.group(1) if btn_m else ""
        blob = (d + " " + n).lower()
        if not any(k in blob for k in keys):
            continue
        rows.append(
            (
                ext_m.group(1) if ext_m else "-",
                pin_m.group(1) if pin_m else "-",
                d[:50],
                n[:40],
            )
        )
    for e, g, d, n in sorted(rows, key=lambda r: (r[0] == "-", int(r[0]) if r[0].isdigit() else 999, r[2])):
        print(f"  ExtPin={e:>3} GPIO={g:>3}  {d:50} | {n}")
