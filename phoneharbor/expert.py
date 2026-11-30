"""Expert tools on an opened backup: view any file, recover deleted text, find other chat apps.

Everything is read-only: the backup is never changed.
"""
from __future__ import annotations

import base64
import hashlib
import plistlib
import re
import shutil
import sqlite3
import struct
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from . import system
from .backupdata import SOURCES, DataSession, _cols, note_text_from_blob
from .errors import UserFacingError
from .messages import SMS_DB, WHATSAPP_APPS, safe_name

# ---------------------------------------------------------------- file viewer
MAX_TEXT = 400_000
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".heic", ".heif", ".webp", ".tif", ".tiff"}


def _extract_for_view(s: DataSession, domain: str, rel: str) -> Path:
    if not s.reader.file_id(domain, rel):
        raise UserFacingError("That file is not in this backup.")
    key = hashlib.sha1(f"{domain}/{rel}".encode()).hexdigest()[:16]
    out = s.workdir / "view" / f"{key}{Path(rel).suffix.lower()}"
    if not out.exists() and not s.reader.extract(domain, rel, out):
        raise UserFacingError("That file could not be read from the backup.")
    return out


def _jsonable(v: Any, depth: int = 0) -> Any:
    if depth > 12:
        return "…"
    if isinstance(v, dict):
        return {str(k): _jsonable(x, depth + 1) for k, x in list(v.items())[:500]}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x, depth + 1) for x in v[:500]]
    if isinstance(v, bytes):
        return {"$bytes": len(v), "hex": v[:48].hex()}
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, plistlib.UID):
        return {"$uid": v.data}
    return v


def _q(name) -> str:
    """An SQLite table or column name in quotes, with any quote inside doubled (a table named we"ird crashed the list)."""
    return '"' + str(name).replace('"', '""') + '"'


def view_file(s: DataSession, domain: str, rel: str) -> dict[str, Any]:
    """What is this file, and what is in it? Plist tree, database tables, text, image or a hex preview."""
    path = _extract_for_view(s, domain, rel)
    head = path.open("rb").read(16)
    size = path.stat().st_size
    base = {"domain": domain, "path": rel, "size": size, "name": Path(rel).name}
    if head.startswith(b"SQLite format 3"):
        con = sqlite3.connect(system.ro_uri(path), uri=True)
        try:
            tables = []
            for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"):
                try:
                    n = con.execute(f'SELECT COUNT(*) FROM {_q(name)}').fetchone()[0]
                except sqlite3.DatabaseError:
                    n = None
                tables.append({"name": name, "rows": n})
        finally:
            con.close()
        return {**base, "kind": "sqlite", "tables": tables}
    if head.startswith(b"bplist00") or (head.lstrip().startswith(b"<?xml") and b"plist" in path.open("rb").read(400)):
        try:
            data = plistlib.loads(path.read_bytes())
            return {**base, "kind": "plist", "value": _jsonable(data)}
        except Exception:  # noqa: BLE001
            pass
    if path.suffix.lower() in IMAGE_EXT or head[:3] == b"\xff\xd8\xff" or head[:8] == b"\x89PNG\r\n\x1a\n":
        return {**base, "kind": "image"}
    raw = path.read_bytes()[:MAX_TEXT]
    try:
        text = raw.decode("utf-8")
        if sum(ch.isprintable() or ch in "\n\r\t" for ch in text[:4000]) / max(1, len(text[:4000])) > 0.95:
            return {**base, "kind": "text", "text": text, "truncated": size > MAX_TEXT}
    except UnicodeDecodeError:
        pass
    return {**base, "kind": "binary", "hex": raw[:1024].hex()}


