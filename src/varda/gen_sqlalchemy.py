"""SQLAlchemy Core table definitions.

A ``MetaData`` and one ``sa.Table`` per table. Core, not the ORM: a star
schema has no object graph to map, its rows are loaded in bulk and read in
aggregate, and the identity map, unit of work and lazy loading are costs with
nothing on the other side. Core is also the layer that matches what Varda
already knows — a name, columns, types and constraints — so this and
:mod:`varda.gen_sql` are two renderings of one model rather than two models.

Worth more than a second rendering, for two reasons that only exist here.

``sa.Column`` and ``sa.Table`` both take an ``info`` mapping that SQLAlchemy
stores and never interprets, so what the model says reaches runtime. A consumer
holding the emitted module reads `SEMI_ADDITIVE over date_key` off a column
and refuses the sum while the query is still being built, with no Varda
installed. Until now a measure's additivity reached no machine-readable
output at all: `rules.py` calls an unclassified measure
the most expensive error a dimensional model produces, checks it, and then
the DDL gives the semi-additive balance and the additive quantity the same
`NUMERIC` and records the difference nowhere. What ``info`` holds is a
contract, written down in `docs/sqlalchemy-info.md` and held to
:data:`TABLE_INFO` and :data:`COLUMN_INFO` by a test.

``comment`` becomes a real ``COMMENT ON TABLE`` / ``COMMENT ON COLUMN`` when
the metadata is created, which is where `information_schema` and every BI
tool look. The DDL writes descriptions as `--` comments and the parser
discards them. The text is that of ``comments.sql``, from
:func:`varda.gen_comments.comments`: two texts for one comment would have a
migration undo what the other file set.

And each code list is a Python enum a loader writes with, `TransportMode.SEA`
for `"SEA"`, whether the database stores it as text or as a type.

The emitted module imports nothing of Varda's and is what `ruff format` would
produce at 79 columns — generated output is read by people, and a module that
reformats on its reader's first commit produces a diff nobody asked for.
"""

from __future__ import annotations

import datetime as dt
import keyword
import math
import re
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import analysis, gen_comments
from .gen_sql import (
    DEFAULT_ENUMS,
    DEFAULT_KEYS,
    DEFAULT_LEVEL,
    Dialect,
    GenerationError,
    bounded,
    enforcement,
    enum_types,
    sequences,
)
from .snapshot import ColumnRole, HierarchyKind

if TYPE_CHECKING:
    from collections.abc import Mapping
    from decimal import Decimal

    from .ext import Context
    from .gen_sql import Enforcement
    from .snapshot import Column, Enumeration, Hierarchy, Level, Model, Table
    from .vocabulary import Target, Vocabulary

#: Kind of value to the SQLAlchemy type that renders it. The keys are
#: :data:`varda.gen_sql.TYPES`'s keys and a test says so, because two lists of
#: the ranges Varda knows are two answers to one question.
#:
#: Generic types only, and no dialect ever appears in the emitted module.
#: That is the point of the artifact: one definition every engine reads,
#: where `gen_sql` deliberately writes one dialect at a time.
#:
#: It is also the same delegation this generator already makes about
#: identifiers. SQLAlchemy quotes what each engine needs quoted and leaves
#: the rest bare, and Varda does not second-guess it, because that list is
#: maintained per dialect by people who do it for a living — the argument
#: `sqlglot` is already trusted on. What a type means on each engine is the
#: same kind of knowledge, kept by the same people. Pinning
#: `mssql.DATETIME2()` into every module to correct one of them would be
#: taking half that judgment back while leaving the rest.
#:
#: Where Varda does have an opinion an engine needs and SQLAlchemy's generic
#: type does not carry — `DATETIME2` rather than `DATETIME` on SQL Server —
#: it is in `sql/mart.sql` under `--dialect sqlserver`, which is the artifact
#: for creating tables on a named engine. The module header says so.
#:
#: `float` maps to `sa.Double` rather than `sa.Float` because `TYPES` maps it
#: to `DOUBLE PRECISION`. That is not a dialect opinion — it is which generic
#: type renders the decision `TYPES` already made.
#:
#: `timestamptz` has its argument here, being what makes it that type, and so
#: has `json`: without it a `None` is stored as the JSON text `null`, which a
#: `NOT NULL` column takes. No type with an argument takes a size as well.
#:
#: `variant` is the one that SQLAlchemy has no generic type for, so the module
#: brings its own, :data:`VARIANT`, and that one names two engines.
TYPES = {
    "string": "sa.String",
    "integer": "sa.Integer",
    "bigint": "sa.BigInteger",
    "float": "sa.Double",
    "double": "sa.Double",
    "decimal": "sa.Numeric",
    "boolean": "sa.Boolean",
    "date": "sa.Date",
    "datetime": "sa.DateTime",
    "timestamptz": "sa.DateTime(timezone=True)",
    "time": "sa.Time",
    "uuid": "sa.Uuid",
    "json": "sa.JSON(none_as_null=True)",
    "variant": "Variant()",
    "uri": "sa.String",
    "uriorcurie": "sa.String",
    "ncname": "sa.String",
}

