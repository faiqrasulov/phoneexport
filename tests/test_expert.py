"""Expert tools: file viewer, deleted-text recovery, other chat apps, app files (demo), PDF."""
import asyncio
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-expert"


@pytest.fixture(scope="module")
def env():
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import backupdata, demo, expert, messages, paths

    importlib.reload(paths)
    paths.ensure_dirs()
    for m in (messages, backupdata, expert, demo):
        importlib.reload(m)
    backup = demo.make_sample_backup(paths.BACKUPS)
    s = backupdata.DataSession(backup)
    yield s, expert, demo
    s.close()


def test_view_sqlite_plist_text_image(env):
    s, expert, _ = env
    v = expert.view_file(s, "HomeDomain", "Library/Calendar/Calendar.sqlitedb")
    assert v["kind"] == "sqlite" and {"name": "CalendarItem", "rows": 4} in v["tables"]
    rows = expert.sqlite_rows(s, "HomeDomain", "Library/Calendar/Calendar.sqlitedb", "CalendarItem", 0, 2)
    assert rows["total"] == 4 and len(rows["rows"]) == 2 and "summary" in rows["columns"]
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError):
        expert.sqlite_rows(s, "HomeDomain", "Library/Calendar/Calendar.sqlitedb", "x; DROP TABLE Calendar", 0, 5)
    p = expert.view_file(s, "AppDomain-com.viber", "Library/Preferences/com.viber.plist")
    assert p["kind"] == "plist" and p["value"] == {"lastLaunch": "2026-11-20"}
    img = s.listdir("MediaDomain", "Library/SMS/Attachments/a1/01/GUID-1")
    v = expert.view_file(s, "MediaDomain", img[0]["path"])
    assert v["kind"] == "image"
    path, mime = expert.image_preview(s, "MediaDomain", img[0]["path"])
    assert mime == "image/jpeg" and path.exists()


def test_recover_deleted(env):
    s, expert, _ = env
    sms = expert.recover_deleted(s, "messages")
    texts = [i["text"] for i in sms["items"]]
    assert any("old bridge at midnight" in t for t in texts), texts[:20]
    assert not any("Are you coming tonight" in t for t in texts)  # live messages are not reported
    wa = expert.recover_deleted(s, "whatsapp")
    assert any("surprise for Leyla" in i["text"] for i in wa["items"])
    notes = expert.recover_deleted(s, "notes")
    assert any("silver bracelet" in i["text"] for i in notes["items"])  # found inside compressed note data
    assert not any("Pomegranates" in i["text"] for i in notes["items"])


def test_chat_apps(env):
    s, expert, _ = env
    apps = {a["app"]: a for a in expert.chat_apps(s)}
    assert set(apps) == {"Viber", "Telegram", "WeChat"}
    assert apps["Viber"]["files"] == 2 and "com.viber/database/Contacts.data" in apps["Viber"]["databases"]
    out = expert.save_app_data(s, "Viber", HOME / "raw")
    assert out["files"] == 2 and (Path(out["folder"]) / "README.txt").exists()


def test_demo_app_files(env):
    _, _, demo = env
    d = demo.DemoDevices()
    d.paired = True
    files = asyncio.run(d.app_files(demo.DEMO_UDID, "com.example.docs"))
    assert [f["name"] for f in files] == ["Contracts", "Scan 001.jpg", "Trip notes.txt"]
    inner = asyncio.run(d.app_files(demo.DEMO_UDID, "com.example.docs", "/Documents/Contracts"))
    assert inner[0]["name"] == "Lease 2026.pdf"
    saved = asyncio.run(d.save_app_file(demo.DEMO_UDID, "com.example.docs", "/Documents/Trip notes.txt", HOME / "appfiles"))
    assert "GYD" in saved.read_text(encoding="utf-8")
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError):
        asyncio.run(d.app_files(demo.DEMO_UDID, "com.example.docs", "/Library/Preferences"))  # outside Documents
    with pytest.raises(UserFacingError):
        asyncio.run(d.app_files(demo.DEMO_UDID, "com.example.docs", "/Documents/../Library"))


def test_pdf_of_a_chat(env):
    s, _, _ = env
    from phoneharbor.messages import open_chat_session

    chat = open_chat_session("whatsapp", s.folder, None)
    try:
        r = chat.export(type("J", (), {"update": lambda *a, **k: None})(), [], HOME / "pdf", True, make_pdf=True)
    finally:
        chat.close()
    assert r["pdfs"] == 2 and r["pdf_failed"] == 0
    pdfs = list(Path(r["folder"]).rglob("*.pdf"))
    assert len(pdfs) == 2 and all(p.read_bytes().startswith(b"%PDF") and p.stat().st_size > 2000 for p in pdfs)


def _recent(iso: str) -> bool:
    """The sample chats are dated a few days before today (demo.py), whatever the date and time zone."""
    from datetime import datetime, timedelta, timezone

    t = datetime.fromisoformat(iso)
    now = datetime.now(timezone.utc)
    return now - timedelta(days=7) < t < now + timedelta(days=1)


def test_read_other_chat_apps(env):
    s, expert, _ = env
    viber = {c["title"]: c for c in expert.app_chats(s, "Viber")}
    assert set(viber) == {"Mum", "Football team"}  # conversation names from Viber's own table
    mum = expert.app_messages(s, "Viber", viber["Mum"]["key"])
    assert [m["text"] for m in mum] == ["Hi from Viber", "Did you eat?", "Yes, plov at Aysel's"]
    assert [m["from_me"] for m in mum] == [False, False, True]
    assert _recent(mum[0]["time"])  # Apple seconds understood (read as Unix seconds they would land in 1995)
    assert viber["Football team"]["count"] == 1  # empty message ignored
    wechat = expert.app_chats(s, "WeChat")
    assert len(wechat) == 2
    first = next(c for c in wechat if c["count"] == 2)
    msgs = expert.app_messages(s, "WeChat", first["key"])
    assert [m["from_me"] for m in msgs] == [False, True]  # WeChat: Des 0 = sent by me
    assert _recent(msgs[0]["time"])  # Unix seconds understood (read as Apple seconds they would land in 2057)
    out = expert.export_app_chats(type("J", (), {"update": lambda *a, **k: None})(), s, "Viber", HOME / "viber-out")
    assert out["chats"] == 2 and out["messages"] == 4
    assert (Path(out["folder"]) / "index.html").exists()
