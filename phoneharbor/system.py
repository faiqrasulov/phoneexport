"""Everything that differs between macOS and Windows, in one place.

macOS uses its own tools (sips, afconvert, avconvert, diskutil, the Trash, Finder).
Windows uses Python libraries instead: pillow-heif for photos, PyAV (ffmpeg's libraries) for sound and
video, psutil for drives, send2trash for the Recycle Bin, File Explorer for "Show in folder".
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

IS_MAC = sys.platform == "darwin"
IS_WINDOWS = os.name == "nt"

# Words the interface uses for this computer's own places.
PC = "Mac" if IS_MAC else "PC"  # "this Mac" / "this PC"
COMPUTER = f"This {PC}"
APPLE_APP = "Finder" if IS_MAC else "Apple Devices"  # Apple's own app for iPhone backups
TRASH = "Trash" if IS_MAC else "Recycle Bin"
FILE_MANAGER = "Finder" if IS_MAC else "File Explorer"


# ---------------------------------------------------------------- folders
# PhoneExport was called PhoneHarbor until version 0.6.0; its folders keep working (see paths.py and backups.py).
LEGACY_NAME = "PhoneHarbor"


def app_support(home: Path, name: str = "PhoneExport") -> Path:
    if IS_WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local") / name
    return home / "Library/Application Support" / name


def log_file(home: Path) -> Path:
    if IS_WINDOWS:
        return app_support(home) / "PhoneExport.log"
    return home / "Library/Logs/PhoneExport.log"


def apple_backup_folders(home: Path) -> list[Path]:
    """Where Apple's own app keeps iPhone backups: Finder on a Mac; iTunes or the Apple Devices app on Windows."""
    if IS_WINDOWS:
        appdata = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
        return [home / "Apple/MobileSync/Backup", appdata / "Apple Computer/MobileSync/Backup"]
    return [home / "Library/Application Support/MobileSync/Backup"]


# ---------------------------------------------------------------- time
def to_local(dt):
    """A UTC datetime in this computer's time zone. On Windows, .astimezone() fails for dates before 1970
    (contact birthdays, or iOS's "no year" 1604), so fall back to today's offset instead of failing the page."""
    from datetime import datetime, timezone

    try:
        return dt.astimezone()
    except (OSError, OverflowError, ValueError):
        return dt.astimezone(timezone(datetime.now().astimezone().utcoffset()))


# ---------------------------------------------------------------- opening things
def reveal(p: Path) -> None:
    """Show a file in Finder / File Explorer (selected), or open a folder."""
    if IS_WINDOWS:
        if p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            os.startfile(str(p))  # noqa: S606 - a folder the user asked to see
    else:
        subprocess.Popen(["/usr/bin/open", "-R", str(p)] if p.is_file() else ["/usr/bin/open", str(p)])


def open_contacts_file(vcf: Path) -> None:
    """Hand a vCard to the computer's contacts app; that app asks before importing."""
    if IS_WINDOWS:
        os.startfile(str(vcf))  # noqa: S606 - opens with the app registered for .vcf (People / Outlook)
    else:
        subprocess.Popen(["/usr/bin/open", "-a", "Contacts", str(vcf)])


def move_to_trash(p: Path) -> tuple[bool, str]:
    if IS_WINDOWS:
        try:
            # Only send2trash's IFileOperation path (needs pywin32) refuses what the Recycle Bin can't hold.
            # Its older fallback would delete such a folder for good without asking, so never use that one.
            from send2trash.win.modern import send2trash
        except ImportError:
            return False, "the Recycle Bin helper (pywin32) is missing"
        try:
            send2trash(str(p))
            return True, ""
        except Exception as exc:  # noqa: BLE001
            return False, f"{exc}. If the backup is too big for the Recycle Bin, delete its folder in File Explorer instead"
    try:
        from Foundation import NSURL, NSFileManager

        ok, _, err = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(NSURL.fileURLWithPath_(str(p)), None, None)
        return bool(ok), str(err or "")
    except ImportError:
        return False, "the Trash is not available"


