import base64, io, os, sys, threading, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image
import numpy as np
from werkzeug.serving import make_server

import emotion, intents, screen as scr, tools
from phone import PhoneLink, lan_ip
import json as _json, urllib.request, urllib.error
from colab import ColabClient, ColabError, VisionUnavailable
from config import Config
from brain import Brain, wav_seconds
from fake_colab import make_app
ROOT = Path(__file__).resolve().parent.parent

# Never start real programs from the tests: record what would have been launched instead.
_real_launch_app = tools.launch_app
LAUNCHED = []
tools.launch_app = lambda target: (LAUNCHED.append((target, time.time())), not target.startswith("missing"))[1]


class FakeBridge:
    def __init__(self, auto_done=True):
        self.sent, self.on_send = [], None
        self.brain = None
        self.auto_done = auto_done
    def send(self, m):
        self.sent.append(m)
        if self.on_send: self.on_send(m)
        if m.get("type") == "speak":
            for c in m.get("cues", []):            # like the real UI: body cues fire when the audio starts
                self.sent.append(dict(c, _with_audio=True))
                if self.on_send: self.on_send(c)
            if self.auto_done and self.brain:
                self.brain.on_ui_message({"type": "speech_done"})
    def types(self): return [m["type"] for m in self.sent]
    def of(self, t): return [m for m in self.sent if m["type"] == t]


class TestEmotion(unittest.TestCase):
    def test_tag_last_wins_and_clean(self):
        p = emotion.parse_reply("Hello [happy] you... [wave] truly [blushing]")
        self.assertEqual(p.emotion, "blushing"); self.assertEqual(p.gestures, ["wave"])
        self.assertNotIn("[", p.text)
    def test_alias(self):
        self.assertEqual(emotion.parse_reply("hm [shy]").emotion, "blushing")
    def test_fallback_and_neutral(self):
        self.assertEqual(emotion.parse_reply("I am so glad you came").emotion, "happy")
        self.assertEqual(emotion.parse_reply("Okay.").emotion, "neutral")
        self.assertEqual(emotion.parse_reply("Wow!").emotion, "neutral")      # '!' alone no longer means surprised
    def test_silent(self):
        p = emotion.parse_reply("[silent]"); self.assertTrue(p.silent); self.assertEqual(p.text, "")

    def test_wink_on_subtle_flirting(self):
        cases = {   # reply -> (winks, emotion, text shown)
            "Careful, my Love... I might believe you missed me. [happy] [wink]": (True, "happy", "Careful, my Love... I might believe you missed me."),
            "You are cute when you sulk. [teasing]": (True, "seductive", "You are cute when you sulk."),
            "Is that so? [flirty]": (True, "seductive", "Is that so?"),
            "Oh? *winks* Is that so, my Love?": (True, "happy", "Oh? Is that so, my Love?"),
            "Come here (winks playfully) and tell me.": (True, "happy", "Come here and tell me."),
            "Mm, maybe. ;)": (True, "happy", "Mm, maybe."),
            "Just tease me then [wink]": (True, "happy", "Just tease me then"),
            "I have been waiting. [happy]": (False, "happy", "I have been waiting."),
            "Stay with me tonight. [seductive]": (False, "seductive", "Stay with me tonight."),   # sultry, not a subtle flirt
            "I winked at the moon once. [relaxed]": (False, "relaxed", "I winked at the moon once."),
        }
        for raw, (wink, emo, text) in cases.items():
            p = emotion.parse_reply(raw)
            self.assertEqual((p.wink, p.emotion, p.text), (wink, emo, text), raw)


class TestIntents(unittest.TestCase):
    def test_her_name_or_a_pet_name_can_open_a_request(self):
        for text, kind, val in [("Shorekeeper, open notepad", "open_app", "notepad"), ("Darling, open notepad", "open_app", "notepad"),
                                ("hey shorekeeper, launch chrome", "open_app", "chrome"), ("my love, play blue bird", "play", "blue bird"),
                                ("Shore keeper please open calculator", "open_app", "calculator"),
                                ("open notepad", "open_app", "notepad")]:
            i = intents.match_intent(text, True)
            self.assertEqual((i.kind, list(i.args.values())[0]), (kind, val), text)
        for text in ["Shorekeeper, feel free to stand up and stretch", "my darling, stand up"]:
            self.assertEqual(intents.match_intent(text, True).pose, "stand", text)
        for text in ["my rover, stand up", "I love open source", "darling I need to get up early", "dear diary, open notepad",
                     "my star, open notepad", "my consort, open notepad"]:          # what she calls him, not her name
            i = intents.match_intent(text, True)
            self.assertFalse(i and i.kind in ("open_app", "pose"), text)

    def k(self, t, **kw):
        i = intents.match_intent(t, **kw); return i.kind if i else None
    def test_poses_gestures(self):
        self.assertEqual(intents.match_intent("sit down").pose, "sit_cross_leg")
        self.assertEqual(intents.match_intent("let's take a break").pose, "sit_relaxed")
        self.assertEqual(intents.match_intent("can we have a relaxing conversation").pose, "sit_relaxed")
        self.assertEqual(intents.match_intent("go to sleep").pose, "sleep")
        self.assertEqual(intents.match_intent("stand up").pose, "stand")
        self.assertEqual(intents.match_intent("give me a hug").gesture, "hug")
        self.assertEqual(intents.match_intent("wave at me").gesture, "wave")
    def test_open_is_strict(self):
        self.assertEqual(intents.match_intent("please open notepad").args["app"], "notepad")
        self.assertIsNone(self.k("I like open source software a lot, it is great fun"))
        self.assertIsNone(self.k("tell me about open source"))
    def test_play_is_strict(self):
        self.assertEqual(intents.match_intent("play Lofi hip hop").args["song"], "lofi hip hop")
        self.assertIsNone(self.k("I want to play games with you later"))
        self.assertIsNone(self.k("play games"))
    def test_search(self):
        self.assertEqual(intents.match_intent("search for rust lifetimes").args["query"], "rust lifetimes")
        self.assertEqual(intents.match_intent("can you look up the weather in tokyo").args["query"], "the weather in tokyo")
    def test_screen(self):
        for t in ["look at my screen", "what's on my screen", "what am I doing", "can you see this", "what does this error say",
                  "help me with this", "what do you think of this"]:
            self.assertEqual(self.k(t), "screen", t)
        self.assertNotEqual(self.k("how are you today"), "screen")
        self.assertIsNone(self.k("what does this error say", auto_detect_screen=False))
        self.assertEqual(self.k("look at my screen", auto_detect_screen=False), "screen")
    def test_watch_and_clipboard(self):
        self.assertTrue(intents.match_intent("keep watching my screen").args["enabled"])
        self.assertFalse(intents.match_intent("stop watching").args["enabled"])
        self.assertEqual(self.k("what did i copy"), "clipboard")
    def test_memory(self):
        self.assertTrue(intents.wants_memory("please remember my cat is Mochi"))


