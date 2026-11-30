"""Local HTTP API + the interface. Listens on 127.0.0.1 only, and every /api call needs a per-launch token."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import logging
import secrets
import shutil
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, backups, licence, paths, settings, system
from .errors import AppleDevicesMissing, PasswordNeeded, UserFacingError, friendly_error
from .jobs import Jobs
from . import converter, expert, transfer
from .backupdata import KIND_LABELS, DataSession
from .messages import Sessions, open_chat_session, safe_name

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


class PhotoExport(BaseModel):
    ids: list[str]
    dest: Optional[str] = None
    convert_heic: bool = False
    include_live: bool = True


class LicenceKey(BaseModel):
    key: str


class OpenBackup(BaseModel):
    path: str
    password: Optional[str] = None
    source: str = "messages"  # messages | whatsapp | whatsapp_business


class MessagesExport(BaseModel):
    chat_ids: list[int] = []
    dest: Optional[str] = None
    include_attachments: bool = True
    make_pdf: bool = True


class PathBody(BaseModel):
    path: str


class Location(BaseModel):
    path: Optional[str] = None  # None = back up to this Mac


class DataExport(BaseModel):
    kinds: list[str] = []  # empty = Export everything
    dest: Optional[str] = None
    include_chats: bool = True
    make_pdf: bool = False


class SaveFile(BaseModel):
    domain: str
    path: str
    dest: Optional[str] = None


class AppFile(BaseModel):
    path: str
    dest: Optional[str] = None


class SaveApp(BaseModel):
    app: str
    dest: Optional[str] = None


class TransferBody(BaseModel):
    source: str
    target: str
    mode: str  # whatsapp | whatsapp_business | everything
    password: Optional[str] = None
    confirm: Optional[str] = None  # the receiving device's name, typed by the user
    app: Optional[str] = None  # bundle id, for mode "app"


class MediaCopy(BaseModel):
    kind: str  # music | book
    ids: list[str]
    dest: Optional[str] = None


class AppExport(BaseModel):
    make_pdf: bool = False
    dest: Optional[str] = None


class WifiBody(BaseModel):
    enabled: bool


class ConvertBody(BaseModel):
    paths: list[str]
    next_to_originals: bool = False
    dest: Optional[str] = None
    photo_format: str = "jpeg"
    quality: int = 90
    video_preset: str = "1080p"


IMAGE_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="chat-images")


def create_app(demo: bool = False, token: Optional[str] = None) -> FastAPI:
    token = token or secrets.token_urlsafe(24)
    jobs = Jobs()
    sessions = Sessions()
    if demo:
        from .demo import DemoDevices

        devices: Any = DemoDevices()
    else:
        from .device import DeviceManager

        devices = DeviceManager()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        sessions.close_all()
        await devices.close_all()

    app = FastAPI(title="PhoneExport", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.token = token
    app.state.jobs = jobs
    asset_tag = f"{__version__}-{secrets.token_hex(4)}"  # new per launch so the window never shows stale CSS/JS

    def _token_ok(supplied: Optional[str]) -> bool:
        # bytes: compare_digest raises on non-ASCII text, which turned a junk token into a 500 instead of a 403
        return bool(supplied) and secrets.compare_digest(supplied.encode("utf-8"), token.encode("utf-8"))

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = (request.headers.get("host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return JSONResponse({"error": "Forbidden host."}, status_code=403)  # blocks DNS-rebinding pages
        if request.url.path.startswith("/api/"):
            if not _token_ok(request.headers.get("x-ph-token") or request.query_params.get("t")):
                return JSONResponse({"error": "Forbidden."}, status_code=403)
        try:
            return await call_next(request)
        except RuntimeError as exc:
            # The request ended without an answer: in practice a dropped iPhone connection (over Wi-Fi). Say so
            # instead of letting the window show "No response returned".
            if str(exc) != "No response returned.":
                raise
            log.info("request %s ended without an answer", request.url.path)
            return JSONResponse({"error": "The connection to the iPhone dropped. Plug it in with a cable, unlock it, "
                                          "and try again."}, status_code=503)

    @app.exception_handler(Exception)
    async def on_error(_request: Request, exc: Exception):
        if isinstance(exc, PasswordNeeded):
            return JSONResponse({"error": str(exc), "needs_password": True}, status_code=401)
        if isinstance(exc, licence.ProNeeded):  # the window shows the "Get Pro" screen
            return JSONResponse({"error": str(exc), "needs_pro": True, "feature": exc.feature, **licence.status()}, status_code=402)
        status = 400 if isinstance(exc, (UserFacingError, ValueError)) else 500
        if status == 500:
            log.exception("unhandled error")
        return JSONResponse({"error": friendly_error(exc)}, status_code=status)

    # ---------------- interface
    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        # The page carries the token, so it is only given to the window PhoneExport opened (its address holds the
        # token). Before, any program on this computer could load "/" and read the token out of it.
        if not _token_ok(request.query_params.get("t")):
            return HTMLResponse("<!doctype html><meta charset=utf-8><title>PhoneExport</title><body style='font:15px "
                                "-apple-system,Segoe UI,sans-serif;padding:40px'>Open PhoneExport from its app icon.</body>",
                                status_code=403)
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        return page.replace("__PH_TOKEN__", token).replace("__PH_DEMO__", "true" if demo else "false").replace(
            "__PH_VERSION__", asset_tag
        ).replace("__PH_OS__", "mac" if system.IS_MAC else "windows").replace("__PH_PC__", "Mac" if system.IS_MAC else "PC").replace(
            "__PH_APPVER__", __version__)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # ---------------- devices
    @app.get("/api/about")
    async def about():
        return {"version": __version__, "log": str(paths.LOG_FILE) if paths.LOG_FILE.exists() else None,
                "data_export": str(paths.DEFAULT_DATA_EXPORT), "home": str(Path.home())}

    @app.get("/api/devices")
    async def list_devices():
        try:
            return {"devices": await devices.list_devices(), "demo": demo}
        except AppleDevicesMissing:  # Windows without Apple Devices / iTunes: the window shows how to fix it
            return {"devices": [], "demo": demo, "needs_apple_devices": True}

    # ---------------- PhoneExport Pro
    @app.get("/api/licence")
    async def licence_status():
        return licence.status()

    @app.post("/api/licence/activate")
    async def licence_activate(body: LicenceKey):
        return await asyncio.to_thread(licence.activate, body.key)

    @app.post("/api/licence/deactivate")
    async def licence_deactivate():
        return await asyncio.to_thread(licence.deactivate)

    @app.post("/api/licence/buy")
    async def licence_buy():
        """Open the shop's checkout page in the computer's own browser."""
        if not licence.BUY_URL:
            raise UserFacingError("The shop opens when the beta ends. Until then everything is free.")
        import webbrowser

        webbrowser.open(licence.BUY_URL)
        return {"ok": True}

    @app.post("/api/open-apple-devices")
    async def open_apple_devices():
        system.open_apple_devices_store()
        return {"ok": True}

    @app.post("/api/devices/{udid}/pair")
    async def pair(udid: str):
        job = jobs.running("pair", udid) or jobs.start("pair", f"Trusting this {system.PC}", lambda j: devices.pair(j, udid), udid)
        return job.to_dict()

    @app.get("/api/devices/{udid}/info")
    async def info(udid: str):
        data = await devices.info(udid)
        data["last_backup"] = backups.last_backup_date(udid)
        data["checkup"] = checkup(data)
        return data

    @app.get("/api/devices/{udid}/apps")
    async def apps(udid: str):
        return {"apps": await devices.apps(udid)}

    @app.get("/api/devices/{udid}/apps/{bundle_id}/icon")
    async def app_icon(udid: str, bundle_id: str):
        png = await devices.app_icon(udid, bundle_id)
        if not png:
            return Response(status_code=404)
        return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=86400"})

    @app.get("/api/devices/{udid}/apps/{bundle_id}/files")
    async def app_files(udid: str, bundle_id: str, path: str = "/Documents"):
        return {"entries": await devices.app_files(udid, bundle_id, path)}

    @app.post("/api/devices/{udid}/apps/{bundle_id}/files/save")
    async def app_file_save(udid: str, bundle_id: str, body: AppFile):
        licence.require("app-files")
        dest = Path(body.dest).expanduser() if body.dest else paths.DEFAULT_DATA_EXPORT / "App files"
        saved = await devices.save_app_file(udid, bundle_id, body.path, dest)
        return {"saved": str(saved)}

    @app.get("/api/devices/{udid}/storage")
    async def storage(udid: str):
        return await devices.storage(udid)

    @app.get("/api/devices/{udid}/music")
    async def music(udid: str):
        return {"items": await devices.music(udid)}

    @app.get("/api/devices/{udid}/books")
    async def books(udid: str):
        return {"items": await devices.books(udid)}

    @app.post("/api/devices/{udid}/media/copy")
    async def media_copy(udid: str, body: MediaCopy):
        licence.require("media")
        if body.kind not in ("music", "book"):
            raise UserFacingError("Unknown kind of media.")
        dest = Path(body.dest).expanduser() if body.dest else paths.DEFAULT_DATA_EXPORT / ("Music" if body.kind == "music" else "Books")
        n = len(body.ids)
        return jobs.start("media", f"Copying {n} {'song' if body.kind == 'music' else 'book'}{'s' if n != 1 else ''} to the {system.PC}",
                          lambda j: devices.copy_media(j, udid, body.kind, body.ids, dest), udid).to_dict()

    @app.get("/api/devices/{udid}/photos")
    async def photos(udid: str):
        items = await devices.photos(udid)
        return {"photos": items, "default_dest": str(paths.DEFAULT_PHOTO_EXPORT / datetime.now().strftime("%Y-%m-%d"))}

    @app.get("/api/devices/{udid}/wifi")
    async def wifi_setting(udid: str):
        return await devices.wifi_setting(udid)

    @app.post("/api/devices/{udid}/wifi")
    async def set_wifi_setting(udid: str, body: WifiBody):
        if jobs.busy(("backup", "transfer")):  # changing the connection mid-backup could drop it
            raise UserFacingError("Wait until the backup or transfer has finished, then change this.")
        return await devices.set_wifi_setting(udid, body.enabled)

    @app.get("/api/devices/{udid}/wallpaper")
    async def wallpaper(udid: str):
        get = getattr(devices, "wallpaper", None)  # the demo phones have none
        try:
            data = await get(udid) if get else None
        except Exception:  # noqa: BLE001 - the picture falls back to the drawn screen
            data = None
        if not data:
            return Response(status_code=204)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})

    @app.get("/api/devices/{udid}/photos/deleted")
    async def photos_deleted(udid: str):
        get = getattr(devices, "deleted_status", None)  # the demo phones have no Recently Deleted
        return await get(udid) if get else {"ready": True, "checking": False, "ids": []}

    @app.get("/api/devices/{udid}/photos/dates")
    async def photos_dates(udid: str):
        get = getattr(devices, "photo_dates", None)
        return {"dates": await get(udid) if get else {}}

    @app.get("/api/devices/{udid}/photos/thumb")
    async def thumb(udid: str, id: str):
        data = await devices.thumbnail(udid, id)
        if not data:
            return Response(status_code=204)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

    @app.post("/api/devices/{udid}/photos/export")
    async def export_photos(udid: str, body: PhotoExport):
        if not body.ids:
            raise UserFacingError("Select at least one photo or video.")
        dest = Path(body.dest).expanduser() if body.dest else paths.DEFAULT_PHOTO_EXPORT / datetime.now().strftime("%Y-%m-%d")
        title = f"Copying {len(body.ids)} item{'s' if len(body.ids) != 1 else ''} to the {system.PC}"
        job = jobs.start(
            "photos",
            title,
            lambda j: devices.export_photos(j, udid, body.ids, dest, body.convert_heic, body.include_live),
            udid,
        )
        return job.to_dict()

    @app.get("/api/backup-location")
    async def backup_location():
        return {"current": await asyncio.to_thread(backups.describe_location, settings.backup_root()),
                "drives": await asyncio.to_thread(backups.drives)}

    @app.post("/api/backup-location")
    async def set_backup_location(body: Location):
        if not body.path:
            settings.set_backup_root(None)
        else:
            root = Path(body.path).expanduser()
            if root.name not in (backups.FOLDER_ON_DRIVE, backups.LEGACY_FOLDER_ON_DRIVE) and root != paths.BACKUPS:
                root = backups.drive_folder(root)  # keep backups in their own folder on the chosen drive
            await asyncio.to_thread(backups.check_location, root)
            settings.set_backup_root(None if root == paths.BACKUPS else root)
        return await backup_location()

    async def _space(udid: str) -> dict[str, Any]:
        try:
            storage = (await devices.info(udid)).get("storage", {})
            used, exact = backups.backup_size_gb(storage), bool(storage.get("backup_estimate_gb"))
        except Exception:  # noqa: BLE001 - a missing number must not block the check
            used, exact = None, False
        # without the estimate (apps and music left out) the whole phone is an upper bound, not "about"
        return await asyncio.to_thread(backups.space_check, settings.backup_root(), udid, used, exact)

    @app.get("/api/devices/{udid}/backup-check")
    async def backup_check(udid: str):
        return await _space(udid)

    @app.post("/api/devices/{udid}/backup")
    async def backup(udid: str, force: bool = False):
        existing = jobs.running("backup", udid)
        if existing:
            return existing.to_dict()
        if jobs.busy(("transfer",)):
            raise UserFacingError("A transfer is running. Back up when it has finished.")
        if not force:
            check = await _space(udid)
            if not check["ok"]:
                return JSONResponse({"error": check["message"], "needs_space": True, "check": check}, status_code=409)
        existing = jobs.running("backup", udid)  # again: a second click may have started one during the space check
        if existing:
            return existing.to_dict()
        work = (lambda j: devices.demo_backup(j, udid)) if demo else (lambda j: backups.run_backup(j, devices, udid))
        return jobs.start("backup", "Backing up the iPhone", work, udid).to_dict()

    @app.post("/api/devices/{udid}/sample-backup")
    async def sample_backup(udid: str):
        existing = jobs.running("backup", udid)  # one backup of a phone at a time
        if existing:
            return existing.to_dict()
        if jobs.busy(("transfer",)):
            raise UserFacingError("A transfer is running. Back up when it has finished.")
        if demo:
            return JSONResponse({"error": "Data-only backups need a real iPhone."}, status_code=400)
        from . import sample

        return jobs.start("backup", "Making a data-only backup", lambda j: sample.run_sample_backup(j, devices, udid), udid).to_dict()

    # ---------------- backups & messages
    @app.get("/api/backups")
    async def list_backups():
        return await backups.list_backups()

    @app.post("/api/messages/open")
    async def open_backup(body: OpenBackup):
        folder = backups.known_backup_folder(body.path)
        meta = backups.read_backup(folder, "") or {}
        if body.password is None and meta.get("encrypted"):
            raise PasswordNeeded(
                "This backup is encrypted. Enter the backup password (the one set for encrypted backups, not the iPhone passcode)."
            )

        async def work(job):
            job.update(detail="Unlocking the backup… this can take up to a minute." if body.password else "Reading chats…")
            s = await asyncio.to_thread(open_chat_session, body.source, folder, body.password)
            sessions.add(s)
            return {"session": s.id, "source": body.source, "label": s.label, "device": s.device_name,
                    "chats": await asyncio.to_thread(s.chats), "default_dest": str(default_dest(s.kind))}

        return jobs.start("open", "Opening the backup", work, str(folder)).to_dict()

    @app.get("/api/messages/{sid}/chats/{chat_id}")
    async def chat_messages(sid: str, chat_id: int, limit: int = 400):
        s = sessions.get(sid)
        msgs = await asyncio.to_thread(s.messages, chat_id, limit)
        return {"messages": msgs}

    @app.get("/api/messages/{sid}/image")
    async def chat_image(sid: str, domain: str, rel: str, big: bool = False):
        """A photo inside a conversation, made small for the chat view (big=1 for the enlarged view)."""
        s = sessions.get(sid)
        # Its own two threads: a chat full of photos coming into view must not hold up opening the next chat.
        p, mime = await asyncio.get_running_loop().run_in_executor(IMAGE_POOL, s.image_preview, domain, rel, big)
        return FileResponse(p, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/messages/{sid}/export")
    async def export_messages(sid: str, body: MessagesExport):
        licence.require("export-chats")
        s = sessions.get(sid)
        dest = Path(body.dest).expanduser() if body.dest else default_dest(s.kind)
        n = len(body.chat_ids) or "all"
        return jobs.start(
            "messages",
            f"Exporting {n} {s.label} conversation{'s' if n != 1 else ''}",
            lambda j: asyncio.to_thread(s.export, j, body.chat_ids, dest, body.include_attachments, body.make_pdf),
            sid, threaded=True,
        ).to_dict()

    def _refuse_close_while_busy(sid: str) -> None:
        # An export reads the open backup in a thread; closing it underneath failed with a raw SQLite error and
        # left a half-written folder.
        if jobs.running("messages", sid) or jobs.running("export-data", sid):
            raise UserFacingError("This backup is being exported. Wait until that finishes, or press Stop, then close it.")

    @app.post("/api/messages/{sid}/close")
    async def close_backup(sid: str):
        _refuse_close_while_busy(sid)
        sessions.close(sid)
        return {"ok": True}

    # ---------------- your data (contacts, calls, notes… + Expert mode)
    def data_session(sid: str) -> DataSession:
        s = sessions.get(sid)
        if not isinstance(s, DataSession):
            raise UserFacingError("That backup was closed. Open it again.")
        return s

    @app.post("/api/data/open")
    async def open_data(body: OpenBackup):
        folder = backups.known_backup_folder(body.path)
        meta = backups.read_backup(folder, "") or {}
        if body.password is None and meta.get("encrypted"):
            raise PasswordNeeded(
                "This backup is encrypted. Enter the backup password (the one set for encrypted backups, not the iPhone passcode)."
            )

        async def work(job):
            job.update(detail="Unlocking the backup… this can take up to a minute." if body.password else "Reading the backup…")
            s = await asyncio.to_thread(DataSession, folder, body.password)
            sessions.add(s)
            job.update(detail="Counting what is inside…")
            summary = await asyncio.to_thread(s.summary)
            return {"session": s.id, **summary, "labels": KIND_LABELS, "default_dest": str(paths.DEFAULT_DATA_EXPORT)}

        return jobs.start("open-data", "Opening the backup", work, str(folder)).to_dict()

    @app.get("/api/data/{sid}/items/{kind}")
    async def data_items(sid: str, kind: str, limit: int = 500):
        s = data_session(sid)
        readers = s.readers()
        if kind not in readers:
            raise UserFacingError("Unknown kind of data.")
        items = await asyncio.to_thread(readers[kind])
        clean = [{k: v for k, v in it.items() if k != "audio"} for it in items]
        return {"items": clean[:limit], "total": len(clean)}

    @app.get("/api/data/{sid}/audio/{kind}/{item_id}")
    async def data_audio(sid: str, kind: str, item_id: int):
        s = data_session(sid)
        path, mime = await asyncio.to_thread(s.audio, kind, item_id)
        return FileResponse(path, media_type=mime)

    @app.post("/api/data/{sid}/export")
    async def data_export(sid: str, body: DataExport):
        licence.require("export-data")
        s = data_session(sid)
        bad = [k for k in body.kinds if k not in KIND_LABELS]
        if bad:
            raise UserFacingError("Unknown kind of data.")
        dest = Path(body.dest).expanduser() if body.dest else paths.DEFAULT_DATA_EXPORT
        title = "Exporting everything" if not body.kinds else f"Exporting {', '.join(KIND_LABELS[k] for k in body.kinds)}"
        return jobs.start("export-data", title,
                          lambda j: asyncio.to_thread(s.export, j, body.kinds, dest, body.include_chats and not body.kinds, body.make_pdf), sid,
                          threaded=True).to_dict()

    @app.post("/api/data/{sid}/contacts-to-mac")
    async def contacts_to_mac(sid: str):
        """Hand the contacts to the Mac's Contacts app as a vCard; Contacts itself asks the user before importing."""
        licence.require("contacts")
        s = data_session(sid)
        folder = paths.WORK / f"contacts-{sid}"
        shutil.rmtree(folder, ignore_errors=True)
        quiet = type("Q", (), {"update": lambda *a, **k: None})()
        result = await asyncio.to_thread(s.export, quiet, ["contacts"], folder, False, False)
        vcf = next(Path(result["folder"]).rglob("contacts.vcf"), None)
        if vcf is None:
            raise UserFacingError("This backup has no contacts.")
        count = vcf.read_text(encoding="utf-8", errors="replace").count("BEGIN:VCARD")
        try:
            system.open_contacts_file(vcf)
        except OSError as exc:  # Windows: no app is set up for contacts files
            raise UserFacingError("This PC has no app for contacts files. Use Download, then import contacts.vcf into Outlook or Gmail.") from exc
        return {"count": count}

    @app.get("/api/data/{sid}/domains")
    async def data_domains(sid: str):
        return {"domains": await asyncio.to_thread(data_session(sid).domains)}

    @app.get("/api/data/{sid}/files")
    async def data_files(sid: str, domain: str, path: str = ""):
        return {"entries": await asyncio.to_thread(data_session(sid).listdir, domain, path)}

    @app.post("/api/data/{sid}/files/save")
    async def data_save(sid: str, body: SaveFile):
        licence.require("file-save")
        dest = Path(body.dest).expanduser() if body.dest else paths.DEFAULT_DATA_EXPORT / "Files"
        saved = await asyncio.to_thread(data_session(sid).save_file, body.domain, body.path, dest)
        return {"saved": str(saved)}

    @app.get("/api/data/{sid}/view")
    async def data_view(sid: str, domain: str, path: str):
        return await asyncio.to_thread(expert.view_file, data_session(sid), domain, path)

    @app.get("/api/data/{sid}/table")
    async def data_table(sid: str, domain: str, path: str, table: str, offset: int = 0, limit: int = 100):
        return await asyncio.to_thread(expert.sqlite_rows, data_session(sid), domain, path, table, offset, limit)

    @app.get("/api/data/{sid}/image")
    async def data_image(sid: str, domain: str, path: str):
        p, mime = await asyncio.to_thread(expert.image_preview, data_session(sid), domain, path)
        return FileResponse(p, media_type=mime)

    @app.get("/api/data/{sid}/recover/{source}")
    async def data_recover(sid: str, source: str):
        return await asyncio.to_thread(expert.recover_deleted, data_session(sid), source)

    @app.post("/api/data/{sid}/recover/{source}/save")
    async def data_recover_save(sid: str, source: str, body: Location):
        licence.require("recover-save")
        s = data_session(sid)
        r = await asyncio.to_thread(expert.recover_deleted, s, source)
        dest = Path(body.path).expanduser() if body.path else paths.DEFAULT_DATA_EXPORT
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / safe_name(f"Recovered {r['label']} - {s.device_name} - {datetime.now():%Y-%m-%d %H.%M}.txt", 150)
        lines = [f"Possible deleted {r['label']} text from {s.device_name}", r.get("note", ""), ""] + [
            f"[{i['where']}] {i['text']}" for i in r["items"]]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"saved": str(target), "count": len(r["items"])}

    @app.get("/api/data/{sid}/chatapps")
    async def data_chatapps(sid: str):
        return {"apps": await asyncio.to_thread(expert.chat_apps, data_session(sid))}

    @app.post("/api/data/{sid}/chatapps/save")
    async def data_chatapps_save(sid: str, body: SaveApp):
        licence.require("chatapps")
        s = data_session(sid)
        dest = Path(body.dest).expanduser() if body.dest else paths.DEFAULT_DATA_EXPORT
        return jobs.start("export-data", f"Saving {body.app} data",
                          lambda j: asyncio.to_thread(expert.save_app_data, s, body.app, dest), sid,
                          threaded=True, cancellable=False).to_dict()  # one quick copy with no progress steps to stop at

    @app.get("/api/data/{sid}/chatapps/{app_name}/chats")
    async def data_app_chats(sid: str, app_name: str):
        return {"chats": await asyncio.to_thread(expert.app_chats, data_session(sid), app_name)}

    @app.get("/api/data/{sid}/chatapps/{app_name}/messages")
    async def data_app_messages(sid: str, app_name: str, key: str, limit: int = 400):
        return {"messages": await asyncio.to_thread(expert.app_messages, data_session(sid), app_name, key, limit)}

    @app.post("/api/data/{sid}/chatapps/{app_name}/export")
    async def data_app_export(sid: str, app_name: str, body: AppExport):
        licence.require("chatapps")
        s = data_session(sid)
        dest = Path(body.dest).expanduser() if body.dest else paths.DEFAULT_MESSAGES_EXPORT
        return jobs.start("export-data", f"Exporting {app_name} chats",
                          lambda j: asyncio.to_thread(expert.export_app_chats, j, s, app_name, dest, body.make_pdf), sid,
                          threaded=True).to_dict()

    @app.post("/api/data/{sid}/close")
    async def close_data(sid: str):
        _refuse_close_while_busy(sid)
        sessions.close(sid)
        return {"ok": True}

    # ---------------- phone-to-phone transfer
    def _mode(mode: str) -> str:
        if mode not in ("whatsapp", "whatsapp_business", "everything", "app"):
            raise UserFacingError("Unknown kind of transfer.")
        return mode

    @app.post("/api/transfer/check")
    async def transfer_check(body: TransferBody):
        return await transfer.preflight(devices, body.source, body.target, _mode(body.mode), body.app)

    @app.get("/api/transfer/apps")
    async def transfer_apps(source: str, target: str = ""):
        """Apps that could be moved, chat apps first: name, data size, whether the receiving device has it too."""
        chat = {b: name for name, ids in expert.CHAT_APPS.items() for b in ids if not b.startswith("group.")}
        s_apps = await devices.apps(source)
        t_apps = None  # unknown until the receiving device trusts this computer: then the list still shows
        if target:
            try:
                t_apps = {a["bundle_id"] for a in await devices.apps(target)}
            except UserFacingError:
                pass
        out = [{"bundle": a["bundle_id"], "name": a["name"], "data_bytes": a.get("data_bytes") or 0,
                "on_target": None if t_apps is None else a["bundle_id"] in t_apps, "chat": a["bundle_id"] in chat,
                "note": transfer.NOT_MOVABLE_SHORT.get(a["bundle_id"])}
               for a in s_apps]  # WhatsApp too: its tile shows its size and icon (the "Other app" list leaves it out)
        out.sort(key=lambda a: (not a["chat"], -a["data_bytes"]))
        return {"apps": out}

    @app.post("/api/transfer/start")
    async def transfer_start(body: TransferBody):
        licence.require("transfer")
        mode = _mode(body.mode)
        if jobs.running("transfer"):
            raise UserFacingError("A transfer is already running.")
        if jobs.running("backup", body.source) or jobs.running("backup", body.target):
            raise UserFacingError("One of these devices is being backed up. Start the transfer when that has finished.")
        check = await transfer.preflight(devices, body.source, body.target, mode, body.app)
        if not check["ok"]:
            raise UserFacingError(next(c["text"] for c in check["checks"] if c["level"] == "error"))
        name = check["target"]["name"]
        if (body.confirm or "").strip().casefold() != name.strip().casefold():
            raise UserFacingError(f"Type the receiving device's name exactly (“{name}”) to confirm.")
        label = "everything" if mode == "everything" else check["app"]["name"] if mode == "app" else transfer.APP_LABELS[mode]
        title = f"Moving {label} from {check['source']['name']} to {name}"
        if demo:
            work = lambda j: devices.demo_transfer(j, body.source, body.target, mode, body.password or "", body.app)  # noqa: E731
        else:
            work = lambda j: transfer.run_transfer(j, devices, body.source, body.target, mode, body.password or "", body.app)  # noqa: E731
        return jobs.start("transfer", title, work, body.target).to_dict()

    # ---------------- converter
    @app.post("/api/choose-files")
    async def choose_files():
        from . import dialogs

        return {"paths": await asyncio.to_thread(dialogs.choose_files, "Choose photos or videos to convert")}

    @app.post("/api/convert/describe")
    async def convert_describe(body: ConvertBody):
        return await asyncio.to_thread(converter.describe, body.paths)

    @app.post("/api/convert")
    async def convert_start(body: ConvertBody):
        licence.require("convert")
        n = len(converter.collect(body.paths))
        return jobs.start("convert", f"Converting {n} file{'s' if n != 1 else ''}",
                          lambda j: asyncio.to_thread(converter.convert, j, body.paths, body.next_to_originals, body.dest,
                                                      body.photo_format, body.quality, body.video_preset),
                          threaded=True).to_dict()

    # ---------------- jobs
    @app.get("/api/jobs")
    async def list_jobs():
        return {"jobs": jobs.list()}

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str):
        job = jobs.get(job_id)
        if not job:
            raise UserFacingError("Unknown task.")
        return job.to_dict()

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str):
        job = jobs.get(job_id)
        if job and job.status == "running" and not job.cancellable:
            raise UserFacingError("This step can't be stopped: stopping now could leave the phone half-restored. "
                                  "Keep both devices connected and unlocked until it finishes.")
        return {"cancelled": jobs.cancel(job_id)}

    # ---------------- Mac helpers
    @app.post("/api/choose-folder")
    async def choose_folder():
        from . import dialogs

        return {"path": await asyncio.to_thread(dialogs.choose_folder, "Choose where PhoneExport should save files")}

    @app.post("/api/backups/delete")
    async def delete_backup(body: PathBody):
        folder = backups.known_backup_folder(body.path)
        udid = (backups.read_backup(folder, "") or {}).get("udid")
        # The folder is named after the phone's ID; compare without regard to letter case, since older phones'
        # IDs can be written in upper case in one place and lower case in another.
        ids = {x.lower() for x in (udid, folder.name) if x}
        if any((j.target or "").lower() in ids for j in jobs.busy(("backup",))):
            raise UserFacingError("This iPhone is being backed up right now. Wait until it finishes.")
        if jobs.busy(("transfer",)):  # a transfer reads both phones' backups, and restores from one of them
            raise UserFacingError("A transfer is running and may need this backup. Wait until it finishes.")
        views = set(sessions.ids_for(folder))
        if any(j.target in views for j in jobs.busy(("messages", "export-data"))):
            raise UserFacingError("An export from this backup is running. Wait until it finishes, or stop it first.")
        closed = sessions.close_for(folder)  # its Messages / data views hold files open
        return {**await asyncio.to_thread(backups.move_to_trash, folder), "closed": closed}

    @app.post("/api/reveal")
    async def reveal(body: PathBody):
        p = Path(body.path).expanduser()
        if not p.exists():
            raise UserFacingError("That folder no longer exists.")
        system.reveal(p)
        return {"ok": True}

    return app


