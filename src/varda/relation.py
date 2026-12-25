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
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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
