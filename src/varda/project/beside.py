"""The editor of the vocabulary, when it runs beside this one.

An editor serves its project's exchange file as the files are now, where the
website has it: the vocabulary's its digest at ``api/digest.json``, this one
``bindings.json``. The answer says in a ``Link-Template`` header (RFC 9652)
how to open something in that editor or start something there, with the link
relations ``edit-form`` and ``create-form`` (RFC 6861). So neither tool knows
the other's addresses, and neither file has a field for them.

An editor on a website can't send a header. There the files say the same, in
``links`` (:func:`online`), and what runs on this computer goes before it.

What is pinned remains what counts: this only shows what is newer.
"""

from __future__ import annotations

import pathlib
import re
import urllib.request
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit

import yaml

from varda import bind

from . import schema

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .reader import Project

#: Which editors to look for on this computer. It isn't for Git.
LOCAL_FILE = "varda.local.yaml"
#: Where termloom's editor is, until the file says otherwise.
USUAL = "http://127.0.0.1:8001/"
HERE = frozenset({"127.0.0.1", "localhost", "::1"})
#: Seconds. A vocabulary of 5,000 terms takes a few the first time; an editor
#: that isn't running takes none.
TIMEOUT = 15
#: More bytes than any digest has.
LARGEST = 100_000_000
#: How to open a table or column here, by its name in the database.
OFFERS = '"/#/at/{place}"; rel="edit-form"'

_LINK = re.compile(
    r'"((?:[^"\\]|\\.)*)"'
    r'((?:\s*;\s*[a-z*][a-z0-9_.*-]*(?:="(?:[^"\\]|\\.)*")?)*)'
)


class BesideError(Exception):
    """What is wrong with ``varda.local.yaml``."""


class _Stay(urllib.request.HTTPRedirectHandler):
    """An editor on this computer sends nobody elsewhere."""

    def redirect_request(self, *_: Any, **__: Any) -> None:
        """Follow nothing."""


#: Without a proxy: a company's can't reach this computer's own addresses.
_fetch = urllib.request.build_opener(
    urllib.request.ProxyHandler({}), _Stay
).open


def addresses(root: pathlib.Path, names: Iterable[str]) -> dict[str, str]:
    """Say where to look for the editor of each pinned vocabulary.

    Only addresses on this computer: the file could come with somebody
    else's project.
    """
    path = root / LOCAL_FILE
    said: Any = {}
    if path.is_file():
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (yaml.YAMLError, UnicodeDecodeError) as exc:
            msg = f"{LOCAL_FILE} cannot be read: {exc}"
            raise BesideError(msg) from None
        said = (raw.get("vocabulary") if isinstance(raw, dict) else raw) or {}
    if not isinstance(said, dict):
        msg = (
            f"{LOCAL_FILE}: vocabulary: gives each vocabulary the address "
            f"of its editor, as in {{acme: {USUAL}}}"
        )
        raise BesideError(msg)
    known = list(names)
    for name in said:
        if name not in known:
            msg = f"{LOCAL_FILE}: varda.yaml pins no vocabulary {name}"
            raise BesideError(msg)
    found = {}
    for name in known:
        at = said.get(name, USUAL)
        if not at:
            continue
        parts = urlsplit(str(at))
        if parts.scheme != "http" or parts.hostname not in HERE:
            msg = (
                f"{LOCAL_FILE}: the editor of {name} needs an address on "
                f"this computer, such as {USUAL}"
            )
            raise BesideError(msg)
        found[name] = str(at).rstrip("/") + "/"
    return found


def offers(header: str, address: str) -> dict[str, str]:
    """Read a ``Link-Template`` header: each template, by its relation.

    Only templates of the editor itself, as they become links.
    """
    found: dict[str, str] = {}
    for target, rest in _LINK.findall(header):
        rel = re.search(r';\s*rel="([^"]*)"', rest)
        full = urljoin(address, target)
        if rel and full.startswith(urljoin(address, "/")):
            for one in rel[1].split():
                found.setdefault(one, full)
    return found


def ask(address: str) -> tuple[bind.Digest, dict[str, str]] | None:
    """Fetch what the editor at an address has open; ``None`` without one."""
    where = f"{address}api/digest.json"
    try:
        with _fetch(where, timeout=TIMEOUT) as answer:
            text = answer.read(LARGEST).decode("utf-8")
            links = answer.headers.get_all("Link-Template") or []
        digest = bind.Digest.parse("beside", pathlib.Path("digest.json"), text)
    except (OSError, ValueError, bind.BindError):
        return None  # not running, or something else is there
    return digest, offers(", ".join(links), address)


def _own(digest: bind.Digest) -> set[str]:
    return {i for i, e in digest.entities.items() if not e.get("external")}


def _place(
    digest: bind.Digest, links: dict[str, str], source: str
) -> dict[str, Any]:
    """Describe a vocabulary with an editor, and how to open things there."""
    return {
        "name": digest.name,
        "title": digest.title,
        "release": digest.version or "",
        "open": links.get("edit-form", ""),
        "new": links.get("create-form", ""),
        "source": source,
        "prefixes": sorted(
            {digest.curie(i).split(":")[0] for i in _own(digest)}
        ),
        "terms": [],
        "requests": [],
    }


def online(project: Project) -> list[dict[str, Any]]:
    """Describe each vocabulary with an editor on its website, for the form.

    Its digest says so, with addresses within that website only, as they
    become links.
    """
    pinned = project.registry.pinned
    source = bind.source_name(project.model)
    out = []
    for digest in pinned.digests if pinned else ():
        site = digest.site or ""
        links = {
            relation: urljoin(site, template)
            for relation, template in digest.links.items()
            if re.match(r"https?://[^\s/]+/", site)
            and isinstance(template, str)
            and urljoin(site, template).startswith(site)
        }
        if links:
            out.append(_place(digest, links, source))
    return out


def look(project: Project) -> list[dict[str, Any]]:
    """Describe each vocabulary with an editor, for the form.

    That is the one that runs now, or else the one on its website.

    What it has that the pinned release lacks (``terms``), and what it says
    to this project's requests (``requests``).
    """
    pinned = project.registry.pinned
    if pinned is None:
        return []
    where = addresses(project.root, [d.name for d in pinned.digests])
    asked = {at: ask(at) for at in sorted(set(where.values()))}
    source = bind.source_name(project.model)
    elsewhere = {one["name"]: one for one in online(project)}
    out = []
    for digest in pinned.digests:
        there = asked.get(where.get(digest.name, ""))
        if there is None or not _own(digest) & _own(there[0]):
            # Not running, or another vocabulary is open in it.
            if digest.name in elsewhere:
                out.append(elsewhere[digest.name])
            continue
        now, links = there
        new = _own(now) - set(digest.entities)
        out.append(
            _place(digest, links, source)
            | {
                "prefixes": sorted(
                    {now.curie(i).split(":")[0] for i in _own(now)}
                ),
                "terms": [t for t in schema.terms_of(now) if t["iri"] in new],
                "requests": [
                    {
                        "id": r.get("id"),
                        "asked": r.get("asked"),
                        "term": now.curie(str(r["iri"])) if "iri" in r else "",
                        "name": now.text(
                            now.entities.get(str(r.get("iri")), {}).get("name")
                        ),
                        "why": r.get("why") or "",
                    }
                    for r in now.requests
                    if r.get("source") == source
                ],
            }
        )
    return out
