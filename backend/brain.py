"""Orchestration: text/voice in -> intents / screen / Colab -> UI messages out. No GUI code in here."""
import base64
import re
import collections
import io
import threading
import time
import wave
from datetime import datetime
from typing import Callable, List, Optional

import screen as scr
import tools
from cloud import LLM_PROVIDERS, TTS_PROVIDERS, Engine, key_hint
from colab import ColabClient, ColabError, VisionUnavailable
from emotion import parse_reply
from intents import Intent, is_night, match_intent, topic_posture, wants_memory

EXIT_WORDS = {"exit", "quit", "stop"}
FAREWELL = "Rest well, Darling... I will remain here on the shores."

VISION_RULES = """
[SEEING THE USER'S SCREEN]
Sometimes a block called [SCREEN CONTEXT] is attached to the user's message. It describes what is on the user's screen right now.
Treat it as something you are looking at yourself: comment on it naturally, in character, and never mention "screen context",
screenshots, OCR or image descriptions. If the context does not show something, say you cannot see it instead of inventing it.
When the user asks about the screen, be genuinely helpful first (read the error, explain the code, summarise the page), then add your personality.
"""

# Asked for a seated/sleeping posture while she is seated: she has to stand first.
BLOCKED_POSTURE = {
    "sleep": "I am comfortable sitting here, my Love... ask me to stand up and stretch first, and then I will lie down to sleep.",
    "sit_cross_leg": "I am already sitting with you, my Dear... ask me to stand up and stretch first, and then I will sit properly to work.",
    "sit_relaxed": "I am already sitting with you, my Darling... ask me to stand up and stretch first, and then I will settle in to relax.",
}

# While asleep only this wakes her (case, commas and punctuation don't matter: "darling wake up" from phone dictation works).
WAKE_RE = re.compile(r"\bdarling\b[\s,.!?\u2026-]*wake\s*up\b", re.IGNORECASE)
SLEEP_TALK_NOTE = ("(You are asleep, lying down with your eyes closed, and you stay asleep. Answer softly and drowsily, a few murmured "
                   "words as if talking in your sleep, half-dreaming. Only the words 'Darling, wake up' would wake you.) ")
WOKEN_NOTE = ("(The user has just woken you gently by saying 'Darling, wake up'. You open your eyes and rise, still a little sleepy, "
              "glad to see them. Respond to them:) ")

PROACTIVE_PROMPT = (
    "(You glance at the user's screen on your own, without being asked. If you notice something genuinely worth a short remark - "
    "an error, a question, a milestone, something funny or beautiful - say it in one or two sentences, in character. "
    "If it is routine or you have nothing useful to add, reply with exactly [silent].)"
)


