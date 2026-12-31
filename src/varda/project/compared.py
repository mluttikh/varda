"""``varda compare``: whether a DuckDB database has the tables of the model.

What the model stands for is what its own DDL makes, run in memory and read
from the same catalog as the database. A constraint is compared only where
the project's options ask the database to hold it: ``constraints: none`` says
that the load does, and `sql/assertions.sql` asks the data.

What a table file can't say is a remark, and no difference: nobody could
make the two agree.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from varda import gen_sql

from . import from_duckdb, limits
from .found import Found, ImportFailedError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from varda.ext import Options
    from varda.snapshot import Model

    from .found import Column, Table

#: DuckDB's own dialect, whatever the project generates for.
_DIALECT = "duckdb"
#: Where a table is when nothing says otherwise.
_DEFAULT = "main"


@dataclass
class Comparison:
    """How a database and a model differ."""

    #: What differs, by the table it is about.
    differs: dict[str, list[str]] = field(default_factory=dict)
    #: What a table file can't say, or what was not compared.
    remarks: list[str] = field(default_factory=list)
    #: The tables that only the database has.
    apart: list[str] = field(default_factory=list)
    #: How many tables of the model the database has.
    both: int = 0


def compare(model: Model, options: Options, path: str) -> Comparison:
    """Compare a database file with the tables that the model makes."""
    rule = gen_sql.enforcement(
        options.constraints, gen_sql.dialect(_DIALECT), options.checks
    )
    wanted = from_duckdb.made_by(
        gen_sql.generate(
            model,
            options.schema,
            _DIALECT,
            options.constraints,
            keys=options.surrogate_keys,
            enums=options.enums,
            imported=options.imported,
            checks=options.checks,
        )
    )
    there = _within(from_duckdb.read(path), options.schema or _DEFAULT)
    tables = {t.name.casefold(): t for t in there.tables}
    views = {t.name.casefold(): t for t in there.views}
    lists = {
        (t.physical, c.physical): c.enum.name
        for t in model.tables
        for c in t.columns
        if c.enum is not None
    }
    out = Comparison()
    if clash := there.clash(options.schema):
        out.remarks.append(clash)
    for mine in wanted.tables:
        name = mine.name.casefold()
        table = tables.get(name) or views.get(name)
        if table is None:
            out.differs[mine.name] = ["is not in the database"]
            continue
        out.both += 1
        found = _columns(mine, table, out, lists)
        if name in tables:
            found += _constraints(mine, table, rule, out)
        else:
            out.remarks.append(
                f"{mine.name} is a view, so only its columns are compared"
            )
        if found:
            out.differs[mine.name] = found
    known = {t.name.casefold() for t in wanted.tables}
    out.apart = [t.name for n, t in tables.items() if n not in known]
    return out


def _within(found: Found, schema: str) -> Found:
    """Keep the tables of the schema that the project names."""
    every = [*found.tables, *found.views]
    schemas = sorted({t.schema for t in every})
    if schema not in schemas:
        there = f"; its tables are in {', '.join(schemas)}" if schemas else ""
        msg = (
            f"the database has no tables in the schema {schema}{there}. Name "
            "it with --schema, or as schema: under options: in varda.yaml"
        )
        raise ImportFailedError(msg)
    return Found(
        [t for t in found.tables if t.schema == schema],
        found.options,
        [t for t in found.views if t.schema == schema],
        found.database,
    )


# --- columns --------------------------------------------------------------


def _by_name(table: Table) -> dict[str, Column]:
    """Find a column in any case, as DuckDB does."""
    return {c.name.casefold(): c for c in table.columns.values()}


def _columns(
    mine: Table,
    table: Table,
    out: Comparison,
    lists: Mapping[tuple[str, str], str],
) -> list[str]:
    """Compare which columns there are, and what each one holds.

    ``lists`` has the code list of each column of the model that has one.
    """
    ours, theirs = _by_name(mine), _by_name(table)
    said = _sides(
        "has no column",
        [c.name for n, c in ours.items() if n not in theirs],
        "has a column that the model doesn't",
        [c.name for n, c in theirs.items() if n not in ours],
    )
    for one, other in _both(ours, theirs):
        if one.codes is not None and other.codes is not None:
            said += _codes(
                one.name, one.codes.values, other.codes.values, "its type"
            )
        elif one.stored != other.stored:
            if _unsayable(one, other):
                out.remarks.append(
                    f"{other} is {other.stored}, which a table file can't "
                    f"say; the model has {_called(one)}"
                )
            else:
                said.append(
                    f"{one.name} is {_called(other)}, and {_called(one)} in "
                    f"the model{_stored(one, other, lists)}"
                )
    return sorted(said)


def _both(
    ours: Mapping[str, Column], theirs: Mapping[str, Column]
) -> list[tuple[Column, Column]]:
    """Pair the columns that both sides have, in the model's order."""
    return [(c, theirs[n]) for n, c in ours.items() if n in theirs]


def _stored(
    mine: Column, other: Column, lists: Mapping[tuple[str, str], str]
) -> str:
    """Say how the code list could be stored as the database has it."""
    named = lists.get((mine.table.name, mine.name))
    if named is None or "text" not in {mine.kind, other.kind}:
        return ""
    if (mine.codes is None) == (other.codes is None):
        return ""
    word = "text" if other.codes is None else "enum"
    return f"; or set storage: {word} in the code list {named}"


def _called(column: Column) -> str:
    """Name a type, and not each code of one that lists them."""
    return "an ENUM" if column.codes is not None else column.stored


def _unsayable(mine: Column, other: Column) -> bool:
    """Say whether the model has the nearest that a table file can say."""
    if not other.kind:
        return True
    near = {"float": "double"}
    return bool(other.lost) and (
        near.get(other.kind, other.kind),
        other.precision,
        other.scale,
    ) == (mine.kind, mine.precision, mine.scale)


