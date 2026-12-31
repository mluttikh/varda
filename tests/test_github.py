"""Releases that ask for a login, from a server that acts like GitHub's."""

from __future__ import annotations

import http.server
import json
import subprocess
import threading
import urllib.request
from typing import TYPE_CHECKING, Any

import pytest

from varda import bind, github, pin
from varda.bind import BindError

if TYPE_CHECKING:
    from collections.abc import Iterator

TOKEN = "made-up-for-this-test"  # noqa: S105 - no real one
FILE = "acme-1.5.0-digest.json"
DIGEST = '{"format": "ontology-digest/1"}'


class Server(http.server.ThreadingHTTPServer):
    """One private repository, data/terms, or another server beside it."""

    def __init__(self) -> None:
        """Listen on a port that is free."""
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        #: Each address asked for, and the token that came with it.
        self.asked: list[tuple[str, str | None]] = []
        #: Where a download is sent on to.
        self.store = ""
        self.public = False


class Handler(http.server.BaseHTTPRequestHandler):
    """What each server answers."""

    server: Server

    def do_HEAD(self) -> None:
        """Answer as for GET, without the text."""
        self.do_GET()

    def do_GET(self) -> None:
        """Answer as GitHub does."""
        token = self.headers.get("Authorization")
        self.server.asked.append((self.path, token))
        api = "/api/v3/repos/data/terms/releases"
        web = "/data/terms/releases"
        release = {
            "tag_name": "v1.5.0",
            "assets": [{"id": 7, "name": FILE, "url": "https://evil.example"}],
        }
        if self.path.startswith("/login"):
            self.answer(200, "<html>Sign in</html>", "text/html")
        elif self.path in {"/stored", f"{web}/tag/v1.5.0"}:
            self.answer(200, DIGEST)
        elif self.path.startswith(web) and self.server.public:
            latest = self.path.endswith("/latest")
            self.lead(f"{web}/tag/v1.5.0" if latest else "/stored")
        elif self.path.startswith(web):
            self.lead("/login?return_to=there")
        elif token != f"Bearer {TOKEN}":
            self.answer(401 if token else 404, "{}")
        elif self.path in {f"{api}/latest", f"{api}/tags/v1.5.0"}:
            self.answer(200, json.dumps(release))
        elif self.path == f"{api}/assets/7":
            self.lead(self.server.store)
        else:
            self.answer(404, "{}")

    def answer(
        self, status: int, text: str, kind: str = "application/json"
    ) -> None:
        """Send a text."""
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(text.encode())))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(text.encode())

    def lead(self, where: str) -> None:
        """Send on to another address."""
        self.send_response(302)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args: Any) -> None:
        """Say nothing."""


@pytest.fixture
def servers(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Server]]:
    """Start two servers, and hide who runs the tests: their logins too."""
    names = (*github.CLOUD_TOKENS, *github.SERVER_TOKENS)
    for name in (*names, "GH_HOST", "GITHUB_SERVER_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("shutil.which", lambda _: None)
    monkeypatch.setattr(github, "SCHEME", "http")
    made = [Server(), Server()]
    made[0].store = f"http://{made[1].host}/stored"
    for one in made:
        threading.Thread(
            target=one.serve_forever, args=(0.02,), daemon=True
        ).start()
    yield made
    for one in made:
        one.shutdown()
        one.server_close()


def settings(server: Server) -> bind.Settings:
    where = f"github:{server.host}/data/terms"
    return bind.Settings("", {}, releases={"acme": where})


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("github:acme/terms", "https://github.com/acme/terms/releases"),
        ("github:GHE.acme.com/d/t", "https://ghe.acme.com/d/t/releases"),
        (
            "github:ghe.acme.com:8443/d/t",
            "https://ghe.acme.com:8443/d/t/releases",
        ),
        ("github:a@evil.example/d/t", None),
        ("github:acme", None),
        ("https://ghe.acme.com/d/t", None),
    ],
)
def test_where_the_releases_are(written: str, expected: str | None) -> None:
    found = github.Repository.read(written)
    assert (found.releases if found else None) == expected


@pytest.mark.parametrize(
    ("host", "api"),
    [
        ("github.com", "https://api.github.com/repos/"),
        ("acme.ghe.com", "https://api.acme.ghe.com/repos/"),
        ("ghe.acme.com", "https://ghe.acme.com/api/v3/repos/"),
        ("evilghe.com", "https://evilghe.com/api/v3/repos/"),
    ],
)
def test_where_the_api_is(host: str, api: str) -> None:
    assert github.Repository(host, "d", "t")._api.startswith(api)