def wav_seconds(audio_b64: str) -> float:
    try:
        with wave.open(io.BytesIO(base64.b64decode(audio_b64)), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return 8.0


class Brain:
    def __init__(self, cfg, bridge, colab: ColabClient, grabber: scr.ScreenGrabber, ocr: scr.Ocr,
                 time_fn: Callable[[], float] = time.time):
        self.cfg, self.bridge, self.colab, self.grabber, self.ocr = cfg, bridge, colab, grabber, ocr
        self.now = time_fn
        self.running = True
        self.phone_url = ""
        self._log = collections.deque(maxlen=200)   # what the phone page shows
        self._log_id = 0
        self._log_lock = threading.Lock()
        self._status_text = ""
        self.watch_enabled = bool(cfg.get("vision.watch.enabled", False))
        self.vision_enabled = bool(cfg.get("vision.enabled", True))
        self.last_spoke = 0.0
        self.last_activity = self.now()
        self.posture = "stand"
        self.slept_automatically = False
        self._cues = None                     # inside a reply: body cues wait here and travel with her audio
        self._turn = None                     # opening an app, turned to the PC: {"token", "name", "target", "launched"}
        self._turn_seq = 0
        self._turn_lock = threading.Lock()
        self.gaze_mode = cfg.get("gaze_mode", "camera")
        self.history: List[dict] = []
        self._lock = threading.Lock()
        self._speech_done = threading.Event()
        self._vision_remote_ok = True          # flips to False if nothing can look at the screen (Colab vision missing)
        self._vision_note = ""
        self._warned_ocr = False
        self.on_phone_reset = None
        # her brain and voice: cloud services first (API keys in settings), Colab (ngrok) as the fallback
        self.ai = Engine(colab, notify=lambda m: self.chat("system", m))
        self._configure_services()
        self.reload_persona()

    # ------------------------------------------------------------------ persona
    def _read(self, key: str, required: bool = True) -> str:
        if not self.cfg.get(key):
            return ""
        try:
            return self.cfg.path(key).read_text(encoding="utf-8").strip()
        except (FileNotFoundError, IsADirectoryError):
            if required:
                print(f"[persona] {self.cfg.get(key)} not found - put it next to config.json")
            return ""

    def reload_persona(self) -> None:
        persona = self._read("persona_file")
        blueprint = self._read("blueprint_file", required=False)      # her memories of you (may not exist yet)
        voice = self._read("voice_file", required=False)              # optional extra style notes
        sections = [("CORE PERSONA", persona), ("BLUEPRINT & CONSTELLATION NETWORK", blueprint), ("VOICE & DIALOGUE STYLE", voice)]
        body = "\n\n".join(f"[{name}]\n{text}" for name, text in sections if text)
        system = f"""
You must strictly adhere to the persona, rules, and knowledge provided below. Never break character.
{body}

[EXPRESSION TAGS]
* EMOTION TAG RULE: At the very end of every response, you MUST append your current facial expression using one of these exact tags:
  [happy], [sad], [angry], [surprised], [blushing], [seductive], [relaxed], or [neutral].
* OPTIONAL GESTURE TAGS: You may also append [wave], [hug], [kiss] or [nod] when physically greeting, showing affection or agreeing.
* WINK TAG: when a line is subtly flirtatious or playfully teasing, also append [wink] and you will wink at him. Keep it light and
  occasional: not on every line, and never in sad, serious or work moments.
Example: "Careful, my Love... look at me like that a moment longer and I might believe you missed me. [seductive] [wink]"
Example: "I have been waiting for your return across the quiet tides, my Love... [blushing]"
{VISION_RULES}
"""
        if self.history and self.history[0]["role"] == "system":
            self.history[0]["content"] = system
        else:
            self.history.insert(0, {"role": "system", "content": system})

    # ------------------------------------------------------------------ UI plumbing
    def status(self, text: str) -> None:
        self._status_text = text
        self.bridge.send({"type": "status", "text": text})

    def idle_status(self) -> None:
        if self.posture == "sleep":
            self.status("Sleeping... say 'Darling, wake up' to wake her")
        elif not self.ai.can_think:
            self.status("Set up her brain in Settings: an API key or your Colab link (right-click her > Settings)")
        else:
            self.status("Waiting for you... type here or talk from your phone.")

    def chat(self, role: str, text: str) -> None:
        with self._log_lock:
            self._log_id += 1
            self._log.append({"id": self._log_id, "role": role, "text": text})     # the phone page shows it right away
        msg = {"type": "chat", "role": role, "text": text}
        if role == "assistant":
            self.cue(msg)          # desktop: her speech bubble appears when her voice starts (or now, if there is no voice)
        else:
            self.bridge.send(msg)

    def phone_snapshot(self, since: int) -> dict:
        with self._log_lock:
            msgs = [m for m in self._log if m["id"] > since]
        return {"messages": msgs, "status": self._status_text, "busy": self.busy}

    def send_state(self) -> None:
        self.bridge.send({"type": "state", "watch": self.watch_enabled,
                          "vision": self.vision_enabled, "colab": self.colab.configured, "ready": self.ai.can_think,
                          "posture": self.posture, "gaze": self.gaze_mode, "phone_url": self.phone_url})
        self.idle_status()

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    # ------------------------------------------------------------------ messages from the UI
    def on_ui_message(self, msg: dict) -> None:
        t = msg.get("type")
        if t == "user_text":
            self.submit(str(msg.get("text", "")).strip())
        elif t == "set_watch":
            self.set_watch(bool(msg.get("enabled")))
        elif t == "look_now":
            self.submit("Look at my screen and tell me what you think.", force_screen=True)
        elif t == "speech_done":
            self._speech_done.set()
        elif t == "turned":                    # she now faces the PC: open the app
            try:
                self._on_turned(int(msg.get("token", 0)))
            except (TypeError, ValueError):
                pass
        elif t == "set_colab":                 # (older UI)
            self.set_colab(str(msg.get("url", "")), str(msg.get("api_key", "")))
        elif t == "save_services":
            self.save_services(msg)
        elif t == "forget_key":
            self.forget_key(str(msg.get("slot", "")))
        elif t == "phone_reset" and self.on_phone_reset:
            self.phone_url = self.on_phone_reset()
            self.bridge.send({"type": "state", "phone_url": self.phone_url})
        elif t == "hello":
            self.send_state()
            self.send_settings()
        elif t == "quit":
            self.running = False

    def set_watch(self, enabled: bool) -> None:
        self.watch_enabled = enabled
        self.cfg.set_runtime("vision.watch.enabled", enabled)
        self.bridge.send({"type": "state", "watch": enabled})

    def set_colab(self, url: str, api_key: str) -> None:
        self.save_services({"colab": {"url": url, "key": api_key}})

    # ------------------------------------------------------------------ her brain and voice: cloud services, Colab fallback
    def _configure_services(self) -> None:
        c = self.cfg
        p = c.get("llm.provider", "") or ""
        self.ai.llm.configure(p, c.secret(f"llm.{p}"), (c.get("llm.models", {}) or {}).get(p, ""), c.get("llm.base_url", ""),
                              c.get("llm.extra_body", {}))
        p = c.get("tts.provider", "") or ""
        self.ai.tts.configure(p, c.secret(f"tts.{p}"), (c.get("tts.voices", {}) or {}).get(p, ""),
                              (c.get("tts.models", {}) or {}).get(p, ""))
        self.ai.reset()
        self._vision_remote_ok, self._warned_ocr = True, False

    def send_settings(self) -> None:
        """What the settings panel shows. Keys are never sent back, only a hint that one is saved (and its last 4 characters)."""
        c = self.cfg
        hints = lambda kind, ids: {p: key_hint(c.secret(f"{kind}.{p}")) for p in ids if c.secret(f"{kind}.{p}")}
        self.bridge.send({"type": "settings",
                          "llm": {"provider": c.get("llm.provider", ""), "models": c.get("llm.models", {}),
                                  "base_url": c.get("llm.base_url", ""), "keys": hints("llm", LLM_PROVIDERS)},
                          "tts": {"provider": c.get("tts.provider", ""), "voices": c.get("tts.voices", {}),
                                  "models": c.get("tts.models", {}), "keys": hints("tts", TTS_PROVIDERS)},
                          "colab": {"url": c.get("colab_api_url", ""), "key": key_hint(c.get("api_key", ""))}})

    def save_services(self, msg: dict) -> None:
        """From the settings panel. An empty key field keeps the saved key."""
        c, clean = self.cfg, lambda v: str(v or "").strip()
        llm, tts, col = msg.get("llm"), msg.get("tts"), msg.get("colab")
        if isinstance(llm, dict):
            p = clean(llm.get("provider"))
            p = p if p in LLM_PROVIDERS else ""
            c.set_runtime("llm.provider", p)
            if p:
                c.set_runtime(f"llm.models.{p}", clean(llm.get("model")))
                if p == "custom":
                    c.set_runtime("llm.base_url", clean(llm.get("base_url")).rstrip("/"))
                if clean(llm.get("key")):
                    c.set_secret(f"llm.{p}", clean(llm.get("key")))
        if isinstance(tts, dict):
            p = clean(tts.get("provider"))
            p = p if p in TTS_PROVIDERS else ""
            c.set_runtime("tts.provider", p)
            if p:
                c.set_runtime(f"tts.voices.{p}", clean(tts.get("voice")))
                c.set_runtime(f"tts.models.{p}", clean(tts.get("model")))
                if clean(tts.get("key")):
                    c.set_secret(f"tts.{p}", clean(tts.get("key")))
        if isinstance(col, dict):
            url = clean(col.get("url")).rstrip("/")
            c.set_runtime("colab_api_url", url)
            if clean(col.get("key")):
                c.set_runtime("api_key", clean(col.get("key")))
            self.colab.configure(url, c.get("api_key", ""))
        self._configure_services()
        self.send_settings()
        self.bridge.send({"type": "state", "colab": self.colab.configured, "ready": self.ai.can_think})
        threading.Thread(target=self.test_services, daemon=True).start()

    def forget_key(self, slot: str) -> None:
        kind, _, p = slot.partition(".")
        if slot == "colab":
            self.cfg.set_runtime("api_key", "")
            self.colab.configure(self.colab.url, "")
        elif (kind == "llm" and p in LLM_PROVIDERS) or (kind == "tts" and p in TTS_PROVIDERS):
            self.cfg.set_secret(slot, "")
        else:
            return
        self._configure_services()
        self.send_settings()

    def test_services(self) -> dict:
        """Try each service that is set up (a tiny real request) and show the result next to it in the settings panel."""
        self.status("Testing the connections...")
        res = {}
        for part, svc in (("llm", self.ai.llm), ("tts", self.ai.tts)):
            if not svc.provider:
                res[part] = {"state": "off", "text": "Off: Colab is used for this."}
                continue
            ok, text = svc.test()
            fallback = " Colab will be used instead." if self.colab.configured else " Add your Colab link to fall back to."
            res[part] = {"state": "ok" if ok else "bad", "text": f"Working: {text}" if ok else f"Not used: {text}.{fallback}"}
        if not self.colab.configured:
            res["colab"] = {"state": "off", "text": "No Colab link: nothing to fall back to."}
        else:
            try:
                h = self.colab.health()
                res["colab"] = {"state": "ok", "text": f"Connected to Colab (GPU {h.get('gpu_gb_in_use', '?')} GB in use)."}
                if h.get("api_key_required") and not self.colab.api_key:
                    res["colab"] = {"state": "bad", "text": "The Colab server wants an API key, but none is set."}
            except ColabError as e:
                res["colab"] = {"state": "bad", "text": f"Not reachable: {e}"}
        self.bridge.send({"type": "service_test", "results": res})
        if self.ai.can_think:
            lead = res["colab"]["text"] if res["colab"]["state"] == "ok" else "Ready."
            self.status(f"{lead} {self.ai.summary()}")
        else:
            self.status("Nothing is set up to think with yet: add an API key or your Colab link in Settings.")
        self.bridge.send({"type": "state", "colab": self.colab.configured, "ready": self.ai.can_think})
        return res

    # ------------------------------------------------------------------ body: posture / gaze / sleep
    def cue(self, msg: dict) -> None:
        """Body animation (emotion / gesture / pose / gaze). During a reply it is held back and sent WITH the audio, so the UI
        starts it the moment CosyVoice's voice starts playing; outside a reply (e.g. falling asleep at night) it is sent now."""
        if self._cues is not None:
            self._cues.append(msg)
        else:
            self.bridge.send(msg)
            self._delivered([msg])

    def _begin_turn(self) -> None:
        self._cues = []

    def _end_turn(self) -> None:
        pending, self._cues = self._cues or [], None
        for m in pending:                      # no audio was played (voice off / TTS error): show them anyway
            self.bridge.send(m)
        self._delivered(pending)

    def _delivered(self, msgs: list) -> None:
        """Cues just went to the UI. A turn-to-the-PC cue starts a watchdog: if the UI never says she faces the PC
        (window closed, model failed to load...), the app is opened anyway."""
        for m in msgs:
            if m.get("type") == "turn":
                self._after(float(self.cfg.get("open_apps.launch_timeout_s", 5.0)), self._on_turned, m["token"])

    @staticmethod
    def _after(seconds: float, fn, *args) -> None:
        t = threading.Timer(max(0.0, seconds), fn, args=args)
        t.daemon = True
        t.start()

    @staticmethod
    def posture_allowed(current: str, target: str) -> bool:
        """Standing is the hub: stand -> sit_cross_leg / sit_relaxed / sleep, and back to stand. Never sit <-> sit, sit <-> sleep."""
        return current == target or current == "stand" or target == "stand"

    def set_posture(self, name: str, auto: bool = False) -> bool:
        if name == self.posture:
            return True
        if not self.posture_allowed(self.posture, name):
            return False
        self.posture = name
        self.slept_automatically = auto and name == "sleep"
        self.cue({"type": "pose", "name": name})
        return True

    def set_gaze(self, mode: str) -> None:
        self.gaze_mode = "cursor" if mode == "cursor" else "camera"
        self.cfg.set_runtime("gaze_mode", self.gaze_mode)
        self.cue({"type": "gaze", "mode": self.gaze_mode})

    def wake(self) -> None:
        if self.posture == "sleep":
            self.set_posture("stand")
            self.cue({"type": "emotion", "name": "relaxed"})

    def life_tick(self, now_hhmm: str) -> None:
        """Called every few seconds: falls asleep at night when left alone - only from standing, never while seated.
        She never stands up or wakes by herself: only "stand up and stretch" (seated) or "Darling, wake up" (asleep) do that."""
        if self.busy:
            return
        idle = self.now() - max(self.last_activity, self.last_spoke)
        sl = self.cfg.get("sleep", {}) or {}
        night = bool(sl.get("enabled", True)) and is_night(now_hhmm, sl.get("start", "23:00"), sl.get("end", "06:30"))
        if self.posture == "stand" and night and idle >= float(sl.get("idle_s", 120)):
            self.set_posture("sleep", auto=True)
            self.idle_status()

    def life_loop(self) -> None:
        while self.running:
            time.sleep(5)
            try:
                self.life_tick(datetime.now().strftime("%H:%M"))
            except Exception as e:
                print(f"[life] {e}")

    # ------------------------------------------------------------------ entry point for text and voice
    def submit(self, text: str, force_screen: bool = False, proactive: bool = False, source: str = "pc") -> bool:
        text = (text or "").strip()
        if not text or not self._lock.acquire(blocking=False):
            return False
        self.last_activity = self.now()
        threading.Thread(target=self._run, args=(text, force_screen, proactive), daemon=True).start()
        return True

    def _run(self, text: str, force_screen: bool, proactive: bool) -> None:
        self._begin_turn()
        try:
            self._process(text, force_screen)
        except Exception as e:
            self.chat("system", f"[Error] {type(e).__name__}: {e}")
        finally:
            self._end_turn()
            self.bridge.send({"type": "seeing", "active": False})
            self.last_spoke = self.now()
            self._lock.release()
            self.idle_status()

    # ------------------------------------------------------------------ pipeline
    def _process(self, text: str, force_screen: bool) -> None:
        self.chat("user", text)
        intent: Optional[Intent] = Intent("screen", args={"question": text}) if force_screen else \
            match_intent(text, bool(self.cfg.get("vision.auto_detect", True)))
        if self._turn and not (intent and intent.kind == "open_app"):
            self._turn_back()                  # you talk to her while she faces the PC: she turns back to you right away

        if text.lower().strip(" .!?,") in EXIT_WORDS:
            self.say(text, FAREWELL, "relaxed")
            self.running = False
            self.bridge.send({"type": "quit"})
            return

        # ---- asleep: only "Darling, wake up" wakes her; anything else she answers in her sleep, staying where she is
        if self.posture == "sleep":
            m = WAKE_RE.search(text)
            if m:
                self.wake()
                rest = (text[:m.start()] + " " + text[m.end():]).strip(" ,.!?")
                return self._llm_turn(text, WOKEN_NOTE + (rest or "Darling, wake up."))
            if not intent or intent.kind in ("pose", "gesture", "gaze"):
                return self._llm_turn(text, SLEEP_TALK_NOTE + text)

        if wants_memory(text) and tools.append_memory(self.cfg.path("blueprint_file"), text):
            self.reload_persona()
            self.status("Memory written.")

        if not intent or intent.kind not in ("pose", "gesture", "gaze"):
            topic = topic_posture(text)            # project/assignment talk -> cross-legged; relaxing -> relaxed
            if topic and self.posture == "stand":  # only from standing; once seated she stays put until asked to stand
                self.set_posture(topic)

        if intent:
            if intent.kind == "gaze":
                self.set_gaze(intent.args["mode"])
                return self.say(text, intent.reply, intent.emotion)
            if intent.kind == "pose" and intent.pose == self.posture:
                return self._llm_turn(text)        # already there (e.g. "stand up" while standing): just talk
            if intent.kind == "pose" and not self.posture_allowed(self.posture, intent.pose):
                return self.say(text, BLOCKED_POSTURE.get(intent.pose, BLOCKED_POSTURE["sleep"]), "relaxed")
            if intent.kind in ("pose", "gesture"):
                if intent.pose:
                    self.set_posture(intent.pose)
                if intent.gesture:
                    self.cue({"type": "gesture", "name": intent.gesture})
                return self.say(text, intent.reply, intent.emotion, style="gesture" if intent.gesture else "task")
            if intent.kind == "open_app":
                return self._open_app(text, intent.args["app"])
            if intent.kind == "play":
                self.status(f"Tuning into {intent.args['song']}...")
                return self.say(text, tools.play_song(intent.args["song"]), "happy")
            if intent.kind == "email":
                return self._email(text, intent.args["context"])
            if intent.kind == "watch":
                self.set_watch(intent.args["enabled"])
                return self.say(text, intent.reply, intent.emotion)
            if intent.kind == "screen":
                return self._look(text, intent.args.get("question", text))
            if intent.kind == "clipboard":
                return self._clipboard(text)
            if intent.kind == "search":
                q = intent.args["query"]
                self.status(f"Searching the data streams for '{q}'...")
                found = tools.web_search(q)
                return self._llm_turn(
                    text, f"I asked you to search the web for: '{q}'. You found this raw data: {found}. "
                          f"Summarize this information accurately but maintain your ethereal, poetic persona.")
        self._llm_turn(text)

    # ------------------------------------------------------------------ opening apps: she turns to the PC, opens it, turns back
    def _open_app(self, user_text: str, app: str) -> None:
        """Standing: she says she will open it and turns around to the PC as her voice starts (turnaround); the app is
        launched once she faces the PC, and 3 s later she turns back to you. Seated or asleep: it just opens, no turning."""
        name = app.lower().strip()
        target = tools.app_target(name, self.cfg.get("app_aliases", {}))
        if target is None:
            return self.say(user_text, tools.refuse_app_reply(name), "neutral")
        self.status(f"Opening {name}...")
        if self.posture != "stand" or not self.cfg.get("open_apps.turn_around", True):
            ok = tools.launch_app(target)
            return self.say(user_text, f"I have opened {name} for you, my Love..." if ok
                            else f"I could not reach the shores of {name} on your system.", "happy" if ok else "sad")
        with self._turn_lock:
            earlier = self._turn if self._turn and not self._turn["launched"] else None
            if earlier:
                earlier["launched"] = True
            self._turn_seq += 1
            token = self._turn_seq
            self._turn = {"token": token, "name": name, "target": target, "launched": False}
        if earlier:                            # still turning for an earlier app: open that one now
            tools.launch_app(earlier["target"])
        self.cue({"type": "turn", "token": token})        # travels with her voice: she turns as she starts speaking
        self.say(user_text, f"Let me open {name} for you, Darling...", "happy")

    def _on_turned(self, token: int) -> None:
        """She faces the PC (the UI said so, or the watchdog fired): launch, then turn back after `turn_back_s`."""
        with self._turn_lock:
            t = self._turn
            if not t or t["token"] != token or t["launched"]:
                return
            t["launched"] = True
        ok = tools.launch_app(t["target"])
        if not ok:
            self.chat("system", f"[Apps] Could not start '{t['name']}'.")
        self._after(float(self.cfg.get("open_apps.turn_back_s", 3.0)) if ok else 0.8, self._turn_back, token)

    def _turn_back(self, token: Optional[int] = None) -> None:
        """Face you again (token=None: right now, whichever app it was). An app not launched yet is launched first."""
        with self._turn_lock:
            t = self._turn
            if not t or (token is not None and t["token"] != token):
                return
            self._turn = None
            pending = not t["launched"]
            t["launched"] = True
        if pending:
            tools.launch_app(t["target"])
        self.bridge.send({"type": "turn_back", "token": t["token"]})

    # ------------------------------------------------------------------ helpers that talk and show
    def say(self, user_text: str, reply: str, emotion: str = "neutral", style: str = "task") -> None:
        """Canned reply: show it, set the face, speak it through Colab TTS, remember it."""
        self.history.extend([{"role": "user", "content": user_text}, {"role": "assistant", "content": reply}])
        self._trim()
        self.chat("assistant", reply)
        self.cue({"type": "emotion", "name": emotion})
        self.speak(reply, style)

    def speak(self, text: str, style: str = "task") -> None:
        if not self.ai.can_speak:
            return
        try:
            self.status("Synthesizing voice...")
            self.play(self.ai.speak(text), style)
        except ColabError as e:
            self.chat("system", f"[Voice] {e}")

    def play(self, audio_b64: str, style: str = "casual") -> None:
        """Send audio to the UI (which plays it and drives the mouth) and wait until it has finished."""
        if not audio_b64:
            return
        self.status("Speaking...")
        self._speech_done.clear()
        # style: "casual" -> the UI plays her talking animation; "task"/"gesture" -> lip-sync only
        cues, self._cues = (self._cues or []), ([] if self._cues is not None else None)
        self.bridge.send({"type": "speak", "audio_b64": audio_b64, "style": style, "cues": cues})
        self._delivered(cues)
        self._speech_done.wait(timeout=wav_seconds(audio_b64) + 8)
        self.last_spoke = self.now()

    def _trim(self) -> None:
        keep = int(self.cfg.get("max_history_messages", 24))
        if len(self.history) - 1 > keep:
            self.history[1:] = self.history[-keep:]
            while len(self.history) > 1 and self.history[1]["role"] != "user":
                self.history.pop(1)

    def _stamp(self, text: str) -> str:
        return f"[Time: {datetime.now():%I:%M %p}]. {text}"

    def _show_reply(self, raw_reply: str, audio_b64: str, store: Optional[dict] = None) -> bool:
        """Parse tags, update face/gestures, show and play. Returns False if she chose to stay silent."""
        parsed = parse_reply(raw_reply)
        if parsed.silent and not parsed.text:
            return False
        if store is not None:
            self.history.append(store)
        # The tags stay in history on purpose: they keep the model in the habit of emitting them.
        self.history.append({"role": "assistant", "content": raw_reply})
        self._trim()
        for g in parsed.gestures:
            self.cue({"type": "gesture", "name": g})
        self.cue({"type": "emotion", "name": parsed.emotion})
        if parsed.wink:
            self.cue({"type": "wink"})                 # the UI times it to land near the end of the line
        self.chat("assistant", parsed.text)
        self.play(audio_b64, "gesture" if parsed.gestures else "casual")
        return True

    # ------------------------------------------------------------------ plain LLM turn
    def _llm_turn(self, user_text: str, llm_text: Optional[str] = None, context: str = "") -> None:
        content = self._stamp(f"{context}\n\n{llm_text or user_text}" if context else (llm_text or user_text))
        if not self.ai.can_think:
            return self.chat("system", Engine.NO_BRAIN)
        self.status("Processing ripples...")
        try:
            data = self.ai.chat_and_speak(self.history + [{"role": "user", "content": content}])
        except ColabError as e:
            return self.chat("system", str(e))
        # history keeps the short version (no screen blob / search dump)
        self._show_reply(data.get("text", ""), data.get("audio_base64", ""),
                         store={"role": "user", "content": self._stamp(user_text)})

    # ------------------------------------------------------------------ screen vision
    def _look(self, user_text: str, question: str, proactive: bool = False) -> None:
        if not self.vision_enabled:
            return self.say(user_text, "My sight is sealed for now, my Dear... you can reopen it in settings.", "sad")
        vcfg = self.cfg.get("vision", {})
        title, proc = scr.get_active_window()
        term = scr.is_blocked(title, proc, vcfg.get("blocklist", []))
        if term:
            if proactive:
                return
            return self.say(user_text, "That window seems private, so I will look away, my Love... "
                                       "close it or switch windows and ask me again.", "relaxed")
        self.bridge.send({"type": "seeing", "active": True})
        self.status("Looking at your screen...")
        snap = self.grabber.snapshot()
        # the window may have changed between the check and the capture
        term = scr.is_blocked(snap.title, snap.process, vcfg.get("blocklist", []))
        if term:
            return None if proactive else self.say(user_text, "That window seems private, so I will look away, my Love...", "relaxed")

        if not self.ai.can_think:
            return self.chat("system", Engine.NO_BRAIN)

        user_msg = {"role": "user", "content": self._stamp(question)}
        if self._vision_remote_ok:
            try:
                self.status("Studying what you are doing...")
                data = self.ai.chat_vision(self.history + [user_msg], snap.jpeg, question, snap.title, snap.process,
                                           proactive=proactive)
                desc = (data.get("screen_description") or "").strip().replace("\n", " ")
                short = f"[You saw: {desc[:280]}] " if desc else ""
                shown = self._show_reply(data.get("text", ""), data.get("audio_base64", ""),
                                         store={"role": "user", "content": self._stamp(short + (user_text if not proactive else "(you glanced at the screen)"))})
                if not shown and not proactive:
                    self.chat("assistant", "...")
                return None
            except VisionUnavailable as e:
                self._vision_remote_ok = False
                self._vision_note = str(e)
            except ColabError as e:
                return self.chat("system", str(e))

        # ---- fallback: no vision model on Colab -> window title + local OCR text only ----
        if not self._warned_ocr:
            self._warned_ocr = True
            self.chat("system", self._vision_note if self._vision_note and not self._vision_note.startswith("Vision endpoint")
                      else "The Colab server has no vision model loaded (run the new vision cell), so I can only read text "
                                "and the window title for now.")
        text = self.ocr.read(snap.image) if vcfg.get("ocr_fallback", True) else ""
        context = scr.build_context_text(snap.title, snap.process, "", text)
        if proactive:
            return self._llm_turn("(glanced at screen)", PROACTIVE_PROMPT, context)
        self._llm_turn(user_text, question, context)

    def proactive_look(self) -> None:
        if not self._lock.acquire(blocking=False):
            return
        def run():
            self._begin_turn()
            try:
                self._look("", PROACTIVE_PROMPT, proactive=True)
            except Exception as e:
                print(f"[watch] {e}")
            finally:
                self._end_turn()
                self.bridge.send({"type": "seeing", "active": False})
                self.last_spoke = self.now()
                self._lock.release()
                self.idle_status()
        threading.Thread(target=run, daemon=True).start()

    def _clipboard(self, user_text: str) -> None:
        try:
            import pyperclip
            clip = pyperclip.paste() or ""
        except Exception:
            clip = ""
        if not clip.strip():
            return self.say(user_text, "Your clipboard is empty, Darling... nothing has washed ashore.", "neutral")
        title, proc = scr.get_active_window()
        self._llm_turn(user_text, "Tell me what you make of what I copied.",
                       scr.build_context_text(title, proc, clipboard=clip))

    def _email(self, user_text: str, context: str) -> None:
        self.status("Drafting your correspondence...")
        prompt = (f"Write a concise, professional email reply based on this context: {context}. "
                  "Do not include conversational filler, meta explanations, or markdown. Output only the message body.")
        try:
            draft = self.ai.draft_email(prompt)
            import pyperclip
            pyperclip.copy(draft)
            tools.open_gmail_search(context)
            reply = ("I have woven the draft and placed it on your clipboard. I am opening your Gmail now... "
                     "you need only select the email and paste it.")
        except Exception as e:
            reply = f"The tide was disturbed while drafting: {e}"
        self.say(user_text, reply, "relaxed")

    # ------------------------------------------------------------------ proactive watching
    def watch_loop(self) -> None:
        w = self.cfg.get("vision.watch", {})
        poll = float(w.get("poll_s", 8))
        min_gap = float(w.get("min_gap_s", 90))
        threshold = float(w.get("change_threshold", 0.08))
        blocklist = self.cfg.get("vision.blocklist", [])
        ref_sig = None
        prev_title = None
        last_title_commented = None
        last_comment = 0.0
        while self.running:
            time.sleep(poll)
            if not (self.watch_enabled and self.vision_enabled and self.ai.can_think) or self.busy or self.posture == "sleep":
                continue
            try:
                title, proc = scr.get_active_window()
                if scr.is_blocked(title, proc, blocklist):
                    prev_title = None
                    continue
                sig = scr.signature(self.grabber.raw())
                stable = title == prev_title            # same window on two consecutive polls
                prev_title = title
                if ref_sig is None:
                    ref_sig = sig
                if not stable or time.time() - last_comment < min_gap:
                    continue
                if title != last_title_commented or scr.change_amount(ref_sig, sig) > threshold:
                    last_comment, ref_sig, last_title_commented = time.time(), sig, title
                    self.proactive_look()
            except Exception as e:
                print(f"[watch] {e}")

    def submit_canned(self, reply: str, style: str = "task") -> bool:
        if not self._lock.acquire(blocking=False):
            return False
        self.last_activity = self.now()
        def run():
            self._begin_turn()
            try:
                self.chat("assistant", reply)
                self.cue({"type": "emotion", "name": "relaxed"})
                self.speak(reply, style)
            finally:
                self._end_turn()
                self.last_spoke = self.now()
                self._lock.release()
                self.idle_status()
        threading.Thread(target=run, daemon=True).start()
        return True