# ---------------------------------------------------------------- the iPhone connection (Windows)
APPLE_DEVICES_STORE = "ms-windows-store://pdp/?productid=9NP83LWLPZ9K"  # Apple Devices in the Microsoft Store


def apple_service_running() -> bool:
    """Windows: is Apple's iPhone connection service (usbmuxd, port 27015) listening?
    It comes with the Apple Devices app or iTunes."""
    import socket

    try:
        with socket.create_connection(("127.0.0.1", 27015), timeout=1):
            return True
    except OSError:
        return False


def open_apple_devices_store() -> None:
    os.startfile(APPLE_DEVICES_STORE)  # noqa: S606 - the Microsoft Store page; the user installs it there


# ---------------------------------------------------------------- databases
def ro_uri(path) -> str:
    """SQLite read-only address for a file. Built with as_uri() so a folder name with #, ? or % still opens."""
    return Path(path).resolve().as_uri() + "?mode=ro"


# ---------------------------------------------------------------- copying
def clone_or_copy(src: Path, dst: Path) -> None:
    """Copy one file. On a Mac's APFS disk this is an instant clone that takes no extra space."""
    if IS_MAC:
        import ctypes

        try:
            libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
            if libc.clonefile(str(src).encode(), str(dst).encode(), 0) == 0:
                return
        except (OSError, AttributeError):
            pass
    shutil.copyfile(src, dst)


def copy_tree(src: Path, dst: Path) -> None:
    """Copy a folder (dst must not exist). Instant on APFS; a plain copy elsewhere."""
    if IS_MAC and subprocess.run(["/bin/cp", "-c", "-R", str(src), str(dst)], capture_output=True).returncode == 0:
        return
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)


def folder_size(p: Path) -> Optional[int]:
    """Bytes used by a folder and everything in it."""
    if IS_MAC:
        out = subprocess.run(["/usr/bin/du", "-sk", str(p)], capture_output=True).stdout
        try:
            return int(out.split()[0]) * 1024
        except (IndexError, ValueError):
            return None
    total = 0
    for dirpath, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += os.stat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


# ---------------------------------------------------------------- photos
def _pillow():
    from PIL import Image

    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except ImportError:
        pass
    return Image


