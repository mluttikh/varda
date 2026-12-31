"""SQL DDL generation.

Emits ``CREATE TABLE`` for every table in the model, in an order that lets the
whole file run against an empty database: every table follows the ones it
references, because a foreign key cannot be declared before its target exists.
Facts fall last on their own, since nothing may reference a fact.

How much of the model the database is asked to police is a level rather than
a given — see :data:`LEVELS`. The ordering above runs at every level, even
where no reference is emitted and nothing depends on it, so that changing the
level produces a diff about constraints and not about where the tables sit.

Nothing here is timestamped and nothing depends on the environment. That is
not a stylistic preference — a generated file that changes when nothing about
the model changed makes "is this output current?" unanswerable, and turns
every regeneration into a diff nobody reads.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from . import analysis
from .snapshot import STORED, ColumnRole

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .ext import Context
    from .snapshot import Column, Model, Table

#: Kind of value to SQL type, as PostgreSQL spells it. Deliberately a closed
#: table with no fallback: an unmapped range raises rather than quietly
#: becoming TEXT, because a column silently typed as text is a bug that
#: surfaces years later as a comparison that does not do what it looks like.
#:
#: PostgreSQL rather than an imagined neutral SQL, because there is no such
#: thing and pretending otherwise is how `TIMESTAMP` came to be emitted for a
#: type-2 dimension's `valid_from`: in T-SQL that names a row-version counter
#: with no date in it, so every SCD rule in this package was certifying a
#: column that would hold something else entirely. A dialect that is named can
#: be checked; one that is assumed cannot.
TYPES = {
    "string": "VARCHAR",
    "integer": "INTEGER",
    "bigint": "BIGINT",
    "float": "DOUBLE PRECISION",
    "double": "DOUBLE PRECISION",
    "decimal": "NUMERIC",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "datetime": "TIMESTAMP",
    "timestamptz": "TIMESTAMP WITH TIME ZONE",
    "time": "TIME",
    "uuid": "UUID",
    "json": "JSON",
    "variant": "JSONB",
    "uri": "VARCHAR",
    "uriorcurie": "VARCHAR",
    "ncname": "VARCHAR",
}

#: How a dialect asks for a schema, given the placeholders :func:`generate`
#: fills: `{quoted}` is the schema name as an identifier, `{literal}` is it as
#: a string, and `{exec_body}` is the whole `CREATE SCHEMA` wrapped as one.
#: A template uses the ones it needs and ignores the rest.
#:
#: PostgreSQL's form is the common one and DuckDB and Snowflake both take it.
CREATE_SCHEMA = "CREATE SCHEMA IF NOT EXISTS {quoted};"


@dataclass(frozen=True)
class Dialect:
    """One database's spelling of the DDL Varda emits.

    A narrow record on purpose. This is not an abstraction over SQL — that is
    a transpiler, and a transpiler is a much larger thing to own than a
    generator. It carries the three ways the emitted file actually differs
    between the engines named here: what the types are called, how a schema
    is asked for, and whether a constraint can be stated without also being
    policed.

    Engines are added by being verified, not by being plausible. `bigquery`
    and `oracle` are absent for that reason and not by oversight: BigQuery
    has no `UNIQUE` constraint, and Oracle has no `CREATE SCHEMA` and no UUID
    type. Both need more than a type table, and half a dialect emits a file
    that looks right and does not run. BigQuery's other blocker was needing
    `NOT ENFORCED` on the keys it does have; that one is now a field.
    """

    name: str
    #: Ranges this dialect spells differently, overlaying :data:`TYPES`.
    types: Mapping[str, str] = field(default_factory=dict)
    #: The statement that creates the schema, given `{quoted}` and `{name}`.
    create_schema: str = CREATE_SCHEMA
    #: Whether an unsized string is safe to emit. False where a bare
    #: `VARCHAR` means something other than "as long as it needs to be".
    sizes_strings: bool = False
    #: How this dialect marks a constraint as declared but not policed, or
    #: empty where it cannot say it. A constraint carries two meanings — an
    #: assertion about the data, and an instruction to check every write —
    #: and only some engines separate them. Where this is empty, the only
    #: way to stop the checking is to stop emitting the constraint.
    unenforced: str = ""
    #: Whether a `CHECK` constraint can be stated here. Where it cannot,
    #: an enum column's code list is left to `assertions.sql`, and the DDL
    #: says so beneath the table.
    checks: bool = True
    #: The expression that draws a sequence's next value, given `{name}`,
    #: the sequence as a qualified identifier, and `{literal}`, the same as
    #: a string. PostgreSQL's `nextval` takes the name as text; DuckDB
    #: follows it.
    next_value: str = "nextval({literal})"
    #: Whether a code list can be a type of its own, `CREATE TYPE … AS
    #: ENUM`. Where it cannot, `--enums native` stores it as `check` does.
    native_enums: bool = False
    #: How long a text is, given `{name}`, in an engine whose `VARCHAR(20)`
    #: takes a longer one all the same. Empty where the type holds what it
    #: says, and `assertions.sql` has nothing to add.
    text_length: str = ""
    #: Whether a `variant`, given as `{name}`, holds JSON as one long text.
    #: Empty where the engine reads a text that is put in such a column.
    unread_json: str = ""

    def type_of(self, rng: str) -> str | None:
        """Give this dialect's name for a range, or ``None`` if it has none."""
        return self.types.get(rng, TYPES.get(rng))


