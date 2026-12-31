"""Hints — queries about what may be a mistake in the data, and may not be.

The assertions and the expectations hold what a model claims, so a row they
return is a fault. These return a row where the data looks as if a claim is
wrong, and only somebody who knows the data can tell. So they are in a file
of their own, which no pipeline should fail on.

**An amount that is repeated.** *Additive* says that a sum over any dimension is
right, and no rule can check that. The usual way for it to be wrong shows in the
rows, though: an amount for the whole, repeated on each of its parts. The
total of an order stands on each of its lines, or the value of a lot is given
to each of its winners. A sum counts it once for every part.

So for each column of the grain, the query takes the rows that differ in that
column only, and counts the groups in which they all have the same amount.
Where the column names a part of something else, as a lot is known by its
tender, it does the same for the parts of one whole. Equal amounts can be right
too, as for two lines with the same price. How many of the groups it holds for,
and how much a sum counts again, says a lot.

Not for a whole number. Those are mostly counts, and small ones are equal by
chance all the time. Nor for a zero.

**What is empty, and when.** A column that may be empty can be empty in one row
in a hundred or in half of them, and the model doesn't say. Both are right. So
for each fact there is one query, with a row for each year and the percentage
that is empty in each such column. It gives no judgement. A limit would need a
number that nobody knows before looking, and a comparison with other years
misses what is empty in all of them.

**A code that came or went.** A code list says which codes there are, and not
that one of them was replaced years ago. The query gives the first and the last
day of each code that stopped before the last year, or that began in the last
five. In a catalogue of seventy years nearly every code came later than the
first one, so an older beginning says little. The days are those of a fact: its
own codes, and those of the dimensions it links to. A dimension that several
facts link to is asked about once, by the fact with one row for each member if
there is one.

The year of a fact is that of the first date it always has. It is read from the
text of the day, since the engines have no name for it in common.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import analysis
from .claims import agreeing
from .gen_assertions import LABEL
from .gen_sql import located, quoted
from .snapshot import Additivity, FactType

if TYPE_CHECKING:
    from .ext import Context
    from .snapshot import Column, Model, Table

#: The artifact this generator writes.
ARTIFACT = "sql/hints.sql"

#: What the file says for a model there is nothing to ask about.
NOTHING = "-- There is nothing to ask about in this model."


@dataclass(frozen=True)
class When:
    """The date that says when a row of a fact is from."""

    #: The column of the fact: a link to a calendar, or a date itself.
    column: Column
    #: The day, as SQL, where the fact is `f` and its calendar `d`.
    day: str
    #: The join that the day needs, or nothing.
    join: str


def _is_step(table: Table) -> bool:
    return table.fact_type == FactType.ACCUMULATING_SNAPSHOT


def _day_of(column: Column) -> Column | None:
    """Find the day a link leads to, where it leads to a calendar."""
    found = analysis.reference(column)
    keys = found.table.natural_keys if found is not None else ()
    return keys[0] if len(keys) == 1 and analysis.is_dated(keys[0]) else None


def when(table: Table, place: analysis.Placement) -> When | None:
    """Find the first date a fact always has, or else its first date."""
    dated = [c for c in table.columns if analysis.is_dated(c) or _day_of(c)]
    if not dated:
        return None
    column = next((c for c in dated if c.required), dated[0])
    own = f"f.{quoted(column.physical)}"
    day, found = _day_of(column), analysis.reference(column)
    if day is None or found is None:
        return When(column, f"CAST({own} AS DATE)", "")
    join = f"\n  LEFT JOIN {located(place, found.table)} AS d"
    join += f"\n    ON d.{quoted(found.key.physical)} = {own}"
    return When(column, f"CAST(d.{quoted(day.physical)} AS DATE)", join)


def _year(day: str) -> str:
    """Render the year of a day, in a way that every engine reads."""
    return f"LEFT(CAST({day} AS VARCHAR(10)), 4)"


def empty(table: Table, place: analysis.Placement) -> str | None:
    """Render how much is empty in a fact, for each year."""
    may = [c for c in table.columns if not c.required]
    at = when(table, place)
    if at is not None:
        may = [c for c in may if c is not at.column]
    if not may:
        return None
    # The steps of a process first: those say how far the rows got.
    if _is_step(table):
        may.sort(key=lambda c: _day_of(c) is None)
    names = [quoted(c.physical) for c in may]
    asked = f"{table.physical}: how many percent of each column is empty"
    parts = [f"f.{n}" for n in names]
    out = ['count(*) AS "row_count"']
    out += [
        f"CAST(100.0 * (count(*) - count({n})) / count(*)"
        f" AS DECIMAL(4, 1)) AS {n}"
        for n in names
    ]
    join, ending = "", ["HAVING count(*) > 0"]
    if at is not None:
        asked += f", by the year of {quoted(at.column.physical)}"
        parts.insert(0, f'{_year(at.day)} AS "in_year"')
        out.insert(0, '"in_year"')
        join, ending = at.join, ['GROUP BY "in_year"', 'ORDER BY "in_year"']
    selected, shown = ",\n    ".join(parts), ",\n  ".join(out)
    source = located(place, table)
    missing = "\n    OR ".join(f"{n} IS NULL" for n in names)
    return (
        "\n".join(  # noqa: S608
            [
                f"{LABEL}{asked}?",
                "WITH asked AS (",
                f"  SELECT {selected}",
                f"  FROM {source} AS f{join}",
                ")",
                f"SELECT {shown}",
                "FROM asked",
                "WHERE EXISTS (",
                "  SELECT 1 FROM asked",
                f"  WHERE {missing}",
                ")",
                *ending,
            ]
        )
        + ";"
    )


#: How many years back a new code is still news.
RECENT = 5


def came_or_went(
    table: Table, code: Column, via: Column | None, place: analysis.Placement
) -> str | None:
    """Render which codes of one column were only used for some of the years.

    ``via`` is the link of the fact that leads to the code, or ``None`` for a
    code of the fact itself.
    """
    at = when(table, place)
    if at is None:
        return None
    name = f"{code.table.physical}.{code.physical}"
    source, join = "f", ""
    if via is not None:
        found = analysis.reference(via)
        if found is None:
            return None
        source = "m"
        join = f"\n  JOIN {located(place, found.table)} AS m"
        join += f"\n    ON m.{quoted(found.key.physical)}"
        join += f" = f.{quoted(via.physical)}"
    held = f"{source}.{quoted(code.physical)}"
    first, last = _year('min("day")'), _year('max("day")')
    asked = f"{name}: which codes came or went, by the"
    asked += f" {quoted(at.column.physical)} of {table.physical}"
    if via is not None:
        asked += f", through its {quoted(via.physical)}"
    return "\n".join(
        [
            f"{LABEL}{asked}?",
            "WITH used AS (",
            f'  SELECT {held} AS "code", {at.day} AS "day"',
            f"  FROM {located(place, table)} AS f{at.join}{join}",
            ")",
            'SELECT "code", count(*) AS "row_count",',
            '  min("day") AS "first_day", max("day") AS "last_day"',
            "FROM used",
            'WHERE "code" IS NOT NULL AND "day" IS NOT NULL',
            'GROUP BY "code"',
            f"HAVING {last} < (SELECT {last} FROM used)",  # noqa: S608
            f"  OR ({first} > (SELECT {first} FROM used)",  # noqa: S608
            f"    AND CAST({first} AS INTEGER)",
            f"      > (SELECT CAST({last} AS INTEGER) - {RECENT} FROM used))",  # noqa: S608
            'ORDER BY "last_day", "first_day", "code";',
        ]
    )


def _coded(
    tables: tuple[Table, ...],
) -> list[tuple[Table, Column, Column | None]]:
    """List each column with codes once, with the fact that dates it.

    The rows of one versioned member are of several times, so the codes of
    such a dimension count by the version a fact links to.
    """
    out: list[tuple[Table, Column, Column | None]] = [
        (table, column, None)
        for table in tables
        for column in table.columns
        if column.enum is not None
    ]
    seen: set[int] = set()
    # A fact with one row for each member counts every member once.
    links = [
        (table, via)
        for table in tables
        for via in table.columns
        if via.references is not None
    ]
    links.sort(key=lambda one: one[0].grain_columns != (one[1],))
    for table, via in links:
        found = analysis.reference(via)
        if found is None or id(found.table) in seen or _day_of(via):
            continue
        seen.add(id(found.table))
        out += [(table, c, via) for c in found.table.columns if c.enum]
    return out


def repeated(
    measure: Column,
    part: Column,
    place: analysis.Placement,
    of: Column | None = None,
) -> str:
    """Render the question whether an amount is that of the whole.

    ``part`` is the column of the grain that tells the parts apart, and the
    rest of the grain says which whole they are of, together with ``of`` if
    the part belongs to something that the grain doesn't name.
    """
    table = measure.table
    amount = quoted(measure.physical)
    whole = [c for c in table.grain_columns if c is not part]
    whole += [of] if of is not None else []
    names = ", ".join(quoted(c.physical) for c in whole)
    same = '"filled" = "parts" AND "lowest" = "highest" AND "lowest" <> 0'
    where = f"{table.physical}.{measure.physical}"
    asked = f"{where}: is it repeated for each {quoted(part.physical)}"
    asked += f" of one {quoted(of.physical)}?" if of is not None else "?"
    return "\n".join(
        [
            f"{LABEL}{asked}",
            'SELECT count(*) AS "with_several",',
            f'  sum(CASE WHEN {same} THEN 1 ELSE 0 END) AS "all_the_same",',
            f"  sum(CASE WHEN {same}",
            '    THEN ("parts" - 1) * "lowest" ELSE 0 END) AS "counted_again"',
            "FROM (",
            f'  SELECT count(*) AS "parts", count({amount}) AS "filled",',
            f'    min({amount}) AS "lowest", max({amount}) AS "highest"',
            f"  FROM {located(place, table)}",
            f"  GROUP BY {names}",
            "  HAVING count(*) > 1",
            ') AS "wholes"',
            f"HAVING sum(CASE WHEN {same} THEN 1 ELSE 0 END) > 0;",
        ]
    )


def _asked(table: Table) -> list[tuple[Column, Column, Column | None]]:
    """List the amounts of a fact, each with a part and what it is of."""
    grain = table.grain_columns
    parts: list[tuple[Column, Column | None]] = []
    if len(grain) > analysis.ONE_IDENTITY:
        parts += [(part, None) for part in grain]
    parts += [
        (claim.via, claim.column)
        for claim in agreeing(table)
        if claim.theirs.identifies
        and claim.via in grain
        and claim.column not in grain
    ]
    return [
        (measure, part, of)
        for measure in table.measures
        if measure.additivity == Additivity.ADDITIVE
        and analysis.storage(measure) in analysis.NUMBERS - analysis.WHOLE
        for part, of in parts
    ]


def generate(
    model: Model, schema: str = "mart", imported: str | None = None
) -> str:
    """Render every hint in the model as one runnable script."""
    place = analysis.Placement(schema, imported)
    header = [
        "-- Generated by varda. Do not edit.",
        f"-- Source: {model.source.name}",
        "--",
        "-- Questions about the data, for somebody who knows it. A row here",
        "-- need not be a mistake, so don't let it stop a load.",
        "--",
        "-- Is an additive amount that of the whole, repeated on each part?",
        "-- Then a sum counts it several times. Each query takes the rows that",
        "-- differ in one part only. It says how many such groups there are,",
        "-- in how many all amounts are the same, and how much a sum would",
        "-- then count again.",
        "--",
        "-- How much of each column is empty, for each year? The model says",
        "-- that a column may be empty, and not how often it is.",
        "--",
        "-- Which codes came or went? Those that stopped before the last",
        f"-- year, and those that began in the last {RECENT}.",
        "",
        "",
    ]
    facts = tuple(
        t for t in place.tables(analysis.creation_order(model)) if t.is_fact
    )
    blocks = [
        repeated(measure, part, place, of)
        for table in facts
        for measure, part, of in _asked(table)
    ]
    asked = [empty(table, place) for table in facts]
    asked += [came_or_went(*one, place) for one in _coded(facts)]
    blocks += [one for one in asked if one is not None]
    return "\n".join(header) + "\n\n".join(blocks or [NOTHING]) + "\n"


def run(ctx: Context) -> dict[str, str]:
    """Run this generator and return its artifacts."""
    opts = ctx.options
    return {ARTIFACT: generate(ctx.model, opts.schema, opts.imported)}
