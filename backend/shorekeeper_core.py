"""Shorekeeper backend. Normally started by the Electron app; can also be run by hand: python backend/shorekeeper_core.py"""
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge import Bridge
from brain import Brain
from colab import ColabClient
from config import Config
from phone import PhoneLink
import screen as scr


def main() -> None:
    cfg = Config()
    bridge = Bridge(int(cfg.get("ws_port")), int(cfg.get("ui_port")))
    v = cfg.get("vision", {})
    brain = Brain(cfg, bridge,
                  ColabClient(cfg.get("colab_api_url"), cfg.get("api_key")),
                  scr.ScreenGrabber(v.get("monitor", "cursor"), v.get("max_side", 1280), v.get("jpeg_quality", 80)),
                  scr.Ocr())
    if cfg.get("phone.enabled", True):
        try:
            phone = PhoneLink(cfg, brain)
            phone.start()
            brain.phone_url = phone.url
            brain.on_phone_reset = phone.reset_token
            print(f"[core] phone link: {phone.url}", flush=True)
        except OSError as e:
            print(f"[core] phone link disabled: {e}", flush=True)
    bridge.on_message = brain.on_ui_message
    bridge.on_connect = brain.send_state
    bridge.start()
    print(f"[core] backend ready on ws://127.0.0.1:{cfg.get('ws_port')}", flush=True)

    threading.Thread(target=brain.watch_loop, daemon=True, name="watch").start()
    threading.Thread(target=brain.life_loop, daemon=True, name="life").start()

    if brain.ai.can_think:                    # a cloud LLM and/or Colab is set up: check, then she greets you
        def hello():
            print(f"[core] {brain.ai.summary()}", flush=True)
            if brain.colab.configured:
                try:
                    brain.colab.health()
                except Exception as e:
                    cloud_ok = brain.ai.llm.usable
                    brain.chat("system", f"[Colab] {e}" + (" She can still talk: the cloud services come first." if cloud_ok else ""))
                    if not cloud_ok:
                        return
            brain.submit_canned("I am right here... Call out to me when you need me.", style="casual")
        threading.Thread(target=hello, daemon=True).start()
    try:
        while brain.running:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    time.sleep(1.5)   # let the farewell reach the UI


if __name__ == "__main__":
    main()
