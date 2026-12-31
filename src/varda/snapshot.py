"""The model, as data — the read API every rule and generator walks.

A snapshot records what a model says, read once and frozen. Nothing here
changes under a reader because something else walked the files.
:mod:`varda.project.reader` builds these, and :mod:`varda.linkml` does for a
model that is to be converted.

What Varda *concludes* from a model — the uniqueness it implies, the order
its tables are created in, the key a foreign key lands on — is not here. It
is in :mod:`varda.analysis`, because the two change for different reasons
and carry different promises: this module changes when the vocabulary does,
and the analysis tightens whenever Varda finds a case it reads wrongly.

Construction is lenient. A snapshot is built from models that fail `check`,
because the rules need something to inspect and `--force` generates from
them. A name the model wrote that resolves to nothing is a :class:`Ref`
whose ``target`` is ``None``, and a value outside its enum leaves the typed
field ``None`` while staying visible in :attr:`Table.annotations`.

Every element is a frozen dataclass compared by identity. The graph is
cyclic — a column knows its table, a table its model — so the back
references are set once, by the reader, before anything else can see them.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Generic, TypeVar

if TYPE_CHECKING:
    import pathlib

    from .project import Project
    from .registry import Registry
    from .vocabulary import Vocabulary

T = TypeVar("T")


# ---------------------------------------------------------------------------
# The closed vocabularies
#
# A table file writes these in lowercase words; `varda.project.reader` holds
# which word is which. A `StrEnum` member compares equal to its string, so
# `role == "FACT"` still holds; what the type adds is that a `match` ending in
# `assert_never` is a type error when a value is added and not handled.
# ---------------------------------------------------------------------------


class TableRole(StrEnum):
    """What part a table plays in the dimensional model."""

    FACT = "FACT"
    DIMENSION = "DIMENSION"
    BRIDGE = "BRIDGE"


class ColumnRole(StrEnum):
    """What part a column plays inside its table."""

    SURROGATE_KEY = "SURROGATE_KEY"
    NATURAL_KEY = "NATURAL_KEY"
    DURABLE_KEY = "DURABLE_KEY"
    FOREIGN_KEY = "FOREIGN_KEY"
    MEASURE = "MEASURE"
    ATTRIBUTE = "ATTRIBUTE"
    DEGENERATE_DIMENSION = "DEGENERATE_DIMENSION"
    VERSION_START = "VERSION_START"
    VERSION_END = "VERSION_END"
    IS_CURRENT = "IS_CURRENT"
    VERSION_NUMBER = "VERSION_NUMBER"


class ReferencedKey(StrEnum):
    """Which key of its target a foreign key holds the value of."""

    SURROGATE_KEY = "SURROGATE_KEY"
    DURABLE_KEY = "DURABLE_KEY"


class Additivity(StrEnum):
    """How a measure may be aggregated across dimensions."""

    ADDITIVE = "ADDITIVE"
    SEMI_ADDITIVE = "SEMI_ADDITIVE"
    NON_ADDITIVE = "NON_ADDITIVE"


class SemiAdditiveAggregate(StrEnum):
    """What a semi-additive measure takes in place of the sum."""

    LAST = "LAST"
    FIRST = "FIRST"
    MIN = "MIN"
    MAX = "MAX"
    AVERAGE = "AVERAGE"


#: The aggregates that pick one member by its place in an order, and so need
#: exactly one dimension to order by.
ORDERED_AGGREGATES = frozenset(
    {SemiAdditiveAggregate.LAST, SemiAdditiveAggregate.FIRST}
)


class SlowlyChangingType(StrEnum):
    """How a dimension responds when a source attribute changes."""

    TYPE_0 = "TYPE_0"
    TYPE_1 = "TYPE_1"
    TYPE_2 = "TYPE_2"


class HierarchyKind(StrEnum):
    """How a drill path is stored."""

    LEVELS = "LEVELS"
    PARENT_CHILD = "PARENT_CHILD"
    BRIDGED = "BRIDGED"


class UnboundReason(StrEnum):
    """Why a table or column means nothing in the ontology."""

    TECHNICAL = "TECHNICAL"
    PENDING = "PENDING"
    EXTERNAL = "EXTERNAL"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"


class FactType(StrEnum):
    """The temporal shape of a fact table."""

    TRANSACTION = "TRANSACTION"
    PERIODIC_SNAPSHOT = "PERIODIC_SNAPSHOT"
    ACCUMULATING_SNAPSHOT = "ACCUMULATING_SNAPSHOT"
    FACTLESS = "FACTLESS"


#: The column roles that mark one version of a dimension row off from
#: another. Named as a set because every rule about versioning asks the same
#: question — is this column one of them.
VERSIONING_ROLES = frozenset(
    {
        ColumnRole.VERSION_START,
        ColumnRole.VERSION_END,
        ColumnRole.IS_CURRENT,
        ColumnRole.VERSION_NUMBER,
    }
)

#: The physical type facets a column may declare, and the ranges each one
#: means anything on. A facet parameterizes the emitted SQL type — the 80 in
#: `VARCHAR(80)` — so it is legal exactly where the type it parameterizes is.
FACETS: dict[str, frozenset[str]] = {
    "max_length": frozenset({"string", "uri", "uriorcurie", "ncname"}),
    "precision": frozenset({"decimal"}),
    "scale": frozenset({"decimal"}),
}


# ---------------------------------------------------------------------------
# Annotations, and names that may not resolve
# ---------------------------------------------------------------------------


class Annotations(Mapping[str, Any]):
    """Every annotation on one element, by full tag, as it was written.

    Across every prefix, because the rules that check annotations — and the
    extensions that read their own — need what the model said rather than
    what Varda made of it. ``of`` narrows to one namespace with the prefix
    stripped, which is how an extension reads its vocabulary::

        table.annotations.of("acme").get("cost_center")

    The match on a prefix is exact. An unprefixed ``role:`` annotation is
    nobody's, not everybody's, and reading it as Varda's is how one party's
    vocabulary silently consumes another's.
    """

    __slots__ = ("_values",)

    def __init__(self, values: Mapping[str, Any] | None = None) -> None:
        """Hold a copy of ``values``, so the caller cannot change it later."""
        self._values: dict[str, Any] = dict(values or {})

    def __getitem__(self, tag: str) -> Any:
        """Return one annotation's raw value by full tag."""
        return self._values[tag]

    def __iter__(self) -> Iterator[str]:
        """Iterate the full tags, in the order they were written."""
        return iter(self._values)

    def __len__(self) -> int:
        """Count the annotations, across every prefix."""
        return len(self._values)

    def __repr__(self) -> str:
        """Render like the mapping it is."""
        return f"Annotations({self._values!r})"

    def of(self, prefix: str) -> Mapping[str, Any]:
        """Return one namespace's annotations, prefix stripped."""
        tag = f"{prefix}:"
        n = len(tag)
        return {k[n:]: v for k, v in self._values.items() if k.startswith(tag)}

    def text(self, tag: str) -> str | None:
        """Read one annotation as a string, or ``None`` where it is absent.

        A value arrives as whatever the YAML parser made of it — ``16`` is
        an int, ``true`` a bool — and a caller wanting the text the model
        wrote wants it the same way every time.
        """
        value = self._values.get(tag)
        return None if value is None else str(value)


