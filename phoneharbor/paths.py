"""Where PhoneHarbor keeps its files on the computer."""
from __future__ import annotations

import os
from pathlib import Path

from . import system

HOME = Path.home()

# Everything PhoneHarbor writes lives here (not TCC-protected, so no permission prompts).
# Mac: ~/Library/Application Support/PhoneHarbor; Windows: %LOCALAPPDATA%\PhoneHarbor.
APP_SUPPORT = Path(os.environ.get("PHONEHARBOR_HOME", system.app_support(HOME)))
BACKUPS = APP_SUPPORT / "Backups"
CACHE = APP_SUPPORT / "Cache"
# Decrypted copies of backup databases while a backup is open. Wiped on every start.
WORK = APP_SUPPORT / "Work"

# Backups made by Apple's own app (Finder on a Mac; iTunes or Apple Devices on Windows).
# Reading Finder's needs Full Disk Access on modern macOS. On Windows the first one that exists is used.
_APPLE = system.apple_backup_folders(HOME)
FINDER_BACKUPS = next((p for p in _APPLE if p.exists()), _APPLE[0])

LOG_FILE = system.log_file(HOME)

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
