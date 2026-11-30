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
import re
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

# Apps whose chats don't move through a backup, with what to do instead ({t} = the receiving device).
NOT_MOVABLE = {
    "ph.telegra.Telegraph": "Telegram doesn't need this: it keeps your chats online. Sign in on {t} with the same number and "
                            "they come back by themselves. Secret chats stay on the old phone, by Telegram's design.",
    "org.whispersystems.signal": "Signal leaves its messages out of backups on purpose, so no computer can move them. Use "
                                 "Signal's own transfer: open Signal on {t} and choose Transfer from iOS Device.",
    "net.whatsapp.WhatsApp": "Choose WhatsApp above: it has its own, tested option.",
    "net.whatsapp.WhatsAppSMB": "Choose WhatsApp Business above: it has its own, tested option.",
}


NOT_MOVABLE_SHORT = {"ph.telegra.Telegraph": "not needed: its chats are online", "org.whispersystems.signal": "can't be moved by a computer",
                     "net.whatsapp.WhatsApp": "use the WhatsApp option", "net.whatsapp.WhatsAppSMB": "use the WhatsApp Business option"}


def merge_groups(*maps: dict[str, Optional[list[str]]]) -> dict[str, Optional[list[str]]]:
    """Both phones' app → groups maps in one. An app that is only on one phone still counts, so a group it shares
    with the moved app is never overwritten. None = the phone didn't say which groups that app uses."""
    out: dict[str, Optional[list[str]]] = {}
    for m in maps:
        for b, gs in (m or {}).items():
            if gs is None:
                out.setdefault(b, None)
                continue
            have = out.get(b) or []
            out[b] = have + [g for g in gs if g not in have]
    return out


def app_plan(groups_by_app: dict[str, Optional[list[str]]], bundle: str) -> dict[str, Any]:
    """The backup areas that hold one app's data: its own container, its extensions, and its shared ("group")
    containers. A group that another installed app also uses (on either phone) is left out, so moving this app never
    overwrites the other app's data on the receiving device."""
    own: list[str] = []
    shared: dict[str, list[str]] = {}
    mine = groups_by_app.get(bundle)
    for g in mine or []:
        others = [b for b, gs in groups_by_app.items() if b != bundle and g in (gs or [])]
        if others:
            shared[g] = others
        else:
            own.append(g)
    return {"domains": [f"AppDomain-{bundle}"] + [f"AppDomainGroup-{g}" for g in own], "own_groups": own, "shared": shared,
            # apps whose id starts with this one's (com.viber → com.viber.desktop): their extensions are not this app's
            "siblings": sorted(b for b in groups_by_app if b.startswith(bundle + ".")),
            # every group any app claims that is named after this app: anything else named so is unexplained
            "known_groups": sorted({g for gs in groups_by_app.values() for g in (gs or []) if g.startswith(f"group.{bundle}")}),
            "unreadable": bundle not in groups_by_app or mine is None}


def _belongs(domain: str, bundle: str, plan: Optional[dict[str, Any]]) -> bool:
    """Is this backup area part of the app being moved? Without a plan, WhatsApp's own rule is used."""
    if plan is None:
        return app_domain(domain, bundle)
    if domain in plan["domains"]:
        return True
    if domain.startswith(f"AppDomainPlugin-{bundle}."):
        return not any(domain.startswith(f"AppDomainPlugin-{s}.") for s in plan.get("siblings") or [])
    return False


def check_source(src_backup: Path, bundle: str, plan: Optional[dict[str, Any]], label: Optional[str] = None) -> list[str]:
    """The sending phone's backup areas for the app. Refuses (before anything is changed) when there is nothing real
    to move, or when the backup holds app data PhoneExport can't account for."""
    con = sqlite3.connect(system.ro_uri(src_backup / "Manifest.db"), uri=True)
    try:
        all_domains = [d for (d,) in con.execute("SELECT DISTINCT domain FROM Files")]
        mine = [d for d in all_domains if _belongs(d, bundle, plan)]
        files = 0
        for d in mine:  # folders alone (flags 2) don't count: a real backup lists them even for apps that keep nothing in it
            files += con.execute("SELECT COUNT(*) FROM Files WHERE domain = ? AND flags = 1", (d,)).fetchone()[0]
    finally:
        con.close()
    if not files:
        if plan is None:
            raise UserFacingError("The sending phone's backup has no data for this app. If WhatsApp's end-to-end encrypted "
                                  f"backup is on, WhatsApp leaves its chats out of {system.PC} backups.")
        raise UserFacingError(f"The sending phone's backup has no data for {label or 'this app'}. Some apps keep their data "
                              "only online, or leave it out of backups on purpose; then there is nothing to move. Nothing was changed.")
    if plan is not None:
        known = {f"AppDomainGroup-{g}" for g in plan.get("known_groups") or []}
        odd = [d for d in all_domains if d.startswith(f"AppDomainGroup-group.{bundle}") and d not in known]
        if odd:
            raise UserFacingError(f"{label or 'This app'} keeps data in a shared folder that no installed app claims "
                                  f"({odd[0][len('AppDomainGroup-'):]}), so PhoneExport can't tell whose it is. It stopped "
                                  "before changing anything.")
    return mine


