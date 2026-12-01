"""Screen access: capture, active window, privacy filter, change detection, optional OCR."""
import base64
import io
import sys
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image

IS_WINDOWS = sys.platform.startswith("win")

if IS_WINDOWS:  # make cursor coordinates and capture coordinates use the same (physical) pixels
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# --------------------------------------------------------------------------- active window
def get_active_window() -> Tuple[str, str]:
    """(window title, process name). Empty strings where unsupported."""
    if not IS_WINDOWS:
        return "", ""
    try:
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        proc = ""
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)       # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            size = wintypes.DWORD(1024)
            pbuf = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(size)):
                proc = pbuf.value.replace("\\", "/").split("/")[-1]
            kernel32.CloseHandle(h)
        return title, proc
    except Exception:
        return "", ""


def _cursor_pos() -> Optional[Tuple[int, int]]:
    if not IS_WINDOWS:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        pt = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y
    except Exception:
        return None


# --------------------------------------------------------------------------- privacy
def is_blocked(title: str, process: str, blocklist: List[str]) -> Optional[str]:
    hay = f"{title} {process}".lower()
    for term in blocklist:
        if term and term.lower() in hay:
            return term
    return None


# --------------------------------------------------------------------------- image helpers
def shrink(img: Image.Image, max_side: int) -> Image.Image:
    w, h = img.size
    scale = max_side / max(w, h)
    if scale >= 1:
        return img
    return img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)


def to_jpeg(img: Image.Image, quality: int = 80) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def signature(img: Image.Image) -> np.ndarray:
    """Tiny grayscale thumbnail used to tell whether the screen changed."""
    return np.asarray(img.convert("L").resize((48, 27), Image.BILINEAR), dtype=np.float32)


def change_amount(a: Optional[np.ndarray], b: Optional[np.ndarray]) -> float:
    """Fraction (0..1) of thumbnail pixels that differ noticeably."""
    if a is None or b is None or a.shape != b.shape:
        return 1.0
    return float((np.abs(a - b) > 24).mean())


# --------------------------------------------------------------------------- capture
@dataclass
class Snapshot:
    image: Image.Image
    jpeg: bytes
    title: str
    process: str
    taken_at: float = field(default_factory=time.time)
    ocr_text: str = ""


class ScreenGrabber:
    def __init__(self, monitor="cursor", max_side=1280, jpeg_quality=80):
        self.monitor = monitor
        self.max_side = int(max_side)
        self.jpeg_quality = int(jpeg_quality)

    def _pick(self, sct):
        mons = sct.monitors                      # [0] = all screens, [1..] = individual
        mode = self.monitor
        if isinstance(mode, int) and 0 < mode < len(mons):
            return mons[mode]
        if mode == "all":
            return mons[0]
        if mode == "cursor":
            pos = _cursor_pos()
            if pos:
                for m in mons[1:]:
                    if m["left"] <= pos[0] < m["left"] + m["width"] and m["top"] <= pos[1] < m["top"] + m["height"]:
                        return m
        return mons[1] if len(mons) > 1 else mons[0]

    def raw(self) -> Image.Image:
        import mss
        with mss.mss() as sct:
            shot = sct.grab(self._pick(sct))
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def snapshot(self) -> Snapshot:
        title, proc = get_active_window()
        img = shrink(self.raw(), self.max_side)
        return Snapshot(img, to_jpeg(img, self.jpeg_quality), title, proc)


# --------------------------------------------------------------------------- OCR (optional fallback)
class Ocr:
    def __init__(self):
        self._engine = None
        self._failed = False

    @property
    def available(self) -> bool:
        if self._failed:
            return False
        if self._engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
                self._engine = RapidOCR()
            except Exception:
                self._failed = True
                return False
        return True

    def read(self, img: Image.Image, limit: int = 3500) -> str:
        if not self.available:
            return ""
        try:
            result, _ = self._engine(np.asarray(img.convert("RGB")))
        except Exception:
            return ""
        lines = [r[1] for r in (result or []) if len(r) > 1 and r[1].strip()]
        return "\n".join(lines)[:limit]


# --------------------------------------------------------------------------- prompt text
def build_context_text(title: str, process: str, description: str = "", ocr_text: str = "",
                       clipboard: str = "", max_ocr: int = 2500) -> str:
    parts = ["[SCREEN CONTEXT - what you can currently see on the user's screen]"]
    if title or process:
        parts.append(f"Active window: \"{title}\"" + (f" ({process})" if process else ""))
    if description:
        parts.append(f"What is visible: {description.strip()}")
    if ocr_text:
        parts.append("Text read from the screen:\n" + ocr_text.strip()[:max_ocr])
    if clipboard:
        parts.append("Clipboard contents:\n" + clipboard.strip()[:max_ocr])
    parts.append("[END SCREEN CONTEXT] Answer as Shorekeeper, in character, using only what is shown. "
                 "If something is unreadable or not shown, say so rather than guessing.")
    return "\n".join(parts)
