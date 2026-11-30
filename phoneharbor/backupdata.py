"""Everything else in a backup: contacts, calls, notes, voicemail, Voice Memos, calendar, Safari,
plus Expert mode (browse every file) and "Export everything" (a browsable iPhone archive).

All readers are defensive: iOS renames columns between versions, so each reader checks what is
there and reports "not in this backup" instead of failing.
"""
from __future__ import annotations

import csv
import gzip
import html
import logging
import plistlib
import re
import shutil
import sqlite3
import threading
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from . import paths, system
from .errors import UserFacingError
from .jobs import Job
from .messages import (
    _CSS,
    _link,
    BackupReader,
    _load_plist,
    apple_time,
    handle_key,
    open_chat_session,
    safe_name,
)

log = logging.getLogger(__name__)

# Where each kind of data lives in a backup; the first candidate that exists wins.
SOURCES: dict[str, list[tuple[str, str]]] = {
    "contacts": [("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb")],
    "calls": [("HomeDomain", "Library/CallHistoryDB/CallHistory.storedata")],
    "notes": [("AppDomainGroup-group.com.apple.notes", "NoteStore.sqlite"), ("HomeDomain", "Library/Notes/notes.sqlite")],
    "voicemail": [("HomeDomain", "Library/Voicemail/voicemail.db")],
    "voicememos": [
        ("AppDomainGroup-group.com.apple.VoiceMemos.shared", "Recordings/CloudRecordings.db"),
        ("MediaDomain", "Media/Recordings/Recordings.db"),
    ],
    "calendar": [("HomeDomain", "Library/Calendar/Calendar.sqlitedb")],
    "safari_history": [("AppDomain-com.apple.mobilesafari", "Library/Safari/History.db"), ("HomeDomain", "Library/Safari/History.db")],
    "safari_bookmarks": [("HomeDomain", "Library/Safari/Bookmarks.db"), ("AppDomain-com.apple.mobilesafari", "Library/Safari/Bookmarks.db")],
    "places": [("CameraRollDomain", "Media/PhotoData/Photos.sqlite")],
    "health": [("HealthDomain", "Health/healthdb_secure.sqlite")],
}
KIND_LABELS = {
    "contacts": "Contacts", "calls": "Call history", "notes": "Notes", "voicemail": "Voicemail",
    "voicememos": "Voice Memos", "calendar": "Calendar", "safari_history": "Safari history",
    "safari_bookmarks": "Safari bookmarks", "reminders": "Reminders", "places": "Places", "health": "Health",
}
# HealthKit quantity types (raw values) PhoneExport summarises per day
HEALTH_TYPES = {7: "steps", 8: "distance", 10: "active_energy", 12: "flights", 5: "heart_rate"}
REMINDERS_DOMAIN = "AppDomainGroup-group.com.apple.reminders"
UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


# ---------------------------------------------------------------- small helpers
def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _unix_time(v: Any) -> Optional[datetime]:
    try:
        return system.to_local(UNIX_EPOCH + timedelta(seconds=float(v))) if v else None
    except (TypeError, ValueError, OverflowError):
        return None


def _label(raw: Optional[str]) -> str:
    """'_$!<Mobile>!$_' -> 'Mobile'."""
    if not raw:
        return ""
    m = re.match(r"_\$!<(.+)>!\$_", raw)
    return m.group(1) if m else raw


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return str(v)


def _cols(db: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
    except sqlite3.DatabaseError:
        return set()


def _pick(cols: set[str], *names: str) -> Optional[str]:
    return next((n for n in names if n in cols), None)


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7


def _pb_fields(buf: bytes):
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(buf, i)
        elif wire == 1:
            value, i = buf[i:i + 8], i + 8
        elif wire == 2:
            n, i = _varint(buf, i)
            value, i = buf[i:i + n], i + n
        elif wire == 5:
            value, i = buf[i:i + 4], i + 4
        else:
            raise ValueError("unsupported protobuf wire type")
        yield field, wire, value


def note_text_from_blob(blob: Optional[bytes]) -> Optional[str]:
    """Apple Notes keeps the body as gzip'd protobuf: document(2) > note(3) > text(2)."""
    if not blob:
        return None
    try:
        raw = zlib.decompress(blob, 16 + zlib.MAX_WBITS) if blob[:2] == b"\x1f\x8b" else zlib.decompress(blob)
    except zlib.error:
        try:
            raw = gzip.decompress(blob)
        except Exception:  # noqa: BLE001
            return None
    try:
        node = raw
        for wanted in (2, 3, 2):
            node = next(v for f, w, v in _pb_fields(node) if f == wanted and w == 2)
        return node.decode("utf-8", "replace").replace("\ufffc", "[attachment]")
    except (StopIteration, ValueError, IndexError):
        return None


_ICON_CACHE: dict[str, tuple[str, str, str]] = {}
SECTION_ICONS = {
    "Contacts": "contacts", "Call history": "calls", "Notes": "notes", "Voicemail": "voicemail", "Voice Memos": "voicememos",
    "Calendar": "calendar", "Safari history": "safari_history", "Safari bookmarks": "safari_bookmarks",
    "Messages": "messages", "WhatsApp": "whatsapp", "WhatsApp Business": "whatsapp", "Reminders": "reminders",
    "Places": "places", "Health": "health",
}


def icon_svg(name: str, size: int = 40) -> str:
    """The app's own icon tiles (defined once in static/icons.js) as inline SVG for exported pages."""
    if not _ICON_CACHE:
        src = (Path(__file__).parent / "static" / "icons.js").read_text(encoding="utf-8")
        for key, a, b, d in re.findall(r'(\w+): \{ g: \["(#[0-9a-fA-F]+)", "(#[0-9a-fA-F]+)"\], d: \'(.*?)\' \}', src):
            _ICON_CACHE[key] = (a, b, d)
    a, b, d = _ICON_CACHE.get(name, _ICON_CACHE.get("files", ("#94a3b8", "#334155", "")))
    gid = f"g{name}{size}"
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" style="flex:none;filter:drop-shadow(0 1px 2px rgba(0,0,0,.2))">'
            f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient></defs>'
            f'<rect width="24" height="24" rx="6.6" fill="url(#{gid})"/><rect x=".5" y=".5" width="23" height="11" rx="6" fill="#fff" opacity=".13"/>'
            f'<g fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" transform="translate(1.2 1.2) scale(.9)">{d}</g></svg>')


