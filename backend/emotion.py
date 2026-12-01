"""Pure text helpers: pull [emotion]/[gesture] tags out of an LLM reply and pick an emotion."""
import re
from dataclasses import dataclass, field
from typing import List, Optional

# tag word -> canonical emotion (canonical names are what the UI understands)
TAG_MAP = {
    "happy": "happy", "joy": "happy", "smile": "happy",
    "sad": "sad", "sorrow": "sad", "melancholy": "sad",
    "angry": "angry", "upset": "angry", "stern": "angry",
    "surprised": "surprised", "shocked": "surprised",
    "blushing": "blushing", "blush": "blushing", "shy": "blushing",
    "seductive": "seductive", "flirty": "seductive", "teasing": "seductive",
    "relaxed": "relaxed", "calm": "relaxed", "serene": "relaxed",
    "neutral": "neutral",
}
GESTURE_TAGS = ("wave", "hug", "kiss", "nod")
SILENT_TAG = "silent"
# Subtle flirting -> she winks: the [wink] tag, the "flirty"/"teasing" emotion words, or a written wink (*winks*, (wink))
FLIRT_TAG_WORDS = ("flirty", "teasing")

_EMOTION_RE = re.compile(r"\[(" + "|".join(TAG_MAP) + r")\]", re.IGNORECASE)
_GESTURE_RE = re.compile(r"\[(" + "|".join(GESTURE_TAGS) + r")\]", re.IGNORECASE)
_SILENT_RE = re.compile(r"\[\s*silent\s*\]", re.IGNORECASE)
_WINK_TAG_RE = re.compile(r"\[\s*winks?\s*\]", re.IGNORECASE)
_WINK_ACTION_RE = re.compile(r"\s*(\*[^*\n]{0,40}\bwink(?:s|ing)?\b[^*\n]{0,40}\*|\([^)\n]{0,40}\bwink(?:s|ing)?\b[^)\n]{0,40}\)|;\)|😉)",
                             re.IGNORECASE)

# Keyword fallback when the model forgot its tag. (The old script treated any "!" as "surprised"; that is dropped.)
_KEYWORDS = [
    ("blushing", ["blush", "flustered", "shy", "heart races", "embarrass"]),
    ("seductive", ["desire", "belong only to you", "closer to me", "intimate", "tempt", "whisper"]),
    ("surprised", ["truly?", "unexpected", "astonish", "oh!", "cannot believe", "what?!"]),
    ("sad", ["forgive me", "alas", "sorrow", "lonely", "grief", "ache", "regret", "mourn"]),
    ("angry", ["unacceptable", "warn", "do not test", "furious", "anger", "hostile", "displeased"]),
    ("happy", ["glad", "splendid", "delight", "wonderful", "smile", "joy", "pleased", "happy"]),
    ("relaxed", ["peace", "quiet", "rest", "calm", "tranquil", "gentle", "breathe", "stillness"]),
]


@dataclass
class ParsedReply:
    text: str
    emotion: str = "neutral"
    gestures: List[str] = field(default_factory=list)
    silent: bool = False
    wink: bool = False


def parse_reply(raw: str) -> ParsedReply:
    raw = raw or ""
    silent = bool(_SILENT_RE.search(raw))
    gestures = [m.group(1).lower() for m in _GESTURE_RE.finditer(raw)]
    tags = [m.group(1).lower() for m in _EMOTION_RE.finditer(raw)]
    emotions = [TAG_MAP[t] for t in tags]
    wink = bool(_WINK_TAG_RE.search(raw) or _WINK_ACTION_RE.search(raw) or any(t in FLIRT_TAG_WORDS for t in tags))

    cleaned = _WINK_TAG_RE.sub("", raw)
    cleaned = _WINK_ACTION_RE.sub("", cleaned)                    # the wink is shown, not written
    cleaned = _SILENT_RE.sub("", cleaned)
    cleaned = _GESTURE_RE.sub("", cleaned)
    cleaned = _EMOTION_RE.sub("", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()

    emotion: Optional[str] = emotions[-1] if emotions else None   # the tag at the end of the reply wins
    if emotion is None:
        low = cleaned.lower()
        for name, words in _KEYWORDS:
            if any(w in low for w in words):
                emotion = name
                break
    if emotion is None and wink:
        emotion = "happy"                                         # a wink with a smile
    return ParsedReply(text=cleaned, emotion=emotion or "neutral", gestures=gestures, silent=silent, wink=wink)
