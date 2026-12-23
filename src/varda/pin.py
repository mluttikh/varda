"""Pinning an ontology's digest: ``varda bind pull``.

A data package binds to one release of the ontology at a time, as a digest
file committed beside the model and named in ``[bind] ontologies``. Moving
to the next release is three edits that belong together — the new file in,
the old one out, the line in ``varda.toml`` changed — plus the code lists
written again, because they are generated from the digest. Done by hand,
one of the four is forgotten, and ``varda verify`` says so a day later.

``varda bind pull acme 1.5.0`` does all four, and then says what the new
release changes for *this* model: which of the terms, classes and
properties it binds were retired, renamed, redefined or removed, and which
codes the code lists gained and lost. It does not change the model. The
binding rules say what must change, on the next ``varda check``, and the
whole pull arrives as one diff for somebody to review.

A digest is found on disk, at a URL, or by version, through the
``releases`` address ``[bind]`` gives the ontology. termloom attaches
``<prefix>-<version>-digest.json`` to each release under the tag
``v<version>``, so ``github:OWNER/REPO`` is shorthand for that release's
download address.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import bind
from .bind import BindError, Digest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from .registry import Config
    from .snapshot import Model

#: A name ``[bind] ontologies`` may give a digest: also part of its file
#: name and a TOML key, so narrower than either allows.
PIN_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")

#: ``github:OWNER/REPO``: a termloom project's releases on GitHub.
GITHUB = re.compile(r"github:([\w.-]+)/([\w.-]+)")
GITHUB_RELEASE = (
    "https://github.com/{owner}/{repo}/releases/download/"
    "v{{version}}/{{name}}-{{version}}-digest.json"
)

#: Where a first pull puts its digest, relative to ``varda.toml``.
DEFAULT_DIR = "meaning"

#: How long to wait for a release server before giving up, in seconds.
TIMEOUT = 30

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
    else is a version, looked up through ``[bind] releases``.
    """
    if pathlib.Path(source).is_file():
        return source
    if "://" in source:
        return source
    template = settings.releases.get(name) if settings else None
    if template is None:
        msg = (
            f"{source} is not a file, nor a URL, and [bind] releases gives "
            f"no address for {name}'s releases; add one, as in "
            f'releases = {{ {name} = "github:OWNER/REPO" }}'
        )
        raise BindError(msg)
    found = GITHUB.fullmatch(template)
    if found:
        template = GITHUB_RELEASE.format(owner=found[1], repo=found[2])
    if "{version}" not in template:
        msg = (
            f"[bind] releases gives {name} the address {template!r}, which "
            "has no {version} in it"
        )
        raise BindError(msg)
    return template.format(version=source, name=name)


