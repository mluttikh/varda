"""Conformance rules.

Every rule answers one question: *is this a legal dimensional model?* Not *is
the data correct* — that is a data-quality concern this core does not address
— and not *is this a good model*, which is a review. The distinction matters
because these rules are meant to run in CI on every pull request, and a rule
that produces an argument gets switched off.

A code is public — "V603" is a thing an engineer searches for, puts in a
commit message and grants an exemption against — so renumbering one is a
breaking change to the humans, and it is a change 0.x is still allowed to
make. At 1.0 the numbers freeze; until then a band is worth more than the
stability of any code inside it.

    V2xx  grain
    V3xx  identity
    V4xx  references between tables
    V5xx  time
    V6xx  hierarchies
    V7xx  measures
    V8xx  physical naming and types
    V9xx  what the model means, in the vocabulary

A code names its concern, so `varda rules` comes out grouped and a new rule
has an obvious home. What is wrong with a file itself is said by the `P`
rules (:mod:`varda.project.checks`).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from . import analysis, bind, relation, standard
from .analysis import ONE_IDENTITY
from .ext import Finding, RuleSet
from .snapshot import (
    ORDERED_AGGREGATES,
    VERSIONING_ROLES,
    Column,
    ColumnRole,
    FactType,
    HierarchyKind,
    Place,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from .snapshot import (
        Enumeration,
        Hierarchy,
        Model,
        PermissibleValue,
        Ref,
        Table,
    )

RULES = RuleSet(tag="V")


def _declares(element: Table | Column, name: str) -> bool:
    """Flag whether an element says one thing at all, right or wrong."""
    return f"varda:{name}" in element.annotations


#: One level is a column, not a path: nothing rolls up into anything.
HIERARCHY_MIN_LEVELS = 2

#: What a unit measures, which is easy to write where the unit belongs, and
#: a unit it might have been. Words that also count things, such as number,
#: stay out: nobody is helped by a rule that is sometimes wrong.
KINDS_OF_QUANTITY = {
    "amount": "EUR",
    "area": "m2",
    "currency": "EUR",
    "distance": "km",
    "duration": "minutes",
    "height": "m",
    "length": "m",
    "mass": "kg",
    "money": "EUR",
    "speed": "km/h",
    "temperature": "°C",
    "volume": "m3",
    "weight": "kg",
    "width": "m",
}

#: What a UCUM code is made of: letters, digits and signs, a name of its own
#: in brackets such as ``[in_i]``, and an annotation such as ``{each}``.
UCUM = re.compile(
    r"(?:[A-Za-z0-9%*^'\"_./()+-]|\[[A-Za-z0-9'_./^]+\]|\{[!-z|~]*\})+"
)

#: Two claims on one physical name is the smallest collision there is.
COLLIDING = 2


# -------------------------------------------------------------------------
# V2xx — grain
#
# What one row of a table is. Declared twice, as a column set a
# validator can test and a sentence it cannot.
# -------------------------------------------------------------------------


@RULES.rule("V204", "error", "Grain columns locate a row")
def v204(model: Model) -> Iterator[Finding]:
    """Flag a grain built from columns that cannot identify a row.

    A grain is what a row *is*, not what it records. Only foreign keys and
    degenerate dimensions place a row in the model's dimensional space, so
    only those can compose a grain. A measure in a grain is the diagnostic
    form of a real confusion — a fact whose identity is defined by one of
    its own measurements is one where a second measurement of the same event
    silently becomes a second row.
    """
    allowed = {"FOREIGN_KEY", "DEGENERATE_DIMENSION"}
    for table in model.tables:
        for column in table.grain_columns:
            if column.role not in allowed:
                yield Finding(
                    column,
                    "a bridge's grain is the dimensions it links; make this "
                    "a fact if another column tells its rows apart"
                    if table.is_bridge
                    else "a measure or an attribute cannot be part of the "
                    "grain; use dimensions and degenerate dimensions",
                )


@RULES.rule(
    "V208", "error", "A number or a link determines other columns of its row"
)
def v208(model: Model) -> Iterator[Finding]:
    """Flag ``determines`` where it says nothing a check could look at.

    An order number in a table of order lines determines the customer and
    the date: they are the same in every line of the order. A dimension can
    determine too, as a lot determines the tender it is a part of. What is
    determined are other dimensions and degenerate dimensions. A measure is
    not: an amount for the whole order, repeated on each line, is counted once
    for every line, and belongs in a table with a row for each order. And a
    number that is the whole grain has one row, which determines everything in
    it already. A dimension that is the whole grain can still say it: its own
    table has a link too, and the two have to agree.
    """
    for table in model.tables:
        for column in table.columns:
            if not column.determines:
                continue
            problem = _determines_problem(column)
            if problem is not None:
                yield Finding(column, problem)


def _determines_problem(column: Column) -> str | None:
    """Say why what a column determines is no claim, if it isn't."""
    table = column.table
    allowed = {ColumnRole.FOREIGN_KEY, ColumnRole.DEGENERATE_DIMENSION}
    if column.role not in allowed:
        return "only a dimension or a degenerate dimension can have determines"
    if table.grain_columns == (column,) and column.references is None:
        return (
            f"{column.name} alone is the grain, so each has one row; leave "
            "determines out"
        )
    for ref in column.determines:
        if ref.target is None:
            return (
                f"determines names {ref.name!r}, which is not a column of "
                f"{table.name}"
            )
        if ref.target is column:
            return "determines names this column itself"
        if ref.target.role not in allowed:
            return (
                f"determines names {ref.name!r}, which is no dimension and "
                "no degenerate dimension"
            )
    return None


@RULES.rule("V207", "warning", "Grain columns are required")
def v207(model: Model) -> Iterator[Finding]:
    """Flag a grain column that may be absent.

    V307's reasoning, applied to the grain. The grain is emitted as `UNIQUE`
    over its columns, and SQL counts NULLs as distinct, so a row missing any
    one of them is unconstrained: two loads of the same receipt line with no
    product key are two rows, and the constraint stating that they cannot be
    is there and holds for neither. A grain is what locates a row, and a row
    that cannot be located has no grain.

    A warning rather than an error, matching V307. The DDL runs either way;
    what is lost is the claim, and losing it is a choice somebody may make
    on purpose while a source is being brought up.
    """
    for table in model.tables:
        for column in table.grain_columns:
            if column.required:
                continue
            yield Finding(
                column,
                "this is part of the grain, so it is required",
            )


# -------------------------------------------------------------------------
# V3xx — identity
#
# What makes two rows the same thing: the surrogate key facts join to,
# the natural key a loader matches on, and the uniqueness a model
# declares for itself.
# -------------------------------------------------------------------------


@RULES.rule("V304", "error", "A type-2 business key includes its version")
def v304(model: Model) -> Iterator[Finding]:
    """Flag a business unique key on a type-2 dimension with no version.

    A type-2 dimension keeps a row per change, so its business key repeats
    once per version. A unique key over business columns alone says it does
    not, which is false about the table and would reject the second version
    of every row.

    Only keys carrying a natural or durable key are checked: one over the
    surrogate key is unique already and needs nothing added, and the
    durable key repeats once per version exactly as the natural key does.
    """
    for table in model.dimensions:
        if table.scd != "TYPE_2":
            continue
        marks = {*table.version_starts, *table.version_numbers}
        natural = {*table.natural_keys, *table.durable_keys}
        for unique in table.unique_keys:
            columns = set(unique.columns)
            if not columns & natural:
                continue
            if columns & marks:
                continue
            yield Finding(
                unique,
                "a business key on a type-2 dimension repeats once per "
                "version; add the column that marks versions apart",
            )


@RULES.rule("V305", "warning", "Natural keys are covered by a unique key")
def v305(model: Model) -> Iterator[Finding]:
    """Flag a natural or durable key no declared unique key covers.

    Only where a table declares its own ``alternate_keys``, because a declared
    key replaces the derived one: a natural key named in none of them is a
    business identity nothing enforces. Where nothing is declared, one
    natural key derives its own constraint and several are V306's, which is
    an error rather than this warning — there the answer is not missing, it
    is unknowable from the roles.
    """
    for table in model.dimensions:
        if not table.unique_keys:
            continue
        covered = {c for u in table.unique_keys for c in u.columns}
        for column in table.natural_keys:
            if column in covered:
                continue
            yield Finding(
                column,
                "a natural key in none of this table's alternate keys; the "
                "identity a loader matches on is not enforced",
            )
        for column in table.durable_keys:
            if column in covered:
                continue
            yield Finding(
                column,
                "a durable key in none of this table's alternate keys; nothing "
                "stops two entities sharing it, and every fact reaching "
                "this table by it then reaches both",
            )


