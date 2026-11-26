"""Demo mode: a pretend iPhone with sample photos, apps and a realistic sample backup.

Used to try the app without a phone (PHONEHARBOR_DEMO=1) and by the tests.
Nothing here touches a real device.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import plistlib
import random
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from . import paths, system
from .errors import UserFacingError
from .jobs import Job
from .messages import APPLE_EPOCH

DEMO_UDID = "00008110-000DEMO0000PHONE"
DEMO_UDID_2 = "00008140-000DEMO0000NEW02"
DEMO_PHONES = {
    DEMO_UDID: {"name": "Demo iPhone", "model": "iPhone 14 Pro", "product_type": "iPhone15,2", "ios": "18.5", "build": "22F76",
                "used": 109.2, "free": 9.4, "total": 128.0},
    DEMO_UDID_2: {"name": "New iPhone", "model": "iPhone 16", "product_type": "iPhone17,3", "ios": "18.6", "build": "22G86",
                  "used": 4.1, "free": 120.0, "total": 128.0},
}


# ---------------------------------------------------------------- sample backup
def _file_id(domain: str, rel: str) -> str:
    return hashlib.sha1(f"{domain}-{rel}".encode()).hexdigest()


def _apple_ns(dt: datetime) -> int:
    return int((dt - APPLE_EPOCH).total_seconds() * 1e9)


def _typedstream(text: str) -> bytes:
    """A minimal archived NSAttributedString like the ones iOS writes to message.attributedBody."""
    raw = text.encode("utf-8")
    length = bytes([len(raw)]) if len(raw) < 0x80 else b"\x81" + len(raw).to_bytes(2, "little")
    return (
        b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00"
        b"\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+"
        + length + raw + b"\x86\x84\x02iI\x01\x05\x92\x84\x84\x84\x0cNSDictionary\x00"
    )


def _jpeg(color: tuple[int, int, int], label: str, size=(640, 480)) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", size, color)
    d = ImageDraw.Draw(img)
    for i in range(0, size[1], 6):  # soft vertical gradient
        shade = tuple(min(255, c + i // 6) for c in color)
        d.line([(0, i), (size[0], i)], fill=shade, width=6)
    d.text((24, size[1] - 48), label, fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return buf.getvalue()


def make_sample_backup(root: Path, udid: str = DEMO_UDID, device_name: str = "Demo iPhone") -> Path:
    """Write an unencrypted backup in Apple's layout with Messages, contacts and attachments."""
    folder = root / udid
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    with open(folder / "Info.plist", "wb") as fh:
        plistlib.dump({"Device Name": device_name, "Display Name": device_name, "Product Type": "iPhone15,2",
                       "Product Version": "18.5", "Unique Identifier": udid, "Last Backup Date": now.replace(tzinfo=None)}, fh)
    with open(folder / "Manifest.plist", "wb") as fh:
        plistlib.dump({"IsEncrypted": False, "Version": "10.0"}, fh)
    with open(folder / "Status.plist", "wb") as fh:
        plistlib.dump({"SnapshotState": "finished", "IsFullBackup": True, "Date": now.replace(tzinfo=None), "Version": "3.3"}, fh)

    files: list[tuple[str, str]] = []

    def put(domain: str, rel: str, data: bytes) -> None:
        fid = _file_id(domain, rel)
        (folder / fid[:2]).mkdir(exist_ok=True)
        (folder / fid[:2] / fid).write_bytes(data)
        files.append((domain, rel))

    # --- contacts (AddressBook.sqlitedb with labels, an address, birthday and website)
    ab_path = folder / "_ab.sqlite"
    ab = sqlite3.connect(ab_path)
    ab.executescript(
        "CREATE TABLE ABPerson (ROWID INTEGER PRIMARY KEY, First TEXT, Middle TEXT, Last TEXT, Organization TEXT, Department TEXT,"
        " JobTitle TEXT, Nickname TEXT, Note TEXT, Birthday TEXT);"
        "CREATE TABLE ABMultiValue (UID INTEGER PRIMARY KEY, record_id INTEGER, property INTEGER, identifier INTEGER, label INTEGER, value TEXT);"
        "CREATE TABLE ABMultiValueLabel (value TEXT);"
        "CREATE TABLE ABMultiValueEntry (parent_id INTEGER, key INTEGER, value TEXT);"
        "CREATE TABLE ABMultiValueEntryKey (value TEXT);"
    )
    ab.executemany("INSERT INTO ABMultiValueLabel (rowid, value) VALUES (?,?)", [(1, "_$!<Mobile>!$_"), (2, "_$!<Work>!$_"), (3, "_$!<Home>!$_")])
    ab.executemany("INSERT INTO ABMultiValueEntryKey (rowid, value) VALUES (?,?)", [(1, "Street"), (2, "City"), (3, "ZIP"), (4, "Country")])
    birthday = str((datetime(1990, 5, 12, tzinfo=timezone.utc) - APPLE_EPOCH).total_seconds())
    ab.executemany("INSERT INTO ABPerson VALUES (?,?,?,?,?,?,?,?,?,?)", [
        (1, "Aysel", None, "Mammadova", None, None, None, None, "Met at the conference", birthday),
        (2, "Rashad", None, None, None, None, None, None, None, None),
        (3, None, None, None, "Baku Dental Clinic", None, None, None, None, None),
        (4, "Farid", None, "Aliyev", "Caspian Logistics", "Sales", "Manager", None, None, None)])
    ab.executemany("INSERT INTO ABMultiValue (UID, record_id, property, label, value) VALUES (?,?,?,?,?)", [
        (1, 1, 3, 1, "+994 50 123 45 67"), (2, 2, 3, 1, "+994 55 765 43 21"), (3, 2, 4, 3, "rashad@example.com"),
        (4, 3, 3, 2, "+994 12 555 01 01"), (5, 4, 3, 2, "+994 12 444 22 11"), (6, 4, 4, 2, "farid@example.com"),
        (7, 4, 22, 2, "https://example.com/caspian"), (8, 4, 5, 2, None)])
    ab.executemany("INSERT INTO ABMultiValueEntry VALUES (?,?,?)", [
        (8, 1, "28 Nizami Street"), (8, 2, "Baku"), (8, 3, "AZ1000"), (8, 4, "Azerbaijan")])
    ab.commit()
    ab.close()
    put("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb", ab_path.read_bytes())
    ab_path.unlink()

    # --- messages
    sms_path = folder / "_sms.sqlite"
    db = sqlite3.connect(sms_path)
    db.executescript(
        """
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
        CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, chat_identifier TEXT, display_name TEXT, service_name TEXT);
        CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB, handle_id INTEGER,
            date INTEGER, is_from_me INTEGER, service TEXT, cache_has_attachments INTEGER,
            associated_message_type INTEGER DEFAULT 0, item_type INTEGER DEFAULT 0);
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER, message_date INTEGER);
        CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
        CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, guid TEXT, filename TEXT, mime_type TEXT, transfer_name TEXT, total_bytes INTEGER);
        CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
        """
    )
    db.executemany("INSERT INTO handle VALUES (?,?,?)", [
        (1, "+994501234567", "iMessage"), (2, "+994557654321", "SMS"), (3, "rashad@example.com", "iMessage"), (4, "+994125550101", "SMS")])
    db.executemany("INSERT INTO chat VALUES (?,?,?,?,?)", [
        (1, "iMessage;-;+994501234567", "+994501234567", None, "iMessage"),
        (2, "SMS;-;+994557654321", "+994557654321", None, "SMS"),
        (3, "iMessage;+;chat123", "chat123", "Weekend plans", "iMessage"),
        (4, "SMS;-;+994125550101", "+994125550101", None, "SMS")])
    db.executemany("INSERT INTO chat_handle_join VALUES (?,?)", [(1, 1), (2, 2), (3, 1), (3, 3), (4, 4)])

    start = now - timedelta(days=3, hours=5)
    script = [
        # chat, handle, from_me, text, minutes_after_start, kind
        (1, 1, 0, "Salam! Are you coming tonight?", 0, "text"),
        (1, 1, 1, "Yes, around 8. Should I bring anything?", 3, "text"),
        (1, 1, 0, "Just yourself 🙂", 4, "attributed"),  # text column empty, words in attributedBody
        (1, 1, 0, "", 6, "photo"),
        (1, 1, 1, "Love it! See you soon", 9, "text"),
        (1, 1, 0, "👍", 10, "reaction"),  # a tapback: must be skipped
        (2, 2, 0, "Your parcel is at the post office.", 60 * 24, "text"),
        (2, 2, 1, "Thanks, I'll pick it up tomorrow", 60 * 24 + 15, "text"),
        (3, 1, 0, "Picnic on Saturday?", 60 * 30, "text"),
        (3, 3, 0, "I'm in. I'll bring the grill", 60 * 30 + 4, "text"),
        (3, 3, 0, "", 60 * 30 + 5, "missing"),  # attachment not present in the backup
        (3, 1, 1, "Perfect, see you both there", 60 * 30 + 9, "text"),
        (4, 4, 0, "Reminder: appointment on Monday at 10:30.", 60 * 50, "text"),
    ]
    att_id = 0
    for i, (chat, handle, me, text, minutes, kind) in enumerate(script, 1):
        when = start + timedelta(minutes=minutes)
        body = text if kind == "text" else None
        blob = _typedstream(text) if kind == "attributed" else None
        assoc = 2001 if kind == "reaction" else 0
        db.execute(
            "INSERT INTO message (ROWID, guid, text, attributedBody, handle_id, date, is_from_me, service, cache_has_attachments, associated_message_type) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (i, f"guid-{i}", body, blob, 0 if me else handle, _apple_ns(when), me, "iMessage", int(kind in ("photo", "missing")), assoc),
        )
        db.execute("INSERT INTO chat_message_join VALUES (?,?,?)", (chat, i, _apple_ns(when)))
        if kind in ("photo", "missing"):
            att_id += 1
            name = "IMG_2041.JPG" if kind == "photo" else "IMG_7781.HEIC"
            rel = f"Library/SMS/Attachments/a{att_id}/0{att_id}/GUID-{att_id}/{name}"
            db.execute("INSERT INTO attachment VALUES (?,?,?,?,?,?)",
                       (att_id, f"att-{att_id}", f"~/{rel}", "image/jpeg", name, 54321))
            db.execute("INSERT INTO message_attachment_join VALUES (?,?)", (i, att_id))
            if kind == "photo":
                put("MediaDomain", rel, _jpeg((40, 110, 140), "Sunset at the boulevard"))
    db.execute("PRAGMA secure_delete = OFF")
    db.execute("INSERT INTO message (ROWID, guid, text, handle_id, date, is_from_me, service) VALUES (99, 'g99', ?, 2, ?, 0, 'SMS')",
               ("Meet me at the old bridge at midnight, then delete this", _apple_ns(start)))
    db.commit()
    db.execute("DELETE FROM message WHERE ROWID = 99")  # deleted, but its bytes remain in the page
    db.commit()
    db.close()
    put("HomeDomain", "Library/SMS/sms.db", sms_path.read_bytes())
    sms_path.unlink()

    # --- WhatsApp (shared app-group container)
    wa_domain = "AppDomainGroup-group.net.whatsapp.WhatsApp.shared"
    wa_path = folder / "_wa.sqlite"
    wa = sqlite3.connect(wa_path)
    wa.executescript(
        """
        CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZLASTMESSAGEDATE REAL, ZSESSIONTYPE INTEGER);
        CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZISFROMME INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL,
            ZMESSAGETYPE INTEGER, ZFROMJID TEXT, ZTOJID TEXT, ZGROUPMEMBER INTEGER, ZMEDIAITEM INTEGER);
        CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMESSAGE INTEGER, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INTEGER,
            ZLATITUDE REAL, ZLONGITUDE REAL, ZVCARDNAME TEXT);
        CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZMEMBERJID TEXT, ZCONTACTNAME TEXT, ZFIRSTNAME TEXT);
        CREATE TABLE ZWAPROFILEPUSHNAME (Z_PK INTEGER PRIMARY KEY, ZJID TEXT, ZPUSHNAME TEXT);
        """
    )
    aysel, leyla, group = "994501234567@s.whatsapp.net", "994707778899@s.whatsapp.net", "120363041234567890@g.us"
    wa.executemany("INSERT INTO ZWACHATSESSION VALUES (?,?,?,?,?)", [
        (1, aysel, "Aysel M.", 0, 0), (2, group, "Family 🏡", 0, 1), (3, "status@broadcast", "Status", 0, 3)])
    wa.executemany("INSERT INTO ZWAGROUPMEMBER VALUES (?,?,?,?,?)", [
        (1, 2, aysel, None, "Aysel"), (2, 2, leyla, None, None)])
    wa.execute("INSERT INTO ZWAPROFILEPUSHNAME VALUES (1, ?, 'Leyla')", (leyla,))
    secs = lambda minutes: (start + timedelta(minutes=minutes) - APPLE_EPOCH).total_seconds()  # noqa: E731
    photo_rel_media = f"Media/{aysel}/4/a/4a7c1e90-demo.jpg"
    wa_rows = [
        # pk, chat, me, text, minutes, type, from, member, media(path, title, size, lat, lon, vname)
        (1, 1, 0, "Did you see the new café on Nizami street?", 120, 0, aysel, None, None),
        (2, 1, 1, "Not yet! Is it good?", 125, 0, None, None, None),
        (3, 1, 0, None, 126, 1, aysel, None, (photo_rel_media, "Their pistachio cake", 48211, None, None, None)),
        (4, 1, 0, None, 127, 5, aysel, None, (None, None, None, 40.37767, 49.84326, None)),
        (5, 1, 0, None, 128, 14, aysel, None, None),
        (6, 1, 0, None, 130, 3, aysel, None, (f"Media/{aysel}/9/1/91bb-voice.opus", None, 9120, None, None, None)),
        (7, 1, 1, "Let's go on Friday 🎉", 131, 0, None, None, None),
        (8, 2, 0, None, 200, 6, None, None, None),  # group event: hidden
        (9, 2, 0, "Dinner at mum's on Sunday?", 205, 0, group, 1, None),
        (10, 2, 0, "Yes! I'll bring dessert", 207, 0, group, 2, None),
        (11, 2, 1, "Count me in", 209, 0, None, None, None),
        (12, 2, 0, None, 210, 4, group, 1, (None, None, None, None, None, "Uncle Farid")),
        (13, 3, 0, "status update", 300, 0, aysel, None, None),  # status feed: hidden
    ]
    media_pk = 0
    for pk, chat, me, text, minutes, mtype, from_jid, member, media in wa_rows:
        media_ref = None
        if media:
            media_pk += 1
            media_ref = media_pk
            wa.execute("INSERT INTO ZWAMEDIAITEM VALUES (?,?,?,?,?,?,?,?)", (media_pk, pk, *media))
        wa.execute("INSERT INTO ZWAMESSAGE VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (pk, chat, me, text, secs(minutes), mtype, from_jid, None, member, media_ref))
    wa.execute("PRAGMA secure_delete = OFF")
    wa.execute("INSERT INTO ZWAMESSAGE (Z_PK, ZCHATSESSION, ZISFROMME, ZTEXT, ZMESSAGEDATE, ZMESSAGETYPE) VALUES (99, 1, 0, ?, ?, 0)",
               ("Do not tell anyone about the surprise for Leyla", secs(140)))
    wa.commit()
    wa.execute("DELETE FROM ZWAMESSAGE WHERE Z_PK = 99")
    wa.execute("UPDATE ZWACHATSESSION SET ZLASTMESSAGEDATE = (SELECT MAX(ZMESSAGEDATE) FROM ZWAMESSAGE m WHERE m.ZCHATSESSION = ZWACHATSESSION.Z_PK)")
    wa.commit()
    wa.close()
    put(wa_domain, "ChatStorage.sqlite", wa_path.read_bytes())
    wa_path.unlink()
    put(wa_domain, f"Message/{photo_rel_media}", _jpeg((190, 120, 70), "Pistachio cake"))
    # (the voice note is deliberately missing from the backup)

    _add_phase2_data(folder, put, start)

    # --- Manifest.db
    man = sqlite3.connect(folder / "Manifest.db")
    man.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
    man.executemany("INSERT INTO Files VALUES (?,?,?,1,NULL)", [(_file_id(d, r), d, r) for d, r in files])
    man.commit()
    man.close()
    return folder


# ---------------------------------------------------------------- Phase 2 sample data
def _protobuf_note(text: str) -> bytes:
    """gzip(protobuf) like Apple Notes: document(2) > note(3) > text(2)."""
    import gzip

    def field(num: int, payload: bytes) -> bytes:
        def varint(n: int) -> bytes:
            out = b""
            while True:
                b = n & 0x7F
                n >>= 7
                out += bytes([b | (0x80 if n else 0)])
                if not n:
                    return out
        return varint((num << 3) | 2) + varint(len(payload)) + payload

    note = field(2, text.encode("utf-8"))
    return gzip.compress(field(2, field(3, note)))


def _tone_m4a(seconds: float = 1.5) -> bytes:
    """A short real AAC recording (afconvert on a Mac, PyAV on Windows)."""
    import math
    import struct
    import tempfile
    import wave

    with tempfile.TemporaryDirectory(dir=paths.CACHE) as tmp:
        wav, m4a = Path(tmp) / "t.wav", Path(tmp) / "t.m4a"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 523 * i / 16000))) for i in range(int(16000 * seconds))))
        system.audio_to_m4a(wav, m4a)
        return m4a.read_bytes() if m4a.exists() else b""