DIALECTS: dict[str, Dialect] = {
    # The base table is PostgreSQL's, so this overlays nothing. Named anyway,
    # because "the default" and "PostgreSQL" being the same string is the
    # claim being made and a reader should be able to see it.
    "postgres": Dialect("postgres", native_enums=True),
    # Accepts every spelling in the base table but `JSONB`, `DOUBLE PRECISION`
    # and `UUID` included, and is the engine the test suite executes against.
    # It reads the length of a `VARCHAR` and forgets it: every text is stored
    # whole.
    "duckdb": Dialect(
        "duckdb",
        types={"variant": "VARIANT"},
        native_enums=True,
        text_length="length({name})",
        unread_json=(
            "variant_typeof({name}) = 'VARCHAR'\n"
            "  AND left(ltrim(CAST({name} AS VARCHAR)), 1) IN ('{{', '[')"
        ),
    ),
    # Also accepts the base table. `UUID` is a real type here as of its
    # general availability, so a key that arrives as one stays 16 bytes
    # rather than becoming a 36-character string. JSON is in a `VARIANT`,
    # and it has no type called that.
    #
    # Snowflake enforces `NOT NULL` and nothing else: it records a primary,
    # unique or foreign key and never checks it. `RELY` is the difference
    # between recorded and trusted — the optimizer will eliminate a join
    # against a key marked this way, and will not against one that is not.
    # So the default emission stays bare, which is the honest rendering of
    # "I asked for enforcement and this engine does not enforce", and
    # `--constraints asserted` adds `RELY`, which is the operator saying the
    # loader guarantees it.
    #
    # It has no `CHECK` constraint at all — not unenforced, absent — so an
    # enum column's code list goes to `assertions.sql` at every level.
    #
    # A sequence's next value is a pseudo-column of the sequence rather
    # than a function given its name.
    "snowflake": Dialect(
        "snowflake",
        types={"json": "VARIANT", "variant": "VARIANT"},
        unenforced="RELY",
        checks=False,
        next_value="{name}.NEXTVAL",
    ),
    "sqlserver": Dialect(
        "sqlserver",
        types={
            # `TIMESTAMP` in T-SQL is a synonym for `rowversion`: an
            # incrementing counter, not a time. Emitting it for `valid_from`
            # produces a type-2 dimension whose version period holds no
            # dates, and nothing anywhere reports it.
            "datetime": "DATETIME2",
            "timestamptz": "DATETIMEOFFSET",
            # There is no boolean type; `BIT` is what everyone uses.
            "boolean": "BIT",
            "float": "FLOAT",
            "double": "FLOAT",
            "uuid": "UNIQUEIDENTIFIER",
            # Only SQL Server 2025 has a type for it. This one holds it in
            # every version, and the JSON functions read it.
            "json": "NVARCHAR(MAX)",
            "variant": "NVARCHAR(MAX)",
        },
        # `CREATE SCHEMA` must be the first statement in its batch, so it
        # cannot be guarded by an `IF` directly and goes through `EXEC`.
        # Both halves are string literals, and the second holds a whole
        # statement — so the name is escaped once for the test and the DDL
        # is escaped again for the wrapper. That is why the placeholders are
        # pre-rendered rather than being the bare name: one template cannot
        # express two depths of quoting.
        create_schema="IF SCHEMA_ID({literal}) IS NULL EXEC({exec_body});",
        sizes_strings=True,
        next_value="NEXT VALUE FOR {name}",
    ),
}

#: The dialect assumed when none is named. Today's output, now under its own
#: name rather than under a claim of neutrality.
DEFAULT_DIALECT = "postgres"

#: How much of the model the database is asked to police, weakest last.
#:
#: `enforced` is the default and the right one: a claim the database checks
#: is a claim that stays true. It is not free — on the engines that really
#: enforce, the checking dominates a bulk load, and the cost falls almost
#: entirely on a fact table's grain and its foreign keys.
#:
#: `asserted` says the claims hold and the loader is what makes them hold.
#: Where a dialect can mark a constraint unenforced it is emitted and marked,
#: which keeps it in the catalog and available to the optimizer. Where it
#: cannot, the constraint is emitted as a comment instead, so the DDL still
#: records what the loader is promising.
#:
#: `none` emits bare tables. Column typing and `NOT NULL` stay at every
#: level: they are what a column *is* rather than a claim made about the
#: rows, they cost nothing measurable, and a `VARCHAR(20)` that stops being
#: twenty characters wide is a different schema rather than a faster one.
#:
#: Under the two weaker levels the claims do not disappear — `gen_assertions`
#: emits every one of them as a query that runs once per load instead of once
#: per row.
LEVELS = ("enforced", "asserted", "none")

#: What ``--checks`` takes: whether a bound's or a code list's `CHECK` is
#: declared, apart from the level. Two, not three: a `CHECK` is a claim
#: about one column's values, and the assertions query it at every level,
#: so there is no barer form of it than `asserted`.
CHECK_LEVELS = ("enforced", "asserted")

