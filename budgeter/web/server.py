"""A small local HTTP server: JSON API plus static files. Standard library only.

Security model (this app holds your finances, and any web page you visit can send requests to localhost):
  * binds to 127.0.0.1 only;
  * every request's Host header must be the local address (blocks DNS rebinding);
  * every /api call needs a random per-launch token in a custom header, which another site cannot read or send;
  * no CORS headers are ever sent; POSTs must be JSON (or a raw CSV upload) and, if the browser sends an
    Origin, it must be this server;
  * a strict Content-Security-Policy: scripts and styles only from this server, no inline code.
"""
from __future__ import annotations

import json
import mimetypes
import secrets
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .api import MAX_UPLOAD, ApiError, App

STATIC = Path(__file__).parent / "static"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

GET_ROUTES = {
    "/api/meta": "meta", "/api/dashboard": "dashboard", "/api/overview": "overview", "/api/transactions": "transactions",
    "/api/review": "review", "/api/review/group": "review_group", "/api/imports": "imports", "/api/import/preview": "import_preview",
}
POST_ROUTES = {
    "/api/transactions/category": "set_category", "/api/review/resolve": "review_resolve", "/api/undo": "undo",
    "/api/import/commit": "import_commit", "/api/import/draft": "import_draft", "/api/import/profile": "import_save_profile",
}
UPLOAD_ROUTE = "/api/import/upload"


class Handler(BaseHTTPRequestHandler):
    server_version = "Budgeter"
    protocol_version = "HTTP/1.1"

    app: App
    port: int

    # ---------------------------------------------------------------- plumbing
    def log_message(self, fmt, *args):          # keep the terminal quiet; errors are shown by the page
        pass

    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload: dict):
        self._send(status, json.dumps(payload, default=str).encode("utf-8"), "application/json; charset=utf-8")

    def _fail(self, status: int, message: str):
        self._json(status, {"error": message})

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in {f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}"}

    def _authorised(self) -> bool:
        sent = self.headers.get("X-Budgeter-Token") or ""
        return secrets.compare_digest(sent.encode(), self.app.token.encode())

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        if not self._host_ok():
            return self._fail(403, "Unexpected Host header.")
        url = urllib.parse.urlsplit(self.path)
        if url.path.startswith("/api/"):
            return self._api("GET", url, b"")
        self._static(url.path)

    do_HEAD = do_GET

    def _static(self, path: str):
        name = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (STATIC / name).resolve()
        if STATIC.resolve() not in target.parents or not target.is_file():
            return self._fail(404, "Not found.")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype)

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        if not self._host_ok():
            return self._fail(403, "Unexpected Host header.")
        url = urllib.parse.urlsplit(self.path)
        if not url.path.startswith("/api/"):
            return self._fail(404, "Not found.")
        origin = self.headers.get("Origin")
        if origin and origin not in {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"}:
            return self._fail(403, "Cross-site request refused.")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._fail(411, "Content-Length is required.")
        if length < 0 or length > MAX_UPLOAD + 1024:
            return self._fail(413, "That request is too large.")
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        want = "text/csv" if url.path == UPLOAD_ROUTE else "application/json"
        if ctype != want:
            return self._fail(415, f"Content-Type must be {want}.")
        body = self.rfile.read(length)
        self._api("POST", url, body)

    # ---------------------------------------------------------------- API
    def _api(self, method: str, url, raw: bytes):
        if not self._authorised():
            return self._fail(403, "Missing or wrong token. Open the link printed in your terminal.")
        q = urllib.parse.parse_qs(url.query, keep_blank_values=False)
        routes = GET_ROUTES if method == "GET" else POST_ROUTES
        name = routes.get(url.path) or ("import_upload" if (method == "POST" and url.path == UPLOAD_ROUTE) else None)
        if name is None:
            return self._fail(404, "Unknown endpoint.")
        body = raw
        if method == "POST" and url.path != UPLOAD_ROUTE:
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                return self._fail(400, "The request body is not valid JSON.")
            if not isinstance(body, dict):
                return self._fail(400, "The request body must be a JSON object.")
        try:
            conn = self.app.conn()
            try:
                with self.app.lock if name in ("undo", "set_category", "review_resolve", "import_commit") else _NoLock():
                    result = getattr(self.app, name)(conn, q, body)
            finally:
                conn.close()
        except ApiError as e:
            return self._fail(e.status, e.message)
        except Exception as e:                                   # never leak a traceback to the page
            print(f"[budgeter] {type(e).__name__} in {url.path}: {e}", file=sys.stderr)
            return self._fail(500, "Something went wrong on the server. The terminal has the details.")
        self._json(200, result)


class QuietServer(ThreadingHTTPServer):
    """Browsers abort requests all the time (navigating away, closing a tab). That is not an error worth printing."""
    daemon_threads = True

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class _NoLock:
    def __enter__(self): return self
    def __exit__(self, *a): return False


def make_server(home, port: int = 8765, token: str | None = None, search: int = 20):
    app = App(home, token)
    app.ensure_ready()
    last = None
    for p in range(port, port + search):
        try:
            handler = type("BoundHandler", (Handler,), {"app": app, "port": p})
            return QuietServer(("127.0.0.1", p), handler), app, p
        except OSError as e:
            last = e
    raise OSError(f"No free port between {port} and {port + search - 1}: {last}")


def serve(home, port: int = 8765, open_browser: bool = True):
    srv, app, p = make_server(home, port)
    url = f"http://127.0.0.1:{p}/#t={app.token}"
    print(f"Budgeter is running. Open this link (it contains a private key for this session):\n\n  {url}\n\nPress Ctrl+C to stop.")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        srv.server_close()