@dataclass(frozen=True)
class Ref(Generic[T]):
    """A name the model wrote, and what it resolved to — if anything.

    ``target`` is ``None`` when the name resolves to nothing, which is a
    rule's finding to report rather than an error here. A generator never
    reads it directly: :mod:`varda.analysis` answers for the resolved case,
    so what a half-broken model looks like to a generator is decided once.
    """

    name: str
    target: T | None

    def __str__(self) -> str:
        """Render as the name the model wrote."""
        return self.name


# ---------------------------------------------------------------------------
# What the model says an element means
#
# The one thing an element is, as an IRI, and what it corresponds to by how
# closely, in SKOS's five grades. A table file writes both after `means:`.
#
# Every IRI is kept as it was written, a CURIE or a full IRI, because the
# spelling is what the model says and what a finding should quote.
# :meth:`Model.expand` turns one into the other.
# ---------------------------------------------------------------------------


def expand_iri(uri: str, prefixes: Mapping[str, str]) -> str | None:
    """Expand a CURIE through a prefix map; see :meth:`Model.expand`."""
    prefix, sep, local = uri.partition(":")
    if not sep:
        return None
    namespace = prefixes.get(prefix)
    if namespace is not None:
        return namespace + local
    # `https://…` and `urn:…` split on their first colon too, and neither
    # is a CURIE: no prefix is named `https`, and what follows the scheme of
    # a full IRI is never a bare local name.
    if local.startswith("//") or prefix.lower() == "urn":
        return uri
    return None


