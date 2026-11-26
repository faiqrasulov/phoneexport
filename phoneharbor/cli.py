"""PhoneHarbor from the Terminal (for scripts and automation).

    phoneharbor devices                       list connected iPhones
    phoneharbor info [--device UDID]          battery, storage, check-up
    phoneharbor backup [--device UDID] [--force]
    phoneharbor sample-backup [--device UDID] small read-only backup (data and chats, a few photos)
    phoneharbor backups                       every backup PhoneHarbor knows
    phoneharbor export  [--backup latest|PATH] [--what contacts,calls,...] [--chats] [--pdf] [--to DIR]
    phoneharbor chats   [--backup ...] --app messages|whatsapp|whatsapp_business [--pdf] [--to DIR]
    phoneharbor recover [--backup ...] --source messages|whatsapp|notes|calls
    phoneharbor photos  [--device UDID] --to DIR [--heic-to-jpeg]

Encrypted backups: set PHONEHARBOR_BACKUP_PASSWORD, or type the password when asked (it is not shown or saved).
Add --json to most commands for machine-readable output.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Optional

from .system import PC

class _Job:
    """Prints progress on one line instead of a UI progress bar."""

    def __init__(self, quiet: bool = False) -> None:
        self.quiet = quiet
        self.progress: Optional[float] = None
        self.detail = ""

    def update(self, progress: Optional[float] = None, detail: Optional[str] = None) -> None:
        if progress is not None:
            self.progress = progress
        if detail is not None:
            self.detail = detail
        if not self.quiet:
            pct = f"{self.progress:5.1f}% " if self.progress is not None else ""
            if sys.stderr.isatty():
                sys.stderr.write(f"\r\033[K{pct}{self.detail[:100]}")
            else:  # a log file: one line per whole percent
                step = int(self.progress or 0)
                if step == getattr(self, "_last_step", None):
                    return
                self._last_step = step
                sys.stderr.write(f"{time.strftime('%H:%M:%S')} {pct}{self.detail[:140]}\n")
            sys.stderr.flush()

    def end(self) -> None:
        if not self.quiet:
            sys.stderr.write("\r\033[K")


def _out(args: argparse.Namespace, data: Any, text: str) -> None:
    print(json.dumps(data, indent=2, default=str) if getattr(args, "json", False) else text)


async def _device(args: argparse.Namespace):
    from .device import DeviceManager

    dm = DeviceManager()
    devices = await dm.list_devices()
    ready = [d for d in devices if d.get("state") == "ready"]
    if args.device:
        match = [d for d in devices if d["udid"] == args.device]
        if not match:
            raise SystemExit(f"No iPhone with ID {args.device} is connected.")
        return dm, match[0]
    if not devices:
        raise SystemExit("No iPhone found. Connect it with a cable and unlock it.")
    if not ready:
        raise SystemExit(f"The iPhone does not trust this {PC} yet. Open PhoneHarbor and click Trust this {PC}.")
    return dm, ready[0]


def _password(folder: Path) -> Optional[str]:
    from .backups import read_backup

    meta = read_backup(folder, "") or {}
    if not meta.get("encrypted"):
        return None
    pw = os.environ.get("PHONEHARBOR_BACKUP_PASSWORD")
    if pw:
        return pw
    if not sys.stdin.isatty():
        raise SystemExit("This backup is encrypted. Set PHONEHARBOR_BACKUP_PASSWORD or run in a Terminal to type it.")
    return getpass.getpass("Backup password (not shown): ")


async def _pick_backup(which: str) -> Path:
    from .backups import known_backup_folder, list_backups

    if which and which != "latest":
        return known_backup_folder(which)
    found = [b for b in (await list_backups())["backups"] if b["complete"]]
    if not found:
        raise SystemExit(f"No finished backup on this {PC} yet. Run: phoneharbor backup")
    return Path(found[0]["path"])


# ---------------------------------------------------------------- commands
async def cmd_devices(args):
    from .device import DeviceManager

    dm = DeviceManager()
    try:
        devices = await dm.list_devices()
    finally:
        await dm.close_all()
    lines = [f"{d.get('name', '?'):24} {d.get('model', ''):22} iOS {d.get('ios', '?'):8} {d['state']:12} {d['udid']}" for d in devices]
    _out(args, devices, "\n".join(lines) or "No iPhone connected.")


async def cmd_info(args):
    from . import backups
    from .server import checkup

    dm, dev = await _device(args)
    try:
        info = await dm.info(dev["udid"])
    finally:
        await dm.close_all()
    info["last_backup"] = backups.last_backup_date(dev["udid"])
    info["checkup"] = checkup(info)
    text = [f"{info['name']} – {info['model']} – iOS {info['ios']}"] + [f"  {c['title']:8} {c['level']:7} {c['text']}" for c in info["checkup"]]
    _out(args, info, "\n".join(text))


async def cmd_backup(args):
    from . import backups, settings

    dm, dev = await _device(args)
    try:
        info = await dm.info(dev["udid"])
        check = backups.space_check(settings.backup_root(), dev["udid"], backups.backup_size_gb(info["storage"]))
        if not check["ok"] and not args.force:
            raise SystemExit(check["message"] + "  (add --force to try anyway)")
        job = _Job(args.json)
        result = await backups.run_backup(job, dm, dev["udid"])
        job.end()
    finally:
        await dm.close_all()
    _out(args, result, f"Backup finished: {result['folder']}")


async def cmd_sample_backup(args):
    from . import sample

    dm, dev = await _device(args)
    try:
        job = _Job(args.json)
        result = await sample.run_sample_backup(job, dm, dev["udid"])
        job.end()
    finally:
        await dm.close_all()
    _out(args, result, f"Sample backup finished: kept {result['kept_gb']} GB ({result['kept_files']} files), "
                       f"skipped {result['skipped_files']} files → {result['folder']}")


async def cmd_backups(args):
    from .backups import list_backups

    data = await list_backups()
    from datetime import datetime

    def when(iso):
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M") if iso else ""

    lines = [f"{when(b['date']):17} {b['name']:22} {('%.2f' % b['size_gb']) if b['size_gb'] is not None else '?':>7} GB "
             f"{'encrypted' if b['encrypted'] else '':9} {b['path']}" for b in data["backups"]]
    _out(args, data, "\n".join(lines) or "No backups yet.")


async def cmd_export(args):
    from .backupdata import KIND_LABELS, DataSession

    folder = await _pick_backup(args.backup)
    kinds = [] if args.what in (None, "all") else [k.strip() for k in args.what.split(",")]
    bad = [k for k in kinds if k not in KIND_LABELS]
    if bad:
        raise SystemExit(f"Unknown: {', '.join(bad)}. Choose from: {', '.join(KIND_LABELS)}")
    s = DataSession(folder, _password(folder))
    try:
        job = _Job(args.json)
        result = await asyncio.to_thread(s.export, job, kinds, Path(args.to).expanduser(), args.chats and not kinds, args.pdf)
        job.end()
    finally:
        s.close()
    _out(args, result, f"Exported to {result['folder']}")


async def cmd_chats(args):
    from .messages import open_chat_session

    folder = await _pick_backup(args.backup)
    s = open_chat_session(args.app, folder, _password(folder))
    try:
        job = _Job(args.json)
        result = await asyncio.to_thread(s.export, job, [], Path(args.to).expanduser(), True, args.pdf)
        job.end()
    finally:
        s.close()
    _out(args, result, f"{result['chats']} conversations, {result['messages']} messages → {result['folder']}")


async def cmd_recover(args):
    from . import expert
    from .backupdata import DataSession

    folder = await _pick_backup(args.backup)
    s = DataSession(folder, _password(folder))
    try:
        r = await asyncio.to_thread(expert.recover_deleted, s, args.source)
    finally:
        s.close()
    text = [r.get("note", ""), ""] + [f"[{i['where']}] {i['text']}" for i in r["items"]] if r["found"] else [f"No {r['label']} database in this backup."]
    _out(args, r, "\n".join(text))


async def cmd_photos(args):
    dm, dev = await _device(args)
    try:
        items = await dm.photos(dev["udid"])
        trashed = await dm.deleted_photos(dev["udid"])  # Recently Deleted stays out
        ids = [i["id"] for i in items if not i["live_motion"] and i["id"] not in trashed]
        job = _Job(args.json)
        result = await dm.export_photos(job, dev["udid"], ids, Path(args.to).expanduser(), args.heic_to_jpeg, True)
        job.end()
    finally:
        await dm.close_all()
    _out(args, result, f"Copied {result['count']} items to {result['folder']}")


def main(argv: Optional[list[str]] = None) -> None:
    ap = argparse.ArgumentParser(prog="phoneharbor", description=f"PhoneHarbor: your iPhone, on your {PC}.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--json", action="store_true", help="machine-readable output")
        p.set_defaults(fn=fn)
        return p

    add("devices", cmd_devices, "list connected iPhones")
    p = add("info", cmd_info, "battery, storage and check-up"); p.add_argument("--device")
    p = add("backup", cmd_backup, "back up an iPhone"); p.add_argument("--device"); p.add_argument("--force", action="store_true")
    p = add("sample-backup", cmd_sample_backup, "small read-only backup: data and chats, few photos"); p.add_argument("--device")
    add("backups", cmd_backups, "list backups")
    p = add("export", cmd_export, "export data from a backup")
    p.add_argument("--backup", default="latest"); p.add_argument("--what", default="all")
    p.add_argument("--chats", action="store_true", help="also Messages and WhatsApp (with --what all)")
    p.add_argument("--pdf", action="store_true"); p.add_argument("--to", default=str(Path.home() / "Documents/PhoneHarbor Exports"))
    p = add("chats", cmd_chats, "export Messages or WhatsApp chats")
    p.add_argument("--backup", default="latest"); p.add_argument("--app", default="messages", choices=["messages", "whatsapp", "whatsapp_business"])
    p.add_argument("--pdf", action="store_true"); p.add_argument("--to", default=str(Path.home() / "Documents/PhoneHarbor Messages"))
    p = add("recover", cmd_recover, "look for deleted text in a backup")
    p.add_argument("--backup", default="latest"); p.add_argument("--source", default="messages", choices=["messages", "whatsapp", "notes", "calls"])
    p = add("photos", cmd_photos, "copy the camera roll to a folder")
    p.add_argument("--device"); p.add_argument("--to", required=True); p.add_argument("--heic-to-jpeg", action="store_true")

    args = ap.parse_args(argv)
    from . import paths

    paths.ensure_dirs()
    from .errors import friendly_error

    try:
        asyncio.run(args.fn(args))
    except SystemExit:
        raise
    except KeyboardInterrupt:
        raise SystemExit(130)
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(friendly_error(exc))


if __name__ == "__main__":
    main()
