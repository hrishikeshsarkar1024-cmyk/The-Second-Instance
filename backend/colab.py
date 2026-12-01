"""HTTP client for the Colab server (through ngrok)."""
import base64
from typing import Any, Dict, List, Optional

import requests


class ColabError(Exception):
    pass


class VisionUnavailable(ColabError):
    """The Colab server has no vision endpoint (old notebook, or the vision model was not loaded)."""


class ColabClient:
    def __init__(self, url: str, api_key: str = ""):
        self.session = requests.Session()
        self.session.headers.update({"ngrok-skip-browser-warning": "1"})
        self.configure(url, api_key)

    def configure(self, url: str, api_key: str = "") -> None:
        self.url = (url or "").strip().rstrip("/")
        self.api_key = api_key or ""
        self.session.headers.pop("x-api-key", None)
        if self.api_key:
            self.session.headers["x-api-key"] = self.api_key

    @property
    def configured(self) -> bool:
        return bool(self.url) and "PASTE_YOUR" not in self.url

    def _post(self, path: str, payload: Dict[str, Any], timeout: int) -> Dict[str, Any]:
        if not self.configured:
            raise ColabError("The Colab URL is not set. Open the settings panel and paste your ngrok URL.")
        try:
            r = self.session.post(f"{self.url}{path}", json=payload, timeout=timeout)
        except requests.exceptions.RequestException as e:
            raise ColabError(f"Could not reach Colab ({type(e).__name__}). Is the notebook still running?") from e
        if r.status_code == 401:
            raise ColabError("Colab rejected the API key (401). Check the API key in settings.")
        vision_path = path.endswith("_vision") or path == "/describe_screen"
        if r.status_code == 404 and vision_path:
            raise VisionUnavailable("Vision endpoint not found on the Colab server.")
        if r.status_code == 503 and vision_path and "vision" in r.text.lower():
            raise VisionUnavailable(r.text[:200])
        if r.status_code != 200:
            raise ColabError(f"Colab returned {r.status_code}: {r.text[:200]}")
        try:
            return r.json()
        except ValueError as e:
            raise ColabError("Colab returned something that is not JSON (is the ngrok URL correct?).") from e

    def health(self) -> Dict[str, Any]:
        if not self.configured:
            raise ColabError("not configured")
        try:
            r = self.session.get(f"{self.url}/health", timeout=10)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            raise ColabError(f"health check failed: {e}") from e

    def chat_and_speak(self, history: List[dict], speak: bool = True) -> Dict[str, Any]:
        """speak=False: text only (a cloud voice will say it). Older notebooks ignore it and still send audio."""
        payload: Dict[str, Any] = {"history": history}
        if not speak:
            payload["speak"] = False
        return self._post("/chat_and_speak", payload, timeout=180)

    def speak(self, text: str) -> str:
        return self._post("/speak", {"text": text}, timeout=120).get("audio_base64", "")

    def draft_email(self, prompt: str) -> str:
        return self._post("/draft_email", {"prompt": prompt}, timeout=120).get("draft", "").strip()

    def chat_vision(self, history: List[dict], jpeg: bytes, question: str, window_title: str = "",
                    process: str = "", ocr_text: str = "", proactive: bool = False, speak: bool = True) -> Dict[str, Any]:
        """One round trip: screenshot -> vision model -> persona LLM -> TTS (speak=False: no TTS)."""
        payload = {
            "history": history,
            "image_b64": base64.b64encode(jpeg).decode("ascii"),
            "question": question,
            "window_title": window_title,
            "process": process,
            "ocr_text": ocr_text,
            "proactive": proactive,
        }
        if not speak:
            payload["speak"] = False
        return self._post("/chat_and_speak_vision", payload, timeout=240)

    def describe_screen(self, jpeg: bytes, question: str = "", window_title: str = "", process: str = "",
                        proactive: bool = False) -> str:
        """Only the vision model: what is on the screen, in words (a cloud LLM then replies). Needs the updated notebook."""
        payload = {"image_b64": base64.b64encode(jpeg).decode("ascii"), "question": "" if proactive else question,
                   "window_title": window_title, "process": process}
        return (self._post("/describe_screen", payload, timeout=120).get("description") or "").strip()
