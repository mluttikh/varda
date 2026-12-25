"""The terms that standard vocabularies have, to catch one they don't.

A vocabulary named under ``standard:`` is bound to without a digest of it, so
nothing else can tell ``schema:latitude`` from ``schema:latitood``. The names
are in ``standard.json``, which ``scripts/standard_names.py`` writes. They are
in the package and not looked up, so a check gives one answer on every machine
and needs no network.
"""

from __future__ import annotations

import difflib
import functools
import json
import pathlib
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

NAMES = pathlib.Path(__file__).with_name("standard.json")


@dataclass(frozen=True)
class Vocabulary:
    """One standard vocabulary: what it is called, and its terms."""

    title: str
    #: Its version is finished. One that isn't gets terms this list lacks.
    complete: bool
    names: frozenset[str]

    def like(self, name: str) -> list[str]:
        """Guess which terms a name that isn't one was meant to be."""
        plain: dict[str, str] = {}
        for known in sorted(self.names):
            plain.setdefault(known.lower(), known)
        close = difflib.get_close_matches(name.lower(), plain, 2, 0.75)
        return [plain[c] for c in close]


@functools.cache
def vocabularies() -> Mapping[str, Vocabulary]:
    """Read every vocabulary whose terms are known, by its namespace."""
    held = json.loads(NAMES.read_text(encoding="utf-8"))
    return MappingProxyType(
        {
            namespace: Vocabulary(
                title=one["title"],
                complete=one["complete"],
                names=frozenset(one["names"].split()),
            )
            for namespace, one in held.items()
        }
    )


def split(iri: str) -> tuple[str, Vocabulary, str] | None:
    """Take a term apart: its namespace, the vocabulary, and its name.

    ``None`` for one in a vocabulary whose terms aren't known here. An
    address with ``http`` for ``https``, or the other way round, is the same
    vocabulary: schema.org is written both ways.
    """
    _, _, rest = iri.partition("://")
    for namespace, one in vocabularies().items():
        bare = namespace.partition("://")[2]
        if rest.startswith(bare):
            name = rest.removeprefix(bare)
            return iri.removesuffix(name) if name else iri, one, name
    return None