class TestBodyIntents(unittest.TestCase):
    def test_gaze(self):
        for t in ["look at my cursor", "follow my mouse", "please track the pointer"]:
            self.assertEqual(intents.match_intent(t).args, {"mode": "cursor"}, t)
        for t in ["look at me", "stop following my cursor", "stop watching my mouse", "eyes on me"]:
            self.assertEqual(intents.match_intent(t).args, {"mode": "camera"}, t)
        self.assertEqual(intents.match_intent("stop watching").kind, "watch")          # screen-watch toggle unaffected
        self.assertEqual(intents.match_intent("look at my screen").kind, "screen")
    def test_topic(self):
        self.assertEqual(intents.topic_posture("can you help me plan my physics assignment due friday"), "sit_cross_leg")
        self.assertEqual(intents.topic_posture("I need to debug this project"), "sit_cross_leg")
        self.assertEqual(intents.topic_posture("I just want to relax tonight"), "sit_relaxed")
        self.assertIsNone(intents.topic_posture("what is your favourite colour"))
    def test_night(self):
        self.assertTrue(intents.is_night("23:30")); self.assertTrue(intents.is_night("02:00")); self.assertTrue(intents.is_night("06:29"))
        self.assertFalse(intents.is_night("06:30")); self.assertFalse(intents.is_night("14:00"))
        self.assertTrue(intents.is_night("13:00", "12:00", "14:00")); self.assertFalse(intents.is_night("15:00", "12:00", "14:00"))


class TestScreen(unittest.TestCase):
    def test_blocklist(self):
        self.assertEqual(scr.is_blocked("KeePass - Database", "", ["keepass"]), "keepass")
        self.assertIsNone(scr.is_blocked("VS Code", "code.exe", ["keepass"]))
        self.assertEqual(scr.is_blocked("x", "bitwarden.exe", ["Bitwarden"]), "Bitwarden")
    def test_shrink_jpeg(self):
        img = Image.new("RGB", (2560, 1440), "blue")
        s = scr.shrink(img, 1280); self.assertEqual(s.size, (1280, 720))
        self.assertEqual(scr.to_jpeg(s)[:2], b"\xff\xd8")
        self.assertEqual(scr.shrink(Image.new("RGB", (640, 480)), 1280).size, (640, 480))
    def test_change(self):
        a = Image.new("RGB", (800, 450), "black"); b = a.copy(); b.paste("white", (0, 0, 400, 450))
        self.assertAlmostEqual(scr.change_amount(scr.signature(a), scr.signature(b)), 0.5, delta=0.05)
        self.assertEqual(scr.change_amount(scr.signature(a), scr.signature(a)), 0.0)
    def test_context(self):
        t = scr.build_context_text("Title", "app.exe", "desc", "some text")
        self.assertIn('"Title"', t); self.assertIn("desc", t); self.assertIn("some text", t)


class TestTools(unittest.TestCase):
    def test_open_rejects_injection(self):
        for bad in ["calc & del /q C:\\*", "notepad | whoami", "x > y", "a\"b", "%comspec%"]:
            self.assertIn("will not reach", tools.open_application(bad, {}))
            self.assertIsNone(tools.app_target(bad, {})); self.assertFalse(_real_launch_app(bad))
        self.assertEqual(tools.app_target("Calculator", {"calculator": "calc"}), "calc")
    def test_memory(self):
        import tempfile
        p = Path(tempfile.mkdtemp()) / "b.txt"; p.write_text("base")
        self.assertTrue(tools.append_memory(p, "Please remember my cat is Mochi"))
        self.assertIn("my cat is Mochi", p.read_text()); self.assertNotIn("Please remember", p.read_text())


class ServerCase(unittest.TestCase):
    api_key, vision = "", True
    @classmethod
    def setUpClass(cls):
        cls.app = make_app(cls.api_key, cls.vision)
        cls.srv = make_server("127.0.0.1", 0, cls.app, threaded=True)
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()


class TestClient(ServerCase):
    api_key = "k"
    def test_key(self):
        self.assertEqual(ColabClient(self.url, "k").chat_and_speak([{"role": "user", "content": "x"}])["text"][:5], "Hello")
        with self.assertRaises(ColabError): ColabClient(self.url, "wrong").chat_and_speak([])
        self.assertEqual(ColabClient(self.url, "k").health()["status"], "ok")
    def test_unconfigured(self):
        with self.assertRaises(ColabError): ColabClient("").chat_and_speak([])
        with self.assertRaises(ColabError): ColabClient("PASTE_YOUR_NGROK_URL_HERE").speak("x")


def make_brain(url, vision_enabled=True, tmp=None):
    import tempfile, json
    root = Path(tmp or tempfile.mkdtemp())
    (root / "Shorekeeper_Persona.txt").write_text("PERSONA"); (root / "My_blueprint.txt").write_text("BLUEPRINT")
    (root / "shorekeeper_voice_template.txt").write_text("VOICE")
    cfg = Config(root); cfg.data["colab_api_url"] = url
    cfg.data["vision"]["enabled"] = vision_enabled
    br = FakeBridge()
    snapshot = scr.Snapshot(Image.new("RGB", (64, 36), "red"), scr.to_jpeg(Image.new("RGB", (64, 36), "red")), "Terminal", "wt.exe")
    class G:
        def snapshot(self): return snapshot
        def raw(self): return snapshot.image
    class O:
        def read(self, img): return "Traceback: boom"
    brain = Brain(cfg, br, ColabClient(url, ""), G(), O())
    br.brain = brain
    return brain, br, root


def wait_idle(brain, t=5):
    end = time.time() + t
    while time.time() < end:
        time.sleep(0.05)
        if not brain.busy: return
    raise AssertionError("brain stayed busy")


