"""Site images from the raw captures and the app icon: WebP screenshots, icons, share image.
  /opt/anaconda3/bin/python3 -I tools/images.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
RAW, SHOTS, ASSETS = ROOT / "build/raw", ROOT / "assets/shots", ROOT / "assets"
ICON = ROOT / "build/iconset/AppIcon.iconset/icon_512x512@2x.png"
SHOTS.mkdir(parents=True, exist_ok=True)

for png in sorted(RAW.glob("*.png")):
    im = Image.open(png).convert("RGB")
    w = 2000 if png.stem == "overview" else 1600
    im = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
    out = SHOTS / f"{png.stem}.webp"
    im.save(out, "WEBP", quality=84, method=6)
    print(f"{out.name:16} {im.width}x{im.height} {out.stat().st_size // 1024} KB")

# A close-up of the check-up cards (readable at page size; the hero already shows the whole Overview).
close = Image.open(RAW / "overview.png").convert("RGB").crop((530, 830, 2530, 1440)).resize((1600, 488), Image.LANCZOS)
close.save(SHOTS / "checkup.webp", "WEBP", quality=86, method=6)
print("checkup.webp", (SHOTS / "checkup.webp").stat().st_size // 1024, "KB")

icon = Image.open(ICON).convert("RGBA")
for name, size in (("favicon-64.png", 64), ("apple-touch-icon.png", 180), ("icon-512.png", 512)):
    icon.resize((size, size), Image.LANCZOS).save(ASSETS / name, optimize=True)


def font(size, weight="Bold"):
    f = ImageFont.truetype("/System/Library/Fonts/SFNS.ttf", size)
    try:
        f.set_variation_by_name(weight)
    except Exception:
        pass
    return f


# Share image 1200x630: brand colour, icon, name, line, and the real Overview screen.
W, H = 1200, 630
og = Image.new("RGB", (W, H), "#0f4d59")
grad = Image.linear_gradient("L").rotate(90).resize((W, H))
og = Image.composite(Image.new("RGB", (W, H), "#1f7a8c"), og, grad)
d = ImageDraw.Draw(og)
og.paste(icon.resize((96, 96), Image.LANCZOS), (64, 70), icon.resize((96, 96), Image.LANCZOS))
d.text((64, 196), "PhoneHarbor", font=font(64), fill="white")
d.text((64, 282), "Everything on your iPhone,", font=font(34, "Semibold"), fill="#e3f1f4")
d.text((64, 324), "safe on your computer.", font=font(34, "Semibold"), fill="#e3f1f4")
for i, line in enumerate(("Backups · Photos · Messages · WhatsApp", "Transfer · Contacts · Mac and Windows")):
    d.text((64, 420 + i * 34), line, font=font(24, "Regular"), fill="#bfe0e6")
d.text((64, 540), "Free during the beta · nothing leaves your computer", font=font(20, "Medium"), fill="#9fd0d9")
shot = Image.open(RAW / "overview.png").convert("RGB").resize((800, 500), Image.LANCZOS)
mask = Image.new("L", shot.size, 0)
ImageDraw.Draw(mask).rounded_rectangle((0, 0, *shot.size), 18, fill=255)
shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
ImageDraw.Draw(shadow).rounded_rectangle((640, 92, 640 + 800, 92 + 500), 18, fill=(0, 0, 0, 110))
og = Image.alpha_composite(og.convert("RGBA"), shadow.filter(ImageFilter.GaussianBlur(18))).convert("RGB")
og.paste(shot, (620, 70), mask)
og.save(ASSETS / "og.png", optimize=True)
print("og.png", (ASSETS / "og.png").stat().st_size // 1024, "KB")