#: The kinds of mapping, in the order :meth:`Mappings.items` walks them.
MAPPING_KINDS: tuple[str, ...] = (
    "exact",
    "close",
    "related",
    "narrow",
    "broad",
    "unqualified",
)


@dataclass(frozen=True)
class Mappings:
    """What an element is said to correspond to elsewhere, by how closely.

    One field per grade, named for the SKOS property
    each one is. ``unqualified`` says a correspondence exists and not which
    kind; only a LinkML model has it.
    """

    exact: tuple[str, ...] = ()
    close: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    narrow: tuple[str, ...] = ()
    broad: tuple[str, ...] = ()
    unqualified: tuple[str, ...] = ()

    def items(self) -> Iterator[tuple[str, str]]:
        """Walk every mapping as ``(kind, target)``, closest kind first."""
        for kind in MAPPING_KINDS:
            for target in getattr(self, kind):
                yield kind, target

    def __bool__(self) -> bool:
        """Flag whether the element maps to anything at all."""
        return any(getattr(self, kind) for kind in MAPPING_KINDS)


@dataclass(frozen=True)
class Unit:
    """A unit of measure, every part of it the model gave.

    One unit may be written as a symbol, a UCUM code, an abbreviation or a
    name, and a model may give any subset. :attr:`label` is the one a reader
    would recognize; the rest is here because a label cannot be joined on,
    and ``exact_mappings`` is where a model names the unit in QUDT.
    """

    symbol: str | None = None
    ucum_code: str | None = None
    abbreviation: str | None = None
    descriptive_name: str | None = None
    iec61360code: str | None = None
    has_quantity_kind: str | None = None
    derivation: str | None = None
    exact_mappings: tuple[str, ...] = ()

    @property
    def label(self) -> str | None:
        """The unit as one label, tried in the order a reader would know it."""
        for value in (
            self.symbol,
            self.ucum_code,
            self.abbreviation,
            self.descriptive_name,
        ):
            if value is not None and value.strip():
                return value
        return None


@dataclass(frozen=True, eq=False)
class PermissibleValue:
    """One value of an enum, and the concept it stands for if it names one."""

    text: str
    description: str
    title: str | None
    #: The term the code stands for, as written.
    meaning: str | None
    mappings: Mappings
    #: Only a LinkML model has these; converting it says so.
    annotations: Annotations = field(default_factory=lambda: Annotations({}))
    #: What the source has where this code is meant, ``""`` included; empty
    #: when nothing says so.
    source_values: tuple[str, ...] = ()
    #: What a number is in where this code says what it is: see
    #: :attr:`Column.means_from`.
    unit_of_measure: Unit | None = None
    enum: Enumeration = field(init=False, repr=False)

    @property
    def unit(self) -> str | None:
        """The unit, as the label a reader would recognize."""
        found = self.unit_of_measure
        return None if found is None else found.label

    def __str__(self) -> str:
        """Render as ``Enum.code``, which is how findings name a value."""
        return f"{self.enum.name}.{self.text}"


#: How a code list is stored in each mode of the ``enums`` option, in the
#: words of a list's own ``storage:``.
STORED = {"check": "text", "native": "enum"}


@dataclass(frozen=True, eq=False)
class Enumeration:
    """A code list of the project, or one it is given.

    A column type as well as a value set. A column ranged on one holds one
    of its values' texts — the codes — and every generator says so: a
    `CHECK` in the DDL, a `CheckConstraint`, a query for the values outside
    the list. It is also where a model most often already holds its links
    to a controlled vocabulary, each value's ``meaning``, and a hierarchy
    level that names a SKOS scheme will want to point at one.
    """

    name: str
    description: str
    #: The term whose codes these are, as written, or ``None``.
    uri: str | None
    values: tuple[PermissibleValue, ...]
    #: What its type is called where the database has one for each list.
    physical: str
    #: The project that shares it, or ``None`` when it is this one's own.
    origin: str | None = None
    #: ``text`` or ``enum`` where it says how it is stored, or ``None`` for
    #: as the run's ``enums`` option says. :meth:`is_type` reads both.
    storage: str | None = None
    #: Only a LinkML model has these; converting it says so.
    annotations: Annotations = field(default_factory=lambda: Annotations({}))

    def __post_init__(self) -> None:
        """Point each value back at its enum, as a column at its table."""
        for value in self.values:
            object.__setattr__(value, "enum", self)

    @property
    def is_imported(self) -> bool:
        return self.origin is not None

    def __str__(self) -> str:
        """Render as the enum's name, which is how findings name an enum."""
        return self.name

    def is_type(self, enums: str) -> bool:
        """Say whether it is a type of its own, in a run with ``enums``."""
        return (self.storage or STORED[enums]) == "enum"

    def value(self, text: str) -> PermissibleValue | None:
        """Look up one permissible value by its text."""
        for found in self.values:
            if found.text == text:
                return found
        return None

    @property
    def codes(self) -> tuple[str, ...]:
        """Every value's text, in the order the schema wrote them."""
        return tuple(v.text for v in self.values)