class TestBrain(ServerCase):
    def run_text(self, brain, text, **kw):
        self.assertTrue(brain.submit(text, **kw)); time.sleep(0.05); wait_idle(brain)

    def test_chat_turn(self):
        brain, br, _ = make_brain(self.url)
        self.run_text(brain, "hello there")
        self.assertEqual(br.of("emotion")[-1]["name"], "happy")
        self.assertEqual(br.of("chat")[-1]["text"], "Hello there, my Love...")
        self.assertTrue(br.of("speak"))
        self.assertEqual([m["role"] for m in brain.history], ["system", "user", "assistant"])
        self.assertIn("[happy]", brain.history[-1]["content"])
        self.assertIn("PERSONA", brain.history[0]["content"])

    def test_one_persona_file(self):
        # the persona file is all she needs; the old voice template is merged into it and no longer read by default
        brain, br, root = make_brain(self.url)
        system = brain.history[0]["content"]
        self.assertIn("[CORE PERSONA]\nPERSONA", system); self.assertIn("BLUEPRINT", system)
        self.assertNotIn("VOICE", system, "shorekeeper_voice_template.txt is ignored unless voice_file is set")
        (root / "My_blueprint.txt").unlink()                     # no memories yet: no empty section, no warning
        brain.reload_persona(); system = brain.history[0]["content"]
        self.assertNotIn("CONSTELLATION", system); self.assertIn("EMOTION TAG RULE", system)
        brain.cfg.data["voice_file"] = "shorekeeper_voice_template.txt"   # still possible to add extra style notes
        brain.reload_persona(); self.assertIn("[VOICE & DIALOGUE STYLE]\nVOICE", brain.history[0]["content"])
        self.assertEqual(len([m for m in brain.history if m["role"] == "system"]), 1)

    def test_shipped_persona_is_voice_ready(self):
        text = (ROOT / "Shorekeeper_Persona.txt").read_text(encoding="utf-8")
        import re
        spoken = re.findall(r'^"(.*)"$', text, re.M)              # her example lines
        self.assertGreaterEqual(len(spoken), 6)
        for line in spoken:
            words = re.sub(r"\[[a-z]+\]", "", line)
            self.assertNotRegex(words, r"[*()!]", "examples are speakable: no actions, no exclamations")
            self.assertRegex(line, r"\[(happy|sad|angry|surprised|blushing|seductive|relaxed|neutral)\]", "each ends with her face")
        for name in ["Darling", "my Love", "my Dear", "my consort", "my star"]:
            self.assertIn(name, text)
        self.assertNotRegex(text, r"\bmy Rover\b|\bTraveller\b", "only his five names")
        self.assertLess(len(text) / 3.8, 1800, "small enough to leave room for the conversation")

    def test_flirty_reply_winks_with_her_voice(self):
        brain, br, _ = make_brain(self.url)
        self.assertIn("[wink]", brain.history[0]["content"], "the model is told when to wink")
        try:
            self.app.reply_text = "Careful, my Love... look at me like that and I might believe you missed me. [happy] [wink]"
            self.run_text(brain, "I missed you")
        finally:
            self.app.reply_text = "Hello there, my Love... [happy]"
        speak = br.of("speak")[-1]
        self.assertIn({"type": "wink"}, speak["cues"], "travels with her audio, so the UI can time it against the line")
        types = [c["type"] for c in speak["cues"]]
        self.assertLess(types.index("emotion"), types.index("wink"))
        self.assertFalse([m for m in br.sent[:br.sent.index(speak)] if m["type"] == "wink"], "not before her voice")
        self.assertNotIn("wink", br.of("chat")[-1]["text"])
        self.run_text(brain, "hello there")
        self.assertNotIn({"type": "wink"}, br.of("speak")[-1]["cues"], "ordinary lines: no wink")

    def test_pose_and_gesture_intents(self):
        brain, br, _ = make_brain(self.url)
        self.run_text(brain, "sit down")
        self.assertEqual(br.of("pose")[-1]["name"], "sit_cross_leg")
        self.run_text(brain, "wave at me")
        self.assertEqual(br.of("gesture")[-1]["name"], "wave")
        self.assertIn(("speak", {"text": "I am right here, watching over you as always, my Love..."}), self.app.calls[-3:])

    def test_vision_roundtrip(self):
        brain, br, _ = make_brain(self.url)
        self.app.calls.clear()
        self.run_text(brain, "look at my screen")
        kind, body = self.app.calls[-1]
        self.assertEqual(kind, "vision"); self.assertEqual(body["window_title"], "Terminal")
        self.assertTrue(len(base64.b64decode(body["image_b64"])) > 100)
        self.assertEqual(body["history"][-1]["role"], "user")
        self.assertEqual(br.of("emotion")[-1]["name"], "surprised")
        self.assertEqual(br.of("gesture")[-1]["name"], "wave")
        self.assertTrue(any(m["active"] for m in br.of("seeing")) and not br.of("seeing")[-1]["active"])
        self.assertIn("You saw: a dark terminal", brain.history[-2]["content"])      # compact summary stored, not the image
        self.assertNotIn("image_b64", str(brain.history[1:]))

    def test_private_window_is_not_captured(self):
        brain, br, _ = make_brain(self.url)
        brain.cfg.data["vision"]["blocklist"] = ["terminal"]
        scr_get = scr.get_active_window; scr.get_active_window = lambda: ("Terminal", "wt.exe")
        try:
            self.app.calls.clear(); self.run_text(brain, "look at my screen")
        finally: scr.get_active_window = scr_get
        self.assertFalse([c for c in self.app.calls if c[0] == "vision"])
        self.assertIn("private", br.of("chat")[-1]["text"])

    def test_proactive_silent(self):
        brain, br, _ = make_brain(self.url)
        scr_get = scr.get_active_window; scr.get_active_window = lambda: ("SILENT page", "x.exe")
        brain.grabber.snapshot = lambda: scr.Snapshot(Image.new("RGB", (8, 8)), b"\xff\xd8x", "SILENT page", "x.exe")
        try:
            brain.proactive_look(); time.sleep(0.1); wait_idle(brain)
        finally: scr.get_active_window = scr_get
        self.assertFalse([m for m in br.of("chat") if m["role"] == "assistant"])
        self.assertEqual(len(brain.history), 1)                                       # nothing stored

    def test_memory_reloads_persona(self):
        brain, br, root = make_brain(self.url)
        self.run_text(brain, "please remember my cat is Mochi")
        self.assertIn("Mochi", (root / "My_blueprint.txt").read_text())
        self.assertIn("Mochi", brain.history[0]["content"])

    def test_history_trim_keeps_alternation(self):
        brain, br, _ = make_brain(self.url); brain.cfg.data["max_history_messages"] = 6
        for i in range(6): self.run_text(brain, f"message {i}")
        self.assertLessEqual(len(brain.history), 7); self.assertEqual(brain.history[1]["role"], "user")

    def test_topic_sets_posture_and_casual_speech(self):
        brain, br, _ = make_brain(self.url)
        self.run_text(brain, "can you help me structure my history assignment")
        self.assertEqual(br.of("pose")[-1]["name"], "sit_cross_leg"); self.assertEqual(brain.posture, "sit_cross_leg")
        self.assertEqual(br.of("speak")[-1]["style"], "casual")                          # LLM chat -> talking animation
        self.run_text(brain, "open notepad")
        self.assertEqual(br.of("speak")[-1]["style"], "task")                            # tool reply -> lip-sync only
        self.run_text(brain, "wave at me")
        self.assertEqual(br.of("speak")[-1]["style"], "gesture")

    def test_gaze_intent(self):
        brain, br, root = make_brain(self.url)
        self.run_text(brain, "follow my cursor")
        self.assertEqual(br.of("gaze")[-1]["mode"], "cursor"); self.assertIn('"gaze_mode": "cursor"', (root / "runtime_state.json").read_text())
        self.run_text(brain, "look at me")
        self.assertEqual(br.of("gaze")[-1]["mode"], "camera")
        brain.send_state(); self.assertEqual(br.of("state")[-1]["gaze"], "camera")

    def test_sleep_schedule_never_wakes_by_herself(self):
        clock = [1000.0]
        brain, br, _ = make_brain(self.url); brain.now = lambda: clock[0]
        brain.last_activity = brain.last_spoke = 1000.0
        brain.life_tick("23:30"); self.assertEqual(brain.posture, "stand")              # not idle long enough
        clock[0] += 130; brain.life_tick("23:32")
        self.assertEqual(brain.posture, "sleep"); self.assertEqual(br.of("pose")[-1]["name"], "sleep")
        self.assertIn("Darling, wake up", br.of("status")[-1]["text"])
        brain.life_tick("07:00"); brain.life_tick("12:00"); self.assertEqual(brain.posture, "sleep")   # no waking at sunrise

    def test_only_darling_wake_up_wakes_her(self):
        brain, br, _ = make_brain(self.url)
        brain.set_posture("sleep"); n_pose = len(br.of("pose"))
        for msg in ["hello there", "wake up", "please wake up now", "sit down", "wave at me", "darling", "stand up"]:
            self.app.calls.clear(); self.run_text(brain, msg)
            self.assertEqual(brain.posture, "sleep", msg)
            sent = [c for c in self.app.calls if c[0] == "chat"][-1][1]["history"][-1]["content"]
            self.assertIn("asleep", sent, msg); self.assertIn(msg, sent)                 # she answers in her sleep
        self.assertEqual(len(br.of("pose")), n_pose, "no posture change while asleep")
        self.assertNotIn("asleep", str(brain.history[1:]))                               # the note is not stored in history
        self.run_text(brain, "what are you dreaming about")
        for msg in ["Darling, wake up", "darling wake up", "DARLING... WAKE UP!", "Hey darling, wake up, how did you sleep?"]:
            brain.set_posture("sleep"); self.app.calls.clear(); self.run_text(brain, msg)
            self.assertEqual(brain.posture, "stand", msg)
            sent = [c for c in self.app.calls if c[0] == "chat"][-1][1]["history"][-1]["content"]
            self.assertIn("woken you", sent, msg)
        self.assertIn("how did you sleep", sent)                                         # the rest of the sentence is answered
        self.assertEqual(br.of("pose")[-1], {"type": "pose", "name": "stand", "_with_audio": True})

    def test_body_cues_travel_with_the_audio(self):
        brain, br, _ = make_brain(self.url)
        self.run_text(brain, "can you help me structure my history assignment")        # topic -> sit, plus [happy] reply
        speak_i = max(i for i, m in enumerate(br.sent) if m["type"] == "speak")
        speak = br.sent[speak_i]
        kinds = [c["type"] for c in speak["cues"]]
        self.assertIn("pose", kinds); self.assertIn("emotion", kinds)
        before = [m for m in br.sent[:speak_i] if m["type"] in ("pose", "gesture", "emotion", "gaze")]
        self.assertEqual(before, [], "nothing animates before her voice starts")
        br.sent.clear(); self.run_text(brain, "wave at me")
        self.assertIn({"type": "gesture", "name": "wave"}, br.of("speak")[-1]["cues"])

    def test_speech_bubble_appears_with_the_voice(self):
        brain, br, _ = make_brain(self.url)
        self.run_text(brain, "hello there")
        speak_i = max(i for i, m in enumerate(br.sent) if m["type"] == "speak")
        early = [m for m in br.sent[:speak_i] if m["type"] == "chat" and m["role"] == "assistant"]
        self.assertEqual(early, [], "her text must not appear before her voice")
        self.assertIn({"type": "chat", "role": "assistant", "text": "Hello there, my Love..."}, br.sent[speak_i]["cues"])
        self.assertTrue([m for m in br.sent[:speak_i] if m["type"] == "chat" and m["role"] == "user"])   # your own line shows at once
        self.assertEqual(brain.phone_snapshot(0)["messages"][-1]["text"], "Hello there, my Love...")    # phone gets it right away

    def test_cues_still_arrive_without_audio(self):
        brain, br, _ = make_brain("")                                                   # no Colab -> no voice
        self.run_text(brain, "wave at me")
        g = br.of("gesture"); self.assertEqual(g[-1]["name"], "wave"); self.assertNotIn("_with_audio", g[-1])
        self.assertTrue([m for m in br.of("chat") if m["role"] == "assistant"])        # text still shows without a voice
        self.assertFalse(br.of("speak"))

    def test_seated_never_stands_or_sleeps_by_herself(self):
        clock = [0.0]
        brain, br, _ = make_brain(self.url); brain.now = lambda: clock[0]
        brain.set_posture("sit_relaxed"); brain.last_activity = brain.last_spoke = 0
        clock[0] = 5000; brain.life_tick("12:00"); self.assertEqual(brain.posture, "sit_relaxed")   # long silence: stays seated
        brain.life_tick("23:59"); brain.life_tick("02:00"); self.assertEqual(brain.posture, "sit_relaxed")  # night: no sleep while seated
        brain.set_posture("stand"); brain.life_tick("02:00"); self.assertEqual(brain.posture, "sleep")     # standing at night: sleeps

    def test_posture_rules_matrix(self):
        ok = Brain.posture_allowed
        for p in ("sit_cross_leg", "sit_relaxed", "sleep"):
            self.assertTrue(ok("stand", p)); self.assertTrue(ok(p, "stand"))
        for a_, b_ in [("sit_cross_leg", "sit_relaxed"), ("sit_relaxed", "sit_cross_leg"), ("sit_relaxed", "sleep"),
                       ("sit_cross_leg", "sleep"), ("sleep", "sit_relaxed"), ("sleep", "sit_cross_leg")]:
            self.assertFalse(ok(a_, b_), (a_, b_))
        brain, br, _ = make_brain(self.url); brain.set_posture("sit_relaxed")
        self.assertFalse(brain.set_posture("sleep")); self.assertEqual(brain.posture, "sit_relaxed")

    def test_only_stand_phrases_get_her_up_from_sitting(self):
        brain, br, _ = make_brain(self.url)
        self.run_text(brain, "sit down"); self.assertEqual(brain.posture, "sit_cross_leg")
        for msg in ["let's have a relaxing conversation", "go to sleep", "I'm done working", "finished the project",
                    "I need to get up early tomorrow", "I just want to relax tonight"]:
            self.run_text(brain, msg); self.assertEqual(brain.posture, "sit_cross_leg", msg)
        replies = [m["text"] for m in br.of("chat") if m["role"] == "assistant"]
        self.assertTrue(any("stand up and stretch first" in r and "sleep" in r for r in replies))   # "go to sleep" refused kindly
        self.assertTrue(any("stand up and stretch first" in r and "relax" in r for r in replies))   # "relaxing conversation" too
        self.run_text(brain, "Feel free to stand up and stretch")
        self.assertEqual(brain.posture, "stand"); self.assertEqual(br.of("pose")[-1]["name"], "stand")
        self.run_text(brain, "let's have a relaxing conversation"); self.assertEqual(brain.posture, "sit_relaxed")
        self.run_text(brain, "help me with my physics assignment please"); self.assertEqual(brain.posture, "sit_relaxed")  # topic can't switch seats
        self.run_text(brain, "Darling, you can get up and stretch your legs"); self.assertEqual(brain.posture, "stand")
        self.app.calls.clear(); self.run_text(brain, "stand up")                          # already standing: just a normal reply
        self.assertEqual(brain.posture, "stand"); self.assertTrue([c for c in self.app.calls if c[0] == "chat"])
        self.run_text(brain, "go to sleep"); self.assertEqual(brain.posture, "sleep")
        self.run_text(brain, "Feel free to stand up and stretch"); self.assertEqual(brain.posture, "sleep")   # asleep: only the wake phrase
        self.run_text(brain, "Darling, wake up"); self.assertEqual(brain.posture, "stand")

    # ---- "open notepad": she turns around to the PC, the app opens once she faces it, she turns back 3 s later
    def turning_ui(self, brain, br, delay=0.15):
        """Like the real UI: on a turn cue she plays turnaround and reports 'turned' when she faces the PC."""
        log = []
        def on_send(m):
            if m.get("type") == "turn":
                log.append(("turn", time.time()))
                threading.Timer(delay, lambda: brain.on_ui_message({"type": "turned", "token": m["token"]})).start()
            elif m.get("type") == "turn_back":
                log.append(("turn_back", time.time()))
        br.on_send = on_send
        return log

    def test_open_app_turns_around_opens_and_turns_back(self):
        brain, br, _ = make_brain(self.url); brain.cfg.data["open_apps"]["turn_back_s"] = 0.4
        log = self.turning_ui(brain, br); LAUNCHED.clear()
        self.run_text(brain, "open notepad")
        speak = br.of("speak")[-1]
        self.assertIn({"type": "turn", "token": 1}, speak["cues"])                     # she turns as her voice starts
        self.assertFalse([m for m in br.sent[:br.sent.index(speak)] if m["type"] == "turn"], "not before the voice")
        self.assertEqual(br.of("chat")[-1]["text"], "Let me open notepad for you, Darling...")
        time.sleep(0.8)
        self.assertEqual([t for t, _ in LAUNCHED], ["notepad"])
        turn_t, (launch_t, back_t) = log[0][1], (LAUNCHED[0][1], log[1][1])
        self.assertEqual([k for k, _ in log], ["turn", "turn_back"])
        self.assertGreaterEqual(launch_t - turn_t, 0.14, "opened only once she faces the PC")
        self.assertAlmostEqual(back_t - launch_t, 0.4, delta=0.15)                      # turns back turn_back_s after opening
        self.assertEqual(br.of("turn_back")[-1]["token"], 1); self.assertEqual(brain.posture, "stand")
        time.sleep(0.5); self.assertEqual(len(br.of("turn_back")), 1); self.assertEqual(len(LAUNCHED), 1)

    def test_open_app_default_turn_back_is_3_seconds(self):
        self.assertEqual(Config(Path(__file__).parent).get("open_apps.turn_back_s"), 3.0)

    def test_open_app_while_seated_or_asleep_just_opens(self):
        brain, br, _ = make_brain(self.url); self.turning_ui(brain, br)
        for posture in ("sit_relaxed", "sit_cross_leg"):
            brain.posture = posture; LAUNCHED.clear(); br.sent.clear()
            self.run_text(brain, "open calculator")
            self.assertEqual([t for t, _ in LAUNCHED], ["calc"]); self.assertFalse(br.of("turn"))
            self.assertEqual(br.of("chat")[-1]["text"], "I have opened calculator for you, my Love...")
            self.assertEqual(brain.posture, posture)
        brain.posture = "sleep"; LAUNCHED.clear(); br.sent.clear(); self.run_text(brain, "open notepad")
        self.assertEqual([t for t, _ in LAUNCHED], ["notepad"]); self.assertFalse(br.of("turn"))   # opens; she stays lying down
        self.assertEqual(brain.posture, "sleep"); self.assertFalse(br.of("pose"))

    def test_open_app_watchdog_when_the_ui_never_answers(self):
        brain, br, _ = make_brain(self.url)
        brain.cfg.data["open_apps"].update(launch_timeout_s=0.3, turn_back_s=0.2); LAUNCHED.clear()
        self.run_text(brain, "open notepad"); self.assertEqual(LAUNCHED, [])
        time.sleep(0.8)
        self.assertEqual([t for t, _ in LAUNCHED], ["notepad"]); self.assertEqual(len(br.of("turn_back")), 1)

    def test_open_app_without_voice_still_turns_and_opens(self):
        brain, br, _ = make_brain(""); brain.cfg.data["open_apps"]["turn_back_s"] = 0.2
        log = self.turning_ui(brain, br); LAUNCHED.clear()
        self.run_text(brain, "open notepad"); time.sleep(0.6)
        self.assertEqual([k for k, _ in log], ["turn", "turn_back"]); self.assertEqual([t for t, _ in LAUNCHED], ["notepad"])

    def test_talking_to_her_while_turned_turns_her_back_now(self):
        brain, br, _ = make_brain(self.url); brain.cfg.data["open_apps"]["turn_back_s"] = 0.6
        log = self.turning_ui(brain, br, delay=0.05); LAUNCHED.clear()
        self.run_text(brain, "open notepad"); time.sleep(0.15)
        self.assertEqual([k for k, _ in log], ["turn"]); br.sent.clear()
        self.run_text(brain, "hello there")
        i_back, i_speak = br.types().index("turn_back"), br.types().index("speak")
        self.assertLess(i_back, i_speak, "she turns back to you before answering")
        time.sleep(0.8); self.assertEqual(len(br.of("turn_back")), 1, "the 3 s timer does not fire a second time")
        self.assertEqual(len(LAUNCHED), 1)

    def test_talking_before_she_faces_the_pc_still_opens_the_app(self):
        brain, br, _ = make_brain(self.url); LAUNCHED.clear()               # UI never reports 'turned' (still turning)
        self.run_text(brain, "open notepad"); self.assertEqual(LAUNCHED, [])
        self.run_text(brain, "hello there")
        self.assertEqual([t for t, _ in LAUNCHED], ["notepad"]); self.assertEqual(len(br.of("turn_back")), 1)
        time.sleep(0.3); self.assertEqual(len(LAUNCHED), 1)

    def test_second_app_while_turned_keeps_her_turned(self):
        brain, br, _ = make_brain(self.url); brain.cfg.data["open_apps"]["turn_back_s"] = 0.5
        log = self.turning_ui(brain, br, delay=0.05); LAUNCHED.clear()
        self.run_text(brain, "open notepad"); time.sleep(0.1)
        self.run_text(brain, "open calculator")
        self.assertNotIn("turn_back", [k for k, _ in log], "no turning back in between")
        time.sleep(0.9)
        self.assertEqual([t for t, _ in LAUNCHED], ["notepad", "calc"]); self.assertEqual([k for k, _ in log], ["turn", "turn", "turn_back"])
        self.assertEqual(br.of("turn_back")[-1]["token"], 2)

    def test_exit(self):
        brain, br, _ = make_brain(self.url); self.run_text(brain, "quit")
        self.assertFalse(brain.running); self.assertIn("quit", br.types())

    def test_set_colab_runtime_saved(self):
        brain, br, root = make_brain("")
        brain.set_colab(self.url + "/", "abc"); time.sleep(0.5)
        self.assertEqual(brain.colab.url, self.url); self.assertEqual(brain.colab.session.headers["x-api-key"], "abc")
        self.assertIn("abc", (root / "runtime_state.json").read_text())
        self.assertTrue(any("Connected" in m["text"] for m in br.of("status")))


