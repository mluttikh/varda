"""Assertion generation — the model's claims as queries over the data.

Every claim the DDL can be asked not to enforce, written as a query that
returns the rows breaking it and nothing when it holds. This is the other
half of ``--constraints``: turning enforcement off moves a claim out of the
engine, and this is where it moves to.

Three reasons it is worth having even where enforcement is on.

It runs **once per load rather than once per row**. A constraint is checked
on every write for the life of the table; an assertion is checked when the
data changes, which is the moment the answer can differ.

It **reports**. A violated constraint aborts a transaction and names one
row. A violated assertion hands back every offending key and how many rows
carry it, which is what somebody fixing a loader needs.

It is **plain SQL**. `SELECT`, `LEFT JOIN`, `GROUP BY ... HAVING` — no
dialect owns any of it, so a warehouse that cannot enforce a key at all
still gets the check. That is the whole gap: on a lakehouse this file is not
a cheaper alternative to the constraints, it is the only form of them there
is.

Written the long way on purpose. Positional `GROUP BY 1, 2` and
`JOIN ... USING` are both shorter and neither exists in T-SQL, and the
portability is the entire argument.

Nulls follow SQL's reading, which is the one the constraints this replaces
use: a `UNIQUE` key holding a null is not a duplicate, and a null foreign
key is not an orphan. An assertion stricter than the constraint it stands in
for would report rows the database would have accepted, and a check that
cries wolf is one people switch off.

An enum column's code list is here too. It is a `CHECK` in the DDL only
where the engine has one and the level asks for it, so this is where it
lands everywhere else — and on Snowflake, which has no `CHECK` at all, the
only place it exists.

Nothing here asserts `NOT NULL` on an ordinary column. That is never dropped
at any level, so there is nothing to relocate — and asserting it anyway would
be this file starting to make claims of its own, which is the line it must
not cross. The width of a text is the same everywhere but on DuckDB, which
accepts `VARCHAR(20)` and stores a longer text without a word. There the DDL
states it and nothing holds it, so for that dialect it is a query here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import analysis
from .gen_sql import (
    DEFAULT_DIALECT,
    DIALECTS,
    bounded,
    codes_list,
    located,
    qualified,
    quoted,
    within,
)

if TYPE_CHECKING:
    from .ext import Context
    from .gen_sql import Dialect
    from .snapshot import Column, Model, Table

#: Prefix for a claim's comment, so a violation found by running the file
#: can be traced back to the model that stated it.
LABEL = "-- "

#: Ends a query that counts over a whole table. `count(*)` without a
#: `GROUP BY` answers with a row even when it counted nothing, so without
#: this a claim that holds would return a row saying 0. Standard SQL takes
#: such a query as one group, and a group that fails `HAVING` is not
#: returned.
ANY = "HAVING count(*) > 0;"


def _not_null(columns: tuple[Column, ...]) -> list[str]:
    """Render the predicate excluding rows SQL would never call duplicates.

    One line per column rather than one long conjunction. A compound grain
    runs past the width a terminal shows at three columns, and generated
    output is read by people even though it is written by a machine.
    """
    return [
        f"{'WHERE' if i == 0 else '  AND'} {quoted(c.physical)} IS NOT NULL"
        for i, c in enumerate(columns)
    ]


def _duplicates(
    table: Table, schema: str, columns: tuple[Column, ...], label: str
) -> str:
    """Render one uniqueness claim as a query for the rows that break it."""
    names = ", ".join(quoted(c.physical) for c in columns)
    return "\n".join(
        [
            f"{LABEL}{table.physical}: {label} ({names})",
            f'SELECT {names}, count(*) AS "row_count"',
            f"FROM {qualified(schema, table.physical)}",
            *_not_null(columns),
            f"GROUP BY {names}",
            "HAVING count(*) > 1;",
        ]
    )


def _populated(table: Table, schema: str, column: Column) -> str:
    """Render the half of a primary key that is not about uniqueness."""
    return "\n".join(
        [
            f"{LABEL}{table.physical}: {column.physical} is populated",
            'SELECT count(*) AS "nulls"',
            f"FROM {qualified(schema, table.physical)}",
            f"WHERE {quoted(column.physical)} IS NULL",
            ANY,
        ]
    )


def _orphans(
    fk: Column, place: analysis.Placement, target: Table, key: Column
) -> str:
    """Render one foreign key as a query for the rows with no target row.

    Aliased `src` and `tgt` rather than by initial, so a dimension that
    references itself — a reporting line, a parent product — joins to two
    distinct names instead of to one ambiguous one. The target is named
    where it is, which for an imported table the run does not create may be
    another database: the one check of the reference there is.
    """
    source = fk.table
    return "\n".join(
        [
            (
                f"{LABEL}{source.physical}.{fk.physical} -> "
                f"{target.physical}.{key.physical}"
            ),
            'SELECT count(*) AS "orphans"',
            f'FROM {located(place, source)} AS "src"',
            f'LEFT JOIN {located(place, target)} AS "tgt"',
            (
                f'       ON "src".{quoted(fk.physical)} '
                f'= "tgt".{quoted(key.physical)}'
            ),
            f'WHERE "src".{quoted(fk.physical)} IS NOT NULL',
            f'  AND "tgt".{quoted(key.physical)} IS NULL',
            ANY,
        ]
    )


def _outside(table: Table, schema: str, column: Column) -> str:
    """Render one enum column's code list as a query for the other values.

    Each value outside the list once, with how many rows hold it, because
    the fix is per value — a code the list is missing, or a loader writing
    `Road` for `ROAD` — and not per row.
    """
    name = quoted(column.physical)
    return "\n".join(
        [
            (
                f"{LABEL}{table.physical}: {column.physical} holds only "
                f"codes of {column.range}."
            ),
            f"{LABEL}Each row is another value. Correct it, or add it to the",
            f"{LABEL}list: in the vocabulary, if that is where the codes are.",
            f'SELECT {name}, count(*) AS "row_count"',
            f"FROM {qualified(schema, table.physical)}",
            f"WHERE {name} IS NOT NULL",
            f"  AND {name} NOT IN (",
            f"{codes_list(column, '      ')})",
            f"GROUP BY {name};",
        ]
    )


def _out_of_bounds(table: Table, schema: str, column: Column) -> str:
    """Render one number column's bounds as a query for the rows outside.

    A count rather than each value, unlike a code list's: a bound is broken
    by a measurement, and the values are as many as the rows.
    """
    name = quoted(column.physical)
    return "\n".join(
        [
            (
                f"{LABEL}{table.physical}: {column.physical} lies "
                f"{analysis.within(column)}"
            ),
            'SELECT count(*) AS "outside"',
            f"FROM {qualified(schema, table.physical)}",
            f"WHERE {name} IS NOT NULL",
            f"  AND NOT ({within(column, name)})",
            ANY,
        ]
    )


def _too_long(table: Table, schema: str, column: Column, length: str) -> str:
    """Render one text column's length as a query for the longer values.

    Each value once, as with a code list: the fix is a longer column or a
    shorter text, and it takes the text to know which.
    """
    name = quoted(column.physical)
    size = length.format(name=name)
    return "\n".join(
        [
            (
                f"{LABEL}{table.physical}: {column.physical} has at most "
                f"{column.max_length} characters"
            ),
            f'SELECT {name}, {size} AS "length", count(*) AS "row_count"',
            f"FROM {qualified(schema, table.physical)}",
            f"WHERE {size} > {column.max_length}",
            f"GROUP BY {name};",
        ]
    )


def _unread(table: Table, schema: str, column: Column, unread: str) -> str:
    """Render the count of rows whose variant is a JSON text nobody read.

    `INSERT` takes the text without a word, and stores it as one long string.
    Then `payload.kind` finds nothing in it, and it is as slow as text.
    """
    name = quoted(column.physical)
    return "\n".join(
        [
            (
                f"{LABEL}{table.physical}: {column.physical} holds no JSON as "
                "text; load it with CAST(CAST(… AS JSON) AS VARIANT)"
            ),
            'SELECT count(*) AS "row_count"',
            f"FROM {qualified(schema, table.physical)}",
            f"WHERE {unread.format(name=name)}",
            "HAVING count(*) > 0;",
        ]
    )


def _taken(table: Table, schema: str, sql: Dialect) -> list[str]:
    """Ask for the values an engine takes and shouldn't."""
    out: list[str] = []
    if sql.text_length:
        out += [
            _too_long(table, schema, c, sql.text_length)
            for c in table.columns
            if c.max_length is not None and c.enum is None
        ]
    if sql.unread_json:
        out += [
            _unread(table, schema, c, sql.unread_json)
            for c in table.columns
            if analysis.storage(c) == "variant"
        ]
    return out