#: The level assumed when none is named.
DEFAULT_LEVEL = "enforced"


class GenerationError(Exception):
    """A model cannot be generated from, and the run must stop."""


@dataclass(frozen=True)
class Enforcement:
    """What one level of :data:`LEVELS` means against one dialect.

    Resolved once per run rather than tested at each emission site, so that
    "what does `asserted` mean here" has exactly one answer and it is
    written down in one place.
    """

    #: Emit `PRIMARY KEY` on surrogate keys. Kept under `asserted` even
    #: where the rest is dropped: it is a fraction of the load cost, it is
    #: the identity of a dimension row rather than a claim about it, and
    #: every foreign key that names it needs it to exist — standard SQL
    #: requires a reference target to carry a primary or unique key, so a
    #: level that dropped it would have to drop those too and would be
    #: `none` under another name.
    keys: bool
    #: Emit `UNIQUE` for each of the table's unique claims.
    unique: bool
    #: Emit `FOREIGN KEY`.
    references: bool
    #: Emit `CHECK` for an enum column's code list and a number column's
    #: bounds, where the dialect can. By default only under `enforced`: no
    #: engine here can mark a `CHECK` as declared but not policed, so the
    #: weaker levels leave it to the assertions. ``--checks`` decides it
    #: apart from the level, which nothing in SQL prevents: a `CHECK` needs
    #: no other constraint and none needs it, unlike a key, and needs no
    #: index either.
    checks: bool = False
    #: The checks were chosen apart from the level, by ``--checks``. Said
    #: in the header, and in the comment for a check the DDL leaves out.
    checks_chosen: bool = False
    #: Appended to each constraint to mark it declared but not policed.
    suffix: str = ""
    #: Render the claims this level drops as comments, so the DDL still
    #: states what the loader is being trusted to hold.
    documented: bool = False


def enforcement(
    level: str, sql: Dialect, checks: str | None = None
) -> Enforcement:
    """Resolve a level against a dialect, or raise listing the levels.

    ``checks``, one of :data:`CHECK_LEVELS`, overrides whether the level
    declares a `CHECK`; ``None`` leaves it to the level. Named only where
    it differs from the level's own answer, so a run that spells out the
    default generates what it always did.

    `asserted` means one thing — the claims hold, do not check them on every
    write — and reaches the DDL as whichever form the engine has for saying
    it. That is not a silent degradation: the header names the level, and
    where the engine has no way to mark a constraint the claims it drops are
    written into the file as comments. An engine that cannot say something
    is a reason to say it differently, not a reason to refuse.
    """
    rule = _level(level, sql)
    if checks is None:
        return rule
    if checks not in CHECK_LEVELS:
        known = ", ".join(CHECK_LEVELS)
        msg = f"unknown check level {checks!r}. Known levels: {known}"
        raise GenerationError(msg)
    wanted = checks == "enforced"
    if wanted == rule.checks:
        return rule
    return replace(rule, checks=wanted, checks_chosen=True)


def _level(level: str, sql: Dialect) -> Enforcement:
    """Resolve the level alone, every `CHECK` included."""
    if level not in LEVELS:
        known = ", ".join(LEVELS)
        msg = f"unknown constraint level {level!r}. Known levels: {known}"
        raise GenerationError(msg)
    if level == "enforced":
        return Enforcement(keys=True, unique=True, references=True, checks=True)
    if level == "none":
        return Enforcement(keys=False, unique=False, references=False)
    if sql.unenforced:
        return Enforcement(
            keys=True,
            unique=True,
            references=True,
            suffix=f" {sql.unenforced}",
        )
    return Enforcement(
        keys=True, unique=False, references=False, documented=True
    )


#: Who assigns a surrogate key's value, the default first.
#:
#: `loader` is the dimensional default and what Varda assumed before there
#: was a choice: the load assigns each key, and a row arriving without one
#: is refused by `NOT NULL` rather than quietly given one.
#:
#: `sequence` gives every surrogate key a sequence of its own, named
#: `<table>_<column>_seq` — PostgreSQL's own name for a serial column's, so
#: a database built that way is met rather than duplicated — and makes the
#: sequence the column's default. A default, not an identity: a key the
#: load does give is kept, which is what an unknown-member row at `-1`
#: (V408) and a date dimension keyed `20240101` both need. A sequence
#: rather than an identity column because DuckDB has no identity column at
#: all, and SQL Server's refuses a key it did not assign; every dialect
#: here has sequences.
#:
#: Only a surrogate key. A durable key is shared by every version of a
#: type-2 member, and a default would give each version its own. And only
#: a whole number, an `integer` or a type declared in terms of one: a
#: sequence yields nothing else. A `uuid` key given one is refused by
#: PostgreSQL at `CREATE TABLE`, and accepted by DuckDB until the first row
#: that leaves it out. Any other key stays the loader's, and the DDL says so.
KEY_MODES = ("loader", "sequence")

#: The mode assumed when none is named.
DEFAULT_KEYS = "loader"