@RULES.rule(
    "V306", "error", "A dimension with several natural keys declares them"
)
def v306(model: Model) -> Iterator[Finding]:
    """Flag several natural keys with no ``alternate_keys`` to tell them apart.

    Two natural key columns mean one of two things. Either they are one
    compound identity — a store known by its chain code and its store number —
    or they are two alternative ones, a product carrying a barcode from one
    source and a supplier's part number from the other. The two want opposite
    constraints: `UNIQUE (a, b)` for the first, `UNIQUE (a)` and `UNIQUE (b)`
    for the second.

    Varda used to pick the first, silently, for both. On a table that meant
    the second that constraint is weaker than either key alone — two rows may
    share a barcode as long as their part numbers differ — and a NULL on
    either side leaves the row unconstrained altogether, which is the normal
    state of a table loaded from two sources that each fill one column. The
    model passed `--strict` with nothing to say.

    An error rather than a warning because both silent outcomes are wrong:
    the merged constraint enforces something nobody meant, and deriving
    nothing leaves a dimension whose identity the database does not hold.
    The model has to say which, under `alternate_keys`.
    """
    for table in model.dimensions:
        if table.unique_keys:
            continue  # said, and V304 and V305 check what was said
        keys = table.natural_keys
        if len(keys) <= ONE_IDENTITY:
            continue
        named = ", ".join(c.name for c in keys)
        yield Finding(
            table,
            f"{len(keys)} natural keys ({named}); say with alternate_keys: "
            "whether these are one key together or several",
        )


@RULES.rule("V307", "warning", "A lone natural key is required")
def v307(model: Model) -> Iterator[Finding]:
    """Flag a dimension whose only business identity may be absent.

    SQL counts NULLs as distinct, so `UNIQUE (gtin)` over a nullable column
    admits any number of rows that have no gtin at all — the identity is
    enforced for every row except the ones that do not have it, which are the
    rows a duplicate load produces.

    Only where there is one natural key, and that scoping is the rule. Where
    a dimension has several, being absent is usually the point: a product
    read from a barcode feed has no supplier part number and one read from a
    supplier catalog has no barcode, and each row fills the column its source
    knows. Warning there would fire on every well-formed table of that shape
    and be switched off, taking this with it.
    """
    for table in model.dimensions:
        keys = table.natural_keys
        if len(keys) != ONE_IDENTITY:
            continue
        if keys[0].required:
            continue
        yield Finding(
            keys[0],
            "a natural key is required",
        )


@RULES.rule("V308", "error", "A dimension has at most one durable key")
def v308(model: Model) -> Iterator[Finding]:
    """Flag a dimension naming two columns its durable key.

    The durable key is the one identity of an entity that outlives every
    change to it, and a reference with ``joins_on: durable_key`` has
    to know which column that is. Two are two answers to the question, and
    a reference resolving to the first by declaration order is a join
    decided by where a column was written.
    """
    for table in model.dimensions:
        keys = table.durable_keys
        if len(keys) <= ONE_IDENTITY:
            continue
        named = ", ".join(c.name for c in keys)
        yield Finding(
            table,
            f"{len(keys)} durable keys ({named}); an entity has one identity "
            "that outlives its versions",
        )


@RULES.rule("V309", "warning", "A durable key is required")
def v309(model: Model) -> Iterator[Finding]:
    """Flag a durable key that may be absent.

    A version with no durable key belongs to no entity: no fact can reach
    it as-is, and no claim about one entity's history covers it. SQL counts
    NULLs as distinct, so the uniqueness over the key holds for every row
    but the ones a broken load produces. V307 asks the same of a lone
    natural key.
    """
    for table in model.dimensions:
        for column in table.durable_keys:
            if column.required:
                continue
            yield Finding(
                column,
                "a durable key is required",
            )


@RULES.rule("V310", "error", "A natural key leads to one member")
def v310(model: Model) -> Iterator[Finding]:
    """Flag a natural key with a link that can't tell members apart.

    A dimension can be recognized by another one it links to: a lot is known
    by its tender and a number. If the tender keeps its history (type 2), the
    link leads to one version of it. Then each change of the tender would
    give it new lots. A link that joins on the durable key leads to the
    tender itself.

    And the tender can't be recognized by its lots in turn. To know the one,
    you would first have to know the other, without end.
    """
    for table in model.dimensions:
        for column in table.natural_keys:
            target = column.references.target if column.references else None
            if target is None:
                continue
            if table in _known_by(target):
                yield Finding(
                    column,
                    f"{table.name} would be recognized by itself; leave this "
                    "link out of the key",
                )
            elif target.scd == "TYPE_2" and column.lands_on != "DURABLE_KEY":
                yield Finding(
                    column,
                    f"{target.name} has a row for each version, so this leads "
                    "to a version and not to the member; give it a "
                    "durable_key and say joins_on: durable_key here",
                )


def _known_by(table: Table) -> list[Table]:
    """List a table and all that its natural key leads to, each once."""
    found = [table]
    for one in found:
        for column in one.natural_keys:
            target = column.references.target if column.references else None
            if target is not None and target not in found:
                found.append(target)
    return found


# -------------------------------------------------------------------------
# V4xx — references between tables
#
# Foreign keys and what they may point at. A star becomes a normalized
# schema one wrong reference at a time.
# -------------------------------------------------------------------------


@RULES.rule("V401", "error", "Every fact has at least one foreign key")
def v401(model: Model) -> Iterator[Finding]:
    """Flag a fact that references no dimension.

    Its numbers can be added up, and that is all: there is nothing to group
    or filter them by. A number such as a store's, kept in the fact itself,
    is not enough, because its name and region are then nowhere.
    """
    for table in model.facts:
        if not table.foreign_keys:
            yield Finding(
                table,
                "a fact needs at least one dimension, or there is nothing to "
                "group and filter it by",
            )


@RULES.rule("V404", "error", "Foreign keys point at dimensions or bridges")
def v404(model: Model) -> Iterator[Finding]:
    """Flag a foreign key aimed at a fact.

    A fact referenced by another fact is the most common way a star quietly
    becomes a normalized schema: the join is now fact-to-fact, the grain of
    the result is neither table's, and no aggregate over it is safe.
    """
    for table in model.tables:
        for column in table.foreign_keys:
            ref = column.references
            target = ref.target if ref is not None else None
            if target is None or not target.is_fact:
                continue
            yield Finding(
                column,
                f"this references the fact {target.name}; reference a "
                "dimension",
            )


@RULES.rule("V405", "error", "A bridge references something")
def v405(model: Model) -> Iterator[Finding]:
    """Flag a bridge with no foreign key.

    A bridge exists to resolve a many-to-many. One referencing nothing
    relates nothing, and V401 makes the same demand of a fact for the same
    reason: a table whose whole purpose is to connect others must name at
    least one.

    One rather than two, deliberately. The obvious reading of a bridge is
    two keys and a weight, but Kimball's group-key form carries only one —
    the fact points at a group, and the bridge maps that group to a
    dimension — so requiring a pair would refuse a standard design.
    """
    for table in model.bridges:
        if table.foreign_keys:
            continue
        yield Finding(
            table,
            "a bridge relates dimensions, and this one references none",
        )


@RULES.rule("V406", "error", "A foreign key lands on a key")
def v406(model: Model) -> Iterator[Finding]:
    """Flag a foreign key naming a table with no surrogate key to join to.

    A bridge is the case. V404 lets a foreign key name one and it has no
    surrogate key, so the reference resolves to a table with nothing to land
    on. Every generator then drops it — no `FOREIGN KEY`, no orphan
    check, no reference in the SQLAlchemy module — and the model passed
    `--strict` stating a join that nothing enforces and nothing tests.
    """
    for table in model.tables:
        for column in table.foreign_keys:
            ref = column.references
            target = ref.target if ref is not None else None
            if target is None or not target.is_bridge:
                continue
            if analysis.reference(column) is not None:
                continue
            yield Finding(
                column,
                f"this references the bridge {target.name}, which has no "
                "surrogate key; reference a dimension",
            )


@RULES.rule("V407", "error", "A foreign key has the type of its target key")
def v407(model: Model) -> Iterator[Finding]:
    """Flag a foreign key stored as a different type from the key it names.

    A foreign key holds the value of the key it points at, so the two store
    one type or the reference is between things that cannot be equal, and
    DuckDB refuses to create it.

    Compared by what each column stores rather than by the name of its type: a
    named type of whole numbers references an `integer` key cleanly. See
    :data:`varda.analysis.STORAGE`.
    """
    for table in model.tables:
        for column in table.foreign_keys:
            found = analysis.reference(column)
            if found is None:
                continue
            mine = analysis.storage(column)
            theirs = analysis.storage(found.key)
            if mine is None or theirs is None or mine == theirs:
                continue
            yield Finding(
                column,
                f"this is {column.range} and references {found.key}, which "
                f"is {found.key.range}; a foreign key holds the value of the "
                "key it points at, so give both one type",
            )


def _is_day(column: Column) -> bool:
    """Say whether a foreign key joins a calendar: a table of days."""
    target = column.references.target if column.references else None
    keys = target.natural_keys if target is not None else ()
    return len(keys) == 1 and keys[0].type_chain[-1] == "date"


