"""Read a ``CHECK`` as a list of codes, or as the bounds of a number.

Everything else a ``CHECK`` can say has no place in a table file.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .found import Column, Table

#: What a constraint compares: a column, quoted in any engine's way.
_NAMED = r'\(*(?:["`\[](?P<quoted>[^"`\]]+)["`\]]|(?P<name>\w+))\)*'
_NUMBER = r"\(*(?P<{}>-?\d+(?:\.\d+)?)\)*"
_CODES = re.compile(
    _NAMED + r"\s+IN\s*\((?P<codes>\s*'(?:[^']|'')*'"
    r"(?:\s*,\s*'(?:[^']|'')*')*)\s*\)\)*",
    re.IGNORECASE,
)
_BETWEEN = re.compile(
    _NAMED
    + r"\s+BETWEEN\s+"
    + _NUMBER.format("low")
    + r"\s+AND\s+"
    + _NUMBER.format("high"),
    re.IGNORECASE,
)
_BOUND = re.compile(_NAMED + r"\s*(?P<op>>=|<=)\s*" + _NUMBER.format("at"))


def codes(table: Table, text: str) -> tuple[Column | None, tuple[str, ...]]:
    """Read ``kind IN ('A', 'B')``: the column, and the codes it lists."""
    found = _CODES.fullmatch(text)
    if found is None:
        return None, ()
    return _compared(table, found), tuple(
        c.replace("''", "'")
        for c in re.findall(r"'((?:[^']|'')*)'", found["codes"])
    )


def _compared(table: Table, found: re.Match[str]) -> Column | None:
    """Find the column that a constraint compares, in any case."""
    name = found["quoted"] or found["name"]
    alike = [
        c
        for c in table.columns.values()
        if c.name.casefold() == name.casefold()
    ]
    return table.columns.get(name) or (alike[0] if len(alike) == 1 else None)


def bounds(table: Table, text: str) -> tuple[Column | None, dict[str, str]]:
    """Read a constraint as one column's bounds; no column if it is another."""
    if between := _BETWEEN.fullmatch(text):
        return _compared(table, between), {
            "minimum": between["low"],
            "maximum": between["high"],
        }
    found: dict[str, str] = {}
    columns: set[Column | None] = set()
    for part in re.split(r"\s+AND\s+", text, flags=re.IGNORECASE):
        bound = _BOUND.fullmatch(part)
        word = "minimum" if bound and bound["op"] == ">=" else "maximum"
        if bound is None or word in found:
            return None, {}
        found[word] = bound["at"]
        columns.add(_compared(table, bound))
    return (columns.pop() if len(columns) == 1 else None), found
