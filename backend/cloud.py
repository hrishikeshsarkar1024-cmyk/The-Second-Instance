"""Optional cloud services, used before Colab: a hosted LLM for her replies and a hosted voice.

    Brain (LLM): OpenAI, Claude (Anthropic), Google Gemini, OpenRouter, or any other OpenAI-compatible service.
    Voice (TTS): ElevenLabs, Fish Audio, Inworld AI.

Engine is what the brain talks to. For each part (thinking, speaking) it uses the cloud service if one is set up, and falls
back to the Colab notebook (your ngrok link) when the key is missing, rejected or out of credit, or the service fails.
A rejected key is not tried again until you change the settings. Keys are only ever sent to the service they belong to.
"""
import base64
import io
import re
import struct
import time
import wave
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import requests

from colab import ColabClient, ColabError, VisionUnavailable

# ---------------------------------------------------------------------------------------------------------- providers
# limit: name of the reply-length parameter; budget: its value. Reasoning models (OpenAI, Gemini) count their thinking in
# it, so they get more room; the persona keeps the spoken reply short either way.
LLM_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "openai":     {"label": "OpenAI", "kind": "openai", "base": "https://api.openai.com/v1",
                   "limit": "max_completion_tokens", "budget": 1500},
    "anthropic":  {"label": "Claude", "kind": "anthropic", "base": "https://api.anthropic.com/v1", "budget": 400},
    "gemini":     {"label": "Gemini", "kind": "openai", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "limit": "max_tokens", "budget": 1500, "extra": {"reasoning_effort": "low"}},
    "openrouter": {"label": "OpenRouter", "kind": "openai", "base": "https://openrouter.ai/api/v1",
                   "limit": "max_tokens", "budget": 400},
    "custom":     {"label": "your LLM service", "kind": "openai", "base": "", "limit": "max_tokens", "budget": 400},
}
TTS_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "elevenlabs": {"label": "ElevenLabs", "base": "https://api.elevenlabs.io/v1"},
    "fishaudio":  {"label": "Fish Audio", "base": "https://api.fish.audio/v1"},
    "inworld":    {"label": "Inworld", "base": "https://api.inworld.ai/tts/v1", "model": "inworld-tts-2"},   # model is required there
}
SAMPLE_RATE = 24000
LLM_TIMEOUT, TTS_TIMEOUT = 45, 40

# ------------------------------------------------------------------------------------------- text helpers (as in Colab)
TAG_RE = re.compile(r"\[[^\]\n]{1,40}\]")
BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")
ACTION_RE = re.compile(r"\*[^*\n]{1,120}\*")
PAREN_RE = re.compile(r"\([^)\n]{1,120}\)")
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]")
MD_RE = re.compile(r"[*_`#>~|]")
SENT_END = ".!?…。！？"
MAX_TTS_CHARS = 500


def clean_for_tts(raw: str) -> str:
    """Only the speakable words: no [tags], *actions*, (stage directions), emoji or markdown. Same rules as the notebook."""
    text = TAG_RE.sub(" ", raw or "")
    text = BOLD_RE.sub(r"\1", text)
    text = ACTION_RE.sub(" ", text)
    text = PAREN_RE.sub(" ", text)
    text = EMOJI_RE.sub("", text)
    text = MD_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not re.search(r"\w", text):
        return ""
    if len(text) > MAX_TTS_CHARS:
        cut = text[:MAX_TTS_CHARS]
        idx = max(cut.rfind(c) for c in SENT_END)
        text = cut[:idx + 1] if idx > MAX_TTS_CHARS * 0.4 else cut
    return text


def trim_incomplete(text: str) -> str:
    """The reply hit the length limit mid-sentence: cut back to the last full sentence."""
    idx = max(text.rfind(c) for c in SENT_END)
    return text[:idx + 1].strip() if idx >= 0 and idx >= len(text) * 0.4 else text


