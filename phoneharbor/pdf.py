"""Turn an exported HTML page into a paginated A4 PDF with macOS's own WebKit (the engine Safari uses).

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


def html_to_pdf(html_path: Path, pdf_path: Path, timeout: float = 180.0) -> int:
    """Render in a separate process; returns the number of pages."""
    pdf_path.unlink(missing_ok=True)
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