def _add_phase2_data(folder: Path, put, start: datetime) -> None:
    def a(minutes: float) -> float:  # seconds since 2001
        return (start + timedelta(minutes=minutes) - APPLE_EPOCH).total_seconds()

    def db(name: str, script: str):
        p = folder / f"_{name}.sqlite"
        con = sqlite3.connect(p)
        con.executescript(script)
        return p, con

    # call history
    p, con = db("calls", "CREATE TABLE ZCALLRECORD (Z_PK INTEGER PRIMARY KEY, ZADDRESS BLOB, ZDATE REAL, ZDURATION REAL, ZORIGINATED INTEGER,"
                         " ZANSWERED INTEGER, ZCALLTYPE INTEGER, ZSERVICE_PROVIDER TEXT, ZNAME TEXT);")
    con.executemany("INSERT INTO ZCALLRECORD VALUES (?,?,?,?,?,?,?,?,?)", [
        (1, b"+994501234567", a(30), 184.4, 1, 1, 1, "com.apple.Telephony", None),
        (2, b"+994557654321", a(90), 62.0, 0, 1, 1, "com.apple.Telephony", None),
        (3, b"+994125550101", a(150), 0.0, 0, 0, 1, "com.apple.Telephony", None),
        (4, b"rashad@example.com", a(400), 905.0, 1, 1, 8, "com.apple.FaceTime", None),
        (5, b"+994709990000", a(600), 33.0, 0, 1, 1, "net.whatsapp.WhatsApp", "Unknown caller")])
    con.commit(); con.close()
    put("HomeDomain", "Library/CallHistoryDB/CallHistory.storedata", p.read_bytes()); p.unlink()

    # Notes (modern NoteStore.sqlite)
    p, con = db("notes", "CREATE TABLE ZICCLOUDSYNCINGOBJECT (Z_PK INTEGER PRIMARY KEY, ZTITLE1 TEXT, ZTITLE2 TEXT, ZSNIPPET TEXT,"
                         " ZCREATIONDATE3 REAL, ZMODIFICATIONDATE1 REAL, ZFOLDER INTEGER, ZNOTEDATA INTEGER, ZISPASSWORDPROTECTED INTEGER,"
                         " ZMARKEDFORDELETION INTEGER);"
                         "CREATE TABLE ZICNOTEDATA (Z_PK INTEGER PRIMARY KEY, ZNOTE INTEGER, ZDATA BLOB);")
    con.executemany("INSERT INTO ZICCLOUDSYNCINGOBJECT VALUES (?,?,?,?,?,?,?,?,?,?)", [
        (1, None, "Notes", None, None, None, None, None, 0, 0),
        (2, None, "Recipes", None, None, None, None, None, 0, 0),
        (10, "Shopping list", None, "Milk", a(10), a(20), 1, 100, 0, 0),
        (11, "Plov for 6", None, "Rice", a(40), a(500), 2, 101, 0, 0),
        (12, "Bank PINs", None, None, a(50), a(60), 1, 102, 1, 0),
        (13, "Old idea", None, None, a(5), a(6), 1, 103, 0, 1)])
    con.executemany("INSERT INTO ZICNOTEDATA VALUES (?,?,?)", [
        (100, 10, _protobuf_note("Shopping list\nMilk\nBread\nPomegranates ×3")),
        (101, 11, _protobuf_note("Plov for 6\n1 kg basmati rice\nSaffron\nLamb, chestnuts, dried apricots￼")),
        (102, 12, b"locked-not-readable"),
        (103, 13, _protobuf_note("Should not appear: deleted"))])
    con.execute("PRAGMA secure_delete = OFF")
    con.execute("INSERT INTO ZICNOTEDATA VALUES (104, 14, ?)", (_protobuf_note("Gift ideas: silver bracelet, Nizami poetry book"),))
    con.commit()
    con.execute("DELETE FROM ZICNOTEDATA WHERE Z_PK = 104")  # a note deleted for good, text still in free space
    con.commit(); con.close()
    put("AppDomainGroup-group.com.apple.notes", "NoteStore.sqlite", p.read_bytes()); p.unlink()

    # voicemail (the sound file is AAC under the .amr name; macOS cannot write real AMR)
    p, con = db("vm", "CREATE TABLE voicemail (ROWID INTEGER PRIMARY KEY, remote_uid INTEGER, date INTEGER, token TEXT, sender TEXT,"
                      " callback_num TEXT, duration INTEGER, expiration INTEGER, trashed_date INTEGER, flags INTEGER);")
    unix = lambda minutes: int((start + timedelta(minutes=minutes)).timestamp())  # noqa: E731
    con.executemany("INSERT INTO voicemail VALUES (?,?,?,?,?,?,?,?,?,?)", [
        (1, 1, unix(160), "t", "+994125550101", "+994125550101", 12, 0, 0, 0),
        (2, 2, unix(700), "t", "+994771112233", "+994771112233", 7, 0, 0, 0)])
    con.commit(); con.close()
    put("HomeDomain", "Library/Voicemail/voicemail.db", p.read_bytes()); p.unlink()
    tone = _tone_m4a()
    put("HomeDomain", "Library/Voicemail/1.amr", tone)  # voicemail 2's sound is deliberately missing

    # Voice Memos (CloudRecordings.db)
    p, con = db("memos", "CREATE TABLE ZCLOUDRECORDING (Z_PK INTEGER PRIMARY KEY, ZDATE REAL, ZDURATION REAL, ZCUSTOMLABEL TEXT,"
                         " ZENCRYPTEDTITLE TEXT, ZPATH TEXT);")
    con.executemany("INSERT INTO ZCLOUDRECORDING VALUES (?,?,?,?,?,?)", [
        (1, a(800), 1.5, "Lecture notes", None, "20261122 101500-AB12CD34.m4a"),
        (2, a(900), 1.5, None, "Song idea", "20261122 120000-EF56AB78.m4a")])
    con.commit(); con.close()
    vdom = "AppDomainGroup-group.com.apple.VoiceMemos.shared"
    put(vdom, "Recordings/CloudRecordings.db", p.read_bytes()); p.unlink()
    put(vdom, "Recordings/20261122 101500-AB12CD34.m4a", tone)
    put(vdom, "Recordings/20261122 120000-EF56AB78.m4a", tone)

    # Calendar
    p, con = db("cal", "CREATE TABLE Calendar (ROWID INTEGER PRIMARY KEY, title TEXT);"
                       "CREATE TABLE Location (ROWID INTEGER PRIMARY KEY, title TEXT);"
                       "CREATE TABLE CalendarItem (ROWID INTEGER PRIMARY KEY, summary TEXT, description TEXT, start_date REAL, end_date REAL,"
                       " all_day INTEGER, calendar_id INTEGER, location_id INTEGER, unique_identifier TEXT, entity_type INTEGER);"
                       "CREATE TABLE Recurrence (ROWID INTEGER PRIMARY KEY, owner_id INTEGER, frequency INTEGER, interval INTEGER, count INTEGER, end_date REAL);")
    con.executemany("INSERT INTO Calendar VALUES (?,?)", [(1, "Home"), (2, "Work")])
    con.execute("INSERT INTO Location VALUES (1, 'Caspian Logistics office, Baku')")
    day0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    t = lambda dt: (dt - APPLE_EPOCH).total_seconds()  # noqa: E731
    con.executemany("INSERT INTO CalendarItem VALUES (?,?,?,?,?,?,?,?,?,?)", [
        (1, "Team meeting", "Quarterly plan", t(day0.replace(hour=6)), t(day0.replace(hour=7)), 0, 2, 1, "evt-1", 2),
        (2, "Aysel's birthday", None, t(datetime(2027, 5, 12, tzinfo=timezone.utc)), t(datetime(2027, 5, 12, 23, 59, tzinfo=timezone.utc)), 1, 1, None, "evt-2", 2),
        (3, "Gym", None, t(day0.replace(hour=15)), t(day0.replace(hour=16)), 0, 1, None, "evt-3", 2),
        (4, "Old reminder", None, t(day0), t(day0), 0, 1, None, "rem-4", 3)])
    con.executemany("INSERT INTO Recurrence VALUES (?,?,?,?,?,?)", [(1, 2, 4, 1, None, None), (2, 3, 2, 1, 10, None)])
    con.commit(); con.close()
    put("HomeDomain", "Library/Calendar/Calendar.sqlitedb", p.read_bytes()); p.unlink()

    # Safari history + bookmarks
    p, con = db("hist", "CREATE TABLE history_items (id INTEGER PRIMARY KEY, url TEXT, visit_count INTEGER);"
                        "CREATE TABLE history_visits (id INTEGER PRIMARY KEY, history_item INTEGER, visit_time REAL, title TEXT);")
    con.executemany("INSERT INTO history_items VALUES (?,?,?)", [(1, "https://www.apple.com/iphone/", 3), (2, "https://en.wikipedia.org/wiki/Baku", 1)])
    con.executemany("INSERT INTO history_visits VALUES (?,?,?,?)", [(1, 1, a(15), "iPhone - Apple"), (2, 2, a(25), "Baku - Wikipedia"), (3, 1, a(35), "iPhone - Apple")])
    con.commit(); con.close()
    put("AppDomain-com.apple.mobilesafari", "Library/Safari/History.db", p.read_bytes()); p.unlink()
    p, con = db("bm", "CREATE TABLE bookmarks (id INTEGER PRIMARY KEY, special_id INTEGER, parent INTEGER, type INTEGER, title TEXT, url TEXT,"
                      " hidden INTEGER, order_index INTEGER);")
    con.executemany("INSERT INTO bookmarks VALUES (?,?,?,?,?,?,?,?)", [
        (0, 0, None, 1, "Root", None, 0, 0), (1, 1, 0, 1, "BookmarksBar", None, 0, 0), (2, 0, 1, 1, "Travel", None, 0, 0),
        (3, 0, 2, 0, "Flights to Istanbul", "https://example.com/flights", 0, 0), (4, 0, 1, 0, "News", "https://example.com/news", 0, 1),
        (5, 0, 1, 0, "Hidden thing", "https://example.com/hidden", 1, 2)])
    con.commit(); con.close()
    put("HomeDomain", "Library/Safari/Bookmarks.db", p.read_bytes()); p.unlink()

    # Reminders (iOS 13+ store)
    p, con = db("rem", "CREATE TABLE ZREMCDBASELIST (Z_PK INTEGER PRIMARY KEY, ZNAME TEXT);"
                       "CREATE TABLE ZREMCDREMINDER (Z_PK INTEGER PRIMARY KEY, ZTITLE TEXT, ZNOTES TEXT, ZCOMPLETED INTEGER, ZCOMPLETIONDATE REAL,"
                       " ZDUEDATE REAL, ZCREATIONDATE REAL, ZPRIORITY INTEGER, ZFLAGGED INTEGER, ZLIST INTEGER, ZMARKEDFORDELETION INTEGER);")
    con.executemany("INSERT INTO ZREMCDBASELIST VALUES (?,?)", [(1, "Home"), (2, "Work")])
    con.executemany("INSERT INTO ZREMCDREMINDER VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
        (1, "Pay electricity bill", None, 0, None, a(60 * 30), a(0), 1, 1, 1, 0),
        (2, "Send the quarterly report", "Include the Istanbul numbers", 0, None, a(60 * 50), a(5), 0, 0, 2, 0),
        (3, "Book dentist", None, 1, a(200), None, a(1), 0, 0, 1, 0),
        (4, "Removed reminder", None, 0, None, None, a(2), 0, 0, 1, 1)])
    con.commit(); con.close()
    put("AppDomainGroup-group.com.apple.reminders", "Container_v1/Stores/Data-6A1B2C3D.sqlite", p.read_bytes()); p.unlink()

    # other chat apps (raw data only)
    p, con = db("viber", "CREATE TABLE ZCONVERSATION (Z_PK INTEGER PRIMARY KEY, ZNAME TEXT);"
                         "CREATE TABLE ZVIBERMESSAGE (Z_PK INTEGER PRIMARY KEY, ZTEXT TEXT, ZDATE REAL, ZCONVERSATION INTEGER, ZISOUTGOING INTEGER);")
    con.executemany("INSERT INTO ZCONVERSATION VALUES (?,?)", [(1, "Mum"), (2, "Football team")])
    con.executemany("INSERT INTO ZVIBERMESSAGE VALUES (?,?,?,?,?)", [
        (1, "Hi from Viber", a(1000), 1, 0), (2, "Did you eat?", a(1001), 1, 0), (3, "Yes, plov at Aysel's", a(1003), 1, 1),
        (4, "Training moved to 7pm", a(1100), 2, 0), (5, None, a(1101), 2, 0)])
    con.commit(); con.close()
    put("AppDomainGroup-group.viber.share.container", "com.viber/database/Contacts.data", p.read_bytes()); p.unlink()
    put("AppDomain-com.viber", "Library/Preferences/com.viber.plist", plistlib.dumps({"lastLaunch": "2026-11-20"}))
    put("AppDomainGroup-group.ph.telegra.Telegraph", "telegram-data/account-1/postbox/db/db_sqlite", b"SQLite format 3\x00" + b"\x00" * 200)
    # "Messenger Pro" (a made-up app): its own folders, plus one folder it shares with "Photo Studio", which a move leaves alone
    put("AppDomain-com.example.messenger", "Library/Preferences/com.example.messenger.plist", plistlib.dumps({"lastLaunch": "2026-11-21"}))
    put("AppDomainGroup-group.com.example.messenger", "Library/Application Support/chats.sqlite", b"SQLite format 3\x00" + b"\x00" * 200)
    put("AppDomainGroup-group.com.example.family", "shared/albums.json", b'{"albums": ["Summer"]}')

    # WeChat: one table per conversation, Unix seconds, Des 0 = sent by me
    unix_s = lambda minutes: int((start + timedelta(minutes=minutes)).timestamp())  # noqa: E731
    p, con = db("wechat", "CREATE TABLE Chat_5f2b8e1a (MesLocalID INTEGER PRIMARY KEY, CreateTime INTEGER, Message TEXT, Des INTEGER, Type INTEGER);"
                          "CREATE TABLE Chat_9c41d0aa (MesLocalID INTEGER PRIMARY KEY, CreateTime INTEGER, Message TEXT, Des INTEGER, Type INTEGER);")
    con.executemany("INSERT INTO Chat_5f2b8e1a VALUES (?,?,?,?,1)", [(1, unix_s(1200), "Ni hao! Is the shipment ready?", 1), (2, unix_s(1205), "Yes, leaving Friday", 0)])
    con.executemany("INSERT INTO Chat_9c41d0aa VALUES (?,?,?,?,1)", [(1, unix_s(1300), "Invoice attached", 1)])
    con.commit(); con.close()
    put("AppDomain-com.tencent.xin", "Documents/a1b2c3d4e5f60718293a4b5c6d7e8f90/DB/MM.sqlite", p.read_bytes()); p.unlink()

    # Photos library index with locations
    p, con = db("photos", "CREATE TABLE ZASSET (Z_PK INTEGER PRIMARY KEY, ZFILENAME TEXT, ZDIRECTORY TEXT, ZDATECREATED REAL,"
                          " ZLATITUDE REAL, ZLONGITUDE REAL, ZTRASHEDSTATE INTEGER);")
    con.executemany("INSERT INTO ZASSET VALUES (?,?,?,?,?,?,?)", [
        (1, "IMG_4001.HEIC", "DCIM/100APPLE", a(100), 40.37767, 49.84326, 0),     # Baku boulevard
        (2, "IMG_4002.HEIC", "DCIM/100APPLE", a(2000), 41.00823, 28.97836, 0),    # Istanbul
        (3, "IMG_4003.PNG", "DCIM/100APPLE", a(2100), -180.0, -180.0, 0),         # screenshot: no location
        (4, "IMG_4004.HEIC", "DCIM/100APPLE", a(2200), 40.4, 49.9, 1)])           # in Recently Deleted
    con.commit(); con.close()
    put("CameraRollDomain", "Media/PhotoData/Photos.sqlite", p.read_bytes()); p.unlink()

    # Health (in real life only in encrypted backups): steps, distance, energy, heart rate
    p, con = db("health", "CREATE TABLE samples (data_id INTEGER PRIMARY KEY, start_date REAL, end_date REAL, data_type INTEGER);"
                          "CREATE TABLE quantity_samples (data_id INTEGER PRIMARY KEY, quantity REAL);")
    day1, day2 = datetime(2026, 11, 20, 9, tzinfo=timezone.utc), datetime(2026, 11, 21, 9, tzinfo=timezone.utc)
    hs = [(day1, 7, 1200), (day1, 7, 800), (day1, 7, 3000), (day1, 8, 3500.0), (day1, 10, 120.0), (day1, 10, 80.0), (day1, 12, 6),
          (day1, 5, 72), (day1, 5, 80), (day1, 5, 65), (day2, 7, 5000), (day2, 5, 70)]
    for i, (d, t, q) in enumerate(hs, 1):
        secs2001 = (d - APPLE_EPOCH).total_seconds() + i * 60
        con.execute("INSERT INTO samples VALUES (?,?,?,?)", (i, secs2001, secs2001 + 60, t))
        con.execute("INSERT INTO quantity_samples VALUES (?,?)", (i, q))
    con.commit(); con.close()
    put("HealthDomain", "Health/healthdb_secure.sqlite", p.read_bytes()); p.unlink()