def _page(title: str, subtitle: str, body: str, icon: Optional[str] = None) -> str:
    head_icon = icon_svg(icon or SECTION_ICONS.get(title, "data"), 46)
    return (
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
        f"<title>{html.escape(title)}</title><style>{_CSS}"
        "header{display:flex;gap:14px;align-items:center;background:linear-gradient(135deg,#0e7490,#1e3a8a);color:#fff;border:0;padding:20px 28px}"
        "header p{color:#dbeafe}header h1{font-size:22px}"
        ".wide{max-width:1100px} .note{background:#fff;border-radius:12px;padding:14px 18px;margin:12px 0;white-space:pre-wrap}"
        ".note h3{margin:0 0 4px}.note .m{color:#5b6773;font-size:12px;margin-bottom:8px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}"
        ".tile{display:flex;gap:14px;align-items:center;background:#fff;border-radius:16px;padding:16px 18px;text-decoration:none;color:inherit;"
        "border:1px solid #e3e6ea;box-shadow:0 1px 2px rgba(16,24,32,.05),0 6px 18px rgba(16,24,32,.06);transition:transform .12s}"
        "a.tile:hover{transform:translateY(-2px)}.tile b{font-size:16px}.tile span{display:block;color:#5b6773;margin-top:2px}</style>"
        f"<header>{head_icon}<div><h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p></div></header><main class=wide>{body}</main>"
    )


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    th = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    trs = "".join("<tr>" + "".join(f"<td>{html.escape(_text(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{th}</tr>{trs}</table>"


def _csv(path: Path, headers: list[str], rows: list[list[Any]]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows([[_text(c) for c in r] for r in rows])


def _fmt(iso: Optional[str], with_time: bool = True) -> str:
    if not iso:
        return ""
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is not None:
        dt = system.to_local(dt)  # show in the computer's own time zone
    return dt.strftime("%Y-%m-%d %H:%M") if with_time else dt.strftime("%Y-%m-%d")


def _vescape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")


# ---------------------------------------------------------------- session
class DataSession:
    """An opened backup: read its data, browse its files, export it."""

    kind = "data"

    def __init__(self, backup_folder: Path, password: Optional[str] = None) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.folder = backup_folder
        self.password = password  # kept in memory only, so Export everything can reuse the unlocked backup
        self.workdir = paths.WORK / self.id
        try:
            self.reader = BackupReader(backup_folder, self.workdir, password)
        except BaseException:
            shutil.rmtree(self.workdir, ignore_errors=True)
            raise
        info = _load_plist(backup_folder / "Info.plist")
        self.device_name = info.get("Device Name") or backup_folder.name
        self.model = info.get("Product Type")
        self.ios = info.get("Product Version")
        last = info.get("Last Backup Date")
        if isinstance(last, datetime) and last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)  # Apple stores this in UTC without saying so
        self.backup_date = last.isoformat() if isinstance(last, datetime) else None
        self._lock = threading.RLock()
        self._dbs: dict[str, Optional[sqlite3.Connection]] = {}
        self._where: dict[str, tuple[str, str]] = {}
        self._contact_names: Optional[dict[str, str]] = None

    # ------------------------------------------------------------ plumbing
    def _db(self, kind: str) -> Optional[sqlite3.Connection]:
        with self._lock:
            if kind in self._dbs:
                return self._dbs[kind]
            conn = None
            for domain, rel in SOURCES[kind]:
                target = self.workdir / f"{kind}.sqlite"
                try:
                    if self.reader.extract(domain, rel, target):
                        conn = sqlite3.connect(system.ro_uri(target), uri=True, check_same_thread=False)
                        conn.row_factory = sqlite3.Row
                        self._where[kind] = (domain, rel)
                        break
                except Exception as exc:  # noqa: BLE001
                    log.info("%s not readable from %s/%s: %s", kind, domain, rel, exc)
            self._dbs[kind] = conn
            return conn

    def names(self) -> dict[str, str]:
        if self._contact_names is None:
            names: dict[str, str] = {}
            for c in self.contacts():
                for _, value in c["phones"] + c["emails"]:
                    names.setdefault(handle_key(value), c["name"])
            self._contact_names = names
        return self._contact_names

    def who(self, handle: Optional[str]) -> str:
        if not handle:
            return "Unknown"
        return self.names().get(handle_key(handle), handle)

    def summary(self) -> dict[str, Any]:
        counts: dict[str, Optional[int]] = {}
        for kind, fn in self.readers().items():
            try:
                counts[kind] = len(fn())
            except Exception as exc:  # noqa: BLE001
                log.info("summary for %s failed: %s", kind, exc)
                counts[kind] = None
        return {"device": self.device_name, "ios": self.ios, "backup_date": self.backup_date,
                "encrypted": self.reader.encrypted, "counts": counts}

    def readers(self) -> dict[str, Callable[[], list[dict[str, Any]]]]:
        return {"contacts": self.contacts, "calls": self.calls, "notes": self.notes, "voicemail": self.voicemail,
                "voicememos": self.voicememos, "calendar": self.calendar, "reminders": self.reminders,
                "safari_history": self.safari_history, "safari_bookmarks": self.safari_bookmarks,
                "places": self.places, "health": self.health}

    # ------------------------------------------------------------ contacts
    def contacts(self) -> list[dict[str, Any]]:
        db = self._db("contacts")
        if db is None:
            return []
        with self._lock:
            pc = _cols(db, "ABPerson")
            want = ["First", "Middle", "Last", "Organization", "Department", "JobTitle", "Nickname", "Note", "Birthday"]
            sel = ", ".join(f"{c}" if c in pc else f"NULL AS {c}" for c in want)
            people = db.execute(f"SELECT ROWID AS id, {sel} FROM ABPerson").fetchall()
            mc = _cols(db, "ABMultiValue")
            has_labels = bool(_cols(db, "ABMultiValueLabel")) and "label" in mc
            uid = "mv.UID" if "UID" in mc else "mv.ROWID"
            values = db.execute(
                f"SELECT mv.record_id AS rid, mv.property AS prop, {uid} AS uid, "
                + ("l.value AS label, " if has_labels else "NULL AS label, ")
                + "mv.value AS value FROM ABMultiValue mv "
                + ("LEFT JOIN ABMultiValueLabel l ON l.ROWID = mv.label" if has_labels else "")
            ).fetchall()
            parts: dict[int, dict[str, str]] = {}
            if _cols(db, "ABMultiValueEntry") and _cols(db, "ABMultiValueEntryKey"):
                for r in db.execute(
                    "SELECT e.parent_id AS pid, k.value AS key, e.value AS value FROM ABMultiValueEntry e "
                    "JOIN ABMultiValueEntryKey k ON k.ROWID = e.key"
                ):
                    parts.setdefault(r["pid"], {})[r["key"]] = _text(r["value"])
        by_person: dict[int, dict[str, list]] = {}
        for v in values:
            slot = by_person.setdefault(v["rid"], {"phones": [], "emails": [], "addresses": [], "urls": []})
            label = _label(_text(v["label"]))
            if v["prop"] == 3 and v["value"]:
                slot["phones"].append((label, _text(v["value"])))
            elif v["prop"] == 4 and v["value"]:
                slot["emails"].append((label, _text(v["value"])))
            elif v["prop"] == 22 and v["value"]:
                slot["urls"].append((label, _text(v["value"])))
            elif v["prop"] == 5:
                p = parts.get(v["uid"], {})
                if p:
                    slot["addresses"].append((label, {k: p.get(k, "") for k in ("Street", "City", "State", "ZIP", "Country")}))
        out = []
        for p in people:
            name = " ".join(x for x in (_text(p["First"]), _text(p["Middle"]), _text(p["Last"])) if x).strip()
            org = _text(p["Organization"])
            slot = by_person.get(p["id"], {"phones": [], "emails": [], "addresses": [], "urls": []})
            if not (name or org or slot["phones"] or slot["emails"]):
                continue
            bday = p["Birthday"]
            if bday not in (None, ""):
                try:
                    bday = apple_time(float(bday)).date().isoformat()
                except (TypeError, ValueError, AttributeError):
                    bday = _text(bday)[:10]
            out.append({
                "id": p["id"], "name": name or org, "first": _text(p["First"]), "last": _text(p["Last"]),
                "org": org, "title": _text(p["JobTitle"]), "nickname": _text(p["Nickname"]), "note": _text(p["Note"]),
                "birthday": bday or "", **slot,
            })
        out.sort(key=lambda c: c["name"].lower())
        return out

    # ------------------------------------------------------------ calls
    def calls(self) -> list[dict[str, Any]]:
        db = self._db("calls")
        if db is None:
            return []
        with self._lock:
            cc = _cols(db, "ZCALLRECORD")
            if not cc:
                return []
            sel = ", ".join(c if c in cc else f"NULL AS {c}" for c in
                            ("ZADDRESS", "ZDATE", "ZDURATION", "ZORIGINATED", "ZANSWERED", "ZCALLTYPE", "ZSERVICE_PROVIDER", "ZNAME"))
            rows = db.execute(f"SELECT Z_PK AS id, {sel} FROM ZCALLRECORD ORDER BY ZDATE DESC").fetchall()
        out = []
        for r in rows:
            number = _text(r["ZADDRESS"])
            provider = _text(r["ZSERVICE_PROVIDER"])
            if r["ZORIGINATED"]:
                direction = "Outgoing"
            elif r["ZANSWERED"]:
                direction = "Incoming"
            else:
                direction = "Missed"
            kind = {8: "FaceTime video", 16: "FaceTime audio"}.get(r["ZCALLTYPE"], "Phone")
            if provider and "telephony" not in provider.lower() and "facetime" not in provider.lower():
                kind = provider.split(".")[-1].replace("WhatsApp", "WhatsApp") or provider
            out.append({
                "id": r["id"], "time": _iso(apple_time(r["ZDATE"])), "who": self.who(number) if number else (_text(r["ZNAME"]) or "Unknown"),
                "number": number, "direction": direction, "type": kind,
                "duration_s": int(round(float(r["ZDURATION"] or 0))),
            })
        return out

    # ------------------------------------------------------------ notes
    def notes(self) -> list[dict[str, Any]]:
        db = self._db("notes")
        if db is None:
            return []
        domain, _ = self._where["notes"]
        with self._lock:
            if domain.startswith("AppDomainGroup"):
                return self._modern_notes(db)
            return self._legacy_notes(db)

    def _modern_notes(self, db: sqlite3.Connection) -> list[dict[str, Any]]:
        oc = _cols(db, "ZICCLOUDSYNCINGOBJECT")
        if not oc or "ZNOTEDATA" not in oc:
            return []
        title = _pick(oc, "ZTITLE1", "ZTITLE")
        created = _pick(oc, "ZCREATIONDATE3", "ZCREATIONDATE1", "ZCREATIONDATE")
        modified = _pick(oc, "ZMODIFICATIONDATE1", "ZMODIFICATIONDATE")
        locked = _pick(oc, "ZISPASSWORDPROTECTED")
        deleted = _pick(oc, "ZMARKEDFORDELETION")
        folders: dict[int, str] = {}
        if "ZTITLE2" in oc:
            folders = {r[0]: _text(r[1]) for r in db.execute("SELECT Z_PK, ZTITLE2 FROM ZICCLOUDSYNCINGOBJECT WHERE ZTITLE2 IS NOT NULL")}
        sql = (
            f"SELECT o.Z_PK AS id, {('o.' + title) if title else 'NULL'} AS title, "
            f"{('o.' + created) if created else 'NULL'} AS created, {('o.' + modified) if modified else 'NULL'} AS modified, "
            f"{'o.ZFOLDER' if 'ZFOLDER' in oc else 'NULL'} AS folder, {('o.' + locked) if locked else '0'} AS locked, "
            "n.ZDATA AS data FROM ZICCLOUDSYNCINGOBJECT o JOIN ZICNOTEDATA n ON n.Z_PK = o.ZNOTEDATA "
            f"WHERE o.ZNOTEDATA IS NOT NULL {('AND COALESCE(o.' + deleted + ', 0) = 0') if deleted else ''}"
        )
        out = []
        for r in db.execute(sql):
            is_locked = bool(r["locked"])
            body = "This note is locked. Open it on the iPhone to read it." if is_locked else (note_text_from_blob(r["data"]) or "")
            t = _text(r["title"]) or (body.split("\n", 1)[0][:80] if body else "Untitled")
            out.append({
                "id": r["id"], "title": t, "folder": folders.get(r["folder"], "Notes"), "locked": is_locked,
                "created": _iso(apple_time(r["created"])), "modified": _iso(apple_time(r["modified"])), "text": body,
            })
        out.sort(key=lambda n: n["modified"] or "", reverse=True)
        return out

    def _legacy_notes(self, db: sqlite3.Connection) -> list[dict[str, Any]]:
        if not _cols(db, "ZNOTE") or not _cols(db, "ZNOTEBODY"):
            return []
        out = []
        for r in db.execute(
            "SELECT n.Z_PK AS id, n.ZTITLE AS title, n.ZCREATIONDATE AS created, n.ZMODIFICATIONDATE AS modified, b.ZCONTENT AS body "
            "FROM ZNOTE n LEFT JOIN ZNOTEBODY b ON b.ZOWNER = n.Z_PK"
        ):
            text = html.unescape(re.sub(r"<br\s*/?>|</div>|</p>", "\n", _text(r["body"])))
            text = re.sub(r"<[^>]+>", "", text).strip()
            out.append({"id": r["id"], "title": _text(r["title"]) or "Untitled", "folder": "Notes", "locked": False,
                        "created": _iso(apple_time(r["created"])), "modified": _iso(apple_time(r["modified"])), "text": text})
        out.sort(key=lambda n: n["modified"] or "", reverse=True)
        return out

    # ------------------------------------------------------------ voicemail
    def voicemail(self) -> list[dict[str, Any]]:
        db = self._db("voicemail")
        if db is None:
            return []
        with self._lock:
            vc = _cols(db, "voicemail")
            if not vc:
                return []
            sel = ", ".join(c if c in vc else f"NULL AS {c}" for c in ("date", "sender", "callback_num", "duration", "trashed_date"))
            rows = db.execute(f"SELECT ROWID AS id, {sel} FROM voicemail ORDER BY date DESC").fetchall()
        return [{
            "id": r["id"], "time": _iso(_unix_time(r["date"])), "who": self.who(_text(r["sender"])) if r["sender"] else "Unknown",
            "number": _text(r["sender"]) or _text(r["callback_num"]), "duration_s": int(r["duration"] or 0),
            "deleted": bool(r["trashed_date"]), "audio": ("HomeDomain", f"Library/Voicemail/{r['id']}.amr"),
        } for r in rows]

    # ------------------------------------------------------------ voice memos
    def voicememos(self) -> list[dict[str, Any]]:
        db = self._db("voicememos")
        if db is None:
            return []
        domain, _ = self._where["voicememos"]
        with self._lock:
            table = "ZCLOUDRECORDING" if _cols(db, "ZCLOUDRECORDING") else "ZRECORDING"
            rc = _cols(db, table)
            if not rc or "ZPATH" not in rc:
                return []
            titles = [c for c in ("ZCUSTOMLABELFORSORTING", "ZCUSTOMLABEL", "ZENCRYPTEDTITLE") if c in rc]
            title = f"COALESCE({', '.join(titles)})" if len(titles) > 1 else (titles[0] if titles else "NULL")
            rows = db.execute(
                f"SELECT Z_PK AS id, ZDATE AS date, {'ZDURATION' if 'ZDURATION' in rc else 'NULL'} AS duration, "
                f"{title} AS title, ZPATH AS path FROM {table} ORDER BY ZDATE DESC"
            ).fetchall()
        out = []
        for r in rows:
            name = Path(_text(r["path"])).name
            rel = f"Recordings/{name}" if domain.startswith("AppDomainGroup") else f"Media/Recordings/{name}"
            when = apple_time(r["date"])
            out.append({"id": r["id"], "title": _text(r["title"]) or (when.strftime("Recording %Y-%m-%d %H:%M") if when else name),
                        "time": _iso(when), "duration_s": int(round(float(r["duration"] or 0))), "file": name, "audio": (domain, rel)})
        return out

    # ------------------------------------------------------------ calendar
    FREQ = {1: "DAILY", 2: "WEEKLY", 3: "MONTHLY", 4: "YEARLY"}

    def calendar(self) -> list[dict[str, Any]]:
        db = self._db("calendar")
        if db is None:
            return []
        with self._lock:
            ic = _cols(db, "CalendarItem")
            if not ic:
                return []
            cal_names = {r[0]: _text(r[1]) for r in db.execute("SELECT ROWID, title FROM Calendar")} if _cols(db, "Calendar") else {}
            places = {r[0]: _text(r[1]) for r in db.execute("SELECT ROWID, title FROM Location")} if _cols(db, "Location") else {}
            rec: dict[int, dict[str, Any]] = {}
            rcols = _cols(db, "Recurrence")
            if {"owner_id", "frequency"} <= rcols:
                for r in db.execute(
                    "SELECT owner_id, frequency, " + ", ".join(c if c in rcols else f"NULL AS {c}" for c in ("interval", "count", "end_date"))
                    + " FROM Recurrence"
                ):
                    rec[r["owner_id"]] = dict(r)
            sel = ", ".join(c if c in ic else f"NULL AS {c}" for c in
                            ("summary", "description", "start_date", "end_date", "all_day", "calendar_id", "location_id", "unique_identifier"))
            where = "WHERE COALESCE(entity_type, 2) != 3" if "entity_type" in ic else ""  # 3 = old-style reminders
            rows = db.execute(f"SELECT ROWID AS id, {sel} FROM CalendarItem {where} ORDER BY start_date").fetchall()
        out = []
        for r in rows:
            rr = rec.get(r["id"])
            rule = None
            if rr and rr["frequency"] in self.FREQ:
                rule = f"FREQ={self.FREQ[rr['frequency']]}"
                if rr.get("interval") and int(rr["interval"]) > 1:
                    rule += f";INTERVAL={int(rr['interval'])}"
                if rr.get("count"):
                    rule += f";COUNT={int(rr['count'])}"
                elif rr.get("end_date"):
                    end = apple_time(rr["end_date"])
                    if end:
                        rule += ";UNTIL=" + end.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            out.append({
                "id": r["id"], "title": _text(r["summary"]) or "(no title)", "start": _iso(apple_time(r["start_date"])),
                "end": _iso(apple_time(r["end_date"])), "all_day": bool(r["all_day"]), "calendar": cal_names.get(r["calendar_id"], ""),
                "location": places.get(r["location_id"], ""), "notes": _text(r["description"]), "repeats": rule or "",
                "uid": _text(r["unique_identifier"]) or f"phoneharbor-{r['id']}",
            })
        return out

    # ------------------------------------------------------------ reminders
    def reminders(self) -> list[dict[str, Any]]:
        """iOS 13+ keeps reminders in one or more Container_v1/Stores/Data-<id>.sqlite stores."""
        with self.reader._lock:
            rels = [r for (r,) in self.reader._db.execute(
                "SELECT relativePath FROM Files WHERE domain = ? AND relativePath LIKE 'Container_v1/Stores/Data-%.sqlite'",
                (REMINDERS_DOMAIN,))]
        out: list[dict[str, Any]] = []
        for i, rel in enumerate(rels):
            target = self.workdir / f"reminders-{i}.sqlite"
            if not (target.exists() or self.reader.extract(REMINDERS_DOMAIN, rel, target)):
                continue
            con = sqlite3.connect(system.ro_uri(target), uri=True)
            con.row_factory = sqlite3.Row
            try:
                rc = _cols(con, "ZREMCDREMINDER")
                if not rc or "ZTITLE" not in rc:
                    continue
                lists: dict[int, str] = {}
                if {"Z_PK", "ZNAME"} <= _cols(con, "ZREMCDBASELIST"):
                    lists = {r[0]: _text(r[1]) for r in con.execute("SELECT Z_PK, ZNAME FROM ZREMCDBASELIST")}
                sel = ", ".join(c if c in rc else f"NULL AS {c}" for c in
                                ("ZTITLE", "ZNOTES", "ZCOMPLETED", "ZCOMPLETIONDATE", "ZDUEDATE", "ZCREATIONDATE", "ZPRIORITY", "ZFLAGGED", "ZLIST"))
                where = "WHERE COALESCE(ZMARKEDFORDELETION, 0) = 0" if "ZMARKEDFORDELETION" in rc else ""
                for r in con.execute(f"SELECT Z_PK AS id, {sel} FROM ZREMCDREMINDER {where}"):
                    out.append({
                        "id": i * 1_000_000 + r["id"], "title": _text(r["ZTITLE"]) or "(no title)", "notes": _text(r["ZNOTES"]),
                        "list": lists.get(r["ZLIST"], ""), "done": bool(r["ZCOMPLETED"]), "due": _iso(apple_time(r["ZDUEDATE"])),
                        "completed": _iso(apple_time(r["ZCOMPLETIONDATE"])), "created": _iso(apple_time(r["ZCREATIONDATE"])),
                        "flagged": bool(r["ZFLAGGED"]), "priority": int(r["ZPRIORITY"] or 0),
                    })
            finally:
                con.close()
        out.sort(key=lambda r: (r["done"], r["due"] or "9999", r["title"].lower()))
        return out

    # ------------------------------------------------------------ places (where photos were taken)
    def places(self) -> list[dict[str, Any]]:
        db = self._db("places")
        if db is None:
            return []
        with self._lock:
            table = "ZASSET" if _cols(db, "ZASSET") else "ZGENERICASSET"
            ac = _cols(db, table)
            if not {"ZLATITUDE", "ZLONGITUDE"} <= ac:
                return []
            sel = ", ".join(c if c in ac else f"NULL AS {c}" for c in ("ZFILENAME", "ZDIRECTORY", "ZDATECREATED", "ZTRASHEDSTATE"))
            rows = db.execute(f"SELECT Z_PK AS id, ZLATITUDE AS lat, ZLONGITUDE AS lon, {sel} FROM {table} "
                              "WHERE ZLATITUDE BETWEEN -90 AND 90 AND ZLONGITUDE BETWEEN -180 AND 180 "
                              "AND NOT (ZLATITUDE = 0 AND ZLONGITUDE = 0) AND ZLATITUDE != -180 "
                              "ORDER BY ZDATECREATED").fetchall()
        return [{"id": r["id"], "time": _iso(apple_time(r["ZDATECREATED"])), "lat": round(r["lat"], 6), "lon": round(r["lon"], 6),
                 "file": _text(r["ZFILENAME"]), "folder": _text(r["ZDIRECTORY"])}
                for r in rows if not r["ZTRASHEDSTATE"]]

    # ------------------------------------------------------------ Health (encrypted backups only)
    def health(self) -> list[dict[str, Any]]:
        db = self._db("health")
        if db is None or not _cols(db, "samples") or not _cols(db, "quantity_samples"):
            return []
        with self._lock:
            rows = db.execute(
                "SELECT date(s.start_date + 978307200, 'unixepoch', 'localtime') AS day, s.data_type AS t, "
                "SUM(q.quantity) AS total, AVG(q.quantity) AS avg, MIN(q.quantity) AS lo, MAX(q.quantity) AS hi "
                f"FROM samples s JOIN quantity_samples q ON q.data_id = s.data_id WHERE s.data_type IN ({','.join(map(str, HEALTH_TYPES))}) "
                "GROUP BY day, s.data_type ORDER BY day DESC"
            ).fetchall()
        days: dict[str, dict[str, Any]] = {}
        for r in rows:
            d = days.setdefault(r["day"], {"id": r["day"], "date": r["day"]})
            kind = HEALTH_TYPES[r["t"]]
            if kind == "heart_rate":
                k = 60 if (r["avg"] or 0) < 5 else 1  # stored per second on some versions
                d.update(hr_avg=round(r["avg"] * k), hr_min=round(r["lo"] * k), hr_max=round(r["hi"] * k))
            elif kind == "distance":
                d["distance_km"] = round((r["total"] or 0) / 1000, 2)  # metres
            elif kind == "active_energy":
                total = r["total"] or 0
                d["active_kcal"] = round(total / 4184 if total > 50000 else total)  # joules on some versions
            else:
                d[kind] = int(round(r["total"] or 0))
        return sorted(days.values(), key=lambda d: d["date"], reverse=True)

    # ------------------------------------------------------------ Safari
    def safari_history(self) -> list[dict[str, Any]]:
        db = self._db("safari_history")
        if db is None or not _cols(db, "history_visits"):
            return []
        with self._lock:
            rows = db.execute(
                "SELECT v.id AS id, v.visit_time AS t, v.title AS title, i.url AS url, i.visit_count AS n "
                "FROM history_visits v JOIN history_items i ON i.id = v.history_item ORDER BY v.visit_time DESC"
            ).fetchall()
        return [{"id": r["id"], "time": _iso(apple_time(r["t"])), "title": _text(r["title"]), "url": _text(r["url"]), "visits": r["n"]} for r in rows]

    def safari_bookmarks(self) -> list[dict[str, Any]]:
        db = self._db("safari_bookmarks")
        if db is None:
            return []
        with self._lock:
            bc = _cols(db, "bookmarks")
            if not bc:
                return []
            order = "order_index" if "order_index" in bc else "id"
            hidden = "COALESCE(hidden, 0) = 0" if "hidden" in bc else "1"
            rows = db.execute(f"SELECT id, parent, type, title, url FROM bookmarks WHERE {hidden} ORDER BY parent, {order}").fetchall()
        folders = {r["id"]: (r["parent"], _text(r["title"])) for r in rows if r["type"] == 1}

        def path(pid: Any) -> str:
            names, seen = [], set()
            while pid in folders and pid not in seen:
                seen.add(pid)
                parent, title = folders[pid]
                # the root folder (no parent) and Safari's built-in top folders are not shown
                if parent is not None and title and title not in ("BookmarksBar", "BookmarksMenu", "com.apple.ReadingList"):
                    names.append(title)
                pid = parent
            return " › ".join(reversed(names))

        return [{"id": r["id"], "title": _text(r["title"]) or _text(r["url"]), "url": _text(r["url"]), "folder": path(r["parent"]),
                 "reading_list": "ReadingList" in path(r["parent"]) or False}
                for r in rows if r["type"] == 0 and r["url"]]

    # ------------------------------------------------------------ audio
    def audio(self, kind: str, item_id: int) -> tuple[Path, str]:
        """Extract one voicemail / memo to the private work folder; convert AMR so the window can play it."""
        items = {"voicemail": self.voicemail, "voicememos": self.voicememos}.get(kind)
        if not items:
            raise UserFacingError("No audio for that kind of data.")
        item = next((i for i in items() if i["id"] == item_id), None)
        if not item:
            raise UserFacingError("That recording is not in this backup.")
        domain, rel = item["audio"]
        out = self.workdir / "audio" / f"{kind}-{item_id}{Path(rel).suffix}"
        if not out.exists() and not self.reader.extract(domain, rel, out):
            raise UserFacingError("The sound file for this recording is not in the backup.")
        if out.suffix.lower() == ".amr":
            m4a = out.with_suffix(".m4a")
            if not m4a.exists():
                system.audio_to_m4a(out, m4a)
            if m4a.exists():
                return m4a, "audio/mp4"
            return out, "audio/amr"
        return out, "audio/mp4"

    # ------------------------------------------------------------ Expert mode
    def domains(self) -> list[dict[str, Any]]:
        with self.reader._lock:
            rows = self.reader._db.execute(
                "SELECT domain, COUNT(*) AS n, SUM(CASE WHEN flags = 1 THEN 1 ELSE 0 END) AS files FROM Files GROUP BY domain ORDER BY domain"
            ).fetchall()
        return [{"domain": d, "entries": n, "files": f or 0} for d, n, f in rows]

    def listdir(self, domain: str, folder: str = "") -> list[dict[str, Any]]:
        folder = folder.strip("/")
        prefix = f"{folder}/" if folder else ""
        like = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self.reader._lock:
            rows = self.reader._db.execute(
                "SELECT relativePath, flags, file FROM Files WHERE domain = ? AND relativePath LIKE ? ESCAPE '\\' AND relativePath != ''",
                (domain, like),
            ).fetchall()
        entries: dict[str, dict[str, Any]] = {}
        for rel, flags, blob in rows:
            rest = rel[len(prefix):]
            if not rest:
                continue
            head, _, tail = rest.partition("/")
            if tail or flags == 2:
                entries.setdefault(head, {"name": head, "path": prefix + head, "dir": True, "size": None, "modified": None})
            else:
                size, modified = _file_meta(blob)
                entries[head] = {"name": head, "path": rel, "dir": False, "size": size, "modified": modified}
        return sorted(entries.values(), key=lambda e: (not e["dir"], e["name"].lower()))

    def save_file(self, domain: str, rel: str, dest: Path) -> Path:
        if not self.reader.file_id(domain, rel):
            raise UserFacingError("That file is not in this backup.")
        dest.mkdir(parents=True, exist_ok=True)
        first = Path(safe_name(Path(rel).name, 150))
        target, i = dest / first.name, 2
        while target.exists():
            target = dest / f"{first.stem} ({i}){first.suffix}"
            i += 1
        if not self.reader.extract(domain, rel, target, journal=False):
            raise UserFacingError("That file could not be copied out of the backup.")
        return target

    # ------------------------------------------------------------ export
    def export(self, job: Job, kinds: list[str], dest_root: Path, include_chats: bool = False, make_pdf: bool = False) -> dict[str, Any]:
        stamp = datetime.now().strftime("%Y-%m-%d %H.%M")
        everything = not kinds
        kinds = kinds or list(self.readers())
        out = dest_root / safe_name(f"iPhone archive - {self.device_name} - {stamp}" if everything else f"{self.device_name} - {stamp}", 120)
        out.mkdir(parents=True, exist_ok=True)
        steps = len(kinds) + (3 if include_chats else 0)
        tiles: list[tuple[str, str, str]] = []  # (title, link, line)
        done = 0
        exporters = {
            "contacts": self._export_contacts, "calls": self._export_calls, "notes": self._export_notes,
            "voicemail": lambda d: self._export_audio("voicemail", d), "voicememos": lambda d: self._export_audio("voicememos", d),
            "calendar": self._export_calendar, "safari_history": self._export_history, "safari_bookmarks": self._export_bookmarks,
            "reminders": self._export_reminders, "places": self._export_places, "health": self._export_health,
        }
        counts: dict[str, int] = {}
        for kind in kinds:
            if kind not in exporters:
                continue
            job.update(progress=100 * done / steps, detail=f"Exporting {KIND_LABELS[kind]}…")
            folder = out / KIND_LABELS[kind]
            try:
                n, link = exporters[kind](folder)
            except Exception as exc:  # noqa: BLE001 - one bad database must not stop the archive
                log.exception("export of %s failed", kind)
                n, link = 0, None
                tiles.append((KIND_LABELS[kind], "", f"Could not be read: {exc}"))
            counts[kind] = n
            if link and make_pdf and kind not in ("voicemail", "voicememos", "safari_bookmarks"):
                job.update(detail=f"Making a PDF of {KIND_LABELS[kind]}…")
                try:
                    from .pdf import html_to_pdf

                    html_to_pdf(folder / link, folder / f"{KIND_LABELS[kind]}.pdf")
                except Exception as exc:  # noqa: BLE001
                    log.warning("PDF for %s failed: %s", kind, exc)
            if link:
                tiles.append((KIND_LABELS[kind], f"{KIND_LABELS[kind]}/{link}", f"{n} item{'s' if n != 1 else ''}"))
            elif n == 0 and not any(t[0] == KIND_LABELS[kind] for t in tiles):
                tiles.append((KIND_LABELS[kind], "", "Not in this backup"))
                shutil.rmtree(folder, ignore_errors=True)
            done += 1
        if include_chats:
            for source in ("messages", "whatsapp", "whatsapp_business"):
                job.update(progress=100 * done / steps, detail=f"Exporting {source.replace('_', ' ').title()}…")
                done += 1
                try:
                    chat = open_chat_session(source, self.folder, self.password, reader=self.reader)
                except UserFacingError:
                    continue
                try:
                    res = chat.export(_Silent(job), [], out / chat.label, include_attachments=True, make_pdf=make_pdf)
                finally:
                    chat.close()
                rel = Path(res["folder"]).relative_to(out)
                tiles.append((chat.label, f"{rel.as_posix()}/index.html", f"{res['chats']} chats · {res['messages']} messages"))
                counts[source] = res["messages"]
        if everything:
            body = (
                f"<p class=muted>{html.escape(self.device_name)} · iOS {html.escape(self.ios or '?')} · backup from "
                f"{html.escape(_fmt(self.backup_date))} · exported {html.escape(stamp)}</p><div class=grid>"
                + "".join(
                    (f"<a class=tile href='{html.escape(link)}'>{icon_svg(SECTION_ICONS.get(t, 'data'), 44)}<div><b>{html.escape(t)}</b><span>{html.escape(line)}</span></div></a>" if link
                     else f"<div class=tile style='opacity:.55'>{icon_svg(SECTION_ICONS.get(t, 'data'), 44)}<div><b>{html.escape(t)}</b><span>{html.escape(line)}</span></div></div>")
                    for t, link, line in tiles
                )
                + f"</div><p style='margin-top:24px;color:#5b6773;font-size:13px'>Made by PhoneExport on this {system.PC}. "
                "Open any section; everything works offline.</p>"
            )
            (out / "index.html").write_text(_page(f"{self.device_name} – iPhone archive", "Everything PhoneExport found in this backup", body, icon="data"), encoding="utf-8")
        return {"folder": str(out), "counts": counts, "sections": len([t for t in tiles if t[1]])}

    def _export_contacts(self, folder: Path) -> tuple[int, Optional[str]]:
        items = self.contacts()
        if not items:
            return 0, None
        folder.mkdir(parents=True, exist_ok=True)
        cards = []
        for c in items:
            lines = ["BEGIN:VCARD", "VERSION:3.0", f"FN:{_vescape(c['name'])}",
                     f"N:{_vescape(c['last'])};{_vescape(c['first'])};;;"]
            if c["org"]:
                lines.append(f"ORG:{_vescape(c['org'])}")
            if c["title"]:
                lines.append(f"TITLE:{_vescape(c['title'])}")
            for label, v in c["phones"]:
                lines.append(f"TEL;TYPE={_vescape(label.upper() or 'VOICE')}:{v}")
            for label, v in c["emails"]:
                lines.append(f"EMAIL;TYPE={_vescape(label.upper() or 'INTERNET')}:{v}")
            for label, a in c["addresses"]:
                lines.append(f"ADR;TYPE={_vescape(label.upper() or 'HOME')}:;;{_vescape(a['Street'])};{_vescape(a['City'])};"
                             f"{_vescape(a['State'])};{_vescape(a['ZIP'])};{_vescape(a['Country'])}")
            for _, v in c["urls"]:
                lines.append(f"URL:{v}")
            if c["birthday"]:
                lines.append(f"BDAY:{c['birthday']}")
            if c["note"]:
                lines.append(f"NOTE:{_vescape(c['note'])}")
            lines.append("END:VCARD")
            cards.append("\r\n".join(lines))
        (folder / "contacts.vcf").write_bytes(("\r\n".join(cards) + "\r\n").encode("utf-8"))  # bytes: Windows would double the \r
        rows = [[c["name"], c["org"], "; ".join(f"{l}: {v}" if l else v for l, v in c["phones"]),
                 "; ".join(v for _, v in c["emails"]), c["birthday"]] for c in items]
        headers = ["Name", "Company", "Phones", "E-mails", "Birthday"]
        _csv(folder / "contacts.csv", headers, rows)
        (folder / "contacts.html").write_text(_page("Contacts", f"{len(items)} contacts · contacts.vcf imports into Contacts, Gmail or Outlook",
                                                    _table(headers, rows)), encoding="utf-8")
        return len(items), "contacts.html"

    def _export_calls(self, folder: Path) -> tuple[int, Optional[str]]:
        items = self.calls()
        if not items:
            return 0, None
        folder.mkdir(parents=True, exist_ok=True)
        headers = ["Time", "Who", "Number", "Direction", "Type", "Duration (s)"]
        rows = [[_fmt(c["time"]), c["who"], c["number"], c["direction"], c["type"], c["duration_s"]] for c in items]
        _csv(folder / "calls.csv", headers, rows)
        (folder / "calls.html").write_text(_page("Call history", f"{len(items)} calls", _table(headers, rows)), encoding="utf-8")
        return len(items), "calls.html"

    def _export_notes(self, folder: Path) -> tuple[int, Optional[str]]:
        items = self.notes()
        if not items:
            return 0, None
        (folder / "text").mkdir(parents=True, exist_ok=True)
        blocks = []
        for n in items:
            (folder / "text" / safe_name(f"{n['title']} [{n['id']}].txt", 120)).write_text(n["text"], encoding="utf-8")
            blocks.append(f"<div class=note><h3>{html.escape(n['title'])}</h3><div class=m>{html.escape(n['folder'])} · "
                          f"edited {html.escape(_fmt(n['modified']))}</div>{html.escape(n['text'])}</div>")
        (folder / "notes.html").write_text(_page("Notes", f"{len(items)} notes", "".join(blocks)), encoding="utf-8")
        return len(items), "notes.html"

    def _export_audio(self, kind: str, folder: Path) -> tuple[int, Optional[str]]:
        items = self.readers()[kind]()
        if not items:
            return 0, None
        (folder / "audio").mkdir(parents=True, exist_ok=True)
        rows, players = [], []
        for it in items:
            domain, rel = it["audio"]
            stem = safe_name(f"{_fmt(it['time']).replace(':', '.')} {it.get('title') or it.get('who') or ''}".strip(), 100)
            target = folder / "audio" / f"{stem}{Path(rel).suffix}"
            n = 2
            while target.exists() or target.with_suffix(".m4a").exists():  # two recordings in the same minute
                target = folder / "audio" / f"{stem} ({n}){Path(rel).suffix}"
                n += 1
            ok = self.reader.extract(domain, rel, target)
            playable = target
            if ok and target.suffix.lower() == ".amr":
                m4a = target.with_suffix(".m4a")
                if system.audio_to_m4a(target, m4a):
                    playable = m4a
            label = it.get("title") or it.get("who") or ""
            rows.append([_fmt(it["time"]), label, it.get("number", ""), it["duration_s"], target.name if ok else "(not in backup)"])
            players.append(f"<div class=note><h3>{html.escape(label)}</h3><div class=m>{html.escape(_fmt(it['time']))} · {it['duration_s']} s</div>"
                           + (f"<audio controls preload=none src='{_link('audio/' + playable.name)}'></audio>" if ok else "Sound file not in this backup.")
                           + "</div>")
        name = "voicemail" if kind == "voicemail" else "voice_memos"
        headers = ["Time", "From / title", "Number", "Seconds", "File"]
        _csv(folder / f"{name}.csv", headers, rows)
        (folder / f"{name}.html").write_text(_page(KIND_LABELS[kind], f"{len(items)} recordings", "".join(players)), encoding="utf-8")
        return len(items), f"{name}.html"

    def _export_calendar(self, folder: Path) -> tuple[int, Optional[str]]:
        items = self.calendar()
        if not items:
            return 0, None
        folder.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//PhoneExport//EN", "CALSCALE:GREGORIAN"]
        for e in items:
            if not e["start"]:
                continue
            start = datetime.fromisoformat(e["start"])
            end = datetime.fromisoformat(e["end"]) if e["end"] else start
            lines += ["BEGIN:VEVENT", f"UID:{e['uid']}", f"DTSTAMP:{now}", f"SUMMARY:{_vescape(e['title'])}"]
            if e["all_day"]:
                last = end if end.date() > start.date() else start + timedelta(days=1)
                lines += [f"DTSTART;VALUE=DATE:{start.strftime('%Y%m%d')}", f"DTEND;VALUE=DATE:{last.strftime('%Y%m%d')}"]
            else:
                lines += [f"DTSTART:{start.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
                          f"DTEND:{end.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"]
            if e["location"]:
                lines.append(f"LOCATION:{_vescape(e['location'])}")
            if e["notes"]:
                lines.append(f"DESCRIPTION:{_vescape(e['notes'])}")
            if e["repeats"]:
                lines.append(f"RRULE:{e['repeats']}")
            lines.append("END:VEVENT")
        lines.append("END:VCALENDAR")
        (folder / "calendar.ics").write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))  # bytes: Windows would double the \r
        headers = ["Start", "End", "All day", "Title", "Calendar", "Location", "Repeats"]
        rows = [[_fmt(e["start"], not e["all_day"]), _fmt(e["end"], not e["all_day"]), "yes" if e["all_day"] else "", e["title"],
                 e["calendar"], e["location"], e["repeats"]] for e in items]
        _csv(folder / "events.csv", headers, rows)
        (folder / "calendar.html").write_text(_page("Calendar", f"{len(items)} events · calendar.ics imports into Calendar, Google or Outlook",
                                                    _table(headers, rows)), encoding="utf-8")
        return len(items), "calendar.html"

    def _export_reminders(self, folder: Path) -> tuple[int, Optional[str]]:
        items = self.reminders()
        if not items:
            return 0, None
        folder.mkdir(parents=True, exist_ok=True)
        headers = ["Done", "Title", "List", "Due", "Notes", "Flagged"]
        rows = [["✓" if r["done"] else "", r["title"], r["list"], _fmt(r["due"]), r["notes"], "⚑" if r["flagged"] else ""] for r in items]
        _csv(folder / "reminders.csv", headers, rows)
        (folder / "reminders.html").write_text(_page("Reminders", f"{len(items)} reminders", _table(headers, rows)), encoding="utf-8")
        return len(items), "reminders.html"

    def _export_places(self, folder: Path) -> tuple[int, Optional[str]]:
        items = self.places()
        if not items:
            return 0, None
        folder.mkdir(parents=True, exist_ok=True)
        _csv(folder / "places.csv", ["Time", "Latitude", "Longitude", "Photo"], [[_fmt(p["time"]), p["lat"], p["lon"], p["file"]] for p in items])
        marks = "".join(
            f"<Placemark><name>{html.escape(p['file'])}</name>"
            + (f"<TimeStamp><when>{html.escape(p['time'])}</when></TimeStamp>" if p["time"] else "")
            + f"<Point><coordinates>{p['lon']},{p['lat']},0</coordinates></Point></Placemark>" for p in items)
        (folder / "places.kml").write_text('<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
                                           f"<name>Photo places – {html.escape(self.device_name)}</name>{marks}</Document></kml>", encoding="utf-8")
        pts = "".join(f'<wpt lat="{p["lat"]}" lon="{p["lon"]}"><name>{html.escape(p["file"])}</name>'
                      + (f"<time>{datetime.fromisoformat(p['time']).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}</time>" if p["time"] else "")
                      + "</wpt>" for p in items)
        (folder / "places.gpx").write_text(f'<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" creator="PhoneExport" '
                                           f'xmlns="http://www.topografix.com/GPX/1/1">{pts}</gpx>', encoding="utf-8")
        rows = [[_fmt(p["time"]), p["file"], f"{p['lat']}, {p['lon']}"] for p in items]
        body = ("<p>Open <b>places.kml</b> in Google Earth or Google My Maps, or <b>places.gpx</b> in any map app.</p>"
                + "<table><tr><th>Time</th><th>Photo</th><th>Where</th></tr>"
                + "".join(f"<tr><td>{html.escape(r[0])}</td><td>{html.escape(r[1])}</td><td><a href='https://maps.apple.com/?ll={p['lat']},{p['lon']}&q={html.escape(p['file'])}'>"
                          f"{html.escape(r[2])}</a></td></tr>" for r, p in zip(rows, items)) + "</table>")
        (folder / "places.html").write_text(_page("Places", f"{len(items)} photos with a location", body), encoding="utf-8")
        return len(items), "places.html"

    def _export_health(self, folder: Path) -> tuple[int, Optional[str]]:
        items = self.health()
        if not items:
            return 0, None
        folder.mkdir(parents=True, exist_ok=True)
        headers = ["Date", "Steps", "Distance (km)", "Active energy (kcal)", "Flights", "Heart rate avg", "min", "max"]
        rows = [[d["date"], d.get("steps", ""), d.get("distance_km", ""), d.get("active_kcal", ""), d.get("flights", ""),
                 d.get("hr_avg", ""), d.get("hr_min", ""), d.get("hr_max", "")] for d in items]
        _csv(folder / "health_daily.csv", headers, rows)
        (folder / "health.html").write_text(_page("Health", f"{len(items)} days, including Apple Watch data", _table(headers, rows)), encoding="utf-8")
        return len(items), "health.html"

    def _export_history(self, folder: Path) -> tuple[int, Optional[str]]:
        items = self.safari_history()
        if not items:
            return 0, None
        folder.mkdir(parents=True, exist_ok=True)
        headers = ["Time", "Title", "Address", "Visits"]
        rows = [[_fmt(h["time"]), h["title"], h["url"], h["visits"]] for h in items]
        _csv(folder / "history.csv", headers, rows)
        (folder / "history.html").write_text(_page("Safari history", f"{len(items)} visits", _table(headers, rows)), encoding="utf-8")
        return len(items), "history.html"

    def _export_bookmarks(self, folder: Path) -> tuple[int, Optional[str]]:
        items = self.safari_bookmarks()
        if not items:
            return 0, None
        folder.mkdir(parents=True, exist_ok=True)
        # Netscape bookmark file: every browser can import it.
        lines = ["<!DOCTYPE NETSCAPE-Bookmark-file-1>", "<META HTTP-EQUIV=\"Content-Type\" CONTENT=\"text/html; charset=UTF-8\">",
                 "<TITLE>Bookmarks</TITLE><H1>Safari bookmarks</H1><DL><p>"]
        for b in items:
            lines.append(f"<DT><A HREF=\"{html.escape(b['url'])}\">{html.escape(b['title'])}</A>")
        lines.append("</DL><p>")
        (folder / "bookmarks.html").write_text("\n".join(lines), encoding="utf-8")
        _csv(folder / "bookmarks.csv", ["Folder", "Title", "Address"], [[b["folder"], b["title"], b["url"]] for b in items])
        return len(items), "bookmarks.html"

    def close(self) -> None:
        with self._lock:
            for conn in self._dbs.values():
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001
                        pass
            self._dbs.clear()
        self.reader.close()
        self.password = None
        shutil.rmtree(self.workdir, ignore_errors=True)


class _Silent:
    """Keeps a part of a bigger export from moving its progress bar, but still lets Stop through."""

    def __init__(self, job=None) -> None:
        self.job = job

    def update(self, progress=None, detail=None):
        if self.job is not None:
            self.job.update()  # no new numbers: only checks whether the user pressed Stop


def _file_meta(blob: Optional[bytes]) -> tuple[Optional[int], Optional[str]]:
    """Size and date from the archived MBFile record stored in Manifest.db."""
    if not blob:
        return None, None
    try:
        objs = plistlib.loads(blob).get("$objects", [])
        rec = objs[1] if len(objs) > 1 and isinstance(objs[1], dict) else {}
        size = rec.get("Size")
        mod = rec.get("LastModified")
        return (int(size) if size is not None else None,
                _iso(_unix_time(mod)) if mod else None)
    except Exception:  # noqa: BLE001
        return None, None
