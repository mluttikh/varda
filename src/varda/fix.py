"""Following a vocabulary's renames: what ``varda bind fix`` writes.

When the vocabulary renames a term, its release keeps the old IRI as a
retired entity that says ``renamed`` and names the new one in
``replacedBy``. Files that still name the old IRI fail V907, which says what
to write instead.

A rename keeps the meaning, so it is followed without asking. A term
deprecated in favour of one other may mean something a little different —
a cross-dock replaced by a distribution centre — so it is followed only
when asked (``--replaced``). A term with several replacements, or none, is
left: which one fits each column is the data team's call. A chain is
followed to its end, so a term renamed twice lands on the current name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import bind

if TYPE_CHECKING:
    from .snapshot import Model

#: A step in a chain longer than this is a loop in the ontology, not a
#: history: stop there and say so.
MAX_STEPS = 20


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
