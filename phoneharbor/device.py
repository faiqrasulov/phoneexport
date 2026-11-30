"""Talking to the iPhone: discovery, trust, device facts, apps and photos.

Everything goes through Apple's usbmuxd service (built into macOS; on Windows it comes with the
Apple Devices app or iTunes) via the open-source pymobiledevice3 library. Nothing here modifies the iPhone except
pairing (the "Trust This Computer" record) and reading files.
"""
from __future__ import annotations

import asyncio
import logging
import os
import posixpath
import re
import shutil
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from pymobiledevice3 import usbmux
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.afc import AfcService
from pymobiledevice3.services.diagnostics import DiagnosticsService
from pymobiledevice3.services.house_arrest import HouseArrestService
from pymobiledevice3.services.installation_proxy import InstallationProxyService
from pymobiledevice3.services.springboard import SpringBoardServicesService

from . import paths, system
from .errors import AppleDevicesMissing, UserFacingError, friendly_error
from .jobs import Job
from .models import marketing_name

log = logging.getLogger(__name__)

LABEL = "PhoneExport"
ANSWER_TIMEOUT = 25  # seconds to wait for the iPhone before giving a clear message instead of hanging


DROPPED = ("The connection to the iPhone dropped. Plug it in with a cable (over Wi-Fi it is slower and drops more "
           "often), unlock it, and try again.")


def dropped(exc: BaseException) -> bool:
    """Is this a broken iPhone connection? That includes the CancelledError pymobiledevice3 raises while it
    reconnects over a dead Wi-Fi link (seen on a real iPhone, 26 Nov 2026): it is not our task being cancelled,
    but left alone it escaped every `except Exception` and the window only said "No response returned"."""
    if isinstance(exc, asyncio.CancelledError):
        task = asyncio.current_task()
        return not (task is not None and task.cancelling())
    return isinstance(exc, (ConnectionError, asyncio.IncompleteReadError)) or type(exc).__name__ in (
        "ConnectionTerminatedError", "ConnectionFailedError", "ConnectionAbortedError", "BrokenPipeError")


async def answer(coro, seconds: float = ANSWER_TIMEOUT):
    """Wait for the iPhone, but not forever (a locked phone or a Wi-Fi drop can stall a request)."""
    try:
        return await asyncio.wait_for(coro, seconds)
    except asyncio.TimeoutError as exc:
        raise UserFacingError("The iPhone stopped answering. Unlock it, check the cable, and try again.") from exc
    except asyncio.CancelledError as exc:
        if not dropped(exc):
            raise  # PhoneExport itself is stopping this work
        raise UserFacingError(DROPPED) from exc
CHUNK = 4 * 1024 * 1024

PHOTO_EXT = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".gif", ".dng", ".tif", ".tiff", ".webp"}
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".hevc", ".avi"}
SKIP_EXT = {".aae", ".plist", ".xmp"}


def _gb(n: Optional[int]) -> Optional[float]:
    return round(n / 1e9, 1) if isinstance(n, (int, float)) else None