def _for_table(
    table: Table, place: analysis.Placement, sql: Dialect | None
) -> list[str]:
    """Every assertion one table's own declarations produce, in model order.

    The primary key first, because it is the table's identity and the only
    claim `--constraints none` drops without leaving a comment behind. Then
    what the model says is unique, then what it says it references, then
    the codes an enum column may hold — the order the DDL states them in,
    so the two files can be read side by side. Last what the engine leaves to
    somebody else: how long a text may be, and JSON that is still a text. A
    column of codes is as wide as its codes, which are checked already.
    """
    schema = place.schema
    out: list[str] = []
    for key in table.surrogate_keys:
        out.append(_duplicates(table, schema, (key,), "PRIMARY KEY"))
        out.append(_populated(table, schema, key))
    out += [
        _duplicates(table, schema, columns, "UNIQUE")
        for columns in analysis.unique_claims(table)
    ]
    for fk in table.foreign_keys:
        found = analysis.reference(fk)
        if found is None:
            continue  # P001 reports why
        out.append(_orphans(fk, place, found.table, found.key))
    out += [
        _outside(table, schema, c)
        for c in table.columns
        if c.enum is not None and c.enum.codes
    ]
    out += [_out_of_bounds(table, schema, c) for c in bounded(table)]
    if sql is not None:
        out += _taken(table, schema, sql)
    return out