def sequences(
    model: Model, keys: str, place: analysis.Placement | None = None
) -> dict[Column, str]:
    """Name the sequence each surrogate key draws from, or none.

    Empty under `loader`, and none for a table ``place`` says the run does
    not create or for a key that is not a whole number; see
    :func:`countable`. Raises listing the modes for one Varda does not
    know, and naming both when a sequence would take a name a table or
    another sequence already has: in PostgreSQL a sequence and a table
    share one namespace, so the DDL would stop at the second.
    """
    if keys not in KEY_MODES:
        known = ", ".join(KEY_MODES)
        msg = f"unknown surrogate key mode {keys!r}. Known modes: {known}"
        raise GenerationError(msg)
    if keys == "loader":
        return {}
    created = (place or analysis.Placement()).tables(model.tables)
    taken = {t.physical: f"table {t.physical}" for t in created}
    out: dict[Column, str] = {}
    for table in created:
        for column in table.columns:
            if column.role != ColumnRole.SURROGATE_KEY:
                continue
            if not countable(column):
                continue  # the loader's; the DDL says so beneath the table
            name = f"{table.physical}_{column.physical}_seq"
            if name in taken:
                msg = (
                    f"{column}: its sequence would be named {name!r}, "
                    f"which is already {taken[name]}"
                )
                raise GenerationError(msg)
            taken[name] = f"the sequence of {column}"
            out[column] = name
    return out


def countable(column: Column) -> bool:
    """Flag a column a sequence can fill: a whole number.

    By its type chain, where `bigint` comes down to `integer`, and `uuid` to
    text, so it is not one.
    """
    return "integer" in column.type_chain


#: How an enum column's code list is stored, the default first.
#:
#: `check` stores the code as text as wide as the longest one, with a
#: `CHECK` listing the codes under `enforced` and a query in
#: `assertions.sql` under every level. It runs everywhere, and the list is
#: a constraint, which the weaker levels may leave to the loader.
#:
#: `native` makes each code list a type of its own, `CREATE TYPE … AS
#: ENUM`, by its physical name, on the engines that have one. A type is
#: what the column is rather than a claim about it, so it holds at every
#: level, as a `VARCHAR(20)` does. It is also a commitment: PostgreSQL can
#: add a value to an enum and never remove one, and DuckDB changes one only
#: by a new type and a rewritten column — though DuckDB cannot drop or add
#: a `CHECK` at all. A code list an ontology release changes is easiest to
#: follow under `check` at `asserted`.
ENUM_MODES = ("check", "native")

#: The mode assumed when none is named.
DEFAULT_ENUMS = "check"


def enum_types(
    model: Model, enums: str, place: analysis.Placement | None = None
) -> dict[str, str]:
    """Name the type each code list is stored as, by enum name, or none.

    Under `native`, every enum a column of a table the run creates holds
    codes of, sorted by name, with its physical name: `TransportMode` is
    `transport_mode`, unless it says its own. None under `check`. A list with
    a ``storage:`` goes by that, whatever the mode. Raises
    listing the modes for one Varda does not know, and naming both when a
    type would take a table's name or another type's: PostgreSQL gives every
    table a type of its own name, so the DDL would stop at the second.
    """
    if enums not in ENUM_MODES:
        known = ", ".join(ENUM_MODES)
        msg = f"unknown enum mode {enums!r}. Known modes: {known}"
        raise GenerationError(msg)
    created = (place or analysis.Placement()).tables(
        analysis.creation_order(model)
    )
    # Compared without case, as V801 compares tables: DuckDB does.
    tables = {t.physical.casefold() for t in created}
    out: dict[str, str] = {}
    owners: dict[str, str] = {}
    for table in created:
        for column in table.columns:
            enum = column.enum
            if enum is None or not enum.codes or enum.name in out:
                continue
            if not enum.is_type(enums):
                continue
            name, key = enum.physical, enum.physical.casefold()
            taken = (
                f"table {name}"
                if key in tables
                else f"the type of {owners[key]}"
                if key in owners
                else None
            )
            if taken is not None:
                msg = (
                    f"{enum.name}: its type would be named {name!r}, which "
                    f"is already {taken}; give the code list another "
                    "physical_name:"
                )
                raise GenerationError(msg)
            out[enum.name] = name
            owners[key] = enum.name
    return dict(sorted(out.items()))


def _stored_apart(
    model: Model, enums: str, place: analysis.Placement
) -> list[str]:
    """Name the code lists in use that are not stored as the mode says."""
    used = {
        c.enum
        for t in place.tables(analysis.creation_order(model))
        for c in t.columns
        if c.enum is not None and c.enum.codes
    }
    usual = STORED[enums]
    return sorted(e.name for e in used if (e.storage or usual) != usual)


def dialect(name: str) -> Dialect:
    """Look one dialect up by name, or raise listing the ones there are."""
    found = DIALECTS.get(name)
    if found is None:
        known = ", ".join(sorted(DIALECTS))
        msg = f"unknown dialect {name!r}. Known dialects: {known}"
        raise GenerationError(msg)
    return found