@RULES.rule("V408", "warning", "Fact foreign keys are required")
def v408(model: Model) -> Iterator[Finding]:
    """Flag a fact's foreign key that may be absent.

    A fact row with no key for a dimension drops out of every inner join to
    that dimension. Sliced by product the receipt lines total one figure,
    sliced by promotion another, and both are right about the rows they saw.
    The standard answer is a row in the dimension standing for "unknown" or
    "not applicable", which the fact points at instead, so every row reaches
    every dimension it has.

    A warning, because the answer depends on the load and a modeler bringing
    a source up may not have that row yet. Foreign keys in the grain are
    V207's, which asks the same of them for a different reason, and are not
    reported twice.

    Nor is a date of an accumulating snapshot. A tender that isn't awarded
    yet has no award date, and that isn't unknown: the empty date says which
    step comes next.
    """
    for table in model.facts:
        grain = set(table.grain_columns)
        steps = table.fact_type == FactType.ACCUMULATING_SNAPSHOT
        for column in table.foreign_keys:
            if column.required or column in grain:
                continue
            if steps and _is_day(column):
                continue
            yield Finding(
                column,
                "rows without this dimension drop out of every report that "
                'uses it; reference an "unknown" member instead of leaving '
                "it empty",
            )


@RULES.rule("V409", "error", "A foreign key lands on a key its target has")
def v409(model: Model) -> Iterator[Finding]:
    """Flag ``joins_on`` that names no key a reference can reach.

    On a column that is not a foreign key it says where a reference lands
    on a column that makes none. On a foreign key whose target has no
    durable key it names a key that is not there, and every generator would
    drop the reference, the orphan check with it — a stated join that
    nothing enforces and nothing tests, which is what V406 refuses for a
    bridge.
    """
    for table in model.tables:
        for column in table.columns:
            if column.lands_on is None:
                continue
            if column.role != "FOREIGN_KEY":
                yield Finding(
                    column,
                    "joins_on: says which key of a dimension a reference "
                    "holds, and this references none",
                )
                continue
            ref = column.references
            target = ref.target if ref is not None else None
            if target is None or not target.is_dimension:
                continue
            if column.lands_on == "DURABLE_KEY" and not target.durable_keys:
                yield Finding(
                    column,
                    f"{target.name} has no durable key; add durable_key: "
                    "true to it",
                )


@RULES.rule("V411", "error", "A date decides which version a link leads to")
def v411(model: Model) -> Iterator[Finding]:
    """Flag ``as_of`` where no query could look up the version.

    A customer of type 2 has a row for each version, and a sale leads to the
    one that was in force on some date. ``as_of`` says which: the order date
    or the delivery date. So the link has to lead to a version, the version
    has to have a period, and what is named has to have one date. That is a
    column with a date, or a link to a dimension with a date: the one it is
    known by, as a calendar is by its day, or the one named after a dot, as
    in ``month.last_day``.
    """
    for table in model.tables:
        for column in table.columns:
            if column.as_of is None:
                continue
            problem = _as_of_problem(column, column.as_of)
            if problem:
                yield Finding(column, problem)


def _as_of_problem(column: Column, when: Ref[Column]) -> str:
    """Say why a version can't be looked up by a date, if it can't."""
    target = column.references.target if column.references else None
    if column.references is None:
        return "as_of is for a link to a type 2 dimension"
    if target is None:
        return ""  # V404
    if target.scd != "TYPE_2" or column.lands_on == "DURABLE_KEY":
        why = (
            "this link leads to the member and not to a version"
            if target.scd == "TYPE_2"
            else f"{target.name} keeps no versions"
        )
        return f"{why}; leave as_of out"
    period = (ColumnRole.VERSION_START, ColumnRole.VERSION_END)
    if not all(target.by_role(role) for role in period):
        return (
            f"the versions of {target.name} have no start and end to compare "
            "a date with; leave as_of out, or give it both"
        )
    return _when_problem(column, when)


def _when_problem(column: Column, when: Ref[Column]) -> str:
    """Say why a column holds no date to go by, if it doesn't."""
    if when.target is None:
        return (
            f"as_of names {when.name!r}, which is not a column of "
            f"{column.table.name}"
        )
    if when.target is column:
        return "as_of names this column itself"
    if analysis.as_of_date(column) is not None:
        return ""
    return _undated(column, when)


def _undated(column: Column, when: Ref[Column]) -> str:
    """Say why there is no date behind the column that ``as_of`` names."""
    named = column.as_of_attribute
    if named is None:
        return (
            f"as_of names {when.name!r}, which has no date; name a date, or "
            "a dimension with one date as its natural key"
        )
    found = analysis.reference(when.target) if when.target else None
    if found is None:
        return f"as_of names a {named!r} of {when.name!r}, which is no link"
    if found.table.column(named) is None:
        return f"{found.table.name} has no column {named!r}"
    return f"{named!r} of {found.table.name} is not a date"


# -------------------------------------------------------------------------
# V5xx — time
#
# How a table behaves as the data behind it changes: a fact's temporal
# shape, and a dimension's answer to a source that has been updated.
# -------------------------------------------------------------------------


@RULES.rule("V503", "error", "Versioning columns belong to a type-2 dimension")
def v503(model: Model) -> Iterator[Finding]:
    """Flag a version period on a dimension that keeps no versions.

    Type 0 retains the original value and type 1 overwrites it. Neither
    produces a second row, so a column bounding "this version" describes
    something the declared type says does not exist. One of the two is
    wrong, and which one is not for a validator to guess.
    """
    for table in model.dimensions:
        if table.scd is None or table.scd == "TYPE_2":
            continue
        for column in table.versioning:
            yield Finding(
                column,
                f"this tells versions apart, and {table.name} keeps none; "
                "give it scd_type: 2",
            )


@RULES.rule("V504", "error", "A version period that ends also starts")
def v504(model: Model) -> Iterator[Finding]:
    """Flag a version end with no corresponding start.

    An end alone bounds nothing. The reverse is not a finding: storing only
    the start and deriving the end from the next version is a normal design,
    and Data Vault virtualizes the end column outright.
    """
    for table in model.dimensions:
        if table.version_ends and not table.version_starts:
            yield Finding(
                table,
                "valid_to without valid_from; an end bounds nothing on its own",
            )


@RULES.rule("V505", "error", "At most one column per versioning role")
def v505(model: Model) -> Iterator[Finding]:
    """Flag a versioning column that is there twice.

    Two starts is two answers to when a version began, and every consumer
    picks one — the generator by declaration order, the reader by whichever
    name looks more official. They will not always pick the same one.
    """
    for table in model.dimensions:
        seen: dict[str, list[str]] = {}
        for column in table.versioning:
            seen.setdefault(str(column.role or ""), []).append(column.name)
        for role, names in sorted(seen.items()):
            if len(names) > 1:
                yield Finding(
                    table,
                    f"{len(names)} columns say the same of a version "
                    f"({', '.join(sorted(names))}): "
                    f"{role.lower().replace('_', ' ')}; keep one",
                )


@RULES.rule("V506", "warning", "A type-2 dimension says how it versions")
def v506(model: Model) -> Iterator[Finding]:
    """Flag a type-2 dimension nothing can tell the versions of apart.

    Type 2 keeps a row per change, so something must distinguish those rows.
    Varda does not insist on a mechanism — the field uses a period, a flag
    and a counter, and calling any one mandatory would reject working
    designs. It insists that a *discriminator* be named, because a dimension
    versioning by a mechanism nobody declared cannot have its uniqueness
    generated or its current row found by anything but guesswork.

    A start instant and a counter discriminate; `is_current` does not. It is
    true of exactly one version, so a key carrying it permits every superseded
    row to repeat — the constraint would be there and mean nothing. All three
    strategies Varda documents pair the flag with a start for this reason.
    """
    for table in model.dimensions:
        marks = (*table.version_starts, *table.version_numbers)
        if table.scd == "TYPE_2" and not marks:
            yield Finding(
                table,
                "nothing tells one version from another; add valid_from or "
                "version_number to version_columns",
            )


@RULES.rule(
    "V507", "error", "A previous value names another attribute of its table"
)
def v507(model: Model) -> Iterator[Finding]:
    """Flag ``previous_of`` naming nothing a previous value can be of.

    A type-3 column holds what one attribute was before its last change, so
    both are attributes of one table: a key that changed is a new entity,
    which is what the durable key is for, and a measure is a fact's. A name
    the table does not have, the column itself, or a chain that comes back
    to where it started is a previous value of nothing.
    """
    for table in model.tables:
        for column in table.columns:
            ref = column.previous_of
            if ref is None:
                continue
            problem = _previous_problem(column, ref.target, ref.name)
            if problem is not None:
                yield Finding(column, problem)


def _previous_problem(
    column: Column, target: Column | None, name: str
) -> str | None:
    """Say why a previous value is of nothing, if it is."""
    table = column.table
    if column.role != "ATTRIBUTE":
        return "only an attribute can have previous_of"
    if target is None:
        return (
            f"previous_of names {name!r}, which is not a column of {table.name}"
        )
    if target is column:
        return "previous_of names this column itself"
    if target.role != "ATTRIBUTE":
        return (
            f"previous_of names {name!r}, which is no attribute; only an "
            "attribute changes in place"
        )
    return _cycle(column)


