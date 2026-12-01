"""Local WebSocket server the Electron UI connects to. 127.0.0.1 only, Origin-checked."""
import asyncio
import json
import threading
from typing import Callable, Optional


class Bridge:
    def __init__(self, port: int, ui_port: int):
        self.port = port
        # A web page in your normal browser can open ws://127.0.0.1 too; the Origin check keeps it out.
        self.origins = [f"http://127.0.0.1:{ui_port}", f"http://localhost:{ui_port}", None]
        self.on_message: Optional[Callable[[dict], None]] = None
        self.on_connect: Optional[Callable[[], None]] = None
        self._clients = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ready = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="bridge").start()
        if not self._ready.wait(10):
            raise RuntimeError(f"WebSocket server did not start on port {self.port} (is it already in use?)")

    def _run(self) -> None:
        import websockets
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop

        async def handler(ws, *_):
            self._clients.add(ws)
            try:
                if self.on_connect:
                    loop.run_in_executor(None, self.on_connect)
                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue
                    if self.on_message and isinstance(msg, dict):
                        loop.run_in_executor(None, self.on_message, msg)
            finally:
                self._clients.discard(ws)

        async def main():
            await websockets.serve(handler, "127.0.0.1", self.port, origins=self.origins, max_size=2 ** 22)
            self._ready.set()

        loop.run_until_complete(main())
        loop.run_forever()

    def send(self, msg: dict) -> None:
        if not self._loop:
            return
        data = json.dumps(msg)

        async def broadcast():
            for ws in list(self._clients):
                try:
                    await ws.send(data)
                except Exception:
                    self._clients.discard(ws)
        asyncio.run_coroutine_threadsafe(broadcast(), self._loop)
