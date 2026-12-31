"""What Varda concludes from a model.

:mod:`varda.snapshot` records what a model says. This module is what Varda
reads into it — the uniqueness a dimension implies by its roles, the key a
foreign key lands on, the order tables are created in, what identifies a
level of a drill path. Each answer is computed in one place because more
than one generator, or a generator and a rule, needs it, and one claim
computed twice is one claim that eventually disagrees with itself.

The promise is weaker than the snapshot's and is stated as such: a minor
release may make an answer here stricter — a derived key that declines to
guess in one more case — so long as the signature holds. An extension that
needs the model's literal statement reads the snapshot instead.

Every function is total over a model that fails `check`. A generator never
reads :attr:`varda.snapshot.Ref.target` itself; it asks here, and what a
half-broken model looks like under ``--force`` is decided once.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from .snapshot import (
    ColumnRole,
    ReferencedKey,
    SemiAdditiveAggregate,
    SlowlyChangingType,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .snapshot import Column, Hierarchy, Level, Model, Ref, Table
    from .vocabulary import Target, Vocabulary

_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

#: Above this many natural keys, what a dimension is unique on stops being
#: derivable from the roles alone: several may be one compound identity or
#: several alternative ones, and the two want opposite constraints. Named
#: because :func:`unique_claims` and V306 have to agree about it.
ONE_IDENTITY = 1


def physical_name(logical: str) -> str:
    """Derive a physical name from a table's or a column's name.

    ``CustomerSegment`` becomes ``customer_segment``; a name already in snake
    case is returned unchanged. Deliberately mechanical: a model that wants a
    name this does not produce says so with ``physical_name:`` rather than
    being accommodated by a cleverer rule here, because every extra rule is
    one more thing a reader has to know to predict the output.
    """
    return _BOUNDARY.sub("_", logical).lower()


def physical(ref: Ref[Column] | Ref[Table] | None) -> str | None:
    """Name what a reference resolved to as the database knows it.

    The name the model wrote where it resolves to nothing — a model that
    reaches a generator so only under ``--force`` — so a consumer still
    reads what was claimed, rather than a gap where the claim was.
    """
    if ref is None:
        return None
    return ref.target.physical if ref.target is not None else ref.name


def alike(column: Column) -> tuple[Ref[Column], ...]:
    """List what two rows need the same of before this column compares.

    What says what the number is, and what holds its unit: the name of a
    parameter, the currency of an amount.
    """
    refs = (*column.means_from, column.unit_from)
    return tuple({r.name: r for r in refs if r is not None}.values())


def unit_codes(column: Column) -> Column | None:
    """Find the column whose codes say what unit this one is in, if any."""
    for ref in column.means_from:
        enum = ref.target.enum if ref.target else None
        if enum is not None and any(v.unit_of_measure for v in enum.values):
            return ref.target
    return None


@dataclass(frozen=True)
class Reference:
    """Where one foreign key lands: a table, and the key it joins to."""

    table: Table
    key: Column

    @property
    def enforceable(self) -> bool:
        """Flag whether a `FOREIGN KEY` constraint can name this key.

        A surrogate key can: it is the target's primary key. A durable key
        cannot, because it repeats once per version of a type-2 dimension
        and a reference must land on something unique. Not on a dimension
        keeping one row per entity either, where it happens to be unique:
        whether a reference is constrained should not change the day its
        target starts keeping history. Such a reference is still a claim —
        every value names some row — and the assertions check it; only the
        constraint has nowhere to point.
        """
        return self.key.role == ColumnRole.SURROGATE_KEY


def reference(column: Column) -> Reference | None:
    """Resolve a foreign key to the table and key it lands on.

    The target's surrogate key, or its durable key where the column says
    ``joins_on: durable_key``. ``None`` when there is nothing to land
    on — no target named, a target that is not a table, or one without the
    key asked for. Each is a finding (P001, V404, V409), and a generator
    emits no reference for it rather than inventing one.
    """
    ref = column.references
    target = ref.target if ref is not None else None
    if target is None:
        return None
    if column.lands_on == ReferencedKey.DURABLE_KEY:
        keys = target.durable_keys
    else:
        keys = target.surrogate_keys
    if not keys:
        return None
    return Reference(table=target, key=keys[0])


#: The types that say a day, and those that say a moment.
DAYS = frozenset({"date"})
MOMENTS = frozenset({"datetime"})


def is_dated(column: Column) -> bool:
    """Say whether a column holds a day or a moment."""
    return bool((DAYS | MOMENTS) & set(column.type_chain))


def as_of_date(column: Column) -> Column | None:
    """Find the date that decides which version a link leads to.

    The column of the fact that ``as_of`` names, or a date of the dimension
    it leads to: the one named, or else the one it is known by, as a calendar
    is by its day and a month often by its first day. ``None`` when that is
    no date.
    """
    when = column.as_of.target if column.as_of else None
    if when is None:
        return None
    named = column.as_of_attribute
    if when.references is None:
        return when if named is None and is_dated(when) else None
    found = reference(when)
    if found is None:
        return None
    if named is not None:
        held = found.table.column(named)
        return held if held is not None and is_dated(held) else None
    keys = found.table.natural_keys
    return keys[0] if len(keys) == 1 and is_dated(keys[0]) else None


def as_of_words(column: Column) -> str:
    """Name the date a version goes by, as the database does, or ``""``.

    With the table for a date in a dimension: that it is the first day of a
    month, and not the last, is what somebody who loads the fact has to know.
    """
    when = column.as_of.target if column.as_of else None
    date = as_of_date(column)
    if when is None or date is None:
        return ""
    if date is when:
        return date.physical
    return f"{date.table.physical}.{date.physical}, by {when.physical}"


#: What a semi-additive measure takes in place of the sum. In which order
#: matters: the last value of each product counts one that was sold out in
#: June in the stock of December.
_INSTEAD = {
    SemiAdditiveAggregate.LAST: "for a period, take only the rows of its last "
    "{over}, and sum those over the other dimensions",
    SemiAdditiveAggregate.FIRST: "for a period, take only the rows of its "
    "first {over}, and sum those over the other dimensions",
    SemiAdditiveAggregate.MIN: "sum over the other dimensions first, then "
    "take the lowest total",
    SemiAdditiveAggregate.MAX: "sum over the other dimensions first, then "
    "take the highest total",
    SemiAdditiveAggregate.AVERAGE: "sum over the other dimensions first, then "
    "take the average of the totals",
}


def instead_of_sum(column: Column, over: str = "") -> str:
    """Say what to do with a semi-additive measure, or "" if nobody said.

    ``over`` names what it isn't summed over, as the reader knows it. Without
    it that is the dimension's own name, and not the foreign key's: the
    highest key need not be the last day.
    """
    chosen = column.semi_additive_aggregate
    if chosen is None:
        return ""
    if not over:
        keys = [r.target for r in column.semi_additive_keys if r.target]
        found = [reference(key) for key in keys]
        named = [
            one.table.name if one else key.physical
            for one, key in zip(found, keys, strict=True)
        ]
        over = ", ".join(named) or "member"
    return _INSTEAD[chosen].format(over=over)


def type_params(column: Column) -> tuple[int, ...]:
    """Give the parameters a column's type is emitted with, or none.

    ``(80,)`` for a ``VARCHAR(80)``, ``(18, 2)`` for a ``NUMERIC(18, 2)``.
    Empty for a column that declares none: Varda emits the bare type rather
    than inventing a default width, because a default is a number nobody
    chose, wrong in the direction that looks like working output. V707 asks
    for it where it costs most.

    A scale that cannot be emitted is dropped rather than guessed at — one
    with no precision beside it, since there is no `NUMERIC(, 2)`, and one
    larger than its precision, which no database accepts. P001 reports both;
    this is what ``--force`` writes in the meantime.

    An enum column is the one width that is not invented: its codes are
    written in the model, so with no width declared it is as wide as the
    longest of them. A longer code later is a different column, and the
    generated DDL changing with it is how that shows.
    """
    if column.max_length is not None:
        return (column.max_length,)
    if column.enum is not None and column.enum.codes:
        return (max(len(c) for c in column.enum.codes),)
    precision = column.precision
    if precision is None:
        return ()
    scale = column.scale
    if scale is None or scale > precision:
        return (precision,)
    return (precision, scale)


#: What a value of each range is stored as, where two ranges share one.
#:
#: The string family is one storage, because every generator renders all
#: four the same way — `VARCHAR`, `sa.String` — and a `uri` key referenced
#: by a `string` column joins character for character. `float` and `double`
#: are one storage for the same reason. Everything else is its own, and
#: `uuid` above all: it is declared `typeof: string`, and a `UUID` key is
#: still not something a `VARCHAR` column can reference. `bigint` is not
#: `integer` either: the narrow one can't hold every key of the wide one,
#: and the load finds that out at the first key above 2,147,483,647.
#:
#: The keys are :data:`varda.gen_sql.TYPES`'s and a test says so, and a
#: test holds every dialect to rendering one storage as one type.
STORAGE: dict[str, str] = {
    "string": "string",
    "uri": "string",
    "uriorcurie": "string",
    "ncname": "string",
    "integer": "integer",
    "bigint": "bigint",
    "float": "double",
    "double": "double",
    "decimal": "decimal",
    "boolean": "boolean",
    "date": "date",
    "datetime": "datetime",
    "timestamptz": "timestamptz",
    "time": "time",
    "uuid": "uuid",
    "json": "json",
    "variant": "variant",
}


def storage(column: Column) -> str | None:
    """Name what a column's values are stored as, or ``None`` if unknown.

    Resolved through the type chain nearest first, as the generators resolve
    it, so ``uuid`` stores a UUID rather than the string LinkML declares it in
    terms of. ``None`` for a type nobody knows, which P001 reports, and for
    a real type no generator stores, which is that generator's.
    """
    return next(
        (STORAGE[t] for t in column.type_chain if t in STORAGE),
        None,
    )


#: The storages that hold whole numbers only.
WHOLE = frozenset({"integer", "bigint"})


def level_key(level: Level) -> Column | None:
    """Name what tells one member of a level from another, under one parent.

    The key the model declared, where it declared one. Otherwise the foreign
    key for a level reached through one, and the naming column for a plain
    level — the common case, a level whose name is what tells its members
    apart.
    """
    if level.key is not None:
        return level.key.target
    return level.via if level.is_reference else level.column


def identities(hierarchy: Hierarchy) -> tuple[tuple[Column, ...], ...]:
    """Name what tells one member of each level from every other, in order.

    A level's key preceded by the key of every coarser level. `city_name`
    holds "Springfield" for cities in three states, and country, state and
    city together hold one of them. That path is what a hierarchy already
    asserts, so it is derived rather than written down. A level whose key
    resolves to nothing adds nothing to the path.

    A strict hierarchy says otherwise, and each level is its own key alone:
    brand "Acme" is one brand wherever it appears. Empty for a level whose
    key resolves to nothing.
    """
    out: list[tuple[Column, ...]] = []
    path: tuple[Column, ...] = ()
    for level in hierarchy.levels:
        key = level_key(level)
        if hierarchy.strict:
            out.append(() if key is None else (key,))
            continue
        if key is not None:
            path = (*path, key)
        out.append(path)
    return tuple(out)


def unique_claims(table: Table) -> tuple[tuple[Column, ...], ...]:
    """Every distinct combination this table claims is unique.

    The primary key is not among them. A surrogate key is the table's
    identity rather than a claim made about it; everything here is a claim
    the model states on top of that, and every one is optional in the DDL.

    The grain leads, because it is the table's own statement of what a row
    is. Then the keys it declares, one claim each: a table identified
    two ways by two sources needs two claims, and merging them produces one
    weaker than either. Then, for a dimension that declares no keys, the
    uniqueness its natural key implies — that key is
    what a loader matches on, and leaving it unstated makes it a claim
    nobody checks — and the uniqueness its durable key implies, which is a
    second identity of the same entity and not part of the first.

    Each combination once. A grain and a declared key may name the same
    columns, and every database accepts the doubled constraint by building a
    second index for it.
    """
    claims: list[tuple[Column, ...]] = []
    if table.grain_columns:
        claims.append(table.grain_columns)
    # A key naming nothing is P001's to report, and claims nothing here.
    claims.extend(u.columns for u in table.unique_keys if u.columns)
    if table.is_dimension and not table.unique_keys:
        derived = _derived_key(table)
        if derived:
            claims.append(derived)
        durable = _durable_key(table)
        if durable:
            claims.append(durable)

    out: list[tuple[Column, ...]] = []
    seen: set[tuple[str, ...]] = set()
    for columns in claims:
        names = tuple(c.physical for c in columns)
        if names in seen:
            continue
        seen.add(names)
        out.append(columns)
    return tuple(out)


def _versioned(table: Table, key: tuple[Column, ...]) -> tuple[Column, ...]:
    """Extend a key naming one entity to one naming one row of ``table``.

    Unchanged for a dimension keeping one row per entity. A type-2 one
    repeats the key once per version, so the row is the key plus one column
    marking versions apart. One, not both: `(nk, start, number)` permits
    two rows sharing a key and a start that differ only in their counter,
    which either alone forbids. The start wins, being the more specific
    claim, and `is_current` is no discriminator at all — it is true of one
    row. Empty where nothing marks versions (V506), and where no type is
    declared (P001): guessing costs rows.
    """
    if table.scd in {SlowlyChangingType.TYPE_0, SlowlyChangingType.TYPE_1}:
        return key
    if table.scd == SlowlyChangingType.TYPE_2:
        marks = table.version_starts or table.version_numbers
        return (*key, marks[0]) if marks else ()
    return ()


def _durable_key(table: Table) -> tuple[Column, ...]:
    """Derive the uniqueness a dimension's durable key implies, or none.

    The durable key names one entity across all its versions, so it is
    unique in exactly the way a natural key is, version for version. Empty
    for several durable keys, which V308 refuses.
    """
    if len(table.durable_keys) != ONE_IDENTITY:
        return ()
    return _versioned(table, table.durable_keys)


def _derived_key(table: Table) -> tuple[Column, ...]:
    """Derive what a dimension is unique on from its roles alone.

    Empty whenever the answer cannot be reached without guessing, and each
    way that happens is reported elsewhere. Silence is the safe direction:
    claiming a natural key alone on a table that turns out to version would
    reject the second version of every row.

    Two natural keys are one of those ways. They mean either one compound
    identity or two alternative ones, and the two want opposite claims;
    deriving the merged form for a table that meant the second is worse than
    deriving nothing. V306 asks the model to say which.
    """
    if not table.natural_keys:
        return ()  # P001 reports it
    if len(table.natural_keys) > ONE_IDENTITY:
        return ()  # V306 reports it
    return _versioned(table, table.natural_keys)


def creation_order(model: Model) -> tuple[Table, ...]:
    """Order the tables so every reference target precedes its referrer.

    Dimensions and bridges are ordered together, because either may
    reference the other. Facts come last and need no ordering among
    themselves, since nothing may reference a fact. Ties are broken by name,
    so a model with no table-to-table references emits in name order.

    Total: a set of tables that reference each other in a cycle is emitted
    by name, and :func:`reference_cycle` names them. Whether that is an
    error depends on whether the output declares the references, which is a
    generator's question.
    """
    ordered, _ = _by_dependency((*model.dimensions, *model.bridges))
    return (*ordered, *model.facts)


def reference_cycle(model: Model) -> tuple[str, ...]:
    """Name the tables whose references form a cycle, or none.

    A self-reference is not a cycle. `FOREIGN KEY (manager_key) REFERENCES
    dim_employee` inside `CREATE TABLE dim_employee` is legal SQL, and a
    recursive dimension is common enough that refusing it would refuse a
    normal model.
    """
    _, cycle = _by_dependency((*model.dimensions, *model.bridges))
    return cycle


def _by_dependency(
    tables: tuple[Table, ...],
) -> tuple[tuple[Table, ...], tuple[str, ...]]:
    """Order tables by reference, returning any that could not be placed."""
    remaining = {t.name: t for t in tables}
    out: list[Table] = []
    stuck: tuple[str, ...] = ()
    while remaining:
        ready = sorted(
            name
            for name, table in remaining.items()
            if not _pending(table, remaining)
        )
        if not ready:
            stuck = stuck or tuple(sorted(remaining))
            ready = sorted(remaining)
        out += [remaining.pop(name) for name in ready]
    return tuple(out), stuck


def _pending(table: Table, remaining: dict[str, Table]) -> set[str]:
    """Name the tables this one references that are not yet placed."""
    targets = {
        fk.references.target.name
        for fk in table.foreign_keys
        if fk.references is not None and fk.references.target is not None
    }
    return (targets & set(remaining)) - {table.name}


def dotted(schema: str, name: str) -> str:
    """Name a table in the run's schema as prose and JSON write it.

    Unquoted: `mart.dim_customer`, or `dim_customer` where the run names no
    schema, as `--schema ""` asks. The SQL spelling, quoted, is
    :func:`varda.gen_sql.qualified`.
    """
    return f"{schema}.{name}" if schema else name


@dataclass(frozen=True)
class Placement:
    """Where a run's tables are, and which of them it creates.

    Every table is in ``schema`` and created by the run, unless ``imported``
    names where the imported ones already are: a schema, or a database and
    a schema, `core.main`, for a conformed dimension one mart's database
    holds and another refers to. Then the run creates, checks and comments
    on its own tables only, and names an imported one where it is.
    """

    schema: str = "mart"
    #: Where imported tables already are, or ``None`` when the run creates
    #: them beside its own, in ``schema``.
    imported: str | None = None

    def creates(self, table: Table) -> bool:
        """Flag whether the run creates a table, rather than refers to it."""
        return self.imported is None or not table.is_imported

    def tables(self, tables: Iterable[Table]) -> tuple[Table, ...]:
        """Keep the tables the run creates, in the order given."""
        return tuple(t for t in tables if self.creates(t))

    def path(self, table: Table) -> tuple[str, ...]:
        """Name a table as the parts of its qualified name, last its own.

        A database and a schema are two parts, `core.main`, and no schema
        is none, so a table this run creates under `--schema ""` is its
        name alone.
        """
        where = self.schema if self.creates(table) else self.imported or ""
        return (
            (*where.split("."), table.physical) if where else (table.physical,)
        )

    def dotted(self, table: Table) -> str:
        """Name a table as prose and JSON write it, unquoted."""
        return ".".join(self.path(table))

    def elsewhere(self, table: Table) -> str | None:
        """Say where a table the run does not create is, or ``None``."""
        return None if self.creates(table) else self.imported


#: The types a bound is checked on: numbers, and any declared in terms of
#: one. A bound on text depends on the database's collation, so one `CHECK`
#: would accept different values on two engines; a date's literal is spelled
#: differently on each. Neither is checked, and V807 says so.
NUMBERS = frozenset({"integer", "float", "double", "decimal"})


def numeric(column: Column) -> bool:
    """Flag a column whose bounds Varda checks: a number, not a code."""
    return column.enum is None and bool(
        NUMBERS & {t.lower() for t in column.type_chain}
    )


def number(value: object) -> Decimal | None:
    """Read a declared bound as a number, or ``None`` where it is not one.

    Text that is a number is one, so a bound too long for a float to keep,
    `"99999999999999.99"`, can be quoted and stays exact. A float is read
    by its shortest spelling, so `0.1` is 0.1 and not its binary neighbour.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value)) if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            found = Decimal(value.strip())
        except InvalidOperation:
            return None
        return found if found.is_finite() else None
    return None