def _cycle(column: Column) -> str | None:
    """Say how a chain of previous values comes back to ``column``, if it does.

    A cycle that does not pass through ``column`` is left to its members,
    each of which reports it.
    """
    seen = [column.name]
    ref = column.previous_of
    step = ref.target if ref is not None else None
    while step is not None and step.previous_of is not None:
        seen.append(step.name)
        step = step.previous_of.target
        if step is column:
            chain = " -> ".join([*seen, column.name])
            return f"previous_of goes round in a cycle ({chain})"
        if step is not None and step.name in seen:
            return None
    return None


@RULES.rule(
    "V508", "error", "A previous value stores what its current value does"
)
def v508(model: Model) -> Iterator[Finding]:
    """Flag a previous value that cannot hold what the current one held.

    Every change copies the current value into the previous one. A
    different type fails on the first copy, or worse converts; a narrower
    width truncates exactly the values long enough to be worth noticing.
    """
    for table in model.tables:
        for column in table.columns:
            ref = column.previous_of
            current = ref.target if ref is not None else None
            if current is None or current is column:
                continue  # V507 reports it
            mine, theirs = analysis.storage(column), analysis.storage(current)
            if mine is not None and theirs is not None and mine != theirs:
                yield Finding(
                    column,
                    f"this is {column.range} and holds the previous value of "
                    f"{current.name}, which is {current.range}; give both "
                    "one type",
                )
                continue
            wide, narrow = current.max_length, column.max_length
            if wide is not None and narrow is not None and narrow < wide:
                yield Finding(
                    column,
                    f"this has room for {narrow} characters and holds the "
                    f"previous value of {current.name}, which has room for "
                    f"{wide}; the longest values would be cut",
                )


@RULES.rule(
    "V509", "error", "Previous values belong to a dimension that changes"
)
def v509(model: Model) -> Iterator[Finding]:
    """Flag a previous value on a table whose rows are never revised.

    A fact records what happened and a bridge what belongs to what; neither
    is updated in place, so neither has a value before a change. Nor has a
    type-0 dimension, which keeps the original value by definition.
    """
    for table in model.tables:
        for column in table.columns:
            if column.previous_of is None:
                continue
            if table.role is not None and not table.is_dimension:
                yield Finding(
                    column,
                    f"the rows of a {str(table.role).lower()} are not "
                    "revised; a previous value belongs to a dimension",
                )
            elif table.scd == "TYPE_0":
                yield Finding(
                    column,
                    "a type 0 dimension never changes, so nothing has a "
                    "previous value",
                )


# -------------------------------------------------------------------------
# V6xx — hierarchies
#
# The named paths a dimension is drilled down. The largest family, and
# the one whose claims are least checkable: that levels are real is a
# question about the schema, and that each rolls up into exactly one
# parent is a question about the data.
# -------------------------------------------------------------------------


#: The column roles that cannot name a level to a reader.
#:
#: A level names what someone drilling the dimension sees, so this is a
#: question about display and not about identity. A surrogate key and a
#: foreign key are both fine identities and neither is readable — nobody
#: drills into `4718`, and a durable key is no more readable for lasting
#: longer. A measure is what gets aggregated rather than what it
#: is grouped by, and a versioning column separates versions of one row
#: rather than placing it in a hierarchy.
_NOT_A_LEVEL = (
    frozenset({"SURROGATE_KEY", "DURABLE_KEY", "FOREIGN_KEY", "MEASURE"})
    | VERSIONING_ROLES
)


@RULES.rule("V602", "error", "Hierarchy levels are distinct")
def v602(model: Model) -> Iterator[Finding]:
    """Flag a column appearing twice in one hierarchy.

    A level that is its own ancestor is not a drill path. Usually a copy and
    paste, and always meaningless.
    """
    for table in model.tables:
        for hierarchy in table.hierarchies:
            seen: set[str] = set()
            for level in hierarchy.specs:
                if level in seen:
                    yield Finding(
                        hierarchy,
                        f"the level {level} is in this hierarchy twice",
                    )
                seen.add(level)


@RULES.rule("V603", "error", "A hierarchy has at least two levels")
def v603(model: Model) -> Iterator[Finding]:
    """Flag a hierarchy of one level, or none.

    One level is a column, not a path. Nothing rolls up into anything, so
    every consumer that offers a drill-down offers a single step to nowhere.
    """
    for table in model.tables:
        for hierarchy in table.hierarchies:
            if hierarchy.kind != HierarchyKind.LEVELS:
                continue  # another kind has no levels
            if len(hierarchy.levels) >= HIERARCHY_MIN_LEVELS:
                continue
            yield Finding(
                hierarchy,
                "a hierarchy needs at least two levels, coarse to fine",
            )


@RULES.rule(
    "V605", "error", "Hierarchy levels are the kind of column a level can be"
)
def v605(model: Model) -> Iterator[Finding]:
    """Flag a level named by a column a reader cannot drill.

    A bare foreign key gets its own message, because it is the near-miss a
    snowflake invites: the coarser levels are their own tables, so the only
    thing to hand is the key, and a path of keys renders as integers. The
    reference form reaches past it to something readable.
    """
    for table in model.tables:
        for hierarchy in table.hierarchies:
            for level in hierarchy.levels:
                column = level.column
                if column is None or column.role not in _NOT_A_LEVEL:
                    continue
                if (
                    column.role == ColumnRole.FOREIGN_KEY
                    and not level.is_reference
                ):
                    ref = column.references
                    target = (
                        ref.name
                        if ref is not None and ref.name
                        else "the dimension it points at"
                    )
                    message = (
                        f"the level {level.spec} is a key, which nobody can "
                        "read; name what it points at instead, as in "
                        f"{level.spec}.name, with an attribute of {target}"
                    )
                else:
                    message = (
                        f"the level {level.spec} is a "
                        f"{str(column.role).lower().replace('_', ' ')}, "
                        "which nobody can drill into; a level is an attribute "
                        "or a natural key"
                    )
                yield Finding(hierarchy, message)


def _into(ref: Ref[Column] | None, home: Table, what: str) -> str | None:
    """Say why a field does not name a foreign key into ``home``, if not."""
    if ref is None:
        return None
    column = ref.target
    if column is None:
        role = ref.name.removesuffix("_key")
        return (
            f"{what} names {role!r}, which is no dimension there; add it "
            f"under dimensions:, as in {role}: {home.name}"
        )
    if column.role != "FOREIGN_KEY":
        return (
            f"{what} names {ref.name!r}, which references nothing; it has to "
            f"reference {home.name}"
        )
    target = column.references.target if column.references else None
    if target is not home:
        named = column.references.name if column.references else "nothing"
        return (
            f"{what} names {ref.name!r}, which references {named}; it has "
            f"to reference {home.name}, the table the hierarchy is on"
        )
    return None


@RULES.rule(
    "V609", "error", "A parent-child hierarchy's parent is a key into its table"
)
def v609(model: Model) -> Iterator[Finding]:
    """Flag a parent that cannot name a row of the hierarchy's own table.

    The tree is the table's rows, each naming another of them. A parent
    that is not a foreign key, or one into another table, describes a
    snowflake rather than a tree, and a query walking it walks off the edge.
    """
    for table in model.tables:
        for hierarchy in table.hierarchies:
            if hierarchy.kind != HierarchyKind.PARENT_CHILD:
                continue
            problem = _into(hierarchy.parent, table, "parent")
            if problem is not None:
                yield Finding(hierarchy, problem)


@RULES.rule(
    "V610", "error", "A bridged hierarchy's bridge relates its table to itself"
)
def v610(model: Model) -> Iterator[Finding]:
    """Flag a bridge that cannot hold this dimension's tree.

    It has to be a bridge, and its ancestor and descendant two
    distinct foreign keys into the dimension the hierarchy is on. The depth,
    where declared, is a whole number of steps.
    """
    for table in model.tables:
        for hierarchy in table.hierarchies:
            if hierarchy.kind != HierarchyKind.BRIDGED:
                continue
            for problem in _bridge_problems(hierarchy):
                yield Finding(hierarchy, problem)


def _bridge_problems(hierarchy: Hierarchy) -> Iterator[str]:
    """Say each way a bridged hierarchy's bridge cannot hold its tree."""
    table = hierarchy.table
    ref = hierarchy.bridge
    bridge = ref.target if ref is not None else None
    if ref is None:
        return
    if bridge is None or not bridge.is_bridge:
        yield f"flattened_in names {ref.name!r}, which is no bridge"
        return
    for field, part in (
        ("from", hierarchy.ancestor),
        ("to", hierarchy.descendant),
    ):
        problem = _into(part, table, field)
        if problem is not None:
            yield problem
    up, down = hierarchy.ancestor, hierarchy.descendant
    same = up is not None and down is not None and up.target is down.target
    if same and up is not None and up.target is not None:
        yield "from and to name one column; they are two"
    depth = hierarchy.depth
    if depth is None:
        return
    if depth.target is None:
        yield (
            f"depth names {depth.name!r}, which is not a column of "
            f"{bridge.name}"
        )
    elif analysis.storage(depth.target) not in analysis.WHOLE:
        yield (
            f"depth names {depth.name!r}, which is "
            f"{depth.target.range}; a depth is a whole number of steps"
        )


