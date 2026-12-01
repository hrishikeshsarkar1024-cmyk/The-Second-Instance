"""Phone link: a small web page on your Wi-Fi. The phone's own keyboard dictation turns speech into text and the page
sends that text here. Every API call needs the secret token from the QR code. Her voice stays on the desktop."""
import hmac
import json
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PAGE = Path(__file__).resolve().parent / "phone_page.html"
BUTTERFLY = Path(__file__).resolve().parent / "phone_butterfly.webp"   # her butterfly, cut out of your video (21 wing frames)
FLOWER = Path(__file__).resolve().parent / "phone_flower.webp"         # the violet lily she sits on, from the same video
MAX_BODY = 16 * 1024
MAX_TEXT = 2000


def lan_ip() -> str:
    """Best guess of this PC's address on the local network (no packet is actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class PhoneLink:
    def __init__(self, cfg, brain):
        self.cfg, self.brain = cfg, brain
        self.port = int(cfg.get("phone.port", 47317))
        self.server = None
        if not cfg.get("phone_token"):
            cfg.set_runtime("phone_token", secrets.token_urlsafe(16))      # 22 chars, 128 bits

    @property
    def token(self) -> str:
        return self.cfg.get("phone_token", "")

    @property
    def url(self) -> str:
        host = self.cfg.get("phone.host") or lan_ip()
        return f"http://{host}:{self.port}/#k={self.token}"

    def reset_token(self) -> str:
        self.cfg.set_runtime("phone_token", secrets.token_urlsafe(16))
        return self.url

    def start(self) -> None:
        link = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "Shorekeeper"

            def log_message(self, *a):                 # keep the console quiet
                pass

            def _send(self, code, body, ctype="application/json", cache=False):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)

            def _authed(self) -> bool:
                given = self.headers.get("X-Token", "")
                return bool(link.token) and hmac.compare_digest(given.encode(), link.token.encode())

            def do_GET(self):
                u = urlparse(self.path)
                if u.path in ("/", "/index.html"):
                    return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                if u.path == "/butterfly.webp" and BUTTERFLY.exists():
                    return self._send(200, BUTTERFLY.read_bytes(), "image/webp", cache=True)
                if u.path == "/flower.webp" and FLOWER.exists():
                    return self._send(200, FLOWER.read_bytes(), "image/webp", cache=True)
                if u.path == "/manifest.json":
                    return self._send(200, {"name": "Shorekeeper", "short_name": "Shorekeeper", "display": "standalone",
                                            "start_url": "/", "background_color": "#070b14", "theme_color": "#070b14"})
                if u.path == "/api/messages":
                    if not self._authed():
                        return self._send(401, {"error": "bad token"})
                    since = int((parse_qs(u.query).get("since") or ["0"])[0] or 0)
                    return self._send(200, link.brain.phone_snapshot(since))
                return self._send(404, {"error": "not found"})

            def do_POST(self):
                if not self._authed():
                    return self._send(401, {"error": "bad token"})
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_BODY:
                    return self._send(413, {"error": "too large"})
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    return self._send(400, {"error": "bad json"})
                path = urlparse(self.path).path
                if path == "/api/say":
                    text = str(body.get("text", "")).strip()
                    if not text:
                        return self._send(400, {"error": "empty"})
                    if len(text) > MAX_TEXT:
                        return self._send(413, {"error": "message too long"})
                    ok = link.brain.submit(text, source="phone")
                    return self._send(200 if ok else 409, {"ok": ok} if ok else {"error": "She is still speaking..."})
                if path == "/api/look":
                    ok = link.brain.submit("Look at my screen and tell me what you think.", force_screen=True, source="phone")
                    return self._send(200 if ok else 409, {"ok": ok})
                return self._send(404, {"error": "not found"})

        self.server = ThreadingHTTPServer((self.cfg.get("phone.bind", "0.0.0.0"), self.port), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True, name="phone").start()

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()
