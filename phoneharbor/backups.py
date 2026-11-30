"""Full iPhone backups (Apple's standard format, readable by Finder too), where they go, and the backup list.

Backups can go to this Mac or to an external SSD / hard drive. Before a backup PhoneExport checks the
free space at the chosen place and says so if it will not fit.
"""
from __future__ import annotations

import asyncio
import logging
import os
import plistlib
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from . import paths, settings, system
from .errors import UserFacingError
from .jobs import Job
from .models import marketing_name

log = logging.getLogger(__name__)

_size_cache: dict[str, tuple[float, Optional[int]]] = {}  # folder → (change stamp, bytes)
FOLDER_ON_DRIVE = "PhoneExport Backups"
LEGACY_FOLDER_ON_DRIVE = "PhoneHarbor Backups"  # made before 0.6.0; reused so later backups stay incremental
SAMPLE_MARKER = "PhoneHarbor Sample.json"  # marks a sample backup: for reading only, never for restoring (old name kept on purpose)
# Space a backup must always leave free. macOS slows down and apps fail when its own disk gets close to full,
# so the Mac's disk keeps a bigger reserve than an external drive.
RESERVE_SYSTEM_GB = 15.0
RESERVE_EXTERNAL_GB = 1.0


def reserve_gb(location: dict[str, Any]) -> float:
    return RESERVE_EXTERNAL_GB if location.get("external") else RESERVE_SYSTEM_GB


def _free_gb(root: Path) -> Optional[float]:
    p = root
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free / 1e9
    except OSError:
        return None
GB = 1e9


# ---------------------------------------------------------------- drives and space
def volume_info(path: Path) -> dict[str, Any]:
    try:
        out = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", str(path)], capture_output=True, timeout=10).stdout
        return plistlib.loads(out) if out else {}
    except Exception:  # noqa: BLE001
        return {}


def _drive_of(path: Path) -> Optional[Path]:
    """/Volumes/<drive> (Mac) or E:\\ (Windows) for a path on an external drive, None for a path on the computer's own disk."""
    if system.IS_WINDOWS:
        return system.windows_drive_of(path)
    parts = Path(path).parts
    return Path(*parts[:3]) if len(parts) >= 3 and parts[1] == "Volumes" else None


def _existing_parent(path: Path) -> Path:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def _fs_warning(fs: str) -> Optional[str]:
    fs = (fs or "").upper()
    if "FAT32" in fs or fs.startswith("MS-DOS") or fs == "FAT":
        if system.IS_WINDOWS:
            return ("This drive uses FAT32, which cannot hold files over 4 GB, so a backup can fail halfway. "
                    "Reformat it as NTFS or exFAT first (right-click the drive in File Explorer › Format).")
        return ("This drive uses FAT32, which cannot hold files over 4 GB, so a backup can fail halfway. "
                "Reformat it as APFS (Mac only) or exFAT (Mac and Windows) in Disk Utility first.")
    return None


def _describe_windows_drive(root: Path, drive: Path) -> dict[str, Any]:
    info = system.windows_volume_info(drive)
    if not info:
        return {"path": str(root), "name": str(drive).rstrip("\\"), "external": True, "connected": False, "free_gb": None, "total_gb": None,
                "filesystem": None, "warning": "This drive is not connected. Plug it in to back up to it or to see the backups on it."}
    usage = shutil.disk_usage(drive)
    return {"path": str(root), "name": info["name"], "external": True, "connected": True,
            "free_gb": round(usage.free / GB, 1), "total_gb": round(usage.total / GB, 1), "filesystem": info["filesystem"],
            "warning": _fs_warning(info["filesystem"])}