# -------------------------------------------------------------------------
# V7xx — measures
#
# This family exists because the wrong answer here is the most
# expensive error a dimensional model produces. A structural mistake
# usually breaks a query; an additivity mistake returns a number that
# looks entirely reasonable and is wrong, to someone who will act on
# it.
# -------------------------------------------------------------------------


@RULES.rule("V704", "error", "Measures live on facts and bridges")
def v704(model: Model) -> Iterator[Finding]:
    """Flag a measure on a dimension.

    A numeric column on a dimension is usually an attribute — a size, a band,
    a credit limit. When it genuinely is a measure, the dimension is doing a
    fact's job and the grain of any aggregate over it is undefined.
    """
    for table in model.dimensions:
        for column in table.measures:
            yield Finding(
                column,
                "a dimension has no measures; make this an attribute, or "
                "move it to a fact",
            )


@RULES.rule("V706", "warning", "A fact carries measures, or says it does not")
def v706(model: Model) -> Iterator[Finding]:
    """Flag a fact without measures that does not call itself factless.

    Both exist: a table whose rows are the information, such as who came on
    which day, and one whose numbers somebody still has to add. They look the
    same, so the model says which it is.

    An accumulating snapshot with a date has said it: the dates of its steps
    are what it is for. Called factless, it would lose what V408 knows of
    such a date, that an empty one says which step comes next.
    """
    for table in model.facts:
        if table.measures or table.fact_type == "FACTLESS":
            continue
        steps = table.fact_type == FactType.ACCUMULATING_SNAPSHOT
        if steps and any(_is_day(c) for c in table.foreign_keys):
            continue
        yield Finding(
            table,
            "a fact without measures; add one, or say fact_type: factless",
        )


@RULES.rule("V707", "warning", "Decimal measures declare precision and scale")
def v707(model: Model) -> Iterator[Finding]:
    """Flag a decimal measure that does not say what it keeps.

    A warning, and scoped to measures on purpose. Every string column in a
    model could be asked for a width on the same reasoning, and asking would
    fire a dozen times on a small star and be switched off. This fires rarely
    and covers the case that costs money: a measure is the number somebody
    acts on, and a decimal one silently rounded is wrong in the way that
    still looks like an answer. How many digits a bare decimal keeps
    differs per database.
    """
    for table in model.tables:
        for column in table.measures:
            if not column.parameterizes("precision"):
                continue
            if column.precision is not None and column.scale is not None:
                continue
            yield Finding(
                column,
                "say how many digits to keep, as in decimal(18,2), or use a "
                "named type such as money",
            )


@RULES.rule(
    "V708",
    "error",
    "A semi-additive aggregate belongs to a semi-additive measure",
)
def v708(model: Model) -> Iterator[Finding]:
    """Flag an aggregate where there is no exception to take.

    On an additive measure it contradicts the additivity — a sum is what
    the measure takes everywhere — and on a non-additive one it reads as
    permission to take the last ratio across days, which is still a ratio
    nobody recomputed.
    """
    for table in model.tables:
        for column in table.columns:
            if not _declares(column, "semi_additive_aggregate"):
                continue
            if column.additivity == "SEMI_ADDITIVE":
                continue
            yield Finding(
                column,
                "an aggregate says what a semi-additive measure takes in "
                "place of the sum, and this one is not semi-additive",
            )


@RULES.rule("V709", "error", "FIRST and LAST order by one dimension")
def v709(model: Model) -> Iterator[Finding]:
    """Flag a first or last value taken across several dimensions at once.

    The last balance across days is the balance on the last day. The last
    across days and scenarios has no meaning until somebody says which of
    the two orders, and the second one is a decision the model has not
    made. A minimum, maximum and average need no order and are left alone.
    """
    for table in model.tables:
        for column in table.measures:
            chosen = column.semi_additive_aggregate
            # The column of its unit doesn't count: nothing is taken there.
            unit = column.unit_from and column.unit_from.name
            over = sum(r.name != unit for r in column.semi_additive_keys)
            if chosen not in ORDERED_AGGREGATES or over <= 1:
                continue
            yield Finding(
                column,
                "first and last need one dimension to go by; name one, or "
                "take min, max or average",
            )


@RULES.rule("V712", "warning", "A unit is a unit, and not what it measures")
def v712(model: Model) -> Iterator[Finding]:
    """Flag a unit such as ``currency`` or ``weight``.

    It fills in the field, so nothing asks for the unit any more, and no
    reader learns whether the numbers are euros or dollars. Varda can't know
    every unit there is, so it only names the words that are never one.
    """
    for element in _with_units(model):
        word = (element.unit or "").strip().casefold()
        instead = KINDS_OF_QUANTITY.get(re.split(r"[\s_]+", word)[-1])
        if instead is None:
            continue
        yield Finding(
            element,
            f"{element.unit} is what the numbers measure, not their unit; "
            f"write the unit, such as {instead}",
        )


def _with_units(model: Model) -> Iterator[Column | PermissibleValue]:
    """List what has a unit: a column, and a code that says what one is in."""
    for table in model.tables:
        yield from (c for c in table.columns if c.unit_of_measure)
    for enum in model.enums:
        yield from (v for v in enum.values if v.unit_of_measure)


@RULES.rule("V713", "error", "A unit's code and terms can be read")
def v713(model: Model) -> Iterator[Finding]:
    """Flag a unit that a program can't look up.

    The label is for people and may be anything. ``ucum_code``,
    ``has_quantity_kind`` and ``exact_mappings`` are for programs, and go
    into ``bindings.json`` for them. So a code has to look like UCUM, which
    has no spaces and only plain letters: ``urad`` for ``µrad``. A term has
    to lead somewhere, as ``unit:KiloGM`` does. Whether UCUM has the code, or
    QUDT the term, Varda doesn't know.
    """
    for element in _with_units(model):
        unit = element.unit_of_measure
        if unit is None:
            continue
        code = unit.ucum_code
        if code is not None and UCUM.fullmatch(code) is None:
            yield Finding(
                element,
                f"{code} is no UCUM code: those have no spaces and only "
                "plain letters, such as urad, m3/h and {each}",
            )
        terms = [("has_quantity_kind", unit.has_quantity_kind)]
        terms += [("exact_mappings", term) for term in unit.exact_mappings]
        for part, term in terms:
            if term is not None and model.expand(term) is None:
                yield Finding(
                    element,
                    f"{part} of its unit is {term}, which is no term; "
                    "write one such as quantitykind:Mass or unit:KiloGM, "
                    "with a prefix varda.yaml knows",
                )


# -------------------------------------------------------------------------
# V8xx — physical naming and types
#
# What the generators emit. A physical name identifies one table or one
# column, or it identifies nothing; a type facet parameterizes the type
# emitted beside it, or it parameterizes nothing.
# -------------------------------------------------------------------------


def _claim(names: list[str]) -> str:
    """Phrase the colliding names, saying when they differ only in case.

    Quoting an identifier does not settle case everywhere. PostgreSQL treats
    `"Foo"` and `"foo"` as two tables; DuckDB refuses the second as a
    duplicate. A model is checked once and may be generated for any of the
    dialects, so a pair that only some databases distinguish is refused here
    rather than left to whichever one the output meets first.
    """
    unique = sorted(set(names))
    if len(unique) == 1:
        return f"physical name {unique[0]!r} is"
    listed = " and ".join(repr(n) for n in unique)
    return (
        f"physical names {listed} differ only in case, which not every "
        f"database distinguishes, and are"
    )


def _named_by(element: Table | Column) -> str:
    """Say where an element's physical name came from.

    The realistic collision is not two identical `physical_name:` lines — it is
    one declared name meeting one derived from a table's or column's own name.
    A message that only says "duplicate" sends a reader looking for a line that
    is not there.
    """
    if element.physical_declared:
        return f"{element.name} (physical_name)"
    if isinstance(element, Column) and element.physical_from_naming:
        surrogate = element.role == ColumnRole.SURROGATE_KEY
        setting = "surrogate_key" if surrogate else "reference"
        return f"{element.name} (naming: {setting})"
    return f"{element.name} (derived)"


@RULES.rule("V801", "error", "Physical table names are unique")
def v801(model: Model) -> Iterator[Finding]:
    """Flag two tables with one name in the database.

    Everything is generated into one schema, so a physical name identifies a
    table or it identifies nothing. Two tables sharing one emit two
    `CREATE TABLE` statements for the same name: the database refuses the
    second, and the model quietly describes a table the warehouse does not
    have.

    It happens without anybody writing the same name twice: one derived name
    meets a `physical_name:`.
    """
    claimed: dict[str, list[Table]] = {}
    for table in model.tables:
        claimed.setdefault(table.physical.casefold(), []).append(table)
    for _, tables in sorted(claimed.items()):
        if len(tables) < COLLIDING:
            continue
        who = " and ".join(_named_by(t) for t in tables)
        what = _claim([t.physical for t in tables])
        # Reported against a table of this project, where one of them is. A
        # collision with a shared table is this project's to fix — it chose
        # the name that clashed — and naming the shared one instead would
        # file the fault under the project that was there first, where
        # `--skip-imported` would then hide it. Both are named either way.
        subject = next((t for t in tables if not t.is_imported), tables[0])
        yield Finding(
            subject,
            f"{what} claimed by {who}; one name cannot be two tables",
        )


