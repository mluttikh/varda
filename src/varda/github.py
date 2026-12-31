"""The releases of a repository on GitHub that asks for a login.

``github.com`` or a server of a company's own, GitHub Enterprise. Anybody can
read a public release at its address, and :mod:`varda.pin` tries that first.
Any other takes a token and GitHub's API, which is what this module is for.

A token goes to nobody but the host it is of. ``varda.yaml`` names the host,
and a pull request can change that file, so on its own it is not believed for
a company's server: the environment has to name the same host. And a download
may be sent on to another server, which gets no token.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlsplit

from .bind import BindError

if TYPE_CHECKING:
    from collections.abc import Mapping

#: How long to wait for a server before giving up, in seconds.
TIMEOUT = 30

SCHEME = "https"
HOME = "github.com"
#: The variables with a token, as GitHub's own ``gh`` has them: for
#: ``github.com`` and ``ghe.com``, and for a company's own server.
CLOUD_TOKENS = ("GH_TOKEN", "GITHUB_TOKEN")
SERVER_TOKENS = ("GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")

_WRITTEN = re.compile(
    r"github:(?:([\w-]+(?:\.[\w-]+)*(?::\d+)?)/)?([\w.-]+)/([\w.-]+)"
)
_REFUSED = 401


class ClosedError(BindError):
    """It isn't there, or it is and asks for a login: GitHub won't say."""


@dataclass(frozen=True)
class Repository:
    """Where a vocabulary's releases are."""

    host: str
    owner: str
    name: str

    @classmethod
    def read(cls, written: str) -> Repository | None:
        """Read ``github:OWNER/REPO`` or ``github:HOST/OWNER/REPO``."""
        found = _WRITTEN.fullmatch(written)
        if found is None:
            return None
        return cls((found[1] or HOME).lower(), found[2], found[3])

    @property
    def releases(self) -> str:
        """Give the page with its releases."""
        return f"{SCHEME}://{self.host}/{self.owner}/{self.name}/releases"

    @property
    def cloud(self) -> bool:
        """Say whether GitHub runs the host, and not a company itself."""
        return self.host == HOME or self.host.endswith(".ghe.com")

    @property
    def _api(self) -> str:
        at = f"api.{self.host}" if self.cloud else f"{self.host}/api/v3"
        return f"{SCHEME}://{at}/repos/{self.owner}/{self.name}/releases"

    def newest(self) -> str:
        """Ask for the tag of the newest release, with a token."""
        return str(self._ask("latest", "a release")["tag_name"])

    def file(self, tag: str, name: str) -> str:
        """Read a file of a release, with a token."""
        found = self._ask(f"tags/{quote(tag)}", f"a release {tag}")
        for one in found["assets"]:
            if one["name"] == name:
                # By its number: an address in an answer is not followed.
                where = f"{self._api}/assets/{int(one['id'])}"
                what = f"{name} in release {tag}"
                return self._read(where, "application/octet-stream", what)
        msg = f"release {tag} of {self} has no file {name}"
        raise BindError(msg)

    def __str__(self) -> str:
        """Name it as ``gh`` does."""
        return f"{self.host}/{self.owner}/{self.name}"

    def _ask(self, path: str, what: str) -> Any:
        text = self._read(
            f"{self._api}/{path}", "application/vnd.github+json", what
        )
        return json.loads(text)

    def _read(self, address: str, accept: str, what: str) -> str:
        token, where = self.token()
        request = urllib.request.Request(  # noqa: S310 - always https
            address, headers={"Accept": accept}
        )
        # Unredirected, as urllib sends any other header on to wherever an
        # answer leads: a download is often on another server.
        request.add_unredirected_header("Authorization", f"Bearer {token}")
        try:
            with _reach(request, timeout=TIMEOUT) as answer:
                body: bytes = answer.read()
        except urllib.error.HTTPError as exc:
            if exc.code == _REFUSED:
                msg = f"{self.host} refuses the token {where}"
            else:
                msg = (
                    f"{self} has no {what.removeprefix('a ')}, or the token "
                    f"{where} may not read it ({exc.code} {exc.reason})"
                )
            raise BindError(msg) from None
        except OSError as exc:
            msg = f"could not read {address}: {why(exc)}"
            raise BindError(msg) from None
        return body.decode("utf-8")

    # --- the token ---------------------------------------------------------

    def token(self) -> tuple[str, str]:
        """Find a token for the host, and say where it is from.

        From the environment, or from ``gh`` if somebody logged in with it.
        Raises :class:`ClosedError` if there is none, with what to do.
        """
        names = CLOUD_TOKENS if self.cloud else SERVER_TOKENS
        given = next((n for n in names if _given(n)), None)
        if given and (self.cloud or self._trusted(os.environ)):
            return _given(given), f"in {given}"
        if found := self._logged_in():
            return found, "of gh auth login"
        if given:
            msg = (
                f"{given} is not sent to {self.host}, as only varda.yaml "
                f"names that host; set GH_HOST={self.host} too"
            )
        else:
            also = "" if self.cloud else f" and GH_HOST={self.host}"
            msg = (
                f"if {self} asks for a login, run gh auth login --hostname "
                f"{self.host}, or set {names[0]}{also}"
            )
        raise ClosedError(msg)

    def _trusted(self, environment: Mapping[str, str]) -> bool:
        """Say whether the environment names the host too.

        ``GH_HOST`` is somebody's own, and GitHub Actions says in
        ``GITHUB_SERVER_URL`` which server it is of.
        """
        server = urlsplit(environment.get("GITHUB_SERVER_URL", "")).netloc
        named = environment.get("GH_HOST", "").strip()
        return self.host in {named.lower(), server.lower()}

    def _logged_in(self) -> str:
        """Ask ``gh`` for the token of a login on the host, or ``""``."""
        program = shutil.which("gh")
        if program is None:
            return ""
        # Without the tokens in the environment: gh would give one of those
        # for any server, and not that of a login.
        hidden = {*CLOUD_TOKENS, *SERVER_TOKENS}
        try:
            found = subprocess.run(  # noqa: S603 - our own arguments
                [program, "auth", "token", "--hostname", self.host],
                env={k: v for k, v in os.environ.items() if k not in hidden},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                timeout=TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return "" if found.returncode else found.stdout.strip()


class _SameHost(urllib.request.HTTPRedirectHandler):
    """Send the token on only within one host, as for a renamed repository."""

    def redirect_request(  # noqa: PLR0913, PLR0917 - as urllib calls it
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        token = req.unredirected_hdrs.get("Authorization")
        if new is not None and token:
            was, now = urlsplit(req.full_url), urlsplit(new.full_url)
            if (was.scheme, was.netloc) == (now.scheme, now.netloc):
                new.add_unredirected_header("Authorization", token)
        return new


#: Read an address, as `urlopen` does, and mind the token on the way.
_reach = urllib.request.build_opener(_SameHost).open


def why(exc: OSError) -> str:
    """Say why an address could not be read."""
    said = str(getattr(exc, "reason", exc))
    if "CERTIFICATE_VERIFY_FAILED" in said:
        said += (
            ". If the server has a certificate of your company's own, set "
            "SSL_CERT_FILE to the file with your company's certificates"
        )
    return said


def _given(name: str) -> str:
    return os.environ.get(name, "").strip()
