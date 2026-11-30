"""Sample backups: a small backup that keeps the data you read (messages, chats, contacts, notes…)
plus a few photos and attachments, and throws everything else away as it arrives.

Why it takes as long as a full backup: Apple's backup is decided by the iPhone. It sends every file
and only sends the index (Manifest.db) at the very end, so PhoneExport cannot ask for less; it can
only choose what to keep. A sample can be read and exported but NEVER restored onto a phone
(files are missing on purpose), so it lives in its own folder and is never offered for restore.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from . import backups
from .errors import UserFacingError
from .jobs import Job

log = logging.getLogger("phoneharbor.sample")

GB = 1_000_000_000
BUDGET_BYTES = 3 * GB  # databases beyond the essentials and sample files stop here
P = r"(?:^|[/-])"  # device names look like "HomeDomain-Library/..." or ".../Library/..."; match either
WAL = r"(?:-wal|-shm)?$"

# Always kept: what PhoneExport's readers open (Messages, WhatsApp, contacts, calls, notes, calendar,
# Safari, voicemail, voice memos, reminders, Places, Health) and small settings files.
ESSENTIAL = [re.compile(x, re.I) for x in (
    P + r"Library/SMS/sms\.db" + WAL,
    P + r"Library/AddressBook/AddressBook(?:Images)?\.sqlitedb" + WAL,
    P + r"Library/CallHistoryDB/CallHistory\.storedata" + WAL,
    P + r"NoteStore\.sqlite" + WAL, P + r"Library/Notes/notes\.sqlite" + WAL,
    P + r"Library/Calendar/Calendar\.sqlitedb" + WAL,
    P + r"Library/Safari/(?:History|Bookmarks)\.db" + WAL,
    P + r"Library/Voicemail/voicemail\.db" + WAL,
    P + r"(?:CloudRecordings|Recordings)\.db" + WAL,
    P + r"Library/Reminders/Container_v1/Stores/[^/]+\.sqlite" + WAL,
    P + r"(?:ChatStorage|ContactsV2|CallHistory)\.sqlite" + WAL,
    P + r"PhotoData/Photos\.sqlite" + WAL,
    P + r"healthdb(?:_secure)?\.sqlite" + WAL,
    r"\.plist$",
)]
# Kept while under the budget: every other app's databases (Viber, Telegram, WeChat… readers use them).
DATABASE = re.compile(r"\.(?:sqlite3?|db|sqlitedb|storedata|realm)" + WAL, re.I)
# A handful of each kind of attachment, so exports and previews can be checked on real files.
SAMPLES = [
    ("Message photos", re.compile(P + r"Library/SMS/Attachments/.+\.(?:jpe?g|heic|png|gif)$", re.I), 30),
    ("WhatsApp media", re.compile(P + r"Message/Media/.+\.(?:jpe?g|webp|opus|thumb)$", re.I), 30),
    ("Photos", re.compile(P + r"Media/DCIM/.+\.(?:jpe?g|heic|png)$", re.I), 20),
    ("Voice memos", re.compile(P + r"Recordings/.+\.(?:m4a|qta)$", re.I), 5),
    ("Voicemail", re.compile(P + r"Voicemail/.+\.amr$", re.I), 5),
]


class SampleFilter:
    """Decides, file by file as the iPhone sends them, what the sample keeps."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.kept = 0
        self.dropped = 0
        self.kept_bytes = 0
        self.groups = {name: 0 for name, _, _ in SAMPLES}
        self._sizes: dict[str, int] = {}
        self.first_names: list[str] = []

    def __call__(self, f) -> bool:  # pymobiledevice3 BackupFile
        name = f.device_name or ""
        if len(self.first_names) < 15:
            self.first_names.append(name)
            if len(self.first_names) == 15:
                log.info("first device names: %s", self.first_names)
        keep = self._decide(name)
        if keep:
            self.kept += 1
        else:
            self.dropped += 1
        return keep

    def _decide(self, name: str) -> bool:
        if any(r.search(name) for r in ESSENTIAL):
            return True
        if self.kept_bytes >= BUDGET_BYTES:
            return False
        if DATABASE.search(name):
            return True
        for group, rx, limit in SAMPLES:
            if rx.search(name):
                if self.groups[group] < limit:
                    self.groups[group] += 1
                    return True
                return False
        return False

    def received(self, file_name: str, other: str) -> None:
        """Called after each stored file (and after the iPhone moves one); keeps the size count."""
        if other in self._sizes:  # a move: same bytes, new place
            self._sizes[file_name] = self._sizes.pop(other)
            return
        try:
            size = (self.folder.parent / file_name).stat().st_size
        except OSError:
            size = 0
        self._sizes[file_name] = size
        self.kept_bytes += size