def describe_location(root: Path) -> dict[str, Any]:
    """Name, free space and problems for a backup folder (which may be on an unplugged drive)."""
    root = Path(root)
    drive = _drive_of(root)
    if drive is None:  # on the computer's own disk
        usage = shutil.disk_usage(_existing_parent(root))
        name = system.COMPUTER if root == paths.BACKUPS else f"{system.COMPUTER} ({root.name})"
        return {"path": str(root), "name": name, "external": False, "connected": True,
                "free_gb": round(usage.free / GB, 1), "total_gb": round(usage.total / GB, 1),
                "filesystem": "NTFS" if system.IS_WINDOWS else "APFS", "warning": None}
    if system.IS_WINDOWS:
        return _describe_windows_drive(root, drive)
    if not os.path.ismount(drive):
        return {"path": str(root), "name": drive.name, "external": True, "connected": False, "free_gb": None, "total_gb": None,
                "filesystem": None, "warning": "This drive is not connected. Plug it in to back up to it or to see the backups on it."}
    info = volume_info(drive)
    usage = shutil.disk_usage(drive)
    fs = info.get("FilesystemName") or info.get("FilesystemType") or ""
    warning = _fs_warning(fs)
    if not warning and info and not info.get("WritableVolume", True):
        warning = "This drive is read-only. Macs can only read NTFS drives; reformat it as exFAT or APFS in Disk Utility."
    return {"path": str(root), "name": info.get("VolumeName") or drive.name, "external": True, "connected": True,
            "free_gb": round(usage.free / GB, 1), "total_gb": round(usage.total / GB, 1), "filesystem": fs, "warning": warning}


def drive_folder(drive: Path) -> Path:
    """Where backups go on a drive: the folder an earlier version made there, if any, else a new one."""
    old = drive / LEGACY_FOLDER_ON_DRIVE
    return old if old.is_dir() else drive / FOLDER_ON_DRIVE


def drives() -> list[dict[str, Any]]:
    """Places a backup can go: this computer, plus every writable external drive that is plugged in."""
    out = [describe_location(paths.BACKUPS)]
    out[0]["usable"] = True
    if system.IS_WINDOWS:
        for d in system.windows_drives():
            if not d["writable"]:
                continue
            loc = describe_location(drive_folder(d["root"]))
            loc["usable"] = loc["warning"] is None
            out.append(loc)
        return out
    try:
        volumes = sorted(Path("/Volumes").iterdir())
    except OSError:
        volumes = []
    for v in volumes:
        try:
            if not os.path.ismount(v) or os.path.realpath(v) == "/":
                continue
        except OSError:
            continue
        info = volume_info(v)
        if not info or info.get("BusProtocol") == "Disk Image":  # installers and app updates, not drives
            continue
        if not info.get("WritableVolume", False):
            fs = (info.get("FilesystemName") or "").upper()
            if "NTFS" in fs:
                out.append({"path": str(drive_folder(v)), "name": info.get("VolumeName") or v.name, "external": True,
                            "connected": True, "free_gb": None, "total_gb": None, "filesystem": "NTFS", "usable": False,
                            "warning": "Macs can only read NTFS drives, not write to them. Reformat it as exFAT or APFS in Disk Utility."})
            continue
        d = describe_location(drive_folder(v))
        d["usable"] = d["warning"] is None
        out.append(d)
    out[0]["usable"] = True
    return out


def check_location(root: Path) -> None:
    """Refuse places a backup cannot work in, with a sentence that says what to do."""
    sr = sample_root().resolve()
    if root.resolve() == sr or sr in root.resolve().parents:
        raise UserFacingError("That folder is only for data-only backups. Choose another place for real backups.")
    d = describe_location(root)
    if not d["connected"]:
        raise UserFacingError(f"The backup drive “{d['name']}” is not connected. Plug it in, or choose another place on the Backups page.")
    if d["warning"]:
        raise UserFacingError(d["warning"])
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".phoneharbor-write-test"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as exc:
        raise UserFacingError(f"PhoneExport cannot write to {root}. Choose another folder or drive. ({exc.strerror or exc})") from exc


def backup_size_gb(storage: dict[str, Any]) -> Optional[float]:
    """Best guess of a first backup's size: the estimate without apps and music when known, else everything stored."""
    return storage.get("backup_estimate_gb") or storage.get("used_gb")


