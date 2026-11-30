"""Real screenshots of PhoneExport in demo mode (sample iPhone, sample backup; no real data).

Run the demo first (launch.json 'phoneharbor-demo', port 8890, token devtoken), then:
  /opt/anaconda3/bin/python3 -I tools/capture.py
Writes build/raw/<name>.png at 2x; tools/images.py makes the site images.
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parents[1] / "build" / "raw"
URL = "http://localhost:8892/?t=devtoken"
ONLY = set(sys.argv[1:])


def shot(page, name):
    if ONLY and name not in ONLY:
        return
    page.mouse.move(1270, 790)  # no hover effects in the picture
    page.wait_for_timeout(700)
    page.screenshot(path=str(OUT / f"{name}.png"))
    print("saved", name)


def go(page, name, wait=1500):
    page.click(f'#nav a[data-page="{name}"]')
    page.wait_for_timeout(wait)


def best_chat(page):
    """Open the conversation that shows the most photos."""
    rows = page.locator(".chat[data-chat]")
    n = rows.count()
    best, most = 0, -1
    for i in range(n):
        rows.nth(i).click()
        page.wait_for_timeout(900)
        k = page.locator("img.att-img").count()
        if k > most:
            best, most = i, k
    if n:
        rows.nth(best).click()
        page.wait_for_timeout(1500)
    return n, most


with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(viewport={"width": 1280, "height": 800}, device_scale_factor=2)
    page.goto(URL)
    page.wait_for_timeout(1500)
    if page.locator("button:has-text('Trust this Mac')").count():
        page.click("button:has-text('Trust this Mac')")
    page.wait_for_selector("text=Back up now", timeout=15000)
    if "Last backup: today" not in page.inner_text("main"):  # a fresh stand-in home has no backup yet: make the sample one
        page.click("button:has-text('Back up now')")
        page.wait_for_timeout(1500)
        if page.locator("button:has-text('Back up anyway')").count():
            page.click("button:has-text('Back up anyway')")
        page.wait_for_selector("text=Last backup: today", timeout=60000)
        page.wait_for_timeout(1000)
    for btn in page.locator("button:has-text('Close')").all():
        if btn.is_visible():
            btn.click()
    page.wait_for_timeout(1500)
    shot(page, "overview")
    for name in ("messages", "whatsapp"):
        go(page, name, 2500)
        print(name, "chats/photos:", best_chat(page))
        shot(page, name)
    for name in ("photos", "backups", "data", "transfer", "apps"):
        go(page, name, 2500)
        shot(page, name)
    b.close()