def sql_type(column: Column, sql: Dialect) -> str:
    """Map a column's range to a SQL type, or raise naming the column.

    Resolved through the range's own type chain, nearest first, so a schema
    declaring ``money: {typeof: decimal}`` gets `NUMERIC` rather than
    stopping the generator. That used to be the worst of the two answers a
    model can get: `varda check --strict` reported nothing and `varda
    generate` refused, and the first one is the one people trust.

    Nearest first is what keeps `uuid` a `UUID`. It is declared
    ``typeof: string``, so a chain walked the other way would find `VARCHAR`
    and hand back a 36-character column that sorts and compares as text.
    Every entry in :data:`TYPES` is now reachable this way, which makes the
    `uuid` row an instance of the rule rather than an exception to it.
    """
    mapped = next(
        (t for rng in column.type_chain if (t := sql.type_of(rng)) is not None),
        None,
    )
    if mapped is None:
        known = ", ".join(sorted(TYPES))
        tried = " -> ".join(column.type_chain)
        msg = (
            f"{column}: type {column.range!r} has no SQL mapping "
            f"(tried {tried}). Known types: {known}"
        )
        raise GenerationError(msg)
    sized = bool(analysis.type_params(column))
    if sql.sizes_strings and mapped == "VARCHAR" and not sized:
        msg = (
            f"{column}: a text column needs a size under --dialect "
            f"{sql.name}, as in text(80): a VARCHAR with no length is a "
            f"VARCHAR(1) there, which cuts every value to one character"
        )
        raise GenerationError(msg)
    return mapped + _facets(column)


def _facets(column: Column) -> str:
    """Render the type parameters a column declares, or nothing.

    Nothing is the honest output for a column that declares none, but it is
    not a safe one everywhere, and that is the whole reason the facets exist.
    A bare `VARCHAR` is unbounded in PostgreSQL and DuckDB and means
    `VARCHAR(1)` in SQL Server; a bare `NUMERIC` is exact and unconstrained
    in PostgreSQL and `DECIMAL(18, 3)` in DuckDB. What is emitted, and what
    is dropped rather than guessed at, is :func:`varda.analysis.type_params`.
    """
    params = analysis.type_params(column)
    return f"({', '.join(str(p) for p in params)})" if params else ""


def quoted(name: str) -> str:
    """Render one identifier so SQL reads it as a name and nothing else.

    Every identifier is quoted, never only the ones that look dangerous.
    A reserved-word list is a silent fallback in the same way an unmapped
    range defaulting to TEXT would be: a word missing from it emits DDL that
    fails to parse, and the list has to track every engine the output might
    run on. `select` as a column name passed `varda check` with no findings
    and generated a file no database would accept.

    Quoting also preserves a physical name's case. An unquoted identifier
    folds to lower case in PostgreSQL, so a model declaring
    `physical_name: DimOrder` got a table called `dimorder`; quoted, it
    gets the name it asked for. Derived names are already lower snake case,
    so nothing else moves.

    An embedded quote is doubled, following SQL:2016.
    """
    return '"' + name.replace('"', '""') + '"'


def qualified(schema: str, name: str) -> str:
    """Render a name in the run's schema, or bare where it names none.

    `--schema ""` names none: every table, sequence and type is then the
    connection's default schema's, which is how a database that sets its
    `search_path`, or one DDL deployed into several schemas, wants them.
    An empty quoted name is what it rendered before, and no engine takes
    one.
    """
    return f"{quoted(schema)}.{quoted(name)}" if schema else quoted(name)


def located(place: analysis.Placement, table: Table) -> str:
    """Render a table's name where it is: the run's schema, or elsewhere.

    A table the run creates is in its schema, as :func:`qualified` names
    it. An imported one the run does not create is where ``place`` says,
    which may be a database and a schema, each part quoted on its own:
    `"core"."main"."dim_date"`.
    """
    return ".".join(quoted(part) for part in place.path(table))


def literal(text: str) -> str:
    """Render one value so SQL reads it as a string and nothing else.

    The companion to :func:`quoted`, and it exists for the same reason one
    layer over. Quoting settles identifiers; nothing settled the string
    literals, and one dialect needs them: T-SQL cannot guard `CREATE SCHEMA`
    with an `IF` directly, so it tests `SCHEMA_ID('...')` and runs the DDL
    through `EXEC('...')`. Both are strings holding a schema name that
    arrives from `--schema` unexamined. A name with an apostrophe in it
    emitted DDL no database would parse, and did so only under the one
    dialect the test suite cannot execute.

    An embedded quote is doubled, following SQL:2016 — the same rule as
    identifiers, against the other quote character.
    """
    return "'" + text.replace("'", "''") + "'"


def _comment(text: str, label: str = "") -> list[str]:
    """Wrap a comment at the line limit.

    The output is read by people even though it is written by a machine, and
    a comment that runs to 300 columns is one nobody reads in a terminal.
    """
    body = f"{label}{text}" if label else text
    return [f"-- {line}" for line in textwrap.wrap(body, width=77)]


def _ordered(
    model: Model, place: analysis.Placement, *, references: bool
) -> tuple[Table, ...]:
    """Order tables so every foreign key's target is already created.

    The order is :func:`varda.analysis.creation_order`, which runs whether or
    not foreign keys are emitted, so that turning enforcement off does not
    reshuffle a file and produce a diff that means nothing.

    Only the refusal is conditional. With the foreign keys inline in CREATE
    TABLE, tables that reference each other in a cycle have no order that
    works, so this raises rather than emitting a file that cannot run. Under
    `--constraints asserted` or `none` the file declares no references, and
    a pair of dimensions pointing at each other — which V404 permits —
    generates.

    A cycle through a table the run does not create is no cycle here: no
    reference into that table is declared.
    """
    cycle = analysis.reference_cycle(model)
    if (
        references
        and cycle
        and all(place.creates(t) for t in model.tables if t.name in cycle)
    ):
        names = ", ".join(cycle)
        msg = (
            f"foreign keys form a cycle among: {names}. "
            f"No CREATE TABLE order satisfies them."
        )
        raise GenerationError(msg)
    return place.tables(analysis.creation_order(model))


