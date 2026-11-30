"""Build a standalone PhoneExport.app (and a .dmg) that runs without this project folder or Python installed.

    .venv/bin/python tools/package_mac.py            # → dist/PhoneExport.app and dist/PhoneExport.dmg

The app is built for this Mac's processor (Apple silicon here). It is signed ad hoc, not with an Apple
Developer ID: on another Mac the first launch shows a warning; open it via System Settings › Privacy &
Security › Open Anyway (once).
"""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from build_app import build_icons  # noqa: E402  (draws the icon, makes build/AppIcon.icns)

from phoneharbor import __version__  # noqa: E402

DIST = ROOT / "dist"
WORK = ROOT / "build" / "pyinstaller"


def main() -> None:
    icns = build_icons()
    shutil.rmtree(DIST / "PhoneExport.app", ignore_errors=True)
    args = [
        sys.executable, "-m", "PyInstaller", str(ROOT / "tools" / "app_entry.py"),
        "--name", "PhoneExport", "--windowed", "--noconfirm", "--clean",
        "--icon", str(icns), "--osx-bundle-identifier", "local.phoneharbor.app",
        "--distpath", str(DIST), "--workpath", str(WORK), "--specpath", str(WORK),
        "--paths", str(ROOT),
        "--add-data", f"{ROOT / 'phoneharbor' / 'static'}:phoneharbor/static",
        "--collect-submodules", "phoneharbor",
        "--collect-submodules", "uvicorn",
        "--collect-submodules", "webview",
        "--collect-data", "pymobiledevice3",
        "--copy-metadata", "pymobiledevice3",
        "--hidden-import", "iphone_backup_decrypt",
        "--exclude-module", "pytest", "--exclude-module", "IPython", "--exclude-module", "tkinter",
    ]
    subprocess.run(args, check=True, cwd=ROOT)
    app = DIST / "PhoneExport.app"
    _patch_info_plist(app)
    subprocess.run(["/usr/bin/codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
    dmg = DIST / "PhoneExport.dmg"
    dmg.unlink(missing_ok=True)
    stage = WORK / "dmg"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    subprocess.run(["/bin/cp", "-R", str(app), str(stage / "PhoneExport.app")], check=True)
    (stage / "Applications").symlink_to("/Applications")
    subprocess.run(["/usr/bin/hdiutil", "create", "-volname", "PhoneExport", "-srcfolder", str(stage), "-ov",
                    "-format", "UDZO", str(dmg)], check=True, stdout=subprocess.DEVNULL)
    shutil.rmtree(stage, ignore_errors=True)
    print(f"Built {app} and {dmg} for {platform.machine()} (version {__version__}).")


def _patch_info_plist(app: Path) -> None:
    import plistlib

    info = app / "Contents" / "Info.plist"
    with open(info, "rb") as fh:
        p = plistlib.load(fh)
    p.update({
        "CFBundleName": "PhoneExport", "CFBundleDisplayName": "PhoneExport",
        "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__,
        "LSMinimumSystemVersion": "13.0", "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "PhoneExport",
        "NSDownloadsFolderUsageDescription": "PhoneExport converts and saves photos and videos you choose.",
        "NSDesktopFolderUsageDescription": "PhoneExport converts and saves photos and videos you choose.",
        "NSDocumentsFolderUsageDescription": "PhoneExport saves exports where you choose.",
    })
    with open(info, "wb") as fh:
        plistlib.dump(p, fh)


if __name__ == "__main__":
    main()
