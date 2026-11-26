"""Read chats (Messages, WhatsApp, WhatsApp Business) out of an iPhone backup and export them as readable files.

The backup format is Apple's: Manifest.db maps (domain, relativePath) to a hashed file name.
Messages live in HomeDomain/Library/SMS/sms.db, contacts in
HomeDomain/Library/AddressBook/AddressBook.sqlitedb, attachments in MediaDomain/Library/SMS/Attachments.
Encrypted backups are decrypted with the backup password via iphone_backup_decrypt.
"""
from __future__ import annotations

import csv
import hashlib
import html
import logging
import plistlib
import re
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from . import paths, system
from .errors import PasswordNeeded, UserFacingError
from .jobs import Job

log = logging.getLogger(__name__)

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
SMS_DB = ("HomeDomain", "Library/SMS/sms.db")
ADDRESS_BOOK = ("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb")
OBJ = "\ufffc"  # placeholder character iOS puts in the text where an attachment sits

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif"}
VIDEO_EXT = {".mov", ".mp4", ".m4v"}
AUDIO_EXT = {".m4a", ".caf", ".mp3", ".amr", ".aac", ".wav"}


# ---------------------------------------------------------------- helpers
def apple_time(value: Any) -> Optional[datetime]:
    if value in (None, 0):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v > 1e12:  # iOS 11+ stores nanoseconds
        v /= 1e9
    try:
        return system.to_local(APPLE_EPOCH + timedelta(seconds=v))
    except OverflowError:  # a nonsense number in the database
        return None


def decode_attributed_body(blob: Optional[bytes]) -> Optional[str]:
    """Newer iOS often leaves `text` empty and keeps the words in an archived NSAttributedString."""
    if not blob:
        return None
    try:
        i = blob.index(b"NSString")
        i = blob.index(b"\x2b", i) + 1  # '+' introduces the string bytes
        n = blob[i]
        i += 1
        if n == 0x81:
            n = int.from_bytes(blob[i:i + 2], "little")
            i += 2
        elif n == 0x82:
            n = int.from_bytes(blob[i:i + 4], "little")
            i += 4
        return blob[i:i + n].decode("utf-8", "replace")
    except (ValueError, IndexError):
        return None


def handle_key(handle: Optional[str]) -> str:
    if not handle:
        return ""
    if "@" in handle:
        return handle.strip().lower()
    digits = re.sub(r"\D", "", handle)
    return digits[-9:] if len(digits) >= 7 else digits


_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_name(text: str, limit: int = 60) -> str:
    """A file or folder name that works on macOS and Windows. When it is too long, the title is shortened and a
    trailing " [id]" and file extension are kept, so two long titles never end up with the same name."""
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", text).strip(" .")
    tail = re.search(r"(?: \[[^\]\[]{1,40}\])?(?:\.[A-Za-z0-9]{1,5})?$", cleaned).group(0)
    stem = cleaned[: len(cleaned) - len(tail)] if tail else cleaned
    stem = stem[: max(1, limit - len(tail))].rstrip(" .") or "chat"
    if stem.split(".")[0].upper() in _WINDOWS_RESERVED:
        stem = "_" + stem
    return stem + tail


def _load_plist(p: Path) -> dict[str, Any]:
    try:
        with open(p, "rb") as fh:
            return plistlib.load(fh)
    except Exception:  # noqa: BLE001
        return {}