#: The type of a `variant` column, in a module that has one. DuckDB stores a
#: JSON text put in a `VARIANT` as a text, so a value goes in as `JSON` first.
#: It comes back as `JSON` too, as DuckDB gives a `dict` for a variant that SQL
#: has filled, and `sa.JSON` reads text only.
VARIANT = '''\
class Variant(sa.types.TypeDecorator):
    """What JSON holds, stored in parts: VARIANT in DuckDB."""

    impl = sa.JSON(none_as_null=True)
    cache_ok = True

    def bind_expression(self, bindparam):
        """Have the database read the JSON, and not store its text."""
        value = sa.type_coerce(bindparam, self.impl_instance)
        return sa.cast(sa.cast(value, self.impl_instance), self)

    def column_expression(self, column):
        """Get it back as JSON."""
        return sa.cast(column, self.impl_instance)


@compiles(Variant, "duckdb")
@compiles(Variant, "snowflake")
def _variant(*_, **__):
    return "VARIANT"


@compiles(Variant, "postgresql")
def _jsonb(*_, **__):
    return "JSONB"'''

#: The names that type brings with it.
VARIANT_NAMES = frozenset({"Variant", "compiles", "_variant", "_jsonb"})

#: The width the emitted module is wrapped to, matching the house rule the
#: rest of the generated output follows.
LINE_LIMIT = 80

#: Names the module binds before any table, which a table's variable must
#: not rebind. A table physically named `metadata` would otherwise replace
#: the `MetaData` every later table is attached to.
BOUND = frozenset({"sa", "metadata"})

#: What a table's ``info`` holds, in this order. The contract a consumer
#: reads, written down in `docs/sqlalchemy-info.md` and held to this list by
#: a test, so a key added here and not there fails rather than drifts.
TABLE_INFO = (
    "role",
    "grain",
    "unique_keys",
    "codes_unenforced",
    "grain_statement",
    "scd",
    "fact_type",
    "hierarchies",
    "means",
    "extensions",
)

#: What a column's ``info`` holds, in this order; the same contract.
COLUMN_INFO = (
    "role",
    "references",
    "referenced_table",
    "referenced_column",
    "referenced_in",
    "lands_on",
    "previous_of",
    "determines",
    "as_of",
    "as_of_date",
    "natural_key",
    "additivity",
    "semi_additive_over",
    "semi_additive_aggregate",
    "unit",
    "unit_from",
    "means_from",
    "minimum_value",
    "maximum_value",
    "codes",
    "codes_mean",
    "means",
    "extensions",
)


def _as_of_date(column: Column) -> str | None:
    """Name the date a version goes by, with its table if it is another."""
    date = analysis.as_of_date(column)
    if date is None:
        return None
    if date.table is column.table:
        return date.physical
    return f"{date.table.physical}.{date.physical}"


def _column_info(column: Column, run: _Run) -> list[tuple[str, object]]:
    """Read the values :data:`COLUMN_INFO` names.

    Every column a value names is named physically, as the ``sa.Column``
    a consumer holds is. The one model name is ``references``, kept as the
    model wrote it, with the physical table and the key column it joins to
    beside it: without a ``ForeignKey``, which the weaker levels drop, those
    two are the only way to the join. ``referenced_in`` says where that
    table is when the module does not hold it, an imported table the run
    names as elsewhere; then there is no ``ForeignKey`` at any level.

    ``codes`` names the module's enum class holding the column's codes, by
    the variable it is bound to, which is the code list's name
    wherever Python takes that: the way to it under `--enums check`, where
    the column is typed as text. ``codes_mean`` is what those codes are kinds
    of. A column often means something only through its list, and would look
    as if it meant nothing without it.
    """
    found = analysis.reference(column)
    model, enum = run.model, column.enum
    values: dict[str, object] = {
        "role": column.role,
        "references": _name(column.references),
        "referenced_table": found.table.physical if found else None,
        "referenced_column": found.key.physical if found else None,
        "referenced_in": run.place.elsewhere(found.table) if found else None,
        "lands_on": column.lands_on,
        "previous_of": analysis.physical(column.previous_of),
        "determines": [
            analysis.physical(ref) for ref in column.determines if ref.name
        ],
        "as_of": analysis.physical(column.as_of),
        "as_of_date": _as_of_date(column),
        # A link's role is FOREIGN_KEY, also where a member is known by it.
        "natural_key": True if column.identifies else None,
        "additivity": column.additivity,
        # Always a list, one name or several, so a consumer reads one type.
        "semi_additive_over": [
            analysis.physical(ref)
            for ref in column.semi_additive_keys
            if ref.name
        ],
        "semi_additive_aggregate": column.semi_additive_aggregate,
        "unit": column.unit,
        "unit_from": analysis.physical(column.unit_from),
        "means_from": [
            analysis.physical(ref) for ref in column.means_from if ref.name
        ],
        "minimum_value": _plain(analysis.bounds(column)[0]),
        "maximum_value": _plain(analysis.bounds(column)[1]),
        "codes": run.classes.get(enum.name) if enum else None,
        "codes_mean": _iri(model, enum.uri) if enum and enum.uri else None,
        "means": _means(model, column),
        "extensions": _extensions(column, "column", run.vocabulary),
    }
    return [(key, values[key]) for key in COLUMN_INFO]


def _iri(model: Model, written: str) -> str:
    """Write an IRI in full, as the module has no prefixes to read it with."""
    return model.expand(written) or written


def _means(model: Model, element: Table | Column) -> dict[str, object]:
    """Say what a table or column means, by how closely, as whole IRIs.

    The term it is, and a list for each grade, by the words of ``means:``. No
    name or definition: they are in the comment, and change with the
    vocabulary's releases, where an IRI stays.
    """
    out: dict[str, object] = {}
    if element.uri:
        out["is"] = _iri(model, element.uri)
    for grade, written in element.mappings.items():
        terms = out.setdefault(grade, [])
        assert isinstance(terms, list)  # noqa: S101
        terms.append(_iri(model, written))
    return out


