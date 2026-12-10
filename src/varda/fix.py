"""``varda bind fix``: follow the ontology's renames in the model.

When the ontology renames a term, its release keeps the old IRI as a
retired entity that says ``renamed`` and names the new one in
``replacedBy``. A model still binding the old IRI fails V907, which says
what to write instead. This writes it: every ``class_uri``, ``slot_uri``,
mapping, ``enum_uri`` and code meaning the model file holds for a renamed
entity, and every ``[bind.enums]`` term in ``varda.toml``.

A rename keeps the meaning, so it is followed without asking. A term
deprecated in favour of one other may mean something a little different —
a cross-dock replaced by a distribution centre — so it is followed only
when asked (``--replaced``). A term with several replacements, or none,
is listed and left: which one fits each column is the data team's call.
A chain is followed to its end, so a term renamed twice lands on the
current name.

The files are edited as text, IRI by IRI, so their comments and layout
stay as they were. A binding written in another file — ``codes.yaml``,
which ``varda bind enums`` writes, or a schema the model imports — is
listed rather than changed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import bind

if TYPE_CHECKING:
    import pathlib

    from .snapshot import Model

#: A step in a chain longer than this is a loop in the ontology, not a
#: history: stop there and say so.
MAX_STEPS = 20


@dataclass(frozen=True)
class Change:
    """One IRI to write in place of another."""

    #: Where it is bound: ``FctShipment.weight``, or ``[bind.enums] X``.
    where: str
    #: How the binding names the slot, as ``Bound.said`` does.
    said: str
    old: str
    new: str
    #: ``renamed`` when every step was a rename, else ``replaced``.
    how: str


@dataclass(frozen=True)
class Left:
    """A retired IRI this command does not change, and why."""

    where: str
    said: str
    why: str


@dataclass(frozen=True)
class Plan:
    """What ``fix`` would change in the model file and in ``varda.toml``."""

    model: tuple[Change, ...]
    enums: tuple[Change, ...]
    left: tuple[Left, ...]


def successor(
    pinned: bind.Pinned, iri: str, *, replaced: bool
) -> tuple[str, str] | str | None:
    """Follow a retired IRI to the live one that replaces it.

    ``(iri, how)`` when there is one to follow; a sentence saying why not
    when there is not; ``None`` when the IRI is not retired at all.
    """
    current, how, seen = iri, "renamed", {iri}
    for _ in range(MAX_STEPS):
        found = pinned.find(current)
        if found is None or found[1].get("status") not in bind.RETIRED:
            return (current, how) if current != iri else None
        digest, entity = found
        status = str(entity.get("status"))
        instead = [str(i) for i in entity.get("replacedBy", [])]
        if not instead:
            return f"is {status}, and nothing replaces it"
        named = " or ".join(digest.curie(i) for i in instead)
        if len(instead) > 1:
            return f"is {status}; use {named}: choose one"
        if not entity.get("renamed"):
            if not replaced:
                return (
                    f"is {status}; use {named} "
                    "(run with --replaced to write it)"
                )
            how = "replaced"
        current = instead[0]
        if current in seen:
            return f"is {status}, replaced in a loop"
        seen.add(current)
    return "is replaced too many times over to follow"


def written(model: Model, old: str, iri: str) -> str:
    """Write an IRI the way the old one was: as a CURIE where it can be.

    The old CURIE's own prefix first, so ``acmeo:x`` becomes ``acmeo:y``;
    then the model prefix with the longest namespace; else the full IRI.
    """
    prefix, sep, _ = old.partition(":")
    namespaces = dict(model.prefixes)
    if sep and "://" not in old:
        namespace = namespaces.get(prefix)
        if namespace and iri.startswith(namespace):
            return f"{prefix}:{iri[len(namespace) :]}"
    best = ""
    for name, namespace in namespaces.items():
        if iri.startswith(namespace) and len(namespace) > len(
            namespaces.get(best, "")
        ):
            best = name
    return f"{best}:{iri[len(namespaces[best]) :]}" if best else iri


def _token(text: str) -> re.Pattern[str]:
    """Match an IRI as a whole YAML or TOML scalar, not part of a longer one."""
    edge = r"[\w:./#-]"
    return re.compile(rf"(?<!{edge}){re.escape(text)}(?!{edge})")


def plan(
    model: Model,
    source: str,
    settings: bind.Settings | None,
    *,
    replaced: bool = False,
) -> Plan:
    """Work out what to change; ``source`` is the model file's text."""
    pinned = model.registry.pinned
    if pinned is None:
        return Plan((), (), ())
    changes: dict[str, Change] = {}
    left: list[Left] = []
    seen: set[tuple[str, str]] = set()
    for bound in bind.bindings(model):
        if bound.iri is None or (str(bound.element), bound.said) in seen:
            continue
        seen.add((str(bound.element), bound.said))
        found = successor(pinned, bound.iri, replaced=replaced)
        if found is None:
            continue
        where = str(bound.element)
        if isinstance(found, str):
            left.append(Left(where, bound.said, found))
            continue
        if not _token(bound.written).search(source):
            left.append(
                Left(
                    where,
                    bound.said,
                    "is retired, and written in another file: "
                    + (
                        "run `varda bind enums` to write the code lists again"
                        if bound.kind in {"meaning", "enum_uri"}
                        else "change it there"
                    ),
                )
            )
            continue
        new = written(model, bound.written, found[0])
        changes.setdefault(
            bound.written,
            Change(where, bound.said, bound.written, new, found[1]),
        )
    enums = []
    for wanted in settings.enums if settings is not None else ():
        iri = next(
            (
                e
                for e in (d.expand(wanted.term) for d in pinned.digests)
                if e is not None
            ),
            None,
        )
        found = successor(pinned, iri, replaced=replaced) if iri else None
        where = f"[bind.enums] {wanted.name}"
        if isinstance(found, str):
            left.append(Left(where, wanted.term, found))
        elif found is not None:
            new = pinned.curie(found[0])
            enums.append(Change(where, wanted.term, wanted.term, new, found[1]))
    return Plan(tuple(changes.values()), tuple(enums), tuple(left))


def apply(text: str, changes: tuple[Change, ...]) -> str:
    """Write each change into a file's text, everywhere the IRI stands."""
    for change in changes:
        text = _token(change.old).sub(change.new, text)
    return text


def apply_enums(config: pathlib.Path, changes: tuple[Change, ...]) -> bool:
    """Rewrite ``[bind.enums]`` terms in ``varda.toml``; say if it changed.

    Only on the lines of the ``[bind.enums]`` table that set a list, so the
    same CURIE elsewhere — a comment, another table — stays as it is.
    """
    text = config.read_text(encoding="utf-8")
    match = re.search(r"(?ms)^\[bind\.enums\][^\n]*\n(.*?)(?=^\[|\Z)", text)
    if match is None or not changes:
        return False
    body = "".join(
        line if line.lstrip().startswith("#") else apply(line, changes)
        for line in match.group(1).splitlines(keepends=True)
    )
    edited = text[: match.start(1)] + body + text[match.end(1) :]
    if edited == text:
        return False
    config.write_text(edited, encoding="utf-8")
    return True
