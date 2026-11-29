"""Checks for the review findings (run with the site on :8767):  /opt/anaconda3/bin/python3 -I tools/check_fixes.py"""
from playwright.sync_api import sync_playwright

URL = "http://localhost:8767/"
WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
ok = lambda name, cond, extra="": print(("PASS " if cond else "FAIL ") + name, extra)

with sync_playwright() as p:
    b = p.chromium.launch()
    errors = []
    # phone
    ctx = b.new_context(**p.devices["iPhone 13"]); pg = ctx.new_page(); pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(URL); pg.wait_for_timeout(600)
    ok("phone: 'Link copied' hidden until tapped", pg.evaluate("getComputedStyle(document.querySelector('.copied')).display") == "none")
    top = pg.evaluate("document.getElementById('send-link').getBoundingClientRect().bottom")
    ok("phone: send-link button on the first screen", top < 844, f"(bottom {top:.0f} of 844)")
    ok("phone: header button says Get the link", pg.inner_text(".nav-dl-label") == "Get the link")
    hs = []
    for key in ("backup", "whatsapp", "photos", "move", "space", "contacts"):
        pg.click(f"#t-{key}"); pg.wait_for_timeout(150); hs.append(pg.evaluate("Math.round(document.querySelector('.tasks').getBoundingClientRect().height)"))
    ok("phone: task area keeps one height", len(set(hs)) == 1, hs)
    ok("phone: no sideways scroll", pg.evaluate("document.documentElement.scrollWidth - innerWidth") == 0)
    ctx.close()
    # Mac desktop
    pg = b.new_page(viewport={"width": 1440, "height": 900}); pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(URL); pg.wait_for_timeout(500)
    pg.evaluate("scrollTo(0, 3000)"); pg.click(".nav-dl"); pg.wait_for_timeout(900)
    t = pg.evaluate("document.querySelector('.dl-buttons').getBoundingClientRect().top")
    ok("mac: header Download shows the buttons below the header", t > 61 and t < 900, f"(top {t:.0f})")
    ok("mac: Intel note shown", pg.is_visible(".mac-note"))
    sel = lambda: pg.evaluate("document.querySelector('.chips [aria-selected=true]').id")
    pg.evaluate("scrollTo(0, 420)"); pg.wait_for_timeout(300)
    pg.focus("#t-backup"); first = sel(); pg.wait_for_timeout(6200)
    ok("mac: no auto-advance while a chip has focus", sel() == first, first)
    pg.mouse.move(700, 120); pg.evaluate("document.activeElement.blur()"); pg.wait_for_timeout(6000)
    ok("mac: auto-advance resumes when left alone", sel() != first, sel())
    pg.click(".feat .closeup img"); pg.wait_for_timeout(300)
    ok("mac: screenshot opens full size", pg.evaluate("document.querySelector('dialog.zoom').open"))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    ok("mac: Esc closes it", not pg.evaluate("document.querySelector('dialog.zoom').open"))
    pg.emulate_media(media="print")
    ok("print: nothing left invisible", pg.evaluate("[...document.querySelectorAll('.reveal')].filter(e=>getComputedStyle(e).opacity==='0').length") == 0)
    pg.close()
    pg = b.new_page(viewport={"width": 1280, "height": 800}); pg.goto(URL + "#whatsapp"); pg.wait_for_timeout(500)
    ok("deep link #whatsapp opens that task", pg.evaluate("document.querySelector('.chips [aria-selected=true]').id") == "t-whatsapp")
    pg.close()
    # Windows
    ctx = b.new_context(viewport={"width": 1280, "height": 800}, user_agent=WIN_UA); pg = ctx.new_page()
    pg.add_init_script("Object.defineProperty(navigator,'platform',{get:()=> 'Win32'})"); pg.goto(URL); pg.wait_for_timeout(500)
    ok("windows: Windows button first in tab order", pg.evaluate("document.querySelector('.dl-buttons a').classList.contains('dl-win')"))
    ok("windows: no Mac window buttons", pg.evaluate("getComputedStyle(document.querySelector('.win-bar i')).display") == "none")
    ctx.close()
    # no JavaScript
    ctx = b.new_context(java_script_enabled=False, viewport={"width": 1280, "height": 800}); pg = ctx.new_page(); pg.goto(URL)
    ok("no-JS: all six task panels readable", pg.evaluate("[...document.querySelectorAll('.panel')].filter(e=>getComputedStyle(e).display!=='none').length") == 6)
    ok("no-JS: Windows install steps readable", pg.is_visible("#steps-win"))
    ok("no-JS: dead chips hidden", not pg.is_visible(".chips"))
    ctx.close()
    ok("no page errors", not errors, errors)
    b.close()
