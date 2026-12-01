"""Phone page in an emulated iPhone/Android browser against the real backend phone server (Colab faked)."""
import sys, threading, time, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "backend"))
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright
from fake_colab import make_app
from test_backend import make_brain
from phone import PhoneLink

app = make_app(); srv = make_server("127.0.0.1", 0, app, threaded=True); threading.Thread(target=srv.serve_forever, daemon=True).start()
brain, br, _ = make_brain(f"http://127.0.0.1:{srv.server_port}")
brain.cfg.data["phone"] = {"port": 0, "bind": "127.0.0.1", "host": "127.0.0.1"}
link = PhoneLink(brain.cfg, brain); link.start()
fails = []
def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond: fails.append(name)

with sync_playwright() as p:
    b = p.chromium.launch()
    for device in ("iPhone 13", "Pixel 7"):
        ctx = b.new_context(**p.devices[device]); pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(link.url); pg.wait_for_timeout(400)
        check(f"[{device}] token removed from the address bar", "#k=" not in pg.url)
        pg.fill("#t", f"hello from {device}"); pg.click("#send")
        pg.wait_for_function(f"[...document.querySelectorAll('.m.user')].some(e => e.textContent === 'hello from {device}')", timeout=8000)
        pg.wait_for_timeout(1500)
        check(f"[{device}] my message shown", pg.locator(".m.user").last.inner_text() == f"hello from {device}")
        check(f"[{device}] her reply shown as text (tags stripped)", pg.locator(".m.assistant").last.inner_text() == "Hello there, my Love...")
        check(f"[{device}] input cleared after sending", pg.input_value("#t") == "")
        if device == "Pixel 7" and len(sys.argv) > 1: pg.screenshot(path=sys.argv[1])
        check(f"[{device}] her voice went to the desktop, not the phone", br.of("speak") and not pg.evaluate("document.querySelector('audio')"))
        pg.reload(); pg.wait_for_timeout(600)
        check(f"[{device}] remembers the token after reload", pg.locator("#f").is_visible())
        brain._lock.acquire(); pg.fill("#t", "are you there"); pg.press("#t", "Enter")
        try: pg.wait_for_function("document.getElementById('status').textContent.includes('still speaking')", timeout=4000); told = True
        except Exception: told = False
        brain._lock.release()
        check(f"[{device}] busy -> tells me, keeps my text", told and pg.input_value("#t") == "are you there")
        check(f"[{device}] text box font >= 16px (no iOS zoom)", pg.evaluate("parseFloat(getComputedStyle(document.getElementById('t')).fontSize)") >= 16)
        check(f"[{device}] no horizontal scroll", pg.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        # ---- the butterfly visualizer: she sits on the lily; reacts to dictated words (not to single typed letters);
        #      the ring is violet while you speak, blue while she speaks (and when quiet)
        V = lambda js: pg.evaluate(js)
        ring = lambda: [int(v) for v in V("__viz.rgb").split(",")]
        blue = lambda c: c[0] < 120 and c[1] > 200 and c[2] > 240
        violet = lambda c: c[0] > 150 and c[1] < 170 and c[2] > 240
        perch = lambda: V("[__viz.body[0] - __viz.heart[0], __viz.body[1] - __viz.heart[1]]")
        dictate = """(w) => { const t = document.getElementById('t'); t.focus(); t.value += ' ' + w;
                     t.dispatchEvent(new InputEvent('input', {inputType: 'insertText', data: w, bubbles: true})); }"""
        pg.fill("#t", ""); pg.evaluate("document.getElementById('t').blur()"); pg.wait_for_timeout(2500)
        f0 = V("__viz.frames"); pg.wait_for_timeout(400)
        check(f"[{device}] visualizer is drawing", V("__viz.frames") > f0 and pg.locator("#viz").is_visible())
        check(f"[{device}] idle: the ring faint, so the chat stays readable", float(V("getComputedStyle(document.getElementById('viz')).opacity")) < 0.45)
        pg.wait_for_function("__viz.sprite === true && __viz.flower === true", timeout=8000)
        check(f"[{device}] her butterfly and the violet lily (both cut from your video) loaded, at full brightness",
              float(V("getComputedStyle(document.getElementById('vizf')).opacity")) == 1)
        check(f"[{device}] quiet: the ring is blue", blue(ring()))
        p0 = perch()
        check(f"[{device}] she sits on the lily's heart", abs(p0[0]) < 3 and -60 < p0[1] < 0)
        pg.focus("#t"); pg.keyboard.type("hi", delay=120); pg.wait_for_timeout(100)
        check(f"[{device}] typing letters: only small ripples", V("__viz.energy") < 0.2 and not V("document.body.classList.contains('live')"))
        for w in ["did you", "miss me", "today"]: pg.evaluate(dictate, w); pg.wait_for_timeout(200)
        check(f"[{device}] dictated words: the ring and butterfly come alive, chat fades back",
              V("__viz.energy") > 0.3 and V("document.body.classList.contains('live')") and float(V("getComputedStyle(document.getElementById('log')).opacity")) < 0.9)
        check(f"[{device}] while you speak: the ring glows violet", violet(ring()))
        p1 = perch()
        check(f"[{device}] ...and she stays sitting on the flower (wings beat faster, she doesn't fly off)",
              abs(p1[0] - p0[0]) < 3 and abs(p1[1] - p0[1]) < 6 and V("__viz.flower === true"))
        pg.wait_for_timeout(3000)
        check(f"[{device}] quiet again a moment after you stop", not V("document.body.classList.contains('live')"))
        pg.fill("#t", ""); brain.status("Speaking..."); pg.wait_for_timeout(2800)
        check(f"[{device}] while she speaks on the PC: the ring is blue", V("__viz.her") > 0.5 and blue(ring()))
        brain.status("Waiting for you..."); pg.click("#vz"); f1 = V("__viz.frames"); pg.wait_for_timeout(400)
        check(f"[{device}] 🦋 turns it off (hidden, not drawing)", not pg.locator("#viz").is_visible() and not pg.locator("#vizf").is_visible() and V("__viz.frames") == f1)
        pg.reload(); pg.wait_for_timeout(600)
        check(f"[{device}] ...and it stays off after a reload", not pg.locator("#viz").is_visible())
        pg.click("#vz"); pg.wait_for_timeout(300)
        check(f"[{device}] 🦋 again: back on", pg.locator("#viz").is_visible() and V("__viz.on"))
        check(f"[{device}] no JS errors", not errs)
        ctx.close()
    ctx = b.new_context(**p.devices["Pixel 7"]); pg = ctx.new_page()
    pg.goto(f"http://127.0.0.1:{link.port}/#k=wrongtoken0000000000000"); pg.wait_for_timeout(600)
    check("wrong token -> locked screen asking to scan the QR", pg.locator("#locked").is_visible() and not pg.locator("#f").is_visible())
    pg2 = ctx.new_page(); pg2.goto(f"http://127.0.0.1:{link.port}/"); pg2.wait_for_timeout(300)
    check("no token at all -> locked screen", pg2.locator("#locked").is_visible())
    b.close()
link.stop(); sys.exit(1 if fails else 0)