def bounds(column: Column) -> tuple[Decimal | None, Decimal | None]:
    """Read the checked minimum and maximum of a number column.

    Nothing for a column that is not a number (V807), for a bound that is
    not a number (V806), and for both where the minimum is above the
    maximum (V806 too): a `CHECK` no row can satisfy is a table nothing can
    be loaded into.
    """
    if not numeric(column):
        return None, None
    low, high = number(column.minimum_value), number(column.maximum_value)
    if low is not None and high is not None and low > high:
        return None, None
    return low, high


def spelled(value: Decimal) -> str:
    """Write a bound as SQL and Python both read it: plain digits."""
    return format(value, "f")


def within(column: Column) -> str:
    """Say a column's bounds in words, for a comment or a docs page."""
    low, high = bounds(column)
    if low is not None and high is not None:
        return f"between {spelled(low)} and {spelled(high)}"
    if low is not None:
        return f"at least {spelled(low)}"
    if high is not None:
        return f"at most {spelled(high)}"
    return ""


def extension_annotations(
    element: Table | Column, target: Target, vocabulary: Vocabulary
) -> dict[str, dict[str, object]]:
    """Gather every active extension's annotations, one mapping a prefix.

    What the module's ``info`` carries under ``extensions`` and what the
    docs page shows, chosen here once so the two cannot disagree. Only what
    is declared somewhere: publishing anything else would present as checked
    what nothing here has checked. Varda's own are left out, since
    each generator says them in its own words, and so is an empty value.
    Prefixes and names are sorted, so the output changes when the model
    says something different and not when it is reordered. Each
    generator writes the values its own way.
    """
    declared = vocabulary.declared(target)
    out: dict[str, dict[str, object]] = {}
    for tag in sorted(element.annotations):
        prefix, _, name = tag.partition(":")
        if prefix == "varda" or tag not in declared:
            continue
        value = element.annotations[tag]
        if value in (None, [], {}, ""):
            continue
        out.setdefault(prefix, {})[name] = value
    return out
