"""Messages export against a realistic sample backup (no iPhone needed).

Run:  .venv/bin/python -m pytest -q tests
"""
import csv
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home"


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
    backup = demo.make_sample_backup(paths.BACKUPS)
    return paths, messages, backup


class FakeJob:
    def __init__(self):
        self.progress, self.detail = None, ""

    def update(self, progress=None, detail=None):
        if progress is not None:
            self.progress = progress
        if detail is not None:
            self.detail = detail


def test_decode_attributed_body():
    from phoneharbor.demo import _typedstream
    from phoneharbor.messages import decode_attributed_body

    assert decode_attributed_body(_typedstream("Just yourself 🙂")) == "Just yourself 🙂"
    long = "x" * 300
    assert decode_attributed_body(_typedstream(long)) == long
    assert decode_attributed_body(None) is None


def test_chats_use_contact_names(env):
    paths, messages, backup = env
    s = messages.MessagesSession(backup)
    try:
        chats = s.chats()
        titles = [c["title"] for c in chats]
        assert "Weekend plans" in titles  # named group chat
        assert "Aysel Mammadova" in titles  # phone number matched to a contact
        assert "Baku Dental Clinic" in titles  # organisation-only contact
        aysel = next(c for c in chats if c["title"] == "Aysel Mammadova")
        assert aysel["count"] == 5  # the reaction is not counted, same as the chat view
        group = next(c for c in chats if c["title"] == "Weekend plans")
        assert group["group"] and set(group["people"]) == {"Aysel Mammadova", "Rashad"}
        # newest conversation first
        assert chats[0]["title"] == "Baku Dental Clinic"
    finally:
        s.close()


def test_messages_text_reactions_and_attachments(env):
    paths, messages, backup = env
    s = messages.MessagesSession(backup)
    try:
        aysel = next(c for c in s.chats() if c["title"] == "Aysel Mammadova")
        msgs = s.messages(aysel["id"])
        texts = [m["text"] for m in msgs]
        assert "Just yourself 🙂" in texts  # recovered from attributedBody
        assert "👍" not in texts  # tapback reaction skipped
        assert len(msgs) == 5
        assert msgs[1]["from_me"] and msgs[1]["sender"] == "Me"
        assert msgs[0]["sender"] == "Aysel Mammadova"
        photo = next(m for m in msgs if m["attachments"])
        assert photo["attachments"][0]["name"] == "IMG_2041.JPG"
        times = [m["time"] for m in msgs]
        assert times == sorted(times)
    finally:
        s.close()


def test_export_writes_html_csv_and_attachments(env):
    paths, messages, backup = env
    s = messages.MessagesSession(backup)
    out_root = HOME / "exports"
    try:
        job = FakeJob()
        result = s.export(job, [], out_root, include_attachments=True)
    finally:
        s.close()
    folder = Path(result["folder"])
    assert result["chats"] == 4 and result["messages"] == 12
    assert result["missing_attachments"] == 1  # the HEIC that is not in the backup
    index = (folder / "index.html").read_text(encoding="utf-8")
    assert "Weekend plans" in index and "Aysel Mammadova" in index
    aysel = next(p for p in folder.iterdir() if p.name.startswith("Aysel"))
    html = (aysel / "chat.html").read_text(encoding="utf-8")
    assert "Just yourself 🙂" in html and "<img" in html and "👍" not in html
    jpgs = list((aysel / "attachments").glob("*.JPG"))
    assert jpgs and jpgs[0].stat().st_size > 1000
    with open(aysel / "chat.csv", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["time", "sender", "text", "attachments"] and len(rows) == 6
    weekend = next(p for p in folder.iterdir() if p.name.startswith("Weekend"))
    assert "not in this backup" in (weekend / "chat.html").read_text(encoding="utf-8")
    # decrypted/extracted working copies are removed when the backup is closed
    assert not any(paths.WORK.iterdir())


def test_rejects_unknown_folder(env):
    paths, messages, backup = env
    from phoneharbor.backups import known_backup_folder

    assert known_backup_folder(str(backup)) == backup.resolve()
    with pytest.raises(ValueError):
        known_backup_folder(str(ROOT))
