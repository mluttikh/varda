"""``varda edit``: the editor, served to this computer's browser only.

It writes files, so it answers to nobody else: it listens on the loopback
address, refuses a request made under another host name, and wants a token
that only its own page has. A page of another site can reach a local port,
and without these it could change a project.
"""

from __future__ import annotations

import json
import mimetypes
import pathlib
import secrets
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from varda import api

from . import beside, questions, site
from .editor import Editor

STATIC = pathlib.Path(__file__).parent / "static"
HOST = "127.0.0.1"
#: More than any table file, and little enough to read at once.
LARGEST = 2_000_000


class Handler(BaseHTTPRequestHandler):
    """Answers the editor's page."""

    server: Server
    server_version = "varda"
    sys_version = ""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Say nothing: a line per keystroke is no use to anybody."""

    def _allowed(self) -> bool:
        port = self.server.server_address[1]
        hosts = {f"{HOST}:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin is None or origin in {f"http://{h}" for h in hosts}
        )

    def _trusted(self) -> bool:
        given = self.headers.get("X-Varda-Token") or ""
        return secrets.compare_digest(given, self.server.token)

    def do_GET(self) -> None:
        """Serve the page, what it needs, and the site as it is now."""
        url = urlsplit(self.path)
        if not self._allowed():
            self._say(HTTPStatus.FORBIDDEN, "this address is not the editor's")
        elif url.path == "/":
            page = site.editor(token=self.server.token)
            self._send(page.encode(), "text/html; charset=utf-8")
        elif url.path == "/site.css":
            self._file("site.css", site.styles().encode())
        elif url.path == "/theme.js":
            self._file("theme.js", site.theme().encode())
        elif url.path in {"/edit.css", "/edit.js", "/palette.js", "/tryout.js"}:
            self._file(url.path[1:], (STATIC / url.path[1:]).read_bytes())
        elif url.path == "/bindings.json":
            self._manifest()
        elif url.path.startswith("/site/"):
            self._site(url.path.removeprefix("/site/") or "index.html")
        elif url.path.startswith("/api/") and self._trusted():
            query = parse_qs(url.query)
            self._answer(url.path, {k: v[0] for k, v in query.items()})
        else:
            self._say(HTTPStatus.NOT_FOUND, "there is nothing here")

    def do_POST(self) -> None:
        """Preview or save a file."""
        length = int(self.headers.get("Content-Length") or 0)
        if not self._allowed() or not self._trusted() or length > LARGEST:
            self._say(HTTPStatus.FORBIDDEN, "this request is not the editor's")
            return
        try:
            body = json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            self._say(HTTPStatus.BAD_REQUEST, "this is not JSON")
            return
        self._answer(urlsplit(self.path).path, body)

    def _answer(self, path: str, given: dict[str, Any]) -> None:
        """Answer one question of the page's, or say why not."""
        self._json(
            *questions.answer(self.server.editor, self.command, path, given)
        )

    def _manifest(self) -> None:
        """Give the vocabulary's editor what is bound here, and the way in."""
        try:
            text = self.server.editor.manifest()
        except Exception as exc:  # noqa: BLE001 - half-written files
            self._say(HTTPStatus.CONFLICT, f"there is no manifest: {exc}")
            return
        kind = "application/json; charset=utf-8"
        self._send(text.encode(), kind, links=beside.OFFERS)

    def _site(self, rel: str) -> None:
        files = site.build(api.load(self.server.editor.root))
        if rel in files:
            self._file(rel, files[rel].encode())
        else:
            self._say(HTTPStatus.NOT_FOUND, "there is no such page")

    def _file(self, name: str, content: bytes) -> None:
        kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
        self._send(content, f"{kind}; charset=utf-8")

    def _say(self, status: HTTPStatus, message: str) -> None:
        self._json(status, {"error": message})

    def _json(self, status: HTTPStatus, data: Any) -> None:
        text = json.dumps(data, ensure_ascii=False)
        self._send(text.encode(), "application/json; charset=utf-8", status)

    def _send(
        self,
        content: bytes,
        kind: str,
        status: HTTPStatus = HTTPStatus.OK,
        *,
        links: str = "",
    ) -> None:
        self.send_response(status)
        if links:
            self.send_header("Link-Template", links)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        self.wfile.write(content)


class Preview(Handler):
    """Shows the site, made again from the files each time a page is asked."""

    def do_GET(self) -> None:
        """Serve one page, or what a page needs."""
        rel = unquote(urlsplit(self.path).path).lstrip("/") or "index.html"
        rel = f"{rel}index.html" if rel.endswith("/") else rel
        if not self._allowed():
            self._say(HTTPStatus.FORBIDDEN, "this address is not varda's")
            return
        try:
            files = self.server.site(fresh=rel.endswith(".html"))
        except Exception as exc:  # noqa: BLE001 - said on the page instead
            text = f"The site can't be made: {exc}\nRun varda check."
            status = HTTPStatus.INTERNAL_SERVER_ERROR
            self._send(text.encode(), "text/plain; charset=utf-8", status)
            return
        if rel in files:
            self._file(rel, files[rel].encode())
        else:
            self._say(HTTPStatus.NOT_FOUND, "there is no such page")

    def do_POST(self) -> None:
        """Refuse: there is nothing to change here."""
        self._say(HTTPStatus.FORBIDDEN, "this only shows the site")


class Server(ThreadingHTTPServer):
    """The editor's server, for one project."""

    daemon_threads = True
    #: A page asks for all its files at once; five, as usual, refuses some.
    request_queue_size = 128

    def __init__(
        self,
        root: pathlib.Path,
        port: int,
        handler: type[Handler] = Handler,
    ) -> None:
        """Listen on this computer's own address."""
        super().__init__((HOST, port), handler)
        self.editor = Editor(root)
        self.token = secrets.token_urlsafe(24)
        self._made: dict[str, str] = {}

    def site(self, *, fresh: bool) -> dict[str, str]:
        """Make the site from the files as they are, or give the last one."""
        if fresh or not self._made:
            self._made = dict(site.build(api.load(self.editor.root)))
        return self._made

    @property
    def address(self) -> str:
        """Where the browser finds it."""
        return f"http://{HOST}:{self.server_address[1]}/"


def serve(root: pathlib.Path, *, port: int, browser: bool) -> None:
    """Serve the editor until somebody presses Ctrl-C."""
    _run(Server(root, port), f"editing {root}", browser=browser)


def preview(root: pathlib.Path, *, port: int, browser: bool) -> None:
    """Show the site until somebody presses Ctrl-C."""
    server = Server(root, port, Preview)
    _run(server, f"the website of {root} is", browser=browser)


def _run(server: Server, what: str, *, browser: bool) -> None:
    print(f"{what} at {server.address}  (Ctrl-C to stop)", flush=True)
    if browser:
        webbrowser.open(server.address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    finally:
        server.server_close()