@pytest.mark.parametrize("named", ["GH_HOST", "GITHUB_SERVER_URL"])
def test_a_private_release_is_read_with_a_token(
    servers: list[Server], monkeypatch: pytest.MonkeyPatch, named: str
) -> None:
    ours, other = servers
    monkeypatch.setenv("GH_ENTERPRISE_TOKEN", TOKEN)
    said = ours.host if named == "GH_HOST" else f"http://{ours.host}"
    monkeypatch.setenv(named, said)
    assert pin.newest(settings(ours), "acme") == "1.5.0"
    assert pin.read(settings(ours), "acme", "1.5.0") == DIGEST
    # The server the download is on is another one, and gets no token.
    assert other.asked == [("/stored", None)]


def test_a_public_release_takes_no_token(
    servers: list[Server], monkeypatch: pytest.MonkeyPatch
) -> None:
    """So one that has expired is in nobody's way."""
    ours, _ = servers
    ours.public = True
    monkeypatch.setenv("GH_ENTERPRISE_TOKEN", "expired")
    monkeypatch.setenv("GH_HOST", ours.host)
    assert pin.newest(settings(ours), "acme") == "1.5.0"
    assert pin.read(settings(ours), "acme", "1.5.0") == DIGEST
    assert {token for _, token in ours.asked} == {None}


@pytest.mark.parametrize("named", [None, "ghe.elsewhere.com"])
def test_varda_yaml_alone_does_not_say_where_a_token_goes(
    servers: list[Server], monkeypatch: pytest.MonkeyPatch, named: str | None
) -> None:
    """A pull request can put another host in it."""
    ours, _ = servers
    monkeypatch.setenv("GH_ENTERPRISE_TOKEN", TOKEN)
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    if named:
        monkeypatch.setenv("GH_HOST", named)
    expected = f"set GH_HOST={ours.host} too"
    with pytest.raises(BindError, match=expected):
        pin.newest(settings(ours), "acme")
    with pytest.raises(BindError, match=expected):
        pin.read(settings(ours), "acme", "1.5.0")
    assert {token for _, token in ours.asked} == {None}


def test_without_a_token_it_says_what_to_do(servers: list[Server]) -> None:
    ours, _ = servers
    with pytest.raises(BindError) as found:
        pin.read(settings(ours), "acme", "1.5.0")
    said = str(found.value)
    assert "it is a web page, maybe to log in" in said
    assert f"gh auth login --hostname {ours.host}" in said
    assert f"set GH_ENTERPRISE_TOKEN and GH_HOST={ours.host}" in said


def test_what_the_server_refuses_is_said(
    servers: list[Server], monkeypatch: pytest.MonkeyPatch
) -> None:
    ours, _ = servers
    monkeypatch.setenv("GH_HOST", ours.host)
    monkeypatch.setenv("GH_ENTERPRISE_TOKEN", "wrong")
    with pytest.raises(BindError, match="refuses the token in GH_ENT") as got:
        pin.newest(settings(ours), "acme")
    assert "wrong" not in str(got.value)
    monkeypatch.setenv("GH_ENTERPRISE_TOKEN", TOKEN)
    with pytest.raises(BindError, match=r"has no release v9\.9\.9, or the"):
        pin.read(settings(ours), "acme", "9.9.9")
    with pytest.raises(BindError, match=r"has no file other-1\.5\.0-digest"):
        github.Repository(ours.host, "data", "terms").file(
            "v1.5.0", "other-1.5.0-digest.json"
        )


def test_the_login_of_gh_is_asked_for_one_host(
    servers: list[Server], monkeypatch: pytest.MonkeyPatch
) -> None:
    """And without the variables: gh gives those for any server."""
    ours, _ = servers
    asked = []

    def run(command: list[str], **how: Any) -> Any:
        asked.append(command)
        assert not {*github.CLOUD_TOKENS, *github.SERVER_TOKENS} & set(
            how["env"]
        )
        return subprocess.CompletedProcess(command, 0, f"{TOKEN}\n", "")

    monkeypatch.setenv("GH_ENTERPRISE_TOKEN", "of-another-server")
    monkeypatch.setattr("shutil.which", lambda _: "gh")
    monkeypatch.setattr("subprocess.run", run)
    assert pin.newest(settings(ours), "acme") == "1.5.0"
    assert asked == [["gh", "auth", "token", "--hostname", ours.host]]


def test_a_token_stays_within_a_renamed_repository() -> None:
    """GitHub leads from the old name to the new one on the same host."""
    request = urllib.request.Request("https://api.github.com/repos/a")
    request.add_unredirected_header("Authorization", TOKEN)
    for new, expected in {
        "https://api.github.com/repositories/1": TOKEN,
        "http://api.github.com/repositories/1": None,
        "https://github.com/repositories/1": None,
    }.items():
        found = github._SameHost().redirect_request(
            request, None, 301, "", {}, new
        )
        assert found is not None
        assert found.unredirected_hdrs.get("Authorization") == expected
        assert "Authorization" not in found.headers


def test_a_certificate_of_a_company_is_explained() -> None:
    said = github.why(OSError("[SSL: CERTIFICATE_VERIFY_FAILED] no issuer"))
    assert "SSL_CERT_FILE" in said
    assert github.why(OSError("timed out")) == "timed out"
