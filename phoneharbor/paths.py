"""Where PhoneHarbor keeps its files on the Mac."""
from __future__ import annotations

import os
from pathlib import Path

HOME = Path.home()

# Everything PhoneHarbor writes lives here (not TCC-protected, so no permission prompts).
APP_SUPPORT = Path(os.environ.get("PHONEHARBOR_HOME", HOME / "Library/Application Support/PhoneHarbor"))
BACKUPS = APP_SUPPORT / "Backups"
CACHE = APP_SUPPORT / "Cache"
# Decrypted copies of backup databases while a backup is open. Wiped on every start.
WORK = APP_SUPPORT / "Work"

# Finder / iTunes backups. Reading this needs Full Disk Access on modern macOS.
FINDER_BACKUPS = HOME / "Library/Application Support/MobileSync/Backup"

LOG_FILE = HOME / "Library/Logs/PhoneHarbor.log"

if "PHONEHARBOR_HOME" in os.environ:  # demo mode and tests: never write into the user's real folders
    DEFAULT_PHOTO_EXPORT = APP_SUPPORT / "Exports/Photos"
    DEFAULT_MESSAGES_EXPORT = APP_SUPPORT / "Exports/Messages"
    DEFAULT_WHATSAPP_EXPORT = APP_SUPPORT / "Exports/WhatsApp"
    DEFAULT_DATA_EXPORT = APP_SUPPORT / "Exports/Data"
    DEFAULT_CONVERT_EXPORT = APP_SUPPORT / "Exports/Converted"
else:
    DEFAULT_PHOTO_EXPORT = HOME / "Pictures/PhoneHarbor"
    DEFAULT_MESSAGES_EXPORT = HOME / "Documents/PhoneHarbor Messages"
    DEFAULT_WHATSAPP_EXPORT = HOME / "Documents/PhoneHarbor WhatsApp"
    DEFAULT_DATA_EXPORT = HOME / "Documents/PhoneHarbor Exports"
    DEFAULT_CONVERT_EXPORT = HOME / "Pictures/PhoneHarbor Converted"


def ensure_dirs() -> None:
    for p in (APP_SUPPORT, BACKUPS, CACHE, WORK):
        p.mkdir(parents=True, exist_ok=True)
    # Private data lives under WORK and BACKUPS: keep them owner-only.
    for p in (APP_SUPPORT, BACKUPS, WORK):
        try:
            p.chmod(0o700)
        except OSError:
            pass
