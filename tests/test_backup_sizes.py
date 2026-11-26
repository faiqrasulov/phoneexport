"""Backup sizes reach the window in bytes, so a small backup isn't shown as "0 GB"."""
import asyncio
import os
import plistlib
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-sizes"


def test_small_backup_has_exact_size():
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import backups, paths, settings

    importlib.reload(paths)
    paths.ensure_dirs()
    importlib.reload(settings)
    importlib.reload(backups)
    folder = paths.BACKUPS / "UDID-SMALL"
    folder.mkdir(parents=True)
    with open(folder / "Info.plist", "wb") as fh:
        plistlib.dump({"Device Name": "Small", "Product Type": "iPhone12,5"}, fh)
    (folder / "data.bin").write_bytes(b"x" * 300_000)
    found = [b for b in asyncio.run(backups.list_backups())["backups"] if b["name"] == "Small"][0]
    assert found["size_bytes"] >= 300_000 and found["size_gb"] == 0.0  # the old field alone would read "0 GB"
