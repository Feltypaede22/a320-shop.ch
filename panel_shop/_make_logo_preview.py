from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

assets = Path(r"C:\Users\skytycoon\.cursor\projects\c-Users-skytycoon-Desktop-Test-ordner\assets")
static = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop\static")

src = assets / "skypanel-a320-pedestal-topdown.png"
ped = Image.open(src).convert("RGBA")
W, H = 1200, 1400
canvas = Image.new("RGBA", (W, H), (11, 18, 32, 255))

# Fit pedestal into lower area
max_w, max_h = 1040, 1050
ped_fit = ped.copy()
ped_fit.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
pw, ph = ped_fit.size
x = (W - pw) // 2
y = H - ph - 36
canvas.paste(ped_fit, (x, y), ped_fit)

draw = ImageDraw.Draw(canvas)
fp = Path(r"C:\Windows\Fonts\segoeuib.ttf")
font_big = ImageFont.truetype(str(fp), 88) if fp.exists() else ImageFont.load_default()
font_small = ImageFont.truetype(str(fp), 26) if fp.exists() else font_big

title = "SkyPanel"
bbox = draw.textbbox((0, 0), title, font=font_big)
tw = bbox[2] - bbox[0]
tx = (W - tw) // 2
ty = 40
draw.text((tx, ty), title, fill=(255, 255, 255, 255), font=font_big)
line_y = ty + (bbox[3] - bbox[1]) + 14
draw.rectangle([tx, line_y, tx + tw, line_y + 4], fill=(245, 158, 11, 255))
sub = "A320 Pedestal"
bbox2 = draw.textbbox((0, 0), sub, font=font_small)
sw = bbox2[2] - bbox2[0]
draw.text(((W - sw) // 2, line_y + 14), sub, fill=(148, 163, 184, 255), font=font_small)

out = static / "skypanel-logo-v1-real-a320.png"
canvas.convert("RGB").save(out, "PNG", optimize=True)
ped.convert("RGB").save(static / "skypanel-a320-pedestal-only.png", optimize=True)
print("saved", out)

html = """<!DOCTYPE html>
<html lang="de">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>A320 Pedestal Logo — Top-View</title>
  <style>
    body { margin:0; font-family:Segoe UI,system-ui,sans-serif; background:#0b1220; color:#e2e8f0; }
    header { padding:20px 28px; border-bottom:1px solid #1e293b; }
    h1 { margin:0 0 6px; color:#f59e0b; font-size:1.25rem; }
    p { margin:0; color:#94a3b8; }
    .wrap { max-width:820px; margin:0 auto; padding:28px; }
    .card { background:#111827; border:1px solid #1e293b; border-radius:12px; padding:16px; margin-bottom:20px; }
    img { width:100%; height:auto; border-radius:8px; display:block; background:#000; }
    h2 { margin:0 0 12px; font-size:1rem; }
  </style>
</head>
<body>
  <header>
    <h1>Variante 1 — A320 Pedestal Top-View</h1>
    <p>Wie im echten Cockpit: Thrust levers, Park brake, Flaps, ECAM, RMP/MCDU-Bereich</p>
  </header>
  <div class="wrap">
    <div class="card">
      <h2>Logo mit Wordmark</h2>
      <img src="skypanel-logo-v1-real-a320.png" alt="Logo">
    </div>
    <div class="card">
      <h2>Nur Pedestal</h2>
      <img src="skypanel-a320-pedestal-only.png" alt="Pedestal">
    </div>
  </div>
</body>
</html>
"""
(static / "logo-preview-v1-real.html").write_text(html, encoding="utf-8")
print("html ok")