def _column_line(
    column: Column,
    sql: Dialect,
    rule: Enforcement,
    default: str | None,
    typed: str | None = None,
) -> str:
    """Render one column, with whatever the level lets it carry.

    `NOT NULL` is not conditional. It is not a claim about which rows go
    together, it costs nothing measurable on a load, and a column that
    quietly starts accepting nulls changes what every query against it
    means. A surrogate key that loses its `PRIMARY KEY` under `none` picks
    `NOT NULL` up instead, because half of what a primary key says is that
    the column is populated and that half is free.

    ``default`` is the expression a surrogate key draws its value from, or
    ``None`` where the loader assigns it. ``typed`` is the enum type a code
    list is stored as, or ``None`` where the column's range decides.
    """
    parts = [f"    {quoted(column.physical)}", typed or sql_type(column, sql)]
    if default is not None:
        parts.append(f"DEFAULT {default}")
    if column.role == ColumnRole.SURROGATE_KEY:
        parts.append(f"PRIMARY KEY{rule.suffix}" if rule.keys else "NOT NULL")
    elif column.required:
        parts.append("NOT NULL")
    return " ".join(parts)


def _unique_line(columns: tuple[Column, ...], rule: Enforcement) -> str:
    """Render one uniqueness claim as a constraint."""
    names = ", ".join(quoted(c.physical) for c in columns)
    return f"UNIQUE ({names}){rule.suffix}"


def _reference_line(
    fk: Column, place: analysis.Placement, rule: Enforcement
) -> str | None:
    """Render one foreign key, or nothing where there is no target to name.

    REFERENCES goes on its own line, always rather than only when the
    one-liner overflows: a format that changes shape with the length of a
    name produces diffs that look meaningful and are not.
    """
    found = analysis.reference(fk)
    if found is None:
        return None  # P001, V404 or V409 reports why
    if not found.enforceable or not place.creates(found.table):
        return None  # a durable key, or elsewhere; _unenforceable says so
    return (
        f"FOREIGN KEY ({quoted(fk.physical)})\n"
        f"        REFERENCES {located(place, found.table)} "
        f"({quoted(found.key.physical)})"
        f"{rule.suffix}"
    )


def codes_list(column: Column, indent: str) -> str:
    """Render an enum column's codes as an `IN` list, one code a line.

    One a line at any length, for the reason REFERENCES gets a line of its
    own: a code list grows, and a new code should be a one-line diff rather
    than a rewrapped paragraph.
    """
    codes = column.enum.codes if column.enum is not None else ()
    return ",\n".join(f"{indent}{literal(c)}" for c in codes)


def _check_line(column: Column) -> str:
    """Render one enum column's code list as a constraint."""
    return (
        f"CHECK ({quoted(column.physical)} IN (\n"
        f"{codes_list(column, '        ')}))"
    )


def bounded(table: Table) -> list[Column]:
    """List the table's number columns with a bound to check."""
    return [c for c in table.columns if analysis.bounds(c) != (None, None)]


def within(column: Column, name: str) -> str:
    """Render a column's bounds as a condition on ``name``.

    `BETWEEN` for both, which SQLAlchemy's `between` renders too, so the
    DDL and the module state one condition rather than two that agree.
    """
    low, high = analysis.bounds(column)
    if low is not None and high is not None:
        return (
            f"{name} BETWEEN {analysis.spelled(low)} "
            f"AND {analysis.spelled(high)}"
        )
    if low is not None:
        return f"{name} >= {analysis.spelled(low)}"
    if high is not None:
        return f"{name} <= {analysis.spelled(high)}"
    return ""


def _bound_line(column: Column) -> str:
    """Render one number column's bounds as a constraint."""
    return f"CHECK ({within(column, quoted(column.physical))})"


def _coded(table: Table, natives: Mapping[str, str]) -> list[Column]:
    """List the table's columns ranged on an enum with codes to check.

    Not one stored as an enum type, in ``natives``: the type holds only its
    codes at every level, and a `CHECK` would say it twice.
    """
    return [
        c
        for c in table.columns
        if c.enum is not None and c.enum.codes and c.enum.name not in natives
    ]


def _claims(
    table: Table,
    place: analysis.Placement,
    rule: Enforcement,
    sql: Dialect,
    natives: Mapping[str, str],
) -> list[str]:
    """Render every claim beyond the primary key, in model order.

    What the table says is unique first, then what it says it references,
    then which codes a column may hold. The uniqueness is
    :func:`varda.analysis.unique_claims`, which the assertions render as
    queries — one claim, computed once.
    """
    out: list[str] = []
    if rule.unique:
        out += [_unique_line(c, rule) for c in analysis.unique_claims(table)]
    if rule.references:
        out += [
            line
            for fk in table.foreign_keys
            if (line := _reference_line(fk, place, rule)) is not None
        ]
    if rule.checks and sql.checks:
        out += [_check_line(c) for c in _coded(table, natives)]
        out += [_bound_line(c) for c in bounded(table)]
    return out


