"""0.5.0 design pass: photos inside chats, photo dates for month headings, friendly folder names."""
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-design"


@pytest.fixture()
def env():
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import demo, device, messages, paths

    importlib.reload(paths)
    paths.ensure_dirs()
    for m in (messages, device, demo):
        importlib.reload(m)
    return paths, messages, device, demo


def test_chat_photo_preview_and_its_limits(env):
    paths, messages, _, demo = env
    from phoneharbor.errors import UserFacingError

    backup = demo.make_sample_backup(paths.BACKUPS)
    s = messages.open_chat_session("messages", backup, None)
    try:
        photo = next(a for c in s.chats() for m in s.messages(c["id"]) for a in m["attachments"] if a["rel"] and a["rel"].upper().endswith(".JPG"))
        out, mime = s.image_preview(photo["domain"], photo["rel"])
        assert mime == "image/jpeg" and out.read_bytes()[:3] == b"\xff\xd8\xff"
        assert s.workdir in out.parents  # inside the session folder, removed when the backup is closed
        assert sorted(f.name for f in out.parent.iterdir()) == [out.name]  # the full-size original is gone again
        big, _ = s.image_preview(photo["domain"], photo["rel"], big=True)
        assert big != out and big.exists()
        for domain, rel in [("HomeDomain", photo["rel"]),                      # another part of the backup
                            (photo["domain"], "Library/SMS/sms.db"),           # not a picture
                            (photo["domain"], "Library/SMS/../../x.jpg"),      # climbing out
                            (photo["domain"], "Media/DCIM/100APPLE/IMG_1.JPG"),  # a picture, but not from Messages
                            (photo["domain"], "")]:
            with pytest.raises(UserFacingError):
                s.image_preview(domain, rel)
        work = s.workdir
    finally:
        s.close()
    assert not work.exists()  # previews of a (possibly encrypted) backup don't outlive the session


def test_photo_dates_from_the_library(env):
    _, _, device, _ = env
    lib = HOME / "lib"
    lib.mkdir(parents=True)
    con = sqlite3.connect(lib / "Photos.sqlite")
    con.execute("CREATE TABLE ZASSET (Z_PK INTEGER PRIMARY KEY, ZDIRECTORY TEXT, ZFILENAME TEXT, ZTRASHEDSTATE INTEGER, ZDATECREATED REAL)")
    con.executemany("INSERT INTO ZASSET (ZDIRECTORY, ZFILENAME, ZTRASHEDSTATE, ZDATECREATED) VALUES (?,?,?,?)",
                    [("DCIM/100APPLE", "IMG_0001.HEIC", 0, 786000000.0), ("DCIM/100APPLE", "IMG_0002.HEIC", 1, None),
                     ("DCIM/101APPLE", "IMG_0100.JPG", 0, 1e300)])  # an impossible date is skipped, not a crash
    con.commit()
    con.close()
    trashed, dates = device.library_facts(lib)
    assert trashed == {"100APPLE/IMG_0002.HEIC"}
    assert dates == {"100APPLE/IMG_0001.HEIC": "2025-11-28T05:20:00+00:00"}


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_friendly_folder_names():
    """The page's friendlyPath, run in node with the Mac and Windows home folders."""
    js = (ROOT / "phoneharbor" / "static" / "app.js").read_text(encoding="utf-8")
    start = js.index("function friendlyPath(p)")
    end = js.index("\nconst pathHtml", start)
    probe = js[start:end] + """
const state = { about: null };
const out = [];
state.about = { home: "/Users/ann" };
out.push(friendlyPath("/Users/ann/Pictures/PhoneHarbor/2026-11-26"));
out.push(friendlyPath("/Users/ann/Projects/a/b/c/Exports/Messages"));
out.push(friendlyPath("/Volumes/Backup Drive/PhoneHarbor"));
out.push(friendlyPath("/Users/annabel/Pictures"));
state.about = { home: "C:\\\\Users\\\\Ann" };
out.push(friendlyPath("c:\\\\users\\\\ann\\\\Documents\\\\PhoneHarbor"));
out.push(friendlyPath("D:\\\\Backups"));
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", probe], capture_output=True, text=True, encoding="utf-8", timeout=30)  # Windows reads cp1252 otherwise
    assert r.returncode == 0, r.stderr
    import json

    assert json.loads(r.stdout) == ["Pictures › PhoneHarbor › 2026-11-26", "Projects › … › Exports › Messages",
                                    "Backup Drive › PhoneHarbor", "Users › annabel › Pictures",
                                    "Documents › PhoneHarbor", "D: › Backups"]
