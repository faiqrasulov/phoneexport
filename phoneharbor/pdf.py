"""Turn an exported HTML page into a paginated A4 PDF with macOS's own WebKit (the engine Safari uses),
or on Windows with Microsoft Edge (see edge_pdf).

How: WebKit draws the whole page as one tall PDF page; the page itself reports where each message,
row or note ends, so page breaks never cut through a bubble; Quartz then slices the tall page into A4
pages. Runs as its own short-lived process (it needs an AppKit run loop):
    python -m phoneharbor.pdf <in.html> <out.pdf>
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

PAGE_W, PAGE_H, MARGIN = 595.0, 842.0, 28.0  # A4 in points
VIEW_W = 820  # CSS pixels the page is laid out at
MAX_PAGES = 2000
BREAK_SELECTORS = ".row, .day, .who, tr, .note, header, .tile, h1, h2, h3, p, li, .card, .b, img, video, audio"


def render(html_path: Path, pdf_path: Path, timeout: float = 150.0) -> int:
    import objc
    import Quartz
    from AppKit import NSApplication, NSApplicationActivationPolicyProhibited, NSBackingStoreBuffered, NSWindow
    from Foundation import NSURL, NSDate, NSMakeRect, NSObject, NSRunLoop
    from WebKit import WKPDFConfiguration, WKWebView, WKWebViewConfiguration

    class Nav(NSObject):
        def init(self):
            self = objc.super(Nav, self).init()
            self.done, self.failed = False, None
            return self

        def webView_didFinishNavigation_(self, _wv, _nav):
            self.done = True

        def webView_didFailNavigation_withError_(self, _wv, _nav, err):
            self.failed = str(err)

        def webView_didFailProvisionalNavigation_withError_(self, _wv, _nav, err):
            self.failed = str(err)

    deadline = time.time() + timeout

    def spin(seconds: float = 0.05) -> None:
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))
        if time.time() > deadline:
            raise TimeoutError("the page took too long to render")

    def js(source: str):
        box: dict = {}

        def done(result, error):
            box["r"], box["e"], box["ok"] = result, error, True

        view.evaluateJavaScript_completionHandler_(source, done)
        while "ok" not in box:
            spin()
        if box["e"] is not None:
            raise RuntimeError(f"page script failed: {box['e']}")
        return box["r"]

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyProhibited)  # no Dock icon, nothing shown
    view = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, VIEW_W, 1200), WKWebViewConfiguration.alloc().init())
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(-30000, -30000, VIEW_W, 1200), 0, NSBackingStoreBuffered, False)
    window.setContentView_(view)
    nav = Nav.alloc().init()
    view.setNavigationDelegate_(nav)
    url = NSURL.fileURLWithPath_(str(html_path.resolve()))
    # read access to the export folder (attachments sit next to the page or one level up)
    view.loadFileURL_allowingReadAccessToURL_(url, url.URLByDeletingLastPathComponent().URLByDeletingLastPathComponent())
    while not nav.done:
        if nav.failed:
            raise RuntimeError(nav.failed)
        spin()

    js("document.querySelectorAll('img').forEach(i => { i.loading = 'eager'; });"
       "document.querySelectorAll('video,audio').forEach(m => m.removeAttribute('controls'));"
       "document.querySelectorAll('header').forEach(h => h.style.position = 'static'); true")
    while not js("Array.from(document.images).every(i => i.complete)"):
        spin(0.1)

    height = int(js("Math.ceil(document.documentElement.scrollHeight)"))
    bottoms = js(f"Array.from(document.querySelectorAll({BREAK_SELECTORS!r})).map(e => Math.round(e.getBoundingClientRect().bottom + scrollY))")
    if bottoms:
        height = min(height, int(max(bottoms)) + 24)  # stop where the content stops (no near-empty last page)
    view.setFrame_(NSMakeRect(0, 0, VIEW_W, height))
    window.setContentSize_((VIEW_W, height))
    spin(0.2)

    cfg = WKPDFConfiguration.alloc().init()
    cfg.setRect_(NSMakeRect(0, 0, VIEW_W, height))
    box: dict = {}

    def got(data, error):
        box["d"], box["e"], box["ok"] = data, error, True

    view.createPDFWithConfiguration_completionHandler_(cfg, got)
    while "ok" not in box:
        spin()
    if box["d"] is None:
        raise RuntimeError(f"WebKit could not make a PDF: {box['e']}")

    # ---- slice the tall page into A4 pages, breaking only between blocks
    provider = Quartz.CGDataProviderCreateWithCFData(box["d"])
    src = Quartz.CGPDFDocumentCreateWithProvider(provider)
    page = Quartz.CGPDFDocumentGetPage(src, 1)
    media = Quartz.CGPDFPageGetBoxRect(page, Quartz.kCGPDFMediaBox)
    src_h = media.size.height
    scale = (PAGE_W - 2 * MARGIN) / media.size.width
    slice_h = (PAGE_H - 2 * MARGIN) / scale  # source points per output page
    safe = sorted({b for b in bottoms if 0 < b <= height} | {height})
    breaks, y0 = [], 0.0
    while y0 < src_h - 1:
        limit = y0 + slice_h
        candidates = [b for b in safe if y0 + slice_h * 0.35 < b <= limit]
        y1 = max(candidates) if candidates else min(limit, src_h)  # a block taller than a page is cut once
        breaks.append((y0, y1))
        y0 = y1
        if len(breaks) > MAX_PAGES:
            raise RuntimeError(f"more than {MAX_PAGES} pages; export this chat as HTML instead")

    tmp = pdf_path.with_suffix(".partial.pdf")
    out = Quartz.CGPDFContextCreateWithURL(NSURL.fileURLWithPath_(str(tmp.resolve())), Quartz.CGRectMake(0, 0, PAGE_W, PAGE_H), None)
    for a, b in breaks:
        Quartz.CGContextBeginPage(out, Quartz.CGRectMake(0, 0, PAGE_W, PAGE_H))
        Quartz.CGContextSaveGState(out)
        Quartz.CGContextClipToRect(out, Quartz.CGRectMake(MARGIN, PAGE_H - MARGIN - (b - a) * scale, media.size.width * scale, (b - a) * scale))
        Quartz.CGContextTranslateCTM(out, MARGIN, PAGE_H - MARGIN - scale * (src_h - a))
        Quartz.CGContextScaleCTM(out, scale, scale)
        Quartz.CGContextDrawPDFPage(out, page)
        Quartz.CGContextRestoreGState(out)
        Quartz.CGContextEndPage(out)
    Quartz.CGPDFContextClose(out)
    del out
    os.replace(tmp, pdf_path)
    return len(breaks)


PRINT_CSS = ("<style>@page{size:A4;margin:10mm}"
             "header{position:static!important}"
             f"{BREAK_SELECTORS}{{break-inside:avoid}}"
             "audio,video{display:none}</style>")


def _edge() -> Path:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = Path(base) / "Microsoft/Edge/Application/msedge.exe"
            if p.exists():
                return p
    raise RuntimeError("Microsoft Edge is needed to make PDFs on Windows, and it was not found.")


def _kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, creationflags=0x08000000)


def edge_pdf(html_path: Path, pdf_path: Path, timeout: float = 180.0) -> int:
    """Windows: print the page to an A4 PDF with Microsoft Edge (built into Windows), never cutting a message
    in two. Edge runs hidden with its own empty profile, so it never touches the user's browser."""
    import re
    import shutil
    import uuid

    from . import paths

    edge = _edge()  # before writing anything, so nothing is left behind when Edge is missing
    page = html_path.read_text(encoding="utf-8").replace('loading="lazy"', "").replace("<head>", "<head>" + PRINT_CSS, 1)
    if PRINT_CSS not in page:
        page = PRINT_CSS + page
    # next to the original, so its photos (attachments/…) load the same way
    copy = html_path.with_name(f".print-{uuid.uuid4().hex[:8]}.html")
    profile = paths.WORK / f"edge-{uuid.uuid4().hex[:8]}"
    tmp = pdf_path.with_suffix(".partial.pdf")
    tmp.unlink(missing_ok=True)
    cmd = [str(edge), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", "--allow-file-access-from-files", "--no-pdf-header-footer",
           "--virtual-time-budget=10000", f"--user-data-dir={profile}", f"--print-to-pdf={tmp}", copy.resolve().as_uri()]
    proc = None
    try:
        copy.write_text(page, encoding="utf-8")
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
        deadline, last, steady = time.time() + timeout, -1, 0
        while time.time() < deadline:
            time.sleep(0.5)
            size = tmp.stat().st_size if tmp.exists() else -1
            ended = proc.poll() is not None
            if size > 0 and size == last:
                steady += 1
                if ended or steady >= 4:  # Edge sometimes stays open after writing the PDF
                    break
            else:
                steady = 0
            if ended and size <= 0:  # Edge quit with no PDF, or an empty one: no point waiting
                raise RuntimeError("Microsoft Edge could not make the PDF.")
            last = size
        else:
            raise RuntimeError("Making the PDF took too long.")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        if proc is not None and proc.poll() is None:
            _kill_tree(proc.pid)
        copy.unlink(missing_ok=True)
        shutil.rmtree(profile, ignore_errors=True)
    data = tmp.read_bytes()
    if not data.startswith(b"%PDF"):
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Microsoft Edge could not make the PDF.")
    os.replace(tmp, pdf_path)
    return len(re.findall(rb"/Type\s*/Page(?!s)", data))