class TestNoMicrophone(ServerCase):
    def test_whisper_and_pc_microphone_are_gone(self):
        root = Path(__file__).resolve().parent.parent
        self.assertFalse((root / "backend" / "ears.py").exists())
        req = (root / "backend" / "requirements.txt").read_text().lower()
        for pkg in ("whisper", "speechrecognition", "pyaudio"):
            self.assertNotIn(pkg, req)
        import ast
        for f in (root / "backend").glob("*.py"):                   # nothing imports an audio-capture or speech library
            mods = {n.names[0].name.split(".")[0] if isinstance(n, ast.Import) else (n.module or "").split(".")[0]
                    for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))) if isinstance(n, (ast.Import, ast.ImportFrom))}
            self.assertFalse(mods & {"faster_whisper", "whisper", "speech_recognition", "pyaudio", "sounddevice"}, f.name)
        nb = (root / "colab" / "shorekeeper_sonoro_v2.ipynb").read_text()
        self.assertNotIn("CELL 3C", nb); self.assertNotIn("/transcribe", nb)

    def test_state_has_no_mic_and_status_points_to_phone(self):
        brain, br, _ = make_brain(self.url); brain.send_state()
        self.assertNotIn("mic", br.of("state")[-1]); self.assertIn("phone", br.of("status")[-1]["text"])
        brain.on_ui_message({"type": "set_mic", "enabled": True})          # an old UI asking for the mic is ignored
        self.assertFalse(hasattr(brain, "mic_enabled"))

