"""Headless-Chromium smoke test of renderer/app.js with Avatar, window.shore and WebSocket stubbed."""
import http.server, json, threading, pathlib, sys
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent / "renderer"
STUB_AVATAR = """
export class Avatar { constructor(c,o){ this.zoom=1; window.__av=this; this.calls=[]; this.opts=o; this.vrm=null; }
  resize(){} setZoom(z){ this.zoom=z; } async load(u,p,clips,cb){ this.clips=Object.keys(clips); cb&&cb(1); this.vrm={}; return {}; }
  setEmotion(n){ this.calls.push(['emotion',n]); } playGesture(n){ this.calls.push(['gesture',n]); } setPosture(n){ this.calls.push(['pose',n]); this._posture=n; }
  get posture(){ return this._posture||'stand'; } get facingPc(){ return this._posture==='turned' && !!this._facing; }
  turnToPc(){ if(this.noTurn) return false; this.calls.push(['turn']); this._posture='turned'; this._facing=false; return true; }
  turnBack(){ this.calls.push(['turn_back']); if(this._posture==='turned') this._posture='stand'; }
  setViewport(r){ this.calls.push(['viewport', r]); } expectResize(f,t){ this.calls.push(['expect', t ? t.width+'x'+t.height : null]); }
  holdSize(on){ this.calls.push(['hold', on]); }
  wink(o){ this.calls.push(['wink', Math.round(o.delay*100)/100, o.side||null]); return true; } cancelWink(){ this.calls.push(['cancelWink']); }
  setGazeMode(m){ this.calls.push(['gaze',m]); } setSpeaking(on){ this.calls.push(['speaking',on]); } poke(){ this.poked=(this.poked||0)+1; }
  setCursor(x,y){ this.gaze=[x,y]; } attachAudio(a){ this.audio=!!a; }
  requestHitTest(x,y,cb){ cb(x>100 && x<300); } }
"""
INIT = """
window.__sent=[]; window.__ignore=[]; window.__moves=[]; window.__modes=[]; window.__win={x:1480,y:0,width:440,height:1040};
const SZ={stand:[440,1040], square:[1040,1040], sleep:[1040,480]};
const rectFor=(m)=>m ? {x:__win.x+__win.width-SZ[m][0], y:1040-SZ[m][1], width:SZ[m][0], height:SZ[m][1]} : {...__win};
window.shore = { config: async()=>({ws_port:1}), setIgnoreMouse:v=>window.__ignore.push(v), moveBy(dx,dy){window.__moves.push([dx,dy])}, showMenu(s){window.__menu=s},
  quit(){window.__quit=true}, onCursor(cb){window.__cursor=cb}, onMenu(cb){window.__menuCb=cb}, onBackend(cb){window.__backend=cb},
  windowRect: async(m)=>rectFor(m), setWindowMode: async(m)=>{ const from={...__win}; window.__win=rectFor(m); __modes.push(m); return {from, to:{...__win}}; } };
window.WebSocket = class { constructor(){ window.__ws=this; this.readyState=1; setTimeout(()=>this.onopen&&this.onopen(),10); }
  send(d){ window.__sent.push(JSON.parse(d)); } };
window.AudioContext = class { constructor(){ this.state='running'; this.destination={}; this.sampleRate=16000; }
  createAnalyser(){ return {connect(){}, fftSize:1024}; } resume(){}
  async decodeAudioData(){ return window.__decodeHook ? window.__decodeHook() : {duration:.1}; }
  createBufferSource(){ const s={connect(){}, start(){ if(!window.__noEnd) setTimeout(()=>s.onended&&s.onended(),20); }, stop(){}}; return s; } };
"""
class H(http.server.SimpleHTTPRequestHandler):
    def __init__(s,*a,**k): super().__init__(*a,directory=str(ROOT),**k)
    def log_message(*a): pass
    def do_GET(s):
        if s.path.startswith("/avatar.js"):
            s.send_response(200); s.send_header("Content-Type","text/javascript"); s.end_headers(); s.wfile.write(STUB_AVATAR.encode()); return
        super().do_GET()
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}/index.html"
errors, fails = [], []
def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name); 
    if not cond: fails.append(name)