def sqlite_rows(s: DataSession, domain: str, rel: str, table: str, offset: int = 0, limit: int = 100) -> dict[str, Any]:
    path = _extract_for_view(s, domain, rel)
    con = sqlite3.connect(system.ro_uri(path), uri=True)
    try:
        names = {n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if table not in names:  # only tables that exist; never free-form SQL
            raise UserFacingError("That table is not in this database.")
        q = '"' + table.replace('"', '""') + '"'
        cur = con.execute(f"SELECT * FROM {q} LIMIT ? OFFSET ?", (max(1, min(limit, 500)), max(0, offset)))
        cols = [d[0] for d in cur.description]
        rows = []
        for r in cur.fetchall():
            out = []
            for v in r:
                if isinstance(v, bytes):
                    out.append(f"‹{len(v)} bytes›")
                elif isinstance(v, str) and len(v) > 500:
                    out.append(v[:500] + "…")
                else:
                    out.append(v)
            rows.append(out)
        total = con.execute(f"SELECT COUNT(*) FROM {q}").fetchone()[0]
    finally:
        con.close()
    return {"columns": cols, "rows": rows, "offset": offset, "total": total}


def image_preview(s: DataSession, domain: str, rel: str) -> tuple[Path, str]:
    path = _extract_for_view(s, domain, rel)
    if path.suffix.lower() in (".heic", ".heif", ".tif", ".tiff"):
        jpg = path.with_suffix(".preview.jpg")
        if not jpg.exists():
            system.convert_image(path, jpg, "jpeg", 85, 1600)
        if jpg.exists():
            return jpg, "image/jpeg"
    head = path.open("rb").read(8)
    mime = "image/png" if head.startswith(b"\x89PNG") else "image/gif" if head.startswith(b"GIF8") else "image/jpeg"
    return path, mime


# ---------------------------------------------------------------- deleted text recovery
RECOVER_SOURCES = {
    "messages": ("Messages", [SMS_DB]),
    "whatsapp": ("WhatsApp", [(WHATSAPP_APPS["whatsapp"][0], "ChatStorage.sqlite")]),
    "notes": ("Notes", SOURCES["notes"]),
    "calls": ("Call history", SOURCES["calls"]),
}
_TEXT_RUN = re.compile(r"[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f�]{6,}")
_UUID_PREFIX = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
_NOISE = re.compile(
    r"^(CREATE (TABLE|INDEX|TRIGGER|VIEW)|INSERT INTO|SELECT |[0-9A-F]{8}-[0-9A-F]{4}-|iMessage;|SMS;|tel:|mailto:|"
    r"[A-Za-z0-9+/=]{30,}$|com\.apple\.|bplist|NS[A-Z][A-Za-z]+$|streamtyped|\$classes|\$objects)", re.I)


def _free_regions(data: bytes) -> list[tuple[str, bytes]]:
    """Bytes SQLite no longer uses: whole free pages, plus unused space and freeblocks inside table pages."""
    if not data.startswith(b"SQLite format 3\x00") or len(data) < 100:
        return []
    page_size = struct.unpack(">H", data[16:18])[0]
    page_size = 65536 if page_size == 1 else page_size
    pages = len(data) // page_size
    regions: list[tuple[str, bytes]] = []
    # 1. freelist (trunk + leaf pages)
    trunk = struct.unpack(">I", data[32:36])[0]
    seen = set()
    while 0 < trunk <= pages and trunk not in seen:
        seen.add(trunk)
        start = (trunk - 1) * page_size
        page = data[start:start + page_size]
        nxt, count = struct.unpack(">II", page[:8])
        regions.append(("free page", page[8 + 4 * min(count, (page_size - 8) // 4):]))
        for i in range(min(count, (page_size - 8) // 4)):
            leaf = struct.unpack(">I", page[8 + 4 * i:12 + 4 * i])[0]
            if 0 < leaf <= pages and leaf not in seen:
                seen.add(leaf)
                regions.append(("free page", data[(leaf - 1) * page_size:leaf * page_size]))
        trunk = nxt
    # 2. inside b-tree pages: the gap before the cell area, and freeblocks
    for n in range(1, pages + 1):
        if n in seen:
            continue
        start = (n - 1) * page_size
        hdr = start + (100 if n == 1 else 0)
        kind = data[hdr] if hdr < len(data) else 0
        if kind not in (2, 5, 10, 13):
            continue
        first_free, cells, content = struct.unpack(">HHH", data[hdr + 1:hdr + 7])
        content = 65536 if content == 0 else content
        ptr_end = (hdr - start) + (12 if kind in (2, 5) else 8) + 2 * cells
        if start + content <= start + page_size and content > ptr_end:
            regions.append(("unused space", data[start + ptr_end:start + content]))
        fb, hops = first_free, 0
        while 0 < fb < page_size - 4 and hops < 1000:
            nxt, size = struct.unpack(">HH", data[start + fb:start + fb + 4])
            regions.append(("freed record", data[start + fb + 4:start + fb + max(4, size)]))
            fb, hops = nxt, hops + 1
    return regions


def _texts_from(region: bytes, min_len: int) -> list[str]:
    out = []
    text = region.decode("utf-8", "replace")
    for m in _TEXT_RUN.finditer(text):
        t = _UUID_PREFIX.sub("", m.group()).strip()  # record IDs sit right before the text
        if len(t) < min_len or _NOISE.search(t):
            continue
        letters = sum(ch.isalpha() for ch in t)
        spaces = t.count(" ")
        if letters < max(4, len(t) * 0.45):  # mostly letters: words, not binary noise
            continue
        if len(t) < 25 and (spaces == 0 or (letters + spaces) / len(t) < 0.8):  # short runs must look like words
            continue
        out.append(t)
    # Notes store bodies gzip-compressed: try to unpack any compressed leftovers too.
    for m in re.finditer(rb"\x1f\x8b\x08", region):
        try:
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            raw = d.decompress(region[m.start():m.start() + 200_000])
        except zlib.error:
            continue
        txt = note_text_from_blob(zlib.compress(raw)) if raw else None
        if txt and len(txt.strip()) >= min_len:
            out.append(txt.strip())
    return out


def recover_deleted(s: DataSession, source: str, min_len: int = 8) -> dict[str, Any]:
    if source not in RECOVER_SOURCES:
        raise UserFacingError("PhoneExport cannot look for deleted items there.")
    label, candidates = RECOVER_SOURCES[source]
    path = None
    for domain, rel in candidates:
        target = s.workdir / "recover" / f"{source}.sqlite"
        if s.reader.extract(domain, rel, target, journal=False):
            path = target
            break
    if path is None:
        return {"source": source, "label": label, "found": False, "items": []}
    data = path.read_bytes()
    live = _live_texts(path, source)
    items, seen = [], set()
    for where, region in _free_regions(data):
        for t in _texts_from(region, min_len):
            key = re.sub(r"\s+", " ", t).strip()
            if key in seen or any(key in l or l in key for l in live if len(l) >= min_len):
                continue
            seen.add(key)
            items.append({"text": key, "where": where})
    return {"source": source, "label": label, "found": True, "items": items[:2000],
            "note": "Leftovers found in unused parts of the database. They can be partial or mixed up, and many deleted "
                    "items are gone for good."}


def _live_texts(path: Path, source: str) -> set[str]:
    """Text that still exists, so it is not reported as deleted."""
    out: set[str] = set()
    con = sqlite3.connect(system.ro_uri(path), uri=True)
    try:
        if source == "messages" and _cols(con, "message"):
            out |= {t for (t,) in con.execute("SELECT text FROM message WHERE text IS NOT NULL")}
        elif source == "whatsapp" and _cols(con, "ZWAMESSAGE"):
            out |= {t for (t,) in con.execute("SELECT ZTEXT FROM ZWAMESSAGE WHERE ZTEXT IS NOT NULL")}
            if "ZPARTNERNAME" in _cols(con, "ZWACHATSESSION"):
                out |= {t for (t,) in con.execute("SELECT ZPARTNERNAME FROM ZWACHATSESSION WHERE ZPARTNERNAME IS NOT NULL")}
        elif source == "notes" and _cols(con, "ZICNOTEDATA"):
            for (blob,) in con.execute("SELECT ZDATA FROM ZICNOTEDATA"):
                t = note_text_from_blob(blob)
                if t:
                    out.add(re.sub(r"\s+", " ", t).strip())
    except sqlite3.DatabaseError:
        pass
    finally:
        con.close()
    return {re.sub(r"\s+", " ", t).strip() for t in out if isinstance(t, str)}


# ---------------------------------------------------------------- other chat apps
CHAT_APPS = {
    "Viber": ["com.viber", "group.viber.share.container"],
    "LINE": ["jp.naver.line", "group.com.linecorp.line"],
    "Telegram": ["ph.telegra.Telegraph", "group.ph.telegra.Telegraph"],
    "Signal": ["org.whispersystems.signal", "group.org.whispersystems.signal.group"],
    "WeChat": ["com.tencent.xin"],
    "Messenger": ["com.facebook.Messenger", "group.com.facebook.Messenger"],
    "Kik": ["com.kik.chat"],
    "Snapchat": ["com.toyopagroup.picaboo"],
    "Skype": ["com.skype.skype", "com.skype.SkypeForiPhone"],
    "Discord": ["com.hammerandchisel.discord"],
    "Instagram": ["com.burbn.instagram"],
    "Tinder": ["com.cardify.tinder"],
    "Tango": ["com.sgiggle.Tango"],
    "Hike": ["com.bsb.hike"],
}


def _app_domains(s: DataSession, ids: list[str]) -> list[str]:
    wanted = {f"AppDomain-{i}" for i in ids} | {f"AppDomainGroup-{i}" for i in ids} | {f"AppDomainPlugin-{i}" for i in ids}
    return [d["domain"] for d in s.domains() if d["domain"] in wanted
            or any(d["domain"].startswith(f"AppDomainPlugin-{i}.") for i in ids)]


def chat_apps(s: DataSession) -> list[dict[str, Any]]:
    out = []
    for name, ids in CHAT_APPS.items():
        domains = _app_domains(s, ids)
        if not domains:
            continue
        with s.reader._lock:
            rows = s.reader._db.execute(
                f"SELECT relativePath, file FROM Files WHERE flags = 1 AND domain IN ({','.join('?' * len(domains))})", domains
            ).fetchall()
        from .backupdata import _file_meta

        size = sum((_file_meta(blob)[0] or 0) for _, blob in rows)
        dbs = sorted({rel for rel, _ in rows if re.search(r"\.(sqlite|db|sqlite3|data)$", rel, re.I)})
        out.append({"app": name, "domains": domains, "files": len(rows), "size": size, "databases": dbs[:30]})
    return out


def save_app_data(s: DataSession, app: str, dest_root: Path) -> dict[str, Any]:
    if app not in CHAT_APPS:
        raise UserFacingError("Unknown app.")
    domains = _app_domains(s, CHAT_APPS[app])
    if not domains:
        raise UserFacingError(f"{app} is not in this backup.")
    out = dest_root / safe_name(f"{app} data - {s.device_name} - {datetime.now():%Y-%m-%d %H.%M}", 120)
    n = 0
    for domain in domains:
        with s.reader._lock:
            rels = [r for (r,) in s.reader._db.execute("SELECT relativePath FROM Files WHERE flags = 1 AND domain = ?", (domain,))]
        for rel in rels:
            parts = [safe_name(p, 120) for p in Path(rel).parts if p not in ("..", ".", "/")]
            target = out.joinpath(safe_name(domain, 120), *parts)
            if s.reader.extract(domain, rel, target, journal=False):
                n += 1
    (out / "README.txt").write_text(
        f"Raw {app} data copied from an iPhone backup by PhoneExport.\n"
        "PhoneExport cannot show these chats yet; the databases can be opened with any SQLite viewer.\n", encoding="utf-8")
    return {"folder": str(out), "files": n}


def tidy_view_cache(s: DataSession) -> None:
    shutil.rmtree(s.workdir / "view", ignore_errors=True)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


# ---------------------------------------------------------------- reading other chat apps (automatic)
_TEXT_COL = re.compile(r"^z?(text|body|message|content|msg|messagetext|body_text|message_text)$", re.I)
_TIME_COL = re.compile(r"^z?(date|timestamp|createtime|create_time|time|sentdate|sent_at|createdat|created_at|datesent|received|messagedate|message_date)$", re.I)
_ME_COL = re.compile(r"^z?(isfromme|is_from_me|outgoing|isoutgoing|is_outgoing|isincoming|is_incoming|des)$", re.I)
_CONV_COL = re.compile(r"^z?(conversation|chat|chatsession|thread|talker|conversationid|conversation_id|chat_id|chatid)$", re.I)
_SENDER_COL = re.compile(r"^z?(sender|from|author|user|member|participant|fromjid|sender_id|senderid)$", re.I)
_NAME_COL = ("ZNAME", "ZTITLE", "ZDISPLAYNAME", "ZDISPLAY_NAME", "name", "title", "display_name")


def _to_time(v: Any) -> Optional[str]:
    """Chat apps store time in different units. Pick the unit from the size of the number."""
    from datetime import timedelta, timezone

    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x <= 0:
        return None
    apple = datetime(2001, 1, 1, tzinfo=timezone.utc)
    unix = datetime(1970, 1, 1, tzinfo=timezone.utc)
    if x > 1e17:
        base, secs = apple, x / 1e9  # Apple nanoseconds (Messages, newer Core Data)
    elif x > 1e14:
        base, secs = unix, x / 1e6  # Unix microseconds
    elif x > 1e11:
        base, secs = unix, x / 1e3  # Unix milliseconds (LINE, many Android-born apps)
    elif x > 9.8e8:
        base, secs = unix, x  # Unix seconds (WeChat)
    else:
        base, secs = apple, x  # Apple seconds (Core Data: Viber, Kik, WhatsApp)
    try:
        d = base + timedelta(seconds=secs)
    except OverflowError:
        return None
    return d.astimezone().isoformat() if 2001 <= d.year <= 2100 else None


def _app_sqlite_files(s: DataSession, app: str) -> list[tuple[str, str, Path]]:
    domains = _app_domains(s, CHAT_APPS[app])
    out = []
    if not domains:
        return out
    with s.reader._lock:
        rows = s.reader._db.execute(
            f"SELECT domain, relativePath FROM Files WHERE flags = 1 AND domain IN ({','.join('?' * len(domains))})", domains).fetchall()
    for i, (domain, rel) in enumerate(rows):
        if re.search(r"\.(png|jpe?g|gif|heic|mp4|mov|m4a|plist|json|txt|log|webp|pdf|opus|aac|zip)$", rel, re.I):
            continue
        target = s.workdir / "chatapps" / app / f"{i}.db"
        if not target.exists() and not s.reader.extract(domain, rel, target):
            continue
        with open(target, "rb") as fh:
            if fh.read(16).startswith(b"SQLite format 3"):
                out.append((domain, rel, target))
    return out


def _chat_tables(con: sqlite3.Connection) -> list[dict[str, Any]]:
    specs = []
    for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
        cols = [r[1] for r in con.execute(f'PRAGMA table_info({_q(table)})')]
        text = next((c for c in cols if _TEXT_COL.match(c)), None)
        when = next((c for c in cols if _TIME_COL.match(c)), None)
        if not text or not when:
            continue
        try:
            n = con.execute(f'SELECT COUNT(*) FROM {_q(table)} WHERE {_q(text)} IS NOT NULL AND {_q(text)} != \'\'').fetchone()[0]
        except sqlite3.DatabaseError:
            continue
        if n:
            specs.append({"table": table, "text": text, "time": when, "count": n,
                          "me": next((c for c in cols if _ME_COL.match(c)), None),
                          "conv": next((c for c in cols if _CONV_COL.match(c)), None),
                          "sender": next((c for c in cols if _SENDER_COL.match(c)), None)})
    return specs


def _conv_titles(con: sqlite3.Connection, conv_col: Optional[str]) -> dict[Any, str]:
    """Core Data apps keep conversations in a Z<NAME> table whose name matches the foreign-key column."""
    if not conv_col:
        return {}
    table = conv_col.upper()
    cols = _cols(con, table)
    name = next((c for c in _NAME_COL if c in cols), None)
    if not name or "Z_PK" not in cols:
        return {}
    return {pk: str(t) for pk, t in con.execute(f'SELECT Z_PK, {_q(name)} FROM {_q(table)}') if t}


def app_chats(s: DataSession, app: str) -> list[dict[str, Any]]:
    """Every conversation PhoneExport can find in the app's databases, by looking for message-like tables."""
    if app not in CHAT_APPS:
        raise UserFacingError("Unknown app.")
    chats = []
    for idx, (domain, rel, path) in enumerate(_app_sqlite_files(s, app)):
        con = sqlite3.connect(system.ro_uri(path), uri=True)
        try:
            for spec in _chat_tables(con):
                t, tx, tm = spec["table"], spec["text"], spec["time"]
                titles = _conv_titles(con, spec["conv"])
                if spec["conv"]:
                    groups = con.execute(f'SELECT {_q(spec["conv"])}, COUNT(*), MAX({_q(tm)}) FROM {_q(t)} WHERE {_q(tx)} IS NOT NULL AND {_q(tx)} != \'\' GROUP BY 1').fetchall()
                else:
                    groups = [(None, spec["count"], con.execute(f'SELECT MAX({_q(tm)}) FROM {_q(t)}').fetchone()[0])]
                for conv, n, last in groups:
                    if conv is None and spec["conv"]:
                        title = "Other messages"
                    elif conv is not None:
                        title = titles.get(conv) or f"Conversation {conv}"
                    else:
                        title = re.sub(r"^Chat_", "Chat ", t)[:40]
                    chats.append({"key": f"{idx}|{t}|{'' if conv is None else conv}", "title": title, "count": n,
                                  "last": _to_time(last), "source": f"{rel} › {t}", "group": False, "people": [title], "service": app})
        finally:
            con.close()
    chats.sort(key=lambda c: c["last"] or "", reverse=True)
    return chats


def app_messages(s: DataSession, app: str, key: str, limit: Optional[int] = None) -> list[dict[str, Any]]:
    idx_s, table, conv = key.split("|", 2)
    files = _app_sqlite_files(s, app)
    try:
        _, _, path = files[int(idx_s)]
    except (ValueError, IndexError):
        raise UserFacingError("That conversation is no longer available. Open the backup again.") from None
    con = sqlite3.connect(system.ro_uri(path), uri=True)
    try:
        spec = next((x for x in _chat_tables(con) if x["table"] == table), None)
        if not spec:
            raise UserFacingError("That conversation is no longer available.")
        cols = [f'{_q(spec["text"])}', f'{_q(spec["time"])}', f'{_q(spec["me"])}' if spec["me"] else "NULL", f'{_q(spec["sender"])}' if spec["sender"] else "NULL"]
        where = f'{_q(spec["text"])} IS NOT NULL AND {_q(spec["text"])} != \'\''
        args: list[Any] = []
        if spec["conv"] and conv != "":
            where += f' AND CAST({_q(spec["conv"])} AS TEXT) = ?'
            args.append(conv)
        elif spec["conv"]:
            where += f' AND {_q(spec["conv"])} IS NULL'
        rows = con.execute(f'SELECT {", ".join(cols)} FROM {_q(table)} WHERE {where} ORDER BY {_q(spec["time"])}', args).fetchall()
    finally:
        con.close()
    if limit:
        rows = rows[-limit:]
    me_col = (spec["me"] or "").lower().lstrip("z")
    out = []
    for i, (text, when, me, sender) in enumerate(rows):
        if me_col == "des":
            from_me = me == 0  # WeChat: 0 = sent by me
        elif "incoming" in me_col:
            from_me = not bool(me)
        else:
            from_me = bool(me) if me is not None else False
        body = text.decode("utf-8", "replace") if isinstance(text, bytes) else str(text)
        out.append({"id": i, "text": body, "time": _to_time(when), "from_me": from_me,
                    "sender": "Me" if from_me else (str(sender) if sender not in (None, "") else ("Them" if me is not None else "")),
                    "service": app, "attachments": []})
    return out


def export_app_chats(job, s: DataSession, app: str, dest_root: Path, make_pdf: bool = False) -> dict[str, Any]:
    from .messages import render_chat_html, render_index_html

    chats = app_chats(s, app)
    if not chats:
        raise UserFacingError(f"PhoneExport found no readable {app} messages in this backup.")
    out = dest_root / safe_name(f"{app} - {s.device_name} - {datetime.now():%Y-%m-%d %H.%M}", 120)
    out.mkdir(parents=True, exist_ok=True)
    rows, total = [], 0
    for n, chat in enumerate(chats, 1):
        job.update(progress=100 * (n - 1) / len(chats), detail=f"Exporting “{chat['title']}” ({n} of {len(chats)})")
        msgs = app_messages(s, app, chat["key"])
        total += len(msgs)
        folder = out / safe_name(f"{chat['title']} [{n}]")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "chat.html").write_text(render_chat_html(chat, msgs, False), encoding="utf-8")
        import csv

        with open(folder / "chat.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["time", "sender", "text"])
            w.writerows([[m["time"] or "", m["sender"], m["text"]] for m in msgs])
        if make_pdf:
            try:
                from .pdf import html_to_pdf

                html_to_pdf(folder / "chat.html", folder / f"{safe_name(chat['title'])}.pdf")
            except Exception:  # noqa: BLE001
                pass
        rows.append((chat, folder.name, len(msgs)))
    (out / "index.html").write_text(render_index_html(app, s.device_name, rows), encoding="utf-8")
    return {"folder": str(out), "chats": len(chats), "messages": total}
