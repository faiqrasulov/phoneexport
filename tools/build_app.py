"""Draw the PhoneExport icon and install a double-clickable PhoneExport.app.

    .venv/bin/python tools/build_app.py [--dest /Applications]

The .app is a thin launcher: it runs this project's virtual environment, so edits to the
project take effect the next time the app opens.
"""
from __future__ import annotations

import argparse
import plistlib
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "phoneharbor" / "static"
BUILD = ROOT / "build"


def draw_icon(size: int = 1024) -> Image.Image:
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    # rounded-square background with a vertical teal gradient
    bg = Image.new("RGBA", (s, s))
    top, bottom = (36, 150, 168), (18, 84, 104)
    px = bg.load()
    for y in range(s):
        t = y / (s - 1)
        c = tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
        for x in range(s):
            px[x, y] = c
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((int(s * .06), int(s * .06), int(s * .94), int(s * .94)), radius=int(s * .21), fill=255)
    img.paste(bg, (0, 0), mask)
    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    # the phone, a little left of centre
    w = int(s * .034)
    box = (int(s * .22), int(s * .20), int(s * .52), int(s * .80))
    d.rounded_rectangle(box, radius=int(s * .065), outline=white, width=w)
    d.rounded_rectangle((int(s * .335), int(s * .245), int(s * .405), int(s * .265)), radius=int(s * .01), fill=white)
    # an arrow carrying things out of the phone: a gap in its edge, then a bold arrow to the right
    y = int(s * .50)
    gap = int(s * .075)
    hole = (box[2] - w - 2, y - gap, box[2] + 2, y + gap)
    img.paste(bg.crop(hole), hole[:2])  # the background gradient itself, so the gap shows no seam
    shaft = int(s * .062)
    d.rounded_rectangle((int(s * .37), y - shaft // 2, int(s * .66), y + shaft // 2), radius=shaft // 2, fill=white)
    head = [(int(s * .62), y - int(s * .135)), (int(s * .80), y), (int(s * .62), y + int(s * .135))]
    d.polygon(head, fill=white)
    return img


def build_icons() -> Path:
    BUILD.mkdir(exist_ok=True)
    icon = draw_icon()
    icon.resize((256, 256), Image.LANCZOS).save(STATIC / "icon.png")
    iconset = BUILD / "AppIcon.iconset"
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir()
    for base in (16, 32, 128, 256, 512):
        icon.resize((base, base), Image.LANCZOS).save(iconset / f"icon_{base}x{base}.png")
        icon.resize((base * 2, base * 2), Image.LANCZOS).save(iconset / f"icon_{base}x{base}@2x.png")
    icns = BUILD / "AppIcon.icns"
    subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(icns)], check=True)
    return icns


def build_app(dest_dir: Path, icns: Path) -> Path:
    app = dest_dir / "PhoneExport.app"
    if app.exists():
        marker = app / "Contents" / "Resources" / "phoneharbor-launcher"
        if not marker.exists():
            raise SystemExit(f"{app} exists and was not made by this script; not touching it.")
        shutil.rmtree(app)
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "Resources").mkdir()
    with open(app / "Contents" / "Info.plist", "wb") as fh:
        plistlib.dump({
            "CFBundleName": "PhoneExport",
            "CFBundleDisplayName": "PhoneExport",
            "CFBundleIdentifier": "local.phoneharbor.app",
            "CFBundleVersion": "0.1.0",
            "CFBundleShortVersionString": "0.1.0",
            "CFBundlePackageType": "APPL",
            "CFBundleExecutable": "PhoneExport",
            "CFBundleIconFile": "AppIcon",
            "LSMinimumSystemVersion": "13.0",
            "NSHighResolutionCapable": True,
        }, fh)
    shutil.copy(icns, app / "Contents" / "Resources" / "AppIcon.icns")
    (app / "Contents" / "Resources" / "phoneharbor-launcher").write_text(str(ROOT))
    launcher = app / "Contents" / "MacOS" / "PhoneExport"
    launcher.write_text(
        "#!/bin/zsh\n"
        "# PhoneExport launcher: runs the project's own Python environment.\n"
        f'cd "{ROOT}" || exit 1\n'
        f'exec "{ROOT}/.venv/bin/python" -m phoneharbor "$@"\n'
    )
    launcher.chmod(0o755)
    subprocess.run(["/usr/bin/touch", str(app)], check=False)
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default="/Applications")
    ap.add_argument("--icons-only", action="store_true")
    a = ap.parse_args()
    icns = build_icons()
    print("icon:", STATIC / "icon.png")
    if not a.icons_only:
        print("app:", build_app(Path(a.dest), icns))