def space_check(root: Path, udid: str, used_gb: Optional[float], exact: bool = True) -> dict[str, Any]:
    """Will the next backup fit? A first backup needs about as much as the iPhone stores; later ones much less."""
    d = describe_location(root)
    incremental = (root / udid / "Manifest.db").exists()
    reserve = reserve_gb(d)
    needed = 2.0 if incremental else round((used_gb or 0) * 1.0 + 1.0, 1)
    ok = d["connected"] and d["free_gb"] is not None and d["free_gb"] - reserve >= needed
    msg = None
    if not d["connected"]:
        msg = d["warning"]
    elif not ok:
        msg = (f"Not enough space on {d['name']}: {d['free_gb']:g} GB free, but this backup needs {'about' if exact or incremental else 'up to'} {needed:g} GB"
               + (" (it is the first backup of this iPhone here)" if not incremental else "")
               + (f" and {reserve:g} GB must stay free for {'Windows' if system.IS_WINDOWS else 'macOS'}." if reserve >= RESERVE_SYSTEM_GB else ".")
               + (" Choose a drive with more free space, or make room on this one." if d["external"]
                  else " Connect an external SSD or hard drive and choose it as the backup place."))
    return {"ok": ok, "needed_gb": needed, "exact": exact or incremental, "reserve_gb": reserve, "incremental": incremental, "location": d, "message": msg}


# ---------------------------------------------------------------- running a backup
async def watch_space(coro, root: Path, reserve: float) -> bool:
    """Run `coro` (a backup) and stop it if free space at `root` drops below `reserve` GB.
    Returns True when it was stopped for space."""
    task = asyncio.create_task(coro)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=2)
            if done:
                task.result()
                return False
            free = _free_gb(root)
            if free is not None and free < reserve:
                task.cancel()
                try:
                    await task
                except BaseException:  # noqa: BLE001 - we stopped it on purpose
                    pass
                return True
    finally:
        if not task.done():  # the whole job was cancelled
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001
                pass


async def run_backup(job: Job, devices, udid: str, root: Optional[Path] = None, span: tuple[float, float] = (0, 100),
                     label: str = "Backing up") -> dict[str, Any]:
    """Back up one device into `root` (default: the chosen backup place). `span` maps 0-100% onto a bigger job."""
    from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

    root = root or settings.backup_root()
    check_location(root)
    if (root / udid / SAMPLE_MARKER).exists():
        raise UserFacingError("That folder holds a data-only backup. Choose another backup place.")
    location = describe_location(root)
    reserve = reserve_gb(location)
    folder = root / udid
    first = not (folder / "Manifest.db").exists()  # nothing usable there yet, so a stopped backup can be removed
    lo, hi = span
    ld = await devices.paired_lockdown(udid)
    stopped_for_space = False
    try:
        async with Mobilebackup2Service(ld) as mb:
            encrypted = await mb.get_will_encrypt()
            job.update(progress=lo, detail=f"{label}… Look at the iPhone: when it asks for its passcode, enter it within 30 seconds.")

            def on_progress(pct: Any) -> None:
                try:
                    free = _free_gb(root)
                    room = f" · {free:.0f} GB free on {location['name']}" if free is not None else ""
                    job.update(progress=lo + (hi - lo) * float(pct) / 100, detail=f"{label}… {float(pct):.0f}%{room}")
                except (TypeError, ValueError):
                    pass

            # The backup only reads from the iPhone. While it runs, watch the free space here and stop
            # before the disk fills up, so the Mac (or drive) never runs out of room.
            stopped_for_space = await watch_space(
                mb.backup(full=False, backup_directory=root, progress_callback=on_progress), root, reserve)
    except BaseException:
        if first:
            shutil.rmtree(folder, ignore_errors=True)  # an unfinished first backup is unusable; give the space back
        raise
    if stopped_for_space:
        if first:
            shutil.rmtree(folder, ignore_errors=True)
        raise UserFacingError(
            f"Stopped the backup before {location['name']} ran out of space (PhoneExport keeps at least {reserve:g} GB free). "
            + ("The unfinished backup was removed, so the space is free again. " if first else "Your earlier backup is still there. ")
            + "Nothing on the iPhone was changed. Choose an external drive on the Backups page, or make room and try again.")
    _size_cache.pop(str(folder), None)
    return {"folder": str(folder), "encrypted": bool(encrypted), "location": location["name"]}


