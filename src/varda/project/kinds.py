"""What kind of table each one is, for ``varda import``.

A name such as ``fct_sale`` says it. Else the foreign keys do: what others
reference is a dimension, and what only references others is a fact. But a
pipeline that makes its tables from queries declares no keys, and DuckDB files
are often published without them. Then the names of the columns are what is
left: a ``customer_id`` in one table is the key of ``customers`` in another.

Each answer comes with its reason, because the import says which it was.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .reader import snake

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from .found import Column, Table

#: What a table's name says about its kind, before or after its own name.
_KIND = {
    "dimension": r"dim(?:ension)?",
    "fact": r"fct|facts?",
    "bridge": r"bridge|brg",
}
#: A number with such a name stands for something, and is not a measure.
IDENTIFIES = re.compile(
    r"(?:.*_)?(?:key|id|sk|fk|code|number|no|nr|year)", re.IGNORECASE
)
#: What a version column may be called, and the types it then has.
_VERSION_NAMES = {
    "valid_from": r"(?:row_)?(?:valid|effective|start)_(?:from|date|at)",
    "valid_to": r"(?:row_)?(?:valid|effective|expir\w+|end)_(?:to|date|at)",
    "is_current": r"(?:is_)?current(?:_flag|_row)?|is_current_row",
}
#: What a number is called that says when.
_PERIOD = re.compile(
    r"(?:.*_)?(?:year|quarter|month|week|day|date)", re.IGNORECASE
)
_MOMENTS = ("date", "timestamp", "timestamptz")
#: The kinds of number, and those that are whole. An amount is one of the
#: others: a whole number in a dimension is often a size or an order.
_WHOLE = frozenset({"integer", "bigint"})
_AMOUNTS = frozenset({"decimal", "float", "double"})
NUMBERS = _WHOLE | _AMOUNTS


@dataclass(frozen=True)
class _Link:
    """A column that leads to the key of another table."""

    column: Column
    target: Table
    declared: bool


class Kinds:
    """The kinds of the tables of one schema."""

    def __init__(self, tables: Sequence[Table]) -> None:
        """Find the keys, and what leads to them."""
        self._own = {t.name: _own_key(t) for t in tables}
        #: The keys a column's name can end with.
        self._keys: dict[str, list[Column]] = {}
        for table in tables:
            key = self._own[table.name]
            if key is not None:
                for name in called(key, table):
                    self._keys.setdefault(name, []).append(key)
        self._links = {
            t.name: self._declared(t) or self._named(t) for t in tables
        }
        self._declared_to = self._led_to(declared=True)
        self._named_to = self._led_to(declared=False)

    def of(self, table: Table) -> tuple[str, str]:
        """Read a table's kind from its shape, and say why."""
        links = self._links[table.name]
        declared = any(link.declared for link in links)
        if table.name in self._declared_to:
            return "dimension", "another table references it"
        if not declared and (by := self._named_to.get(table.name)):
            return "dimension", f"{by} leads to it, by its name"
        if not links:
            return _alone(table)
        if len(links) == 2 and len(table.columns) <= 3:  # noqa: PLR2004 - a pair
            return "bridge", "it is little more than two references"
        if declared:
            return "fact", "it references others and none references it"
        first = links[0]
        return "fact", (
            f"its {first.column.name} leads to {first.target.name}, by its "
            "name, and nothing leads to it"
        )

    def _declared(self, table: Table) -> list[_Link]:
        """List the columns with a foreign key."""
        return [
            _Link(c, c.references[0].target.table, declared=True)
            if c.references[0].target
            else _Link(c, table, declared=True)
            for c in table.columns.values()
            if c.references
        ]

    def _named(self, table: Table) -> list[_Link]:
        """List the columns that are called as the key of another table is."""
        out = []
        for column in table.columns.values():
            if column is self._own[table.name]:
                continue
            keys = next(self._ending(column), None)
            if keys is not None:
                out.append(_Link(column, keys[0].table, declared=False))
        return out

    def _ending(self, column: Column) -> Iterator[list[Column]]:
        """Find the keys a name ends with, the longest first."""
        name = column.name.lower()
        while name:
            keys = [
                k
                for k in self._keys.get(name, ())
                if k.table is not column.table and alike(k, column)
            ]
            if keys:
                yield keys
            name = name.partition("_")[2]

    def _led_to(self, *, declared: bool) -> dict[str, Column]:
        """Say which tables a column leads to, with the first that does."""
        out: dict[str, Column] = {}
        for links in self._links.values():
            for link in links:
                own = link.target is link.column.table
                if link.declared is declared and not own:
                    out.setdefault(link.target.name, link.column)
        return out


