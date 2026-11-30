"""Backup location: this Mac or an external drive, space check, unplugged drives."""
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-loc"


@pytest.fixture()
def mods():
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import backups, demo, paths, settings

    importlib.reload(paths)
    paths.ensure_dirs()
    importlib.reload(settings)
    importlib.reload(backups)
    importlib.reload(demo)
    return paths, settings, backups, demo


def test_default_is_this_mac(mods):
    paths, settings, backups, _ = mods
    assert settings.backup_root() == paths.BACKUPS
    from phoneharbor import system

    d = backups.describe_location(paths.BACKUPS)
    assert d["name"] == system.COMPUTER and d["connected"] and d["free_gb"] > 0


def test_chosen_folder_is_remembered_and_listed(mods):
    paths, settings, backups, demo = mods
    other = HOME / "ExternalStandIn" / backups.FOLDER_ON_DRIVE
    backups.check_location(other)
    settings.set_backup_root(other)
    assert settings.backup_root() == other
    demo.make_sample_backup(other)
    import asyncio

    listed = asyncio.run(backups.list_backups())
    assert [b["path"] for b in listed["backups"]] == [str(other / demo.DEMO_UDID)]
    assert backups.known_backup_folder(str(other / demo.DEMO_UDID))  # can be opened for Messages/data
    assert backups.last_backup_date(demo.DEMO_UDID)
    settings.set_backup_root(None)  # back to this Mac: the drive's backups stay listed
    assert settings.backup_root() == paths.BACKUPS and other in settings.known_backup_roots()


def test_space_check(mods):
    paths, settings, backups, demo = mods
    free = backups.describe_location(paths.BACKUPS)["free_gb"]
    small = backups.space_check(paths.BACKUPS, "UDID-X", used_gb=1.0)
    assert small["ok"] and small["needed_gb"] == 2.0 and not small["incremental"]
    huge = backups.space_check(paths.BACKUPS, "UDID-X", used_gb=free + 50)
    assert not huge["ok"] and "external SSD" in huge["message"]
    demo.make_sample_backup(paths.BACKUPS, "UDID-X")
    again = backups.space_check(paths.BACKUPS, "UDID-X", used_gb=free + 50)
    assert again["incremental"] and again["ok"]  # later backups only add changes


def test_unplugged_drive(mods):
    paths, settings, backups, _ = mods
    if os.name == "nt":  # a drive letter nothing is plugged into
        letter = next(c for c in "ZYXWVUTSRQPONMLKJIHGFED" if not Path(f"{c}:\\").exists())
        gone = Path(f"{letter}:\\") / backups.FOLDER_ON_DRIVE
    else:
        gone = Path("/Volumes/PhoneExportTestDriveThatIsNotThere") / backups.FOLDER_ON_DRIVE
    d = backups.describe_location(gone)
    assert not d["connected"] and "not connected" in d["warning"]
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError):
        backups.check_location(gone)


def test_delete_closes_open_views_first(mods):
    """Windows cannot move a folder whose files are open, so views of a backup close before it is deleted."""
    paths, _, backups, demo = mods
    from phoneharbor.backupdata import DataSession
    from phoneharbor.messages import Sessions

    folder = demo.make_sample_backup(paths.BACKUPS)
    other = demo.make_sample_backup(paths.BACKUPS / "elsewhere")
    sessions = Sessions()
    s, keep = DataSession(folder), DataSession(other)
    sessions.add(s)
    sessions.add(keep)
    assert sessions.close_for(folder) == [s.id]
    assert sessions.get(keep.id) is keep  # a different backup stays open
    folder.rename(folder.with_name("moved"))  # nothing holds its files any more (fails on Windows if something does)
    sessions.close_all()


def test_fat32_is_refused(mods):
    _, _, backups, _ = mods
    assert "4 GB" in backups._fs_warning("MS-DOS (FAT32)")
    assert backups._fs_warning("ExFAT") is None and backups._fs_warning("APFS") is None
