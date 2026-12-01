"""Configuration: defaults < config.json < runtime_state.json (set from the UI) < environment variables.
API keys for cloud services live apart from all of that, in secrets.json (set from the settings panel)."""
import copy
import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict = {
    # --- connection to your Colab server (the URL changes every Colab session unless you use a static ngrok domain;
    #     you can paste the new one into the app's settings panel instead of editing files) ---
    "colab_api_url": "",
    "api_key": "",                       # must match the API_KEY Colab secret, if you set one
    # --- cloud services, used before Colab (set them in the settings panel; their keys go to secrets.json) ---
    # llm.provider: "" (use Colab) | openai | anthropic | gemini | openrouter | custom (any OpenAI-compatible API)
    "llm": {"provider": "", "models": {}, "base_url": "",
            "extra_body": {}},           # advanced: extra request fields, e.g. {"reasoning_effort": "low"}
    # tts.provider: "" (use Colab's CosyVoice) | elevenlabs | fishaudio | inworld
    "tts": {"provider": "", "voices": {}, "models": {}},
    # --- local ports (UI <-> backend). Only 127.0.0.1 is ever bound. ---
    "ui_port": 47315,
    "ws_port": 47316,
    # --- files ---
    "vrm_path": "avatar/My_Shorekeeper_2.vrm",
    "persona_file": "Shorekeeper_Persona.txt",   # who she is and how she speaks (one file)
    "blueprint_file": "My_blueprint.txt",         # what she knows about you; "remember that ..." adds to it
    "voice_file": "",                             # optional extra style notes (the old voice template is merged into the persona)
    # --- input: typing on the PC, or your phone (its keyboard dictation does the speech recognition). No PC microphone. ---
    # --- phone link (your phone's keyboard dictation sends text over Wi-Fi) ---
    "phone": {"enabled": True, "port": 47317, "bind": "0.0.0.0", "host": ""},   # host: override the IP shown in the QR
    # --- body ---
    "gaze_mode": "camera",               # "camera" = looks at you; "cursor" = follows the mouse (ask her to switch)
    "sleep": {"enabled": True, "start": "23:00", "end": "06:30", "idle_s": 120},   # falls asleep at night when left alone
    # "open notepad" while standing: she turns around to the PC, opens it once she faces it, turns back turn_back_s later
    "open_apps": {"turn_around": True, "turn_back_s": 3.0, "launch_timeout_s": 5.0},
    # --- chat ---
    "max_history_messages": 24,
    "app_aliases": {                     # spoken name -> executable / URI. Anything else must be a plain app name.
        "notepad": "notepad", "calculator": "calc", "chrome": "chrome", "browser": "chrome",
        "vs code": "code", "vscode": "code", "word": "winword", "excel": "excel",
        "spotify": "spotify", "file explorer": "explorer",
    },
    # --- screen vision ---
    "vision": {
        "enabled": True,
        "auto_detect": True,             # "what's on my screen?", "can you see this error?" ... trigger a look
        "monitor": "cursor",             # "cursor" (screen your mouse is on) | "primary" | "all" | 1, 2, 3 ...
        "max_side": 1280,                # longest edge of the image sent to Colab
        "jpeg_quality": 80,
        "ocr_fallback": True,            # needs `pip install rapidocr-onnxruntime`
        "blocklist": [                   # never capture while the active window/process contains one of these
            "keepass", "bitwarden", "1password", "lastpass", "password", "incognito", "inprivate",
            "private browsing", "bank", "paypal", "wallet", "authenticator",
        ],
        "watch": {
            "enabled": False,            # proactive commenting; toggle from the app
            "poll_s": 8,
            "min_gap_s": 90,             # never comment more often than this
            "change_threshold": 0.08,    # fraction of the picture that must change (0..1)
        },
    },
}


def _merge(base: dict, extra: dict) -> dict:
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


class Config:
    def __init__(self, root: Path = ROOT):
        self.root = Path(root)
        self.runtime_path = self.root / "runtime_state.json"
        self.secrets_path = self.root / "secrets.json"
        self._secrets: dict = {}
        try:
            if self.secrets_path.exists():
                self._secrets = json.loads(self.secrets_path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[config] could not read {self.secrets_path.name}: {e}")
        self.data: dict = copy.deepcopy(DEFAULTS)
        for p in (self.root / "config.json", self.runtime_path):
            try:
                if p.exists():
                    _merge(self.data, json.loads(p.read_text(encoding="utf-8")))
            except Exception as e:  # a broken file must not stop the app
                print(f"[config] could not read {p.name}: {e}")
        if os.environ.get("SHOREKEEPER_COLAB_URL"):
            self.data["colab_api_url"] = os.environ["SHOREKEEPER_COLAB_URL"]
        if os.environ.get("SHOREKEEPER_API_KEY"):
            self.data["api_key"] = os.environ["SHOREKEEPER_API_KEY"]
        self.data["colab_api_url"] = (self.data.get("colab_api_url") or "").strip().rstrip("/")

    def get(self, path: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def set_runtime(self, path: str, value: Any) -> None:
        """Change a value now and remember it in runtime_state.json (so config.json is never rewritten)."""
        parts = path.split(".")
        cur = self.data
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = value
        saved: dict = {}
        try:
            if self.runtime_path.exists():
                saved = json.loads(self.runtime_path.read_text(encoding="utf-8"))
        except Exception:
            saved = {}
        node = saved
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
        try:
            self.runtime_path.write_text(json.dumps(saved, indent=2), encoding="utf-8")
        except Exception as e:
            print(f"[config] could not save runtime state: {e}")

    def secret(self, name: str) -> str:
        """An API key ('llm.openai', 'tts.elevenlabs', ...), or ''."""
        v = self._secrets.get(name, "")
        return v if isinstance(v, str) else ""

    def set_secret(self, name: str, value: str) -> None:
        """Save an API key ('' forgets it). Only this file holds keys; they are never written to the logs or sent to the UI."""
        if value:
            self._secrets[name] = value
        else:
            self._secrets.pop(name, None)
        try:
            self.secrets_path.write_text(json.dumps(self._secrets, indent=2), encoding="utf-8")
            if os.name != "nt":
                os.chmod(self.secrets_path, 0o600)
        except Exception as e:
            print(f"[config] could not save {self.secrets_path.name}: {e}")

    def path(self, key: str) -> Path:
        p = Path(self.get(key, ""))
        return p if p.is_absolute() else self.root / p