# ---------------------------------------------------------------------------
# The elements
# ---------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Column:
    """One column of a table, those Varda adds by itself included."""

    name: str
    physical: str
    #: Whether ``physical`` was declared with ``physical_name:`` rather than
    #: derived from the name. V802 says which, because the
    #: realistic collision is a declared name meeting a derived one.
    physical_declared: bool
    role: ColumnRole | None
    #: The kind of value it holds: ``string``, ``decimal``, ``datetime``, or
    #: the name of a code list.
    range: str
    #: The range, then what it is stored as where that differs: `uuid` gives
    #: ``("uuid", "string")``, and so does a code list, whose codes are text.
    #: Or what it is a kind of: ``("bigint", "integer")``.
    type_chain: tuple[str, ...]
    #: The enum :attr:`range` names, or ``None`` when it names a type. Its
    #: values' texts are the only values the column may hold.
    enum: Enumeration | None
    required: bool
    references: Ref[Table] | None
    #: Which key of :attr:`references` this column holds, as declared, or
    #: ``None`` when it declared none — the surrogate key. Read the
    #: resolved answer from :func:`varda.analysis.reference`.
    lands_on: ReferencedKey | None
    #: The column of this table whose value before its last change this
    #: one holds — Kimball's type 3 — or ``None``.
    previous_of: Ref[Column] | None
    additivity: Additivity | None
    #: The foreign keys of the dimensions a semi-additive measure is not
    #: summed over, in the order written.
    semi_additive_keys: tuple[Ref[Column], ...]
    semi_additive_aggregate: SemiAdditiveAggregate | None
    #: Its unit, every part the model gave. :attr:`unit` is
    #: the same thing as one label.
    unit_of_measure: Unit | None
    #: The facets, each ``None`` unless declared.
    max_length: int | None
    precision: int | None
    scale: int | None
    description: str
    #: What a person calls the column.
    title: str | None
    aliases: tuple[str, ...]
    #: What the column is, as written — a CURIE or a full IRI — or ``None``
    #: when the model says nothing of it. Never defaulted.
    uri: str | None
    mappings: Mappings
    #: Why the column means nothing in the vocabulary, or
    #: ``None`` when it gives no reason.
    unbound: UnboundReason | None
    annotations: Annotations
    #: The bounds, as declared on the column or on its named type, and as
    #: written: a number, or text. ``None`` where neither does. Read the
    #: checked numbers from :func:`varda.analysis.bounds`.
    minimum_value: object = None
    maximum_value: object = None
    #: What a term the vocabulary lacks should mean, where the column asks
    #: for one; ``None`` otherwise.
    wanted: str | None = None
    #: The other columns that are the same in every row with one value of
    #: this one, in the order written: an order number's customer and date.
    determines: tuple[Ref[Column], ...] = ()
    #: The column of this table that holds each row's unit, such as the
    #: currency of an amount, or ``None``. Then :attr:`unit` is ``None``.
    unit_from: Ref[Column] | None = None
    #: The columns of this table that say, together, what this one holds in
    #: each row: the name of a parameter beside its value. Empty for a column
    #: that holds the same thing in every row.
    means_from: tuple[Ref[Column], ...] = ()
    #: The column of this table whose date decides which version of a type-2
    #: member this foreign key leads to, or ``None``.
    as_of: Ref[Column] | None = None
    #: Which date of the dimension that :attr:`as_of` leads to, by name, such
    #: as the last day of a month. ``None`` for the one it is known by. Read
    #: the column itself from :func:`varda.analysis.as_of_date`.
    as_of_attribute: str | None = None
    #: Whether this foreign key is a part of what its dimension's members are
    #: recognized by, as a lot is by its tender and a number.
    identifies: bool = False
    #: Whether ``physical`` is what ``naming:`` in ``varda.yaml`` makes of a
    #: key, rather than the column's own name.
    physical_from_naming: bool = False
    table: Table = field(init=False, repr=False)

    @property
    def semi_additive_over(self) -> Ref[Column] | None:
        """The first of :attr:`semi_additive_keys`, or ``None``.

        Kept for readers written when a measure named one key at most.
        """
        keys = self.semi_additive_keys
        return keys[0] if keys else None

    @property
    def unit(self) -> str | None:
        """The unit, as the label a reader would recognize."""
        found = self.unit_of_measure
        return None if found is None else found.label

    def parameterizes(self, facet: str) -> bool:
        """Flag whether this column's type is one ``facet`` says anything on.

        Asked of the whole type chain, so a column ranged on a schema's own
        ``money: {typeof: decimal}`` may carry a precision.
        """
        return bool(FACETS[facet] & {t.lower() for t in self.type_chain})

    @property
    def is_measure(self) -> bool:
        return self.role == ColumnRole.MEASURE

    @property
    def additivity_from_table(self) -> bool:
        """Flag an additivity this measure has from its table's default.

        Rather than its own ``additivity:``, so a reader can tell a
        measure somebody classified from one the table classified for it.
        """
        return (
            self.additivity is not None
            and "varda:additivity" not in self.annotations
        )

    @property
    def is_key(self) -> bool:
        return self.role in {ColumnRole.SURROGATE_KEY, ColumnRole.FOREIGN_KEY}

    def __str__(self) -> str:
        """Render as ``Table.column``, which is how findings name a column."""
        return f"{self.table.name}.{self.name}"


