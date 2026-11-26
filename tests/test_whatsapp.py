"""WhatsApp export against the sample backup (no iPhone needed)."""
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-wa"


@pytest.fixture(scope="module")
def env():
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import paths

    importlib.reload(paths)
    paths.ensure_dirs()
    from phoneharbor import demo, messages

    importlib.reload(messages)
    importlib.reload(demo)
    return paths, messages, demo.make_sample_backup(paths.BACKUPS)


class FakeJob:
    def update(self, progress=None, detail=None):
        pass


def test_whatsapp_chats(env):
    paths, messages, backup = env
    s = messages.open_chat_session("whatsapp", backup, None)
    try:
        chats = s.chats()
        titles = [c["title"] for c in chats]
        assert titles == ["Family 🏡", "Aysel Mammadova"]  # newest first; Status feed hidden; iPhone contact name wins
        fam = chats[0]
        assert fam["group"] and set(fam["people"]) == {"Aysel Mammadova", "~Leyla"}
        assert fam["count"] == 4  # the group event is hidden
        assert chats[1]["count"] == 7
    finally:
        s.close()


def test_whatsapp_messages(env):
    paths, messages, backup = env
    s = messages.open_chat_session("whatsapp", backup, None)
    try:
        by_title = {c["title"]: c for c in s.chats()}
        one = s.messages(by_title["Aysel Mammadova"]["id"])
        texts = [m["text"] for m in one]
        assert "Their pistachio cake" in texts  # photo caption
        assert any(t.startswith("📍 Location 40.37767, 49.84326") for t in texts)
        assert "🚫 This message was deleted" in texts
        photo = next(m for m in one if m["attachments"] and m["attachments"][0]["name"].endswith(".jpg"))
        assert photo["attachments"][0]["rel"].startswith("Message/Media/")
        assert one[1]["from_me"] and one[0]["sender"] == "Aysel Mammadova"
        grp = s.messages(by_title["Family 🏡"]["id"])
        senders = [m["sender"] for m in grp]
        assert senders == ["Aysel Mammadova", "~Leyla", "Me", "Aysel Mammadova"]
        assert grp[-1]["text"] == "👤 Contact card: Uncle Farid"
    finally:
        s.close()


def test_whatsapp_export(env):
    paths, messages, backup = env
    s = messages.open_chat_session("whatsapp", backup, None)
    try:
        r = s.export(FakeJob(), [], HOME / "exports", include_attachments=True)
    finally:
        s.close()
    folder = Path(r["folder"])
    assert folder.name.startswith("WhatsApp - Demo iPhone")
    assert r["chats"] == 2 and r["messages"] == 11
    assert r["missing_attachments"] == 1  # the voice note is not in the backup
    aysel = next(p for p in folder.iterdir() if p.name.startswith("Aysel"))
    page = (aysel / "chat.html").read_text(encoding="utf-8")
    assert "<img" in page and "pistachio" in page and "not in this backup" in page
    assert (folder / "index.html").read_text(encoding="utf-8").count("<tr>") == 3  # header + 2 chats


def test_business_missing_explains(env):
    paths, messages, backup = env
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError) as e:
        messages.open_chat_session("whatsapp_business", backup, None)
    assert "End-to-end encrypted backup" in str(e.value) and "does contain WhatsApp chats" in str(e.value)
    assert not any(paths.WORK.iterdir())  # a failed open must not leave extracted data behind
