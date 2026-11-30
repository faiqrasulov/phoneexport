"""Run one of Apple's command-line tools as its own process ("disclaimed"), the way Terminal starts programs.

Why: when PhoneExport is opened from Applications, macOS treats the app as responsible for every tool it
starts. In that state Apple's video decoder service refused to work for avconvert ("The operation could not
be completed") on iPhone HEVC videos, although the identical command worked from Terminal. Disclaiming
responsibility makes the tool stand on its own, exactly like a Terminal launch.
"""
from __future__ import annotations

import ctypes
import os
import selectors
import subprocess
from typing import Optional

_libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
_HAS_DISCLAIM = hasattr(_libc, "responsibility_spawnattrs_setdisclaim")


def run(cmd: list[str], env: dict[str, str], timeout: Optional[float] = None) -> subprocess.CompletedProcess:
    if not _HAS_DISCLAIM:
        return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    attr, actions = ctypes.c_void_p(), ctypes.c_void_p()
    _libc.posix_spawnattr_init(ctypes.byref(attr))
    _libc.posix_spawn_file_actions_init(ctypes.byref(actions))
    out_r, out_w = os.pipe()
    err_r, err_w = os.pipe()
    null = os.open(os.devnull, os.O_RDONLY)
    try:
        _libc.responsibility_spawnattrs_setdisclaim(ctypes.byref(attr), ctypes.c_int(1))
        for fd, target in ((null, 0), (out_w, 1), (err_w, 2)):
            _libc.posix_spawn_file_actions_adddup2(ctypes.byref(actions), fd, target)
        argv = (ctypes.c_char_p * (len(cmd) + 1))(*[c.encode() for c in cmd], None)
        envp = (ctypes.c_char_p * (len(env) + 1))(*[f"{k}={v}".encode() for k, v in env.items()], None)
        pid = ctypes.c_int()
        rc = _libc.posix_spawn(ctypes.byref(pid), cmd[0].encode(), ctypes.byref(actions), ctypes.byref(attr), argv, envp)
    finally:
        for fd in (out_w, err_w, null):
            os.close(fd)
        _libc.posix_spawn_file_actions_destroy(ctypes.byref(actions))
        _libc.posix_spawnattr_destroy(ctypes.byref(attr))
    if rc != 0:
        os.close(out_r)
        os.close(err_r)
        raise OSError(rc, f"could not start {cmd[0]}: {os.strerror(rc)}")
    chunks = {out_r: [], err_r: []}
    sel = selectors.DefaultSelector()
    for fd in chunks:
        sel.register(fd, selectors.EVENT_READ)
    while sel.get_map():
        for key, _ in sel.select():
            data = os.read(key.fd, 65536)
            if data:
                chunks[key.fd].append(data)
            else:
                sel.unregister(key.fd)
                os.close(key.fd)
    _, status = os.waitpid(pid.value, 0)
    return subprocess.CompletedProcess(cmd, os.waitstatus_to_exitcode(status),
                                       b"".join(chunks[out_r]).decode(errors="replace"), b"".join(chunks[err_r]).decode(errors="replace"))


def run_as_job(cmd: list[str], work, timeout: float = 4 * 3600, tick=None) -> subprocess.CompletedProcess:
    """Run a tool as its own one-off launchd job in the user's session, then remove the job.

    Why: inside PhoneExport opened from Applications, Apple's video decoder service refused to work for
    avconvert on iPhone HDR/HEVC videos, even with responsibility disclaimed; started as a separate
    launchd job (outside the app's process group) the same command converts them. The job runs without
    the app's file permissions, so callers hand it files inside PhoneExport's own work folder.
    """
    import plistlib
    import re
    import time
    import uuid
    from pathlib import Path

    work = Path(work)
    uid = os.getuid()
    label = f"local.phoneharbor.tool.{uuid.uuid4().hex[:12]}"
    out, err, plist = work / "tool.out", work / "tool.err", work / "tool.plist"
    with open(plist, "wb") as fh:
        plistlib.dump({"Label": label, "ProgramArguments": cmd, "RunAtLoad": True, "KeepAlive": False,
                       "ProcessType": "Interactive", "WorkingDirectory": str(work),
                       "StandardOutPath": str(out), "StandardErrorPath": str(err)}, fh)
    target = f"gui/{uid}/{label}"
    started = subprocess.run(["/bin/launchctl", "bootstrap", f"gui/{uid}", str(plist)], capture_output=True, text=True)
    if started.returncode != 0:
        raise OSError(started.returncode, f"could not start {Path(cmd[0]).name}: {started.stderr.strip()}")
    code = None
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.5)
            if tick is not None:
                tick()  # raises when the user pressed Stop; `finally` below then ends the job
            p = subprocess.run(["/bin/launchctl", "print", target], capture_output=True, text=True)
            if p.returncode != 0:
                break  # the job is gone
            state = re.search(r"^\tstate = (.+)$", p.stdout, re.M)
            exit_code = re.search(r"^\tlast exit code = (-?\d+)", p.stdout, re.M)
            if exit_code and not (state and state.group(1).strip() == "running"):
                code = int(exit_code.group(1))
                break
    finally:
        subprocess.run(["/bin/launchctl", "bootout", target], capture_output=True)
    read = lambda p: p.read_text(errors="replace") if p.exists() else ""  # noqa: E731
    return subprocess.CompletedProcess(cmd, code if code is not None else -1, read(out), read(err) or ("" if code is not None else "timed out"))