@dataclass(frozen=True, eq=False)
class Level:
    """One step of a drill path.

    A level names either a column of the hierarchy's own table, or a column
    of a dimension reached through one of that table's foreign keys —
    ``country.country_name`` in a file. ``via`` is that foreign key, or ``None``
    for a plain level; ``column`` is the column that names the level,
    wherever it lives. Either is ``None`` when it names nothing, which is
    P001's to report.

    ``key`` is the key the model declared for this level, looked up in
    whichever table supplied ``column``, or ``None`` when it declared none.
    What identifies a level that declares no key is Varda's reading of it,
    and is :func:`varda.analysis.level_key`.
    """

    spec: str
    via: Column | None
    column: Column | None
    key: Ref[Column] | None
    hierarchy: Hierarchy = field(init=False, repr=False)

    @property
    def is_reference(self) -> bool:
        """Flag whether this level reaches through a foreign key."""
        return "." in self.spec

    def __str__(self) -> str:
        """Render as it was written, which is how findings name a level."""
        return self.spec


@dataclass(frozen=True, eq=False)
class Hierarchy:
    """One named drill path.

    A ``LEVELS`` path is its levels, least granular first. A
    ``PARENT_CHILD`` one is a tree each row places itself in through
    ``parent``, a foreign key into its own table. A ``BRIDGED`` one is the
    same tree flattened into ``bridge``, a row per ancestor and descendant
    with the ``depth`` between them, so that a query needs no recursion.
    Every part a kind does not use is empty.
    """

    name: str
    description: str
    kind: HierarchyKind | None
    levels: tuple[Level, ...]
    parent: Ref[Column] | None
    bridge: Ref[Table] | None
    #: Columns of :attr:`bridge`, wherever it resolves.
    ancestor: Ref[Column] | None
    descendant: Ref[Column] | None
    depth: Ref[Column] | None
    #: Whether each level's own key tells its members apart, so every member
    #: has one parent. ``False`` unless declared: a plain level's column
    #: identifies a member only under its parent by default.
    strict: bool
    #: Whether every row holding a level holds the one above it. ``True``
    #: unless declared otherwise, for a path whose rows may skip levels.
    complete: bool
    table: Table = field(init=False, repr=False)

    @property
    def specs(self) -> tuple[str, ...]:
        """The levels as written, in declared order."""
        return tuple(level.spec for level in self.levels)

    @property
    def level_columns(self) -> tuple[Column, ...]:
        """The columns that name the levels, skipping what does not resolve."""
        return tuple(lv.column for lv in self.levels if lv.column is not None)

    def __str__(self) -> str:
        """Render as ``Table.hierarchy``, which is how findings name one."""
        return f"{self.table.name}.{self.name}"