def _codes(
    name: str, mine: Iterable[str], theirs: Iterable[str], where: str
) -> list[str]:
    """Compare two lists of codes, in any order."""
    return [
        f"{name}: {line}"
        for line in _sides(
            f"{where} doesn't allow",
            sorted(set(mine) - set(theirs)),
            f"{where} allows what the model doesn't",
            sorted(set(theirs) - set(mine)),
        )
    ]


def _sides(
    lacks: str, missing: Iterable[str], has: str, extra: Iterable[str]
) -> list[str]:
    """Say what one side has and the other doesn't, each in one line."""
    return [
        f"{said}: {', '.join(names)}"
        for said, names in ((lacks, list(missing)), (has, list(extra)))
        if names
    ]


# --- constraints ----------------------------------------------------------


def _constraints(
    mine: Table, table: Table, rule: gen_sql.Enforcement, out: Comparison
) -> list[str]:
    """Compare what the database holds of each row."""
    ours, theirs = _by_name(mine), _by_name(table)
    both = _both(ours, theirs)
    said = _sides(
        "allows null, and the model doesn't, in",
        [one.name for one, other in both if other.nullable > one.nullable],
        "refuses null, and the model doesn't, in",
        [one.name for one, other in both if one.nullable > other.nullable],
    )
    if rule.keys:
        said += _numbered(mine, table)
        said += _unique(mine, table, every=rule.unique)
    if rule.references:
        said += _sides(
            "has no foreign key",
            _only(
                {k: v for k, v in _leads(mine).items() if k[0] in theirs},
                _leads(table),
            ),
            "has a foreign key that the model doesn't",
            _only(_leads(table), _leads(mine)),
        )
    if rule.checks:
        said += _checks(mine, table, out)
    return said


def _numbered(mine: Table, table: Table) -> list[str]:
    """Compare who gives a surrogate key its value."""
    ours, theirs = mine.numbered, table.numbered
    if ours is not None and theirs is None:
        return [f"doesn't number {ours.name}, and the model does"]
    if theirs is not None and ours is None:
        said = f"numbers {theirs.name}, and in the model the load does"
        return [f"{said}; or set surrogate-keys: sequence"]
    return []


def _unique(mine: Table, table: Table, *, every: bool) -> list[str]:
    """Compare what tells rows apart, a primary key being one way to.

    The key of a fact is a unique key in the model, and many a database has
    it as the primary key. Both refuse the same rows. Without ``every``, only
    the primary keys of the model count, as the DDL has no more than those.
    """
    there = _by_name(table)
    # That a column isn't there is said already.
    ours = {k: said for k, said in _apart(mine).items() if k <= there.keys()}
    theirs = _apart(table)
    return _sides(
        "doesn't keep unique",
        _only(ours, theirs),
        "keeps unique what the model doesn't",
        _only(theirs, ours) if every else (),
    )


def _apart(table: Table) -> dict[frozenset[str], str]:
    """List the keys: the columns in any order, and how to write them."""
    keys = [columns for _, columns in table.unique]
    keys += [[c.name for c in table.key]] if table.key else []
    return {
        frozenset(n.casefold() for n in key): f"({', '.join(key)})"
        for key in keys
    }


def _leads(table: Table) -> dict[tuple[str, str], str]:
    """List the foreign keys: from which column to which."""
    out = {}
    for column in table.columns.values():
        for reference in column.references:
            to = str(reference.target or reference.said)
            key = (column.name.casefold(), to.casefold())
            out[key] = f"{column.name} to {to}"
    return out


def _only(one: Mapping[Any, str], other: Mapping[Any, str]) -> list[str]:
    """Say what one side has and the other doesn't."""
    return [said for key, said in one.items() if key not in other]


def _checks(mine: Table, table: Table, out: Comparison) -> list[str]:
    """Compare the code lists and the bounds that a ``CHECK`` holds."""
    ours, theirs = _Checks(mine), _Checks(table)
    out.remarks += [
        f"{table.name} has a CHECK that a table file can't say: {text}"
        for text in theirs.others
    ]
    said = []
    for name, column in _by_name(mine).items():
        if name not in _by_name(table):
            continue
        one, other = ours.codes.get(name), theirs.codes.get(name)
        if one is not None and other is not None:
            said += _codes(column.name, one, other, "its CHECK")
        elif one is not None and _by_name(table)[name].codes is None:
            said.append(f"{column.name}: no CHECK holds its codes")
        elif other is not None and column.codes is None:
            said.append(
                f"{column.name}: a CHECK lists codes, and the model has none"
            )
        for word in ("minimum", "maximum"):
            here = ours.bounds.get((name, word))
            there = theirs.bounds.get((name, word))
            if here != there:
                said.append(
                    f"{column.name}: the {word} is {_bound(there)}, and "
                    f"{_bound(here)} in the model"
                )
    return said


def _bound(value: Decimal | None) -> str:
    return "not there" if value is None else str(value)


class _Checks:
    """What the ``CHECK`` constraints of a table say, column by column."""

    def __init__(self, table: Table) -> None:
        self.codes: dict[str, set[str]] = {}
        self.bounds: dict[tuple[str, str], Decimal] = {}
        self.others: list[str] = []
        for text in table.checks:
            column, codes = limits.codes(table, text)
            if column is not None:
                self.codes[column.name.casefold()] = set(codes)
                continue
            column, bounds = limits.bounds(table, text)
            if column is None:
                self.others.append(text)
                continue
            for word, value in bounds.items():
                self.bounds[column.name.casefold(), word] = Decimal(value)