def _dropped(
    table: Table,
    place: analysis.Placement,
    rule: Enforcement,
    sql: Dialect,
    natives: Mapping[str, str],
) -> list[str]:
    """Say, in the file, which claims the level left to the loader.

    Only where the level dropped them and the dialect had no way to mark
    them. A claim that vanishes from the DDL without a word is a claim
    nobody knows is being made, and the DDL is what a DBA reads. Under
    `none` this is silent by design: that level asks for bare tables.
    """
    if not rule.documented:
        return []
    plain = Enforcement(keys=True, unique=True, references=True)
    claims = _claims(table, place, plain, sql, natives)
    if not claims:
        return []
    # Each claim in the shape it would have had, one comment line per line
    # of it, so a reference still breaks before REFERENCES and the block
    # stays inside the width a terminal shows.
    return [
        "-- Not enforced here. The loader is trusted to hold:",
        *[f"--   {line}" for claim in claims for line in claim.splitlines()],
    ]


def _unenforceable(
    table: Table, place: analysis.Placement, rule: Enforcement
) -> list[str]:
    """Say, in the file, which references no constraint can state.

    A reference landing on a durable key names an entity rather than a row,
    and a type-2 dimension holds several rows for it, so there is nothing
    unique for a `FOREIGN KEY` to point at at any level. Nor can one name a
    table this file does not create: it may be in another database, which
    no engine reaches with a constraint, and even in one it is another
    deployment's to drop and recreate. Silent under `none` with the rest;
    otherwise said, because a reference the model states and the DDL omits
    without a word looks like one somebody forgot.
    """
    if not rule.keys:
        return []
    out: list[str] = []
    for fk in table.foreign_keys:
        found = analysis.reference(fk)
        if found is None:
            continue
        if not place.creates(found.table):
            out += _comment(
                f"{fk.physical} references {place.dotted(found.table)}."
                f"{found.key.physical}, which this file does not create, so "
                "no FOREIGN KEY names it, and the assertions check it "
                "instead."
            )
            continue
        if found.enforceable:
            continue
        out += _comment(
            f"{fk.physical} references {found.table.physical}."
            f"{found.key.physical}, a durable key: it names an entity "
            "rather than one row, so no FOREIGN KEY can name it, and the "
            "assertions check it instead."
        )
    return out


def _unchecked(
    table: Table, sql: Dialect, rule: Enforcement, natives: Mapping[str, str]
) -> list[str]:
    """Say, in the file, which code lists no `CHECK` here states.

    Silent under `none` with the rest. Otherwise said, because a column
    of codes that the DDL types as plain text, without a word,
    reads as one that takes any text.
    """
    if not rule.keys or (rule.checks and sql.checks):
        return []
    if not sql.checks:
        why = f"{sql.name} has no CHECK constraint"
    elif rule.checks_chosen:
        why = "checks are asserted, left to the loader"
    else:
        why = "this level leaves it to the loader"
    out: list[str] = []
    for column in _coded(table, natives):
        out += _comment(
            f"{column.physical} holds a code of {column.range}; {why}, so "
            "the assertions check it."
        )
    for column in bounded(table):
        out += _comment(
            f"{column.physical} lies {analysis.within(column)}; {why}, so "
            "the assertions check it."
        )
    return out


@dataclass(frozen=True)
class _Storage:
    """How the run asked for keys and code lists to be stored."""

    #: Each surrogate key's sequence, from :func:`sequences`.
    drawn: Mapping[Column, str]
    #: Each enum's type, from :func:`enum_types`, where the dialect has one.
    natives: Mapping[str, str]
    #: Who assigns a surrogate key's value, one of :data:`KEY_MODES`.
    keys: str = DEFAULT_KEYS


def _table(
    table: Table,
    place: analysis.Placement,
    sql: Dialect,
    rule: Enforcement,
    storage: _Storage,
) -> str:
    """Render one CREATE TABLE, with its grain as a comment.

    Preceded by the sequences its surrogate keys draw from, if any, which
    must exist before a default can name them.
    """
    schema = place.schema
    lines: list[str] = []
    defaults: dict[Column, str] = {}
    for column in table.columns:
        if column not in storage.drawn:
            continue
        name = qualified(schema, storage.drawn[column])
        # START WITH said, because SQL Server's sequence otherwise starts at
        # the smallest value its type holds: -2147483648, then upwards.
        lines.append(f"CREATE SEQUENCE {name} START WITH 1;")
        defaults[column] = sql.next_value.format(
            name=name, literal=literal(name)
        )
    if table.description:
        lines += _comment(table.description)
    if table.grain_statement:
        lines += _comment(table.grain_statement, "Grain: ")
    if table.scd:
        lines += _comment(table.scd, "Slowly-changing: ")
    lines.append(f"CREATE TABLE {qualified(schema, table.physical)} (")

    body = [
        _column_line(
            c, sql, rule, defaults.get(c), _typed(c, schema, storage.natives)
        )
        for c in table.columns
    ]
    body += [
        f"    {claim}"
        for claim in _claims(table, place, rule, sql, storage.natives)
    ]

    lines.append(",\n".join(body))
    lines.append(");")
    lines += _dropped(table, place, rule, sql, storage.natives)
    lines += _unenforceable(table, place, rule)
    lines += _unchecked(table, sql, rule, storage.natives)
    lines += _undrawn(table, storage)
    return "\n".join(lines)