# ---------------------------------------------------------------- backup access
class BackupReader:
    def __init__(self, folder: Path, workdir: Path, password: Optional[str] = None) -> None:
        self.folder = folder
        self.workdir = workdir
        workdir.mkdir(parents=True, exist_ok=True)
        workdir.chmod(0o700)
        manifest_plist = _load_plist(folder / "Manifest.plist")
        self.encrypted = bool(manifest_plist.get("IsEncrypted", False))
        self._enc = None
        if self.encrypted:
            if not password:
                raise PasswordNeeded(
                    "This backup is encrypted. Enter the backup password (the one set for encrypted backups, "
                    "not the iPhone passcode)."
                )
            from iphone_backup_decrypt import EncryptedBackup
            from iphone_backup_decrypt.exceptions import IncorrectPassphraseError

            enc = EncryptedBackup(backup_directory=str(folder), passphrase=password)
            try:
                enc.test_decryption()
            except IncorrectPassphraseError as exc:
                raise UserFacingError("That backup password is not correct.") from exc
            manifest = workdir / "Manifest.db"
            enc.save_manifest_file(str(manifest))
            self._enc = enc
            self.manifest = manifest
        else:
            self.manifest = folder / "Manifest.db"
        if not self.manifest.exists():
            raise UserFacingError("This backup is incomplete. Make a new backup.")
        self._db = sqlite3.connect(system.ro_uri(self.manifest), uri=True, check_same_thread=False)
        self._lock = threading.Lock()

    def file_id(self, domain: str, relative_path: str) -> Optional[str]:
        with self._lock:
            row = self._db.execute(
                "SELECT fileID FROM Files WHERE domain = ? AND relativePath = ?", (domain, relative_path)
            ).fetchone()
        return row[0] if row else None

    def extract(self, domain: str, relative_path: str, out: Path, journal: bool = True) -> bool:
        """Copy one file out of the backup. `journal`: fold a database's -wal into the copy (newest data); off for
        raw saves and deleted-text recovery, which need the file exactly as it is."""
        fid = self.file_id(domain, relative_path)
        if not fid:
            return False
        out.parent.mkdir(parents=True, exist_ok=True)
        src = self.folder / fid[:2] / fid
        if not src.exists():
            src = self.folder / fid  # pre-iOS 10 layout
        if not src.exists():
            return False  # listed but not stored, e.g. left out of a sample backup
        if self._enc is not None:
            with self._lock:
                self._enc.extract_file(relative_path=relative_path, domain_like=domain, output_filename=str(out))
        else:
            shutil.copyfile(src, out)
        if journal and out.exists() and not relative_path.endswith(("-wal", "-shm")):
            self._with_journal(domain, relative_path, out)
        return out.exists()

    def _with_journal(self, domain: str, relative_path: str, out: Path) -> None:
        """If the backup also holds the database's journal (name-wal), take it along and fold it into the copy:
        the newest messages can still be in it, and a reader that ignores it misses them."""
        if not self.file_id(domain, relative_path + "-wal"):
            return
        wal = out.with_name(out.name + "-wal")
        try:
            if not self.extract(domain, relative_path + "-wal", wal):
                return
            if self.file_id(domain, relative_path + "-shm"):
                self.extract(domain, relative_path + "-shm", out.with_name(out.name + "-shm"))
            import sqlite3

            con = sqlite3.connect(out)  # our own copy: writing to it is fine
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                con.execute("PRAGMA journal_mode=DELETE")  # a plain file again, so read-only opening needs no journal
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001 - the database without its journal is still readable
            log.info("could not fold in the journal of %s: %s", relative_path, exc)
        finally:
            for extra in (wal, out.with_name(out.name + "-shm")):
                extra.unlink(missing_ok=True)

    def close(self) -> None:
        try:
            self._db.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- chat sessions
