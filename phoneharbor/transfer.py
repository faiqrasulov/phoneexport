"""Move data from one iPhone/iPad to another, with both connected to this Mac.

- Everything: back up the sending device, then restore that backup onto the receiving device
  (like setting up a new phone from a backup). The receiving device's current data is replaced.
- WhatsApp only: back up both phones, put the sending phone's WhatsApp data into a COPY of the
  receiving phone's backup, and restore that copy onto the receiving phone. Its other data comes back
  exactly as it was; only WhatsApp changes. The user's normal backups are never modified.

Every run first makes a backup of the receiving device, so it can be put back.
"""
from __future__ import annotations

import asyncio
import plistlib
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Optional

from . import backups, settings, system
from .errors import UserFacingError
from .jobs import Job

WHATSAPP_BUNDLES = {"whatsapp": "net.whatsapp.WhatsApp", "whatsapp_business": "net.whatsapp.WhatsAppSMB"}
APP_LABELS = {"whatsapp": "WhatsApp", "whatsapp_business": "WhatsApp Business"}
WORK_FOLDER = ".phoneharbor-transfer"


def _version(v: Optional[str]) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in (v or "0").split("."))
    except ValueError:
        return (0,)


def _family(product_type: Optional[str]) -> str:
    pt = product_type or ""
    return "iPad" if pt.startswith("iPad") else "iPod" if pt.startswith("iPod") else "iPhone"


def app_domain(domain: str, bundle: str) -> bool:
    """Is this backup domain part of the app (its container, shared group, extensions)?"""
    return (domain == f"AppDomain-{bundle}" or domain.startswith(f"AppDomainPlugin-{bundle}.")
            or domain == f"AppDomainGroup-group.{bundle}.shared" or domain == f"AppDomainGroup-group.{bundle}")


# ---------------------------------------------------------------- checks before anything is touched
async def preflight(devices, source: str, target: str, mode: str) -> dict[str, Any]:
    checks: list[dict[str, str]] = []

    def add(level: str, text: str) -> None:
        checks.append({"level": level, "text": text})

    if source == target:
        raise UserFacingError("Choose two different devices.")
    s = await devices.info(source)
    t = await devices.info(target)
    sv, tv = _version(s.get("ios")), _version(t.get("ios"))
    if tv < sv:
        add("error", f"The receiving {t['model']} has iOS {t['ios']}, older than the sending device's iOS {s['ios']}. "
                     "Update it first (Settings › General › Software Update).")
    else:
        add("ok", f"iOS versions fit: {s['ios']} → {t['ios']}.")
    sf, tf = _family(s.get("product_type")), _family(t.get("product_type"))
    if mode == "everything":
        if sf != tf:
            add("error", f"Apple only restores an {sf} backup onto another {sf}. For {sf} → {tf}, use WhatsApp or the data exports instead.")
        add("warn", f"Everything on {t['name']} will be replaced by the data from {s['name']}.")
        if s.get("backup_encryption"):
            add("info", f"{s['name']} makes encrypted backups: you will be asked for its backup password, so passwords and Health data move too.")
        add("warn", f"Turn off Find My on {t['name']} first (Settings › your name › Find My). iOS refuses to restore while it is on.")
    else:
        bundle = WHATSAPP_BUNDLES[mode]
        label = APP_LABELS[mode]
        if tf != "iPhone":
            add("error", f"{label} on {tf} works as a linked device. Link it from your phone instead ({label} › Settings › Linked Devices).")
        s_apps = {a["bundle_id"] for a in await devices.apps(source)}
        t_apps = {a["bundle_id"] for a in await devices.apps(target)}
        if bundle not in s_apps:
            add("error", f"{label} is not installed on {s['name']}.")
        if bundle not in t_apps:
            add("error", f"Install {label} on {t['name']} from the App Store first. Don't set it up yet.")
        else:
            add("ok", f"{label} is installed on both.")
        for who in (s, t):
            if who.get("backup_encryption"):
                add("error", f"{who['name']} makes encrypted backups. Turn that off for the move ({system.APPLE_APP} › {who['name']} › "
                             "untick “Encrypt local backup”), then turn it back on afterwards.")
        add("info", f"Only {label} changes on {t['name']}; its other data is backed up and put back exactly as it is now.")
        add("warn", f"Turn off Find My on {t['name']} first (Settings › your name › Find My). iOS refuses to restore while it is on.")
        add("info", f"Afterwards, open {label} on {t['name']} and verify the same phone number. {label} then signs out on {s['name']}.")
    root = settings.backup_root()
    need = (backups.backup_size_gb(s["storage"]) or 0) + ((backups.backup_size_gb(t["storage"]) or 0) * (2 if mode != "everything" else 1))
    loc = backups.describe_location(root)
    if loc["free_gb"] is not None and loc["free_gb"] < need + 2:
        add("error", f"Not enough space on {loc['name']} for the backups ({loc['free_gb']:g} GB free, about {need + 2:g} GB needed). "
                     "Choose an external drive on the Backups page.")
    else:
        add("ok", f"Space for the backups on {loc['name']}.")
    add("info", f"{t['name']} restarts at the end. Keep both devices connected and unlocked until PhoneHarbor says it is done.")
    return {
        "ok": not any(c["level"] == "error" for c in checks), "checks": checks, "mode": mode,
        "source": {"udid": source, "name": s["name"], "model": s["model"], "ios": s["ios"], "encrypted": bool(s.get("backup_encryption"))},
        "target": {"udid": target, "name": t["name"], "model": t["model"], "ios": t["ios"]},
    }


