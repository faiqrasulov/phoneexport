"""Photos in Recently Deleted are found through the Photos library database, including its journal."""
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-photos"


def test_trashed_photos_found_including_journal(tmp_path=None):
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import device, paths

    importlib.reload(paths)
    paths.ensure_dirs()
    importlib.reload(device)
    lib = HOME / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    for f in lib.iterdir():
        f.unlink()
    con = sqlite3.connect(lib / "Photos.sqlite")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE ZASSET (Z_PK INTEGER PRIMARY KEY, ZDIRECTORY TEXT, ZFILENAME TEXT, ZTRASHEDSTATE INTEGER, ZHIDDEN INTEGER)")
    con.executemany("INSERT INTO ZASSET (ZDIRECTORY, ZFILENAME, ZTRASHEDSTATE, ZHIDDEN) VALUES (?,?,?,0)",
                    [("DCIM/100APPLE", "IMG_0001.HEIC", 0), ("DCIM/100APPLE", "IMG_0002.HEIC", 1), ("DCIM/101APPLE", "IMG_0100.JPG", 0)])
    con.commit()
    con.execute("UPDATE ZASSET SET ZTRASHEDSTATE = 1 WHERE ZFILENAME = 'IMG_0100.JPG'")  # deleted a moment ago: only in the -wal
    con.commit()
    # copy the files as they are on the phone (main file + journal), without letting SQLite fold the journal in
    for name in ("Photos.sqlite", "Photos.sqlite-wal"):
        (HOME / "copy").mkdir(exist_ok=True)
        (HOME / "copy" / name).write_bytes((lib / name).read_bytes())
    con.close()
    trashed = device.trashed_from_library(HOME / "copy")
    assert trashed == {"100APPLE/IMG_0002.HEIC", "101APPLE/IMG_0100.JPG"}
    assert (HOME / "copy" / "Photos.sqlite-wal").exists()  # the cached copy itself is left untouched


def test_delete_only_known_backup_folders():
    from phoneharbor import backups

    import pytest

    with pytest.raises(ValueError):
        backups.move_to_trash(Path.home() / "Documents")  # never anything outside PhoneHarbor's/Finder's backup folders