def normalize_history(history: List[dict]) -> Tuple[str, List[dict]]:
    """-> (system text, turns): turns alternate user/assistant and start and end with the user (what every API accepts)."""
    system, turns = [], []
    for m in history:
        role = str(m.get("role", "user")).lower()
        content = m.get("content", "")
        content = content if isinstance(content, str) else str(content or "")
        if not content.strip():
            continue
        if role == "system":
            system.append(content.strip())
            continue
        role = "assistant" if role in ("assistant", "model", "bot", "ai") else "user"
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += "\n\n" + content
        else:
            turns.append({"role": role, "content": content})
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    if not turns or turns[-1]["role"] != "user":
        raise ValueError("the conversation must end with a user message")
    return "\n\n".join(system), turns


def screen_context(description: str, title: str = "", process: str = "") -> str:
    """The same [SCREEN CONTEXT] block the notebook builds around what its vision model saw."""
    parts = ["[SCREEN CONTEXT - what you can currently see on the user's screen]"]
    if title or process:
        parts.append(f'Active window: "{title}"' + (f" ({process})" if process else ""))
    if description:
        parts.append(f"What is visible: {description.strip()}")
    parts.append("[END SCREEN CONTEXT] Answer as Shorekeeper, in character, using only what is shown. "
                 "If something is unreadable or not shown, say so rather than guessing.")
    return "\n".join(parts)


def attach_context(history: List[dict], context: str) -> List[dict]:
    hist = [dict(m) for m in history]
    for m in reversed(hist):
        if m.get("role") == "user":
            m["content"] = f"{context}\n\n{m.get('content', '')}"
            return hist
    return hist + [{"role": "user", "content": context}]


def _pcm_wav(pcm: bytes, rate: int, channels: int = 1, width: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels); w.setsampwidth(width); w.setframerate(rate)
        w.writeframes(pcm[: len(pcm) - len(pcm) % (channels * width)])
    return buf.getvalue()