def _alone(table: Table) -> tuple[str, str]:
    """Say what a table is that nothing leads to or from.

    With a date in its key and amounts in its rows it is a snapshot: a
    dimension's member is not another one each day. Unless its dates are those
    of its versions.
    """
    dated = next((c for c in table.key if _is_period(c)), None)
    amount = next(
        (
            c
            for c in table.columns.values()
            if c.kind in _AMOUNTS
            and c not in table.key
            and IDENTIFIES.fullmatch(c.name) is None
        ),
        None,
    )
    if dated is None or amount is None or versions(table):
        return "dimension", "it references no table"
    return "fact", (
        f"it has {dated.name} in its key, and amounts such as {amount.name}"
    )


def _is_period(column: Column) -> bool:
    """Say whether it holds a date, or a year or a month as a number."""
    return column.kind in _MOMENTS or (
        column.kind in _WHOLE and _PERIOD.fullmatch(column.name) is not None
    )


def named_kind(name: str) -> tuple[str, str, str]:
    """Read a table's kind from its name: the kind, the start, the rest."""
    for kind, words in _KIND.items():
        if found := re.fullmatch(rf"((?:{words})_)(.+)", name, re.IGNORECASE):
            return kind, found[1], found[2]
        titled = re.fullmatch(rf"((?i:{words}))([A-Z].*)", name)
        if titled and name[0].isupper() and not name.isupper():
            return kind, titled[1], titled[2]
        if found := re.fullmatch(rf"(.+)_(?:{words})", name, re.IGNORECASE):
            return kind, "", found[1]
    return "", "", name


def versions(table: Table) -> dict[str, Column]:
    """Find the version columns, if it has a start and another one."""
    out: dict[str, Column] = {}
    for word, pattern in _VERSION_NAMES.items():
        typed = ("boolean",) if word == "is_current" else _MOMENTS
        found = [
            c
            for c in table.columns.values()
            if re.fullmatch(pattern, c.name, re.IGNORECASE) and c.kind in typed
        ]
        if len(found) == 1:
            out[word] = found[0]
    return out if "valid_from" in out and len(out) > 1 else {}


def whole(column: Column) -> bool:
    """Say whether a column holds whole numbers, however wide."""
    return column.kind in _WHOLE or (
        column.kind == "decimal"
        and column.precision is not None
        and not column.scale
    )


def alike(one: Column, other: Column) -> bool:
    """Say whether two columns can hold the same key, whatever the size."""
    return one.kind == other.kind or (whole(one) and whole(other))


# --- keys, by their names -------------------------------------------------


def likely_key(table: Table) -> Column | None:
    """Find the key that varda can take over, where none is declared.

    An ``_id`` may well be the source's, and is in each version of a row. So
    it counts only for a number or a uuid, where there are no versions.
    """
    for column in _by_name(table):
        if re.fullmatch(r".+_(?:key|sk)", column.name, re.IGNORECASE):
            return column
        if not versions(table) and (whole(column) or column.kind == "uuid"):
            return column
    return None


def called(key: Column, table: Table) -> list[str]:
    """Say how the name of a reference to a key ends.

    A key called ``id`` says nothing, so it needs the name of its table.
    """
    name = key.name.lower()
    return [name] if "_" in name else [f"{s}_{name}" for s in _stems(table)]


def _own_key(table: Table) -> Column | None:
    """Find what tells the rows apart, whoever gave it.

    Whether varda can take it over doesn't matter here, so a text counts.
    A date tells days apart, and says nothing about another table.
    """
    if table.key:
        key = table.key[0] if len(table.key) == 1 else None
        return key if key is None or key.kind not in _MOMENTS else None
    return next(_by_name(table), None)


def _by_name(table: Table) -> Iterator[Column]:
    """List the columns that a table's name says are its key."""
    named = {c.name.lower(): c for c in table.columns.values()}
    stems = _stems(table)
    for end in ("key", "sk", "id"):
        for stem in stems:
            if found := named.get(f"{stem}_{end}"):
                yield found
    if found := named.get("id"):
        yield found


def _stems(table: Table) -> list[str]:
    """Give a table's name as its key has it, so also of one: ``customer``."""
    _, _, rest = named_kind(table.name)
    out = [snake(rest).lower(), table.name.lower()]
    for name in list(out):
        if name.endswith("ies"):
            out.append(f"{name[:-3]}y")
        if name.endswith("es"):
            out.append(name[:-2])
        if name.endswith("s"):
            out.append(name[:-1])
    return list(dict.fromkeys(out))