def _version(v: Optional[str]) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in (v or "0").split("."))
    except ValueError:
        return (0,)


def _family(product_type: Optional[str]) -> str:
    pt = product_type or ""
    return "iPad" if pt.startswith("iPad") else "iPod" if pt.startswith("iPod") else "iPhone"


def _known_name(bundle: Optional[str]) -> Optional[str]:
    """A chat app's name when it isn't on the sending phone (so the message says "Viber", not "com.viber")."""
    from .expert import CHAT_APPS

    return next((name for name, ids in CHAT_APPS.items() if bundle in ids), None)


def _app_version(v: Optional[str]) -> Optional[tuple[int, ...]]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(n) for n in nums[:4]) if nums else None


def _version_check(add, label: str, s_version: Optional[str], t_version: Optional[str], s_name: str, t_name: str) -> None:
    """A newer app's data under an older copy of the app can crash it or make it start over."""
    sv, tv = _app_version(s_version), _app_version(t_version)
    if sv and tv and tv < sv:
        add("error", f"{label} on {t_name} is version {t_version}, older than on {s_name} ({s_version}). Update it on {t_name} "
                     "first (App Store › your picture › Update).")


def app_domain(domain: str, bundle: str) -> bool:
    """Is this backup domain part of the app (its container, shared group, extensions)?"""
    return (domain == f"AppDomain-{bundle}" or domain.startswith(f"AppDomainPlugin-{bundle}.")
            or domain == f"AppDomainGroup-group.{bundle}.shared" or domain == f"AppDomainGroup-group.{bundle}")


# ---------------------------------------------------------------- checks before anything is touched
async def preflight(devices, source: str, target: str, mode: str, app: Optional[str] = None) -> dict[str, Any]:
    checks: list[dict[str, str]] = []

    def add(level: str, text: str) -> None:
        checks.append({"level": level, "text": text})

    if source == target:
        raise UserFacingError("Choose two different devices.")
    check_plan: Optional[dict[str, Any]] = None
    label = None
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
    elif mode == "app":
        s_apps = {a["bundle_id"]: a for a in await devices.apps(source)}
        t_ver = {a["bundle_id"]: a.get("version") for a in await devices.apps(target)}
        t_apps = set(t_ver)
        label = (s_apps.get(app) or {}).get("name") or _known_name(app) or app or "the app"
        if not app:
            add("error", "Choose the app to move.")
        elif app in NOT_MOVABLE:
            add("error", NOT_MOVABLE[app].format(t=t["name"]))
        elif app not in s_apps:
            add("error", f"{label} is not installed on {s['name']}.")
        else:
            if app not in t_apps:
                add("error", f"Install {label} on {t['name']} from the App Store first. Don't sign in yet.")
            else:
                add("ok", f"{label} is installed on both.")
            t_names = {a["bundle_id"]: a.get("name") for a in await devices.apps(target)}
            plan = app_plan(merge_groups(await devices.app_groups(source), await devices.app_groups(target)), app)
            names = {b: (s_apps.get(b) or {}).get("name") or t_names.get(b) or b for others in plan["shared"].values() for b in others}
            if plan["unreadable"]:
                add("error", f"{s['name']} didn't say which data folders {label} uses, so PhoneExport can't move it safely. "
                             "Unplug both devices, plug them in again and check again.")
            if plan["shared"]:
                add("info", f"{label} shares some data with {', '.join(sorted(set(names.values())))}. That part is left as it is on {t['name']}.")
            if app in t_apps:
                _version_check(add, label, s_apps[app].get("version"), t_ver.get(app), s["name"], t["name"])
            check_plan = plan
        for who in (s, t):
            if who.get("backup_encryption"):
                add("error", f"{who['name']} makes encrypted backups. Turn that off for the move ({system.APPLE_APP} › {who['name']} › "
                             "untick “Encrypt local backup”), then turn it back on afterwards.")
        add("info", f"Only {label} changes on {t['name']}: what it has there now is replaced by what it has on {s['name']}. "
                    f"Everything else on {t['name']} is backed up and put back exactly as it is now.")
        add("warn", f"Turn off Find My on {t['name']} first (Settings › your name › Find My). iOS refuses to restore while it is on.")
        add("info", f"Afterwards, open {label} on {t['name']} and sign in with the same account or phone number. Some apps lock "
                    f"their data to the phone it was made on: then {label} starts empty on {t['name']}, and nothing else changes.")
    else:
        bundle = WHATSAPP_BUNDLES[mode]
        label = APP_LABELS[mode]
        if tf != "iPhone":
            add("error", f"{label} on {tf} works as a linked device. Link it from your phone instead ({label} › Settings › Linked Devices).")
        s_ver = {a["bundle_id"]: a.get("version") for a in await devices.apps(source)}
        t_ver = {a["bundle_id"]: a.get("version") for a in await devices.apps(target)}
        if bundle not in s_ver:
            add("error", f"{label} is not installed on {s['name']}.")
        if bundle not in t_ver:
            add("error", f"Install {label} on {t['name']} from the App Store first. Don't set it up yet.")
        else:
            add("ok", f"{label} is installed on both.")
            if bundle in s_ver:
                _version_check(add, label, s_ver[bundle], t_ver[bundle], s["name"], t["name"])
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
    add("info", f"{t['name']} restarts at the end. Keep both devices connected and unlocked until PhoneExport says it is done.")
    return {
        "ok": not any(c["level"] == "error" for c in checks), "checks": checks, "mode": mode,
        "app": {"bundle": app, "name": label, "plan": check_plan} if mode == "app" else None,
        "source": {"udid": source, "name": s["name"], "model": s["model"], "ios": s["ios"], "encrypted": bool(s.get("backup_encryption"))},
        "target": {"udid": target, "name": t["name"], "model": t["model"], "ios": t["ios"]},
    }