def as_wav(audio: bytes, rate: int = SAMPLE_RATE) -> bytes:
    """A clean WAV for the app. Streamed WAVs often carry a placeholder length in the header (0 or 0xFFFFFFFF), so the header
    is rebuilt from the actual data; headerless 16-bit mono PCM gets a header."""
    if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        return _pcm_wav(audio, rate)
    try:
        pos, fmt = 12, None
        while pos + 8 <= len(audio):
            cid, size = audio[pos:pos + 4], struct.unpack("<I", audio[pos + 4:pos + 8])[0]
            if cid == b"fmt ":
                fmt = struct.unpack("<HHIIHH", audio[pos + 8:pos + 24])
            elif cid == b"data" and fmt and fmt[0] == 1:          # plain PCM
                data = audio[pos + 8:] if size in (0, 0xFFFFFFFF) or pos + 8 + size > len(audio) else audio[pos + 8:pos + 8 + size]
                return _pcm_wav(data, fmt[2], fmt[1], fmt[5] // 8)
            pos += 8 + size + (size & 1)
    except struct.error:
        pass
    return audio


def key_hint(key: str) -> str:
    """What the settings panel may show of a saved key."""
    return f"••••{key[-4:]}" if key and len(key) > 8 else ("••••" if key else "")


# ---------------------------------------------------------------------------------------------------------- errors
class CloudError(Exception):
    """sticky=True: the key, model or voice is wrong or the account is out of credit - don't use it until settings change."""
    def __init__(self, message: str, sticky: bool = False):
        super().__init__(message)
        self.sticky = sticky


def _api_message(r: requests.Response) -> str:
    try:
        data = r.json()
    except ValueError:
        return (r.text or "").strip()[:200]
    for path in (("error", "message"), ("detail", "message"), ("message",), ("detail",), ("error",)):
        cur: Any = data
        for p in path:
            cur = cur.get(p) if isinstance(cur, dict) else None
        if isinstance(cur, str) and cur.strip():
            return cur.strip()[:200]
        if isinstance(cur, list) and cur:                    # validation errors: [{"msg": ...}]
            return str(cur[0].get("msg", cur[0]) if isinstance(cur[0], dict) else cur[0])[:200]
    return str(data)[:200]


def _http_error(label: str, r: requests.Response, secret: str) -> CloudError:
    msg = _api_message(r)
    if secret:
        msg = msg.replace(secret, "••••")                   # never echo a key back
    low, code = msg.lower(), r.status_code
    tail = f": {msg}" if msg else ""
    if code in (401, 403):
        if "quota" in low or "credit" in low:
            return CloudError(f"{label} is out of credit ({code}){tail}", sticky=True)
        return CloudError(f"{label} rejected the API key ({code}){tail}", sticky=True)
    if code == 402:
        return CloudError(f"{label}: no credit left on the account (402){tail}", sticky=True)
    if code == 404:
        return CloudError(f"{label} could not find that model or voice (404){tail}", sticky=True)
    if code == 429 and any(w in low for w in ("quota", "credit", "billing", "insufficient")):
        return CloudError(f"{label} is out of quota (429){tail}", sticky=True)
    if code == 429:
        return CloudError(f"{label} is busy or rate-limiting (429)")
    if code >= 500:
        return CloudError(f"{label} is having trouble ({code})")
    return CloudError(f"{label} returned {code}{tail}")


# ---------------------------------------------------------------------------------------------------------- the LLM
class CloudLLM:
    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or requests.Session()
        self.provider, self.key, self.model, self.base = "", "", "", ""
        self.extra: Dict[str, Any] = {}
        self.invalid = ""                  # why it is not used (sticky error), until configure() is called again
        self._quirks: Dict[str, Dict[str, Any]] = {}       # per model: parameters it turned out not to accept

    def configure(self, provider: str, key: str = "", model: str = "", base_url: str = "",
                  extra: Optional[Dict[str, Any]] = None) -> None:
        self.provider = provider if provider in LLM_PROVIDERS else ""
        self.key, self.model = (key or "").strip(), (model or "").strip()
        spec = LLM_PROVIDERS.get(self.provider, {})
        self.base = ((base_url or "").strip() if self.provider == "custom" else spec.get("base", "")).rstrip("/")
        self.extra = dict(extra or {})
        self.invalid = ""

    @property
    def label(self) -> str:
        return LLM_PROVIDERS.get(self.provider, {}).get("label", "LLM")

    def problem(self) -> str:
        """Why it can't be used ('' = it can)."""
        if not self.provider:
            return "off"
        if not self.key:
            return "no API key saved"
        if not self.model:
            return "no model name"
        if not self.base:
            return "no API base URL"
        host = urlparse(self.base)
        if host.scheme != "https" and host.hostname not in ("localhost", "127.0.0.1"):
            return "the API base URL must start with https://"
        return self.invalid

    @property
    def usable(self) -> bool:
        return not self.problem()

    def chat(self, history: List[dict], max_tokens: Optional[int] = None, temperature: float = 0.8) -> str:
        if not self.usable:
            raise CloudError(f"{self.label}: {self.problem()}", sticky=True)
        try:
            system, turns = normalize_history(history)
        except ValueError as e:
            raise CloudError(str(e)) from e
        spec = LLM_PROVIDERS[self.provider]
        budget = max_tokens or spec["budget"]
        try:
            if spec["kind"] == "anthropic":
                text, cut = self._anthropic(system, turns, budget, temperature)
            else:
                text, cut = self._openai(system, turns, budget, temperature)
        except CloudError as e:
            if e.sticky:
                self.invalid = str(e)
            raise
        text = (text or "").strip()
        if not text:
            raise CloudError(f"{self.label} returned an empty reply" + (" (it used its whole budget thinking)" if cut else ""))
        return trim_incomplete(text) if cut else text

    def test(self) -> Tuple[bool, str]:
        """A tiny real request: proves the key, the model name and the account all work."""
        if not self.usable:
            return False, self.problem()
        try:
            self.chat([{"role": "user", "content": "Reply with the single word: ready"}], temperature=0.2)
            return True, f"{self.label} · {self.model}"
        except CloudError as e:
            return False, str(e)

    # -- protocols
    def _post(self, url: str, body: dict, headers: dict) -> dict:
        try:
            r = self.session.post(url, json=body, headers=headers, timeout=LLM_TIMEOUT)
        except requests.exceptions.RequestException as e:
            raise CloudError(f"Could not reach {self.label} ({type(e).__name__})") from e
        if r.status_code != 200:
            raise _http_error(self.label, r, self.key)
        try:
            return r.json()
        except ValueError as e:
            raise CloudError(f"{self.label} sent something that is not JSON") from e

    def _with_quirks(self, send: Callable[[dict], dict], body: dict) -> dict:
        """Models differ in what they accept (newer ones reject temperature, or want max_completion_tokens): when a 400 names
        one of our optional parameters, adjust and retry, and remember it for this model."""
        q = self._quirks.setdefault(f"{self.provider}:{self.model}", {})
        for _ in range(4):
            b = dict(body)
            for k in q.get("drop", []):
                b.pop(k, None)
            if q.get("rename") and q["rename"][0] in b:
                b[q["rename"][1]] = b.pop(q["rename"][0])
            try:
                return send(b)
            except CloudError as e:
                msg = str(e)
                if "returned 400" not in msg and "returned 422" not in msg:
                    raise
                for k in ("temperature", "reasoning_effort", "top_p"):
                    if k in msg and k in b and k not in q.setdefault("drop", []):
                        q["drop"].append(k)
                        break
                else:
                    sent = next((k for k in ("max_completion_tokens", "max_tokens") if k in b), "")
                    if sent and sent in msg:          # "'max_tokens' is not supported ... use 'max_completion_tokens'"
                        q["rename"] = (sent, "max_tokens" if sent == "max_completion_tokens" else "max_completion_tokens")
                    else:
                        raise
        raise CloudError(f"{self.label} kept refusing the request")

    def _openai(self, system: str, turns: List[dict], budget: int, temperature: float) -> Tuple[str, bool]:
        spec = LLM_PROVIDERS[self.provider]
        body = {"model": self.model, "messages": ([{"role": "system", "content": system}] if system else []) + turns,
                spec["limit"]: budget, "temperature": temperature, **spec.get("extra", {}), **self.extra}
        headers = {"Authorization": f"Bearer {self.key}"}
        if self.provider == "openrouter":
            headers["X-Title"] = "Shorekeeper"
        data = self._with_quirks(lambda b: self._post(f"{self.base}/chat/completions", b, headers), body)
        try:
            choice = data["choices"][0]
            content = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise CloudError(f"{self.label} sent an unexpected reply") from e
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        return content, choice.get("finish_reason") == "length"

    def _anthropic(self, system: str, turns: List[dict], budget: int, temperature: float) -> Tuple[str, bool]:
        body = {"model": self.model, "max_tokens": budget, "messages": turns, "temperature": temperature, **self.extra}
        if system:
            body["system"] = system
        headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        data = self._with_quirks(lambda b: self._post(f"{self.base}/messages", b, headers), body)
        text = "".join(b.get("text", "") for b in data.get("content", []) if isinstance(b, dict) and b.get("type") == "text")
        return text, data.get("stop_reason") == "max_tokens"


# ---------------------------------------------------------------------------------------------------------- the voice
class CloudTTS:
    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or requests.Session()
        self.provider, self.key, self.voice, self.model = "", "", "", ""
        self.bases = {k: v["base"] for k, v in TTS_PROVIDERS.items()}      # (tests point these at a fake server)
        self.invalid = ""

    def configure(self, provider: str, key: str = "", voice: str = "", model: str = "") -> None:
        self.provider = provider if provider in TTS_PROVIDERS else ""
        self.key, self.voice, self.model = (key or "").strip(), (voice or "").strip(), (model or "").strip()
        self.invalid = ""

    @property
    def label(self) -> str:
        return TTS_PROVIDERS.get(self.provider, {}).get("label", "Voice")

    def problem(self) -> str:
        if not self.provider:
            return "off"
        if not self.key:
            return "no API key saved"
        if not self.voice:
            return "no voice ID"
        return self.invalid

    @property
    def usable(self) -> bool:
        return not self.problem()

    def speak(self, raw_text: str) -> str:
        """-> base64 WAV ('' if there is nothing to say)."""
        if not self.usable:
            raise CloudError(f"{self.label}: {self.problem()}", sticky=True)
        text = clean_for_tts(raw_text)
        if not text:
            return ""
        try:
            audio = getattr(self, f"_{self.provider}")(text)
        except CloudError as e:
            if e.sticky:
                self.invalid = str(e)
            raise
        if len(audio) < 64:
            raise CloudError(f"{self.label} sent no audio")
        return base64.b64encode(as_wav(audio)).decode("ascii")

    def test(self) -> Tuple[bool, str]:
        if not self.usable:
            return False, self.problem()
        try:
            self.speak("Hello.")
            return True, f"{self.label} · voice {self.voice}"
        except CloudError as e:
            return False, str(e)

    def _post(self, url: str, headers: dict, body: dict) -> requests.Response:
        try:
            r = self.session.post(url, json=body, headers=headers, timeout=TTS_TIMEOUT)
        except requests.exceptions.RequestException as e:
            raise CloudError(f"Could not reach {self.label} ({type(e).__name__})") from e
        if r.status_code != 200:
            raise _http_error(self.label, r, self.key)
        return r

    def _elevenlabs(self, text: str) -> bytes:
        body: Dict[str, Any] = {"text": text}
        if self.model:
            body["model_id"] = self.model
        url = f"{self.bases['elevenlabs']}/text-to-speech/{quote(self.voice, safe='')}?output_format=wav_{SAMPLE_RATE}"
        return self._post(url, {"xi-api-key": self.key, "Accept": "audio/wav"}, body).content

    def _fishaudio(self, text: str) -> bytes:
        headers = {"Authorization": f"Bearer {self.key}"}
        if self.model:
            headers["model"] = self.model
        body = {"text": text, "reference_id": self.voice, "format": "wav", "sample_rate": SAMPLE_RATE, "latency": "balanced"}
        return self._post(f"{self.bases['fishaudio']}/tts", headers, body).content

    def _inworld(self, text: str) -> bytes:
        key = self.key if ":" not in self.key else base64.b64encode(self.key.encode()).decode()   # "id:secret" pasted raw
        body = {"text": text[:2000], "voiceId": self.voice, "modelId": self.model or TTS_PROVIDERS["inworld"]["model"],
                "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": SAMPLE_RATE}}
        r = self._post(f"{self.bases['inworld']}/voice", {"Authorization": f"Basic {key}"}, body)
        try:
            return base64.b64decode(r.json()["audioContent"])
        except (ValueError, KeyError, TypeError) as e:
            raise CloudError(f"{self.label} sent an unexpected reply") from e


