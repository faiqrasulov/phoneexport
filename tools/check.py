"""Full-page looks at the site as a Mac, Windows and phone visitor, plus a few behaviour checks.
  /opt/anaconda3/bin/python3 -I tools/check.py   (site served on :8767)
Writes build/check/*.png (page split into screen-high slices)."""
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

URL = "http://localhost:8767/"
OUT = Path(__file__).resolve().parents[1] / "build/check"
OUT.mkdir(parents=True, exist_ok=True)
WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"


def slices(path, name, h):
    im = Image.open(path)
    for i, y in enumerate(range(0, im.height, h)):
        im.crop((0, y, im.width, min(y + h, im.height))).save(OUT / f"{name}-{i}.png")
    return im.height


with sync_playwright() as p:
    b = p.chromium.launch()
    errors = []
    # Mac desktop
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(URL); pg.wait_for_timeout(800)
    print("mac class:", pg.evaluate("document.documentElement.className"))
    pg.evaluate("document.querySelectorAll('.reveal').forEach(e=>e.classList.add('in'))"); pg.wait_for_timeout(900)
    pg.screenshot(path=str(OUT / "mac-full.png"), full_page=True)
    print("mac height:", slices(OUT / "mac-full.png", "mac", 1800))
    pg.click("#t-whatsapp"); pg.wait_for_timeout(500)
    print("after chip:", pg.evaluate("[...document.querySelectorAll('.win-shots img.on')].map(i=>i.dataset.for)"),
          pg.evaluate("!document.getElementById('p-whatsapp').hidden"))
    pg.keyboard.press("ArrowRight"); pg.wait_for_timeout(300)
    print("arrow key ->", pg.evaluate("document.activeElement.id"))
    pg.evaluate("document.querySelectorAll('a.dl-mac,a.dl-win').forEach(a=>a.addEventListener('click',e=>e.preventDefault()))")  # no real download
    pg.click("a.dl-win"); pg.wait_for_timeout(1800)
    print("after win download:", pg.evaluate("[!document.querySelector('#install .started').hidden, document.querySelector('.os-tabs [aria-selected=true]').id, Math.round(document.getElementById('install').getBoundingClientRect().top)]"))
    pg.close()
    # Windows desktop
    ctx = b.new_context(viewport={"width": 1280, "height": 800}, user_agent=WIN_UA)
    pg = ctx.new_page(); pg.add_init_script("Object.defineProperty(navigator,'platform',{get:()=> 'Win32'})")
    pg.goto(URL); pg.wait_for_timeout(600)
    print("win class:", pg.evaluate("document.documentElement.className"), "| install tab:", pg.evaluate("document.querySelector('.os-tabs [aria-selected=true]').id"))
    pg.screenshot(path=str(OUT / "win-top.png"))
    ctx.close()
    # Phone
    ctx = b.new_context(**p.devices["iPhone 13"])
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(URL); pg.wait_for_timeout(800)
    print("phone class:", pg.evaluate("document.documentElement.className"), "| elsewhere shown:", pg.evaluate("!document.querySelector('.elsewhere').hidden"))
    print("phone overflow:", pg.evaluate("document.documentElement.scrollWidth - innerWidth"))
    pg.evaluate("document.querySelectorAll('.reveal').forEach(e=>e.classList.add('in'))"); pg.wait_for_timeout(900)
    pg.screenshot(path=str(OUT / "phone-full.png"), full_page=True)
    print("phone height:", slices(OUT / "phone-full.png", "phone", 2400))
    ctx.close()
    print("errors:", errors or "none")
    b.close()
