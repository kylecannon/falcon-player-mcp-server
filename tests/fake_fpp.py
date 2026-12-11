"""A fake FPP for tests.

Answers each route from one file under fixtures/replies/, named
METHOD__path with slashes turned into underscores, for example
GET__api_fppd_status.json. Later tests add a file per route; this module
does not change. A route whose reply is plain text, such as a log file, is
a .txt file instead. Every request received is logged in `requests`.
"""

from __future__ import annotations

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

REPLIES = Path(__file__).parent / "fixtures" / "replies"


def route_file(method: str, path: str) -> str:
    return f"{method}__{path.strip('/').replace('/', '_')}.json"


class FakeFpp:
    def __init__(self, replies_dir: Path = REPLIES):
        self.replies_dir = replies_dir
        self.requests: list[tuple[str, str]] = []
        self.overrides: dict[str, object] = {}
        self.hang_seconds = 0.0
        self.redirect_to: str | None = None
        self.refuse: dict[str, int] = {}  # path -> HTTP status, such as 401 when a UI password is on
        self.authorizations: list[str | None] = []
        self.password: str | None = None  # set to turn FPP's UI password on
        self._server: ThreadingHTTPServer | None = None

    def set_reply(self, method: str, path: str, body: object) -> None:
        self.overrides[route_file(method, path)] = body

    def _authorized(self, headers) -> bool:
        """Basic auth as FPP does it: users admin and fpp share one password."""
        try:
            kind, token = (headers.get("Authorization") or "").split(" ", 1)
            user, _, password = base64.b64decode(token).decode().partition(":")
        except ValueError:
            return False
        return kind == "Basic" and user in ("admin", "fpp") and password == self.password

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self) -> None:
                path = unquote(self.path.split("?")[0])
                fake.requests.append((self.command, self.path))
                fake.authorizations.append(self.headers.get("Authorization"))
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                if fake.password is not None and not fake._authorized(self.headers):
                    body = b'{"status":"ERROR","message":"Unauthorized"}'
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", 'Basic realm="Falcon Player"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if fake.hang_seconds:
                    time.sleep(fake.hang_seconds)
                if fake.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", fake.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                ctype = "application/json"
                if path in fake.refuse:
                    body, status = b'{"status":"ERROR"}', fake.refuse[path]
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                name = route_file(self.command, path)
                text_file = fake.replies_dir / (name.removesuffix(".json") + ".txt")
                if name in fake.overrides:
                    reply = fake.overrides[name]
                    body, status = (reply if isinstance(reply, str) else json.dumps(reply)).encode(), 200
                    if isinstance(reply, str):
                        ctype = "text/plain"
                elif (fake.replies_dir / name).exists():
                    body, status = (fake.replies_dir / name).read_bytes(), 200
                elif text_file.exists():
                    body, status, ctype = text_file.read_bytes(), 200, "text/plain"
                else:
                    body, status = b'{"status":"ERROR","message":"not found"}', 404
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            do_GET = do_POST = do_DELETE = do_PUT = _serve

            def log_message(self, *args) -> None:
                pass

        return Handler

    def start(self) -> str:
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        host, port = self._server.server_address
        return f"{host}:{port}"

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