class ChatSession:
    """An opened backup with one chat app's database ready to browse and export.

    Subclasses set self.db/self.label and implement chats() and messages().
    Every attachment dict carries `domain` and `rel` (its place in the backup) plus `name`.
    """

    label = "Chats"
    kind = "chats"

    def __init__(self, backup_folder: Path, password: Optional[str] = None, reader: Optional["BackupReader"] = None) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.folder = backup_folder
        self.workdir = paths.WORK / self.id
        self._owns_reader = reader is None
        if reader is not None:  # share an already-unlocked backup (Export everything)
            self.workdir.mkdir(parents=True, exist_ok=True)
            self.workdir.chmod(0o700)
            self.reader = reader
        else:
            try:
                self.reader = BackupReader(backup_folder, self.workdir, password)
            except BaseException:
                shutil.rmtree(self.workdir, ignore_errors=True)  # never leave decrypted pieces behind
                raise
        info = _load_plist(backup_folder / "Info.plist")
        self.device_name = info.get("Device Name") or backup_folder.name
        self.backup_date = info.get("Last Backup Date")
        self._lock = threading.Lock()
        self.db: Optional[sqlite3.Connection] = None
        self.contacts = self._load_contacts()

    IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".tif", ".tiff"}

    def image_preview(self, domain: str, rel: str, big: bool = False) -> tuple[Path, str]:
        """A photo from these chats, small enough to show inside the conversation (HEIC becomes JPEG).
        Only this app's own area of the backup, and only pictures. The full-size original is removed again as soon
        as the small copy exists: an encrypted backup's photos don't pile up decrypted while someone scrolls."""
        allowed = {"MediaDomain"} if self.kind == "messages" else {getattr(self, "domain", "")}
        rel = rel or ""
        if (domain not in allowed or not rel or ".." in Path(rel).parts or Path(rel).suffix.lower() not in self.IMAGE_SUFFIXES
                or (self.kind == "messages" and not rel.startswith("Library/SMS/"))):
            raise UserFacingError("That picture is not part of these chats.")
        key = hashlib.sha1(f"{domain}/{rel}".encode()).hexdigest()[:16]
        view = self.workdir / "view"  # inside the session's folder, removed when the backup is closed
        out = view / f"{key}.{'big' if big else 'small'}.jpg"
        with self._image_lock(key):  # one picture at a time per picture; different pictures in parallel
            if out.exists():
                return out, "image/jpeg"
            src = view / f"{key}{Path(rel).suffix.lower()}"
            part = view / f"{key}.part{src.suffix}"
            if not src.exists():
                if not self.reader.extract(domain, rel, part, journal=False):
                    part.unlink(missing_ok=True)
                    raise UserFacingError("That picture is not in this backup.")
                part.replace(src)  # only a complete copy ever has the final name
            tmp = out.with_name(out.stem + ".part.jpg")
            ok, _ = system.convert_image(src, tmp, "jpeg", 82, 1600 if big else 480)
            if ok and tmp.exists():
                tmp.replace(out)
                src.unlink(missing_ok=True)
                return out, "image/jpeg"
            tmp.unlink(missing_ok=True)
            plain = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}
            if src.suffix.lower() in plain:  # couldn't be made smaller: the picture as it is
                return src, plain[src.suffix.lower()]
            src.unlink(missing_ok=True)
        raise UserFacingError("That picture could not be shown.")

    def _image_lock(self, key: str) -> threading.Lock:
        with self.__dict__.setdefault("_img_guard", threading.Lock()):
            return self.__dict__.setdefault("_img_locks", {}).setdefault(key, threading.Lock())

    def _open_db(self, path: Path) -> sqlite3.Connection:
        db = sqlite3.connect(system.ro_uri(path), uri=True, check_same_thread=False)
        db.row_factory = sqlite3.Row
        return db

    def _load_contacts(self) -> dict[str, str]:
        """The iPhone's own address book: phone/e-mail -> name."""
        ab = self.workdir / "AddressBook.sqlitedb"
        names: dict[str, str] = {}
        try:
            if not self.reader.extract(*ADDRESS_BOOK, ab):
                return names
            con = sqlite3.connect(system.ro_uri(ab), uri=True)
            try:
                rows = con.execute(
                    "SELECT p.First, p.Last, p.Organization, v.value FROM ABPerson p "
                    "JOIN ABMultiValue v ON v.record_id = p.ROWID "
                    "WHERE v.property IN (3, 4) AND v.value IS NOT NULL"
                ).fetchall()
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001 - contacts are a nice-to-have
            log.info("contacts unavailable: %s", exc)
            return names
        for first, last, org, value in rows:
            name = " ".join(x for x in (first, last) if x) or org
            key = handle_key(value)
            if name and key and key not in names:
                names[key] = name
        return names

    def person(self, handle: Optional[str]) -> str:
        if not handle:
            return "Unknown"
        return self.contacts.get(handle_key(handle), handle)

    def chats(self) -> list[dict[str, Any]]:  # pragma: no cover - abstract
        raise NotImplementedError

    def messages(self, chat_id: int, limit: Optional[int] = None) -> list[dict[str, Any]]:  # pragma: no cover
        raise NotImplementedError

    # ------------------------------------------------------------ export
    def export(self, job: Job, chat_ids: list[int], dest_root: Path, include_attachments: bool, make_pdf: bool = False) -> dict[str, Any]:
        all_chats = {c["id"]: c for c in self.chats()}
        chosen = [all_chats[i] for i in chat_ids if i in all_chats] if chat_ids else list(all_chats.values())
        if not chosen:
            raise UserFacingError("Pick at least one conversation to export.")
        stamp = datetime.now().strftime("%Y-%m-%d %H.%M")
        out = dest_root / safe_name(f"{self.label} - {self.device_name} - {stamp}", 120)
        out.mkdir(parents=True, exist_ok=True)
        index_rows = []
        total_msgs = 0
        missing = 0
        pdfs, pdf_failed = 0, 0
        for n, chat in enumerate(chosen, 1):
            job.update(progress=100 * (n - 1) / len(chosen), detail=f"Exporting “{chat['title']}” ({n} of {len(chosen)})")
            folder = out / safe_name(f"{chat['title']} [{chat['id']}]")
            folder.mkdir(parents=True, exist_ok=True)
            msgs = self.messages(chat["id"])
            total_msgs += len(msgs)
            if include_attachments:
                missing += self._copy_attachments(msgs, folder / "attachments")
            (folder / "chat.html").write_text(render_chat_html(chat, msgs, include_attachments), encoding="utf-8")
            if make_pdf:
                job.update(detail=f"Making a PDF of “{chat['title']}” ({n} of {len(chosen)})")
                try:
                    from .pdf import html_to_pdf

                    html_to_pdf(folder / "chat.html", folder / f"{safe_name(chat['title'])}.pdf")
                    pdfs += 1
                except Exception as exc:  # noqa: BLE001 - the HTML export is still there
                    log.warning("PDF for chat %s failed: %s", chat["id"], exc)
                    pdf_failed += 1
            with open(folder / "chat.csv", "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(["time", "sender", "text", "attachments"])
                for m in msgs:
                    w.writerow([m["time"] or "", m["sender"], m["text"], "; ".join(a["name"] for a in m["attachments"])])
            index_rows.append((chat, folder.name, len(msgs)))
        (out / "index.html").write_text(render_index_html(self.label, self.device_name, index_rows), encoding="utf-8")
        return {"folder": str(out), "chats": len(chosen), "messages": total_msgs, "missing_attachments": missing,
                "pdfs": pdfs, "pdf_failed": pdf_failed}

    def _copy_attachments(self, msgs: list[dict[str, Any]], folder: Path) -> int:
        missing = 0
        for m in msgs:
            for a in m["attachments"]:
                target = folder / safe_name(f"{a['id']}_{a['name']}", 120)
                ok = False
                if a.get("rel"):
                    try:
                        ok = self.reader.extract(a["domain"], a["rel"], target)
                    except Exception as exc:  # noqa: BLE001
                        log.info("attachment %s not extracted: %s", a["rel"], exc)
                if not ok:
                    missing += 1
                    a["local"] = None
                    continue
                if target.suffix.lower() in (".heic", ".heif"):
                    jpg = target.with_suffix(".jpg")
                    system.convert_image(target, jpg, "jpeg", 85)
                    a["view"] = f"attachments/{jpg.name}" if jpg.exists() else None
                a["local"] = f"attachments/{target.name}"
        return missing

    def close(self) -> None:
        try:
            if self.db is not None:
                self.db.close()
        finally:
            if self._owns_reader:
                self.reader.close()
            shutil.rmtree(self.workdir, ignore_errors=True)


class MessagesSession(ChatSession):
    """SMS and iMessage (HomeDomain/Library/SMS/sms.db)."""

    label = "Messages"
    kind = "messages"

    def __init__(self, backup_folder: Path, password: Optional[str] = None, reader: Optional[BackupReader] = None) -> None:
        super().__init__(backup_folder, password, reader)
        try:
            sms = self.workdir / "sms.db"
            if not self.reader.extract(*SMS_DB, sms):
                raise UserFacingError("This backup has no Messages database (Messages in iCloud may be on).")
            self.db = self._open_db(sms)
            self.message_cols = {r[1] for r in self.db.execute("PRAGMA table_info(message)")}
        except BaseException:
            self.close()
            raise

    def _visible_filter(self) -> str:
        """Same rule everywhere: leave out reactions and group-event rows."""
        parts = []
        if "associated_message_type" in self.message_cols:
            parts.append("COALESCE(m.associated_message_type, 0) = 0")
        if "item_type" in self.message_cols:
            parts.append("COALESCE(m.item_type, 0) = 0")
        return " AND ".join(parts) or "1"

    def chats(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.db.execute(
                "SELECT c.ROWID AS id, c.chat_identifier, c.display_name, c.service_name, "
                "COUNT(m.ROWID) AS n, MAX(m.date) AS last_date "
                "FROM chat c JOIN chat_message_join j ON j.chat_id = c.ROWID "
                f"JOIN message m ON m.ROWID = j.message_id WHERE {self._visible_filter()} "
                "GROUP BY c.ROWID ORDER BY last_date DESC"
            ).fetchall()
            members: dict[int, list[str]] = {}
            for chat_id, handle in self.db.execute(
                "SELECT chj.chat_id, h.id FROM chat_handle_join chj JOIN handle h ON h.ROWID = chj.handle_id"
            ):
                members.setdefault(chat_id, []).append(handle)
        out = []
        for r in rows:
            people = [self.person(h) for h in members.get(r["id"], [])] or [self.person(r["chat_identifier"])]
            last = apple_time(r["last_date"])
            out.append({
                "id": r["id"], "title": r["display_name"] or ", ".join(people), "people": people,
                "group": len(people) > 1, "service": r["service_name"], "count": r["n"],
                "last": last.isoformat() if last else None,
            })
        return out

    def messages(self, chat_id: int, limit: Optional[int] = None) -> list[dict[str, Any]]:
        ab = "m.attributedBody" if "attributedBody" in self.message_cols else "NULL"
        sql = (
            f"SELECT m.ROWID AS id, m.text, {ab} AS ab, m.date, m.is_from_me, h.id AS sender, "
            f"m.service FROM chat_message_join j JOIN message m ON m.ROWID = j.message_id "
            f"LEFT JOIN handle h ON h.ROWID = m.handle_id WHERE j.chat_id = ? AND {self._visible_filter()} "
            f"ORDER BY m.date, m.ROWID"
        )
        with self._lock:
            rows = self.db.execute(sql, (chat_id,)).fetchall()
            if limit:
                rows = rows[-limit:]
            ids = [r["id"] for r in rows]
            atts: dict[int, list[dict[str, Any]]] = {}
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                q = (
                    "SELECT maj.message_id, a.ROWID AS aid, a.filename, a.mime_type, a.transfer_name, a.total_bytes "
                    "FROM message_attachment_join maj JOIN attachment a ON a.ROWID = maj.attachment_id "
                    f"WHERE maj.message_id IN ({','.join('?' * len(chunk))})"
                )
                for a in self.db.execute(q, chunk):
                    rel = a["filename"] or ""
                    if rel.startswith("~/"):
                        rel = rel[2:]
                    elif rel.startswith("/var/mobile/"):
                        rel = rel[len("/var/mobile/"):]
                    atts.setdefault(a["message_id"], []).append({
                        "id": a["aid"], "domain": "MediaDomain", "rel": rel or None, "mime": a["mime_type"],
                        "name": a["transfer_name"] or (Path(a["filename"]).name if a["filename"] else "attachment"),
                        "bytes": a["total_bytes"],
                    })
        out = []
        for r in rows:
            text = (r["text"] or decode_attributed_body(r["ab"]) or "").replace(OBJ, "").strip()
            when = apple_time(r["date"])
            out.append({
                "id": r["id"], "text": text, "time": when.isoformat() if when else None,
                "from_me": bool(r["is_from_me"]), "sender": "Me" if r["is_from_me"] else self.person(r["sender"]),
                "service": r["service"], "attachments": atts.get(r["id"], []),
            })
        return out


WHATSAPP_APPS = {
    "whatsapp": ("AppDomainGroup-group.net.whatsapp.WhatsApp.shared", "WhatsApp"),
    "whatsapp_business": ("AppDomainGroup-group.net.whatsapp.WhatsAppSMB.shared", "WhatsApp Business"),
}
# ZWAMESSAGE.ZMESSAGETYPE values seen in iOS WhatsApp databases
WA_MEDIA_TYPES = {1: "Photo", 2: "Video", 3: "Voice message", 8: "Document", 11: "GIF", 15: "Sticker"}
WA_SYSTEM_TYPES = {6}  # group events (joined, left, subject changed…)


class WhatsAppSession(ChatSession):
    """WhatsApp / WhatsApp Business (AppDomainGroup-group.net.whatsapp.*.shared/ChatStorage.sqlite)."""

    kind = "whatsapp"

    def __init__(self, backup_folder: Path, password: Optional[str] = None, app: str = "whatsapp",
                 reader: Optional[BackupReader] = None) -> None:
        super().__init__(backup_folder, password, reader)
        try:
            self._setup(app)
        except BaseException:
            self.close()
            raise

    def _setup(self, app: str) -> None:
        if app not in WHATSAPP_APPS:
            raise UserFacingError("Unknown WhatsApp app.")
        self.app = app
        self.domain, self.label = WHATSAPP_APPS[app]
        store = self.workdir / "ChatStorage.sqlite"
        if not self.reader.extract(self.domain, "ChatStorage.sqlite", store):
            other = "whatsapp_business" if app == "whatsapp" else "whatsapp"
            hint = ""
            if self.reader.file_id(WHATSAPP_APPS[other][0], "ChatStorage.sqlite"):
                hint = f" This backup does contain {WHATSAPP_APPS[other][1]} chats."
            raise UserFacingError(
                f"{self.label} chats are not in this backup. Either {self.label} is not installed, or its "
                "'End-to-end encrypted backup' is on (in WhatsApp: Settings › Chats › Chat Backup). Turn that off, "
                "let WhatsApp finish, then make a new backup." + hint
            )
        self.db = self._open_db(store)
        self.cols = {t: {r[1] for r in self.db.execute(f"PRAGMA table_info({t})")}
                     for t in ("ZWAMESSAGE", "ZWACHATSESSION", "ZWAMEDIAITEM", "ZWAGROUPMEMBER", "ZWAPROFILEPUSHNAME")}
        if not self.cols["ZWAMESSAGE"] or not self.cols["ZWACHATSESSION"]:
            raise UserFacingError(f"This version of {self.label} stores chats in a format PhoneHarbor does not know yet.")
        self.push_names: dict[str, str] = {}
        if {"ZJID", "ZPUSHNAME"} <= self.cols["ZWAPROFILEPUSHNAME"]:
            self.push_names = {j: n for j, n in self.db.execute("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME") if j and n}

    def _c(self, alias: str, table: str, col: str) -> str:
        return f"{alias}.{col}" if col in self.cols.get(table, set()) else "NULL"

    def who(self, jid: Optional[str], saved_name: Optional[str] = None) -> str:
        """Best name for a WhatsApp ID: iPhone contact, then WhatsApp's saved name, then their own profile name."""
        if not jid:
            return saved_name or "Unknown"
        number = jid.split("@")[0]
        if jid.endswith("@s.whatsapp.net") or number.isdigit():
            name = self.contacts.get(handle_key("+" + number))
            if name:
                return name
        if saved_name:
            return saved_name
        if jid in self.push_names:
            return f"~{self.push_names[jid]}"
        return f"+{number}" if number.isdigit() else jid

    def _visible(self) -> str:
        return f"COALESCE(m.ZMESSAGETYPE, 0) NOT IN ({','.join(str(t) for t in WA_SYSTEM_TYPES)})"

    def chats(self) -> list[dict[str, Any]]:
        partner = self._c("s", "ZWACHATSESSION", "ZPARTNERNAME")
        with self._lock:
            rows = self.db.execute(
                f"SELECT s.Z_PK AS id, s.ZCONTACTJID AS jid, {partner} AS partner, COUNT(m.Z_PK) AS n, "
                "MAX(m.ZMESSAGEDATE) AS last FROM ZWACHATSESSION s JOIN ZWAMESSAGE m ON m.ZCHATSESSION = s.Z_PK "
                f"WHERE {self._visible()} AND COALESCE(s.ZCONTACTJID, '') NOT LIKE '%status%' "
                "GROUP BY s.Z_PK ORDER BY last DESC"
            ).fetchall()
            members: dict[int, list[str]] = {}
            if {"ZCHATSESSION", "ZMEMBERJID"} <= self.cols["ZWAGROUPMEMBER"]:
                cname = self._c("g", "ZWAGROUPMEMBER", "ZCONTACTNAME")
                for r in self.db.execute(f"SELECT g.ZCHATSESSION AS chat, g.ZMEMBERJID AS jid, {cname} AS name FROM ZWAGROUPMEMBER g"):
                    members.setdefault(r["chat"], []).append(self.who(r["jid"], r["name"]))
        out = []
        for r in rows:
            jid = r["jid"] or ""
            group = jid.endswith("@g.us")
            title = (r["partner"] or "Group") if group else self.who(jid, r["partner"])
            last = apple_time(r["last"])
            out.append({
                "id": r["id"], "title": title, "people": members.get(r["id"], []) if group else [title],
                "group": group, "service": self.label, "count": r["n"], "last": last.isoformat() if last else None,
            })
        return out

    def messages(self, chat_id: int, limit: Optional[int] = None) -> list[dict[str, Any]]:
        c = self._c
        has_members = "ZGROUPMEMBER" in self.cols["ZWAMESSAGE"] and self.cols["ZWAGROUPMEMBER"]
        has_media = "ZMEDIAITEM" in self.cols["ZWAMESSAGE"] and self.cols["ZWAMEDIAITEM"]
        sql = (
            "SELECT m.Z_PK AS id, m.ZTEXT AS text, m.ZMESSAGEDATE AS date, m.ZISFROMME AS me, "
            f"COALESCE(m.ZMESSAGETYPE, 0) AS type, {c('m', 'ZWAMESSAGE', 'ZFROMJID')} AS fromjid, "
            + (f"{c('g', 'ZWAGROUPMEMBER', 'ZMEMBERJID')} AS gjid, {c('g', 'ZWAGROUPMEMBER', 'ZCONTACTNAME')} AS gname, "
               f"{c('g', 'ZWAGROUPMEMBER', 'ZFIRSTNAME')} AS gfirst, " if has_members else "NULL AS gjid, NULL AS gname, NULL AS gfirst, ")
            + (f"{c('i', 'ZWAMEDIAITEM', 'ZMEDIALOCALPATH')} AS path, {c('i', 'ZWAMEDIAITEM', 'ZTITLE')} AS caption, "
               f"{c('i', 'ZWAMEDIAITEM', 'ZFILESIZE')} AS size, {c('i', 'ZWAMEDIAITEM', 'ZLATITUDE')} AS lat, "
               f"{c('i', 'ZWAMEDIAITEM', 'ZLONGITUDE')} AS lon, {c('i', 'ZWAMEDIAITEM', 'ZVCARDNAME')} AS vname "
               if has_media else "NULL AS path, NULL AS caption, NULL AS size, NULL AS lat, NULL AS lon, NULL AS vname ")
            + "FROM ZWAMESSAGE m "
            + ("LEFT JOIN ZWAGROUPMEMBER g ON g.Z_PK = m.ZGROUPMEMBER " if has_members else "")
            + ("LEFT JOIN ZWAMEDIAITEM i ON i.Z_PK = m.ZMEDIAITEM " if has_media else "")
            + f"WHERE m.ZCHATSESSION = ? AND {self._visible()} ORDER BY m.ZMESSAGEDATE, m.Z_PK"
        )
        with self._lock:
            chat = self.db.execute(
                f"SELECT s.ZCONTACTJID AS jid, {c('s', 'ZWACHATSESSION', 'ZPARTNERNAME')} AS partner FROM ZWACHATSESSION s WHERE s.Z_PK = ?",
                (chat_id,),
            ).fetchone()
            rows = self.db.execute(sql, (chat_id,)).fetchall()
        if limit:
            rows = rows[-limit:]
        partner_name = self.who(chat["jid"], chat["partner"]) if chat else "Unknown"
        out = []
        for r in rows:
            kind = r["type"]
            text = (r["text"] or "").strip()
            attachments = []
            if kind == 5:
                coords = f"{r['lat']:.5f}, {r['lon']:.5f}" if r["lat"] is not None and r["lon"] is not None else ""
                text = f"📍 Location {coords}".strip() + (f" – {text}" if text else "")
            elif kind == 4:
                text = f"👤 Contact card: {r['vname'] or text or 'contact'}"
            elif kind == 14 and not text:
                text = "🚫 This message was deleted"
            if r["path"]:
                path = r["path"]
                rel = path[path.find("Message/"):] if "Message/" in path else "Message/" + path.lstrip("/")
                attachments.append({
                    "id": r["id"], "domain": self.domain, "rel": rel, "name": Path(path).name,
                    "bytes": r["size"], "mime": WA_MEDIA_TYPES.get(kind),
                })
                if r["caption"] and r["caption"] != text:
                    text = f"{text}\n{r['caption']}".strip()
            elif kind in WA_MEDIA_TYPES and not text:
                text = f"[{WA_MEDIA_TYPES[kind]} not saved on the iPhone]"
            if not text and not attachments:
                continue
            if r["me"]:
                sender = "Me"
            elif r["gjid"] or r["gname"] or r["gfirst"]:
                sender = self.who(r["gjid"], r["gname"] or r["gfirst"])
            elif r["fromjid"] and r["fromjid"].endswith("@s.whatsapp.net"):
                sender = self.who(r["fromjid"])
            else:
                sender = partner_name
            when = apple_time(r["date"])
            out.append({
                "id": r["id"], "text": text, "time": when.isoformat() if when else None, "from_me": bool(r["me"]),
                "sender": sender, "service": self.label, "attachments": attachments,
            })
        return out


def open_chat_session(source: str, folder: Path, password: Optional[str], reader: Optional[BackupReader] = None) -> ChatSession:
    if source == "messages":
        return MessagesSession(folder, password, reader=reader)
    if source in WHATSAPP_APPS:
        return WhatsAppSession(folder, password, app=source, reader=reader)
    raise UserFacingError("Unknown chat source.")


# ---------------------------------------------------------------- HTML
_CSS = """
body{font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:0;background:#f4f5f7;color:#16202a}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #e3e6ea;padding:14px 22px}
header h1{font-size:18px;margin:0} header p{margin:2px 0 0;color:#5b6773;font-size:13px}
main{max-width:760px;margin:0 auto;padding:16px 18px 60px}
.day{text-align:center;color:#6b7682;font-size:12px;margin:22px 0 8px;font-weight:600}
.row{display:flex;margin:3px 0}.row.me{justify-content:flex-end}
.b{max-width:72%;padding:8px 12px;border-radius:18px;background:#e6e9ed;white-space:pre-wrap;word-wrap:break-word}
.me .b{background:#1f7a8c;color:#fff}
.who{font-size:12px;color:#5b6773;margin:8px 0 2px 12px}
.t{font-size:11px;opacity:.65;margin-top:3px}
.b img,.b video{max-width:100%;border-radius:12px;display:block;margin-top:4px}
.b a{color:inherit}.file{font-size:13px}
table{border-collapse:collapse;width:100%;background:#fff;border-radius:10px;overflow:hidden}
td,th{padding:10px 14px;border-bottom:1px solid #eef0f2;text-align:left}th{background:#fafbfc;font-size:13px;color:#5b6773}
"""


def _link(path: str) -> str:
    """A relative file path as a link: URL-encoded first (a "#" or "%" in a name broke the link), then escaped."""
    from urllib.parse import quote

    return html.escape(quote(path.replace("\\", "/")))


def _attachment_html(a: dict[str, Any]) -> str:
    local = a.get("local")
    name = html.escape(a.get("name") or "attachment")
    if not local:
        return f'<div class="file">📎 {name} (not in this backup)</div>'
    href = _link(a.get("view") or local)
    ext = Path(local).suffix.lower()
    if ext in IMAGE_EXT:
        return f'<a href="{_link(local)}"><img loading="lazy" src="{href}" alt="{name}"></a>'
    if ext in VIDEO_EXT:
        return f'<video controls preload="none" src="{_link(local)}"></video>'
    if ext in AUDIO_EXT:
        return f'<audio controls preload="none" src="{_link(local)}"></audio>'
    return f'<div class="file">📎 <a href="{_link(local)}">{name}</a></div>'


def render_chat_html(chat: dict[str, Any], msgs: list[dict[str, Any]], with_attachments: bool) -> str:
    parts = [
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>",
        f"<title>{html.escape(chat['title'])}</title><style>{_CSS}</style>",
        f"<header><h1>{html.escape(chat['title'])}</h1><p>{len(msgs)} messages"
        + (f" · {html.escape(', '.join(chat['people']))}" if chat.get("group") else "")
        + "</p></header><main>",
    ]
    last_day = None
    last_sender = None
    for m in msgs:
        t = datetime.fromisoformat(m["time"]) if m["time"] else None
        day = t.strftime("%A, %d %B %Y") if t else "Unknown date"
        if day != last_day:
            parts.append(f'<div class="day">{day}</div>')
            last_day, last_sender = day, None
        if chat.get("group") and not m["from_me"] and m["sender"] != last_sender:
            parts.append(f'<div class="who">{html.escape(m["sender"])}</div>')
        last_sender = m["sender"]
        body = html.escape(m["text"]) if m["text"] else ""
        if with_attachments:
            body += "".join(_attachment_html(a) for a in m["attachments"])
        elif m["attachments"]:
            body += "".join(f'<div class="file">📎 {html.escape(a["name"])}</div>' for a in m["attachments"])
        when = t.strftime("%H:%M") if t else ""
        cls = "row me" if m["from_me"] else "row"
        parts.append(f'<div class="{cls}"><div class="b">{body or "&nbsp;"}<div class="t">{when}</div></div></div>')
    parts.append("</main>")
    return "".join(parts)


def render_index_html(label: str, device: str, rows: list[tuple[dict[str, Any], str, int]]) -> str:
    trs = "".join(
        f"<tr><td><a href='{_link(folder + '/chat.html')}'>{html.escape(chat['title'])}</a></td>"
        f"<td>{count}</td><td>{html.escape((chat.get('last') or '')[:10])}</td></tr>"
        for chat, folder, count in rows
    )
    return (
        "<!doctype html><meta charset=utf-8>"
        f"<title>{html.escape(label)} from {html.escape(device)}</title><style>{_CSS}</style>"
        f"<header><h1>{html.escape(label)} from {html.escape(device)}</h1><p>{len(rows)} conversations · exported by PhoneHarbor</p></header>"
        f"<main><table><tr><th>Conversation</th><th>Messages</th><th>Last message</th></tr>{trs}</table></main>"
    )


# ---------------------------------------------------------------- sessions
class Sessions:
    def __init__(self) -> None:
        self._open: dict[str, ChatSession] = {}

    def add(self, s: ChatSession) -> None:
        self._open[s.id] = s

    def get(self, sid: str) -> ChatSession:
        s = self._open.get(sid)
        if s is None:
            raise UserFacingError("That backup was closed. Open it again.")
        return s

    def close(self, sid: str) -> None:
        s = self._open.pop(sid, None)
        if s:
            s.close()

    def close_all(self) -> None:
        for sid in list(self._open):
            self.close(sid)

    def ids_for(self, folder: Path) -> list[str]:
        """Ids of the open chat/data sessions on this backup."""
        target, found = Path(folder).resolve(), []
        for sid, s in list(self._open.items()):
            try:
                if Path(s.folder).resolve() == target:
                    found.append(sid)
            except (AttributeError, OSError):
                pass
        return found

    def close_for(self, folder: Path) -> list[str]:
        """Close every open chat/data session on this backup (Windows cannot move a folder whose files are open).
        Returns the ids that were closed."""
        closed = self.ids_for(folder)
        for sid in closed:
            self.close(sid)
        return closed