@RULES.rule("V802", "error", "Physical column names are unique in a table")
def v802(model: Model) -> Iterator[Finding]:
    """Flag two columns of one table that emit one column.

    The same mistake a level down, and the same silence: the emitted
    `CREATE TABLE` carries the name twice and no database accepts it.

    Checked over the keys and version columns varda adds as well.
    """
    for table in model.tables:
        claimed: dict[str, list[Column]] = {}
        for column in table.columns:
            claimed.setdefault(column.physical.casefold(), []).append(column)
        for _, columns in sorted(claimed.items()):
            if len(columns) < COLLIDING:
                continue
            who = " and ".join(_named_by(c) for c in columns)
            what = _claim([c.physical for c in columns])
            yield Finding(
                table,
                f"{what} claimed by columns {who}; "
                f"one name cannot be two columns",
            )


@RULES.rule("V805", "error", "A column of codes is wide enough for them")
def v805(model: Model) -> Iterator[Finding]:
    """Flag a declared width that a code of the column's list overruns.

    A column of codes is as wide as its longest code unless the model says
    otherwise, and saying otherwise is allowed: a column may be sized for
    the codes a list will grow into. Sized below one it holds already, it
    is a column the `CHECK` beside it permits a value the type refuses —
    the load fails on a row the model calls valid, or, on an engine that
    truncates, stores a code that means nothing.
    """
    for table in model.tables:
        for column in table.columns:
            width = column.max_length
            if column.enum is None or width is None:
                continue
            long = [c for c in column.enum.codes if len(c) > width]
            if long:
                yield Finding(
                    column,
                    f"there is room for {width} characters, and "
                    f"{column.range} has longer codes: "
                    f"{', '.join(map(repr, long))}. Make it at least "
                    f"{max(map(len, long))}, or leave the width out",
                )


@RULES.rule("V806", "error", "A number column's bounds are numbers, in order")
def v806(model: Model) -> Iterator[Finding]:
    """Flag a bound that cannot become a `CHECK`.

    A bound that is not a number, `maximum: ten`, and a minimum above
    the maximum, which no row satisfies: either would be a constraint
    nothing can be loaded under, or one silently left out.
    """
    for table in model.tables:
        for column in table.columns:
            if not analysis.numeric(column):
                continue  # V807's
            given = {
                "minimum": column.minimum_value,
                "maximum": column.maximum_value,
            }
            read = {k: analysis.number(v) for k, v in given.items()}
            for key, value in given.items():
                if value is not None and read[key] is None:
                    yield Finding(
                        column,
                        f"{key} is {value!r}, which is not a number; a "
                        f"{column.range} column is bounded by numbers",
                    )
            low, high = read["minimum"], read["maximum"]
            if low is not None and high is not None and low > high:
                yield Finding(
                    column,
                    f"the minimum, {analysis.spelled(low)}, is above the "
                    f"maximum, {analysis.spelled(high)}",
                )


@RULES.rule("V807", "warning", "A bound is on a number")
def v807(model: Model) -> Iterator[Finding]:
    """Say which bounds appear in no generated file.

    Varda checks bounds on numbers only. On text the order is the database's
    collation, so one `CHECK` accepts different values on two engines; a date's
    literal is spelled differently on each. Said, because a bound the model
    states and no file carries reads as one being kept.
    """
    for table in model.tables:
        for column in table.columns:
            if analysis.numeric(column):
                continue
            bounds = (column.minimum_value, column.maximum_value)
            if any(b is not None for b in bounds):
                yield Finding(
                    column, "only a number can have a minimum and a maximum"
                )


#: The types that hold a whole document, as a message says them.
WORDS = {"json": "JSON", "variant": "a variant"}


@RULES.rule("V808", "error", "JSON or a variant is no key, level or measure")
def v808(model: Model) -> Iterator[Finding]:
    """Flag a JSON or variant column that has to be compared or summed.

    One value can be written in many ways. DuckDB takes `{"a": 1}` and
    `{"a":1}` as two keys, so a unique key over such a column keeps nothing
    apart. PostgreSQL refuses the key, as it can't compare two `JSON` values
    at all. DuckDB refuses a key over a `VARIANT`. Nobody can drill into one
    or add it up either. Take the part that counts out of it, into a column of
    its own.
    """
    for table in model.tables:
        used: dict[Column, str] = {}
        for column in table.measures:
            used[column] = "a measure"
        for hierarchy in table.hierarchies:
            for level in hierarchy.levels:
                if level.column is not None:
                    used[level.column] = "a level of a hierarchy"
        keys = [table.surrogate_keys, *analysis.unique_claims(table)]
        for column in (c for key in keys for c in key):
            used[column] = "part of a key"
        for column, what in used.items():
            stored = analysis.storage(column)
            if stored in WORDS:
                yield Finding(
                    column,
                    f"this is {WORDS[stored]} and {what}; put the part of "
                    "it that counts in a column of its own",
                )


# ---------------------------------------------------------------------------
# V9xx — what the model means, in the vocabulary
#
# These read the vocabularies pinned under `vocabulary: pinned:`, and are
# silent when none is. Each looks at what stands after `means:`: of a
# table, of a column, and of the code lists columns hold and their codes.
# ---------------------------------------------------------------------------


def _found(pinned: bind.Pinned, bound: bind.Bound) -> Mapping[str, Any] | None:
    """Find what a term is in the vocabulary, or ``None``."""
    if bound.iri is None:
        return None
    found = pinned.find(bound.iri)
    return None if found is None else found[1]


@RULES.rule("V901", "error", "A term is in the vocabulary")
def v901(model: Model) -> Iterator[Finding]:
    """Flag a term that neither a pinned nor a standard vocabulary has.

    The vocabulary is somebody else's, and it moves: a steward renames a
    property, and a column that names the old one now means nothing. A
    release keeps a renamed or retired term with its replacement, so one
    that is missing is usually a typo, or a term not yet made. The message
    guesses from the name, the way a reviewer would.

    `standard:` names the vocabularies used without a release of theirs —
    `rdfs:label` means what it means — and their terms are accepted as they
    are. A prefix nobody declared is reported here too: the term stands for
    nothing at all.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    labels = ", ".join(d.label for d in pinned.digests)
    for bound in bind.bindings(model):
        if bound.iri is None:
            prefix = bound.written.partition(":")[0]
            yield Finding(
                bound.element,
                f"{bound.said}: nothing says what {prefix} stands for",
            )
            continue
        if pinned.is_standard(bound.iri) or pinned.find(bound.iri):
            continue
        if not pinned.is_own(bound.iri):
            yield Finding(
                bound.element,
                f"{bound.said} is in none of the vocabularies in use "
                f"({labels}); if it is from a standard vocabulary, name that "
                "under vocabulary: standard: in varda.yaml",
            )
            continue
        guess = pinned.like(bound.iri)
        hint = (
            f"; did you mean {' or '.join(pinned.label(g) for g in guess)}?"
            if guess
            else ""
        )
        known = standard.split(bound.iri)
        if not hint and known is not None and known[2] in known[1].names:
            hint = (
                f"; it is a term of {known[1].title}, so add "
                f"{bound.written.partition(':')[0]} under vocabulary: "
                "standard: in varda.yaml"
            )
        yield Finding(
            bound.element,
            f"{bound.said} is not in the vocabulary ({labels}){hint}",
        )


#: What each part of a model means, and how a message says so.
_EXPECTED: Mapping[str, tuple[frozenset[str], str]] = {
    # A relation too, for a table whose rows are links: V913 looks at that.
    "table": (frozenset({"class", "object"}), "a kind of thing"),
    "column": (bind.PROPERTY_KINDS, "a property"),
    "codes": (frozenset({"term", "group"}), "a term"),
    "code": (frozenset({"term", "individual"}), "a term"),
}

_KIND_NAMES: Mapping[str, str] = {
    "term": "a term",
    "class": "a kind of thing",
    "object": "a relation",
    "datatype": "a property",
    "annotation": "a remark",
    "property": "a property",
    "individual": "an individual",
    "group": "a group of terms",
}


@RULES.rule(
    "V902",
    "error",
    "What a table means is a kind of thing or a relation, a column a property",
)
def v902(model: Model) -> Iterator[Finding]:
    """Flag a kind of thing where a property is needed, and the reverse.

    `means:` of a table says what each row is, so it names a kind of thing
    (in RDF: a class). Where each row is a link between two things, as in a
    table of the stations a disruption affects, it names a relation; V913
    looks at its ends. That of a column says what it holds, so it names a
    property, and that of a dimension reference a relation. A code list
    names the term whose kinds the codes are, and each code one of them. A
    term is not a class — `acme:shipment` is the word, `acmeo:Shipment` the
    class that models it — and the message names that class where the
    vocabulary has one. What is only `close:` or `related:` may be anything.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    for bound in bind.bindings(model):
        expected = _EXPECTED.get(bound.kind)
        entity = _found(pinned, bound)
        if expected is None or entity is None:
            continue
        kinds, wanted = expected
        kind = str(entity.get("kind"))
        if kind in kinds:
            continue
        yield Finding(
            bound.element,
            f"{bound.said} is {_KIND_NAMES.get(kind, kind)}, not {wanted}"
            + _kind_hint(pinned, bound, entity),
        )


