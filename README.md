# Shorekeeper Desktop

Your Shorekeeper as a standalone desktop companion: **no Warudo, no VB-Cable, no tkinter window**. She floats on your desktop
(transparent, always on top, click-through around her body), talks with your Colab voice, and **can look at your screen**.

```
 phone: keyboard dictation ─(Wi-Fi, text only)─┐
 typing in her window ──────────────────────────┴─► Python backend ──────► Colab (ngrok)
                                                         MN-Violet-Lotus-12B  (personality)
          screen capture (mss)           Qwen2.5-VL-3B        (looks at screenshots)
          tools / intents                CosyVoice 3          (voice)
              │  WebSocket (127.0.0.1 only)
              ▼
         Electron overlay: three.js + three-vrm renders My_Shorekeeper_2.vrm,
         plays her voice (desktop only) and drives the mouth from the audio. The PC microphone is never used.
```

## One-time setup (Windows)
1. **Rotate your ngrok token** (dashboard.ngrok.com → Your Authtoken → reset). The old notebook had it written in plain text.
2. Install Node.js 20+ and Python 3.10+ (you already have Python + the old script's packages).
3. `pip install -r backend/requirements.txt`  (no Whisper and no microphone libraries any more; you can `pip uninstall faster-whisper SpeechRecognition pyaudio`)
4. Copy into this folder: `My_Shorekeeper_2.vrm` → `avatar/`, and `Shorekeeper_Persona.txt` and `My_blueprint.txt` (next to `package.json`).
   `Shorekeeper_Persona.txt` is her whole personality and speaking style in one file, written to be spoken aloud.
   `My_blueprint.txt` is what she knows about you ("remember that ..." adds to it); it is optional.
   Keep both short: everything in them is sent with every message, and the Colab side has room for about 3,000 tokens
   in total, so the longer they get, the less of your conversation she can remember.
5. Colab: open `colab/shorekeeper_sonoro_v2.ipynb`. Add Colab **Secrets**: `NGROK_TOKEN` (new one), optional `API_KEY`, optional `NGROK_DOMAIN`
   (free static domain from the ngrok dashboard → the URL never changes again). Run cells 0, 1, 2, 3, 3B, 4.
6. Double-click `start.bat` (first run does `npm install`). On first launch the settings box opens (right-click her → Settings later).

## Her brain and voice: cloud services first, Colab as the fallback
Settings has three parts. Fill in any of them; **the cloud services are used first**, and whatever is missing, rejected or fails
is done by your Colab notebook instead (the brain and the voice separately).

| Part | Services | What you enter |
|---|---|---|
| Brain (LLM) | OpenAI, Claude (Anthropic), Google Gemini, OpenRouter, or *Other (OpenAI-compatible)*: DeepSeek, Groq, Mistral, xAI, a local LM Studio/Ollama server… | API key + model name (+ API base URL for *Other*) |
| Voice (TTS) | ElevenLabs, Fish Audio, Inworld AI | API key + voice ID (+ optional model) |
| Colab / ngrok | your notebook | the ngrok URL (+ API key if you set one) |

* **Save & test** makes one tiny real request to each service (a one-word reply, the word "Hello" spoken) and shows ✓ or ✗ with the reason.
* **When a cloud service is not used:** no key, a rejected key (401/403), no credit or quota left (402, quota errors), or a wrong model/voice
  ID (404) → Colab is used until you change the settings, and she tells you once. A busy service or a network error → Colab answers that
  one message, and the cloud is tried again next time.
* **Keys** are stored only in `secrets.json` next to `config.json` (never in `config.json`, never in the logs, never shown again in the
  window: only their last 4 characters). They are sent only to their own service, over HTTPS. Don't share or commit `secrets.json`.
* **Screen vision with a cloud brain:** the vision model runs on Colab. With a cloud LLM, Colab describes the screenshot and the cloud
  LLM answers. That needs the updated notebook (the `/describe_screen` route); with an older notebook or no Colab she reads the window
  title and on-screen text instead. The screenshot itself only ever goes to your Colab.
* The 3,000-token limit only applies to Colab; cloud LLMs get the whole recent conversation. Proactive watching sends a message to the
  cloud LLM each time she comments (at most every 90 s by default), which costs tokens.
* Reasoning models (OpenAI GPT-5.x, Gemini 3) think before answering, which adds delay. For a quicker voice, pick a fast model, or set
  `"llm": {"extra_body": {"reasoning_effort": "low"}}` in `config.json` (Gemini already uses "low").

## Talking to her
* **From your phone (recommended):** click 📱 (or right-click her → **Connect phone…**) → scan the QR with your phone camera (same Wi-Fi).
  Save the page to your home screen. Tap the 🎙 on your phone's keyboard (Gboard / iPhone dictation) to speak – the phone turns
  speech into text and sends it. Her replies appear as text on the phone; **her voice plays only on the PC**. 👁 = look at my screen.
  **Butterfly visualizer:** her butterfly sits on the violet lily, sipping nectar. While you dictate, the ring under the lily
  pulses with every word that lands and glows **violet**, her wings beat faster, sparks rise and light ribbons circle
  her; sending makes it burst. While she speaks on the PC the ring glows **blue** (and stays blue when it's quiet). The ring
  stays faint when idle so the chat is readable. 🦋 in the header turns it on/off (remembered).
  It follows your words as the keyboard types them rather than raw sound: a page on plain http on your Wi-Fi is not allowed to
  open the microphone, and the keyboard's dictation is using it anyway. The butterfly and the lily are cut out of your
  reference video at full detail (`backend/phone_butterfly.webp`: 21 wing positions; `backend/phone_flower.webp`).
  The first time, Windows asks whether Python may use the network: allow **Private networks**.
  "New link" in that panel invalidates the old QR (e.g. if someone else scanned it). The link is plain HTTP, so use it on your home Wi-Fi.
* **Typing** in the box at the bottom of her window.
* **No PC microphone:** speech recognition happens only on your phone. The app never opens the PC's microphone, and there is
  no wake word any more – every message you send goes straight to her (and wakes her if she is asleep).
* **Screen**: *"look at my screen"*, *"what am I doing?"*, *"can you see this error?"*, *"what does this say?"*, or the 👁 button.
  *"what did I copy?"* reads your clipboard. *"keep watching my screen"* / 🔭 lets her glance now and then and comment only when
  something is worth it (at most once per 90 s; she answers `[silent]` otherwise).
* Everything from the old script still works (open apps, search, play song, draft email, remember …), with stricter matching
  ("play games" no longer opens YouTube).
* Mouse: drag her to move, scroll to zoom (face ↔ full body), right-click for the menu.

## Privacy – read this
A screenshot is sent **to your own Colab session over ngrok (HTTPS)** only when she looks (never to a cloud LLM: it only gets the description). She never looks while the active window/process
matches `vision.blocklist` in `config.json` (password managers, "incognito", "bank" … – a title match, best effort, edit it).
Set an `API_KEY` so nobody else can use your tunnel. Her window is hidden from screen capture by default (menu to change) so she doesn't see herself.
The local WebSocket only accepts connections from the app itself (127.0.0.1 + Origin check).

## Animations (from your BVH files)
| What happens | Animation |
|---|---|
| "wave at me", "give me a hug", "kiss me" (or the model's `[wave]` `[hug]` `[kiss]` tags) | wave / hug / kiss clips. While seated only her upper body plays them |
| Left alone for ~15 s while standing | lookatfeet or lookathands, then again every 20–45 s |
| Casual chat replies (normal conversation, screen comments) | speak clip while her voice plays (seated: gentle head motion only). Tool replies ("opening notepad…") only lip-sync |
| "let's have a relaxing conversation", "relax with me", "take a break", or anything about relaxing | sit_relaxed – she sits down through **standtorelax**, and gets up through **relaxtostand** when you ask her to stand |
| "sit down", "let's work", or talk about a project / assignment / homework / exam / code | sit_cross_leg – she sits down through **sit_start**, then crosses her left leg over the right (**sit_cross**, made for this model); getting up she uncrosses (**sit_uncross**) and stands through **sit_end** |
| "Feel free to stand up and stretch" (or "stand up", "stretch your legs", "you can get up"…) while seated | back to standing – the only way she stands up from sitting |
| "open notepad", "launch chrome", "start calculator"… while standing | she says "Let me open notepad for you…" and, as her voice starts, turns around to the PC (**turnaround**, eased in so it starts from rest). The app opens once she faces the PC; **3 seconds later** she turns back to you (the same turn played backwards, coming to rest facing you). While she faces the PC she breathes quietly. Talk to her in the meantime and she turns back right away. Seated or asleep, the app just opens – no turning |
| Night (23:00–06:30) and 2 min without talking, or "go to sleep" | she lies down (sleep1 → sleep2 → sleep loop) and stays asleep until you say **"Darling, wake up"** – she never wakes by herself. Anything else you say, she answers drowsily in her sleep without getting up |

Timing: her speech bubble, expressions, gestures and posture changes start the moment her CosyVoice audio starts playing (not when the reply arrives). The phone page still shows her reply text right away.
If there is no voice (Colab TTS off or failed) they happen right away instead.

Winks: when she flirts subtly or teases, the model adds `[wink]` (or writes *winks* / tags `[flirty]` / `[teasing]`) and she
winks, with her left or right eye at random (`blinkLeft` / `blinkRight`), with a slight head tilt, just before the line ends.
Your model's `blinkRight` shape also slides the teeth about 2.5 cm sideways, so the app keeps only its eye part when it loads
the model (the file itself is not changed). If her current look already half-closes her eyes (Seductive, Blushing, relaxed),
the wink adds only what is missing, so the eyelid closes exactly once. No winks while asleep or turned away.

Gaze: she looks **at you** by default. "look at my cursor" / "follow my mouse" → eyes and head follow the pointer; "look at me" → back to you.
The window is docked to the right edge of your screen, full height; the camera keeps her whole body framed in it at all times
(scroll to zoom in/out, drag sideways to move along the edge, right-click → "Dock to the right edge").

**Window while she lies down / gets up** (she keeps her standing size the whole time, never shrinks, never gets cut off):
1. As she starts lying down, the window first becomes a **square** (as wide as your screen is tall), growing to the left from
   the same bottom-right corner. Nothing on screen moves at that instant; she then glides to the middle of the square.
2. She lies down (sleep1 → sleep2) inside the square. Kneeling or lying does not make the camera zoom in on her.
3. Once she lies still, she glides down into the bottom strip, and only then does the window **lose its height** (1040 × 480 on a
   1080p screen; `window.sleep_height` in config.json). The width stays the same, so nothing changes size.
4. "Darling, wake up": the square again, she gets up in it, glides into the right-hand strip, and the window becomes tall and narrow again.

**Standing is the hub:** she sits (cross-legged or relaxed) or goes to sleep only from standing, and returns to standing only
when you ask (seated) or say "Darling, wake up" (asleep). Asking for another posture while she sits gets a gentle "ask me to stand up first".
Night-time sleep only happens while she is standing.

Times and delays: `sleep`, `gaze_mode`, `open_apps.turn_back_s` (3 s) in `config.json`; `"open_apps": {"turn_around": false}` opens apps without turning.
**Adding animations:** put a `.bvh` (exported from this same skeleton) in `avatar/bvh/` and run `python tools/bvh2clip.py`; check it with
`python tools/clip_check.py` (draws stick figures) and `python tools/facing_check.py` (checks she faces the camera, hands in
front for hug/kiss, knees forward when sitting). The converter turns each clip to face the camera (your mocap faces away from it). It also cuts wrapped-around glitch frames at the start/end of a take, smooths one-frame "pops" in a bone, and keeps clips from one take (sleep1/sleep2/sleep, standtorelax/sit_relaxed/relaxtostand) in the same place so they join seamlessly (`CHAINS` in tools/bvh2clip.py); sit_cross_leg, recorded elsewhere, is moved onto the sit_start chair (`ALIGN`). Turnaround starts mid-turn in the recording (a 28° jump between frames 1 and 2), so its first frames are re-spaced evenly (`RESPACE_START`); `turned` (facing the PC, breathing) is made from its last frame (`DERIVED`).
The two leg-crossing animations are generated by `tools/make_transitions.py` (leg IK on the real skeleton; it refuses to write
them unless no limb passes through another - using limb thickness measured from your model's mesh - toes stay above the floor,
thighs above the seat, and nothing moves faster than your mocap).

## Things that differ from Warudo
* There is no chair, bed or floor drawn: she sits/sleeps on thin air (your clips assume furniture). Sitting down, lying down and
  getting up use your transition clips (sit_start/sit_end, standtorelax/relaxtostand, sleep1/sleep2).
* In the mocap her legs press into each other a little at rest (knees together when sitting, left leg on the right when
  cross-legged), because this model's thighs are thicker than the actor's. The generated crossing never goes deeper than that.
* If a clip is missing, the old procedural poses in `renderer/poses.json` are used instead (and `[nod]` is always procedural).
* No props/room/background. If you want her on a background, put a normal window behind her.

## Config (`config.json`, copy from `config.example.json`)
`vision.monitor` ("cursor" = the screen your mouse is on), `vision.max_side`, `vision.watch.*`, `phone.*`, `app_aliases`, `open_apps.*`, `window.*`.

## Tests
`python tests/test_backend.py` (83, fake Colab and fake cloud services; never starts real apps) · `npm test` (poses, clips, camera, and the whole
lie-down / get-up window sequence simulated on your real clips and skeleton) · `python tests/ui_smoke.py` (66) ·
`python tests/phone_smoke.py` (phone page and visualizer on emulated iPhone/Pixel, 40) · `python tests/test_qr.py` (QR codes decode).

## Troubleshooting
* Phone says "PC not reachable": same Wi-Fi? Windows firewall allowed Python? If the QR shows the wrong IP (VPN / several adapters),
  set `"phone": {"host": "192.168.x.y"}` in config.json.
* Black/blank window → right-click → Developer tools → Console. * "Backend not connected" → see `backend.log`; `python_cmd` in config.json may need to be `py`.
* She can't see the screen → Colab cell 3B printed "skipping" (VRAM). She then reads window title + OCR text (`pip install rapidocr-onnxruntime`).
* Vision output garbled on a T4 → try `Qwen/Qwen2-VL-2B-Instruct` or an L4/A100 runtime.