def fetch(where: str) -> str:
    """Read a digest's text from a path or a URL.

    Only ``http``, ``https`` and ``file`` URLs: a digest is a public file,
    and nothing else is a place one is published.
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
            body: bytes = response.read()
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        msg = f"could not fetch {where}: {reason}"
        raise BindError(msg) from None
    return body.decode("utf-8")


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
    point: Callable[[str, str, str | None, str], str | None] | None = None,
) -> Pulled:
    """Fetch a digest, write it beside the one it replaces, and pin it.

    Nothing is written until the digest has been fetched and read, and the
    edited ``varda.toml`` read back; a failure leaves the package as it was.

    ``point`` edits a config file that is not TOML: from its text, the name,
    the path written before and the new one, to the new text.
    """
    if config.path is None:
        msg = "no varda.toml; make one beside the model, then pull again"
        raise BindError(msg)
    if not PIN_NAME.fullmatch(name):
        msg = (
            f"{name!r} cannot name a digest; use letters, digits, - and _, "
            "starting with a letter"
        )
        raise BindError(msg)
    settings = bind.Settings.read(config)
    where = where_from(settings, name, source)
    text = fetch(where)
    pinned = settings.ontologies.get(name) if settings else None
    folder = pinned.parent if pinned else config.path.parent / DEFAULT_DIR
    new = Digest.parse(name, pathlib.Path(where), text)
    path = folder / f"{name}-{new.version or 'unreleased'}.digest.json"
    new = dataclasses.replace(new, path=path)

    old = None
    if pinned is not None and pinned.is_file():
        old = Digest.load(name, pinned)
    if pinned == path and old is not None:
        unchanged = pinned.read_text(encoding="utf-8") == text
        if not unchanged:
            path.write_text(text, encoding="utf-8")
        return Pulled(name, new, old, path, None, unchanged)

    relative = path.relative_to(config.path.parent).as_posix()
    written = settings.written.get(name) if settings else None
    before = config.path.read_text(encoding="utf-8")
    edited = (point or _in_toml)(before, name, written, relative)
    if edited is None:
        msg = (
            f"{config.where}: could not pin {name} in [bind] ontologies; "
            f'set {name} = "{relative}" there by hand'
        )
        raise BindError(msg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    config.path.write_text(edited, encoding="utf-8")
    removed = None
    others = set(settings.ontologies.values()) - {pinned} if settings else set()
    if pinned is not None and pinned.is_file() and pinned not in others:
        pinned.unlink()
        removed = pinned
    return Pulled(name, new, old, path, removed, unchanged=False)


def _in_toml(
    text: str, name: str, written: str | None, relative: str
) -> str | None:
    """Pin a digest in ``varda.toml``; ``None`` if it does not read back."""
    edited = _pinned_text(text, name, written, relative)
    try:
        found = tomllib.loads(edited)["bind"]["ontologies"][name]
    except (tomllib.TOMLDecodeError, KeyError, TypeError):
        return None
    return edited if found == relative else None


def _pinned_text(
    text: str, name: str, written: str | None, relative: str
) -> str:
    """Point ``[bind] ontologies`` at the new file, as one edit to the text.

    The old path replaced where it is written once; otherwise the name
    added to an inline ``ontologies`` table, an ``ontologies`` line added
    under ``[bind]``, or a ``[bind]`` table added at the end. The caller
    reads the result back and refuses one that does not say what it should.
    """
    quoted = f'"{relative}"'
    if written is not None:
        for old in (f'"{written}"', f"'{written}'"):
            if text.count(old) == 1:
                return text.replace(old, quoted)
        return text
    inline = re.compile(r"^(\s*ontologies\s*=\s*\{)(\s*)(\}?)", re.MULTILINE)
    found = inline.search(text)
    if found:
        joiner = " }" if found[3] else ", "
        start, end = found.span()
        return f"{text[:start]}{found[1]} {name} = {quoted}{joiner}{text[end:]}"
    entry = f"ontologies = {{ {name} = {quoted} }}"
    header = re.compile(r"^[ \t]*\[bind\][ \t]*(#.*)?$", re.MULTILINE)
    found = header.search(text)
    if found:
        return f"{text[: found.end()]}\n{entry}{text[found.end() :]}"
    tail = "" if not text or text.endswith("\n") else "\n"
    return f"{text}{tail}\n[bind]\n{entry}\n"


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
    """Say how one entity changed between two digests, phrase by phrase."""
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


def for_model(model: Model, pulled: Pulled) -> Iterator[tuple[str, str]]:
    """Say what the pull changes for one model: element, then sentence.

    Every IRI the model binds that the old digest held, once per place it
    is written. A first pull has nothing to compare, and says nothing.
    """
    old = pulled.old
    if old is None:
        return
    seen: set[tuple[str, str]] = set()
    for bound in bind.bindings(model):
        if bound.iri is None:
            continue
        phrases = what_changed(
            pulled.new,
            old.entities.get(bound.iri),
            pulled.new.entities.get(bound.iri),
        )
        for phrase in phrases:
            line = (str(bound.element), f"{bound.said} {phrase}")
            if line not in seen:
                seen.add(line)
                yield line


def code_changes(
    before: Sequence[bind.Resolved], after: Sequence[bind.Resolved]
) -> Iterator[str]:
    """Say which codes each code list gained and lost."""
    was = {r.wanted.name: {c.code for c in r.codes} for r in before}
    for found in after:
        now = {c.code for c in found.codes}
        then = was.get(found.wanted.name, set())
        parts = []
        if now - then:
            parts.append("+ " + ", ".join(sorted(now - then)))
        if then - now:
            parts.append("- " + ", ".join(sorted(then - now)))
        if parts:
            yield f"{found.wanted.name}: {'; '.join(parts)}"