def default_dest(kind: str) -> Path:
    return paths.DEFAULT_WHATSAPP_EXPORT if kind == "whatsapp" else paths.DEFAULT_MESSAGES_EXPORT


def checkup(info: dict[str, Any]) -> list[dict[str, Any]]:
    """Three plain-language verdicts: battery, storage, backup. Each has one suggested action."""
    out = []
    b = info.get("battery") or {}
    h = b.get("health_pct")
    if h is None:
        out.append({"key": "battery", "level": "unknown", "title": "Battery", "text": "Battery health is not available for this iPhone."})
    else:
        level = "good" if h >= 85 else "watch" if h >= 80 else "bad"
        text = f"Holds about {h}% of its original charge" + (f" after {b['cycles']} charge cycles." if b.get("cycles") else ".")
        if level == "bad":
            text += " Below 80% Apple recommends a battery service."
        out.append({"key": "battery", "level": level, "title": "Battery", "text": text})
    s = info.get("storage") or {}
    free, pct = s.get("free_gb"), s.get("free_pct")
    if free is None:
        out.append({"key": "storage", "level": "unknown", "title": "Storage", "text": "Storage details are not available."})
    else:
        level = "good" if (pct or 0) >= 15 and free >= 5 else "watch" if (pct or 0) >= 8 and free >= 2 else "bad"
        text = f"{free:g} GB free of {s.get('total_gb'):g} GB."
        if level != "good":
            text += f" Copy photos to the {system.PC} or remove large apps to make room."
        out.append({"key": "storage", "level": level, "title": "Storage", "text": text, "action": "photos" if level != "good" else None})
    last = info.get("last_backup")
    if not last:
        out.append({"key": "backup", "level": "bad", "title": "Backup", "text": f"No backup on this {system.PC} yet.", "action": "backup"})
    else:
        days = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).days
        level = "good" if days <= 7 else "watch" if days <= 30 else "bad"
        when = "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"
        out.append({"key": "backup", "level": level, "title": "Backup", "text": f"Last backup on this {system.PC}: {when}.",
                    "action": "backup" if level != "good" else None})
    return out
