"""A table whose rows are links: which columns are the two ends.

Each row of ``DisruptionStation`` says that a disruption affects a station.
Such a table means a relation, not a kind of thing. The relation leads from
the rows of one table to those of another, and the row's own key says which
two: that is all it takes, so a table file only names the relation.

An end is a column of the grain that names a row of another table:

* a foreign key names the row it joins;
* a number or code without one names the row of the table that has it as its
  whole key, by the same name and type. That is how a fact's number stands in
  another fact, which no foreign key does.

The relation's domain and range say which end is which. Where both could be,
as in what is part of what, the first in the grain comes first.

A number of a fact can mean a relation too: each stop is part of the train
service with this number. The number then stands for a thing, whose kind is
what the relation leads to. That thing is a row of the table that has the
number as its whole key. Or it has no table at all, and then what the number
``determines`` says that it stands for something: a name or a remark doesn't.
What is determined is about that thing, and not about the row. A link can
determine others too, and they are about the row it joins.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .snapshot import ColumnRole

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from .bind import Pinned
    from .snapshot import Column, Model, Table


@dataclass(frozen=True)
class End:
    """One end of a relation: a column, and the table whose row it names."""

    column: Column
    table: Table


@dataclass(frozen=True)
class Relation:
    """What each row of a table says: one thing's relation to another."""

    iri: str
    subject: End
    object: End

    @property
    def columns(self) -> tuple[Column, Column]:
        """Give the two columns, from first."""
        return self.subject.column, self.object.column


def row_key(table: Table) -> tuple[Column, ...]:
    """Name the columns a row is known by outside the database."""
    return table.natural_keys if table.is_dimension else table.grain_columns


def meant(model: Model, table: Table) -> str | None:
    """Give the relation a table means, or ``None`` when it means none."""
    pinned = model.registry.pinned
    iri = model.expand(table.uri) if table.uri else None
    if pinned is None or iri is None or pinned.kind(iri) != "object":
        return None
    return iri


def of(model: Model, table: Table) -> Relation | None:
    """Read the relation a table means, where both ends are clear."""
    found = read(model, table) if meant(model, table) else None
    return found if isinstance(found, Relation) else None


def read(model: Model, table: Table) -> Relation | str:
    """Read the relation a table means, or say why its ends aren't clear."""
    iri, pinned = meant(model, table), model.registry.pinned
    if iri is None or pinned is None:
        return "it means no relation"
    found = pinned.find(iri)
    entity = found[1] if found else {}
    domain, reach = entity.get("domain") or [], entity.get("range") or []
    ends: list[tuple[End, str]] = []
    unclear: list[str] = []
    for column in table.grain_columns or table.foreign_keys:
        named, why = _named(model, column)
        for other in named:
            kind = _class(model, pinned, other)
            if kind is None:
                why = f"{other.name} doesn't say what its rows are"
            else:
                ends.append((End(column, other), kind))
        if why:
            unclear.append(f"{column.name}: {why}")
    starts = [e for e, k in ends if not domain or pinned.above(k) & {*domain}]
    exact = [e for e, k in ends if not reach or pinned.above(k) & {*reach}]
    # As for a foreign key: a table of parties holds the shippers among them.
    wider = [e for e, k in ends if any(k in pinned.above(r) for r in reach)]
    for goals in (exact, wider):
        pairs = [
            (s, g) for s in starts for g in goals if s.column is not g.column
        ]
        if not pairs:
            continue
        subject, goal = pairs[0]
        for end, others in ((subject, starts), (goal, goals)):
            both = [o.table.name for o in others if o.column is end.column]
            if len(both) > 1:
                return (
                    f"{end.column.name} is the key of {' and of '.join(both)}"
                )
        return Relation(iri, subject, goal)
    leads = " and ".join(
        f"{word} {' or '.join(pinned.label(c) for c in kinds)}"
        for word, kinds in (("from", domain), ("to", reach))
        if kinds
    )
    said = f"it leads {leads}" if leads else "it links two things"
    return f"{said}, and the row's key doesn't name both" + (
        f" ({'; '.join(unclear)})" if unclear else ""
    )


def _named(model: Model, column: Column) -> tuple[list[Table], str]:
    """Find the table whose row a column names, or say why there is none."""
    if column.references is not None:
        target = column.references.target
        return ([target], "") if target else ([], "it joins no table")
    out = [
        other
        for other in model.tables
        if other is not column.table
        and [(k.name, k.type_chain[-1], k.references) for k in row_key(other)]
        == [(column.name, column.type_chain[-1], None)]
    ]
    return out, "" if out else "no table has it as its whole key"


def _class(model: Model, pinned: Pinned, table: Table) -> str | None:
    iri = model.expand(table.uri) if table.uri else None
    return iri if iri and pinned.kind(iri) == "class" else None


