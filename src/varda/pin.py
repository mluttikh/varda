"""Pinning a vocabulary's digest: ``varda bind pull``.

A project binds to one release of the vocabulary at a time, as a digest file
kept beside the tables and named under ``vocabulary: pinned:``. Moving to the
next release is edits that belong together: the new file in, the old one out,
the line in ``varda.yaml`` changed, and the code lists that follow the
vocabulary brought up to date (:mod:`varda.project.binding` does that).

A digest is found on disk, at a URL, or by version, through the ``releases:``
address of the vocabulary. termloom attaches
``<prefix>-<version>-digest.json`` to each release under the tag
``v<version>``, so ``github:OWNER/REPO`` is shorthand for that release's
download address, and ``github:HOST/OWNER/REPO`` for one on a company's own
server. What asks for a login is read by :mod:`varda.github`.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import bind
from .bind import BindError, Digest
from .github import TIMEOUT, ClosedError, Repository, why

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from .registry import Config

#: A name a digest may be pinned under: also part of its file name.
PIN_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")

#: What termloom calls the digest of a release, and the release's tag.
RELEASED = "{name}-{version}-digest.json"
TAG = "v{version}"

#: Where a first pull puts its digest, relative to ``varda.yaml``.
DEFAULT_DIR = "meaning"

#: The fields of an entity whose change a binding may care about, and how
#: the report says each changed.
WATCHED = (
    ("kind", "is now {kind}"),
    ("name", "has a new name, {name}"),
    ("definition", "has a new definition"),
    ("domain", "applies to other classes"),
    ("range", "has another range"),
    ("superclasses", "has other superclasses"),
    ("notations", "has other codes"),
)


# ---------------------------------------------------------------------------
# Finding the digest
# ---------------------------------------------------------------------------


def where_from(settings: bind.Settings | None, name: str, source: str) -> str:
    """Resolve what ``pull`` was given to a path or a URL.

    A file that exists is a file; anything with ``://`` is a URL; anything
    else is a version, looked up through ``releases:``.
    """
    if pathlib.Path(source).is_file():
        return source
    if "://" in source:
        return source
    template = settings.releases.get(name) if settings else None
    if template is None:
        msg = (
            f"{source} is not a file, nor a URL, and varda.yaml doesn't say "
            f"where the releases of {name} are; add to vocabulary:  "
            f"releases: {{{name}: 'github:OWNER/REPO'}}"
        )
        raise BindError(msg)
    found = Repository.read(template)
    if found:
        template = f"{found.releases}/download/{TAG}/{RELEASED}"
    if "{version}" not in template:
        msg = (
            f"releases: gives {name} the address {template!r}, which "
            "has no {version} in it"
        )
        raise BindError(msg)
    return template.format(version=source, name=name)


def read(settings: bind.Settings | None, name: str, source: str) -> str:
    """Read the digest that ``pull`` was given, with a login if it takes one.

    Without one first: a token that has expired must not stand in the way of
    a release that anybody can read.
    """
    where = where_from(settings, name, source)
    try:
        return fetch(where)
    except ClosedError as exc:
        repository = _repository(settings, name)
        if where == source or repository is None:
            raise
        try:
            return repository.file(
                TAG.format(version=source),
                RELEASED.format(name=name, version=source),
            )
        except ClosedError as closed:
            msg = f"{exc}; {closed}"
            raise BindError(msg) from None


def _repository(settings: bind.Settings | None, name: str) -> Repository | None:
    written = settings.releases.get(name) if settings else None
    return Repository.read(written or "")


def fetch(where: str) -> str:
    """Read a digest's text from a path or a URL.

    Only ``http``, ``https`` and ``file`` URLs: a digest is a public file,
    and nothing else is a place one is published. A web page in its place is
    where somebody logs in, so that is a :class:`ClosedError` too.
    """
    if "://" not in where:
        return pathlib.Path(where).read_text(encoding="utf-8")
    scheme = where.partition("://")[0].lower()
    if scheme not in {"http", "https", "file"}:
        msg = f"{where}: only http, https and file addresses are fetched"
        raise BindError(msg)
    try:
        # S310: the scheme is checked against the three above.
        with urllib.request.urlopen(where, timeout=TIMEOUT) as response:  # noqa: S310
            page = response.headers.get_content_type() == "text/html"
            body: bytes = response.read()
    except urllib.error.HTTPError as exc:
        msg = f"could not fetch {where}: {exc.code} {exc.reason}"
        raise ClosedError(msg) from None
    except OSError as exc:
        msg = f"could not fetch {where}: {why(exc)}"
        raise BindError(msg) from None
    if page:
        msg = f"could not fetch {where}: it is a web page, maybe to log in"
        raise ClosedError(msg)
    return body.decode("utf-8")


# ---------------------------------------------------------------------------
# Is there a newer one?
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class State:
    """The release a project binds to, beside the newest there is."""

    name: str
    pinned: str | None
    newest: str

    @property
    def behind(self) -> bool:
        """Whether there is a newer release than the pinned one."""
        return _order(self.newest) > _order(self.pinned or "")

    def __str__(self) -> str:
        """Say it in one line."""
        have = self.pinned or "a file that is not a release"
        if self.behind:
            return f"{self.name} {self.newest} is out; you have {have}"
        return f"{self.name}: {have}, and the newest release is {self.newest}"


def _order(version: str) -> tuple[int, ...]:
    """Make versions comparable: 1.10.0 comes after 1.9.0."""
    released = version.partition("-")[0]
    return tuple(int(n) for n in re.findall(r"\d+", released))


def _lands(address: str) -> str:
    """Say where an address leads to."""
    request = urllib.request.Request(  # noqa: S310 - always https
        address, method="HEAD"
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:  # noqa: S310
            return str(answer.geturl())
    except urllib.error.HTTPError as exc:
        msg = f"could not read {address}: {exc.code} {exc.reason}"
        raise ClosedError(msg) from None
    except OSError as exc:
        msg = f"could not read {address}: {why(exc)}"
        raise BindError(msg) from None


def newest(settings: bind.Settings | None, name: str) -> str:
    """Ask GitHub for the newest release of a vocabulary.

    By the address that leads to it, which has no limit and needs no login
    for a public release; else with a token. An address with ``{version}`` in
    it can't be asked.
    """
    found = _repository(settings, name)
    if found is None:
        msg = (
            f"there is no way to ask for the newest release of {name}; that "
            f"takes releases: {{{name}: 'github:OWNER/REPO'}} in varda.yaml, "
            "or 'github:HOST/OWNER/REPO' for a server of your own"
        )
        raise BindError(msg)
    home = found.releases
    try:
        address = _lands(f"{home}/latest")
    except ClosedError:
        address = ""
    _, there, tag = address.partition("/releases/tag/")
    if address.rstrip("/").endswith("/releases"):
        msg = f"{home} has no release yet"
        raise BindError(msg)
    if not there:
        try:
            tag = found.newest()
        except ClosedError as closed:
            msg = f"could not read {home}; {closed}"
            raise BindError(msg) from None
    if not re.match(r"v\d", tag):
        msg = f"the newest release of {found} is {tag}, which is no v1.2.3"
        raise BindError(msg)
    return tag.removeprefix("v")


def state(config: Config, name: str) -> State:
    """Compare the pinned release with the newest; it asks the web."""
    settings = bind.Settings.read(config)
    path = settings.ontologies.get(name) if settings else None
    if path is None:
        msg = f"varda.yaml pins no vocabulary {name}"
        raise BindError(msg)
    pinned = Digest.load(name, path).version
    return State(name, pinned, newest(settings, name))


# ---------------------------------------------------------------------------
# Pinning it
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Pulled:
    """What a pull did, and what it read."""

    name: str
    new: Digest
    #: The digest pinned before, or ``None`` for a first pull.
    old: Digest | None
    #: The file the new digest was written to.
    path: pathlib.Path
    #: The old file, removed because nothing pins it any more.
    removed: pathlib.Path | None
    #: The new digest is byte for byte the one pinned already.
    unchanged: bool


def pull(
    config: Config,
    name: str,
    source: str,
    point: Callable[[str, str, str], str],
    *,
    replace: bool = False,
) -> Pulled:
    """Fetch a digest, write it beside the one it replaces, and pin it.

    Nothing is written until the digest has been fetched and read, and the
    edited ``varda.yaml`` read back; a failure leaves the project as it was.

    ``point`` edits ``varda.yaml``: from its text, the name and the path to
    pin, to the new text.

    A release doesn't change once it is out. So with other content under the
    version that is pinned, one of the two is not the release: usually it was
    made from the vocabulary's files between two releases. Without ``replace``
    that is refused, as the pin would read the same and mean something else.
    """
    if config.path is None:
        msg = "there is no varda.yaml to pin it in"
        raise BindError(msg)
    if not PIN_NAME.fullmatch(name):
        msg = (
            f"{name!r} cannot name a digest; use letters, digits, - and _, "
            "starting with a letter"
        )
        raise BindError(msg)
    settings = bind.Settings.read(config)
    where = where_from(settings, name, source)
    text = read(settings, name, source)
    pinned = settings.ontologies.get(name) if settings else None
    folder = pinned.parent if pinned else config.path.parent / DEFAULT_DIR
    new = Digest.parse(name, pathlib.Path(where), text)
    path = folder / f"{name}-{new.version or 'unreleased'}.digest.json"
    new = dataclasses.replace(new, path=path)

    old = None
    if pinned is not None and pinned.is_file():
        old = Digest.load(name, pinned)
        if not replace and _differs(old, new, text):
            msg = (
                f"{name} {new.version} is pinned already, and this one has "
                f"other content: {summary(old, new)}. A release doesn't "
                "change, so one of the two isn't the release. Nothing was "
                f"changed; to pin this one: varda bind pull {name} {source} "
                "--replace"
            )
            raise BindError(msg)
    if pinned == path and old is not None:
        unchanged = pinned.read_text(encoding="utf-8") == text
        if not unchanged:
            path.write_text(text, encoding="utf-8")
        return Pulled(name, new, old, path, None, unchanged)

    relative = path.relative_to(config.path.parent).as_posix()
    before = config.path.read_text(encoding="utf-8")
    edited = point(before, name, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    config.path.write_text(edited, encoding="utf-8")
    removed = None
    others = set(settings.ontologies.values()) - {pinned} if settings else set()
    if pinned is not None and pinned.is_file() and pinned not in others:
        pinned.unlink()
        removed = pinned
    return Pulled(name, new, old, path, removed, unchanged=False)


def _differs(old: Digest, new: Digest, text: str) -> bool:
    """Say whether two digests of one version hold different things.

    Compared as data: a file that is only laid out in another way is the same
    release. One without a version is no release, and may change.
    """
    if not new.version or old.version != new.version:
        return False
    held = json.loads(old.path.read_text(encoding="utf-8"))
    return bool(held != json.loads(text))


# ---------------------------------------------------------------------------
# What changed
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Summary:
    """How one digest differs from the next, counted."""

    added: int
    changed: int
    retired: int
    renamed: int
    removed: int

    def __str__(self) -> str:
        """Say it in one line."""
        retired = f"{self.retired} retired"
        if self.renamed:
            retired += f" ({self.renamed} renamed)"
        return (
            f"{self.added} added, {self.changed} changed, {retired}, "
            f"{self.removed} removed"
        )


def summary(old: Digest, new: Digest) -> Summary:
    """Count what a release added, changed, retired and removed."""
    before, after = old.entities, new.entities
    both = before.keys() & after.keys()
    retired = [
        i
        for i in both
        if after[i].get("status") in bind.RETIRED
        and before[i].get("status") not in bind.RETIRED
    ]
    return Summary(
        added=len(after.keys() - before.keys()),
        changed=sum(1 for i in both if before[i] != after[i]) - len(retired),
        retired=len(retired),
        renamed=sum(1 for i in retired if after[i].get("renamed")),
        removed=len(before.keys() - after.keys()),
    )


def what_changed(
    new: Digest,
    entity_before: Mapping[str, Any] | None,
    entity_after: Mapping[str, Any] | None,
) -> list[str]:
    """Say how one entity changed between two digests, phrase by phrase.

    A renamed entity is compared with the one that has its new name: the old
    one keeps little more than where it went, which is not a change of
    meaning.
    """
    if entity_before is None:
        return []
    if entity_after is None:
        return ["is no longer in the ontology"]
    out: list[str] = []
    status = entity_after.get("status")
    if status != entity_before.get("status"):
        instead = [new.curie(i) for i in entity_after.get("replacedBy", [])]
        if status in bind.RETIRED and entity_after.get("renamed") and instead:
            out.append(f"was renamed to {instead[0]}")
            renamed = new.thing(entity_after["replacedBy"][0])
            if renamed is None:
                return out
            entity_after = renamed
        elif status in bind.RETIRED:
            out.append(
                f"is now {status}"
                + (f"; use {' or '.join(instead)}" if instead else "")
            )
        else:
            out.append(f"is now {status}")
    for field, phrase in WATCHED:
        if entity_before.get(field) != entity_after.get(field):
            out.append(
                phrase.format(
                    kind=entity_after.get("kind"),
                    name=new.text(entity_after.get("name")),
                )
            )
    return out
