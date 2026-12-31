"""What varda's own comments say, read back by the import.

A database that varda commented has more in a comment than the description:
the unit, the codes, what must not be summed, what a key joins. Taken as a
description, all of that would be said a second time by the next comment.
So the import takes off each such sentence and writes it where a table file
has it. That is no guess: varda wrote it from an answer somebody gave.

Only what :mod:`varda.gen_comments` writes, word for word, and only from the
end of a comment, where it stands. What a term means stays in the
description, because the sentence doesn't say which pinned release it is of.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from varda.analysis import INSTEAD

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Words without a full stop and a space in them, so of one sentence.
_IN = r"((?:(?!\. ).)+?)"
_JOINS = re.compile(rf"Joins {_IN} on {_IN}, many rows to one\.")
_VERSION = re.compile(rf"The version in force on {_IN}\.")
_CODES = re.compile(rf"Codes(?:, each a kind of ((?:(?!: ).)+))?: {_IN}\.")
_MORE = re.compile(r"and \d+ more")
_UNIT = re.compile(rf"Unit: {_IN}\.")
_UNIT_FROM = re.compile(
    rf"Each row has its own unit, in {_IN}: add up or compare only rows "
    r"with the same \1\."
)
_MEANS = re.compile(
    rf"What (?:this number|it) is differs per row: see {_IN}\."
    r"(?: Add up or compare only rows with the same \1\.)?"
)
_NEVER = re.compile(r"Do not sum\.")
_ACROSS = re.compile(rf"Do not sum across {_IN}(?:; {_IN})?\.")
_INSTEAD = {
    str(chosen).lower(): re.compile(
        re.escape(said).replace(re.escape("{over}"), ".+")
    )
    for chosen, said in INSTEAD.items()
}
#: The grain, at the end or before what a row is in the vocabulary.
_GRAIN = re.compile(
    rf"(?:^|(?<=\s))Grain: {_IN}\.(?=$| (?:Each row (?:is|links)|Same as|"
    r"Close to|Related to|Narrower term|Broader term|About|Its term is))"
)


def table(text: str) -> tuple[str, str]:
    """Split a table's comment into its description and its grain."""
    found = _GRAIN.search(text)
    if found is None:
        return text, ""
    rest = f"{text[: found.start()]}{text[found.end() :].lstrip()}"
    return rest.strip(), found[1]


def reference(
    text: str, names: Mapping[str, str]
) -> tuple[str, dict[str, Any]]:
    """Read the comment of a reference: its description, and its version.

    ``names`` has what each column of the table is called in the file, by
    its name in the database.
    """
    out: dict[str, Any] = {}
    text, _ = _off(text, _JOINS)
    rest, found = _off(text, _VERSION)
    if found is not None:
        # `calendar_date`, a column of the fact, or one of a dimension and
        # the reference that leads there: `dim_month.last_day, by month_key`.
        date, by, column = found[1].rpartition(", by ")
        if column in names and not by:
            out["as_of"] = names[column]
            text = rest
        elif column in names:
            out["as_of"] = f"{names[column]}.{date.rpartition('.')[2]}"
            text = rest
    return text, out


def codes(
    text: str, known: Mapping[str, Any]
) -> tuple[str, dict[str, str], str]:
    """Read the codes off a comment: each one's title, and their term.

    The term is what the codes are a kind of, or ``""``. A table file has it
    only as a link to a vocabulary, so the import can but name it.
    """
    rest, found = _off(text, _CODES)
    if found is None:
        return text, {}, ""
    titles = {}
    for one in found[2].split("; "):
        code, _, title = one.partition(" = ")
        if code in known:
            titles[code] = title
        elif not _MORE.fullmatch(one):
            return text, {}, ""
    said = {code: title for code, title in titles.items() if title}
    return rest, said, found[1] or ""


def measure(text: str, names: Mapping[str, str]) -> tuple[str, dict[str, Any]]:
    """Read the unit of a measure off its comment, and how it is summed."""
    out: dict[str, Any] = {}
    # In the opposite order of how they are written, the last one first.
    rest, found = _off(text, _UNIT_FROM)
    if found is not None and found[1] in names:
        text = rest
        out["unit"] = {"from": names[found[1]]}
    rest, found = _off(text, _MEANS)
    if found is not None and (from_ := _named(found[1], names)):
        text = rest
        out["means"] = {"from": from_[0] if len(from_) == 1 else from_}
    rest, found = _off(text, _NEVER)
    if found is not None:
        text = rest
        out["additivity"] = "non_additive"
    rest, found = _off(text, _ACROSS)
    if found is not None and (over := _named(found[1], names)):
        text = rest
        out["additivity"] = "semi_additive"
        out["not_additive_over"] = over[0] if len(over) == 1 else over
        for word, said in _INSTEAD.items():
            if said.fullmatch(found[2] or ""):
                out["aggregate"] = word
    rest, found = _off(text, _UNIT)
    if found is not None and "unit" not in out:
        text = rest
        out["unit"] = found[1]
    return text, out


def _named(listed: str, names: Mapping[str, str]) -> list[str]:
    """Name the columns of a list as the file does, or none of them."""
    found = re.split(r", | and ", listed)
    return [names[c] for c in found] if set(found) <= set(names) else []


def _off(text: str, said: re.Pattern[str]) -> tuple[str, re.Match[str] | None]:
    """Take a sentence off the end of a comment, if it ends with it."""
    for start in (m.start() for m in re.finditer(r"(?:^|(?<=\s))\S", text)):
        found = said.fullmatch(text, start)
        if found is not None:
            return text[:start].rstrip(), found
    return text, None
