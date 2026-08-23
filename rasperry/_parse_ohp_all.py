import re
from pathlib import Path

paths = [
    Path(r"E:\MSFS allgemein\Dateien msfs\mobi fenix\ovdh ligths fenix.mcc"),
    Path(
        r"E:\MSFS allgemein\Dateien msfs\neues backup\airbus-a32x\overhead\lights"
        r"\Overhead Lights.mfmc"
    ),
    Path(
        r"E:\MSFS allgemein\Dateien msfs\neues backup\airbus-a32x\overhead\lights"
        r"\Overhead Lights Fenix.mcc"
    ),
]
keys = (
    "probe",
    "window",
    "heat",
    "start",
    "apu",
    "man",
    "encod",
    "encoder",
    "ldg",
    "elev",
    "mode",
    "emer",
    "press",
)

for p in paths:
    if not p.exists():
        print("MISSING", p)
        continue
    print("===", p.name, "===")
    text = p.read_text(encoding="utf-8", errors="replace")
    # mfmc modules
    for m in re.finditer(
        r'<(?:button|encoder|analog|inputShiftRegister|output)[^>]*(?:pin|pinLeft|pinRight|pinA|pinB|ExtPin)="(\d+)"[^>]*>|'
        r'name="([^"]+)"[^>]*type="(Button|Encoder|Analog)"|'
        r'<description>([^<]+)</description>',
        text,
        re.I,
    ):
        pass
    blocks = re.split(r"<config guid=|<module ", text)
    rows = []
    for b in blocks[:5000]:
        desc_m = re.search(r"<description>([^<]+)</description>", b)
        name_m = re.search(r'name="([^"]+)"\s+type="([^"]+)"', b)
        ext_m = re.search(r'ExtPin="(\d+)"', b)
        pin_m = re.search(r'\bpin="(\d+)"', b)
        pa = re.search(r'pinLeft="(\d+)"|pinA="(\d+)"', b)
        pb = re.search(r'pinRight="(\d+)"|pinB="(\d+)"', b)
        d = (desc_m.group(1) if desc_m else "") + " " + (name_m.group(1) if name_m else "")
        if not any(k in d.lower() for k in keys) and not (pa or pb):
            if name_m and name_m.group(2).lower() == "encoder":
                pass
            else:
                continue
        typ = name_m.group(2) if name_m else "?"
        rows.append(
            {
                "desc": (desc_m.group(1) if desc_m else "")[:40],
                "name": (name_m.group(1) if name_m else "")[:30],
                "typ": typ,
                "ext": ext_m.group(1) if ext_m else "-",
                "pin": pin_m.group(1) if pin_m else "-",
                "a": (pa.group(1) or pa.group(2)) if pa else "-",
                "b": (pb.group(1) or pb.group(2)) if pb else "-",
            }
        )
    for r in rows:
        print(
            f"  {r['typ']:8} Ext={r['ext']:>3} pin={r['pin']:>3} A={r['a']:>3} B={r['b']:>3}  "
            f"{r['desc']:40} | {r['name']}"
        )
