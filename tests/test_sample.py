"""Sample backups: keep the data PhoneExport reads, drop the bulk, and never act as a real backup."""
import asyncio
import os
import plistlib
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-sample"


@pytest.fixture()
def mods(monkeypatch):
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import backups, paths, sample, settings

    importlib.reload(paths)
    paths.ensure_dirs()
    importlib.reload(settings)
    importlib.reload(backups)
    importlib.reload(sample)
    return SimpleNamespace(backups=backups, sample=sample, paths=paths)


def f(name):
    return SimpleNamespace(device_name=name, file_name="x")


@pytest.mark.parametrize("style", ["HomeDomain-{}", "/private/var/mobile/{}", "HomeDomain/{}"])
def test_filter_keeps_what_readers_need(mods, style):
    flt = mods.sample.SampleFilter(HOME / "s")
    keep = lambda rel: flt(f(style.format(rel)))  # noqa: E731
    for rel in ("Library/SMS/sms.db", "Library/SMS/sms.db-wal", "Library/AddressBook/AddressBook.sqlitedb",
                "Library/CallHistoryDB/CallHistory.storedata", "Library/Calendar/Calendar.sqlitedb",
                "Library/Safari/History.db", "Library/Preferences/com.apple.springboard.plist",
                "Media/PhotoData/Photos.sqlite", "Library/Voicemail/voicemail.db"):
        assert keep(rel), rel
    assert not keep("Media/DCIM/100APPLE/IMG_0001.MOV")  # videos are skipped
    assert not keep("Library/Caches/com.apple.something/blob.bin")
    photos = [keep(f"Media/DCIM/100APPLE/IMG_{i:04}.HEIC") for i in range(25)]
    assert photos.count(True) == 20  # a handful of photos, not the whole camera roll


def test_whatsapp_and_budget(mods):
    flt = mods.sample.SampleFilter(HOME / "s")
    assert flt(f("AppDomainGroup-group.net.whatsapp.WhatsApp.shared-ChatStorage.sqlite"))
    assert flt(f("AppDomainGroup-group.net.whatsapp.WhatsApp.shared-Message/Media/123/a.jpg"))
    assert flt(f("AppDomain-com.viber-Documents/Viber.sqlite"))  # other apps' databases while there is room
    flt.kept_bytes = mods.sample.BUDGET_BYTES
    assert not flt(f("AppDomain-com.viber-Documents/Other.sqlite"))  # over the budget: extras stop…
    assert not flt(f("HomeDomain-Library/SMS/Attachments/aa/01/IMG_1.jpeg"))
    assert flt(f("HomeDomain-Library/SMS/sms.db"))  # …but the essentials are always kept


class FakeService:
    """Plays the iPhone: offers files by device name, stores only what the filter keeps."""

    NAMES = ["HomeDomain-Library/SMS/sms.db", "CameraRollDomain-Media/DCIM/100APPLE/IMG_0001.MOV",
             "CameraRollDomain-Media/DCIM/100APPLE/IMG_0002.HEIC", "AppDomain-com.x-Library/Caches/big.bin"]
    delay = 0.05

    def __init__(self, ld):
        self.sample = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get_will_encrypt(self):
        return True

    async def backup(self, full, backup_directory, progress_callback, filter_callback):
        assert full  # a sample is always made from scratch
        d = Path(backup_directory) / "UDID-S"
        d.mkdir(parents=True, exist_ok=True)
        for n, name in enumerate(self.NAMES):
            if filter_callback(SimpleNamespace(device_name=name, file_name=f"UDID-S/{n:02}/{n}")):
                (d / f"{n:02}").mkdir(exist_ok=True)
                (d / f"{n:02}" / str(n)).write_bytes(b"x" * 100)
                self.sample.received(f"UDID-S/{n:02}/{n}", name)
            progress_callback(25 * (n + 1))
            await asyncio.sleep(self.delay)
        with open(d / "Info.plist", "wb") as fh:
            plistlib.dump({"Device Name": "Test", "Product Type": "iPhone12,5", "Unique Identifier": "UDID-S"}, fh)
        (d / "Manifest.db").write_bytes(b"db")
        with open(d / "Manifest.plist", "wb") as fh:
            plistlib.dump({"IsEncrypted": True}, fh)


class Devices:
    async def paired_lockdown(self, udid):
        return object()


class J:
    def update(self, progress=None, detail=None):
        pass


def test_sample_run_is_marked_and_never_a_real_backup(mods, monkeypatch):
    monkeypatch.setattr(mods.sample, "_service_class", lambda: FakeService)
    monkeypatch.setattr(mods.backups, "_free_gb", lambda root: 100.0)
    r = asyncio.run(mods.sample.run_sample_backup(J(), Devices(), "UDID-S"))
    assert r["sample"] and r["kept_files"] == 2 and r["skipped_files"] == 2 and r["samples"]["Photos"] == 1
    folder = mods.backups.sample_root() / "UDID-S"
    assert (folder / mods.backups.SAMPLE_MARKER).exists()
    listed = asyncio.run(mods.backups.list_backups())["backups"]
    assert [b["sample"] for b in listed] == [True] and listed[0]["place"] == "Sample"
    assert mods.backups.last_backup_date("UDID-S") is None  # the check-up still says "no backup"
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError, match="only for data-only"):
        mods.backups.check_location(mods.backups.sample_root())  # can't be chosen as the backup place
    shutil.copytree(folder, mods.paths.BACKUPS / "UDID-S")  # even if a sample were copied into the backup place…
    with pytest.raises(UserFacingError, match="data-only backup"):  # …a real backup never builds on it
        asyncio.run(mods.backups.run_backup(J(), Devices(), "UDID-S", mods.paths.BACKUPS))


def test_sample_stops_and_cleans_up_when_space_runs_low(mods, monkeypatch):
    monkeypatch.setattr(mods.sample, "_service_class", lambda: FakeService)
    monkeypatch.setattr(FakeService, "delay", 1.0)  # long enough for the 2-second space check
    vals = iter([100.0, 100.0, 5.0])  # start check, then the space disappears mid-way
    monkeypatch.setattr(mods.backups, "_free_gb", lambda root: next(vals, 5.0))
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError, match="ran out of space"):
        asyncio.run(mods.sample.run_sample_backup(J(), Devices(), "UDID-S"))
    assert not (mods.backups.sample_root() / "UDID-S").exists()