def generate(
    model: Model,
    schema: str = "mart",
    imported: str | None = None,
    dialect_name: str = DEFAULT_DIALECT,
) -> str:
    """Render every claim in the model as one runnable script.

    Of the tables the run creates: one ``imported`` says is already
    elsewhere is checked by the run that creates it. An engine that isn't in
    :data:`~varda.gen_sql.DIALECTS` gets the file too, as it is plain SQL.
    """
    sql = DIALECTS.get(dialect_name)
    place = analysis.Placement(schema, imported)
    header = [
        "-- Generated by varda. Do not edit.",
        f"-- Source: {model.source.name}",
        "--",
        "-- Every claim the model states that a database can be asked not",
        "-- to enforce, as a query returning the rows that break it. Each",
        "-- one returns nothing when the claim holds.",
        "--",
        "-- Run after a load, not on every write. Nulls follow SQL's",
        "-- reading: a key holding a null is not a duplicate, and a null",
        "-- foreign key is not an orphan.",
        "",
        "",
    ]
    blocks = [
        block
        for table in place.tables(analysis.creation_order(model))
        for block in _for_table(table, place, sql)
    ]
    if not blocks:
        # A model with no keys and no references states nothing this file
        # can carry. Saying so beats an empty file, which reads as a
        # generator that failed quietly.
        blocks = ["-- This model states no claim that a database enforces."]
    return "\n".join(header) + "\n\n".join(blocks) + "\n"


def run(ctx: Context) -> dict[str, str]:
    """Run this generator and return its artifacts."""
    opts = ctx.options
    return {
        "sql/assertions.sql": generate(
            ctx.model, opts.schema, opts.imported, opts.dialect
        )
    }
