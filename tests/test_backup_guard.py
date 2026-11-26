"""A backup stops before the Mac's disk fills up, and removes an unusable first backup."""
import asyncio
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-guard"


@pytest.fixture()
def backups(monkeypatch):
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import backups, paths, settings

    importlib.reload(paths)
    paths.ensure_dirs()
    importlib.reload(settings)
    importlib.reload(backups)
    return backups


class FakeService:
    """Stands in for the iPhone's backup service: writes files slowly into <root>/<udid>."""

    def __init__(self, ld):
        self.ld = ld

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get_will_encrypt(self):
        return False

    async def backup(self, full, backup_directory, progress_callback):
        d = Path(backup_directory) / "UDID-1"
        d.mkdir(parents=True, exist_ok=True)
        for i in range(10):
            (d / f"file{i}").write_bytes(b"x" * 10)
            progress_callback(i * 10)
            await asyncio.sleep(0.3)
        (d / "Manifest.db").write_bytes(b"db")


class Devices:
    async def paired_lockdown(self, udid):
        return object()


class J:
    def update(self, progress=None, detail=None):
        self.detail = detail


def _patch(monkeypatch, backups, free_values):
    import pymobiledevice3.services.mobilebackup2 as mb

    monkeypatch.setattr(mb, "Mobilebackup2Service", FakeService)
    it = iter(free_values)
    monkeypatch.setattr(backups, "_free_gb", lambda root: next(it, free_values[-1]))


def test_backup_finishes_when_there_is_room(backups, monkeypatch):
    _patch(monkeypatch, backups, [100.0])
    r = asyncio.run(backups.run_backup(J(), Devices(), "UDID-1", backups.paths.BACKUPS))
    assert (Path(r["folder"]) / "Manifest.db").exists()


def test_backup_stops_before_the_disk_fills(backups, monkeypatch):
    _patch(monkeypatch, backups, [40.0, 30.0, 20.0, 14.0])  # drops below the 15 GB kept free for macOS
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError, match="ran out of space"):
        asyncio.run(backups.run_backup(J(), Devices(), "UDID-1", backups.paths.BACKUPS))
    assert not (backups.paths.BACKUPS / "UDID-1").exists()  # the unfinished first backup gave its space back


def test_earlier_backup_is_kept_when_stopped(backups, monkeypatch):
    earlier = backups.paths.BACKUPS / "UDID-1"
    earlier.mkdir(parents=True)
    (earlier / "Manifest.db").write_bytes(b"old")
    _patch(monkeypatch, backups, [40.0, 10.0])
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError, match="earlier backup is still there"):
        asyncio.run(backups.run_backup(J(), Devices(), "UDID-1", backups.paths.BACKUPS))
    assert (earlier / "Manifest.db").exists()


def test_space_check_keeps_room_for_macos(backups, monkeypatch):
    from phoneharbor import system

    monkeypatch.setattr(backups, "describe_location", lambda root: {"name": system.COMPUTER, "external": False, "connected": True, "free_gb": 127.0, "warning": None})
    assert backups.space_check(backups.paths.BACKUPS, "UDID-X", 105.0)["ok"]  # 106 needed + 15 kept free ≤ 127
    tight = backups.space_check(backups.paths.BACKUPS, "UDID-X", 115.0)
    os_name = "Windows" if system.IS_WINDOWS else "macOS"
    assert not tight["ok"] and f"must stay free for {os_name}" in tight["message"]