class DeviceManager:
    """Keeps one lockdown connection (and one file connection) per iPhone."""

    def __init__(self) -> None:
        self._clients: dict[str, Any] = {}
        self._afc: dict[str, AfcService] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._thumb_slots = asyncio.Semaphore(4)
        self._backup_estimate: dict[str, Optional[float]] = {}  # GB, known once the storage page has been opened
        self._trash: dict[str, dict[str, Any]] = {}  # Recently Deleted ids per phone
        self._groups_cache: dict[str, tuple[float, dict[str, Optional[list[str]]]]] = {}
        self._apps_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._apps_locks: dict[str, asyncio.Lock] = {}
        self._photo_index: dict[str, dict[str, dict[str, Any]]] = {}

    def _lock(self, udid: str) -> asyncio.Lock:
        return self._locks.setdefault(udid, asyncio.Lock())

    # ---------- connection ----------
    async def list_devices(self) -> list[dict[str, Any]]:
        try:
            muxed = await usbmux.list_devices()
        except Exception as exc:  # usbmuxd down or unreachable
            if system.IS_WINDOWS and not system.apple_service_running():
                raise AppleDevicesMissing() from exc
            raise UserFacingError(friendly_error(exc)) from exc
        seen: dict[str, Any] = {}
        for dev in muxed:
            # Prefer the USB connection when the phone is also visible over Wi-Fi.
            if dev.serial not in seen or str(dev.connection_type).upper() == "USB":
                seen[dev.serial] = dev
        devices = []
        for udid, dev in seen.items():
            entry: dict[str, Any] = {"udid": udid, "connection": str(dev.connection_type)}
            try:
                ld = await answer(self.lockdown(udid))
                v = ld.all_values or {}
                entry.update(
                    name=v.get("DeviceName") or marketing_name(v.get("ProductType"), v.get("DeviceClass")),
                    model=marketing_name(v.get("ProductType"), v.get("DeviceClass")),
                    product_type=v.get("ProductType"),
                    ios=v.get("ProductVersion"),
                    state="ready" if ld.paired else "needs_trust",
                )
            except Exception as exc:  # noqa: BLE001
                entry.update(state="error", message=friendly_error(exc))
                await self.forget(udid)
            devices.append(entry)
        # Drop connections to phones that went away.
        for udid in list(self._clients):
            if udid not in seen:
                await self.forget(udid)
        return devices

    async def lockdown(self, udid: str, autopair: bool = False, pair_timeout: Optional[float] = None):
        async with self._lock(udid):
            client = self._clients.get(udid)
            if client is not None and (client.paired or not autopair):
                return client
            if client is not None:
                await self._close_quietly(client)
            client = await create_using_usbmux(
                serial=udid, autopair=autopair, pair_timeout=pair_timeout, label=LABEL
            )
            self._clients[udid] = client
            return client

    async def paired_lockdown(self, udid: str):
        ld = await answer(self.lockdown(udid))
        if not ld.paired:
            raise UserFacingError(f"This {system.PC} is not trusted by the iPhone yet. Click Trust this {system.PC} first.")
        return ld

    async def forget(self, udid: str) -> None:
        self._apps_cache.pop(udid, None)
        afc = self._afc.pop(udid, None)
        if afc is not None:
            try:
                await afc.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
        client = self._clients.pop(udid, None)
        if client is not None:
            await self._close_quietly(client)

    @staticmethod
    async def _close_quietly(client: Any) -> None:
        try:
            await client.close()
        except Exception:  # noqa: BLE001
            pass

    async def close_all(self) -> None:
        for udid in list(self._clients):
            await self.forget(udid)

    async def app_files(self, udid: str, bundle_id: str, path: str = "/Documents") -> list[dict[str, Any]]:
        return await list_app_files(self, udid, bundle_id, path)

    async def storage(self, udid: str) -> dict[str, Any]:
        return await storage_breakdown(self, udid)

    async def music(self, udid: str) -> list[dict[str, Any]]:
        return await list_music(self, udid)

    async def books(self, udid: str) -> list[dict[str, Any]]:
        return await list_books(self, udid)

    async def copy_media(self, job: Job, udid: str, kind: str, ids: list[str], dest: Path) -> dict[str, Any]:
        items = await (self.music(udid) if kind == "music" else self.books(udid))
        chosen = [i for i in items if i["id"] in set(ids)]  # only items from the phone's own lists
        if not chosen:
            raise UserFacingError("Select at least one item.")
        return await copy_media(self, job, udid, chosen, dest, kind)

    async def save_app_file(self, udid: str, bundle_id: str, path: str, dest: Path) -> Path:
        return await save_app_file(self, udid, bundle_id, path, dest)

    async def pair(self, job: Job, udid: str) -> dict[str, Any]:
        """Ask the iPhone to trust this Mac. The user taps Trust and enters the passcode."""
        deadline = time.monotonic() + 180
        await self.forget(udid)
        while True:
            job.update(detail="On your iPhone, tap Trust and enter your passcode.")
            try:
                ld = await self.lockdown(udid, autopair=True, pair_timeout=60)
                if ld.paired:
                    return {"paired": True, "name": (ld.all_values or {}).get("DeviceName")}
            except Exception as exc:  # noqa: BLE001
                kind = type(exc).__name__
                if kind in ("PasswordRequiredError", "PairingDialogResponsePendingError") and time.monotonic() < deadline:
                    job.update(detail=friendly_error(exc))
                    await self.forget(udid)
                    await asyncio.sleep(2)
                    continue
                raise
            if time.monotonic() > deadline:
                raise UserFacingError("The iPhone did not answer in time. Unlock it and try again.")
            await asyncio.sleep(2)

    # ---------- facts ----------
    async def info(self, udid: str) -> dict[str, Any]:
        try:
            return await self._info(udid)
        except BaseException as exc:  # noqa: BLE001 - a dropped connection gets one fresh try
            if not dropped(exc):
                raise
            log.info("connection dropped while reading the iPhone; reconnecting once: %r", exc)
        await self.forget(udid)
        try:
            return await self._info(udid)
        except BaseException as exc:  # noqa: BLE001
            if dropped(exc):
                raise UserFacingError(DROPPED) from exc
            raise

    async def _info(self, udid: str) -> dict[str, Any]:
        ld = await self.paired_lockdown(udid)
        v = ld.all_values or {}

        async def safe(coro, default=None):
            try:
                return await asyncio.wait_for(coro, 15)
            except asyncio.CancelledError as exc:
                if not dropped(exc):
                    raise
                log.info("optional value unavailable (connection dropped)")
                return default
            except Exception as exc:  # noqa: BLE001
                log.info("optional value unavailable: %r", exc)
                return default

        disk = await safe(ld.get_value(domain="com.apple.disk_usage"), {}) or {}
        batt = await safe(ld.get_value(domain="com.apple.mobile.battery"), {}) or {}
        will_encrypt = await safe(ld.get_value(domain="com.apple.mobile.backup", key="WillEncrypt"))
        battery_info = None
        raw_battery: dict[str, Any] = {}
        async def read_battery():
            async with DiagnosticsService(ld) as diag:
                # The battery's own numbers. Newer iOS leaves the library's "full charge" field empty,
                # but still reports NominalChargeCapacity (what Settings › Battery Health is based on).
                return await diag.get_battery_info(), (await diag.ioregistry(ioclass="IOPMPowerSource") or {})

        try:
            battery_info, raw_battery = await asyncio.wait_for(read_battery(), 20)
        except Exception as exc:  # noqa: BLE001 - battery details are optional
            log.info("battery details unavailable: %s", exc)

        total = disk.get("TotalDiskCapacity") or disk.get("TotalDataCapacity")
        data_cap = disk.get("TotalDataCapacity")
        # AmountDataAvailable is the free space Finder and Settings show. Newer iOS fills TotalDataAvailable with
        # a much bigger number (on a real 512 GB phone with 23 GB free it said 412 GB), so it is only a fallback.
        free = disk.get("AmountDataAvailable")
        if free is None:
            free = disk.get("TotalDataAvailable")
        health = None
        cycles = None
        design = raw_battery.get("DesignCapacity") or (battery_info.design_capacity if battery_info else None)
        full = (raw_battery.get("NominalChargeCapacity") or raw_battery.get("AppleRawMaxCapacity")
                or (battery_info.full_charge_capacity if battery_info else None))
        cycles = raw_battery.get("CycleCount") or (battery_info.cycle_count if battery_info else None)
        if design and full:
            health = min(100, round(100 * full / design))
        level = batt.get("BatteryCurrentCapacity")
        if level is None and battery_info is not None:
            level = battery_info.level
        charging = batt.get("BatteryIsCharging")
        if charging is None and battery_info is not None:
            charging = battery_info.is_charging

        return {
            "udid": udid,
            "name": v.get("DeviceName"),
            "model": marketing_name(v.get("ProductType"), v.get("DeviceClass")),
            "product_type": v.get("ProductType"),
            "ios": v.get("ProductVersion"),
            "build": v.get("BuildVersion"),
            "serial": v.get("SerialNumber"),
            "phone_number": v.get("PhoneNumber"),
            "color": v.get("DeviceColor"),
            "region": v.get("RegionInfo"),
            "imei": v.get("InternationalMobileEquipmentIdentity"),
            "wifi_mac": v.get("WiFiAddress"),
            "storage": {
                "total_gb": _gb(total),
                "free_gb": _gb(free),
                "used_gb": _gb((data_cap - free) if data_cap and free is not None else None),
                "free_pct": round(100 * free / data_cap) if data_cap and free is not None else None,
                "backup_estimate_gb": self._backup_estimate.get(udid),
            },
            "battery": {
                "level": level,
                "charging": charging,
                "health_pct": health,
                "cycles": cycles,
            },
            "backup_encryption": will_encrypt,
        }

    # ---------- apps ----------
    async def apps(self, udid: str, max_age: float = 120) -> list[dict[str, Any]]:
        """Installed apps with sizes. The iPhone needs ~40 s to measure 450 apps, so callers at the same
        time share one measurement and a result stays fresh for `max_age` seconds."""
        lock = self._apps_locks.setdefault(udid, asyncio.Lock())
        async with lock:
            cached = self._apps_cache.get(udid)
            if cached and time.monotonic() - cached[0] < max_age:
                return cached[1]
            out = await self._read_apps(udid)
            self._apps_cache[udid] = (time.monotonic(), out)
            return out

    async def app_groups(self, udid: str) -> dict[str, Optional[list[str]]]:
        """Each installed app's shared ("group") data containers, from the apps' own entitlements. Used to know which
        backup areas belong to one app when only that app's data is moved."""
        cached = self._groups_cache.get(udid)
        if cached and time.monotonic() - cached[0] < 300:
            return cached[1]
        ld = await self.paired_lockdown(udid)

        async def read():
            async with InstallationProxyService(ld) as ip:
                return await ip.get_apps(application_type="User", calculate_sizes=False)

        raw = await answer(read(), 120) or {}
        out: dict[str, Optional[list[str]]] = {}
        for bid, a in raw.items():
            ent = a.get("Entitlements")
            if not isinstance(ent, dict):  # the phone didn't say: unknown, not "no groups"
                out[bid] = None
                continue
            groups = ent.get("com.apple.security.application-groups") or []
            out[bid] = [g for g in groups if isinstance(g, str)]
        if out and any(v is not None for v in out.values()):  # an empty or unreadable answer is asked again next time
            self._groups_cache[udid] = (time.monotonic(), out)
        return out

    async def _read_apps(self, udid: str) -> list[dict[str, Any]]:
        ld = await self.paired_lockdown(udid)
        async def read_apps():
            async with InstallationProxyService(ld) as ip:
                return await ip.get_apps(application_type="User", calculate_sizes=True)

        raw = await answer(read_apps(), 180)  # measuring every app's size can take a while
        out = []
        for bid, a in (raw or {}).items():
            app_size = a.get("StaticDiskUsage") or 0
            data_size = a.get("DynamicDiskUsage") or 0
            out.append(
                {
                    "bundle_id": bid,
                    "name": a.get("CFBundleDisplayName") or a.get("CFBundleName") or bid,
                    "version": a.get("CFBundleShortVersionString") or a.get("CFBundleVersion"),
                    "app_bytes": app_size,
                    "data_bytes": data_size,
                    "total_bytes": app_size + data_size,
                    "file_sharing": bool(a.get("UIFileSharingEnabled")),
                }
            )
        out.sort(key=lambda x: x["total_bytes"], reverse=True)
        return out

    async def wifi_setting(self, udid: str) -> dict[str, Any]:
        """Is "connect over Wi-Fi" on for this phone? (Finder calls it "Show this iPhone when on Wi-Fi".)"""
        ld = await self.paired_lockdown(udid)
        return {"enabled": bool(await answer(ld.get_enable_wifi_connections(), 15))}

    async def set_wifi_setting(self, udid: str, enabled: bool) -> dict[str, Any]:
        """Switch it on or off. This changes one setting on the phone, the same one Finder changes."""
        ld = await self.paired_lockdown(udid)
        await answer(ld.set_enable_wifi_connections(bool(enabled)), 15)
        log.info("Wi-Fi connections turned %s for a phone", "on" if enabled else "off")
        return await self.wifi_setting(udid)

    async def wallpaper(self, udid: str) -> Optional[bytes]:
        """The iPhone's real home-screen wallpaper, shrunk to a small JPEG for the phone pictures (kept 6 hours)."""
        cache = paths.CACHE / "wallpaper" / f"{udid}.jpg"
        if cache.exists() and time.time() - cache.stat().st_mtime < 6 * 3600:
            return cache.read_bytes()
        ld = await self.paired_lockdown(udid)

        async def read() -> Optional[bytes]:
            async with SpringBoardServicesService(ld) as sb:
                return await sb.get_wallpaper_pngdata()

        png = await answer(read(), 30)
        if not png:
            return None
        cache.parent.mkdir(parents=True, exist_ok=True)
        raw = cache.with_suffix(".png")
        raw.write_bytes(png)
        await asyncio.to_thread(system.convert_image, raw, cache, "jpeg", 80, 640)
        raw.unlink(missing_ok=True)
        return cache.read_bytes() if cache.exists() else None

    async def app_icon(self, udid: str, bundle_id: str) -> Optional[bytes]:
        cache = paths.CACHE / "icons" / f"{bundle_id}.png"
        if cache.exists():
            return cache.read_bytes()
        ld = await self.paired_lockdown(udid)
        async with SpringBoardServicesService(ld) as sb:
            png = await sb.get_icon_pngdata(bundle_id)
        if png:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(png)
        return png

    # ---------- files (AFC) ----------
    async def afc(self, udid: str) -> AfcService:
        afc = self._afc.get(udid)
        if afc is not None:
            return afc
        ld = await self.paired_lockdown(udid)
        afc = AfcService(ld)
        await afc.__aenter__()
        self._afc[udid] = afc
        return afc

    async def _afc_call(self, udid: str, fn):
        """Run fn(afc); if the file connection broke, reopen it once and retry."""
        try:
            return await fn(await self.afc(udid))
        except BaseException as exc:  # noqa: BLE001 - only a broken connection is retried
            if not (dropped(exc) or isinstance(exc, OSError)):
                raise
            stale = self._afc.pop(udid, None)
            if stale is not None:
                try:
                    await stale.__aexit__(None, None, None)
                except BaseException:  # noqa: BLE001 - it is already broken
                    pass
        try:
            return await fn(await self.afc(udid))
        except BaseException as exc:  # noqa: BLE001
            if dropped(exc):
                raise UserFacingError(DROPPED) from exc
            raise

    async def photos(self, udid: str) -> list[dict[str, Any]]:
        async def scan(afc: AfcService):
            items: list[dict[str, Any]] = []
            try:
                folders = await afc.listdir("/DCIM")
            except Exception as exc:  # noqa: BLE001
                raise UserFacingError("Could not open the iPhone's photo folder. Unlock the iPhone and try again.") from exc
            for folder in sorted(f for f in folders if not f.startswith(".")):
                try:
                    names = await afc.listdir(f"/DCIM/{folder}")
                except Exception:  # noqa: BLE001 - a non-folder entry
                    continue
                stems: dict[str, list[str]] = {}
                for n in names:
                    if n.startswith("."):
                        continue
                    stems.setdefault(posixpath.splitext(n)[0].upper(), []).append(n)
                for n in names:
                    if n.startswith("."):
                        continue
                    ext = posixpath.splitext(n)[1].lower()
                    if ext in SKIP_EXT:
                        continue
                    kind = "photo" if ext in PHOTO_EXT else "video" if ext in VIDEO_EXT else "other"
                    siblings = stems.get(posixpath.splitext(n)[0].upper(), [])
                    live_still = kind == "video" and any(
                        posixpath.splitext(s)[1].lower() in PHOTO_EXT for s in siblings
                    )
                    companion = None
                    if kind == "photo":
                        companion = next(
                            (f"{folder}/{s}" for s in siblings if posixpath.splitext(s)[1].lower() in VIDEO_EXT),
                            None,
                        )
                    items.append(
                        {
                            "id": f"{folder}/{n}",
                            "name": n,
                            "folder": folder,
                            "kind": kind,
                            "live_motion": live_still,  # the video half of a Live Photo
                            "live_companion": companion,
                        }
                    )
            items.sort(key=lambda i: (i["folder"], i["name"]), reverse=True)
            return items

        items = await self._afc_call(udid, scan)
        self._photo_index[udid] = {i["id"]: i for i in items}
        _mark_deleted(items, (self._trash.get(udid) or {}).get("ids"))  # what we knew last time; refreshed in the background
        dates = (self._trash.get(udid) or {}).get("dates") or {}
        for i in items:
            if i["id"] in dates:
                i["date"] = dates[i["id"]]
        return items

    async def deleted_status(self, udid: str) -> dict[str, Any]:
        """Photos in "Recently Deleted" stay in the camera roll folder for 30 days; only the Photos library database
        knows which they are. The library (~650 MB, and iOS rewrites it often) is copied in the background, so the
        photo grid never waits for it: callers poll this until "ready"."""
        st = self._trash.setdefault(udid, {"ids": None, "dates": None, "task": None, "at": 0.0})
        cache = paths.CACHE / "photos-library" / udid
        if st["ids"] is None and (cache / "Photos.sqlite").exists():
            st["ids"], st["dates"] = await asyncio.to_thread(library_facts, cache)  # last copy: instant, nearly current
        running = st["task"] is not None and not st["task"].done()
        if not running and time.monotonic() - st["at"] > 120:
            async def refresh() -> None:
                try:
                    st["ids"], st["dates"] = await asyncio.wait_for(self.library_facts(udid), 900)
                except Exception as exc:  # noqa: BLE001 - keep what we had
                    log.info("could not refresh the Photos library: %s", exc)
                finally:
                    st["at"] = time.monotonic()
            st["task"] = asyncio.create_task(refresh())
            running = True
        if st["ids"] is not None:
            _mark_deleted(list((self._photo_index.get(udid) or {}).values()), st["ids"])
        return {"ready": st["ids"] is not None, "checking": running, "ids": sorted(st["ids"] or []), "dated": len(st.get("dates") or {})}

    async def photo_library(self, udid: str) -> Path:
        """A copy of the iPhone's Photos library database, kept between visits and only re-copied when it changes
        (the main file is ~650 MB on a full phone; its -wal journal holds the latest changes)."""
        import json

        cache = paths.CACHE / "photos-library" / udid

        async def sync(afc: AfcService) -> Path:
            cache.mkdir(parents=True, exist_ok=True)
            meta_file = cache / "meta.json"
            meta = json.loads(meta_file.read_text()) if meta_file.exists() else {}
            for name in ("Photos.sqlite", "Photos.sqlite-wal"):
                try:
                    st = await afc.stat(f"/PhotoData/{name}")
                except Exception:  # noqa: BLE001
                    if name == "Photos.sqlite":
                        raise
                    (cache / name).unlink(missing_ok=True)
                    meta.pop(name, None)
                    continue
                size = int(st["st_size"])
                sig = [size, str(st.get("st_mtime"))]
                if meta.get(name) != sig or not (cache / name).exists():
                    await _stream_from_phone(afc, f"/PhotoData/{name}", cache / name, size)
                    meta[name] = sig
                    meta_file.write_text(json.dumps(meta))
            return cache

        return await self._afc_call(udid, sync)

    async def deleted_photos(self, udid: str) -> set[str]:
        return (await self.library_facts(udid))[0]

    async def library_facts(self, udid: str) -> tuple[set[str], dict[str, str]]:
        folder = await self.photo_library(udid)
        return await asyncio.to_thread(library_facts, folder)

    async def photo_dates(self, udid: str) -> dict[str, str]:
        """When each camera-roll item was taken, once the Photos library has been read (empty before)."""
        return (self._trash.get(udid) or {}).get("dates") or {}

    def _check_photo_id(self, udid: str, photo_id: str) -> str:
        # Only ever read files under /DCIM that came from our own listing.
        if photo_id not in self._photo_index.get(udid, {}):
            raise UserFacingError("That photo is no longer on the iPhone. Refresh the list.")
        return f"/DCIM/{photo_id}"

    async def thumbnail(self, udid: str, photo_id: str) -> Optional[bytes]:
        src = self._check_photo_id(udid, photo_id)
        safe_name = photo_id.replace("/", "_")
        cache = paths.CACHE / "thumbs" / udid / f"{safe_name}.jpg"
        if cache.exists():
            return cache.read_bytes()
        async with self._thumb_slots:
            data = await self._thumbnail_from_iphone_cache(udid, photo_id)
            if data is None:
                data = await self._thumbnail_by_render(udid, src)
        if data:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(data)
        return data

    async def _thumbnail_from_iphone_cache(self, udid: str, photo_id: str) -> Optional[bytes]:
        """Use the thumbnails iOS already made (fast; works for videos too)."""
        folder = f"/PhotoData/Thumbnails/V2/DCIM/{photo_id}"

        async def read(afc: AfcService):
            try:
                names = await afc.listdir(folder)
            except Exception:  # noqa: BLE001
                return None
            jpgs = sorted(n for n in names if n.lower().endswith(".jpg"))
            if not jpgs:
                return None
            # 5005.JPG is usually the larger grid thumbnail; fall back to whatever exists.
            pick = "5005.JPG" if "5005.JPG" in jpgs else jpgs[-1]
            return await afc.get_file_contents(f"{folder}/{pick}")

        try:
            return await self._afc_call(udid, read)
        except Exception:  # noqa: BLE001
            return None

    async def _thumbnail_by_render(self, udid: str, src: str) -> Optional[bytes]:
        ext = posixpath.splitext(src)[1].lower()
        if ext not in PHOTO_EXT:
            return None  # the UI shows a video tile instead of pulling a large file
        with tempfile.TemporaryDirectory(dir=paths.CACHE) as tmp:
            local = Path(tmp) / f"in{ext}"
            out = Path(tmp) / "thumb.jpg"

            async def fetch(afc: AfcService):
                local.write_bytes(await afc.get_file_contents(src))

            await self._afc_call(udid, fetch)
            await asyncio.to_thread(system.convert_image, local, out, "jpeg", 80, 360)
            return out.read_bytes() if out.exists() else None

    async def export_photos(
        self, job: Job, udid: str, ids: list[str], dest: Path, convert_heic: bool, include_live: bool
    ) -> dict[str, Any]:
        wanted: list[str] = []
        for pid in ids:
            self._check_photo_id(udid, pid)
            wanted.append(pid)
            companion = self._photo_index[udid][pid].get("live_companion")
            if include_live and companion and companion not in wanted:
                wanted.append(companion)
        dest.mkdir(parents=True, exist_ok=True)

        sizes: dict[str, int] = {}

        async def measure(afc: AfcService):
            for pid in wanted:
                sizes[pid] = (await afc.stat(f"/DCIM/{pid}"))["st_size"]

        job.update(progress=0, detail="Getting ready…")
        await self._afc_call(udid, measure)
        total = sum(sizes.values()) or 1
        done_bytes = 0
        written: list[str] = []
        converted = 0
        for n, pid in enumerate(wanted, 1):
            src = f"/DCIM/{pid}"
            target = _unique_path(dest / posixpath.basename(pid))
            job.update(detail=f"Copying {posixpath.basename(pid)} ({n} of {len(wanted)})")

            base_bytes = done_bytes  # a retry restarts this file from scratch

            async def copy(afc: AfcService, src=src, target=target, pid=pid, start_bytes=base_bytes):
                nonlocal done_bytes
                size = sizes[pid]

                def progressed(written: int) -> None:
                    nonlocal done_bytes
                    done_bytes = start_bytes + written
                    job.update(progress=100 * done_bytes / total)

                with open(target, "wb") as fh:
                    await _read_exact(afc, src, fh, size, progressed)
                st = await afc.stat(src)
                ts = st.get("st_birthtime") or st.get("st_mtime")
                if ts is not None:
                    os.utime(target, (time.time(), ts.timestamp()))

            try:
                await self._afc_call(udid, copy)
            except BaseException:  # also Stop: never leave a cut-off photo or video behind
                target.unlink(missing_ok=True)
                raise
            if convert_heic and target.suffix.lower() in (".heic", ".heif"):
                jpg = _unique_path(target.with_suffix(".jpg"))
                ok, _ = await asyncio.to_thread(system.convert_image, target, jpg, "jpeg", 92)
                if ok and jpg.exists():
                    shutil.copystat(target, jpg)
                    target.unlink()
                    target = jpg
                    converted += 1
            written.append(str(target))
        return {"count": len(written), "folder": str(dest), "converted": converted}


