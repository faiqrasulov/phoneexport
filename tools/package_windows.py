"""Build a standalone PhoneExport for Windows that runs without this project folder or Python installed.

    .venv\\Scripts\\python tools\\package_windows.py     # → dist\\PhoneExport\\PhoneExport.exe and dist\\PhoneExport-windows.zip

The program is not signed with a code-signing certificate. On another PC, Windows SmartScreen shows
"Windows protected your PC" the first time: click More info › Run anyway (once). Company PCs that only
allow approved programs (AppLocker) block it entirely; there, run it from the project with Python instead.
To talk to an iPhone the PC also needs Apple's free Apple Devices app (Microsoft Store) or iTunes.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from phoneharbor import __version__  # noqa: E402

DIST = ROOT / "dist"
WORK = ROOT / "build" / "pyinstaller-win"


def build_ico() -> Path:
    """PhoneExport's icon (static/icon.png) as a Windows .ico with the usual sizes."""
    from PIL import Image

    ico = WORK / "PhoneExport.ico"
    ico.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(ROOT / "phoneharbor" / "static" / "icon.png") as im:
        im.convert("RGBA").save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ico


def main() -> None:
    ico = build_ico()
    shutil.rmtree(DIST / "PhoneExport", ignore_errors=True)
    static = f"{ROOT / 'phoneharbor' / 'static'}{os.pathsep}phoneharbor/static"
    args = [
        sys.executable, "-m", "PyInstaller", str(ROOT / "tools" / "app_entry.py"),
        "--name", "PhoneExport", "--windowed", "--noconfirm", "--clean",
        "--icon", str(ico),
        "--distpath", str(DIST), "--workpath", str(WORK), "--specpath", str(WORK),
        "--paths", str(ROOT),
        "--add-data", static,
        "--collect-submodules", "phoneharbor",
        "--collect-submodules", "uvicorn",
        "--collect-all", "webview",
        "--collect-all", "av",
        "--collect-all", "pillow_heif",
        "--collect-data", "pymobiledevice3",
        "--copy-metadata", "pymobiledevice3",
        "--hidden-import", "iphone_backup_decrypt",
        "--hidden-import", "send2trash",
        "--hidden-import", "send2trash.win.modern",
        "--hidden-import", "psutil",
        "--exclude-module", "pytest", "--exclude-module", "IPython", "--exclude-module", "numpy",
    ]
    subprocess.run(args, check=True, cwd=ROOT)
    folder = DIST / "PhoneExport"
    zip_base = DIST / "PhoneExport-windows"
    Path(f"{zip_base}.zip").unlink(missing_ok=True)
    shutil.make_archive(str(zip_base), "zip", DIST, "PhoneExport")
    size_mb = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) / 1e6
    print(f"Built {folder / 'PhoneExport.exe'} ({size_mb:.0f} MB) and {zip_base}.zip (version {__version__}).")


if __name__ == "__main__":
    main()