@dataclass(frozen=True, eq=False)
class UniqueKey:
    """One combination of columns that tells two members apart."""

    name: str
    declared: tuple[Ref[Column], ...]
    description: str
    table: Table = field(init=False, repr=False)

    @property
    def columns(self) -> tuple[Column, ...]:
        """The columns the key names, skipping what does not resolve."""
        return tuple(r.target for r in self.declared if r.target is not None)

    @property
    def business(self) -> tuple[Column, ...]:
        """The columns less the version, which varda adds for type 2."""
        return tuple(c for c in self.columns if c.role not in VERSIONING_ROLES)

    def __str__(self) -> str:
        """Render as ``Table.key``, which is how findings name one."""
        return f"{self.table.name}.{self.name}"


@dataclass(frozen=True, eq=False)
class Table:
    """One table of the model: a dimension, a fact or a bridge."""

    name: str
    physical: str
    physical_declared: bool
    role: TableRole | None
    fact_type: FactType | None
    scd: SlowlyChangingType | None
    grain: tuple[Ref[Column], ...]
    grain_statement: str | None
    hierarchies: tuple[Hierarchy, ...]
    #: The alternate keys, and a natural key of several columns; by name.
    unique_keys: tuple[UniqueKey, ...]
    #: Every column, those Varda adds included, in the order generated.
    columns: tuple[Column, ...]
    description: str
    #: What a person calls the table.
    title: str | None
    aliases: tuple[str, ...]
    #: What a row is, as written, or ``None`` when the model says nothing.
    uri: str | None
    mappings: Mappings
    #: Why the table means nothing in the vocabulary, or
    #: ``None`` when it gives no reason.
    unbound: UnboundReason | None
    #: The project that shares this table, by its folder as seen from this
    #: one; ``None`` when it is this project's own.
    origin: str | None
    annotations: Annotations
    #: What a term the vocabulary lacks should mean, where the table asks for
    #: one; ``None`` otherwise.
    wanted: str | None = None
    #: What a measure of this table that does not say is. Only
    #: `NON_ADDITIVE`, so one nobody classified can never be summed.
    default_additivity: Additivity | None = None
    model: Model = field(init=False, repr=False)
    _by_name: dict[str, Column] = field(init=False, repr=False)

    def column(self, name: str) -> Column | None:
        """Look up one column by name."""
        return self._by_name.get(name)

    @property
    def is_imported(self) -> bool:
        return self.origin is not None

    @property
    def is_fact(self) -> bool:
        return self.role == TableRole.FACT

    @property
    def is_dimension(self) -> bool:
        return self.role == TableRole.DIMENSION

    @property
    def is_bridge(self) -> bool:
        return self.role == TableRole.BRIDGE

    @property
    def grain_columns(self) -> tuple[Column, ...]:
        """The grain's columns, skipping names that resolve to nothing."""
        return tuple(r.target for r in self.grain if r.target is not None)

    @property
    def surrogate_keys(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.SURROGATE_KEY)

    @property
    def natural_keys(self) -> tuple[Column, ...]:
        """What a member is recognized by, a dimension it links to included.

        In the order the file has them, where they are one key together.
        """
        found = tuple(
            c
            for c in self.columns
            if c.role == ColumnRole.NATURAL_KEY or c.identifies
        )
        for key in self.unique_keys:
            named = tuple(c for c in key.columns if c in found)
            if key.name == "natural_key" and len(named) == len(found):
                return named
        return found

    @property
    def durable_keys(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.DURABLE_KEY)

    @property
    def foreign_keys(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.FOREIGN_KEY)

    @property
    def measures(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.MEASURE)

    @property
    def attributes(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.ATTRIBUTE)

    @property
    def degenerates(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.DEGENERATE_DIMENSION)

    @property
    def version_starts(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.VERSION_START)

    @property
    def version_ends(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.VERSION_END)

    @property
    def current_flags(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.IS_CURRENT)

    @property
    def version_numbers(self) -> tuple[Column, ...]:
        return self.by_role(ColumnRole.VERSION_NUMBER)

    @property
    def versioning(self) -> tuple[Column, ...]:
        """Every column that discriminates one version of a row from another.

        Type 2 is defined by keeping a row per change, not by how the current
        one is found, and the field uses at least three mechanisms to find
        it. Callers that need to know *whether* a dimension versions ask
        this; callers that need to know *how* ask for the specific role.
        """
        return tuple(c for c in self.columns if c.role in VERSIONING_ROLES)

    def by_role(self, role: ColumnRole) -> tuple[Column, ...]:
        """Every column playing ``role``, in declaration order."""
        return tuple(c for c in self.columns if c.role == role)

    def __str__(self) -> str:
        """Render as the class name, which is how findings name a table."""
        return self.name