def _mark_deleted(items: list[dict[str, Any]], trashed: Optional[set[str]]) -> None:
    by_id = {i["id"]: i for i in items}
    for i in items:
        i["deleted"] = bool(trashed) and i["id"] in trashed
    for i in items:  # the video half of a deleted Live Photo is deleted too
        if i["deleted"] and i.get("live_companion") in by_id:
            by_id[i["live_companion"]]["deleted"] = True


def _keep_date(target: Path, st: dict) -> None:
    """Give a copied file the phone's modified date (as copying used to)."""
    ts = st.get("st_mtime") or st.get("st_birthtime")
    try:
        if ts is not None:
            os.utime(target, (time.time(), ts.timestamp() if hasattr(ts, "timestamp") else float(ts)))
    except (OSError, ValueError, OverflowError):
        pass


async def _read_exact(afc: AfcService, src: str, fh, size: int, on_bytes=None) -> None:
    """Copy exactly `size` bytes of a phone file into `fh`. A read that comes back short (the file changed, or the
    connection hiccuped) raises OSError, so it is retried or reported, never saved as a cut-off file that looks fine."""
    handle = await afc.fopen(src)
    written = 0
    try:
        while written < size:
            chunk = await afc.fread(handle, min(CHUNK, size - written))
            if not chunk:
                break
            fh.write(chunk)
            written += len(chunk)
            if on_bytes is not None:
                on_bytes(written)
    finally:
        await afc.fclose(handle)
    if written != size:
        raise OSError(f"{posixpath.basename(src)}: only {written} of {size} bytes arrived from the iPhone")