def check_backup_password(folder: Path, password: str) -> None:
    """Raise a plain message when an encrypted backup has no password, or the wrong one."""
    if not _load_plist(folder / "Manifest.plist").get("IsEncrypted"):
        return
    if not password:
        raise UserFacingError("This backup is encrypted. Type its backup password (the one set for encrypted "
                              "backups of that iPhone) to copy it onto the other phone.")
    from iphone_backup_decrypt import EncryptedBackup

    enc = None
    try:
        enc = EncryptedBackup(backup_directory=str(folder), passphrase=password)
        enc.test_decryption()
    except Exception as exc:  # noqa: BLE001 - a wrong password, or a damaged backup
        raise UserFacingError("That backup password is not correct. Nothing on either phone was changed.") from exc
    finally:
        if enc is not None:
            try:
                enc._cleanup()  # noqa: SLF001 - removes its temporary decrypted database
            except Exception:  # noqa: BLE001
                pass


async def run_restore(job: Job, devices, target_udid: str, backup_root: Path, source_udid: str, password: str = "",
                      system: bool = False, reinstall_apps: bool = True, span: tuple[float, float] = (0, 100),
                      label: str = "Restoring") -> None:
    """Restore the backup of `source_udid` (in backup_root) onto the device `target_udid`. The device restarts."""
    from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

    lo, hi = span
    # An encrypted backup restores only with its password. Without it the library logs an error and returns as
    # if all went well, so the user was told "Done" while nothing was restored: check it here, before the phone.
    await asyncio.to_thread(check_backup_password, backup_root / source_udid, password)
    job.cancellable = False  # stopping halfway would leave the phone half-restored: no Stop from here on
    ld = await devices.paired_lockdown(target_udid)
    async with Mobilebackup2Service(ld) as mb:
        job.update(progress=lo, detail=f"{label}… keep both phones connected and unlocked.")

        def on_progress(pct: Any) -> None:
            try:
                job.update(progress=lo + (hi - lo) * float(pct) / 100, detail=f"{label}… {float(pct):.0f}%")
            except (TypeError, ValueError):
                pass

        await mb.restore(backup_directory=backup_root, system=system, reboot=True, copy=False, settings=True, remove=False,
                         password=password or "", source=source_udid, progress_callback=on_progress, skip_apps=not reinstall_apps)
    await devices.forget(target_udid)  # it restarts; reconnect afterwards


# ---------------------------------------------------------------- deleting
def move_to_trash(folder: Path) -> dict[str, Any]:
    """Move a backup folder to the Trash / Recycle Bin (it can be put back until that is emptied)."""
    folder = known_backup_folder(str(folder))
    meta = read_backup(folder, "") or {}
    ok, err = system.move_to_trash(folder)
    if not ok:
        raise UserFacingError(f"Could not move the backup to the {system.TRASH} ({err}). Check that the drive is connected and try again.")
    _size_cache.pop(str(folder), None)
    return {"name": meta.get("name"), "date": meta.get("date"), "path": str(folder)}