# ---------------------------------------------------------------- merging one app's data into a backup
def _plist(p: Path) -> dict[str, Any]:
    with open(p, "rb") as fh:
        return plistlib.load(fh)


def merge_app_data(src_backup: Path, dst_backup: Path, bundle: str) -> dict[str, Any]:
    """Replace the app's data in `dst_backup` with the app's data from `src_backup` (both unencrypted)."""
    for b in (src_backup, dst_backup):
        if _plist(b / "Manifest.plist").get("IsEncrypted"):
            raise UserFacingError("Encrypted backups cannot be combined. Turn off backup encryption for the move.")
    src_db = sqlite3.connect(system.ro_uri(src_backup / 'Manifest.db'), uri=True)
    dst_db = sqlite3.connect(dst_backup / "Manifest.db")
    try:
        src_domains = [d for (d,) in src_db.execute("SELECT DISTINCT domain FROM Files") if app_domain(d, bundle)]
        if not src_domains:
            raise UserFacingError("The sending phone's backup has no data for this app. If WhatsApp's end-to-end encrypted "
                                  f"backup is on, WhatsApp leaves its chats out of {system.PC} backups.")
        dst_domains = [d for (d,) in dst_db.execute("SELECT DISTINCT domain FROM Files") if app_domain(d, bundle)]
        removed = 0
        for d in dst_domains:  # remove the receiving phone's own copy of the app data
            for (fid,) in dst_db.execute("SELECT fileID FROM Files WHERE domain = ?", (d,)).fetchall():
                for cand in (dst_backup / fid[:2] / fid, dst_backup / fid):
                    if cand.is_file():
                        cand.unlink()
                        removed += 1
            dst_db.execute("DELETE FROM Files WHERE domain = ?", (d,))
        copied = 0
        for d in src_domains:
            rows = src_db.execute("SELECT fileID, domain, relativePath, flags, file FROM Files WHERE domain = ?", (d,)).fetchall()
            dst_db.executemany("INSERT OR REPLACE INTO Files (fileID, domain, relativePath, flags, file) VALUES (?,?,?,?,?)", rows)
            for fid, _, _, flags, _ in rows:
                if flags != 1:
                    continue
                src_file = src_backup / fid[:2] / fid
                if not src_file.exists():
                    src_file = src_backup / fid
                if src_file.exists():
                    (dst_backup / fid[:2]).mkdir(exist_ok=True)
                    shutil.copy2(src_file, dst_backup / fid[:2] / fid)
                    copied += 1
        dst_db.commit()
    finally:
        src_db.close()
        dst_db.close()
    # app registration: the receiving backup must list the app with the sending phone's container details
    for name, key in (("Manifest.plist", "Applications"), ("Info.plist", "Applications")):
        src_p, dst_p = _plist(src_backup / name), _plist(dst_backup / name)
        app_info = (src_p.get(key) or {}).get(bundle)
        if app_info is not None:
            dst_p.setdefault(key, {})[bundle] = app_info
            with open(dst_backup / name, "wb") as fh:
                plistlib.dump(dst_p, fh)
    info = _plist(dst_backup / "Info.plist")
    installed = info.get("Installed Applications") or []
    if bundle not in installed:
        info["Installed Applications"] = installed + [bundle]
        with open(dst_backup / "Info.plist", "wb") as fh:
            plistlib.dump(info, fh)
    return {"domains": src_domains, "files_copied": copied, "files_removed": removed}