# ---------------------------------------------------------------------------
# A number that stands for a thing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Named:
    """The thing that a number of a fact stands for, or a link leads to."""

    column: Column
    #: The kind of thing it is: a class of the vocabulary.
    kind: str
    #: The table with a row for each, or ``None`` when there is none.
    table: Table | None


def leads(model: Model, column: Column) -> tuple[str, ...]:
    """List the kinds of thing the relation a column means leads to."""
    pinned = model.registry.pinned
    entity = _entity(model, column)
    if pinned is None or entity is None or entity.get("kind") != "object":
        return ()
    reach = entity.get("range") or ()
    return tuple(r for r in reach if pinned.kind(r) == "class")


def number(model: Model, column: Column) -> Named | str | None:
    """Say what a number stands for, or why the vocabulary can't say.

    ``None`` for a column that is no such number: it is not a degenerate
    dimension, doesn't mean a relation, or is neither the key of a table nor
    determines anything.
    """
    entity = _entity(model, column)
    pinned = model.registry.pinned
    if (
        pinned is None
        or entity is None
        or entity.get("kind") != "object"
        or column.role != ColumnRole.DEGENERATE_DIMENSION
        or column.enum is not None
        or "uri" in column.type_chain
    ):
        return None
    reach = leads(model, column)
    held = [
        (table, kind)
        for table in _named(model, column)[0]
        if (kind := _class(model, pinned, table))
        and (not reach or _within(pinned, kind, reach))
    ]
    if len(held) > 1:
        return f"it is the key of {' and of '.join(t.name for t, _ in held)}"
    if held:
        return Named(column, held[0][1], held[0][0])
    return _tableless(model, pinned, column, reach)


def _tableless(
    model: Model, pinned: Pinned, column: Column, reach: tuple[str, ...]
) -> Named | str | None:
    """Say what a number without a table stands for, if for anything."""
    if not column.determines:
        return None
    for table in model.tables:
        if _class(model, pinned, table) in reach:
            return (
                f"{table.name} has a row for each, and this is not its key by "
                "the same name and type"
            )
    if len(reach) == 1:
        return Named(column, reach[0], None)
    if reach:
        kinds = " or ".join(pinned.label(r) for r in reach)
        return f"the relation leads to {kinds}, and nothing says which"
    return "the vocabulary doesn't say what kind of thing it leads to"


def stands(model: Model, column: Column) -> Named | str | None:
    """Say what a column names: a row it joins, or what a number stands for.

    For a foreign key it is enough that the other table says what its rows
    are. The link itself may mean nothing.
    """
    pinned = model.registry.pinned
    if pinned is None or column.references is None:
        return number(model, column)
    target = column.references.target
    kind = _class(model, pinned, target) if target is not None else None
    return Named(column, kind, target) if kind else None


def holders(
    model: Model, column: Column, domain: Iterable[str] = ()
) -> Iterator[Named]:
    """Find the things a column is about, when another one determines it.

    Those whose kind the ``domain`` allows: the lot that an award is for
    determines the tender, and the tender its buyer.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    wanted = {*domain}
    for other in column.table.columns:
        if any(ref.target is column for ref in other.determines):
            found = stands(model, other)
            if isinstance(found, Named) and (
                not wanted or pinned.above(found.kind) & wanted
            ):
                yield found


def same_thing(model: Model, table: Table) -> Column | None:
    """Find the link whose row a fact's own row is, seen again.

    One row for each lot, with a link to the lot, and both say that their
    rows are lots: then it says more about that lot, and is no other one.
    """
    pinned, grain = model.registry.pinned, table.grain_columns
    if pinned is None or not table.is_fact or len(grain) != 1:
        return None
    link = grain[0]
    target = link.references.target if link.references else None
    kind = _class(model, pinned, table)
    if target is None or kind is None:
        return None
    return link if _class(model, pinned, target) == kind else None


def owner(model: Model, column: Column) -> Named | None:
    """Find the thing whose property a column is, if it isn't the row's.

    A property that applies to the row and not to the thing stays the
    row's, whatever determines the column.
    """
    if not column.uri:
        return None
    entity = _entity(model, column) or {}
    return next(holders(model, column, entity.get("domain") or ()), None)


def _entity(model: Model, column: Column) -> Mapping[str, Any] | None:
    pinned = model.registry.pinned
    iri = model.expand(column.uri) if column.uri else None
    found = pinned.find(iri) if pinned is not None and iri else None
    return found[1] if found else None


def _within(pinned: Pinned, kind: str, reach: Iterable[str]) -> bool:
    """Say whether things of a kind can be what a relation leads to."""
    return bool(pinned.above(kind) & {*reach}) or any(
        kind in pinned.above(r) for r in reach
    )