# ---------------------------------------------------------------------------------------------------------- routing
class Engine:
    """Cloud first, Colab as the fallback - separately for thinking (LLM) and speaking (TTS)."""
    NOTE_GAP_S = 600

    def __init__(self, colab: ColabClient, llm: Optional[CloudLLM] = None, tts: Optional[CloudTTS] = None,
                 notify: Callable[[str], None] = print, clock: Callable[[], float] = time.monotonic):
        self.colab, self.llm, self.tts = colab, llm or CloudLLM(), tts or CloudTTS()
        self.notify, self.clock = notify, clock
        self._noted: Dict[str, float] = {}
        self.describe_ok = True             # the notebook can describe the screen for a cloud LLM

    def reset(self) -> None:
        """Settings changed: forget earlier failures."""
        self._noted.clear()
        self.describe_ok = True

    @property
    def can_think(self) -> bool:
        return self.llm.usable or self.colab.configured

    @property
    def can_speak(self) -> bool:
        return self.tts.usable or self.colab.configured

    def summary(self) -> str:
        brain = f"{self.llm.label} ({self.llm.model})" if self.llm.usable else ("Colab" if self.colab.configured else "none")
        voice = self.tts.label if self.tts.usable else ("Colab (CosyVoice)" if self.colab.configured else "none")
        return f"Brain: {brain} · Voice: {voice}"

    def _fell_back(self, svc, err: CloudError) -> None:
        """Tell him (once, not on every line) that a cloud service failed and what is used instead."""
        part = "brain" if svc is self.llm else "voice"
        if err.sticky:
            where = (f"Using the Colab {part} until you fix it in Settings." if self.colab.configured
                     else "Fix it in Settings, or add your Colab link to fall back to.")
        else:
            where = f"Used the Colab {part} this time." if self.colab.configured else ""
        msg = f"[{part.capitalize()}] {err}. {where}".strip()
        now = self.clock()
        if now - self._noted.get(msg, -1e9) >= self.NOTE_GAP_S:
            self._noted[msg] = now
            self.notify(msg)

    @staticmethod
    def _colab(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except VisionUnavailable:
            raise
        except ColabError as e:
            raise ColabError(f"[Colab] {e}") from e

    NO_BRAIN = "No brain is set up yet: add an LLM API key or your Colab link in Settings (right-click her > Settings)."

    # -- thinking
    def think(self, history: List[dict], colab_speaks: bool) -> Tuple[str, str]:
        """-> (reply text with its tags, audio Colab already made for it or '')."""
        if self.llm.usable:
            try:
                return self.llm.chat(history), ""
            except CloudError as e:
                if not self.colab.configured:
                    raise ColabError(f"[Brain] {e}. Fix it in Settings, or add your Colab link to fall back to.") from e
                self._fell_back(self.llm, e)
        if not self.colab.configured:
            raise ColabError(self.NO_BRAIN)
        data = self._colab(self.colab.chat_and_speak, history, speak=colab_speaks)
        return data.get("text", ""), data.get("audio_base64", "") or ""

    # -- speaking
    def voice(self, text: str, colab_audio: str = "") -> str:
        if self.tts.usable:
            try:
                return self.tts.speak(text)
            except CloudError as e:
                self._fell_back(self.tts, e)
        if colab_audio:
            return colab_audio
        if self.colab.configured:
            return self._colab(self.colab.speak, text)
        return ""

    def speak(self, text: str) -> str:
        return self.voice(text)

    def chat_and_speak(self, history: List[dict]) -> Dict[str, Any]:
        text, audio = self.think(history, colab_speaks=not self.tts.usable)
        return {"text": text, "audio_base64": self.voice(text, audio)}

    def draft_email(self, prompt: str) -> str:
        if self.llm.usable:
            try:
                return self.llm.chat([{"role": "user", "content": prompt}], max_tokens=None, temperature=0.3).strip()
            except CloudError as e:
                self._fell_back(self.llm, e)
        if not self.colab.configured:
            raise ColabError(self.NO_BRAIN)
        return self._colab(self.colab.draft_email, prompt)

    # -- looking at the screen
    def chat_vision(self, history: List[dict], jpeg: bytes, question: str, title: str = "", process: str = "",
                    proactive: bool = False) -> Dict[str, Any]:
        """Colab's vision model looks; the reply comes from the cloud LLM if there is one, else from Colab.
        Raises VisionUnavailable when nothing can look (the brain then reads the window title and on-screen text)."""
        if self.llm.usable:
            if not self.colab.configured:
                raise VisionUnavailable("Seeing your screen needs the Colab notebook (it runs the vision model), so I can "
                                        "only read text and the window title for now.")
            if not self.describe_ok:
                raise VisionUnavailable("Your Colab notebook is older than this app: update it to let her see your screen "
                                        "while a cloud brain is used. Until then I can only read text and the window title.")
            try:
                desc = self._colab(self.colab.describe_screen, jpeg, question, title, process, proactive)
            except VisionUnavailable as e:
                self.describe_ok = "not found" not in str(e).lower()
                raise VisionUnavailable("Your Colab notebook is older than this app: update it to let her see your screen "
                                        "while a cloud brain is used. Until then I can only read text and the window title."
                                        if not self.describe_ok else
                                        "The Colab server has no vision model loaded (run the new vision cell), so I can "
                                        "only read text and the window title for now.") from e
            text, audio = self.think(attach_context(history, screen_context(desc, title, process)), colab_speaks=False)
            return {"text": text, "audio_base64": self.voice(text, audio), "screen_description": desc}
        if not self.colab.configured:
            raise ColabError(self.NO_BRAIN)
        data = self._colab(self.colab.chat_vision, history, jpeg, question, title, process, proactive=proactive,
                           speak=not self.tts.usable)
        data["audio_base64"] = self.voice(data.get("text", ""), data.get("audio_base64", "") or "")
        return data
