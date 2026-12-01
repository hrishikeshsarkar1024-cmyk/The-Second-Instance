"""Local actions: open apps, web search, YouTube, memory file. Everything user-controlled is validated."""
import re
import subprocess
import sys
import urllib.parse
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

import requests

_SAFE_APP = re.compile(r"^[\w][\w .\-]{0,39}$")


def app_target(name: str, aliases: Dict[str, str]) -> Optional[str]:
    """Spoken app name -> what to launch, or None if it is not a plain application name.
    The text goes to the Windows shell, so only plain names are allowed (no & | > < ^ % quotes ...)."""
    name = (name or "").lower().strip()
    target = aliases.get(name, name)
    return target if _SAFE_APP.match(target) else None


def refuse_app_reply(name: str) -> str:
    return f"I will not reach for '{(name or '').lower().strip()}', my Love... it does not look like an application name."


def launch_app(target: str) -> bool:
    """Start an already validated target (see app_target). False if it could not be started."""
    if not _SAFE_APP.match(target or ""):
        return False
    try:
        if sys.platform.startswith("win"):
            subprocess.Popen(["cmd", "/c", "start", "", target])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", target])
        else:
            subprocess.Popen([target])
        return True
    except Exception:
        return False


def open_application(name: str, aliases: Dict[str, str]) -> str:
    """Validate, launch right away and return what she says about it."""
    target = app_target(name, aliases)
    if target is None:
        return refuse_app_reply(name)
    name = (name or "").lower().strip()
    return f"I have opened {name} for you, my Love..." if launch_app(target) else \
        f"I could not reach the shores of {name} on your system."


def web_search(query: str, max_results: int = 3) -> str:
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS
        results = DDGS().text(query, max_results=max_results)
        if not results:
            return "No relevant information could be found across the tides."
        return " ".join(r.get("body", "") for r in results)
    except Exception as e:
        return f"The connection to the data streams was disrupted: {e}"


def play_song(song: str) -> str:
    """Opens the first YouTube result (what pywhatkit.playonyt did, without pulling in pywhatkit)."""
    q = urllib.parse.quote_plus(song)
    try:
        html = requests.get(f"https://www.youtube.com/results?search_query={q}",
                            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}, timeout=10).text
        m = re.search(r'"videoId":"([\w-]{11})"', html)
        webbrowser.open(f"https://www.youtube.com/watch?v={m.group(1)}" if m
                        else f"https://www.youtube.com/results?search_query={q}")
        return f"I have attuned the shores to play {song} for you, Darling..."
    except Exception as e:
        return f"The frequencies were disrupted while trying to play the melody: {e}"


def open_gmail_search(context: str) -> None:
    webbrowser.open(f"https://mail.google.com/mail/u/0/#search/{urllib.parse.quote(context)}")


def append_memory(blueprint_path: Path, fact: str) -> bool:
    fact = re.sub(r"^\s*(please\s+)?remember( that)?\s*", "", fact.strip(), flags=re.I) or fact.strip()
    try:
        with open(blueprint_path, "a", encoding="utf-8") as f:
            f.write(f"\n* [Learned Memory - {datetime.now():%Y-%m-%d}]: {fact}")
        return True
    except Exception as e:
        print(f"[memory] failed: {e}")
        return False
