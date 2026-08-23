"""Build assets/tcas/Fond.png — wie maxime-a RMP/Fond.png: 873×544 OEM-Bitmap."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw

OUT = ROOT / "assets" / "tcas" / "Fond.png"
OC_REF = ROOT / "assets" / "tcas" / "_oc_atc.png"
RMP_REF = ROOT / "assets" / "rmp" / "Fond.png"

PANEL_W = 873
PANEL_H = 544

# Panel-Front ohne Mounting-Wings (Fenix-Pedestal)
OC_CROP = (58, 8, 508, 535)
OC_CROP_W = OC_CROP[2] - OC_CROP[0]
OC_CROP_H = OC_CROP[3] - OC_CROP[1]

# Squawk-Fenster — muss zu tcas_panel_canvas._SQUAWK_DISP passen
_SQUAWK_DISP = (524, 124, 95, 35)


def _paste_screws(img: Image.Image, rmp: Image.Image) -> None:
    for x, y in ((0, 0), (833, 0), (0, 504), (833, 504)):
        screw = rmp.crop((x, y, x + 40, y + 40))
        img.paste(screw, (x, y), screw)


def _build_faceplate() -> Image.Image:
    scale = max(PANEL_W / OC_CROP_W, PANEL_H / OC_CROP_H)
    sw = int(round(OC_CROP_W * scale))
    sh = int(round(OC_CROP_H * scale))
    ox = (PANEL_W - sw) // 2
    oy = (PANEL_H - sh) // 2

    oc = Image.open(OC_REF).convert("RGBA")
    face = oc.crop(OC_CROP).resize((sw, sh), Image.LANCZOS)

    out = Image.new("RGBA", (PANEL_W, PANEL_H), (0, 0, 0, 0))
    out.paste(face, (ox, oy))

    draw = ImageDraw.Draw(out)
    sx, sy, sw2, sh2 = _SQUAWK_DISP
    draw.rectangle((sx, sy, sx + sw2, sy + sh2), fill=(0, 0, 0, 255))
    return out


def main() -> None:
    if not OC_REF.exists():
        raise FileNotFoundError(f"Referenz fehlt: {OC_REF}")
    if not RMP_REF.exists():
        raise FileNotFoundError(f"RMP Referenz fehlt: {RMP_REF}")

    img = _build_faceplate()
    _paste_screws(img, Image.open(RMP_REF).convert("RGBA"))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(OUT, quality=96)
    print(f"Wrote {OUT} ({PANEL_W}x{PANEL_H})")


if __name__ == "__main__":
    main()
