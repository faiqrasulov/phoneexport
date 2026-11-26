"""Convert iPhone photos and videos into formats every computer opens.

Photos: HEIC/HEIF (and PNG, TIFF, DNG…) → JPEG or PNG with macOS `sips`, or pillow-heif on Windows
(both keep the photo's metadata).
Videos: HEVC/MOV → H.264 MP4 with macOS `avconvert`, or PyAV on Windows. Originals are never changed.
"""
from __future__ import annotations

import logging
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from . import paths, system
from .errors import UserFacingError
from .jobs import Job

log = logging.getLogger("phoneharbor.converter")

PHOTO_IN = {".heic", ".heif", ".png", ".tif", ".tiff", ".dng", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_IN = {".mov", ".mp4", ".m4v", ".hevc", ".3gp"}
VIDEO_PRESETS = {"1080p": "Preset1920x1080", "4k": "Preset3840x2160", "720p": "Preset1280x720"}


def collect(selected: list[str]) -> list[Path]:
    out: list[Path] = []
    for raw in selected:
        p = Path(raw).expanduser()
        if p.is_dir():
            out += sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in PHOTO_IN | VIDEO_IN and not f.name.startswith("."))
        elif p.is_file() and p.suffix.lower() in PHOTO_IN | VIDEO_IN:
            out.append(p)
    seen, unique = set(), []
    for f in out:
        if f.resolve() not in seen:
            seen.add(f.resolve())
            unique.append(f)
    return unique


def describe(selected: list[str]) -> dict[str, Any]:
    files = collect(selected)
    photos = [f for f in files if f.suffix.lower() in PHOTO_IN]
    videos = [f for f in files if f.suffix.lower() in VIDEO_IN]
    return {"files": [{"path": str(f), "name": f.name, "kind": "video" if f in videos else "photo", "size": f.stat().st_size}
                      for f in files[:2000]],
            "photos": len(photos), "videos": len(videos), "total": len(files)}


def _tool_env() -> dict[str, str]:
    """A plain environment for Apple's command-line converters. Inside the PhoneHarbor app the process carries the
    app's own launch variables (bundle id, XPC service); avconvert then failed with "The operation could not be
    completed" on every video, while the same command worked from Terminal."""
    keep = ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "SHELL")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    return env


def _mac_convert(src: Path, out: Path, target_ext: str, photo_format: str, quality: int, video_preset: str,
                 progress=None) -> tuple[bool, str]:
    from . import spawn  # macOS only

    if target_ext == ".mp4":
        # Apple's converter, run as its own launchd job (inside the app it fails on iPhone HDR videos)
        cmd, how = ["/usr/bin/avconvert", "--preset", VIDEO_PRESETS[video_preset], "--source", str(src), "--output", str(out)], "job"
    else:
        cmd = ["/usr/bin/sips", "-s", "format", photo_format] + (["-s", "formatOptions", str(int(quality))] if photo_format == "jpeg" else [])
        cmd, how = cmd + [str(src), "--out", str(out)], "child"
    out.unlink(missing_ok=True)
    tick = (lambda: progress(0.0)) if progress else None  # lets Stop end a long video conversion
    proc = spawn.run_as_job(cmd, src.parent, tick=tick) if how == "job" else spawn.run(cmd, _tool_env())
    if proc.returncode == 0 and out.exists() and out.stat().st_size > 0:
        return True, ""
    text = (proc.stderr or proc.stdout or "").strip()
    log.warning("could not convert %s with %s: rc=%s err=%r", src.name, Path(cmd[0]).name, proc.returncode, text[-600:])
    return False, text.splitlines()[-1][:160] if text else "could not convert"


def _convert_one(f: Path, target_ext: str, photo_format: str, quality: int, video_preset: str, folder: Path,
                 progress=None) -> tuple[bool, str]:
    """Convert one file through a private working copy, then put the result in `folder`."""
    import uuid

    work = paths.WORK / "convert" / uuid.uuid4().hex
    work.mkdir(parents=True, exist_ok=True)
    try:
        try:
            src = work / f"source{f.suffix.lower()}"
            system.clone_or_copy(f, src)
        except PermissionError:
            if system.IS_MAC:
                return False, "macOS did not let PhoneHarbor open this file. Choose it with “Choose photos or videos…”, or allow PhoneHarbor in System Settings › Privacy & Security › Files and Folders."
            return False, "Windows did not let PhoneHarbor open this file. Close any program that has it open and try again."
        out = work / f"result{target_ext}"
        if system.IS_MAC:
            ok, reason = _mac_convert(src, out, target_ext, photo_format, quality, video_preset, progress)
        elif target_ext == ".mp4":
            ok, reason = system.video_to_mp4(src, out, video_preset, progress)
        else:
            ok, reason = system.convert_image(src, out, photo_format, quality)
        if not ok:
            log.warning("could not convert %s: %s", f.name, reason)
            return False, reason
        try:
            folder.mkdir(parents=True, exist_ok=True)
            final = _unique(folder / f"{f.stem}{target_ext}")
            shutil.move(str(out), final)
        except PermissionError:
            return False, f"{'macOS' if system.IS_MAC else 'Windows'} did not let PhoneHarbor save into {folder.name}. Untick “Next to the originals” or choose another folder."
        try:
            shutil.copystat(f, final)  # keep the original date
        except OSError:
            pass
        return True, ""
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _unique(p: Path) -> Path:
    if not p.exists():
        return p
    for i in range(2, 10_000):
        c = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not c.exists():
            return c
    raise UserFacingError(f"Too many files named {p.name}.")


def convert(job: Job, selected: list[str], next_to_originals: bool, dest: str | None, photo_format: str = "jpeg",
            quality: int = 90, video_preset: str = "1080p") -> dict[str, Any]:
    files = collect(selected)
    if not files:
        raise UserFacingError("Choose photos, videos or a folder that contains them.")
    if photo_format not in ("jpeg", "png") or video_preset not in VIDEO_PRESETS:
        raise UserFacingError("Unknown conversion setting.")
    if next_to_originals:
        out_root = None
    elif dest:
        out_root = Path(dest).expanduser()
    else:
        out_root = paths.DEFAULT_CONVERT_EXPORT / datetime.now().strftime("%Y-%m-%d")
    converted, skipped, failed = 0, 0, []
    for n, f in enumerate(files, 1):
        job.update(progress=100 * (n - 1) / len(files), detail=f"Converting {f.name} ({n} of {len(files)})")
        folder = f.parent if next_to_originals else out_root
        ext = f.suffix.lower()
        if ext in PHOTO_IN and ext in ((".jpg", ".jpeg") if photo_format == "jpeg" else (".png",)):
            skipped += 1  # already in that format
            continue
        target_ext = (".jpg" if photo_format == "jpeg" else ".png") if ext in PHOTO_IN else ".mp4"
        def step(frac: float, n=n) -> None:  # long videos: move the bar within this file
            job.update(progress=100 * (n - 1 + frac) / len(files))

        ok, reason = _convert_one(f, target_ext, photo_format, quality, video_preset, folder, step)
        if ok:
            converted += 1
        else:
            failed.append({"name": f.name, "reason": reason})
    return {"converted": converted, "skipped": skipped, "failed": failed,
            "folder": str(files[0].parent if next_to_originals else out_root)}