# ---------------------------------------------------------------- merging one app's data into a backup
def _plist(p: Path) -> dict[str, Any]:
    with open(p, "rb") as fh:
        return plistlib.load(fh)


def merge_app_data(src_backup: Path, dst_backup: Path, bundle: str, plan: Optional[dict[str, Any]] = None,
                   label: Optional[str] = None) -> dict[str, Any]:
    """Replace the app's data in `dst_backup` with the app's data from `src_backup` (both unencrypted).
    `plan`: the app's backup areas (see app_plan); without it, WhatsApp's own rule is used."""
    for b in (src_backup, dst_backup):
        if _plist(b / "Manifest.plist").get("IsEncrypted"):
            raise UserFacingError("Encrypted backups cannot be combined. Turn off backup encryption for the move.")
    src_domains = check_source(src_backup, bundle, plan, label)  # refuses before the receiving copy is touched
    src_db = sqlite3.connect(system.ro_uri(src_backup / 'Manifest.db'), uri=True)
    dst_db = sqlite3.connect(dst_backup / "Manifest.db")
    try:
        dst_domains = [d for (d,) in dst_db.execute("SELECT DISTINCT domain FROM Files") if _belongs(d, bundle, plan)]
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
    # app registration: the receiving phone already has the app installed, so its own entry (its version, its
    # Apple ID's licence) is kept; the sending phone's entry is only used when the receiving backup has none
    for name, key in (("Manifest.plist", "Applications"), ("Info.plist", "Applications")):
        src_p, dst_p = _plist(src_backup / name), _plist(dst_backup / name)
        app_info = (src_p.get(key) or {}).get(bundle)
        dst_apps = dst_p.setdefault(key, {})
        if app_info is not None and bundle not in dst_apps:
            dst_apps[bundle] = app_info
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
def app_move(check: dict[str, Any], mode: str) -> tuple[str, str, Optional[dict[str, Any]], str]:
    """(bundle, label, plan, what to do afterwards) for an app or WhatsApp move."""
    t_name = check["target"]["name"]
    if mode == "app":
        label = check["app"]["name"]
        return check["app"]["bundle"], label, check["app"]["plan"], f"When {t_name} has restarted, open {label} and sign in with the same account."
    label = APP_LABELS[mode]
    return WHATSAPP_BUNDLES[mode], label, None, f"When {t_name} has restarted, open {label} and verify the same phone number."


async def run_transfer(job: Job, devices, source: str, target: str, mode: str, password: str = "",
                       app: Optional[str] = None) -> dict[str, Any]:
    check = await preflight(devices, source, target, mode, app)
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
    bundle, label, plan, sign_in = app_move(check, mode)
    await backups.run_backup(job, devices, source, root, (0, 30), f"Backing up {s_name}")
    # checked now, not after the second backup: if there is nothing to move, say so before hours more of backing up
    await asyncio.to_thread(check_source, root / source, bundle, plan, label)
    await backups.run_backup(job, devices, target, root, (30, 60), f"Safety backup of {t_name}")
    job.update(progress=60, detail=f"Putting {label} from {s_name} into a copy of {t_name}'s backup…")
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
        merged = await asyncio.to_thread(merge_app_data, root / source, work, bundle, plan, label)
        await backups.run_restore(job, devices, target, work_root, target, system=False, reinstall_apps=False,
                                  span=(65, 100), label=f"Moving {label} onto {t_name}")
    finally:
        await asyncio.to_thread(shutil.rmtree, work_root, True)
    return {"mode": mode, "source": s_name, "target": t_name, "safety_backup": str(root / target), "files": merged["files_copied"],
            "next": sign_in}