def _kind_hint(
    pinned: bind.Pinned, bound: bind.Bound, entity: Mapping[str, Any]
) -> str:
    """Say what to write instead of a binding of the wrong kind."""
    models = [pinned.label(c) for c in entity.get("classes", [])]
    if bound.kind == "table" and models:
        return f"; the kind of thing it names is {' or '.join(models)}"
    if bound.kind == "column":
        return (
            "; a dimension needs a relation and a column a property, such as "
            '"has carrier"'
        )
    return ""


def _property(
    model: Model, pinned: bind.Pinned, column: Column
) -> tuple[str, Mapping[str, Any]] | None:
    """Find the property a column means, if the vocabulary has it."""
    iri = model.expand(column.uri) if column.uri else None
    found = pinned.find(iri) if iri else None
    if iri is None or found is None:
        return None
    if found[1].get("kind") not in bind.PROPERTY_KINDS:
        return None  # V902's
    return iri, found[1]


def _class(model: Model, pinned: bind.Pinned, table: Table) -> str | None:
    """Find the class a table means, if the vocabulary has it."""
    iri = model.expand(table.uri) if table.uri else None
    return iri if iri and pinned.kind(iri) == "class" else None


@RULES.rule("V913", "error", "A table that means a relation has both ends")
def v913(model: Model) -> Iterator[Finding]:
    """Flag a table that means a relation without naming two things.

    `affects station` leads from a disruption to a station. A table that
    means it says so once per row, so its grain has to name both: a
    dimension it references, or a number that is the whole key of another
    table, by the same name and type. Both tables have to say, with
    `means:`, what kind of thing their rows are, and these have to be what
    the relation leads from and to. Where either could come first, the first
    in the grain does.
    """
    for table in model.tables:
        if relation.meant(model, table) is None:
            continue
        found = relation.read(model, table)
        if isinstance(found, str):
            yield Finding(table, f"{table.uri} is a relation: {found}")


@RULES.rule("V903", "warning", "A column's property applies to its table")
def v903(model: Model) -> Iterator[Finding]:
    """Flag a property whose domain does not include the table's class.

    `has shipper` applies to shipments. A column that means it in a table
    of carriers says carriers have shippers, which the vocabulary does not
    say; usually the column is in the wrong table, or means another
    property. The table's class counts with every class above it, so a
    property of parties applies to a table of shippers.

    What a number `determines` is about the thing with that number. `run by`
    applies to a train service, so in a table of stops it is right for a
    column that the number of the service determines. A dimension can
    determine others in the same way, and then they are about its member.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    for table in model.tables:
        cls = _class(model, pinned, table)
        if cls is None:
            continue
        above = pinned.above(cls)
        for column in table.columns:
            found = _property(model, pinned, column)
            if found is None:
                continue
            prop, entity = found
            domain = entity.get("domain", [])
            if not domain or above & set(domain):
                continue
            if relation.owner(model, column) is None:
                yield Finding(
                    column,
                    f"{pinned.label(prop)} applies to "
                    f"{', '.join(pinned.label(d) for d in domain)}, and the "
                    f"rows of {table.name} are {pinned.label(cls)}"
                    + _could_determine(model, pinned, column, set(domain)),
                )


def _could_determine(
    model: Model, pinned: bind.Pinned, column: Column, domain: set[str]
) -> str:
    """Name the column whose thing a property applies to, if there is one."""
    if column.table.is_dimension:
        return ""  # where a link can't have determines
    for other in (*column.table.degenerates, *column.table.foreign_keys):
        named = relation.stands(model, other) if other.references else None
        kinds = (
            (named.kind,)
            if isinstance(named, relation.Named)
            else relation.leads(model, other)
        )
        if other is not column and any(
            pinned.above(kind) & domain for kind in kinds
        ):
            name = other.name
            if other.references is not None:
                name = name.removesuffix("_key")
            return (
                f"; if it is the same in every row with one {name}, "
                f"list it under determines: of {name}"
            )
    return ""


@RULES.rule("V904", "warning", "A dimension reference means a relation")
def v904(model: Model) -> Iterator[Finding]:
    """Flag a foreign key that means anything but a link to the rows it joins.

    A foreign key links a row to a row of another table, which is what a
    relation says: `has shipper` from a shipment to a party. Its
    range should hold the referenced table's rows — the table's class or a
    class above it.

    A range narrower than the referenced table is fine and said nothing
    about: a role-playing dimension holds every party, and `has shipper`
    reaches only the shippers among them. A foreign key that means a plain
    property is V905's.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    for table in model.tables:
        for column in table.foreign_keys:
            found = _property(model, pinned, column)
            if found is None:
                continue
            prop, entity = found
            kind = entity.get("kind")
            if kind == "datatype":
                continue
            if kind != "object":
                yield Finding(
                    column,
                    f"{pinned.label(prop)} is "
                    f"{_KIND_NAMES.get(str(kind), str(kind))}; a dimension "
                    "reference links rows, so it means a relation",
                )
                continue
            ref = column.references
            target = ref.target if ref is not None else None
            cls = _class(model, pinned, target) if target else None
            rng = entity.get("range", [])
            if not rng or cls is None or target is None:
                continue
            fits = pinned.above(cls) & set(rng) or any(
                cls in pinned.above(r) for r in rng
            )
            if not fits:
                yield Finding(
                    column,
                    f"{pinned.label(prop)} links to "
                    f"{', '.join(pinned.label(r) for r in rng)}, and "
                    f"{target.name} holds {pinned.label(cls)}",
                )


def _fits(column: Column, rng: Iterable[str]) -> bool:
    """Say whether a property's range admits what a column holds.

    True for a range naming anything but XML Schema's datatypes — a code
    system's datatype, a class — which this cannot judge.
    """
    ranges = set(rng)
    if any(
        not (r.startswith(bind.XSD) or r == bind.RDFS_LITERAL) for r in ranges
    ):
        return True
    return any(
        bind.FITS.get(t, frozenset()) & ranges for t in column.type_chain
    )


@RULES.rule(
    "V905",
    "error",
    "A key that means a value reaches it through a natural key",
)
def v905(model: Model) -> Iterator[Finding]:
    """Flag a foreign key that means a value it cannot reach.

    `ship_date_key` is a foreign key into the calendar, and what it means
    is a date: `acmeo:shipDate`, a property. That holds when the
    date is reached through the key — the calendar's natural key holds the
    date itself. A target with no natural key, or one holding another kind
    of value, leaves the property's value nowhere in the data.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    for table in model.tables:
        for column in table.foreign_keys:
            found = _property(model, pinned, column)
            if found is None or found[1].get("kind") != "datatype":
                continue
            prop, entity = found
            ref = column.references
            target = ref.target if ref is not None else None
            if target is None:
                continue
            keys = target.natural_keys
            rng = entity.get("range", [])
            if len(keys) == 1 and (not rng or _fits(keys[0], rng)):
                continue
            if len(keys) != 1:
                why = f"{target.name} has {len(keys) or 'no'} natural keys"
            else:
                why = (
                    f"{target.name}'s natural key {keys[0].name} is "
                    f"{keys[0].range}"
                )
            yield Finding(
                column,
                f"{pinned.label(prop)} holds a value, and {column.name} is a "
                f"foreign key: that holds only through one natural key of "
                f"{target.name} holding that value, and {why}",
            )


@RULES.rule("V906", "error", "A column means a property of its kind of value")
def v906(model: Model) -> Iterator[Finding]:
    """Flag a column of values that means a link, or another kind of value.

    A relation links things; a column that is not a foreign key holds
    values. `shipper_name` that means `has shipper` says the name is
    the shipper. A column of codes is the exception — its codes name
    things — and so is never reported here.

    So is a number that stands for a thing: `part of order` on an order
    number says which order the row is part of. That holds for a number that
    is the whole key of a table, or that `determines` other columns and has
    no table, where the relation leads to one kind of thing.

    A property's range says what kind of value it holds: a text column
    that means a date holds something else than the vocabulary says.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    for table in model.tables:
        for column in table.columns:
            if column.role == ColumnRole.FOREIGN_KEY:
                continue
            found = _property(model, pinned, column)
            if found is None:
                continue
            prop, entity = found
            kind = entity.get("kind")
            rng = entity.get("range", [])
            named = relation.number(model, column)
            if isinstance(named, relation.Named):
                continue
            if named is not None:
                yield Finding(
                    column,
                    f"{pinned.label(prop)} links to things, and this number "
                    f"doesn't say which: {named}",
                )
            elif kind == "object" and column.enum is None:
                yield Finding(
                    column,
                    f"{pinned.label(prop)} links to things, and "
                    f"{column.name} holds values: reference the dimension of "
                    "those things, use a code list of them, or name a "
                    "property"
                    + (
                        ". If it is the number of a thing without a table, "
                        "list under determines: what all its rows share"
                        if column.role == ColumnRole.DEGENERATE_DIMENSION
                        else ""
                    ),
                )
            elif kind == "datatype" and rng and not _fits(column, rng):
                held = ", ".join(r.removeprefix(bind.XSD) for r in rng)
                yield Finding(
                    column,
                    f"{pinned.label(prop)} holds {held}, and {column.name} "
                    f"is {column.range}",
                )