class TestPhone(ServerCase):
    def setUp(self):
        self.brain, self.br, self.root = make_brain(self.url)
        self.brain.cfg.data["phone"] = {"port": 0, "bind": "127.0.0.1", "host": "127.0.0.1"}
        self.link = PhoneLink(self.brain.cfg, self.brain); self.link.start()
        self.base = f"http://127.0.0.1:{self.link.port}"
    def tearDown(self): self.link.stop()
    def call(self, path, body=None, token=None, raw=None):
        data = raw if raw is not None else (None if body is None else _json.dumps(body).encode())
        req = urllib.request.Request(self.base + path, data=data, method="POST" if data is not None else "GET",
                                     headers={"X-Token": self.link.token if token is None else token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r: return r.status, r.read()
        except urllib.error.HTTPError as e: return e.code, e.read()

    def test_page_and_link(self):
        code, html = self.call("/", token="")
        self.assertEqual(code, 200); self.assertIn(b"keyboard", html)
        self.assertRegex(self.link.url, r"^http://127\.0\.0\.1:\d+/#k=[\w-]{22}$")
        self.assertIn(self.link.token, (self.root / "runtime_state.json").read_text())
        self.assertTrue(lan_ip())

    def test_auth(self):
        for path, body in (("/api/messages", None), ("/api/say", {"text": "hi"}), ("/api/look", {})):
            self.assertEqual(self.call(path, body, token="wrong")[0], 401, path)
            self.assertEqual(self.call(path, body, token="")[0], 401, path)

    def test_say_and_read_replies(self):
        code, _ = self.call("/api/say", {"text": "hello from my phone"}); self.assertEqual(code, 200)
        time.sleep(0.05); wait_idle(self.brain)
        code, body = self.call("/api/messages?since=0"); msgs = _json.loads(body)["messages"]
        self.assertEqual([(m["role"], m["text"]) for m in msgs][:2], [("user", "hello from my phone"), ("assistant", "Hello there, my Love...")])
        self.assertTrue(self.br.of("speak"))                                           # her voice went to the desktop UI
        last = msgs[-1]["id"]; self.assertEqual(_json.loads(self.call(f"/api/messages?since={last}")[1])["messages"], [])

    def test_busy_limits_and_bad_input(self):
        self.brain._lock.acquire()
        try: self.assertEqual(self.call("/api/say", {"text": "hi"})[0], 409)
        finally: self.brain._lock.release()
        self.assertEqual(self.call("/api/say", {"text": "x" * 2001})[0], 413)
        self.assertEqual(self.call("/api/say", raw=b"x" * 20000)[0], 413)
        self.assertEqual(self.call("/api/say", raw=b"{nope")[0], 400)
        self.assertEqual(self.call("/api/say", {"text": "   "})[0], 400)

    def test_look_button(self):
        self.app.calls.clear(); self.assertEqual(self.call("/api/look", {})[0], 200); time.sleep(0.05); wait_idle(self.brain)
        self.assertTrue(any(c[0] == "vision" for c in self.app.calls))

    def test_reset_invalidates_old_link(self):
        old = self.link.token; self.brain.on_phone_reset = self.link.reset_token
        self.brain.on_ui_message({"type": "phone_reset"})
        self.assertNotEqual(self.link.token, old); self.assertIn(self.link.token, self.br.of("state")[-1]["phone_url"])
        self.assertEqual(self.call("/api/messages", token=old)[0], 401)
        self.assertEqual(self.call("/api/messages")[0], 200)


class TestNoVision(ServerCase):
    vision = False
    def test_fallback_to_ocr_text(self):
        brain, br, _ = make_brain(self.url)
        self.assertTrue(brain.submit("look at my screen")); time.sleep(0.05); wait_idle(brain)
        sent = [c for c in self.app.calls if c[0] == "chat"][-1][1]["history"][-1]["content"]
        self.assertIn("Traceback: boom", sent); self.assertIn("SCREEN CONTEXT", sent)
        self.assertNotIn("SCREEN CONTEXT", str(brain.history[1:]))                      # blob not kept in history
        self.assertTrue([m for m in br.of("chat") if m["role"] == "system"])        # told the user once
        self.assertFalse(brain._vision_remote_ok)

class TestWav(unittest.TestCase):
    def test_len(self):
        from fake_colab import silent_wav_b64
        self.assertAlmostEqual(wav_seconds(silent_wav_b64(0.5)), 0.5, places=2)
        self.assertEqual(wav_seconds("not base64!!"), 8.0)



# ================================================================== cloud brain + voice, Colab as the fallback
import json, wave
import cloud
from cloud import CloudError, CloudLLM, CloudTTS, Engine
from fake_cloud import make_cloud, wav_bytes


def _serve(app):
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


class CloudCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cloud_app, cls.colab_app, cls.old_app = make_cloud(), make_app(), make_app(old_notebook=True)
        (cls.s1, cls.cloud), (cls.s2, cls.colab_url), (cls.s3, cls.old_url) = _serve(cls.cloud_app), _serve(cls.colab_app), _serve(cls.old_app)
    @classmethod
    def tearDownClass(cls):
        for s in (cls.s1, cls.s2, cls.s3): s.shutdown()
    def setUp(self):
        for a in (self.cloud_app, self.colab_app, self.old_app): a.calls.clear()

    def point(self, llm: CloudLLM, tts: CloudTTS):
        """Aim the clients at the fake services instead of the real ones."""
        if llm.provider and llm.provider != "custom":
            llm.base = self.cloud + "/v1"
        tts.bases = {"elevenlabs": self.cloud + "/el", "fishaudio": self.cloud + "/fish", "inworld": self.cloud + "/inworld"}

    def engine(self, llm=("custom", "good", "ok"), tts=("elevenlabs", "good", "v1"), colab="colab"):
        l, t = CloudLLM(), CloudTTS()
        l.configure(llm[0], llm[1], llm[2], base_url=self.cloud + "/v1") if llm else None
        t.configure(*tts) if tts else None
        self.point(l, t)
        notes = []
        url = {"colab": self.colab_url, "old": self.old_url, None: ""}[colab]
        return Engine(ColabClient(url), l, t, notify=notes.append), notes

    def cloud_calls(self, kind): return [c for c in self.cloud_app.calls if c[0] == kind]
    def colab_calls(self, kind, app=None): return [c for c in (app or self.colab_app).calls if c[0] == kind]

    HIST = [{"role": "system", "content": "PERSONA"}, {"role": "user", "content": "hello"}]


class TestCloudRouting(CloudCase):
    def test_cloud_brain_and_voice_are_used_first(self):
        e, notes = self.engine()
        out = e.chat_and_speak(self.HIST)
        self.assertEqual(out["text"], "Welcome back, Darling... [happy] [wink]")
        self.assertEqual(self.colab_app.calls, [], "Colab is not touched while the cloud services work")
        said = self.cloud_calls("elevenlabs")[0][1]
        self.assertEqual(said["text"], "Welcome back, Darling...", "the voice gets only the spoken words, no [tags]")
        self.assertEqual(said["format"], "wav_24000")
        self.assertAlmostEqual(wav_seconds(out["audio_base64"]), 0.25, places=2)   # streamed WAV header repaired
        self.assertEqual(notes, [])
        body = self.cloud_calls("openai")[0][1]
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertEqual(self.cloud_calls("openai")[0][2]["Authorization"], "Bearer good")

    def test_rejected_key_falls_back_to_colab_and_is_not_retried(self):
        e, notes = self.engine(llm=("custom", "bad", "ok"))
        out = e.chat_and_speak(self.HIST)
        self.assertEqual(out["text"], "Hello there, my Love... [happy]", "Colab's brain answered")
        self.assertEqual(self.colab_calls("chat")[0][1].get("speak"), False, "Colab skips its voice: the cloud voice speaks")
        self.assertTrue(self.cloud_calls("elevenlabs") and wav_seconds(out["audio_base64"]) > 0.2)
        self.assertEqual(len(notes), 1); self.assertIn("rejected the API key (401)", notes[0])
        self.assertIn("Using the Colab brain until you fix it in Settings", notes[0])
        self.assertNotIn("provided: bad", notes[0], "the key itself is never shown"); self.assertIn("••••", notes[0])
        e.chat_and_speak(self.HIST)
        self.assertEqual(len(self.cloud_calls("openai")), 1, "a rejected key is not tried again")
        self.assertEqual(len(notes), 1, "and he is told only once")
        self.assertFalse(e.llm.usable); self.assertTrue(e.can_think)

    def test_out_of_credit_voice_uses_colab_voice(self):
        e, notes = self.engine(tts=("fishaudio", "broke", "voice-1"))
        out = e.chat_and_speak(self.HIST)
        self.assertEqual(out["text"][:12], "Welcome back"); self.assertTrue(out["audio_base64"])
        self.assertEqual(len(self.colab_calls("speak")), 1)
        self.assertIn("no credit left", notes[0]); self.assertIn("Colab voice", notes[0])
        e.chat_and_speak(self.HIST)
        self.assertEqual(len(self.cloud_calls("fishaudio")), 1); self.assertEqual(len(self.colab_calls("speak")), 2)

    def test_quota_exhausted_llm_counts_as_unusable(self):
        e, notes = self.engine(llm=("custom", "broke", "ok"))
        e.chat_and_speak(self.HIST); self.assertIn("out of quota", notes[0]); self.assertFalse(e.llm.usable)

    def test_a_busy_service_is_skipped_once_and_tried_again_next_time(self):
        e, notes = self.engine(llm=("custom", "good", "busy"))
        self.assertEqual(e.chat_and_speak(self.HIST)["text"][:5], "Hello")
        self.assertIn("Used the Colab brain this time", notes[0])
        e.chat_and_speak(self.HIST)
        self.assertEqual(len(self.cloud_calls("openai")), 2, "not marked invalid: tried again")
        self.assertTrue(e.llm.usable)

    def test_wrong_model_or_voice_is_reported(self):
        e, notes = self.engine(llm=("custom", "good", "missing"), tts=("elevenlabs", "good", "nobody"))
        e.chat_and_speak(self.HIST)
        self.assertTrue(any("could not find that model or voice (404)" in n for n in notes) and len(notes) == 2)

    def test_without_colab(self):
        e, _ = self.engine(llm=("custom", "bad", "ok"), colab=None)
        with self.assertRaises(ColabError) as cm: e.chat_and_speak(self.HIST)
        self.assertIn("Fix it in Settings", str(cm.exception))
        e, _ = self.engine(llm=None, tts=None, colab=None)
        self.assertFalse(e.can_think)
        with self.assertRaises(ColabError) as cm: e.chat_and_speak(self.HIST)
        self.assertIn("API key or your Colab link", str(cm.exception))
        e, notes = self.engine(tts=("elevenlabs", "bad", "v1"), colab=None)
        out = e.chat_and_speak(self.HIST)
        self.assertEqual(out["audio_base64"], "", "no voice anywhere: she still answers in text"); self.assertIn("rejected", notes[0])

    def test_colab_brain_with_cloud_voice_and_the_other_way_round(self):
        e, _ = self.engine(llm=None)
        out = e.chat_and_speak(self.HIST)
        self.assertEqual(self.colab_calls("chat")[0][1].get("speak"), False); self.assertTrue(self.cloud_calls("elevenlabs"))
        self.assertTrue(out["audio_base64"])
        self.setUp(); e, _ = self.engine(tts=None)
        e.chat_and_speak(self.HIST)
        self.assertEqual(len(self.colab_calls("speak")), 1); self.assertEqual(self.colab_calls("chat"), [])

    def test_models_that_reject_parameters_are_learned(self):
        e, _ = self.engine(llm=("custom", "good", "picky"))
        e.chat_and_speak(self.HIST); e.chat_and_speak(self.HIST)
        sent = [c[1] for c in self.cloud_calls("openai")]
        self.assertEqual(len(sent), 3, "one retry the first time, then remembered")
        self.assertIn("temperature", sent[0]); self.assertNotIn("temperature", sent[1]); self.assertNotIn("temperature", sent[2])
        self.setUp(); e, _ = self.engine(llm=("custom", "good", "oseries"))
        e.chat_and_speak(self.HIST)
        last = self.cloud_calls("openai")[-1][1]
        self.assertIn("max_completion_tokens", last); self.assertNotIn("max_tokens", last)

    def test_reply_cut_off_at_the_limit_ends_at_a_sentence(self):
        e, _ = self.engine(llm=("custom", "good", "long"))
        self.assertEqual(e.chat_and_speak(self.HIST)["text"], "I waited for you across every tide.")

    def test_claude(self):
        e, _ = self.engine(llm=("anthropic", "good", "claude-haiku-5-5"))
        hist = [{"role": "system", "content": "PERSONA"}, {"role": "assistant", "content": "(left over)"},
                {"role": "user", "content": "[SCREEN CONTEXT] x"}, {"role": "user", "content": "hi"}]
        self.assertEqual(e.chat_and_speak(hist)["text"], "Your voice is the tide I wait for... [blushing]")
        body, headers = self.cloud_calls("anthropic")[0][1:]
        self.assertEqual(body["system"], "PERSONA"); self.assertEqual([m["role"] for m in body["messages"]], ["user"])
        self.assertEqual(headers["X-Api-Key"], "good"); self.assertEqual(body["model"], "claude-haiku-5-5")

    def test_inworld_and_fish_audio_requests(self):
        e, _ = self.engine(tts=("inworld", "id:secret", "Shorekeeper"))      # raw "id:secret" works as well as the Base64 form
        out = e.speak("Rest well, my consort... [relaxed] [kiss]")
        body = self.cloud_calls("inworld")[0][1]
        self.assertEqual((body["voiceId"], body["modelId"], body["audioConfig"]), ("Shorekeeper", "inworld-tts-2",
                         {"audioEncoding": "LINEAR16", "sampleRateHertz": 24000}))
        self.assertEqual(body["text"], "Rest well, my consort..."); self.assertAlmostEqual(wav_seconds(out), 0.25, places=2)
        e, _ = self.engine(tts=("fishaudio", "good", "voice-1", "s2.1-pro"))
        e.speak("Hello *smiles softly* there [happy]")
        body, meta = self.cloud_calls("fishaudio")[0][1:]
        self.assertEqual((body["reference_id"], body["format"], body["text"], meta["model"]), ("voice-1", "wav", "Hello there", "s2.1-pro"))

    def test_seeing_the_screen_with_a_cloud_brain(self):
        e, _ = self.engine()
        out = e.chat_vision(self.HIST, b"\xff\xd8jpeg", "what is this error?", "Terminal", "wt.exe")
        self.assertEqual(self.colab_calls("describe")[0][1]["question"], "what is this error?")
        self.assertEqual(self.colab_calls("vision"), [], "Colab only looks; the cloud brain answers")
        sent = self.cloud_calls("openai")[0][1]["messages"][-1]["content"]
        self.assertIn("SCREEN CONTEXT", sent); self.assertIn("Python ImportError", sent); self.assertIn("hello", sent)
        self.assertEqual(out["text"], "I can see the error, my Love. [surprised]")
        self.assertIn("ImportError", out["screen_description"]); self.assertTrue(out["audio_base64"])

    def test_old_notebook_or_no_colab_cannot_look_for_a_cloud_brain(self):
        e, _ = self.engine(colab="old")
        with self.assertRaises(VisionUnavailable) as cm: e.chat_vision(self.HIST, b"jpeg", "q")
        self.assertIn("update it", str(cm.exception)); self.assertFalse(e.describe_ok)
        e, _ = self.engine(colab=None)
        with self.assertRaises(VisionUnavailable) as cm: e.chat_vision(self.HIST, b"jpeg", "q")
        self.assertIn("needs the Colab notebook", str(cm.exception))
        e, _ = self.engine(llm=None)                                # Colab brain: the full Colab vision route, cloud voice
        out = e.chat_vision(self.HIST, b"jpeg", "q", "Terminal")
        self.assertEqual(self.colab_calls("vision")[0][1].get("speak"), False); self.assertTrue(out["audio_base64"])

    def test_helpers(self):
        self.assertEqual(cloud.clean_for_tts("**Hi** *waves* (softly) there [happy] 🦋"), "Hi there")
        self.assertEqual(cloud.key_hint("sk-abcdefghijkl"), "••••ijkl"); self.assertEqual(cloud.key_hint("short"), "••••")
        fixed = cloud.as_wav(wav_bytes(0.5, streaming_header=True))
        with wave.open(io.BytesIO(fixed)) as w: self.assertEqual(w.getnframes(), 12000)
        with wave.open(io.BytesIO(cloud.as_wav(b"\x00\x00" * 2400))) as w: self.assertEqual((w.getframerate(), w.getnframes()), (24000, 2400))
        l = CloudLLM(); l.configure("custom", "k", "m", "http://example.com/v1")
        self.assertIn("https", l.problem(), "a key is never sent over plain http (except to this PC)")
        l.configure("custom", "k", "m", "http://localhost:1234/v1"); self.assertTrue(l.usable)
        l.configure("openai", "k", "m", "https://evil.example"); self.assertEqual(l.base, "https://api.openai.com/v1")


class TestCloudSettings(CloudCase):
    def brain(self):
        brain, br, root = make_brain(self.colab_url)
        self.point(brain.ai.llm, brain.ai.tts)
        return brain, br, root

    def wait_results(self, br, n=1, t=10):
        end = time.time() + t
        while time.time() < end and len(br.of("service_test")) < n: time.sleep(0.05)
        return br.of("service_test")[-1]["results"]

    def test_save_test_use_and_forget(self):
        brain, br, root = self.brain()
        brain.on_ui_message({"type": "save_services",
            "llm": {"provider": "custom", "key": "good", "model": "ok", "base_url": self.cloud + "/v1/"},
            "tts": {"provider": "elevenlabs", "key": "good", "voice": "v1", "model": ""},
            "colab": {"url": self.colab_url, "key": ""}})
        res = self.wait_results(br)
        self.assertEqual({k: v["state"] for k, v in res.items()}, {"llm": "ok", "tts": "ok", "colab": "ok"}, res)
        self.assertIn("Brain: your LLM service (ok)", br.of("status")[-1]["text"])
        secrets = json.loads((root / "secrets.json").read_text())
        self.assertEqual(secrets, {"llm.custom": "good", "tts.elevenlabs": "good"})
        self.assertNotIn('"good"', (root / "runtime_state.json").read_text(), "keys live only in secrets.json")
        self.assertNotIn('"good"', json.dumps(br.of("settings")), "keys are never sent back to the window")
        self.assertEqual(br.of("settings")[-1]["llm"]["keys"], {"custom": "••••"})
        # a real turn now uses the cloud brain and voice
        self.colab_app.calls.clear(); self.cloud_app.calls.clear()
        brain.submit("hello"); time.sleep(0.05); wait_idle(brain)
        self.assertEqual(br.of("chat")[-1]["text"], "Welcome back, Darling..."); self.assertTrue(br.of("wink"))
        self.assertEqual([c for c in self.colab_app.calls if c[0] == "chat"], [])
        # it all comes back after a restart
        from config import Config as C2
        c2 = C2(root)
        self.assertEqual((c2.get("llm.provider"), c2.get("llm.models")["custom"], c2.secret("llm.custom")), ("custom", "ok", "good"))
        # saving again with empty key fields keeps the keys
        brain.on_ui_message({"type": "save_services", "llm": {"provider": "custom", "key": "", "model": "ok", "base_url": self.cloud + "/v1"}})
        self.wait_results(br, 2); self.assertTrue(brain.ai.llm.usable)
        brain.on_ui_message({"type": "forget_key", "slot": "llm.custom"})
        self.assertEqual(json.loads((root / "secrets.json").read_text()), {"tts.elevenlabs": "good"})
        self.assertFalse(brain.ai.llm.usable); self.assertTrue(brain.ai.can_think, "Colab is still there")
        brain.on_ui_message({"type": "forget_key", "slot": "../../etc"})           # nonsense is ignored

    def test_results_say_what_happens_instead(self):
        brain, br, _ = self.brain()
        brain.save_services({"llm": {"provider": "custom", "key": "bad", "model": "ok", "base_url": self.cloud + "/v1"},
                             "tts": {"provider": "fishaudio", "key": "good", "voice": ""}, "colab": {"url": self.colab_url}})
        res = self.wait_results(br)
        self.assertEqual(res["llm"]["state"], "bad"); self.assertIn("rejected the API key (401)", res["llm"]["text"])
        self.assertIn("Colab will be used instead", res["llm"]["text"])
        self.assertEqual(res["tts"]["state"], "bad"); self.assertIn("no voice ID", res["tts"]["text"])
        brain.save_services({"llm": {"provider": ""}, "tts": {"provider": ""}, "colab": {"url": ""}})
        res = self.wait_results(br, 2)
        self.assertEqual({k: v["state"] for k, v in res.items()}, {"llm": "off", "tts": "off", "colab": "off"})
        self.assertIs(br.of("state")[-1]["ready"], False); self.assertIn("Nothing is set up", br.of("status")[-1]["text"])

    def test_cloud_brain_looks_through_colab(self):
        brain, br, _ = self.brain()
        brain.save_services({"llm": {"provider": "custom", "key": "good", "model": "ok", "base_url": self.cloud + "/v1"}})
        self.wait_results(br); self.colab_app.calls.clear()
        brain.submit("look at my screen"); time.sleep(0.05); wait_idle(brain)
        self.assertTrue([c for c in self.colab_app.calls if c[0] == "describe"])
        self.assertEqual(br.of("chat")[-1]["text"], "I can see the error, my Love.")
        self.assertIn("You saw: a dark terminal window with a Python ImportError", brain.history[-2]["content"])

    def test_notebook_has_the_new_routes(self):
        nb = (ROOT / "colab" / "shorekeeper_sonoro_v2.ipynb").read_text()
        self.assertIn('@app.post(\\"/describe_screen\\"', nb)
        self.assertEqual(nb.count("speak: bool = True"), 2); self.assertEqual(nb.count("synthesize_b64(reply_text) if req.speak else"), 2)

if __name__ == "__main__":
    unittest.main(verbosity=1)