# ---------------------------------------------------------------- pretend device
class DemoDevices:
    """Same interface as DeviceManager, backed by sample data."""

    APPS = [
        ("Messenger Pro", "com.example.messenger", "24.3", 412, 2310), ("Maps Plus", "com.example.maps", "6.1", 188, 96),
        ("Photo Studio", "com.example.photostudio", "3.8", 256, 731), ("Banking", "com.example.bank", "12.0", 143, 58),
        ("Music Stream", "com.example.music", "9.2", 221, 4120), ("Podcasts Daily", "com.example.podcasts", "2.4", 77, 1240),
        ("Docs Reader", "com.example.docs", "1.9", 34, 12), ("Translate Now", "com.example.translate", "5.5", 96, 310),
        ("Fitness Log", "com.example.fitness", "7.0", 120, 88), ("Weather Today", "com.example.weather", "4.4", 61, 23),
        ("Video Call", "com.example.videocall", "11.2", 301, 450), ("Shopping", "com.example.shop", "20.1", 198, 640),
        ("WhatsApp", "net.whatsapp.WhatsApp", "25.30", 180, 900),
        ("Viber", "com.viber", "24.9", 210, 640), ("Telegram", "ph.telegra.Telegraph", "11.3", 160, 1900),
    ]
    GROUPS = {"net.whatsapp.WhatsApp": ["group.net.whatsapp.WhatsApp.shared"], "com.viber": ["group.viber.share.container"],
              "ph.telegra.Telegraph": ["group.ph.telegra.Telegraph"],
              "com.example.messenger": ["group.com.example.messenger", "group.com.example.family"],
              "com.example.photostudio": ["group.com.example.family"]}
    COLORS = [(31, 122, 140), (225, 125, 60), (88, 86, 214), (52, 168, 83), (219, 68, 85), (255, 179, 0), (0, 150, 136), (121, 85, 72)]

    def __init__(self) -> None:
        self.photo_dir = paths.APP_SUPPORT / "demo-photos"
        if not self.photo_dir.exists():
            self._make_photos()
        self.trusted: set[str] = set()
        self.wifi: dict[str, bool] = {}

    @property
    def paired(self) -> bool:  # kept for older tests: "the first demo phone trusts this Mac"
        return DEMO_UDID in self.trusted

    @paired.setter
    def paired(self, value: bool) -> None:
        (self.trusted.add if value else self.trusted.discard)(DEMO_UDID)

    def _make_photos(self) -> None:
        rnd = random.Random(7)
        for folder in ("100APPLE", "101APPLE"):
            d = self.photo_dir / folder
            d.mkdir(parents=True, exist_ok=True)
            for n in range(1, 19):
                num = n + (0 if folder == "100APPLE" else 18)
                color = rnd.choice(self.COLORS)
                name = f"IMG_{4000 + num:04d}"
                (d / f"{name}.JPG").write_bytes(_jpeg(color, f"{name} · sample photo"))
                if num % 6 == 0:  # some videos (stand-in bytes; the UI shows a video tile)
                    (d / f"IMG_{4100 + num:04d}.MOV").write_bytes(b"\x00" * 2048)

    async def list_devices(self) -> list[dict[str, Any]]:
        return [{"udid": u, "connection": "USB", "name": p["name"], "model": p["model"], "product_type": p["product_type"],
                 "ios": p["ios"], "state": "ready" if u in self.trusted else "needs_trust"} for u, p in DEMO_PHONES.items()]

    def _check(self, udid: str) -> None:
        if udid not in DEMO_PHONES:
            raise UserFacingError("No iPhone found. Connect it with a cable and unlock it.")
        if udid not in self.trusted:
            raise UserFacingError(f"This {system.PC} is not trusted by the iPhone yet. Click Trust this {system.PC} first.")

    async def pair(self, job: Job, udid: str) -> dict[str, Any]:
        job.update(detail="On your iPhone, tap Trust and enter your passcode.")
        await asyncio.sleep(2.5)
        self.trusted.add(udid)
        return {"paired": True, "name": DEMO_PHONES.get(udid, {}).get("name")}

    async def app_groups(self, udid: str) -> dict[str, Optional[list[str]]]:
        return {b: list(g) for b, g in self.GROUPS.items()}

    async def wifi_setting(self, udid: str) -> dict[str, Any]:
        return {"enabled": self.wifi.get(udid, False)}

    async def set_wifi_setting(self, udid: str, enabled: bool) -> dict[str, Any]:
        self.wifi[udid] = bool(enabled)
        return await self.wifi_setting(udid)

    async def info(self, udid: str) -> dict[str, Any]:
        self._check(udid)
        p = DEMO_PHONES[udid]
        first = udid == DEMO_UDID
        return {"udid": udid, "name": p["name"], "model": p["model"], "product_type": p["product_type"], "ios": p["ios"],
                "build": p["build"], "serial": "DEMO123456" if first else "DEMO654321", "phone_number": "+994 50 000 00 00" if first else None,
                "color": "1", "region": "AZ/A", "imei": "350000000000000", "wifi_mac": "aa:bb:cc:dd:ee:ff",
                "storage": {"total_gb": p["total"], "free_gb": p["free"], "used_gb": p["used"], "free_pct": round(100 * p["free"] / p["total"])},
                "battery": {"level": 64 if first else 91, "charging": first, "health_pct": 86 if first else 100, "cycles": 412 if first else 3},
                "backup_encryption": False}

    async def apps(self, udid: str) -> list[dict[str, Any]]:
        self._check(udid)
        if udid == DEMO_UDID_2:  # the new phone: a few apps installed, none set up yet
            fresh = [("WhatsApp", "net.whatsapp.WhatsApp", "25.30", 180), ("Viber", "com.viber", "24.9", 210),
                     ("Telegram", "ph.telegra.Telegraph", "11.3", 160), ("Messenger Pro", "com.example.messenger", "24.3", 412)]
            return [{"bundle_id": b, "name": n, "version": v, "app_bytes": a * 1_000_000, "data_bytes": 2_000_000,
                     "total_bytes": a * 1_000_000 + 2_000_000, "file_sharing": False} for n, b, v, a in fresh]
        out = [{"bundle_id": b, "name": n, "version": v, "app_bytes": a * 1_000_000, "data_bytes": d * 1_000_000,
                "total_bytes": (a + d) * 1_000_000, "file_sharing": b == "com.example.docs"} for n, b, v, a, d in self.APPS]
        return sorted(out, key=lambda x: x["total_bytes"], reverse=True)

    async def app_icon(self, udid: str, bundle_id: str) -> Optional[bytes]:
        from PIL import Image, ImageDraw, ImageFont

        name = next((n for n, b, *_ in self.APPS if b == bundle_id), "?")
        color = self.COLORS[sum(map(ord, bundle_id)) % len(self.COLORS)]
        img = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, 119, 119), radius=28, fill=color)
        try:
            font = ImageFont.load_default(size=46)
        except TypeError:  # older Pillow: small built-in font
            font = ImageFont.load_default()
        d.text((60, 62), name[:2], fill=(255, 255, 255), font=font, anchor="mm")
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()

    async def photos(self, udid: str) -> list[dict[str, Any]]:
        self._check(udid)
        if udid == DEMO_UDID_2:
            return []
        items = []
        for p in sorted(self.photo_dir.glob("*/*"), reverse=True):
            kind = "video" if p.suffix.upper() == ".MOV" else "photo"
            items.append({"id": f"{p.parent.name}/{p.name}", "name": p.name, "folder": p.parent.name, "kind": kind,
                          "live_motion": False, "live_companion": None})
        items.sort(key=lambda i: (i["folder"], i["name"]), reverse=True)
        now = datetime.now().astimezone()
        for n, i in enumerate(items):  # taken every few days, newest first: the page shows month headings
            i["date"] = (now - timedelta(days=3 * n, hours=n % 7)).isoformat()
        return items

    def _local(self, photo_id: str) -> Path:
        p = (self.photo_dir / photo_id).resolve()
        if self.photo_dir.resolve() not in p.parents or not p.exists():
            raise UserFacingError("That photo is no longer on the iPhone. Refresh the list.")
        return p

    async def thumbnail(self, udid: str, photo_id: str) -> Optional[bytes]:
        p = self._local(photo_id)
        return p.read_bytes() if p.suffix.upper() != ".MOV" else None

    async def export_photos(self, job: Job, udid: str, ids: list[str], dest: Path, convert_heic: bool, include_live: bool) -> dict[str, Any]:
        dest.mkdir(parents=True, exist_ok=True)
        for n, pid in enumerate(ids, 1):
            src = self._local(pid)
            job.update(progress=100 * (n - 1) / max(1, len(ids)), detail=f"Copying {src.name} ({n} of {len(ids)})")
            target = dest / src.name
            i = 2
            while target.exists():
                target = dest / f"{src.stem} ({i}){src.suffix}"
                i += 1
            shutil.copy2(src, target)
            await asyncio.sleep(0.15)
        return {"count": len(ids), "folder": str(dest), "converted": 0}

    async def demo_backup(self, job: Job, udid: str, root: Optional[Path] = None, span=(0, 100), label: str = "Backing up") -> dict[str, Any]:
        self._check(udid)
        lo, hi = span
        for pct in range(0, 101, 5):
            job.update(progress=lo + (hi - lo) * pct / 100, detail=f"{label}… {pct}%")
            await asyncio.sleep(0.08)
        from . import backups, settings

        root = root or settings.backup_root()
        backups.check_location(root)
        folder = make_sample_backup(root, udid, DEMO_PHONES[udid]["name"])
        if udid == DEMO_UDID_2:  # the new phone has no WhatsApp chats yet
            _strip_whatsapp(folder)
        return {"folder": str(folder), "encrypted": False, "location": backups.describe_location(root)["name"]}

    async def demo_transfer(self, job: Job, source: str, target: str, mode: str, password: str = "",
                            app: Optional[str] = None) -> dict[str, Any]:
        """Runs the real checks and the real app-data merge on sample backups; only the restore onto the phone is pretend."""
        from . import settings, transfer

        check = await transfer.preflight(self, source, target, mode, app)
        if not check["ok"]:
            raise UserFacingError(next(c["text"] for c in check["checks"] if c["level"] == "error"))
        root = settings.backup_root()
        s_name, t_name = DEMO_PHONES[source]["name"], DEMO_PHONES[target]["name"]
        if mode == "everything":
            await self.demo_backup(job, target, root, (0, 25), f"Safety backup of {t_name}")
            await self.demo_backup(job, source, root, (25, 60), f"Backing up {s_name}")
            await _pretend_restore(job, (60, 100), f"Copying everything onto {t_name}")
            return {"mode": mode, "source": s_name, "target": t_name, "safety_backup": str(root / target),
                    "next": f"{t_name} restarts and then downloads its apps from the App Store. Keep it on Wi-Fi."}
        bundle, label, plan, sign_in = transfer.app_move(check, mode)
        await self.demo_backup(job, source, root, (0, 30), f"Backing up {s_name}")
        transfer.check_source(root / source, bundle, plan, label)
        await self.demo_backup(job, target, root, (30, 60), f"Safety backup of {t_name}")
        work_root = root / transfer.WORK_FOLDER
        transfer._clone_backup(root / target, work_root / target)
        try:
            merged = transfer.merge_app_data(root / source, work_root / target, bundle, plan, label)
            await _pretend_restore(job, (65, 100), f"Moving {label} onto {t_name}")
        finally:
            shutil.rmtree(work_root, ignore_errors=True)
        return {"mode": mode, "source": s_name, "target": t_name, "safety_backup": str(root / target), "files": merged["files_copied"],
                "next": sign_in}

    def _docs(self) -> Path:
        d = paths.APP_SUPPORT / "demo-app-docs"
        if not d.exists():
            (d / "Documents" / "Contracts").mkdir(parents=True)
            (d / "Documents" / "Trip notes.txt").write_text("Flights: GYD → IST, 08:40\nHotel: Pera Palace\n", encoding="utf-8")
            (d / "Documents" / "Contracts" / "Lease 2026.pdf").write_bytes(b"%PDF-1.4\n% sample\n" + b"0" * 4000)
            (d / "Documents" / "Scan 001.jpg").write_bytes(_jpeg((60, 90, 150), "Scanned page"))
        return d

    def _app_path(self, bundle_id: str, path: str) -> Path:
        from .device import _safe_app_path

        self._check(DEMO_UDID)
        if bundle_id != "com.example.docs":
            raise UserFacingError("This app does not share files with computers.")
        return self._docs() / _safe_app_path(path).lstrip("/")

    async def app_files(self, udid: str, bundle_id: str, path: str = "/Documents") -> list[dict[str, Any]]:
        base = self._app_path(bundle_id, path)
        out = []
        for p in sorted(base.iterdir()):
            st = p.stat()
            out.append({"name": p.name, "path": "/" + str(p.relative_to(self._docs())), "dir": p.is_dir(),
                        "size": None if p.is_dir() else st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat()})
        return sorted(out, key=lambda e: (not e["dir"], e["name"].lower()))

    async def save_app_file(self, udid: str, bundle_id: str, path: str, dest: Path) -> Path:
        src = self._app_path(bundle_id, path)
        if src.is_dir():
            raise UserFacingError("Choose a file, not a folder.")
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / src.name
        shutil.copy2(src, target)
        return target

    async def storage(self, udid: str) -> dict[str, Any]:
        from .device import breakdown_from

        return breakdown_from((await self.info(udid))["storage"], await self.apps(udid), {"PhotoUsage": 41_300_000_000, "MediaCacheUsed": 6_200_000_000})

    MUSIC = [("Rast", "Azerbaijani Mugham Trio", "Baku Evenings", 6_100_000), ("Sari Gelin", "Caspian Strings", "Old Songs", 4_800_000),
             ("Morning Tea", "Lena K.", "Kitchen Radio", 3_900_000), ("Night Ferry", "Lena K.", "Kitchen Radio", 5_200_000)]
    BOOKS = [("Ali and Nino", "Kurban Said", "epub"), ("Boarding pass – Istanbul", "", "pdf")]

    async def music(self, udid: str) -> list[dict[str, Any]]:
        self._check(udid)
        return [{"id": str(i), "title": t, "artist": a, "album": al, "size": sz, "path": f"/iTunes_Control/Music/F0{i}/TRK{i}.m4a"}
                for i, (t, a, al, sz) in enumerate(self.MUSIC, 1)] if udid == DEMO_UDID else []

    async def books(self, udid: str) -> list[dict[str, Any]]:
        self._check(udid)
        return [{"id": f"/Books/{i}.{k}", "title": t, "author": a, "kind": k, "path": f"/Books/{i}.{k}"}
                for i, (t, a, k) in enumerate(self.BOOKS, 1)] if udid == DEMO_UDID else []

    async def copy_media(self, job: Job, udid: str, kind: str, ids: list[str], dest: Path) -> dict[str, Any]:
        items = [i for i in await (self.music(udid) if kind == "music" else self.books(udid)) if i["id"] in set(ids)]
        if not items:
            raise UserFacingError("Select at least one item.")
        dest.mkdir(parents=True, exist_ok=True)
        for n, it in enumerate(items, 1):
            job.update(progress=100 * (n - 1) / len(items), detail=f"Copying {it['title']} ({n} of {len(items)})")
            ext = ".m4a" if kind == "music" else "." + it["kind"]
            name = f"{it['artist']} - {it['title']}{ext}" if kind == "music" else f"{it['title']}{ext}"
            (dest / name).write_bytes(_tone_m4a(0.5) if kind == "music" else b"%PDF-1.4 sample" if ext == ".pdf" else b"PK sample epub")
            await asyncio.sleep(0.1)
        return {"count": len(items), "folder": str(dest)}

    async def forget(self, udid: str) -> None:
        return None

    async def close_all(self) -> None:
        return None


async def _pretend_restore(job: Job, span, label: str) -> None:
    lo, hi = span
    job.cancellable = False  # like a real restore: it can't be stopped
    for pct in range(0, 101, 5):
        job.update(progress=lo + (hi - lo) * pct / 100, detail=f"{label}… {pct}% (demo: the phone is not changed)")
        await asyncio.sleep(0.08)


def _strip_whatsapp(folder: Path) -> None:
    """Make a sample backup look like a phone where WhatsApp was just installed (no chats)."""
    man = sqlite3.connect(folder / "Manifest.db")
    try:
        for (fid,) in man.execute("SELECT fileID FROM Files WHERE domain LIKE '%whatsapp%'").fetchall():
            (folder / fid[:2] / fid).unlink(missing_ok=True)
        man.execute("DELETE FROM Files WHERE domain LIKE '%whatsapp%'")
        man.commit()
    finally:
        man.close()


def heic_available() -> bool:
    return system.heic_supported()