@RULES.rule("V907", "error", "No retired term is used")
def v907(model: Model) -> Iterator[Finding]:
    """Flag a deprecated or withdrawn term, class or property.

    The steward's decision, arriving with a release: the term is no longer
    to be used, and the release says what replaced it and why. A
    renamed one is the same thing under a new IRI, so switching changes
    nothing the data means; the message says which.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    for bound in bind.bindings(model):
        entity = _found(pinned, bound)
        status = entity.get("status") if entity else None
        if entity is None or status not in bind.RETIRED:
            continue
        instead = [pinned.curie(i) for i in entity.get("replacedBy", [])]
        if entity.get("renamed") and instead:
            message = (
                f"{bound.said} was renamed: write {instead[0]}, which means "
                "the same"
            )
        else:
            message = f"{bound.said} is {status}" + (
                f"; use {' or '.join(instead)}" if instead else ""
            )
            why = entity.get("why")
            if why:
                message += f". {why}"
        yield Finding(bound.element, message)


@RULES.rule("V908", "warning", "A code list agrees with the vocabulary")
def v908(model: Model) -> Iterator[Finding]:
    """Flag codes the vocabulary does not give, and codes the list lacks.

    A code list that means a term holds the codes of the terms below it,
    and each code means one of those. A list `varda bind enums` wrote agrees
    until the vocabulary moves on; a hand-written one is held to the same.
    Where terms have codes in several systems, the list is in the one most
    of its codes are from.

    Or it names a group of terms, and its codes are its members' codes,
    as `varda bind enums` writes them from a group.

    Terms below with no code in the vocabulary are not asked for: the
    vocabulary's own checks say whether they should have one.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    for enum, column in bind.code_lists(model):
        term = model.expand(enum.uri) if enum.uri else None
        found = pinned.find(term) if term else None
        if term is None or found is None:
            continue
        entity = found[1]
        if (
            entity.get("kind") not in {"term", "group"}
            or entity.get("status") in bind.RETIRED
        ):
            continue  # V902's or V907's
        yield from _codes_against(model, pinned, enum, column, term)


def _codes_of(entity: Mapping[str, Any], system: str | None) -> list[str]:
    return [
        str(n["code"])
        for n in entity.get("notations", [])
        if system is None or n.get("system") == system
    ]


def _codes_against(
    model: Model,
    pinned: bind.Pinned,
    enum: Enumeration,
    column: Column,
    term: str,
) -> Iterator[Finding]:
    """Compare one code list with the codes its term or group gives."""
    system = pinned.code_system(term, {v.text for v in enum.values})
    group = pinned.kind(term) == "group"
    below = set(pinned.members(term) if group else pinned.below(term))
    where = "in" if group else "below"
    meant: set[str] = set()
    lead = f"{enum.name}: "
    for value in enum.values:
        if value.meaning is None:
            yield Finding(
                column,
                f"{lead}{value.text} means no term; add means: with the "
                f"term {where} {pinned.curie(term)} it stands for",
            )
            continue
        meaning = model.expand(value.meaning)
        found = pinned.find(meaning) if meaning else None
        if meaning is None or found is None:
            continue  # V901's
        meant.add(meaning)
        if meaning not in below:
            yield Finding(
                column,
                f"{lead}{value.text} means {pinned.label(meaning)}, which is "
                f"not {where} {pinned.label(term)}",
            )
            continue
        codes = _codes_of(found[1], system)
        if codes and value.text not in codes:
            yield Finding(
                column,
                f"{lead}{value.text} means {pinned.label(meaning)}, whose "
                f"code is {' or '.join(codes)}",
            )
    for missing in sorted(below - meant):
        found = pinned.find(missing)
        if found is None or found[1].get("status") in bind.RETIRED:
            continue
        codes = _codes_of(found[1], system)
        if codes:
            yield Finding(
                column,
                f"{lead}no value for {pinned.label(missing)}, whose code is "
                f"{' or '.join(codes)}",
            )


@RULES.rule("V910", "info", "A draft term is said")
def v910(model: Model) -> Iterator[Finding]:
    """Note a term, class or property still in draft.

    Not wrong — a draft is how a term is proposed, and naming it in a model
    is often why — but it may still change, and whoever reads the model
    should know the meaning is not settled.

    Each one is said where it stands, unless most of the terms in use are
    drafts. Then it is the vocabulary that isn't settled, and saying so once
    leaves the other findings in sight.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    named = [(b, _found(pinned, b)) for b in bind.bindings(model)]
    drafts = [
        b for b, e in named if e is not None and e.get("status") == "draft"
    ]
    several = {b.iri for b in drafts}
    used = {b.iri for b, e in named if e is not None}
    if len(several) >= MANY_DRAFTS and 2 * len(several) > len(used):
        yield Finding(
            _vocabulary_setting(model) or drafts[0].element,
            f"{len(several)} of the {len(used)} terms in use are still a "
            "draft in the vocabulary",
        )
        return
    for bound in drafts:
        yield Finding(
            bound.element,
            f"{bound.said} is still a draft in the vocabulary",
        )


#: From how many drafts on they are counted rather than listed.
MANY_DRAFTS = 5


def _vocabulary_setting(model: Model) -> Place | None:
    """Point at where the project pins its vocabulary."""
    project = model.project
    if project is None:
        return None
    settings = project.settings
    path = ("vocabulary", "pinned")
    return Place(settings.path.name, settings.line(path), path, "vocabulary")


@RULES.rule("V911", "info", "An answered request is said")
def v911(model: Model) -> Iterator[Finding]:
    """Note a term asked for that the vocabulary has answered.

    `means: {wanted: …}` asks for a term. When the vocabulary has one for it
    since, its digest says which, and `varda bind suggest` writes it. When
    its keepers said no, the digest says why, and the model has to mean
    another term, or nothing. An answer is to the words of the request:
    change them, and it is a new request.
    """
    pinned = model.registry.pinned
    for answer in bind.answers(model):
        element = answer.element
        if answer.iri is None or pinned is None:
            why = f": {answer.why.rstrip('.')}" if answer.why else ""
            yield Finding(
                element,
                f"the vocabulary will not have the term asked for{why}; name "
                "another, or say why it means nothing (`nothing: …`)",
            )
            continue
        yield Finding(
            element,
            f"the vocabulary has the term asked for: "
            f"{pinned.label(answer.iri)}; `varda bind suggest --accept "
            f"{element}` writes it",
        )


@RULES.rule("V912", "warning", "A standard vocabulary has the term")
def v912(model: Model) -> Iterator[Finding]:
    """Flag a term that a standard vocabulary doesn't have.

    `standard:` names vocabularies used without a release of theirs, so V901
    accepts whatever is in their address. That leaves two mistakes unsaid: a
    typo, and a prefix that stands for another vocabulary than was meant, as
    in `geo:lat` where `geo` is GeoSPARQL. Varda has a list of the terms of
    the common ones: RDF, RDF Schema, OWL, XML Schema, SKOS, Dublin Core,
    schema.org, FOAF, PROV, DCAT, OWL-Time and GeoSPARQL. It is silent about
    QUDT, and about any other vocabulary.

    A warning, because the list can be behind. schema.org and OWL-Time get
    new terms under the same address, so in those two only a name that looks
    like a known term is reported.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    for bound in bind.bindings(model):
        iri = bound.iri
        if iri is None or not pinned.is_standard(iri) or pinned.find(iri):
            continue
        found = standard.split(iri)
        if found is None:
            continue
        namespace, vocabulary, name = found
        if name in vocabulary.names:
            continue
        guess = vocabulary.like(name)
        if not guess and not vocabulary.complete:
            continue
        lead = bound.written.removesuffix(name)
        if guess:
            hint = f"did you mean {' or '.join(lead + g for g in guess)}?"
        elif "://" in lead:
            hint = "see its documentation for the terms it has"
        else:
            hint = (
                "if it is from another vocabulary, say which address "
                f"{lead.rstrip(':')} stands for under prefixes: in varda.yaml"
            )
        yield Finding(
            bound.element,
            f"{bound.said}: {vocabulary.title} ({namespace}) has no "
            f"{name or 'term without a name'}; {hint}",
        )
