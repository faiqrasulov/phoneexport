"""Fixes from the second review (26 Nov 2026)."""
import asyncio
import hashlib
import os
import plistlib
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-review2"


@pytest.fixture()
def home():
    shutil.rmtree(HOME, ignore_errors=True)
    HOME.mkdir(parents=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import backups, paths, settings

    importlib.reload(paths)
    paths.ensure_dirs()
    importlib.reload(settings)
    importlib.reload(backups)
    return HOME


# 1. restore: an encrypted backup without its password is refused before anything reaches a phone
def test_restore_refuses_encrypted_backup_without_password(home):
    from phoneharbor import backups
    from phoneharbor.errors import UserFacingError

    folder = home / "B"
    folder.mkdir()
    with open(folder / "Manifest.plist", "wb") as fh:
        plistlib.dump({"IsEncrypted": True}, fh)
    with pytest.raises(UserFacingError, match="encrypted"):
        backups.check_backup_password(folder, "")
    with open(folder / "Manifest.plist", "wb") as fh:
        plistlib.dump({"IsEncrypted": False}, fh)
    backups.check_backup_password(folder, "")  # unencrypted: nothing to check


# 2. Windows: dates before 1970 no longer fail the page
def test_old_dates_fall_back_instead_of_failing():
    from phoneharbor import system

    class WindowsLike(datetime):
        def astimezone(self, tz=None):
            if tz is None:
                raise OSError(22, "Invalid argument")  # what Windows does for dates before 1970
            return super().astimezone(tz)

    d = WindowsLike(1604, 6, 1, 12, 0, tzinfo=timezone.utc)
    local = system.to_local(d)
    assert local.year == 1604 and local.utcoffset() is not None


# 4. the page (which carries the token) is only served with the token; junk tokens are refused, not a crash
def test_page_needs_the_token(home):
    import importlib

    from fastapi.testclient import TestClient

    from phoneharbor import server

    importlib.reload(server)
    app = server.create_app(demo=True, token="secret-token")
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as c:
        assert c.get("/").status_code == 403 and "secret-token" not in c.get("/").text
        ok = c.get("/?t=secret-token")
        assert ok.status_code == 200 and "secret-token" in ok.text
        assert c.get("/api/devices", headers={"X-PH-Token": "wrong"}).status_code == 403
        assert c.get("/api/devices?t=%C3%A9t%C3%A9").status_code == 403  # non-ASCII: 403, not 500


# 5 + short reads: a copy that comes back short fails and leaves no file; one bad song doesn't stop the rest
class FakeAfc:
    def __init__(self, files, short=()):
        self.files, self.short = files, set(short)

    async def isdir(self, p):
        return False

    async def resolve_path(self, p):
        return p

    async def stat(self, p):
        if p not in self.files:
            raise FileNotFoundError(p)
        return {"st_size": len(self.files[p])}

    async def fopen(self, p):
        return {"p": p, "pos": 0}

    async def fread(self, h, n):
        data = self.files[h["p"]]
        end = len(data) // 2 if h["p"] in self.short else len(data)  # a "short" file: the phone stops halfway
        chunk = data[h["pos"]:min(h["pos"] + n, end)]
        h["pos"] += len(chunk)
        return chunk

    async def fclose(self, h):
        pass


class Manager:
    def __init__(self, afc):
        self.afc = afc

    async def _afc_call(self, udid, fn):
        return await fn(self.afc)


class J:
    def update(self, progress=None, detail=None):
        pass


def test_short_reads_and_missing_songs(home):
    from phoneharbor import device

    afc = FakeAfc({"/a.mp3": b"a" * 5000, "/c.mp3": b"c" * 5000, "/short.mp3": b"s" * 5000}, short={"/short.mp3"})
    items = [{"title": "A", "artist": "", "path": "/a.mp3"}, {"title": "Gone", "artist": "", "path": "/gone.mp3"},
             {"title": "Short", "artist": "", "path": "/short.mp3"}, {"title": "C", "artist": "", "path": "/c.mp3"}]
    dest = home / "music"
    r = asyncio.run(device.copy_media(Manager(afc), J(), "U", items, dest, "music"))
    assert r["count"] == 2 and {f["name"] for f in r["failed"]} == {"Gone", "Short"}
    assert sorted(p.name for p in dest.iterdir()) == ["A.mp3", "C.mp3"]  # no empty or cut-off files left
    assert (dest / "C.mp3").stat().st_size == 5000


# 8. links in exported chats survive "#" and "%"
def test_links_with_hash_and_percent():
    from phoneharbor.messages import _attachment_html, _link

    assert _link("Team #1 [7]/chat.html") == "Team%20%231%20%5B7%5D/chat.html"
    assert 'href="attachments/Report%20%233%20100%25.pdf"' in _attachment_html({"local": "attachments/Report #3 100%.pdf", "name": "x"})


# expert viewer: a table with a quote in its name no longer breaks the chat-app list
def test_odd_table_names(home):
    from phoneharbor import expert

    con = sqlite3.connect(home / "odd.sqlite")
    con.execute('CREATE TABLE "we""ird" ("text" TEXT, "date" INTEGER, "is_from_me" INTEGER)')
    con.execute('INSERT INTO "we""ird" VALUES (\'hi\', 700000000, 1)')
    con.commit()
    expert._chat_tables(con)  # raised OperationalError before
    con.close()


# -wal: the newest messages can sit in the database's journal; reading a backup now includes them
def test_journal_is_folded_in(home):
    from phoneharbor.messages import BackupReader

    live = home / "live"
    live.mkdir()
    con = sqlite3.connect(live / "sms.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE message (text TEXT)")
    con.execute("INSERT INTO message VALUES ('old')")
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.execute("INSERT INTO message VALUES ('newest')")  # stays in sms.db-wal
    con.commit()
    backup = home / "backup"
    backup.mkdir()
    rows = []
    for name in ("sms.db", "sms.db-wal"):
        rel = f"Library/SMS/{name}"
        fid = hashlib.sha1(f"HomeDomain-{rel}".encode()).hexdigest()
        (backup / fid[:2]).mkdir(exist_ok=True)
        shutil.copyfile(live / name, backup / fid[:2] / fid)
        rows.append((fid, "HomeDomain", rel, 1, b""))
    con.close()
    m = sqlite3.connect(backup / "Manifest.db")
    m.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
    m.executemany("INSERT INTO Files VALUES (?,?,?,?,?)", rows)
    m.commit()
    m.close()
    with open(backup / "Manifest.plist", "wb") as fh:
        plistlib.dump({"IsEncrypted": False}, fh)
    work = home / "reader-work"  # (not "work": macOS names are case-insensitive and PhoneExport has "Work")
    work.mkdir()
    reader = BackupReader(backup, work)
    out = work / "sms.db"
    assert reader.extract("HomeDomain", "Library/SMS/sms.db", out)
    reader.close()
    ro = sqlite3.connect(f"file:{out}?mode=ro", uri=True)
    assert [t for (t,) in ro.execute("SELECT text FROM message")] == ["old", "newest"]
    ro.close()
    assert not out.with_name("sms.db-wal").exists()


def test_raw_saves_skip_the_journal(home):
    """Recover and 'save raw' need the file as stored: no journal folded in."""
    test_journal_is_folded_in(home)  # builds the backup with a journal
    from phoneharbor.messages import BackupReader

    reader = BackupReader(home / "backup", home / "reader-work")
    raw = home / "raw-sms.db"
    assert reader.extract("HomeDomain", "Library/SMS/sms.db", raw, journal=False)
    reader.close()
    ro = sqlite3.connect(f"file:{raw}?mode=ro&immutable=1", uri=True)
    assert [t for (t,) in ro.execute("SELECT text FROM message")] == ["old"]  # exactly what the backup stored
    ro.close()


def test_a_dropped_phone_stops_a_music_copy(home):
    from phoneharbor import device
    from phoneharbor.errors import UserFacingError

    class Dropping(Manager):
        async def _afc_call(self, udid, fn):
            raise UserFacingError(device.DROPPED)

    items = [{"title": f"S{i}", "artist": "", "path": f"/s{i}.mp3"} for i in range(5)]
    with pytest.raises(UserFacingError, match="dropped"):
        asyncio.run(device.copy_media(Dropping(FakeAfc({})), J(), "U", items, home / "m2", "music"))
    assert not any((home / "m2").iterdir())  # nothing half-copied left
