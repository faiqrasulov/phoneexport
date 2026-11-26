"""Phase 2 data readers, Expert mode and Export everything, against the sample backup."""
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-data"


class FakeJob:
    def update(self, progress=None, detail=None):
        pass


@pytest.fixture(scope="module")
def s():
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import paths

    importlib.reload(paths)
    paths.ensure_dirs()
    from phoneharbor import backupdata, demo, messages

    importlib.reload(messages)
    importlib.reload(backupdata)
    importlib.reload(demo)
    backup = demo.make_sample_backup(paths.BACKUPS)
    session = backupdata.DataSession(backup)
    yield session
    session.close()
    assert not any(paths.WORK.iterdir()), "closing must remove extracted data"


def test_summary_counts(s):
    c = s.summary()["counts"]
    assert c == {"contacts": 4, "calls": 5, "notes": 3, "voicemail": 2, "voicememos": 2, "calendar": 3,
                 "reminders": 3, "safari_history": 3, "safari_bookmarks": 2, "places": 2, "health": 2}


def test_contacts(s):
    farid = next(c for c in s.contacts() if c["name"] == "Farid Aliyev")
    assert farid["org"] == "Caspian Logistics" and farid["title"] == "Manager"
    assert farid["phones"] == [("Work", "+994 12 444 22 11")]
    assert farid["addresses"][0][1]["City"] == "Baku"
    assert farid["urls"] == [("Work", "https://example.com/caspian")]
    aysel = next(c for c in s.contacts() if c["name"] == "Aysel Mammadova")
    assert aysel["birthday"] == "1990-05-12" and aysel["phones"][0][0] == "Mobile"


def test_calls(s):
    calls = s.calls()
    by_num = {c["number"]: c for c in calls}
    assert by_num["+994501234567"]["who"] == "Aysel Mammadova" and by_num["+994501234567"]["direction"] == "Outgoing"
    assert by_num["+994557654321"]["direction"] == "Incoming"
    assert by_num["+994125550101"]["direction"] == "Missed" and by_num["+994125550101"]["who"] == "Baku Dental Clinic"
    assert by_num["rashad@example.com"]["type"] == "FaceTime video" and by_num["rashad@example.com"]["who"] == "Rashad"
    assert by_num["+994709990000"]["type"] == "WhatsApp"
    assert calls[0]["time"] > calls[-1]["time"]  # newest first


def test_notes(s):
    notes = {n["title"]: n for n in s.notes()}
    assert set(notes) == {"Shopping list", "Plov for 6", "Bank PINs"}  # the deleted note is left out
    assert "Pomegranates ×3" in notes["Shopping list"]["text"]
    assert notes["Plov for 6"]["folder"] == "Recipes" and notes["Plov for 6"]["text"].endswith("[attachment]")
    assert notes["Bank PINs"]["locked"] and "locked" in notes["Bank PINs"]["text"]


def test_voicemail_memos_and_audio(s):
    vm = s.voicemail()
    assert vm[0]["who"] == "+994771112233" and vm[1]["who"] == "Baku Dental Clinic"
    path, mime = s.audio("voicemail", 1)
    assert path.suffix == ".m4a" and mime == "audio/mp4" and path.stat().st_size > 1000  # converted for playback
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError):
        s.audio("voicemail", 2)  # sound file not in the backup
    memos = {m["title"]: m for m in s.voicememos()}
    assert set(memos) == {"Lecture notes", "Song idea"}
    assert s.audio("voicememos", memos["Song idea"]["id"])[0].exists()


def test_calendar(s):
    ev = {e["title"]: e for e in s.calendar()}
    assert set(ev) == {"Team meeting", "Aysel's birthday", "Gym"}  # old reminder excluded
    assert ev["Aysel's birthday"]["all_day"] and ev["Aysel's birthday"]["repeats"] == "FREQ=YEARLY"
    assert ev["Gym"]["repeats"] == "FREQ=WEEKLY;COUNT=10"
    assert ev["Team meeting"]["location"].startswith("Caspian")


def test_safari(s):
    hist = s.safari_history()
    assert len(hist) == 3 and hist[0]["title"] == "iPhone - Apple"
    marks = {b["title"]: b for b in s.safari_bookmarks()}
    assert set(marks) == {"Flights to Istanbul", "News"}  # hidden bookmark skipped
    assert marks["Flights to Istanbul"]["folder"] == "Travel"