def _name(ref: object) -> str | None:
    """Render a reference as the name written, or nothing."""
    return None if ref is None else str(ref)


def _extensions(
    element: Table | Column, target: Target, vocabulary: Vocabulary
) -> dict[str, dict[str, object]]:
    """Gather every active extension's annotations, as module literals.

    Under ``extensions`` and then the prefix, rather than the prefix at the
    top level: Varda's own keys are there, and `unit` or `role` is as good
    a prefix as any, so a top-level prefix would be one extension away
    from overwriting a key every consumer reads. A prefix is one party's
    (I1), and this keeps it one party's here too. Which annotations is
    :func:`varda.analysis.extension_annotations`, the docs page's answer.
    """
    found = analysis.extension_annotations(element, target, vocabulary)
    return {
        prefix: {
            name: _data(value, f"{element}: {prefix}:{name}")
            for name, value in values.items()
        }
        for prefix, values in found.items()
    }


def _data(value: Any, where: str) -> object:
    """Make an annotation's value something the module can write as a literal.

    YAML reads an unquoted `2024-01-01` as a date, and its `repr` is a call
    to a module the emitted file does not import, so it failed on import;
    a date, a time or a timestamp is written as ISO 8601 text instead. A
    number that is not finite has no literal at all, and anything else
    YAML can produce is plain already.
    """
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        msg = f"{where}: {value!r} has no literal the module can hold"
        raise GenerationError(msg)
    if isinstance(value, dict):
        return {str(k): _data(v, where) for k, v in value.items()}
    if isinstance(value, list):
        return [_data(v, where) for v in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    msg = (
        f"{where}: a {type(value).__name__} has no literal the module can hold"
    )
    raise GenerationError(msg)


def sa_type(column: Column) -> str:
    """Render a column's type as the SQLAlchemy expression that builds it.

    Resolved through the range's own type chain, nearest first, exactly as
    :func:`varda.gen_sql.sql_type` resolves it — a declared
    ``money: {typeof: decimal}`` reaches `sa.Numeric` the same way it reaches
    `NUMERIC`.

    No dialect is consulted and none can be. What each engine makes of a
    generic type is SQLAlchemy's to know, and the module is worth having
    because it is the one artifact here that does not pick an engine.
    """
    base = next((TYPES[r] for r in column.type_chain if r in TYPES), None)
    if base is None:
        known = ", ".join(sorted(TYPES))
        tried = " -> ".join(column.type_chain)
        msg = (
            f"{column}: range {column.range!r} has no SQLAlchemy type "
            f"(tried {tried}). Known ranges: {known}"
        )
        raise GenerationError(msg)
    return base if base.endswith(")") else f"{base}({_args(column)})"


def _args(column: Column) -> str:
    """Render the type's parameters, on the same rules the DDL uses."""
    return ", ".join(str(p) for p in analysis.type_params(column))


def _quote(value: str) -> str:
    """Render a string as the literal `ruff format` would leave alone.

    Double quotes, unless the string holds more of them than of single
    ones: that is the exception `ruff format` makes, and the one place
    :func:`repr`'s choice and its own agree. Anything that is not printable
    is escaped, because a newline written as itself ends the literal — a
    `grain_statement` folded with `>` keeps the one at its end.
    """
    quote = "'" if value.count('"') > value.count("'") else '"'
    out = []
    for char in value:
        if char in ("\\", quote):
            out.append(f"\\{char}")
        elif char.isprintable():
            out.append(char)
        else:
            out.append(char.encode("unicode_escape").decode("ascii"))
    return f"{quote}{''.join(out)}{quote}"


def _text(value: str, indent: int) -> str:
    """Render a comment as ``comment=``, split where it will not fit.

    Kept as written, every character: the comment is what `create_all`
    sets on the table or column, the text `information_schema` and every
    BI tool show. Wrapping it as prose lost a newline, a doubled space, and
    joined `operator-facing` back as `operator- facing` wherever a line
    broke at the hyphen. So it is split as an ``info`` string is, by
    :func:`_string`, after `comment=`.
    """
    return _string(value, indent + len("comment="), indent)


def _mapping(pairs: list[tuple[str, object]], indent: int) -> str:
    """Render an ``info`` mapping, or nothing when there is nothing to say.

    Always exploded, one key per line, because a trailing comma is what makes
    `ruff format` leave a collection alone — the alternative is matching its
    rules for when a line fits, which is a second formatter to maintain.
    """
    kept = [(k, v) for k, v in pairs if v not in (None, (), [], {}, "")]
    if not kept:
        return ""
    pad = " " * indent
    body = []
    for key, value in kept:
        head = f"{pad}    {_quote(key)}: "
        body.append(f"{head}{_value(value, len(head), indent + 4)},")
    return f"{pad}info={{\n" + "\n".join(body) + f"\n{pad}}},"


def _value(value: object, column: int, indent: int) -> str:
    """Render one ``info`` value, wrapping a collection that will not fit.

    ``column`` is where the value starts on its line and decides whether it
    fits; ``indent`` is the block it belongs to and decides where its parts
    go when it does not. The two differ for every nested value, and using the
    first for both is what indents a drill path off the right of the page.

    A collection is written flat while the line fits and exploded one element
    per line when it does not, which is what `ruff format` does with the same
    input. The two hierarchies of a date dimension are what force it.
    """
    if isinstance(value, str):
        return _string(value, column, indent)
    if not isinstance(value, (list, dict)):
        return repr(value)
    flat_parts, open_, close = _parts(value, column + 1, indent)
    flat = open_ + ", ".join(flat_parts) + close
    if "\n" not in flat and column + len(flat) + 1 <= LINE_LIMIT:
        return flat
    parts, _, _ = _parts(value, indent + 4, indent + 4)
    pad = " " * indent
    inner = "\n".join(f"{pad}    {part}," for part in parts)
    return f"{open_}\n{inner}\n{pad}{close}"


def _string(value: str, column: int, indent: int) -> str:
    """Render one string ``info`` holds, split where it will not fit.

    Split into implicit concatenation inside parentheses, keeping every
    character: a consumer comparing a value with the model's must read the
    same one, and so must a database holding a comment. Split after
    whitespace where there is any, and inside a word only where a single
    word is wider than the page.
    """
    quoted = _quote(value)
    if column + len(quoted) + 1 <= LINE_LIMIT:
        return quoted
    pad = " " * (indent + 4)
    parts = _split(value, max(LINE_LIMIT - len(pad), 20))
    body = "\n".join(f"{pad}{_quote(part)}" for part in parts)
    return f"(\n{body}\n{' ' * indent})"


def _split(value: str, room: int) -> list[str]:
    """Cut a string into parts whose literals are each ``room`` wide or less.

    The parts join back to ``value`` exactly. Each word keeps the
    whitespace after it, so a part ends in a space as a wrapped comment's
    does.
    """
    parts: list[str] = []
    for word in re.findall(r"\s+|\S+\s*", value):
        rest = word
        while rest:
            if parts and len(_quote(parts[-1] + rest)) <= room:
                parts[-1] += rest
                break
            cut = len(rest)
            while cut > 1 and len(_quote(rest[:cut])) > room:
                cut -= 1
            parts.append(rest[:cut])
            rest = rest[cut:]
    return parts


def _parts(
    value: object, column: int, indent: int
) -> tuple[list[str], str, str]:
    """Split a collection into its rendered elements and its brackets."""
    if isinstance(value, dict):
        return (
            [
                f"{_quote(str(k))}: "
                f"{_value(v, column + len(str(k)) + 4, indent)}"
                for k, v in value.items()
            ],
            "{",
            "}",
        )
    items = list(value) if isinstance(value, list) else []
    return [_value(v, column, indent) for v in items], "[", "]"


def _plain(value: Decimal | None) -> int | float | None:
    """Make a bound a number ``info`` can hold: an int where it is whole."""
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


def _number(value: Decimal) -> str:
    """Write a bound as Python: a literal, or SQL text where a float rounds.

    A whole number is an int. Anything else is the digits the model wrote,
    as ``sa.literal_column``, so `0.1` reaches the database as 0.1 and a
    bound with more digits than a float keeps reaches it whole, as the
    DDL's does.
    """
    if value == value.to_integral_value():
        return str(int(value))
    return f"sa.literal_column({_quote(analysis.spelled(value))})"


def _bound_check(column: Column) -> str:
    """Render a number column's bounds as a `CheckConstraint`.

    `between` for both, rendered `BETWEEN` as the DDL writes it. Exploded,
    and the arguments too where the line would not fit, as `ruff format`
    leaves a call with a trailing comma.
    """
    low, high = analysis.bounds(column)
    head = f"sa.column({_quote(column.physical)})"
    if low is not None and high is not None:
        call, args = f"{head}.between", [_number(low), _number(high)]
    elif low is not None:
        call, args = f"{head} >=", [_number(low)]
    else:
        assert high is not None  # noqa: S101 — bounded() keeps only these
        call, args = f"{head} <=", [_number(high)]
    if call.endswith("between"):
        flat = f"{call}({', '.join(args)})"
        if 8 + len(flat) + 1 <= LINE_LIMIT:
            inner = f"        {flat},"
        else:
            listed = "".join(f"            {a},\n" for a in args)
            inner = f"        {call}(\n{listed}        ),"
    else:
        inner = f"        {call} {args[0]},"
    return f"    sa.CheckConstraint(\n{inner}\n    ),"


def _hierarchies(table: Table) -> list[dict[str, object]]:
    """Render the drill paths as plain data a consumer can walk."""
    return [_hierarchy(h) for h in table.hierarchies if h.name]


def _hierarchy(hierarchy: Hierarchy) -> dict[str, object]:
    """Render one drill path as the fields its kind uses, by name.

    Each kind its own fields and no other's, as the format declares them,
    so a consumer dispatches on `kind` and reads what it finds. Every table
    and column is named physically; a level reached through a foreign key
    keeps its two-part shape, `country_key.country_name`, in physical
    names.
    """
    out: dict[str, object] = {
        "name": hierarchy.name,
        "kind": hierarchy.kind,
    }
    match hierarchy.kind:
        case HierarchyKind.PARENT_CHILD:
            out["parent"] = analysis.physical(hierarchy.parent)
        case HierarchyKind.BRIDGED:
            out["bridge"] = analysis.physical(hierarchy.bridge)
            out["ancestor"] = analysis.physical(hierarchy.ancestor)
            out["descendant"] = analysis.physical(hierarchy.descendant)
            out["depth"] = analysis.physical(hierarchy.depth)
        case _:
            out["levels"] = [_level(level) for level in hierarchy.levels]
            out["strict"] = hierarchy.strict
            out["complete"] = hierarchy.complete
    return out


def _level(level: Level) -> str:
    """Name one level physically: its column, or `fk_column.column`.

    As written where it names nothing, which only ``--force`` lets through.
    """
    if level.column is None:
        return level.spec
    if level.via is None:
        return level.column.physical
    return f"{level.via.physical}.{level.column.physical}"


#: The function a code list's `CHECK` asks whether to be emitted, under
#: `--enums native`: only where SQLAlchemy stores the enum as text.
WITHOUT_NATIVE_ENUMS = "without_native_enums"


@dataclass(frozen=True)
class _Run:
    """What every table is rendered against, decided once for the module."""

    model: Model
    rule: Enforcement
    vocabulary: Vocabulary
    #: Each surrogate key's sequence, as its name and its variable.
    drawn: Mapping[Column, tuple[str, str]]
    #: Each enum's class variable, by enum name.
    classes: Mapping[str, str]
    #: Each enum's `sa.Enum` variable, by enum name, under `--enums native`.
    typed: Mapping[str, str]
    #: Which tables the module holds, and where the others are.
    place: analysis.Placement
    #: Each comment, by physical table and column, ``None`` for the table.
    comments: Mapping[tuple[str, str | None], str]


def _column(column: Column, run: _Run) -> str:
    """Render one ``sa.Column``, one argument per line.

    Typed by its enum's `sa.Enum` where the run stores code lists as types,
    and drawing from its sequence where the run asks the database for keys.
    """
    sequence = run.drawn[column][1] if column in run.drawn else None
    typed = run.typed.get(column.enum.name) if column.enum is not None else None
    rule = run.rule
    lines = [
        "    sa.Column(",
        f"        {_quote(column.physical)},",
        f"        {typed or sa_type(column)},",
    ]
    if sequence is not None:
        # The sequence twice, and both are needed. Here it is the column's
        # default in SQLAlchemy, which draws the next value itself for an
        # insert that gives none — the only default an existing table has,
        # since `create_all` creates what is missing and alters nothing. As
        # `server_default` below it is the database's, for a table created
        # from this module and a loader that never goes through SQLAlchemy.
        lines.append(f"        {sequence},")
    found = analysis.reference(column)
    if (
        rule.references
        and found is not None
        and found.enforceable
        and run.place.creates(found.table)
    ):
        ref = _quote(f"{found.table.physical}.{found.key.physical}")
        lines.append(f"        sa.ForeignKey({ref}),")
    if column.role == ColumnRole.SURROGATE_KEY and rule.keys:
        # autoincrement=False or SQLAlchemy emits SERIAL / IDENTITY: it reads
        # an integer primary key as one the database generates. A warehouse
        # surrogate key is assigned by the loader unless the run asks for a
        # sequence, and then it is the named one, not an implicit one.
        lines.append("        primary_key=True,")
        lines.append("        autoincrement=False,")
    else:
        # A surrogate key that has lost its primary key keeps `NOT NULL`,
        # which is the half of what a primary key says that costs nothing —
        # `gen_sql._column_line` makes the same trade, and a model whose
        # surrogate keys are not declared `required` is what tells the two
        # apart.
        surrogate = column.role == ColumnRole.SURROGATE_KEY
        lines.append(f"        nullable={not (surrogate or column.required)},")
    if sequence is not None:
        lines.append(f"        server_default={sequence}.next_value(),")
    comment = run.comments.get((column.table.physical, column.physical))
    if comment:
        lines.append(f"        comment={_text(comment, 8)},")
    info = _mapping(_column_info(column, run), 8)
    if info:
        lines.append(info)
    lines.append("    ),")
    return "\n".join(lines)


def _usable(name: str) -> bool:
    """Flag a name the module can bind as it stands."""
    return (
        name.isidentifier()
        and not keyword.iskeyword(name)
        and name not in BOUND
    )


def _bind(names: list[str], bound: set[str]) -> list[str]:
    """Name the variable each physical name is bound to, in order.

    The physical name wherever Python accepts it, which is every name Varda
    derives. A physical name is a SQL identifier, though, and SQL quotes
    what Python cannot: `physical_name: class` passed `check` and
    emitted a module that did not parse. Those are rewritten — anything
    outside an identifier becomes `_`, a leading digit gains one, and a
    keyword or a name the module already binds gains a trailing one, the
    way PEP 8 spells `class_`.

    A name usable as written is claimed first, whatever its place in the
    order, so `my_code` is never displaced by a rewritten `my-code`. A
    rewrite that collides takes another trailing `_` until it does not.
    ``bound`` holds names already taken, and gains every one given here:
    the tables and enum classes are bound first and the sequences and enum
    types after, so what every module of a model binds never depends on
    whether the run asked for sequences or types.
    """
    bound |= BOUND
    out: dict[int, str] = {}
    for i, physical in enumerate(names):
        if _usable(physical) and physical not in bound:
            out[i] = physical
            bound.add(physical)
    for i, physical in enumerate(names):
        if i in out:
            continue
        name = re.sub(r"\W", "_", physical) or "_"
        if name[0].isdigit():
            name = f"_{name}"
        while not _usable(name) or name in bound:
            name += "_"
        out[i] = name
        bound.add(name)
    return [out[i] for i in range(len(names))]


def _unique(names: list[str]) -> str:
    """Render one ``sa.UniqueConstraint``, broken where `ruff format` would.

    On one line, with the names on a line of their own, or one name a line.
    """
    quoted = [_quote(name) for name in names]
    listed = ", ".join(quoted)
    flat = f"    sa.UniqueConstraint({listed}),"
    if len(flat) <= LINE_LIMIT:
        return flat
    inner = [f"        {listed}"]
    if len(inner[0]) > LINE_LIMIT:
        inner = [f"        {name}," for name in quoted]
    return "\n".join(["    sa.UniqueConstraint(", *inner, "    ),"])


def _table(table: Table, variable: str, run: _Run) -> str:
    """Render one ``sa.Table``, bound to ``variable``.

    Preceded by the sequences its surrogate keys draw from, if any, each
    bound to a variable the column names twice. ``drawn`` maps a column to
    its sequence's name and that variable.
    """
    rule = run.rule
    lines: list[str] = []
    for column in table.columns:
        if column in run.drawn:
            name, bound = run.drawn[column]
            lines += [
                f"{bound} = sa.Sequence(",
                f"    {_quote(name)},",
                "    start=1,",
                "    metadata=metadata,",
                ")",
            ]
    lines += [
        f"{variable} = sa.Table(",
        f"    {_quote(table.physical)},",
        "    metadata,",
    ]
    lines += [_column(c, run) for c in table.columns]
    claims = analysis.unique_claims(table)
    if rule.unique:
        for claim in claims:
            lines.append(_unique([c.physical for c in claim]))
    # An enum column's code list, as an expression rather than SQL text, so
    # each engine quotes it its own way; one code a line, as in the DDL.
    # Where the code list is an `sa.Enum`, the constraint is emitted only on
    # an engine that stores the enum as text, which is every engine but the
    # ones whose type already holds only its codes.
    coded = [c for c in table.columns if c.enum is not None and c.enum.codes]
    if rule.checks:
        for column in coded:
            codes = "".join(
                f"                {_quote(code)},\n"
                for code in (column.enum.codes if column.enum else ())
            )
            native = column.enum is not None and column.enum.name in run.typed
            tail = (
                f".ddl_if(callable_={WITHOUT_NATIVE_ENUMS})" if native else ""
            )
            lines.append(
                f"    sa.CheckConstraint(\n"
                f"        sa.column({_quote(column.physical)}).in_(\n"
                f"            [\n"
                f"{codes}"
                f"            ]\n"
                f"        )\n"
                f"    ){tail},"
            )
        lines += [_bound_check(column) for column in bounded(table)]
    comment = run.comments.get((table.physical, None))
    if comment:
        lines.append(f"    comment={_text(comment, 4)},")
    # Every claim at every level, so a consumer reads one key whatever the
    # constraints were: under `enforced` they are also `UniqueConstraint`s,
    # and under `none` this is the only place left that says them. A code
    # list is named wherever the module does not check it, which was only
    # under `asserted` — under `none` it went unsaid.
    unchecked = (
        []
        if rule.checks
        else [
            c.physical
            for c in coded
            if c.enum is not None and c.enum.name not in run.typed
        ]
    )
    values: dict[str, object] = {
        "role": table.role,
        "grain": [analysis.physical(ref) for ref in table.grain],
        "unique_keys": [[c.physical for c in claim] for claim in claims],
        "codes_unenforced": unchecked,
        "grain_statement": table.grain_statement,
        "scd": table.scd,
        "fact_type": table.fact_type,
        "hierarchies": _hierarchies(table),
        "means": _means(run.model, table),
        "extensions": _extensions(table, "table", run.vocabulary),
    }
    info = _mapping([(key, values[key]) for key in TABLE_INFO], 4)
    if info:
        lines.append(info)
    lines.append(")")
    return "\n".join(lines)


def generate(  # noqa: PLR0913 — one keyword per option, all optional
    model: Model,
    schema: str = "mart",
    level: str = DEFAULT_LEVEL,
    keys: str = DEFAULT_KEYS,
    enums: str = DEFAULT_ENUMS,
    *,
    imported: str | None = None,
    checks: str | None = None,
    comments: str = gen_comments.DEFAULT_COMMENTS,
) -> str:
    """Render the whole model as one SQLAlchemy Core module.

    Of the tables the run creates: one ``imported`` names as elsewhere is
    not in ``metadata``, so ``create_all`` does not create it either.
    ``checks`` declares or leaves out each `CheckConstraint` apart from
    ``level``, as the DDL does. ``comments`` is what each comment says, as in
    ``comments.sql``.
    """
    place = analysis.Placement(schema, imported)
    # A dialect with no way to mark a constraint unenforced, which is the
    # truth about this layer: SQLAlchemy has no `RELY`. So `asserted` reads
    # here the way it reads on an engine that enforces — the primary keys
    # stay, the rest of the claims move into `info` rather than being
    # declared — and that reading is the same on every engine, which is what
    # a database-neutral module needs it to be.
    rule = enforcement(level, Dialect("sqlalchemy"), checks)
    # The order the DDL emits, so the two files read side by side. Nothing
    # here needs it: SQLAlchemy resolves a `ForeignKey` string lazily and
    # `metadata.sorted_tables` orders `create_all` itself, so a cycle that
    # stops the DDL does not stop this.
    tables = list(place.tables(analysis.creation_order(model)))
    names = sequences(model, keys, place)
    types = enum_types(model, enums, place)
    lists = _code_lists(tables)
    # Every name the module binds, claimed in one order — the module's own,
    # then tables and enum classes, then sequences and enum types — so what
    # every module of a model binds depends on nothing the run chose about
    # keys or enums. `enum` and the helper are claimed wherever the model
    # has a code list, for the same reason.
    helper = bool(types) and rule.checks
    taken = set(BOUND)
    if lists:
        taken |= {"enum", WITHOUT_NATIVE_ENUMS}
    variant = any(
        analysis.storage(c) == "variant" for t in tables for c in t.columns
    )
    if variant:
        taken |= VARIANT_NAMES
    variables = dict(
        zip(tables, _bind([t.physical for t in tables], taken), strict=True)
    )
    classes = _bind([e.name for e in lists], taken)
    read = [e for e in lists if any(v.source_values for v in e.values)]
    lookups = _bind(
        [f"{analysis.physical_name(e.name).upper()}_FROM_SOURCE" for e in read],
        taken,
    )
    sequenced = _bind(list(names.values()), taken)
    native = [e.name for e in lists if e.name in types]
    typed = _bind([types[n] for n in native], taken)
    # Bound last, so that a code given a meaning renames nothing else.
    meant = [e for e in lists if any(v.meaning for v in e.values)]
    meanings = _bind(
        [f"{analysis.physical_name(e.name).upper()}_MEANS" for e in meant],
        taken,
    )
    measured = [e for e in lists if any(v.unit for v in e.values)]
    units = _bind(
        [f"{analysis.physical_name(e.name).upper()}_UNITS" for e in measured],
        taken,
    )
    run = _Run(
        model=model,
        rule=rule,
        vocabulary=model.vocabulary,
        drawn={
            column: (name, variable)
            for (column, name), variable in zip(
                names.items(), sequenced, strict=True
            )
        },
        classes={e.name: c for e, c in zip(lists, classes, strict=True)},
        typed=dict(zip(native, typed, strict=True)),
        place=place,
        # In no engine's limit, as the module names no engine.
        comments={
            (table, column): text
            for table, column, text in gen_comments.comments(
                model, schema=schema, imported=imported, mode=comments
            )
        },
    )
    blocks = [VARIANT] if variant else []
    blocks += [_without_native_enums()] if helper else []
    blocks += [_enum_class(e, c) for e, c in zip(lists, classes, strict=True)]
    blocks += [
        _from_source(e, run.classes[e.name], v)
        for e, v in zip(read, lookups, strict=True)
    ]
    blocks += [
        _code_meanings(model, e, run.classes[e.name], v)
        for e, v in zip(meant, meanings, strict=True)
    ]
    blocks += [
        _code_units(e, run.classes[e.name], v)
        for e, v in zip(measured, units, strict=True)
    ]
    blocks += [
        _enum_type(types[e.name], run.typed[e.name], c)
        for e, c in zip(lists, classes, strict=True)
        if e.name in types
    ]
    blocks += [_table(t, variables[t], run) for t in tables]
    # Said in the header, because each is a choice that costs the module an
    # engine, or the check it would otherwise have.
    neutral = []
    if run.drawn:
        neutral += [
            "",
            "Each whole-number surrogate key draws from a sequence of its",
            "own, so an engine without sequences — SQLite, MySQL — cannot",
            "create these tables; generate with --surrogate-keys loader for",
            "one. Any other surrogate key is the loader's to assign.",
        ]
    if types:
        neutral += [
            "",
            "Each code list is a type of its own, an sa.Enum, on an engine",
            "that has one — PostgreSQL, DuckDB — and text with a CHECK on",
            "one that does not.",
        ]
    if variant:
        neutral += [
            "",
            "SQLAlchemy has no type for a variant, so there is one below. It",
            "is a VARIANT in DuckDB and Snowflake, a JSONB in PostgreSQL, and",
            "whatever sa.JSON is elsewhere.",
        ]
    header = [
        '"""Generated by varda. Do not edit.',
        "",
        f"Source: {model.source.name}",
        f"Constraints: {level}",
        *([f"Checks: {checks}"] if rule.checks_chosen else []),
        f"Surrogate keys: {keys}",
        f"Enums: {enums}",
        "",
        "Database-neutral: the types are SQLAlchemy's generic ones and no",
        "dialect is named, so one module serves every engine. Where an",
        "engine wants a spelling a generic type does not produce —",
        "DATETIME2 rather than DATETIME on SQL Server — the DDL generated",
        "with --dialect sqlserver is where that decision lives.",
        *neutral,
        '"""',
        "",
        *(["import enum", ""] if lists else []),
        "import sqlalchemy as sa",
        *(["from sqlalchemy.ext.compiler import compiles"] if variant else []),
        "",
        f"metadata = sa.MetaData(schema={_quote(schema)})"
        if schema
        else "metadata = sa.MetaData()",
        "",
        "",
        # A class or a function takes two blank lines before it, where an
        # assignment takes one.
        *([""] if lists or variant else []),
    ]
    return "\n".join(header) + "\n\n\n".join(blocks) + "\n"


def _code_lists(tables: list[Table]) -> list[Enumeration]:
    """Every enum a column holds codes of, once, by name.

    Not in the order the tables use them: then a new table that sorts early
    would move a code list of others, and conflict with their branches.
    """
    seen: dict[str, Enumeration] = {}
    for table in tables:
        for column in table.columns:
            enum = column.enum
            if enum is not None and enum.codes and enum.name not in seen:
                seen[enum.name] = enum
    return [seen[name] for name in sorted(seen)]


def _members(codes: tuple[str, ...]) -> list[tuple[str, str]]:
    """Name each code as a member of its Python enum, in order.

    The code itself wherever Python takes it as a member name, which is a
    code like `SEA`. Otherwise `V_` and the code without its accents, with
    anything but an ASCII letter, digit or `_` made `_`: `road freight` is
    `V_road_freight` and `01` is `V_01`. Not a leading `_` either way,
    because an `Enum` reserves `_name_` and makes `__name__` a plain
    attribute rather than a member, and not `mro`, which it refuses. ASCII,
    because Python normalizes the names it reads, and `ﬁ` and `fi` are then
    one member. Two codes that come to one name are told apart by `_2`,
    `_3`, in the order the schema wrote them.
    """
    out: list[tuple[str, str]] = []
    taken: set[str] = set()
    for code in codes:
        plain = (
            code.isascii()
            and code.isidentifier()
            and not keyword.iskeyword(code)
            and not code.startswith("_")
            and code != "mro"
        )
        base = code
        if not plain:
            bare = unicodedata.normalize("NFD", code)
            bare = "".join(c for c in bare if not unicodedata.combining(c))
            base = "V_" + re.sub(r"[^0-9A-Za-z_]", "_", bare)
        name, n = base, 2
        while name in taken:
            name, n = f"{base}_{n}", n + 1
        taken.add(name)
        out.append((name, code))
    return out


def _enum_class(enum: Enumeration, variable: str) -> str:
    """Render one code list as a Python enum, its values the codes.

    A `StrEnum`, so a member is the code: a loader inserts
    `TransportMode.SEA` into a text column as it would `"SEA"`, and reads
    the code back as a string. Under `--enums check` the column is not
    typed by it, because a row holding a code the list no longer has — one
    an ontology release retired, which `binding_assertions.sql` counts —
    would stop the read.
    """
    lines = [f"class {variable}(enum.StrEnum):"]
    for name, code in _members(enum.codes):
        head = f"    {name} = "
        lines.append(f"{head}{_string(code, len(head), 4)}")
    return "\n".join(lines)


def _from_source(enum: Enumeration, cls: str, variable: str) -> str:
    """Render what the source writes for each code, as a way to the code.

    A dictionary beside the class, not the values of its members: a member is
    what the database holds, and one code may be written in several ways. Nor
    does the class look it up, because what a source writes for one code may
    be another code of the list. A value nobody listed is a `KeyError`.
    """
    names = {code: name for name, code in _members(enum.codes)}
    lines = [f"{variable}: dict[str, {cls}] = {{"]
    lines += [
        f"    {_quote(said)}: {cls}.{names[value.text]},"
        for value in enum.values
        for said in value.source_values
    ]
    return "\n".join([*lines, "}"])


def _code_meanings(
    model: Model, enum: Enumeration, cls: str, variable: str
) -> str:
    """Render the term each code means, for the codes that mean one.

    By member, and so by code too: a member of a `StrEnum` is its text.
    """
    names = {code: name for name, code in _members(enum.codes)}
    lines = [f"{variable}: dict[str, str] = {{"]
    for value in enum.values:
        if value.meaning:
            head = f"    {cls}.{names[value.text]}: "
            iri = _string(_iri(model, value.meaning), len(head), 4)
            lines.append(f"{head}{iri},")
    return "\n".join([*lines, "}"])


def _code_units(enum: Enumeration, cls: str, variable: str) -> str:
    """Render what a number is in for each code, for the codes that say it."""
    names = {code: name for name, code in _members(enum.codes)}
    lines = [f"{variable}: dict[str, str] = {{"]
    for value in enum.values:
        if value.unit:
            head = f"    {cls}.{names[value.text]}: "
            lines.append(f"{head}{_string(value.unit, len(head), 4)},")
    return "\n".join([*lines, "}"])


def _enum_type(name: str, variable: str, cls: str) -> str:
    """Render one code list as the `sa.Enum` its columns are typed by.

    Its values are the codes, which `values_callable` says: without it
    SQLAlchemy stores each member's name, `V_road_freight` rather than
    `road freight`. One shared by every column holding the list, attached
    to the metadata so `create_all` creates the type once. No constraint of
    its own, because SQLAlchemy names it after the type and two tables
    holding one list would then collide on SQL Server; the table's own
    `CHECK` stands in where the engine has no enum type.
    """
    return "\n".join(
        [
            f"{variable} = sa.Enum(",
            f"    {cls},",
            f"    name={_quote(name)},",
            "    metadata=metadata,",
            "    create_constraint=False,",
            "    values_callable=lambda codes: [code.value for code in codes],",
            ")",
        ]
    )


def _without_native_enums() -> str:
    """Render the test a code list's `CHECK` is emitted under."""
    return "\n".join(
        [
            f"def {WITHOUT_NATIVE_ENUMS}(*_, dialect, **__):",
            '    """Emit a code list\'s CHECK only where an enum is text."""',
            "    return not dialect.supports_native_enum",
        ]
    )


def run(ctx: Context) -> dict[str, str]:
    """Run this generator and return its artifacts.

    ``ctx.options.dialect`` is deliberately unread. `Context` says a generator
    emitting something other than DDL is free to ignore it, and this is that
    generator: naming an engine is what the DDL is for.
    """
    opts = ctx.options
    return {
        "python/mart.py": generate(
            ctx.model,
            opts.schema,
            opts.constraints,
            opts.surrogate_keys,
            opts.enums,
            imported=opts.imported,
            checks=opts.checks,
            comments=opts.comments,
        )
    }