@dataclass(frozen=True, eq=False)
class Model:
    """A project's tables and code lists, read as one dimensional model.

    ``registry`` is the extension set the model was read under. The metadata
    on a table means something only relative to the extensions that declare
    it, so the two travel together, and :func:`varda.api.check` runs the
    registry's rules.
    """

    source: pathlib.Path
    schema_id: str
    #: The project's ``name``, ``title`` and ``version``, as written;
    #: what the model calls itself when something it generates says
    #: where it came from.
    name: str
    title: str | None
    version: str | None
    #: Every table, shared ones included, by its name in the database.
    tables: tuple[Table, ...]
    #: Every prefix a CURIE in this model can be written with, and the
    #: namespace each expands to: the project's own, those of the projects
    #: it uses, and those of the pinned vocabularies.
    prefixes: Mapping[str, str]
    #: Every code list, sorted by name.
    enums: tuple[Enumeration, ...]
    registry: Registry
    #: The files the model was read from; ``None`` only for a LinkML model
    #: on its way to being converted. What a finding needs to name a line,
    #: and the site to show example rows.
    project: Project | None = None
    _by_name: dict[str, Table] = field(init=False, repr=False)

    @property
    def vocabulary(self) -> Vocabulary:
        """What fields there are, besides Varda's own."""
        return self.registry.vocabulary

    def table(self, name: str) -> Table | None:
        """Look up one table by name."""
        return self._by_name.get(name)

    def enum(self, name: str) -> Enumeration | None:
        """Look up one enum by name."""
        for found in self.enums:
            if found.name == name:
                return found
        return None

    def expand(self, uri: str) -> str | None:
        """Turn an IRI the model wrote into a full one, or ``None``.

        A CURIE is expanded through :attr:`prefixes`, and one whose prefix
        the model never declared gives ``None`` — a name that resolves to
        nothing, which is a rule's finding to report, exactly as a
        :class:`Ref` without a target is. A full IRI is returned as it is.
        """
        return expand_iri(uri, self.prefixes)

    @property
    def facts(self) -> tuple[Table, ...]:
        return tuple(t for t in self.tables if t.is_fact)

    @property
    def dimensions(self) -> tuple[Table, ...]:
        return tuple(t for t in self.tables if t.is_dimension)

    @property
    def bridges(self) -> tuple[Table, ...]:
        return tuple(t for t in self.tables if t.is_bridge)


@dataclass(frozen=True)
class Place:
    """A line of a project's file, for a finding about what is written there.

    A table file can be wrong in ways that leave no table to point at, and
    the person who wrote it wants the line either way.
    """

    file: str
    line: int
    #: The keys that lead there, from the top of the file.
    path: tuple[str, ...] = ()
    label: str = ""
    #: The other project it is in, for a line of a file this one only uses.
    origin: str | None = None

    def __str__(self) -> str:
        """Render as ``tables/sale.yaml:12 net_amount``."""
        return f"{self.file}:{self.line} {self.label}".rstrip()


#: What belongs to a table. Every one but a table renders as `Table.name`.
TableElement = Table | Column | Hierarchy | UniqueKey

#: Anything a finding may be about. Each renders the way a reader finds it:
#: a table's parts as `Table.name`, an enum by its name, and its values as
#: `Enum.code` — which is what lets a report say which file a finding
#: belongs to without asking the rule.
Element = TableElement | Enumeration | PermissibleValue | Place


def table_of(element: TableElement) -> Table:
    """Name the table an element belongs to."""
    return element if isinstance(element, Table) else element.table


def origin_of(element: Element) -> str | None:
    """Name the file an element was imported from, or ``None`` if this one.

    A table's parts come from its table's file, and an enum's values from
    the enum's.
    """
    if isinstance(element, Place):
        return element.origin
    if isinstance(element, Enumeration):
        return element.origin
    if isinstance(element, PermissibleValue):
        return element.enum.origin
    return table_of(element).origin