def html_to_pdf(html_path: Path, pdf_path: Path, timeout: float = 180.0) -> int:
    """Render in a separate process; returns the number of pages."""
    pdf_path.unlink(missing_ok=True)
    if sys.platform != "darwin":
        return edge_pdf(html_path, pdf_path, timeout)
    try:
        if getattr(sys, "frozen", False):  # inside the packaged app: the app itself is the worker
            cmd, cwd = [sys.executable, "--pdf-worker", str(html_path), str(pdf_path)], None
        else:
            cmd, cwd = [sys.executable, "-m", "phoneharbor.pdf", str(html_path), str(pdf_path)], str(Path(__file__).resolve().parents[1])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired as exc:
        pdf_path.with_suffix(".partial.pdf").unlink(missing_ok=True)
        raise RuntimeError("Making the PDF took too long.") from exc
    if proc.returncode != 0 or not pdf_path.exists():
        pdf_path.with_suffix(".partial.pdf").unlink(missing_ok=True)
        lines = (proc.stderr or proc.stdout or "PDF renderer failed").strip().splitlines()
        raise RuntimeError(lines[-1][:300] if lines else "PDF renderer failed")
    try:
        return int(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return 0


if __name__ == "__main__":
    print(render(Path(sys.argv[1]), Path(sys.argv[2])))