# ---------------------------------------------------------------- reading the list
def _load_plist(p: Path) -> dict[str, Any]:
    try:
        with open(p, "rb") as fh:
            return plistlib.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def _as_utc(d: Any) -> Optional[datetime]:
    if not isinstance(d, datetime):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _marker(folder: Path) -> dict[str, Any]:
    try:
        import json

        return json.loads((folder / SAMPLE_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def read_backup(folder: Path, source: str) -> Optional[dict[str, Any]]:
    info = _load_plist(folder / "Info.plist")
    if not info:
        return None
    manifest = _load_plist(folder / "Manifest.plist")
    status = _load_plist(folder / "Status.plist")
    complete = (folder / "Manifest.db").exists() and status.get("SnapshotState", "finished") == "finished"
    date = _as_utc(info.get("Last Backup Date")) or _as_utc(status.get("Date"))
    return {
        "path": str(folder),
        "source": source,
        "udid": info.get("Unique Identifier") or info.get("Target Identifier") or folder.name,
        "name": info.get("Device Name") or info.get("Display Name") or folder.name,
        "model": marketing_name(info.get("Product Type")),
        "ios": info.get("Product Version"),
        "date": date.isoformat() if date else None,
        # an unfinished backup may have an empty Manifest.plist: then say nothing rather than "Not encrypted"
        "encrypted": bool(manifest["IsEncrypted"]) if "IsEncrypted" in manifest else _marker(folder).get("encrypted"),
        "complete": complete,
        "size_gb": None,
        "sample": (folder / SAMPLE_MARKER).exists(),
    }


async def _size_bytes(folder: Path) -> Optional[int]:
    key = str(folder)
    try:
        stamp = max((folder / n).stat().st_mtime for n in ("Status.plist", "Info.plist") if (folder / n).exists())
    except ValueError:
        stamp = 0.0
    cached = _size_cache.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    used = await asyncio.to_thread(system.folder_size, folder)
    _size_cache[key] = (stamp, used)
    return used


def _gb(n: Optional[int]) -> Optional[float]:
    return round(n / 1e9, 2) if n is not None else None


def sample_root() -> Path:
    """Sample backups live apart from real ones, so a real backup can never build on a sample."""
    return paths.APP_SUPPORT / "Sample Backups"


def _all_roots() -> list[tuple[str, Path]]:
    return ([("phoneharbor", r) for r in settings.known_backup_roots()] + [("finder", paths.FINDER_BACKUPS)]
            + [("sample", sample_root())])


async def list_backups() -> dict[str, Any]:
    found: list[dict[str, Any]] = []
    unplugged: list[dict[str, Any]] = []
    for source, root in _all_roots():
        try:
            children = [p for p in root.iterdir() if p.is_dir()]
        except (FileNotFoundError, PermissionError):
            if source == "phoneharbor" and root != paths.BACKUPS:
                d = describe_location(root)
                if not d["connected"]:
                    unplugged.append(d)
            continue  # Finder's folder needs Full Disk Access; reported below
        place = describe_location(root)["name"] if source == "phoneharbor" else "Sample" if source == "sample" else system.APPLE_APP
        for child in children:
            b = read_backup(child, source)
            if b:
                b["place"] = place
                found.append(b)
    finder_access = "ok"
    try:
        list(paths.FINDER_BACKUPS.iterdir())
    except FileNotFoundError:
        finder_access = "none"
    except PermissionError:
        finder_access = "denied"
    sizes = await asyncio.gather(*(_size_bytes(Path(b["path"])) for b in found))
    for b, s in zip(found, sizes):
        b["size_bytes"], b["size_gb"] = s, _gb(s)  # bytes, so a small backup shows as MB instead of "0 GB"
    found.sort(key=lambda b: b["date"] or "", reverse=True)
    return {
        "backups": found,
        "location": describe_location(settings.backup_root()),
        "phoneharbor_folder": str(settings.backup_root()),
        "unplugged": unplugged,
        "finder_folder": str(paths.FINDER_BACKUPS),
        "finder_access": finder_access,
    }


def last_backup_date(udid: str) -> Optional[str]:
    newest: Optional[str] = None
    for _, root in _all_roots():
        try:
            b = read_backup(root / udid, "")
        except PermissionError:
            continue
        if b and b["date"] and b["complete"] and not b["sample"] and (newest is None or b["date"] > newest):
            newest = b["date"]
    return newest


def known_backup_folder(path: str) -> Path:
    """Only open backups that live in a backup folder PhoneExport knows (this Mac, chosen drives, Finder's)."""
    p = Path(path).resolve()
    for _, root in _all_roots():
        try:
            if p.parent == root.resolve() and (p / "Info.plist").exists():
                return p
        except OSError:
            continue
    raise ValueError("That is not a backup folder PhoneExport knows about.")