def convert_image(src: Path, out: Path, fmt: str = "jpeg", quality: int = 90, max_side: Optional[int] = None) -> tuple[bool, str]:
    """Photo (HEIC, PNG, TIFF…) → JPEG or PNG, keeping the photo's date and camera details. Returns (ok, reason)."""
    if IS_MAC:
        cmd = ["/usr/bin/sips", "-s", "format", fmt] + (["-s", "formatOptions", str(int(quality))] if fmt == "jpeg" else [])
        cmd += (["-Z", str(max_side)] if max_side else []) + [str(src), "--out", str(out)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        ok = proc.returncode == 0 and out.exists() and out.stat().st_size > 0
        return ok, "" if ok else (proc.stderr or proc.stdout or "could not convert").strip()[-160:]
    if src.suffix.lower() == ".dng":  # Pillow would only save the small preview inside a raw photo
        return False, "raw (DNG) photos can't be converted on Windows yet"
    try:
        from PIL import ImageOps

        Image = _pillow()
        with Image.open(src) as im:
            exif = im.info.get("exif")
            icc = im.info.get("icc_profile")
            im = ImageOps.exif_transpose(im)  # turn it the right way up, as sips does
            if max_side:
                im.thumbnail((max_side, max_side))
            if fmt == "jpeg":
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                extra: dict[str, Any] = {"quality": int(quality)}
            else:
                extra = {}
            if exif:
                try:  # the picture is already turned upright: reset the orientation tag
                    e = Image.Exif()
                    e.load(exif)
                    e[0x0112] = 1
                    extra["exif"] = e.tobytes()
                except Exception:  # noqa: BLE001
                    extra["exif"] = exif
            if icc:
                extra["icc_profile"] = icc
            im.save(out, "JPEG" if fmt == "jpeg" else "PNG", **extra)
        return True, ""
    except Exception as exc:  # noqa: BLE001
        out.unlink(missing_ok=True)
        return False, f"could not read this photo ({exc})"[:160]


def heic_supported() -> bool:
    if IS_MAC:
        return subprocess.run(["/usr/bin/sips", "--help"], capture_output=True).returncode == 0
    try:
        import pillow_heif  # noqa: F401

        return True
    except ImportError:
        return False


def make_heic(src: Path, out: Path) -> None:
    """A HEIC copy of a picture (tests and samples)."""
    if IS_MAC:
        subprocess.run(["/usr/bin/sips", "-s", "format", "heic", str(src), "--out", str(out)], capture_output=True, check=True)
        return
    Image = _pillow()
    with Image.open(src) as im:
        im.save(out, "HEIF")


# ---------------------------------------------------------------- sound and video
# Windows: PyAV (ffmpeg's libraries inside Python). A separate ffmpeg.exe is not used, because company
# PCs often block programs that are not installed by IT, while Python's own libraries still load.
def _aac_stream(outp, rate: int, layout: str):
    a = outp.add_stream("aac", rate=rate)
    a.codec_context.layout = layout
    a.bit_rate = 128_000 if layout != "mono" else 64_000
    return a


def _encode_audio(ain, aout, resampler, frame, outp) -> None:
    for f in resampler.resample(frame):
        f.pts = None  # let the encoder count samples
        outp.mux(aout.encode(f))


def audio_to_m4a(src: Path, out: Path) -> bool:
    """AMR voicemail or a WAV → AAC in .m4a, which the window and every computer can play."""
    if IS_MAC:
        subprocess.run(["/usr/bin/afconvert", "-f", "m4af", "-d", "aac", str(src), str(out)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return out.exists() and out.stat().st_size > 0
    try:
        import av

        with av.open(str(src)) as inp, av.open(str(out), "w", format="ipod") as outp:
            ain = inp.streams.audio[0]
            layout = "mono" if (ain.codec_context.channels or 1) == 1 else "stereo"
            rate = ain.codec_context.sample_rate or 44100
            aout = _aac_stream(outp, rate, layout)
            resampler = av.AudioResampler(format="fltp", layout=layout, rate=rate)
            for frame in inp.decode(ain):
                _encode_audio(ain, aout, resampler, frame, outp)
            for f in resampler.resample(None):
                outp.mux(aout.encode(f))
            outp.mux(aout.encode(None))
    except Exception:  # noqa: BLE001 - the caller falls back to the original file
        out.unlink(missing_ok=True)
        return False
    return out.exists() and out.stat().st_size > 0


# Largest size each choice allows (long side × short side), like Apple's avconvert presets.
VIDEO_BOX = {"1080p": (1920, 1080), "4k": (3840, 2160), "720p": (1280, 720)}


def _even(n: float) -> int:
    return max(2, int(n) // 2 * 2)


def video_to_mp4(src: Path, out: Path, preset: str, progress=None) -> tuple[bool, str]:
    """HEVC/MOV → H.264 MP4 on Windows: upright, no bigger than the chosen size, sound kept, original date kept.
    `progress(fraction)` is called now and then."""
    import av

    long_max, short_max = VIDEO_BOX[preset]
    try:
        with av.open(str(src)) as probe:  # the first picture says how the video is turned
            if not probe.streams.video:
                return False, "this file has no picture"
            first = next(probe.decode(video=0))
            first_info = (round(getattr(first, "rotation", 0) or 0), first.width, first.height)
        with av.open(str(src)) as inp, av.open(str(out), "w", format="mp4", options={"movflags": "+faststart"}) as outp:
            vin = inp.streams.video[0]
            vin.thread_type = "AUTO"
            ain = inp.streams.audio[0] if inp.streams.audio else None
            outp.metadata.update({k: v for k, v in inp.metadata.items() if k in ("creation_time", "location", "com.apple.quicktime.creationdate")})
            duration = float(inp.duration / av.time_base) if inp.duration else None

            # picture steps: turn upright, shrink to the chosen size, 8-bit colour that every player shows
            rot, w, h = first_info
            if rot in (90, -90, 270, -270):
                w, h = h, w
            scale = min(1.0, long_max / max(w, h), short_max / min(w, h))
            ow, oh = _even(w * scale), _even(h * scale)
            vout = outp.add_stream("libx264", rate=vin.average_rate or vin.guessed_rate or 30)
            vout.width, vout.height, vout.pix_fmt = ow, oh, "yuv420p"
            vout.time_base = vin.time_base
            vout.codec_context.time_base = vin.time_base
            vout.options = {"crf": "20", "preset": "medium"}
            graph = av.filter.Graph()
            steps = [graph.add_buffer(template=vin)]
            if rot in (-90, 270):
                steps.append(graph.add("transpose", "clock"))
            elif rot in (90, -270):
                steps.append(graph.add("transpose", "cclock"))
            elif rot in (180, -180):
                steps += [graph.add("hflip"), graph.add("vflip")]
            steps += [graph.add("scale", f"{ow}:{oh}"), graph.add("format", "yuv420p"), graph.add("buffersink")]
            graph.link_nodes(*steps).configure()

            aout = resampler = None
            if ain is not None:
                layout = "mono" if (ain.codec_context.channels or 2) == 1 else "stereo"
                rate = ain.codec_context.sample_rate or 44100
                aout = _aac_stream(outp, rate, layout)
                resampler = av.AudioResampler(format="fltp", layout=layout, rate=rate)

            def put_video(frame) -> None:
                graph.push(frame)
                while True:
                    try:
                        f = graph.pull()
                    except (av.error.BlockingIOError, av.error.EOFError):
                        break
                    outp.mux(vout.encode(f))

            streams = [s for s in (vin, ain) if s is not None]
            last = 0.0
            for packet in inp.demux(*streams):
                for frame in packet.decode():
                    if packet.stream is vin:
                        put_video(frame)
                        if progress and duration and frame.time is not None and frame.time - last > 1:
                            last = frame.time
                            progress(min(1.0, frame.time / duration))
                    else:
                        _encode_audio(ain, aout, resampler, frame, outp)
            graph.push(None)
            while True:
                try:
                    outp.mux(vout.encode(graph.pull()))
                except (av.error.BlockingIOError, av.error.EOFError):
                    break
            outp.mux(vout.encode(None))
            if aout is not None:
                for f in resampler.resample(None):
                    outp.mux(aout.encode(f))
                outp.mux(aout.encode(None))
        ok = out.exists() and out.stat().st_size > 0
        return ok, "" if ok else "could not convert"
    except Exception as exc:  # noqa: BLE001
        out.unlink(missing_ok=True)
        return False, f"could not convert this video ({exc})"[:160]


# ---------------------------------------------------------------- drives
def windows_drives() -> list[dict[str, Any]]:
    """Drive letters other than the Windows drive: {root, name, filesystem, writable, removable}."""
    import ctypes

    import psutil

    system_drive = (os.environ.get("SystemDrive") or "C:").upper().rstrip("\\") + "\\"
    out = []
    for part in psutil.disk_partitions(all=False):
        root = part.mountpoint
        if root.upper() == system_drive or "cdrom" in part.opts or not part.fstype:
            continue
        label = ctypes.create_unicode_buffer(261)
        ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(root), label, 261, None, None, None, None, 0)
        out.append({"root": Path(root), "name": f"{label.value or 'Drive'} ({root.rstrip(chr(92))})",
                    "filesystem": part.fstype, "writable": "ro" not in part.opts.split(","),
                    "removable": "removable" in part.opts})
    return out


def windows_drive_of(path: Path) -> Optional[Path]:
    """The drive root (E:\\) for a path that is not on the Windows drive, else None."""
    anchor = Path(path).anchor
    system_drive = (os.environ.get("SystemDrive") or "C:").upper().rstrip("\\") + "\\"
    if not anchor or anchor.upper() == system_drive or anchor.startswith("\\\\"):
        return None
    return Path(anchor)


def windows_volume_info(root: Path) -> dict[str, Any]:
    """{name, filesystem} for a connected drive root, {} when it is not connected."""
    import ctypes

    if not root.exists():
        return {}
    label, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(str(root)), label, 261, None, None, None, fs, 261)
    if not ok:
        return {}
    return {"name": f"{label.value or 'Drive'} ({str(root).rstrip(chr(92))})", "filesystem": fs.value}