def test_expert_mode(s):
    domains = {d["domain"]: d for d in s.domains()}
    assert "HomeDomain" in domains and domains["HomeDomain"]["files"] >= 5
    top = s.listdir("HomeDomain")
    assert [e["name"] for e in top] == ["Library"] and top[0]["dir"]
    lib = {e["name"] for e in s.listdir("HomeDomain", "Library")}
    assert {"AddressBook", "CallHistoryDB", "Calendar", "SMS", "Safari", "Voicemail"} <= lib
    dest = HOME / "expert-out"
    saved = s.save_file("HomeDomain", "Library/Safari/Bookmarks.db", dest)
    assert saved.read_bytes()[:15] == b"SQLite format 3"
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError):
        s.save_file("HomeDomain", "../../etc/passwd", dest)


def test_export_everything(s):
    r = s.export(FakeJob(), [], HOME / "archive", include_chats=True)
    out = Path(r["folder"])
    assert out.name.startswith("iPhone archive - Demo iPhone")
    index = (out / "index.html").read_text(encoding="utf-8")
    for section in ("Contacts", "Call history", "Notes", "Voicemail", "Voice Memos", "Calendar", "Reminders", "Safari history",
                    "Safari bookmarks", "Messages", "WhatsApp"):
        assert section in index, section
    assert "WhatsApp Business" in index or r["counts"].get("whatsapp_business") is None  # not in the sample: just skipped
    vcf = (out / "Contacts" / "contacts.vcf").read_text(encoding="utf-8")
    assert vcf.count("BEGIN:VCARD") == 4 and "ADR;TYPE=WORK:;;28 Nizami Street;Baku;;AZ1000;Azerbaijan" in vcf
    ics = (out / "Calendar" / "calendar.ics").read_text(encoding="utf-8")
    assert ics.count("BEGIN:VEVENT") == 3 and "RRULE:FREQ=YEARLY" in ics and "DTSTART;VALUE=DATE:20270512" in ics
    assert "<!DOCTYPE NETSCAPE-Bookmark-file-1>" in (out / "Safari bookmarks" / "bookmarks.html").read_text(encoding="utf-8")
    assert len(list((out / "Voice Memos" / "audio").iterdir())) == 2
    assert (out / "Notes" / "notes.html").read_text(encoding="utf-8").count("class=note") == 3
    assert (out / "Messages").is_dir() and (out / "WhatsApp").is_dir()
    assert r["counts"]["messages"] == 12


def test_reminders(s):
    r = {x["title"]: x for x in s.reminders()}
    assert set(r) == {"Pay electricity bill", "Send the quarterly report", "Book dentist"}  # removed one left out
    assert r["Pay electricity bill"]["flagged"] and r["Pay electricity bill"]["list"] == "Home"
    assert r["Book dentist"]["done"] and r["Send the quarterly report"]["notes"].startswith("Include")
    assert [x["title"] for x in s.reminders()][-1] == "Book dentist"  # done items last


def test_places_and_health(s):
    places = s.places()
    assert [p["file"] for p in places] == ["IMG_4001.HEIC", "IMG_4002.HEIC"]  # no-location and deleted photos left out
    assert places[0]["lat"] == 40.37767 and places[1]["lon"] == 28.97836
    days = {d["date"]: d for d in s.health()}
    d1 = next(d for k, d in days.items() if d.get("flights"))
    assert d1["steps"] == 5000 and d1["distance_km"] == 3.5 and d1["active_kcal"] == 200 and d1["flights"] == 6
    assert (d1["hr_min"], d1["hr_max"], d1["hr_avg"]) == (65, 80, 72)


def test_export_places_files(s):
    r = s.export(FakeJob(), ["places"], HOME / "places-out")
    folder = Path(r["folder"]) / "Places"
    kml = (folder / "places.kml").read_text(encoding="utf-8")
    assert kml.count("<Placemark>") == 2 and "49.84326,40.37767,0" in kml  # KML is lon,lat
    gpx = (folder / "places.gpx").read_text(encoding="utf-8")
    assert gpx.count("<wpt ") == 2 and 'lat="41.00823"' in gpx
