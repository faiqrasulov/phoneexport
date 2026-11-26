"""Open/choose dialogs. Inside the PhoneHarbor window they are the app's own panels (they always
come to the front); when PhoneHarbor runs in a browser they fall back to an AppleScript dialog on a Mac
and to the standard Windows chooser on Windows."""
from __future__ import annotations

import subprocess
import sys
from typing import Optional

from .errors import UserFacingError

CANCELLED = "-128"  # AppleScript's "User canceled"


def _window():
    try:
        import webview

        return webview.windows[0] if webview.windows else None
    except Exception:  # noqa: BLE001 - pywebview not running (browser/serve-only mode)
        return None


def _osascript(script: str) -> str:
    proc = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        if CANCELLED in proc.stderr:
            return ""
        raise UserFacingError("macOS did not show the file chooser. Open PhoneHarbor from Applications and try again"
                              f" ({proc.stderr.strip()[:120] or 'no answer'}).")
    return proc.stdout


def _tk(fn, **kw):
    """Windows outside the app window (browser mode): the standard Windows file chooser through tkinter."""
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return getattr(filedialog, fn)(parent=root, **kw)
    finally:
        root.destroy()


def choose_files(prompt: str) -> list[str]:
    w = _window()
    if w is not None:
        import webview

        picked = w.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True)
        return [str(p) for p in (picked or [])]
    if sys.platform != "darwin":
        return [str(p) for p in (_tk("askopenfilenames", title=prompt) or [])]
    out = _osascript(f'set fs to choose file with prompt "{prompt}" with multiple selections allowed\n'
                     'set out to ""\nrepeat with f in fs\nset out to out & POSIX path of f & linefeed\nend repeat\nreturn out')
    return [p for p in out.splitlines() if p.strip()]


def choose_folder(prompt: str) -> Optional[str]:
    w = _window()
    if w is not None:
        import webview

        picked = w.create_file_dialog(webview.FileDialog.FOLDER)
        return str(picked[0]) if picked else None
    if sys.platform != "darwin":
        return _tk("askdirectory", title=prompt) or None
    return _osascript(f'POSIX path of (choose folder with prompt "{prompt}")').strip() or None
