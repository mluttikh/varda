"""What a word or a rule means, in short, and where it is explained in full.

One source for all of it: the help beside the words in the form
(``core.yaml``) and the reasoning beside the rules. ``varda explain``, the MCP
server and the website say the same as the editor, and the page the
documentation has about each word begins with it.
"""

from __future__ import annotations

import functools
import inspect
import re
from dataclasses import dataclass, field
from difflib import get_close_matches
from typing import TYPE_CHECKING, Any

from varda.project import fields

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from varda.ext import Rule


@dataclass(frozen=True)
class Explanation:
    """One word or rule, explained."""

    name: str
    text: str
    page: str
    #: Whose word it is, and what they call it.
    formal: str = ""
    #: Of a rule: how bad it is.
    severity: str = ""
    #: Each value the word may have, with what it means.
    choices: Mapping[str, str] = field(default_factory=dict)

    def said(self) -> dict[str, Any]:
        """Write it out for a program, without what it does not have."""
        out = {
            "name": self.name,
            "formal_name": self.formal,
            "severity": self.severity,
            "explanation": self.text,
            "choices": dict(self.choices),
            "read_more": self.page,
        }
        return {key: value for key, value in out.items() if value}


@functools.cache
def words() -> dict[str, Explanation]:
    """List the words of the form, by their place on the page about them.

    A field with another meaning on one kind of table is two words:
    *Dimensions* on a dimension are its *Referenced dimensions*.
    """
    out: dict[str, Explanation] = {}
    for declared in (fields.kinds(), *fields.core().values()):
        for one in declared.values():
            told = {
                "title": one.title,
                "help": one.help,
                "formal": one.formal,
                "read": one.read,
            }
            for said in (told, *({**told, **on} for on in one.on.values())):
                place = said["read"].partition("#")[2]
                if place and place not in out:
                    out[place] = Explanation(
                        said["title"],
                        said["help"],
                        fields.docs(said["read"]),
                        said["formal"],
                        choices={
                            one.labels[key]: text
                            for key, text in one.choices.items()
                            if text
                        },
                    )
    return out


def rule(found: Rule) -> Explanation:
    """Explain a rule: what it says, and why."""
    why = inspect.cleandoc(found.doc or "")
    text = f"{found.title}.\n\n{why}" if why else f"{found.title}."
    return Explanation(
        found.code, text, found.page, severity=str(found.severity)
    )


def _parts(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def find(
    asked: str, rules: Iterable[Rule] = ()
) -> tuple[list[Explanation], list[str]]:
    """Find what somebody asks about: a rule, a word, or one of its values.

    By its whole name first, then by a part of it. When there is none, the
    names that look like it.
    """
    known = {r.code: r for r in rules}
    if asked.strip().upper() in known:
        return [rule(known[asked.strip().upper()])], []
    parts = _parts(asked)
    if not parts:
        return [], []
    whole, partly, valued = [], [], []
    for word in words().values():
        own = _parts(word.name)
        formal = _parts(word.formal.partition(":")[2])
        joined = "".join(parts)
        names = {"".join(own), "".join(formal), "".join(_parts(word.formal))}
        if names & {joined, joined.removesuffix("s"), f"{joined}s"}:
            whole.append(word)
        elif set(parts) <= {*own, *formal}:
            partly.append(word)
        elif any(set(parts) <= {*own, *_parts(c)} for c in word.choices):
            valued.append(word)
    if whole or partly or valued:
        return whole or partly or valued, []
    names_of = {w.name.lower(): w.name for w in words().values()}
    names_of |= {c.lower(): c for w in words().values() for c in w.choices}
    names_of |= {code.lower(): code for code in known}
    near = get_close_matches(asked.lower(), names_of, n=4, cutoff=0.6)
    return [], [names_of[name] for name in near]
