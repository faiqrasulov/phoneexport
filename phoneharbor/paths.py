"""Where PhoneExport keeps its files on the computer."""
from __future__ import annotations

import os
from pathlib import Path

from . import system

HOME = Path.home()

# Everything PhoneExport writes lives here (not TCC-protected, so no permission prompts).
# Mac: ~/Library/Application Support/PhoneExport; Windows: %LOCALAPPDATA%\PhoneExport.


def take_over_old_folder(new: Path, old: Path) -> Path:
    """PhoneExport was called PhoneHarbor until 0.6.0. Its folder (backups, settings, Pro key) is renamed once,
    so nothing starts empty. If that can't be done, the old folder simply stays in use: nothing is lost."""
    if new.exists() or not old.is_dir():
        return new
    try:
        old.rename(new)
        return new
    except OSError:
        return old


if "PHONEHARBOR_HOME" in os.environ:  # demo mode and tests
    APP_SUPPORT = Path(os.environ["PHONEHARBOR_HOME"])
else:
    APP_SUPPORT = take_over_old_folder(system.app_support(HOME), system.app_support(HOME, system.LEGACY_NAME))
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
    DEFAULT_PHOTO_EXPORT = HOME / "Pictures/PhoneExport"
    DEFAULT_MESSAGES_EXPORT = HOME / "Documents/PhoneExport Messages"
    DEFAULT_WHATSAPP_EXPORT = HOME / "Documents/PhoneExport WhatsApp"
    DEFAULT_DATA_EXPORT = HOME / "Documents/PhoneExport Exports"
    DEFAULT_CONVERT_EXPORT = HOME / "Pictures/PhoneExport Converted"


def ensure_dirs() -> None:
    for p in (APP_SUPPORT, BACKUPS, CACHE, WORK):
        p.mkdir(parents=True, exist_ok=True)
    # Private data lives under WORK and BACKUPS: keep them owner-only.
    for p in (APP_SUPPORT, BACKUPS, WORK):
        try:
            p.chmod(0o700)
        except OSError:
            pass