async def _stream_from_phone(afc: AfcService, src: str, target: Path, size: int) -> None:
    """Copy a big file in chunks straight to disk (reading it whole was 15x slower and used its size in memory)."""
    part = target.with_name(target.name + ".part")
    try:
        with open(part, "wb") as fh:
            await _read_exact(afc, src, fh, size)
        part.replace(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def trashed_from_library(folder: Path) -> set[str]:
    """Camera-roll ids ("100APPLE/IMG_0001.HEIC") of photos in Recently Deleted, from a Photos library copy."""
    return library_facts(folder)[0]


def library_facts(folder: Path) -> tuple[set[str], dict[str, str]]:
    """From a Photos library copy: the ids in Recently Deleted, and when each photo was taken (ISO dates, for the
    month headings on the Photos page). Works on a throwaway clone, because opening the database folds its journal in."""
    import sqlite3

    with tempfile.TemporaryDirectory(dir=paths.CACHE) as tmp:
        for name in ("Photos.sqlite", "Photos.sqlite-wal"):
            if (folder / name).exists():
                system.clone_or_copy(folder / name, Path(tmp) / name)
        con = sqlite3.connect(Path(tmp) / "Photos.sqlite")
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(ZASSET)")}
            if not {"ZDIRECTORY", "ZFILENAME", "ZTRASHEDSTATE"} <= cols:
                return set(), {}
            date_col = "ZDATECREATED" if "ZDATECREATED" in cols else "NULL"
            rows = con.execute(f"SELECT ZDIRECTORY, ZFILENAME, ZTRASHEDSTATE, {date_col} FROM ZASSET").fetchall()
        finally:
            con.close()
    trashed: set[str] = set()
    dates: dict[str, str] = {}
    epoch = datetime(2001, 1, 1, tzinfo=timezone.utc)
    for directory, name, state, created in rows:
        if not (directory and name):
            continue
        folder_name = directory.split("/", 1)[1] if directory.upper().startswith("DCIM/") else directory
        pid = f"{folder_name}/{name}"
        if state == 1:
            trashed.add(pid)
        if isinstance(created, (int, float)):
            try:
                dates[pid] = (epoch + timedelta(seconds=created)).isoformat()
            except (OverflowError, ValueError):
                pass
    return trashed, dates


# ---------------------------------------------------------------- storage by category
async def storage_breakdown(manager: "DeviceManager", udid: str) -> dict[str, Any]:
    info = await manager.info(udid)
    apps = await manager.apps(udid)
    ld = await manager.paired_lockdown(udid)
    disk: dict[str, Any] = {}
    # Photo usage is only in the ".factory" variant on recent iOS (seen on iOS 18.7).
    for domain in ("com.apple.disk_usage.factory", "com.apple.disk_usage"):
        try:
            disk.update(await answer(ld.get_value(domain=domain)) or {})
        except Exception:  # noqa: BLE001
            pass
    try:
        music_b = sum(m.get("size") or 0 for m in await manager.music(udid))
    except Exception:  # noqa: BLE001 - music is optional
        music_b = 0
    out = breakdown_from(info["storage"], apps, disk, music_b)
    manager._backup_estimate[udid] = out["backup_estimate_gb"]
    return out


def breakdown_from(storage: dict[str, Any], apps: list[dict[str, Any]], disk: dict[str, Any], music_b: int = 0) -> dict[str, Any]:
    gb = lambda n: round((n or 0) / 1e9, 1)  # noqa: E731
    app_b = sum(a.get("app_bytes") or 0 for a in apps)
    data_b = sum(a.get("data_bytes") or 0 for a in apps)
    photos_b = disk.get("PhotoUsage") or disk.get("CameraUsage") or 0
    media_b = music_b or (disk.get("MediaCacheUsage") if (disk.get("MediaCacheUsage") or 0) > 1e8 else 0)
    used = (storage.get("used_gb") or 0) * 1e9
    known = app_b + data_b + photos_b + media_b
    cats = [("Apps", app_b, "#7c3aed"), ("App data", data_b, "#c084fc"), ("Photos", photos_b, "#f97316"), ("Music", media_b, "#ec4899"),
            ("System & other", max(0.0, used - known), "#94a3b8")]
    # A backup leaves out the apps themselves (they come back from the App Store) and music copied from a computer.
    estimate = gb(max(used - app_b - music_b, 0)) if used else None
    return {"total_gb": storage.get("total_gb"), "free_gb": storage.get("free_gb"),
            "categories": [{"name": n, "gb": gb(b), "color": c} for n, b, c in cats if b > 0],
            "backup_estimate_gb": estimate,
            "note": "Estimated from what the iPhone reports; Settings › General › iPhone Storage can differ slightly."}


# ---------------------------------------------------------------- music and books on the phone
MEDIA_DB = "/iTunes_Control/iTunes/MediaLibrary.sqlitedb"


async def list_music(manager: "DeviceManager", udid: str) -> list[dict[str, Any]]:
    async def read(afc: AfcService):
        with tempfile.TemporaryDirectory(dir=paths.CACHE) as tmp:
            db = Path(tmp) / "media.sqlitedb"
            try:
                db.write_bytes(await afc.get_file_contents(MEDIA_DB))
            except Exception:  # noqa: BLE001 - no library on the phone
                return []
            return _music_from_db(db)

    return await manager._afc_call(udid, read)


def _music_from_db(db_path: Path) -> list[dict[str, Any]]:
    import sqlite3

    con = sqlite3.connect(system.ro_uri(db_path), uri=True)
    try:
        def cols(t: str) -> set[str]:
            return {r[1] for r in con.execute(f"PRAGMA table_info({t})")}
        ic, xc = cols("item"), cols("item_extra")
        if not {"item_pid", "base_location_id"} <= ic or not {"item_pid", "title", "location"} <= xc:
            return []
        artist = "(SELECT item_artist FROM item_artist a WHERE a.item_artist_pid = i.item_artist_pid)" if "item_artist_pid" in ic and cols("item_artist") else "NULL"
        album = "(SELECT album FROM album b WHERE b.album_pid = i.album_pid)" if "album_pid" in ic and cols("album") else "NULL"
        size = "x.file_size" if "file_size" in xc else "NULL"
        rows = con.execute(
            f"SELECT i.item_pid, x.title, {artist} AS artist, {album} AS album, {size} AS size, x.location, l.path "
            "FROM item i JOIN item_extra x ON x.item_pid = i.item_pid JOIN base_location l ON l.base_location_id = i.base_location_id "
            "WHERE x.location IS NOT NULL AND x.location != '' ORDER BY artist, album, x.title").fetchall()
    finally:
        con.close()
    return [{"id": str(pid), "title": t or loc, "artist": a or "", "album": al or "", "size": sz,
             "path": "/" + posixpath.join((base or "").strip("/"), loc)} for pid, t, a, al, sz, loc, base in rows]


async def list_books(manager: "DeviceManager", udid: str) -> list[dict[str, Any]]:
    import plistlib

    async def read(afc: AfcService):
        out: list[dict[str, Any]] = []
        for plist_path in ("/Books/Books.plist", "/Books/Purchases/Purchases.plist"):
            try:
                data = plistlib.loads(await afc.get_file_contents(plist_path))
            except Exception:  # noqa: BLE001
                continue
            folder = posixpath.dirname(plist_path)
            for b in data.get("Books", []):
                rel = b.get("Path") or b.get("Package Hash")
                if not rel:
                    continue
                path = rel if rel.startswith("/") else posixpath.join(folder, rel)
                out.append({"id": path, "title": b.get("Name") or b.get("Title") or posixpath.basename(rel), "author": b.get("Artist") or "",
                            "kind": "pdf" if path.lower().endswith(".pdf") else "epub", "path": path})
        return out

    return await manager._afc_call(udid, read)


async def copy_media(manager: "DeviceManager", job: Job, udid: str, items: list[dict[str, Any]], dest: Path, kind: str) -> dict[str, Any]:
    dest.mkdir(parents=True, exist_ok=True)
    done = 0
    failed: list[dict[str, str]] = []
    for n, it in enumerate(items, 1):
        job.update(progress=100 * (n - 1) / max(1, len(items)), detail=f"Copying {it['title']} ({n} of {len(items)})")
        ext = posixpath.splitext(it["path"])[1] or (".epub" if kind == "book" else ".m4a")
        base = f"{it['artist']} - {it['title']}" if kind == "music" and it.get("artist") else it["title"]
        target = _unique_path(dest / (re.sub(r'[\\/:*?"<>|]', "_", base)[:120] + ext))

        async def pull(afc: AfcService, src=it["path"], target=target):
            if await afc.isdir(src):  # books are kept unpacked: zip them back into an .epub
                await _zip_epub(afc, src, target)
            else:
                real = await afc.resolve_path(src)  # a link would be sized by itself and cut short
                st = await afc.stat(real)
                with open(target, "wb") as fh:
                    await _read_exact(afc, real, fh, int(st["st_size"]))
                _keep_date(target, st)

        try:
            await manager._afc_call(udid, pull)
            done += 1
        except UserFacingError:  # the connection dropped: stop here and say so, the rest would fail too
            target.unlink(missing_ok=True)
            raise
        except Exception as exc:  # noqa: BLE001 - one missing song must not stop the rest
            target.unlink(missing_ok=True)
            failed.append({"name": it["title"], "reason": friendly_error(exc)[:160]})
        except BaseException:  # Stop: no half-copied file left behind
            target.unlink(missing_ok=True)
            raise
    return {"count": done, "failed": failed, "folder": str(dest)}


async def _zip_epub(afc: AfcService, src: str, target: Path) -> None:
    import zipfile

    files: list[str] = []

    async def walk(p: str) -> None:
        for name in await afc.listdir(p):
            if name in (".", ".."):
                continue
            full = posixpath.join(p, name)
            if await afc.isdir(full):
                await walk(full)
            else:
                files.append(full)

    await walk(src)
    with zipfile.ZipFile(target, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)  # must come first
        for f in files:
            rel = posixpath.relpath(f, src)
            if rel != "mimetype":
                z.writestr(rel, await afc.get_file_contents(f), compress_type=zipfile.ZIP_DEFLATED)


def _safe_app_path(path: str) -> str:
    """Only paths inside the app's shared Documents folder."""
    p = posixpath.normpath("/" + (path or "/Documents").lstrip("/"))
    if not (p == "/Documents" or p.startswith("/Documents/")):
        raise UserFacingError("Only the app's shared Documents folder can be opened.")
    return p


async def _house_arrest(manager: "DeviceManager", udid: str, bundle_id: str) -> HouseArrestService:
    ld = await manager.paired_lockdown(udid)
    try:
        return await HouseArrestService.create(ld, bundle_id, documents_only=True)
    except Exception as exc:  # noqa: BLE001
        raise UserFacingError("This app does not share files with computers.") from exc


async def list_app_files(manager: "DeviceManager", udid: str, bundle_id: str, path: str = "/Documents") -> list[dict[str, Any]]:
    path = _safe_app_path(path)
    svc = await _house_arrest(manager, udid, bundle_id)
    try:
        out = []
        for name in await svc.listdir(path):
            if name in (".", ".."):
                continue
            full = posixpath.join(path, name)
            st = await svc.stat(full)
            is_dir = st.get("st_ifmt") == "S_IFDIR"
            mt = st.get("st_mtime")
            out.append({"name": name, "path": full, "dir": is_dir, "size": None if is_dir else st.get("st_size"),
                        "modified": mt.isoformat() if hasattr(mt, "isoformat") else None})
        return sorted(out, key=lambda e: (not e["dir"], e["name"].lower()))
    finally:
        await svc.aclose()


async def save_app_file(manager: "DeviceManager", udid: str, bundle_id: str, path: str, dest: Path) -> Path:
    path = _safe_app_path(path)
    dest.mkdir(parents=True, exist_ok=True)
    target = _unique_path(dest / posixpath.basename(path))
    svc = await _house_arrest(manager, udid, bundle_id)
    try:
        if await svc.isdir(path):
            raise UserFacingError("Choose a file, not a folder.")
        real = await svc.resolve_path(path)
        st = await svc.stat(real)
        with open(target, "wb") as fh:
            await _read_exact(svc, real, fh, int(st["st_size"]))
        _keep_date(target, st)
    except BaseException:
        target.unlink(missing_ok=True)  # no empty or cut-off file left with a normal name
        raise
    finally:
        await svc.aclose()
    return target


def _unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    stem, suffix = p.stem, p.suffix
    for i in range(2, 10_000):
        candidate = p.with_name(f"{stem} ({i}){suffix}")
        if not candidate.exists():
            return candidate
    raise UserFacingError(f"Too many files named {p.name} in that folder.")