def _undrawn(table: Table, storage: _Storage) -> list[str]:
    """Say, in the file, which surrogate keys draw from no sequence.

    Under `--surrogate-keys sequence` only, where a key with no default
    reads as one somebody forgot.
    """
    if storage.keys != "sequence":
        return []
    out: list[str] = []
    for column in table.surrogate_keys:
        if column in storage.drawn:
            continue
        out += _comment(
            f"{column.physical} is a {column.range}, and a sequence yields "
            "whole numbers, so the loader assigns it."
        )
    return out


def _typed(
    column: Column, schema: str, natives: Mapping[str, str]
) -> str | None:
    """Name the enum type a column's code list is stored as, or nothing."""
    if column.enum is None or column.enum.name not in natives:
        return None
    return qualified(schema, natives[column.enum.name])


def _enum_type(name: str, schema: str, codes: tuple[str, ...]) -> str:
    """Render one code list as a type, one code a line as in a `CHECK`."""
    listed = ",\n".join(f"    {literal(c)}" for c in codes)
    return f"CREATE TYPE {qualified(schema, name)} AS ENUM (\n{listed}\n);"


def generate(  # noqa: PLR0913 — one keyword per option, all optional
    model: Model,
    schema: str = "mart",
    dialect_name: str = DEFAULT_DIALECT,
    level: str = DEFAULT_LEVEL,
    *,
    keys: str = DEFAULT_KEYS,
    enums: str = DEFAULT_ENUMS,
    imported: str | None = None,
    checks: str | None = None,
) -> str:
    """Render the whole model as one runnable DDL script.

    ``imported`` names where the model's imported tables already are, and
    then they are not created here; see :class:`varda.analysis.Placement`.
    ``checks`` declares or leaves out each `CHECK` apart from ``level``.
    """
    place = analysis.Placement(schema, imported)
    sql = dialect(dialect_name)
    rule = enforcement(level, sql, checks)
    drawn = sequences(model, keys, place)
    types = enum_types(model, enums, place)
    natives = types if sql.native_enums else {}
    apart = _stored_apart(model, enums, place) if sql.native_enums else []
    name = quoted(schema)
    header = [
        "-- Generated by varda. Do not edit.",
        f"-- Source: {model.source.name}",
        f"-- Dialect: {sql.name}",
        # Named on every level, including the default. A header that says
        # which mode produced the file only when the mode is unusual is one
        # a reader cannot trust when it is silent.
        f"-- Constraints: {level}",
        # Only where it differs from the level, so a run that does not use
        # it generates what it always did. Named then, because the level no
        # longer says on its own whether a `CHECK` is declared.
        *([f"-- Checks: {checks}"] if rule.checks_chosen else []),
        f"-- Surrogate keys: {keys}",
        f"-- Enums: {enums}",
        # As with the checks: only where a list goes its own way.
        *([f"-- Stored in another way: {', '.join(apart)}"] if apart else []),
        *(
            [f"-- Imported tables: {imported or 'default schema'}, not created"]
            if imported is not None
            else []
        ),
        *(
            [f"-- {sql.name} has no enum type: code lists are as under check."]
            if types and not natives
            else []
        ),
        # DuckDB names a database after its file, and stops at a name that is
        # both. The file isn't known here, and the error leads to this one.
        *(
            [
                f"-- Not for a database that is called {schema} too, as the",
                "-- file's name makes it: DuckDB can't tell them apart.",
            ]
            if sql.name == "duckdb" and schema
            else []
        ),
        "",
        # Without a schema there is nothing to create, and the file says so:
        # a DDL file whose tables land wherever the connection points reads
        # like one somebody forgot to qualify.
        sql.create_schema.format(
            quoted=name,
            literal=literal(schema),
            exec_body=literal(f"CREATE SCHEMA {name}"),
        )
        if schema
        else "-- No schema: each name is the connection's default schema's.",
        "",
        "",
    ]
    tables = _ordered(model, place, references=rule.references)
    codes = {
        c.enum.name: c.enum.codes
        for t in model.tables
        for c in t.columns
        if c.enum is not None
    }
    blocks = [_enum_type(n, schema, codes[e]) for e, n in natives.items()]
    storage = _Storage(drawn, natives, keys)
    blocks += [_table(t, place, sql, rule, storage) for t in tables]
    return "\n".join(header) + "\n\n".join(blocks) + "\n"


def run(ctx: Context) -> dict[str, str]:
    """Run this generator and return its artifacts."""
    opts = ctx.options
    return {
        "sql/mart.sql": generate(
            ctx.model,
            opts.schema,
            opts.dialect,
            opts.constraints,
            keys=opts.surrogate_keys,
            enums=opts.enums,
            imported=opts.imported,
            checks=opts.checks,
        )
    }