def _service_class():
    from pymobiledevice3.exceptions import ConnectionTerminatedError
    from pymobiledevice3.services.device_link import DeviceLink
    from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

    class RoomyLink(DeviceLink):
        async def get_free_disk_space(self, _message) -> None:
            # Before it starts, the iPhone checks there is room for EVERYTHING it will send. A sample keeps
            # only a little of it, so answer with a large figure; PhoneExport's own guard watches the real
            # free space and stops long before the disk fills.
            self._reported_free_space = 64 * 10**12
            await self.status_response(0, status_dict=self._reported_free_space)

    class SampleService(Mobilebackup2Service):
        sample: Optional[SampleFilter] = None

        @asynccontextmanager
        async def device_link(self, backup_directory: Path, filter_callback=None, password: str = ""):
            await self.connect()
            dl = RoomyLink(self._service, backup_directory,
                           preserve_file=lambda fn, dn: self.should_preserve_backup_file(fn, dn, filter_callback),
                           post_file_receive=self.sample.received if self.sample else None)
            await dl.version_exchange()
            await self.version_exchange(dl)
            try:
                yield dl
            finally:
                with suppress(ConnectionTerminatedError):
                    await dl.disconnect()

    return SampleService


async def run_sample_backup(job: Job, devices, udid: str) -> dict[str, Any]:
    root = backups.sample_root()
    folder = root / udid
    shutil.rmtree(folder, ignore_errors=True)  # a sample is always made from scratch
    root.mkdir(parents=True, exist_ok=True)
    location = backups.describe_location(root)
    reserve = backups.reserve_gb(location)
    free = backups._free_gb(root)
    if free is not None and free < reserve + 3:
        raise UserFacingError(f"A data-only backup needs about 3 GB, and {reserve:g} GB must stay free on {location['name']}. "
                              f"Only {free:.0f} GB is free now.")
    flt = SampleFilter(folder)
    service_cls = _service_class()
    ld = await devices.paired_lockdown(udid)
    started = datetime.now(timezone.utc)
    stopped = False
    try:
        async with service_cls(ld) as mb:
            mb.sample = flt
            encrypted = await mb.get_will_encrypt()
            job.update(progress=0, detail="Data-only backup… Look at the iPhone: when it asks for its passcode, enter it within 30 seconds.")

            def on_progress(pct: Any) -> None:
                try:
                    job.update(progress=float(pct), detail=f"Data-only backup… {float(pct):.0f}% · kept {flt.kept_bytes / GB:.2f} GB "
                                                           f"({flt.kept} files), skipped {flt.dropped} files")
                except (TypeError, ValueError):
                    pass

            stopped = await backups.watch_space(
                mb.backup(full=True, backup_directory=root, progress_callback=on_progress, filter_callback=flt), root, reserve)
    except BaseException:
        log.info("sample stopped; first device names seen: %s", flt.first_names)
        shutil.rmtree(folder, ignore_errors=True)
        raise
    log.info("sample done; first device names seen: %s", flt.first_names)
    if stopped:
        shutil.rmtree(folder, ignore_errors=True)
        raise UserFacingError(f"Stopped the data-only backup before {location['name']} ran out of space. It was removed; "
                              "nothing on the iPhone was changed.")
    summary = {"sample": True, "made": started.isoformat(), "finished": datetime.now(timezone.utc).isoformat(),
               "kept_files": flt.kept, "kept_gb": round(flt.kept_bytes / GB, 2), "skipped_files": flt.dropped,
               "samples": flt.groups, "encrypted": bool(encrypted),
               "note": "Data-only backup: for reading and exporting only. Files were left out on purpose, so it can never restore a phone."}
    (folder / backups.SAMPLE_MARKER).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    backups._size_cache.pop(str(folder), None)
    return {"folder": str(folder), **summary}
