"""Generate DE/EN flash guides with annotated screenshots (red click markers)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
IMG_DIR = OUT_DIR / "images"
ANNOTATED = OUT_DIR / "annotated"
LOGO = ROOT / "ped software" / "app" / "ui" / "assets" / "logo.png"

FENIX_NOTE_DE = (
    "Wichtig: SkyPanel Hardware und Software sind ausschliesslich fuer "
    "den Fenix A320 Simulator (MSFS). Nicht fuer JeeHell oder andere Airbus-Stacks."
)
FENIX_NOTE_EN = (
    "Important: SkyPanel hardware and software work exclusively with the "
    "Fenix A320 simulator (MSFS). Not for JeeHell or other Airbus stacks."
)


@dataclass(frozen=True)
class Marker:
    x_ratio: float
    y_ratio: float
    radius_ratio: float = 0.035
    label: str = ""


# Marker positions calibrated for 980x720 window screenshots
MARKERS: dict[str, list[Marker]] = {
    "01_updates_de.png": [
        Marker(0.58, 0.16, label="1"),   # Tab Updates
        Marker(0.71, 0.24, label="2"),   # Updates pruefen
        Marker(0.88, 0.24, label="3"),   # Alle Updates laden
        Marker(0.84, 0.49, label="4"),   # Laden (ACP row)
        Marker(0.94, 0.43, label="5"),   # Desktop (RMP row)
    ],
    "02_flash_de.png": [
        Marker(0.42, 0.16, label="1"),   # Tab Flashen
        Marker(0.35, 0.30, label="2"),   # Panel dropdown
        Marker(0.18, 0.42, label="3"),   # Auf Desktop speichern
        Marker(0.88, 0.52, label="4"),   # Ports aktualisieren
        Marker(0.22, 0.58, label="5"),   # Flashen button
    ],
    "03_updates_en.png": [
        Marker(0.58, 0.16, label="1"),
        Marker(0.71, 0.24, label="2"),
        Marker(0.88, 0.24, label="3"),
        Marker(0.84, 0.49, label="4"),
    ],
    "04_flash_en.png": [
        Marker(0.42, 0.16, label="1"),
        Marker(0.35, 0.30, label="2"),
        Marker(0.88, 0.52, label="3"),
        Marker(0.22, 0.58, label="4"),
    ],
    "05_app_overview_en.png": [
        Marker(0.42, 0.16, label="Flash"),
        Marker(0.58, 0.16, label="Updates"),
    ],
}


class GuidePDF(FPDF):
    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, _txt(f"SkyPanel · Fenix A320 · a320-shop.ch · Seite {self.page_no()}"), align="C")


def _txt(value: str) -> str:
    return value.encode("latin-1", "replace").decode("latin-1")


def _heading(pdf: GuidePDF, text: str) -> None:
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_text_color(20, 20, 20)
    pdf.multi_cell(190, 8, _txt(text))
    pdf.ln(2)


def _body(pdf: GuidePDF, text: str) -> None:
    pdf.set_font("Helvetica", "", 11)
    pdf.set_text_color(40, 40, 40)
    pdf.multi_cell(190, 6, _txt(text))
    pdf.ln(2)


def _bullet(pdf: GuidePDF, text: str) -> None:
    pdf.set_font("Helvetica", "", 11)
    pdf.multi_cell(190, 6, _txt(f"  - {text}"))


def _note(pdf: GuidePDF, text: str) -> None:
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(180, 30, 30)
    pdf.multi_cell(190, 6, _txt(text))
    pdf.ln(3)
    pdf.set_text_color(40, 40, 40)


def _annotate(src: Path, name: str) -> Path:
    ANNOTATED.mkdir(parents=True, exist_ok=True)
    out = ANNOTATED / name
    if not src.is_file():
        return out
    img = Image.open(src).convert("RGBA")
    draw = ImageDraw.Draw(img)
    w, h = img.size
    try:
        font = ImageFont.truetype("arial.ttf", max(14, int(w * 0.018)))
    except OSError:
        font = ImageFont.load_default()

    for marker in MARKERS.get(name, MARKERS.get(src.name, [])):
        cx = int(marker.x_ratio * w)
        cy = int(marker.y_ratio * h)
        r = int(marker.radius_ratio * w)
        draw.ellipse(
            (cx - r, cy - r, cx + r, cy + r),
            outline=(255, 40, 40, 255),
            width=max(3, r // 8),
        )
        if marker.label:
            tw = draw.textlength(marker.label, font=font) if hasattr(draw, "textlength") else 10
            draw.text((cx - tw / 2, cy - r // 2), marker.label, fill=(255, 40, 40, 255), font=font)

    img.convert("RGB").save(out, quality=92)
    return out


def _prepare_images() -> dict[str, Path]:
    mapping: dict[str, Path] = {}
    for name in MARKERS:
        src = IMG_DIR / name
        mapping[name] = _annotate(src, name.replace(".png", "_marked.png"))
    # Fallback to existing assets if capture missing
    assets = Path(r"C:\Users\skytycoon\.cursor\projects\c-Users-skytycoon-Desktop-a320-shop-ch\assets")
    fallbacks = {
        "01_updates_de.png": assets / "c__Users_skytycoon_AppData_Roaming_Cursor_User_workspaceStorage_fb5bd555bbee77340f759dc83d465a88_images_Screenshot_2026-08-23_105836-537baf7c-7525-4336-97a1-a5077014d7a3.png",
        "02_flash_de.png": assets / "c__Users_skytycoon_AppData_Roaming_Cursor_User_workspaceStorage_fb5bd555bbee77340f759dc83d465a88_images_Screenshot_2026-08-23_110646-7b17a6a3-59d2-4967-8275-e851ea892fa4.png",
    }
    for key, fb in fallbacks.items():
        if key not in mapping or not mapping[key].is_file():
            if fb.is_file():
                mapping[key] = _annotate(fb, key.replace(".png", "_marked_fb.png"))
    return mapping


def _image(pdf: GuidePDF, path: Path, caption: str = "", width: float = 180) -> None:
    if not path.is_file():
        return
    pdf.ln(2)
    pdf.image(str(path), w=width)
    if caption:
        pdf.set_font("Helvetica", "I", 9)
        pdf.set_text_color(80, 80, 80)
        pdf.multi_cell(190, 5, _txt(caption))
    pdf.ln(3)


def build_de(images: dict[str, Path]) -> Path:
    pdf = GuidePDF()
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.set_margins(15, 15, 15)
    pdf.add_page()
    if LOGO.is_file():
        pdf.image(str(LOGO), w=22)
        pdf.ln(4)
    _heading(pdf, "SkyPanel Firmware Updater — Anleitung (DE)")
    _note(pdf, FENIX_NOTE_DE)
    _body(
        pdf,
        "Rot markierte Kreise = hier klicken. Firmware wird online geladen (Ordner firmware/ "
        "auf GitHub), nicht lokal auf dem PC.",
    )

    _heading(pdf, "1. Online-Updates laden")
    _bullet(pdf, "Tab 'Updates' (Kreis 1)")
    _bullet(pdf, "'Updates pruefen' (Kreis 2)")
    _bullet(pdf, "Pro Panel 'Laden' (Kreis 3) — Spalten: Panel, Datei, Version, Status")
    _bullet(pdf, "'Desktop' kopiert die HEX auf den Desktop (Kreis 4, optional)")
    _image(pdf, images.get("01_updates_de.png", Path()), "Schritt 1–4: Updates-Tab")

    _heading(pdf, "2. App-Update (Firmware Updater selbst)")
    _body(
        pdf,
        "Menue 'Hilfe' -> 'App-Update pruefen'. Bei neuer Version Setup von a320-shop.ch "
        "laden und installieren. Panel-Firmware-Updates sind unabhaengig davon (Tab Updates).",
    )
    _image(
        pdf,
        images.get("05_app_overview_en.png", Path()),
        "Tabs: Updates = Panel-HEX laden | Flashen = Pro Micro bespielen",
        width=170,
    )

    _heading(pdf, "3. Pro Micro flashen")
    _bullet(pdf, "Tab 'Firmware flashen'")
    _bullet(pdf, "Panel waehlen wie in der Online-Liste (Kreis 1)")
    _bullet(pdf, "'Ports aktualisieren', COM-Port waehlen (Kreis 2–3)")
    _bullet(pdf, "'Flashen' (Kreis 4) — danach USB abziehen & einstecken")
    _image(pdf, images.get("02_flash_de.png", Path()), "Schritt: Flashen-Tab")

    _heading(pdf, "4. SkyPanel Main (Fenix)")
    _body(
        pdf,
        "Nach dem Flash erscheint das Modul in SkyPanel Main. Fenix Connect muss laufen — "
        "SkyPanel ist nur fuer Fenix A320 (MSFS) entwickelt.",
    )

    out = OUT_DIR / "SkyPanel_Flash_Guide_DE.pdf"
    pdf.output(str(out))
    return out


def build_en(images: dict[str, Path]) -> Path:
    pdf = GuidePDF()
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.set_margins(15, 15, 15)
    pdf.add_page()
    if LOGO.is_file():
        pdf.image(str(LOGO), w=22)
        pdf.ln(4)
    _heading(pdf, "SkyPanel Firmware Updater — Guide (EN)")
    _note(pdf, FENIX_NOTE_EN)
    _body(
        pdf,
        "Red circles = click here. Firmware is downloaded online (GitHub folder firmware/), "
        "not from local project folders.",
    )

    _heading(pdf, "1. Download online updates")
    _bullet(pdf, "Open 'Updates' tab (circle 1)")
    _bullet(pdf, "Click 'Check for updates' (circle 2)")
    _bullet(pdf, "Click 'Download' per panel (circle 3)")
    _image(pdf, images.get("03_updates_en.png", images.get("01_updates_de.png", Path())), "Updates tab")

    _heading(pdf, "2. App self-update")
    _body(
        pdf,
        "Menu Help -> Check app update. Install new setup from a320-shop.ch when offered. "
        "Panel firmware updates use the Updates tab separately.",
    )

    _heading(pdf, "3. Flash Pro Micro")
    _bullet(pdf, "Open 'Flash firmware' tab")
    _bullet(pdf, "Select panel, refresh COM ports, choose port, Flash")
    _image(pdf, images.get("04_flash_en.png", images.get("02_flash_de.png", Path())), "Flash tab")

    _heading(pdf, "4. SkyPanel Main (Fenix)")
    _body(
        pdf,
        "After flashing, the module appears in SkyPanel Main. Fenix Connect must be running — "
        "SkyPanel is built exclusively for Fenix A320 (MSFS).",
    )

    out = OUT_DIR / "SkyPanel_Flash_Guide_EN.pdf"
    pdf.output(str(out))
    return out


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    images = _prepare_images()
    de = build_de(images)
    en = build_en(images)
    print("Created:", de)
    print("Created:", en)
    preview = IMG_DIR / "01_updates_de.png"
    if preview.is_file():
        print("Preview image:", preview)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