with sync_playwright() as p:
    b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 520, "height": 780}); pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e))); pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script(INIT)
    # importmap points three at nonexistent files, but the stub Avatar never imports them
    pg.route("**/node_modules/**", lambda r: r.fulfill(status=200, body="", content_type="text/javascript"))
    pg.goto(url); pg.wait_for_timeout(600)
    emit = lambda m: pg.evaluate("m => window.__ws.onmessage({data: JSON.stringify(m)})", m)
    check("hello sent on connect", any(m["type"] == "hello" for m in pg.evaluate("__sent")))
    check("loading overlay hidden after model load", pg.evaluate("document.getElementById('loading').hidden"))
    check("all 19 clips fetched and handed to the avatar", sorted(pg.evaluate("__av.clips")) == sorted(
        ["hug","kiss","lookatfeet","lookathands","relaxtostand","sit_cross","sit_cross_leg","sit_end","sit_relaxed","sit_start","sit_uncross","sleep","sleep1","sleep2","speak","standtorelax","turnaround","turned","wave"]))
    check("avatar reserves room for the input bar", pg.evaluate("__av.opts.bottomPx") > 40)

    emit({"type": "chat", "role": "assistant", "text": "Hello, Darling"}); emit({"type": "chat", "role": "user", "text": "hi"})
    emit({"type": "chat", "role": "assistant", "text": "I see a terminal"})
    check("bubble shows latest assistant text", pg.inner_text("#bubble") == "I see a terminal" and not pg.evaluate("document.getElementById('bubble').hidden"))
    check("history keeps all lines", pg.evaluate("document.getElementById('history').children.length") == 3)
    emit({"type": "status", "text": "Looking at your screen..."}); check("status updates", pg.inner_text("#status") == "Looking at your screen...")
    emit({"type": "seeing", "active": True}); check("seeing badge on", not pg.evaluate("document.getElementById('seeing').hidden"))
    emit({"type": "seeing", "active": False}); check("seeing badge off", pg.evaluate("document.getElementById('seeing').hidden"))
    emit({"type": "emotion", "name": "blushing"}); emit({"type": "gesture", "name": "wave"}); emit({"type": "pose", "name": "sit_relaxed"})
    emit({"type": "gaze", "mode": "cursor"})
    check("avatar commands routed", pg.evaluate("__av.calls") == [["emotion","blushing"],["gesture","wave"],["pose","sit_relaxed"],["gaze","cursor"]])
    emit({"type": "state", "posture": "sleep", "gaze": "camera"})
    check("state sync restores posture and gaze", pg.evaluate("__av.calls.slice(-2)") == [["pose","sleep"],["gaze","camera"]])
    pg.evaluate("__av.calls=[]")
    # lying down: square first, then (once she lies still and has been moved into the bottom strip) only the height shrinks
    frame = lambda js: (pg.evaluate(js + "; __av.onFrame(0.016); null"), pg.wait_for_timeout(60))
    check("window starts tall (also after a reload)", pg.evaluate("__modes") == ["stand"])
    pg.evaluate("__av.t=0; __av.cameraSettled=true; null")
    frame("__av.anim={seq:{chain:'sleep', then:'sleep'}, posture:{name:'stand'}}")
    check("lying down starts: the window becomes a square first, keeping her size", pg.evaluate("__modes.slice(1)") == ["square"]
          and ["hold", True] in pg.evaluate("__av.calls") and ["expect", "1040x1040"] in pg.evaluate("__av.calls"))
    frame("__av.t=8; __av.anim={seq:null, posture:{name:'sleep'}}")
    check("asleep: she is first moved into the bottom strip that will remain", pg.evaluate("__av.calls.at(-1)") == ["viewport", {"x": 0, "y": 560, "w": 1040, "h": 480}]
          and pg.evaluate("__modes.slice(1)") == ["square"])
    frame("__av.t=8.1"); check("...and the window waits for the camera to get there", pg.evaluate("__modes.slice(1)") == ["square"])
    frame("__av.t=8.6"); check("then only the height shrinks", pg.evaluate("__modes.slice(1)") == ["square", "sleep"]
          and pg.evaluate("__win") == {"x": 880, "y": 560, "width": 1040, "height": 480})
    frame("__av.t=20; __av.anim={seq:{chain:'sleep', then:'stand'}, posture:{name:'sleep'}}")
    check("getting up: the square again", pg.evaluate("__modes.slice(1)") == ["square", "sleep", "square"])
    frame("__av.t=26; __av.anim={seq:null, posture:{name:'stand'}}")
    check("standing: moved into the right-hand strip first", pg.evaluate("__av.calls.at(-1)") == ["viewport", {"x": 600, "y": 0, "w": 440, "h": 1040}])
    frame("__av.t=26.6")
    check("then the tall window again, at full size", pg.evaluate("__modes.slice(1)") == ["square", "sleep", "square", "stand"]
          and pg.evaluate("__win") == {"x": 1480, "y": 0, "width": 440, "height": 1040} and pg.evaluate("__av.calls.filter(c=>c[0]==='hold').at(-1)") == ["hold", False])
    pg.evaluate("__av.anim=null; __av.calls=[]; null")

    emit({"type": "state", "watch": True, "colab": True})
    check("no microphone button any more", pg.locator("#btn-mic").count() == 0)
    check("watch button shows on", "on" in pg.get_attribute("#btn-watch", "class"))

    pg.fill("#input", "look at my screen"); pg.press("#input", "Enter")
    pg.click("#btn-look"); pg.click("#btn-watch")
    sent = pg.evaluate("__sent")
    check("typed text sent", {"type": "user_text", "text": "look at my screen"} in sent)
    check("look/mic/watch buttons send messages", {"type":"look_now"} in sent and not any(m["type"] == "set_mic" for m in sent) and {"type":"set_watch","enabled":False} in sent)

    emit({"type": "speak", "audio_b64": "AAAA", "style": "casual"}); pg.wait_for_timeout(200)
    check("speech_done sent after playback", any(m["type"] == "speech_done" for m in pg.evaluate("__sent")))
    check("casual speech plays the talking animation, then stops", [c for c in pg.evaluate("__av.calls") if c[0]=="speaking"] == [["speaking",True],["speaking",False]])
    pg.evaluate("__av.calls=[]; window.__dec=null; window.__decodeHook=()=>new Promise(r=>{window.__dec=()=>r({duration:.1})}); null")
    pg.evaluate("document.getElementById('bubble').hidden = true")
    emit({"type": "speak", "audio_b64": "AAAA", "style": "task", "cues": [{"type": "gesture", "name": "kiss"}, {"type": "emotion", "name": "blushing"},
          {"type": "chat", "role": "assistant", "text": "A kiss for you, my star"}]})
    pg.wait_for_timeout(80)
    check("cues wait while the audio is still being prepared", pg.evaluate("__av.calls") == [])
    check("speech bubble waits for her voice", pg.evaluate("document.getElementById('bubble').hidden"))
    pg.evaluate("window.__decodeHook=null; window.__dec()"); pg.wait_for_timeout(80)
    check("cues fire when her voice starts", pg.evaluate("__av.calls.slice(0,2)") == [["gesture","kiss"],["emotion","blushing"]])
    check("speech bubble appears when her voice starts", pg.inner_text("#bubble") == "A kiss for you, my star" and not pg.evaluate("document.getElementById('bubble').hidden"))
    pg.wait_for_timeout(150)
    pg.evaluate("__av.calls=[]; window.__decodeHook=()=>Promise.reject(new Error('bad wav')); null")
    emit({"type": "speak", "audio_b64": "AAAA", "style": "task", "cues": [{"type": "gesture", "name": "wave"}]}); pg.wait_for_timeout(80)
    check("if the audio fails, the gesture still plays", ["gesture", "wave"] in pg.evaluate("__av.calls")); pg.evaluate("window.__decodeHook=null")
    pg.evaluate("__av.calls=[]"); emit({"type": "speak", "audio_b64": "AAAA", "style": "task"}); pg.wait_for_timeout(200)
    check("task speech: lip-sync only (no talking animation)", ["speaking", True] not in pg.evaluate("__av.calls"))
    check("analyser attached to avatar", pg.evaluate("__av.audio") is True)

    # subtle flirting: a wink, timed near the end of her line (4 s line -> 3.1 s in)
    pg.evaluate("__av.calls=[]; window.__decodeHook=()=>Promise.resolve({duration:4}); null")
    emit({"type": "speak", "audio_b64": "AAAA", "style": "casual", "cues": [{"type": "emotion", "name": "happy"}, {"type": "wink"}]}); pg.wait_for_timeout(80)
    check("wink cue: she winks as the line lands (3.1 s into a 4 s line)", pg.evaluate("__av.calls")[:2] == [["emotion", "happy"], ["wink", 3.1, None]])
    pg.evaluate("window.__noEnd=true; __av.calls=[]; null")
    emit({"type": "speak", "audio_b64": "AAAA", "style": "task", "cues": [{"type": "wink"}]}); pg.wait_for_timeout(60)
    emit({"type": "speak", "audio_b64": "AAAA", "style": "task", "cues": []}); pg.wait_for_timeout(60)
    check("a line cut off by the next one takes its pending wink with it", pg.evaluate("__av.calls") == [["wink", 3.1, None], ["cancelWink"]])
    pg.evaluate("window.__noEnd=false; window.__decodeHook=null; null")
    emit({"type": "speak", "audio_b64": "AAAA", "style": "task", "cues": []}); pg.wait_for_timeout(100)
    pg.evaluate("__av.calls=[]; null")
    emit({"type": "wink"}); check("no voice (TTS off): she still winks, right away", pg.evaluate("__av.calls") == [["wink", 0.25, None]])

    # opening an app: she turns to the PC with her voice, the backend hears 'turned' once she faces it, then turn_back
    turned = lambda: [m for m in pg.evaluate("__sent") if m["type"] == "turned"]
    pg.evaluate("__av.calls=[]; __av._posture='stand'; __sent.length=0; null")
    emit({"type": "speak", "audio_b64": "AAAA", "style": "task", "cues": [{"type": "turn", "token": 7},
          {"type": "chat", "role": "assistant", "text": "Let me open notepad for you, Darling..."}]}); pg.wait_for_timeout(80)
    check("turn cue starts the turnaround with her voice", ["turn"] in pg.evaluate("__av.calls"))
    pg.evaluate("__av.onFrame(0.016)"); check("app not opened while she is still turning", turned() == [])
    pg.evaluate("__av._facing=true; __av.onFrame(0.016); __av.onFrame(0.016)")
    check("'turned' sent once she faces the PC (once)", turned() == [{"type": "turned", "token": 7}])
    emit({"type": "turn_back", "token": 7}); check("turn_back turns her back", ["turn_back"] in pg.evaluate("__av.calls"))
    pg.evaluate("__sent.length=0; __av.noTurn=true"); emit({"type": "turn", "token": 8})
    check("can't turn (e.g. seated): app opens right away", turned() == [{"type": "turned", "token": 8}])
    pg.evaluate("__sent.length=0; __av.noTurn=false; __av._posture='stand'"); emit({"type": "turn", "token": 9})
    emit({"type": "pose", "name": "sit_relaxed"}); pg.evaluate("__av.onFrame(0.016)")
    check("asked to do something else mid-turn: app still opens", turned() == [{"type": "turned", "token": 9}])

    # settings: first-run popup, then cloud brain + voice with Colab as the fallback
    emit({"type": "state", "colab": False, "ready": False})
    check("settings opens when she has no brain yet", not pg.evaluate("document.getElementById('settings').hidden"))
    emit({"type": "settings", "llm": {"provider": "anthropic", "models": {"anthropic": "claude-haiku-5-5", "openai": "gpt-x"}, "base_url": "",
          "keys": {"anthropic": "••••9xyz"}}, "tts": {"provider": "", "voices": {"fishaudio": "v1"}, "models": {}, "keys": {}},
          "colab": {"url": "https://old.ngrok-free.app", "key": ""}})
    V = lambda sel, prop="value": pg.evaluate(f"document.querySelector('{sel}').{prop}")
    check("saved choices are shown (provider, model, Colab link)", V("#llm-provider") == "anthropic" and V("#llm-model") == "claude-haiku-5-5"
          and V("#set-url") == "https://old.ngrok-free.app")
    check("a saved key is never shown, only a hint", V("#llm-key") == "" and "9xyz" in V("#llm-key", "placeholder") and not V("#llm-forget", "hidden"))
    check("voice off: its fields are hidden", V("#tts-fields", "hidden") is True)
    pg.select_option("#llm-provider", "openai")
    check("switching service shows that service's own model and key state", V("#llm-model") == "gpt-x" and V("#llm-forget", "hidden") is True
          and "gpt" in V("#llm-model", "placeholder"))
    check("API base URL only for 'Other (OpenAI-compatible)'", V("#llm-base-row", "hidden") is True)
    pg.select_option("#llm-provider", "custom"); check("...shown for it", V("#llm-base-row", "hidden") is False)
    pg.select_option("#llm-provider", "anthropic"); pg.select_option("#tts-provider", "elevenlabs")
    pg.fill("#tts-key", "el-secret"); pg.fill("#tts-voice", "voice123"); pg.fill("#set-url", "https://x.ngrok-free.app"); pg.fill("#set-key", "k")
    pg.click("#set-save")
    saved = [m for m in pg.evaluate("__sent") if m["type"] == "save_services"]
    check("save sends brain, voice and Colab together (empty key = keep the saved one)", saved and saved[-1] == {"type": "save_services",
          "llm": {"provider": "anthropic", "key": "", "model": "claude-haiku-5-5", "base_url": ""},
          "tts": {"provider": "elevenlabs", "key": "el-secret", "voice": "voice123", "model": ""},
          "colab": {"url": "https://x.ngrok-free.app", "key": "k"}})
    check("keys are cleared from the page after saving", V("#tts-key") == "" and V("#set-key") == "")
    check("panel stays open to show the test results", not pg.evaluate("document.getElementById('settings').hidden")
          and "Testing" in V("#res-llm", "textContent"))
    emit({"type": "service_test", "results": {"llm": {"state": "ok", "text": "Working: Claude · claude-haiku-5-5"},
          "tts": {"state": "bad", "text": "Not used: ElevenLabs rejected the API key (401). Colab will be used instead."},
          "colab": {"state": "ok", "text": "Connected to Colab (GPU 9.9 GB in use)."}}})
    check("each service shows whether it works", V("#res-llm", "className") == "result ok" and V("#res-tts", "className") == "result bad"
          and "Colab will be used instead" in V("#res-tts", "textContent"))
    pg.evaluate("__sent.length=0"); pg.select_option("#llm-provider", "anthropic"); pg.click("#llm-forget")
    check("a saved key can be forgotten", {"type": "forget_key", "slot": "llm.anthropic"} in pg.evaluate("__sent"))
    pg.click("#set-cancel")

    # click-through: over the avatar area -> capture, elsewhere -> ignore; over UI -> capture
    pg.mouse.move(200, 300); pg.wait_for_timeout(50); pg.mouse.move(450, 300); pg.wait_for_timeout(50)
    ign = pg.evaluate("__ignore"); check("click-through toggles (hit -> false, miss -> true)", False in ign and ign[-1] is True)
    pg.mouse.move(200, 300); pg.wait_for_timeout(50); pg.mouse.move(100, 760); pg.wait_for_timeout(50)
    check("over the input bar the window captures the mouse", pg.evaluate("__ignore")[-1] is False)
    pg.mouse.move(200, 300); pg.wait_for_timeout(30); pg.mouse.click(200, 300, button="right"); pg.wait_for_timeout(50)
    check("right-click opens the native menu with state", pg.evaluate("__menu") == {"watch": True})
    pg.evaluate("__cursor({x:260,y:100,w:520,h:780})"); check("cursor position is passed on", pg.evaluate("__av.gaze")[0] == 0)
    pg.mouse.move(450, 300); pg.wait_for_timeout(40); pg.mouse.move(200, 300); pg.wait_for_timeout(60)
    pg.mouse.down(); pg.mouse.move(150, 200, steps=3); pg.mouse.up(); pg.wait_for_timeout(30)
    mv = pg.evaluate("__moves")
    check("dragging moves her horizontally only", bool(mv) and all(m[1] == 0 for m in mv) and any(m[0] != 0 for m in mv))
    emit({"type": "chat", "role": "user", "text": "hey"}); check("user activity pokes her (resets idle fidgets)", (pg.evaluate("__av.poked") or 0) >= 1)
    pg.evaluate("__backend({ok:false,text:'Backend stopped'})"); check("backend error banner", pg.inner_text("#banner") == "Backend stopped")
    url_ = "http://192.168.1.23:47317/#k=Xy3_aB9-qwErTy12AsDfGh"
    emit({"type": "state", "phone_url": url_}); pg.evaluate("__menuCb('phone')"); pg.wait_for_timeout(100)
    check("Connect phone panel opens with the link", not pg.evaluate("document.getElementById('phone').hidden") and pg.inner_text("#phone-url") == url_)
    import cv2, numpy as np
    png = pg.locator("#phone-qr").screenshot(); img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
    got = cv2.QRCodeDetector().detectAndDecode(img)[0] or cv2.QRCodeDetectorAruco().detectAndDecode(img)[0]
    check("QR on screen decodes to the phone link", got == url_)
    pg.click("#phone-reset"); check("New link button asks the backend", {"type": "phone_reset"} in pg.evaluate("__sent"))
    pg.click("#phone-close"); pg.click("#btn-phone")
    check("📱 button opens the phone QR panel", not pg.evaluate("document.getElementById('phone').hidden"))
    pg.click("#phone-close")
    emit({"type": "quit"}); pg.wait_for_timeout(2700); check("quit message closes app", pg.evaluate("window.__quit") is True)
    b.close()
errors = [e for e in errors if "bad wav" not in e]          # that one is the deliberate failure test
check("no JS errors", not errors); 
for e in errors: print("  JS error:", e)
sys.exit(1 if fails else 0)