def _clone_backup(src: Path, dst: Path) -> None:
    """Copy a backup folder; on APFS this is an instant clone that takes no extra space."""
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    system.copy_tree(src, dst)


# ---------------------------------------------------------------- running a transfer
async def run_transfer(job: Job, devices, source: str, target: str, mode: str, password: str = "") -> dict[str, Any]:
    check = await preflight(devices, source, target, mode)
    if not check["ok"]:
        raise UserFacingError(next(c["text"] for c in check["checks"] if c["level"] == "error"))
    root = settings.backup_root()
    s_name, t_name = check["source"]["name"], check["target"]["name"]
    if mode == "everything":
        if check["source"]["encrypted"] and not password:  # say so now, not after hours of backing up
            raise UserFacingError(f"{s_name} makes encrypted backups. Type its backup password to copy everything.")
        await backups.run_backup(job, devices, target, root, (0, 25), f"Safety backup of {t_name}")
        await backups.run_backup(job, devices, source, root, (25, 60), f"Backing up {s_name}")
        await backups.run_restore(job, devices, target, root, source, password=password, system=True, reinstall_apps=True,
                                  span=(60, 100), label=f"Copying everything onto {t_name}")
        return {"mode": mode, "source": s_name, "target": t_name, "safety_backup": str(root / target),
                "next": f"{t_name} restarts and then downloads its apps from the App Store. Keep it on Wi-Fi."}
    bundle = WHATSAPP_BUNDLES[mode]
    await backups.run_backup(job, devices, source, root, (0, 30), f"Backing up {s_name}")
    await backups.run_backup(job, devices, target, root, (30, 60), f"Safety backup of {t_name}")
    job.update(progress=60, detail=f"Putting {APP_LABELS[mode]} from {s_name} into a copy of {t_name}'s backup…")
    work_root = root / WORK_FOLDER
    work = work_root / target
    # In a thread: on Windows or an exFAT drive this is a full copy of a large backup, and on the event loop it
    # froze the whole window. A leftover from a force-quit earlier is removed first.
    await asyncio.to_thread(shutil.rmtree, work_root, True)
    try:
        clone = asyncio.ensure_future(asyncio.to_thread(_clone_backup, root / target, work))
        try:
            await asyncio.shield(clone)
        except asyncio.CancelledError:  # Stop: the copy thread can't be interrupted, so let it end before cleanup
            await asyncio.gather(clone, return_exceptions=True)
            raise
        merged = await asyncio.to_thread(merge_app_data, root / source, work, bundle)
        await backups.run_restore(job, devices, target, work_root, target, system=False, reinstall_apps=False,
                                  span=(65, 100), label=f"Moving {APP_LABELS[mode]} onto {t_name}")
    finally:
        await asyncio.to_thread(shutil.rmtree, work_root, True)
    return {"mode": mode, "source": s_name, "target": t_name, "safety_backup": str(root / target), "files": merged["files_copied"],
            "next": f"When {t_name} has restarted, open {APP_LABELS[mode]} and verify the same phone number."}
