"""Start PhoneHarbor: a local server plus a native Mac window.

    python -m phoneharbor            # app window
    python -m phoneharbor --demo     # sample iPhone, no phone needed
    python -m phoneharbor --browser  # open in the default browser instead
"""
from __future__ import annotations

import argparse
import logging
import os
import shutil
import socket
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _mac_identity(icon: Path) -> None:
    """Show 'PhoneHarbor' and its icon in the menu bar and Dock instead of 'Python'."""
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle

        info = NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = "PhoneHarbor"
        app = NSApplication.sharedApplication()
        if icon.exists():
            app.setApplicationIconImage_(NSImage.alloc().initWithContentsOfFile_(str(icon)))
    except Exception:  # noqa: BLE001 - cosmetic only
        pass


def _windows_identity() -> None:
    """Group the window under PhoneHarbor's own taskbar button and icon instead of Python's."""
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PhoneHarbor")
    except Exception:  # noqa: BLE001 - cosmetic only
        pass


def main() -> None:
    ap = argparse.ArgumentParser(prog="phoneharbor")
    ap.add_argument("--demo", action="store_true", help="use a sample iPhone and sample data")
    ap.add_argument("--browser", action="store_true", help="open in the default browser instead of an app window")
    ap.add_argument("--serve-only", action="store_true", help="run the server without opening anything")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--token", help="fixed access token (testing only)")
    args = ap.parse_args()

    demo = args.demo or os.environ.get("PHONEHARBOR_DEMO") == "1"
    if demo and "PHONEHARBOR_HOME" not in os.environ:
        # Keep sample data away from real backups.
        from .system import app_support

        os.environ["PHONEHARBOR_HOME"] = str(app_support(Path.home()).with_name("PhoneHarbor Demo"))

    from . import paths

    paths.ensure_dirs()
    shutil.rmtree(paths.WORK, ignore_errors=True)  # leftovers from a previous run
    paths.WORK.mkdir(parents=True, exist_ok=True)
    paths.WORK.chmod(0o700)

    handlers: list[logging.Handler] = [RotatingFileHandler(paths.LOG_FILE, maxBytes=2_000_000, backupCount=2)]
    if sys.stderr and sys.stderr.isatty():
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    for noisy in ("pymobiledevice3", "asyncio", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    import uvicorn

    from .server import create_app

    port = args.port or _free_port()
    app = create_app(demo=demo, token=args.token)
    url = f"http://127.0.0.1:{port}/?t={app.state.token}"  # the page is only served with its token
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    logging.getLogger("phoneharbor").info("starting on http://127.0.0.1:%s/ (demo=%s)", port, demo)  # no token in the log

    if args.serve_only:
        print(url, flush=True)
        server.run()
        return

    thread = threading.Thread(target=server.run, name="phoneharbor-server", daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)

    if args.browser:
        import webbrowser

        webbrowser.open(url)
        try:
            thread.join()
        except KeyboardInterrupt:
            pass
        return

    import webview

    if sys.platform == "darwin":
        _mac_identity(Path(__file__).parent / "static" / "icon.png")
    else:
        _windows_identity()
    window = webview.create_window("PhoneHarbor" + (" (demo)" if demo else ""), url, width=1220, height=800, min_size=(940, 620))
    window.events.loaded += lambda: _accept_dropped_files(window)
    webview.start()
    server.should_exit = True
    thread.join(timeout=5)


def _accept_dropped_files(window) -> None:
    """Files dragged onto the window: the web page only sees their names, so pywebview hands over the real paths."""
    import json

    from webview.dom import DOMEventHandler

    def on_drop(event) -> None:
        files = (event.get("dataTransfer") or {}).get("files") or []
        found = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if found:
            window.evaluate_js(f"window.phDropped && window.phDropped({json.dumps(found)})")

    try:
        doc = window.dom.document
        doc.events.dragover += DOMEventHandler(lambda e: None, True, True, debounce=300)
        doc.events.drop += DOMEventHandler(on_drop, True, True)
    except Exception as exc:  # noqa: BLE001 - dropping is a convenience; the buttons still work
        logging.getLogger("phoneharbor").info("drag and drop unavailable: %s", exc)


if __name__ == "__main__":
    main()
