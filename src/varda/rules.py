"""Conformance rules.

Every rule answers one question: *is this a legal dimensional model?* Not *is
the data correct* — that is a data-quality concern this core does not address
— and not *is this a good model*, which is a review. The distinction matters
because these rules are meant to run in CI on every pull request, and a rule
that produces an argument gets switched off.

A code is public — "V703" is a thing an engineer searches for, puts in a
commit message and grants an exemption against — so renumbering one is a
breaking change to the humans, and it is a change 0.x is still allowed to
make. At 1.0 the numbers freeze; until then a band is worth more than the
stability of any code inside it.

    V0xx  the annotations themselves
    V1xx  roles, and where each one is legal
    V2xx  grain
    V3xx  identity
    V4xx  references between tables
    V5xx  time
    V6xx  hierarchies
    V7xx  measures
    V8xx  physical naming and types

A code names its concern, so `varda rules` comes out grouped and a new rule
has an obvious home. That is the whole reason the bands exist: `V1xx` had
grown to thirty-four rules across ten unrelated topics, and a family that
covers everything tells a reader nothing.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import analysis, bind
from .analysis import ONE_IDENTITY
from .ext import Finding, RuleSet
from .snapshot import (
    FACET_MINIMUM,
    FACETS,
    ORDERED_AGGREGATES,
    VERSIONING_ROLES,
    Additivity,
    ColumnRole,
    HierarchyKind,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from .snapshot import (
        Column,
        Element,
        Enumeration,
        Hierarchy,
        Level,
        Model,
        PermissibleValue,
        Ref,
        Table,
    )
    from .vocabulary import Declared, Target, Vocabulary

    #: What carries annotations: a table and its columns, an enum and its
    #: values.
    Annotated = Table | Column | Enumeration | PermissibleValue

RULES = RuleSet(tag="V")

#: Below this, a grain is a phrase rather than a claim about a row. Crude on
#: purpose: it cannot tell a good grain from a bad one, and pretending
#: otherwise would make V202 an argument instead of a check.
GRAIN_MIN_WORDS = 4

#: One level is a column, not a path: nothing rolls up into anything.
HIERARCHY_MIN_LEVELS = 2

#: Two claims on one physical name is the smallest collision there is.
COLLIDING = 2


# -------------------------------------------------------------------------
# V0xx — the annotations themselves
#
# These are the rules that make the extension mechanism safe. Without
# V001 a misspelled annotation is silently ignored, which means the
# difference between "this constraint is not enforced" and "this
# constraint is enforced" is a typo nobody can see.
# -------------------------------------------------------------------------


def _annotated(
    model: Model,
) -> Iterator[tuple[Element, Target, str, Any]]:
    """Walk every annotation in the model once.

    Yields ``(subject, target, tag, value)``. One shared walk rather than one
    per rule, because the three V0xx rules all need the same traversal and
    three copies of it is three places to forget a new kind of object —
    which is what happened: an enum's annotations and its values' were read
    by LinkML and checked by nothing, so `varda:max_length: oops` on a
    value passed with no finding.
    """
    for subject, target in _subjects(model):
        for tag, value in subject.annotations.items():
            yield subject, target, tag, value


def _shown(value: str | None) -> str:
    """Quote a value from a closed vocabulary the way a message shows it."""
    return "None" if value is None else repr(str(value))


def _declares(element: Annotated, name: str) -> bool:
    """Flag whether an element declares one Varda annotation at all.

    Asked of the annotation rather than the typed field. A value outside its
    enum leaves the field ``None``, and V002 reports it as the wrong value;
    a rule asking whether the annotation is missing must not report it a
    second time as absent.
    """
    return f"varda:{name}" in element.annotations


def _instantiated(
    model: Model,
) -> Iterator[tuple[Element, Target, str]]:
    """Walk every declared ``instantiates``, as ``(subject, target, curie)``.

    Separate from :func:`_annotated` because this reads a LinkML metaslot
    rather than an annotation, and an element may declare one without the
    other.
    """
    for subject, target in _subjects(model):
        for curie in subject.instantiates:
            yield subject, target, curie


@RULES.rule("V001", "error", "Annotations are declared in a profile")
def v001(model: Model) -> Iterator[Finding]:
    vocabulary = model.vocabulary
    known = vocabulary.prefixes
    for subject, target, tag, _ in _annotated(model):
        prefix = tag.split(":", 1)[0] if ":" in tag else ""
        if prefix not in known:
            continue  # V003's business, not this rule's
        if tag in vocabulary.declared(target):
            continue
        where = vocabulary.profile_filename(prefix)
        yield Finding(
            subject,
            f"unknown {target.replace('_', ' ')} annotation {tag!r}; "
            f"declare it in {where} or fix the typo",
        )


@RULES.rule("V005", "error", "A declared metaclass governs what declares it")
def v005(model: Model) -> Iterator[Finding]:
    """LinkML's ``instantiates``, checked against the profile it names.

    A model may say which profile class governs an element — the standard
    way to state a relationship Varda otherwise keeps to itself. Optional,
    because it restates what the annotations already imply. Checked when
    written, because a declaration nobody verifies is worth less than none:
    the two failures are naming a class no active extension declares, and
    naming the wrong one, and the second is the one that reads correctly.
    """
    for subject, target, curie in _instantiated(model):
        governs = model.vocabulary.governs(curie)
        if governs == target:
            continue
        if governs is None:
            yield Finding(
                subject,
                f"instantiates {curie!r}, which no active profile declares "
                f"as an annotation class",
            )
            continue
        yield Finding(
            subject,
            f"instantiates {curie!r}, which governs {_a(governs)} and this "
            f"is {_a(target)}",
        )


def _a(target: Target) -> str:
    """Name a target with its article, as a message reads it."""
    spoken = target.replace("_", " ")
    return f"{'an' if spoken[0] in 'aeiou' else 'a'} {spoken}"


@RULES.rule("V002", "error", "Annotation values come from the declared enum")
def v002(model: Model) -> Iterator[Finding]:
    """Flag an enum annotation's value that its enum does not declare.

    A `multivalued` annotation's list is read value by value, each bad one
    its own finding; a scalar where a list is allowed is one value of it. A
    list where one value is declared is reported as a list, because its
    text is not a value anybody wrote.
    """
    for subject, target, tag, value in _annotated(model):
        enum = model.vocabulary.enum_of(target, tag)
        if enum is None:
            continue
        if isinstance(value, list):
            declared = model.vocabulary.declaration(target, tag)
            if declared is None or not declared.multivalued:
                yield Finding(subject, f"{tag} is a list; it takes one {enum}")
                continue
        allowed = model.vocabulary.permitted(enum)
        items = value if isinstance(value, list) else [value]
        for i, item in enumerate(items):
            if str(item) in allowed:
                continue
            at = f"{tag}[{i}]" if isinstance(value, list) else tag
            yield Finding(
                subject,
                f"{at} is {str(item)!r}, which is not a value of {enum}; "
                f"expected one of {', '.join(allowed)}",
            )


@RULES.rule("V003", "warning", "Annotation prefixes belong to something")
def v003(model: Model) -> Iterator[Finding]:
    """Flag an annotation whose prefix names no active extension.

    A warning rather than an error, and the distinction is the whole point of
    the rule. A model annotated by a team whose extension is not installed
    here is still a legal model — it is simply being read somewhere that
    cannot interpret part of it. Erroring would make models unportable; saying
    nothing would let a typo'd prefix hide a constraint that never applies.
    """
    known = model.vocabulary.prefixes
    declared = model.declared_prefixes
    seen: set[str] = set()
    for subject, _, tag, _ in _annotated(model):
        if ":" not in tag:
            continue
        prefix = tag.split(":", 1)[0]
        if prefix in known or prefix in declared or prefix in seen:
            continue
        seen.add(prefix)
        yield Finding(
            subject,
            f"prefix {prefix!r} names no installed extension; "
            f"annotations under it are not being checked",
        )


@RULES.rule("V004", "error", "Structured annotations use declared fields")
def v004(model: Model) -> Iterator[Finding]:
    """Flag a field name inside a structured annotation that is not declared.

    V001 catches a misspelled annotation *name*, and stops there. One level
    down the same typo is just as silent and reads worse: `levles:` for
    `levels:` was reported as a hierarchy with zero levels, and `colunm:` for
    `column:` as ``level '' is not a column``. Neither message names the
    mistake, and both describe a model nobody wrote.

    Checked against the profile that declares the range, so an extension
    introducing its own structured annotation is checked on the same terms as
    `varda:hierarchies`.
    """
    for subject, target, tag, value in _annotated(model):
        shape = model.vocabulary.shape_of(target, tag)
        if shape is None:
            continue  # a scalar or an enum; V002's business if anything
        prefix = tag.split(":", 1)[0]
        for path, unknown, expected in _stray_fields(
            model.vocabulary, value, shape, prefix
        ):
            yield Finding(
                subject,
                f"{tag}{path} has no field {unknown!r}; "
                f"expected one of {', '.join(expected)}",
            )


def _stray_fields(
    vocabulary: Vocabulary,
    value: Any,
    shape: dict[str, str],
    prefix: str,
    path: str = "",
) -> Iterator[tuple[str, str, list[str]]]:
    """Walk a structured value, yielding every field its range does not name.

    Recurses wherever a declared field's own range is structured, which is
    how a typo inside a hierarchy's `levels` is reached.
    """
    entries = value if isinstance(value, list) else [value]
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue  # a bare level is a string, and legal
        for key, nested in entry.items():
            name = str(key)
            if name not in shape:
                yield path, name, sorted(shape)
                continue
            deeper = vocabulary.shape(prefix, shape[name])
            if deeper:
                yield from _stray_fields(
                    vocabulary, nested, deeper, prefix, f"{path}.{name}"
                )


# --- what a profile declares about a value ---
#
# A profile declares each annotation as a LinkML attribute, with a range,
# `required` and `multivalued`, and LinkML enforces none of it: an
# annotation's value is opaque to the metamodel. V006 and V007 are those
# three, enforced on every active profile's terms. For Varda's own
# vocabulary they add little, because a rule written for the purpose
# already reports most of it with a message that says why; for an
# extension they are the whole of the check, since nothing else reads its
# declarations at all.

#: What a dedicated rule already reports, and is skipped here so that one
#: mistake is one finding. Keyed as `"<target> <tag>"` for an annotation and
#: `"<prefix>:<Class>.<field>"` for a field of a structured one; the value
#: names the rule, and a test provokes each to hold the claim.
REPORTED_ELSEWHERE: dict[str, str] = {
    "table varda:role": "V101",
    "column varda:role": "V102",
    "column varda:max_length": "V803",
    "column varda:precision": "V803",
    "column varda:scale": "V803",
    "varda:Hierarchy.name": "V604",
}


@dataclass(frozen=True)
class _Fault:
    """One way a value breaks its declaration, before it becomes a finding."""

    #: `missing` for V006, `type` for V007.
    kind: str
    #: The key it would have in :data:`REPORTED_ELSEWHERE`.
    key: str
    message: str


def _blank(value: Any) -> bool:
    """Flag a value that says nothing: absent, empty, or only whitespace."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list | Mapping):
        return not value
    return False


def _faults(
    model: Model,
    subject: Annotated,
    target: Target,
) -> Iterator[_Fault]:
    """Walk one element's annotations against what their profiles declare."""
    vocabulary = model.vocabulary
    annotations = subject.annotations
    for tag in vocabulary.required(target):
        if _blank(annotations.get(tag)):
            yield _Fault(
                "missing",
                f"{target} {tag}",
                f"no {tag}; {vocabulary.profile_filename(tag.split(':')[0])} "
                f"requires it on every {target.replace('_', ' ')}",
            )
    for tag, value in annotations.items():
        declared = vocabulary.declaration(target, tag)
        if declared is None or _blank(value):
            continue  # V001's if undeclared; V006's above if required
        walk = _Walk(vocabulary, tag.split(":")[0])
        yield from walk.value(declared, value, tag, f"{target} {tag}")


@dataclass(frozen=True)
class _Walk:
    """One annotation's value, walked against its profile's declarations.

    Every range a structured annotation reaches is declared in the profile
    that declares the annotation, so the prefix is fixed for the walk.
    """

    vocabulary: Vocabulary
    prefix: str

    def value(
        self, declared: Declared, value: Any, where: str, key: str
    ) -> Iterator[_Fault]:
        """Walk one value against its declaration, recursing into structure.

        A scalar where several values are allowed is one of them — `grain:
        order_id` is how a one-column grain is written — so only the
        reverse, a list where one value is declared, is a fault.
        """
        if declared.kind == "enum":
            # V002 reads an annotation's own value against its enum. A field
            # of a structured one reaches no other rule, so it is read here.
            if where != key.partition(" ")[2]:
                yield from self.member(declared, value, where, key)
            return
        if isinstance(value, list) and not declared.multivalued:
            yield _Fault(
                "type",
                key,
                f"{where} is a list; it takes one {declared.range}",
            )
            return
        items = value if isinstance(value, list) else [value]
        for i, item in enumerate(items):
            at = f"{where}[{i}]" if isinstance(value, list) else where
            if declared.kind == "class":
                yield from self.entry(declared, item, at)
                continue
            problem = _type_problem(declared, item)
            if problem is not None:
                yield _Fault("type", key, f"{at} {problem}")

    def member(
        self, declared: Declared, value: Any, where: str, key: str
    ) -> Iterator[_Fault]:
        """Read a structured field's value against the enum it ranges over."""
        allowed = self.vocabulary.permitted(declared.range)
        items = value if isinstance(value, list) else [value]
        for item in items:
            if str(item) in allowed:
                continue
            yield _Fault(
                "type",
                key,
                f"{where} is {str(item)!r}, which is not a value of "
                f"{declared.range}; expected one of {', '.join(allowed)}",
            )

    def entry(self, declared: Declared, item: Any, at: str) -> Iterator[_Fault]:
        """Walk one entry of a structured annotation, field by field."""
        cls = declared.range
        fields = self.vocabulary.fields(self.prefix, cls)
        if not isinstance(item, Mapping):
            short = self.vocabulary.shorthand(self.prefix, cls)
            if short is None:
                yield _Fault(
                    "type",
                    f"{self.prefix}:{cls}",
                    f"{at} is {item!r}; a {cls} is written as a mapping "
                    f"of {', '.join(sorted(fields))}",
                )
                return
            item = {short: item}
        for name, field in fields.items():
            nested = item.get(name)
            key = f"{self.prefix}:{cls}.{name}"
            if not _blank(nested):
                yield from self.value(field, nested, f"{at}.{name}", key)
            elif field.required:
                yield _Fault(
                    "missing",
                    key,
                    f"{at} has no {name!r}; every {cls} needs one",
                )


#: The `linkml:types` a value is checked against, and how each is read.
#: Every other type — `string`, `date`, `uri` — takes any scalar, because
#: what YAML made of `2024-01-01` or `yes` is the parser's reading and not
#: something the model got wrong. Text is accepted where it spells the
#: value, as V803 accepts it, since a schema that has been through a JSON
#: round trip carries every annotation as a string.
_WHOLE = re.compile(r"[+-]?\d+")
_NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")


def _type_problem(declared: Declared, item: Any) -> str | None:
    """Say what is wrong with one scalar for its declared type, if anything."""
    if isinstance(item, Mapping):
        return f"is a mapping; it takes a {declared.range}"
    if isinstance(item, list):
        return f"is a list inside a list; it takes a {declared.range}"
    text = str(item).strip()
    base = declared.base
    if base == "integer":
        if isinstance(item, bool) or not _WHOLE.fullmatch(text):
            return f"is {item!r}, which is not a whole number"
    elif base == "boolean":
        if not isinstance(item, bool) and text.lower() not in {
            "true",
            "false",
        }:
            return f"is {item!r}, which is not true or false"
    elif base in {"float", "double", "decimal"} and (
        isinstance(item, bool) or not _NUMBER.fullmatch(text)
    ):
        return f"is {item!r}, which is not a number"
    return None


def _subjects(model: Model) -> Iterator[tuple[Annotated, Target]]:
    """Walk everything that carries annotations, with the target it is.

    Every table and its columns, then every enum the model reads and its
    values — an imported one too, as an imported table is, so that
    `--skip-imported` is what leaves its findings out and not this walk.
    """
    for table in model.tables:
        yield table, "table"
        for column in table.columns:
            yield column, "column"
    for enum in model.enums:
        yield enum, "enum"
        for value in enum.values:
            yield value, "permissible_value"


@RULES.rule("V006", "error", "Required annotations are present")
def v006(model: Model) -> Iterator[Finding]:
    """Flag an annotation, or a field of one, that a profile requires.

    An extension declaring `cost_center` as `required: true` had to write a
    rule saying so as well, and one that did not was a declaration nobody
    enforced. Where Varda has a rule of its own for the case — every table
    and column declares a role — that rule reports it instead.
    """
    for subject, target in _subjects(model):
        for fault in _faults(model, subject, target):
            if fault.kind == "missing" and fault.key not in REPORTED_ELSEWHERE:
                yield Finding(subject, fault.message)


@RULES.rule("V007", "error", "Annotation values have the declared type")
def v007(model: Model) -> Iterator[Finding]:
    """Flag a value its profile's range or `multivalued` does not admit.

    `retention_days: thirty` reached an extension's rule as text where it
    declared an integer, `grain_statement: [a, b]` was printed as a Python
    list, and a hierarchy written as a bare name was dropped without a word.
    Enum values are V002's and the type facets V803's.
    """
    for subject, target in _subjects(model):
        for fault in _faults(model, subject, target):
            if fault.kind == "type" and fault.key not in REPORTED_ELSEWHERE:
                yield Finding(subject, fault.message)


# -------------------------------------------------------------------------
# V1xx — roles, and where each one is legal
#
# What a table is, what a column is, and the placements that make no
# sense. Every other family reads the roles these establish.
# -------------------------------------------------------------------------


@RULES.rule("V101", "error", "Every table declares a role")
def v101(model: Model) -> Iterator[Finding]:
    for table in model.tables:
        if not _declares(table, "role"):
            yield Finding(
                table,
                "no varda:role; every annotated class must declare "
                "FACT, DIMENSION or BRIDGE",
            )


@RULES.rule("V102", "error", "Every column declares a role")
def v102(model: Model) -> Iterator[Finding]:
    for table in model.tables:
        for column in table.columns:
            if not _declares(column, "role") and not _declares(
                column, "references"
            ):
                yield Finding(
                    column,
                    "no varda:role; a column with no declared role is one "
                    "no generator can place",
                )


@RULES.rule("V103", "error", "Roles sit on the right kind of table")
def v103(model: Model) -> Iterator[Finding]:
    misplaced: dict[str, tuple[str, ...]] = {
        "SURROGATE_KEY": ("DIMENSION",),
        "NATURAL_KEY": ("DIMENSION",),
        "DURABLE_KEY": ("DIMENSION",),
        "DEGENERATE_DIMENSION": ("FACT",),
        # Versioning columns describe a dimension row's history. A fact
        # records events that already happened and does not revise them, so
        # a version period on one is either a misunderstanding or an attempt
        # at bitemporality, which this core does not model.
        **dict.fromkeys(VERSIONING_ROLES, ("DIMENSION",)),
    }
    for table in model.tables:
        if table.role is None:
            continue  # V101 already said so
        for column in table.columns:
            allowed = misplaced.get(column.role or "")
            if allowed is None or table.role in allowed:
                continue
            yield Finding(
                column,
                f"role {str(column.role)!r} is only legal on a "
                f"{' or '.join(allowed)}, and {table.name} is a "
                f"{table.role}",
            )


@RULES.rule("V104", "error", "Table annotations sit on the right role")
def v104(model: Model) -> Iterator[Finding]:
    """Flag a table annotation on a kind of table it does not describe.

    `varda:fact_type` is the temporal shape of a fact; `varda:scd` is how a
    dimension answers a change. Neither means anything on the other kind of
    table, and neither is inert when misplaced: generators read both, so an
    `scd` on a fact emits DDL commented as keeping history the fact does not
    keep.

    V103 is this check for column roles. This is the same one a level up.
    """
    misplaced = {
        "fact_type": ("FACT",),
        "scd": ("DIMENSION",),
        "default_additivity": ("FACT", "BRIDGE"),
    }
    for table in model.tables:
        if table.role is None:
            continue  # V101 already said so
        for key, allowed in sorted(misplaced.items()):
            if not _declares(table, key) or table.role in allowed:
                continue
            yield Finding(
                table,
                f"varda:{key} describes a {' or '.join(allowed)}, and "
                f"{table.name} is a {table.role}",
            )


# -------------------------------------------------------------------------
# V2xx — grain
#
# What one row of a table is. Declared twice, as a column set a
# validator can test and a sentence it cannot.
# -------------------------------------------------------------------------


@RULES.rule("V201", "error", "Every fact declares its grain")
def v201(model: Model) -> Iterator[Finding]:
    """Flag a fact whose row identity is undeclared.

    An error rather than a warning, on the same reasoning that makes
    additivity required: a fact whose grain is unknown is one whose measures
    cannot be safely aggregated through any join, so accepting it silently
    postpones the failure to whoever queries it.
    """
    for table in model.facts:
        if not table.grain:
            yield Finding(
                table,
                "no varda:grain; name the columns at which rows are unique",
            )


@RULES.rule("V202", "warning", "Grain is stated as a sentence")
def v202(model: Model) -> Iterator[Finding]:
    """Flag a missing or too-short grain sentence.

    The length threshold is crude on purpose. It cannot tell a good sentence
    from a bad one, and pretending otherwise would make this an argument
    rather than a check. What it can catch is `grain_statement: daily` — a
    word where a sentence belongs, which is the form the failure almost
    always takes.
    """
    for table in model.facts:
        statement = (table.grain_statement or "").strip()
        if not statement:
            yield Finding(
                table,
                "no varda:grain_statement; say what one row is, "
                'conventionally "one row per ..."',
            )
        elif len(statement.split()) < GRAIN_MIN_WORDS:
            yield Finding(
                table,
                f"grain statement {statement!r} is a phrase, not a "
                f'sentence; conventionally "one row per ..."',
            )


@RULES.rule("V203", "error", "Grain columns are real and distinct")
def v203(model: Model) -> Iterator[Finding]:
    """Flag a grain naming a column the table lacks, or naming one twice.

    Both failures are silent by construction, in the same way V703's is. An
    unknown name is a claim about row identity that can never be checked
    against anything and looks exactly like one that can — and because the
    generator resolves the grain to columns it can find, the emitted
    constraint quietly covers *fewer* columns than were declared, which
    rejects legitimate rows and reads like broken source data.

    A repeated name is the same mistake wearing a different hat: it adds
    nothing to the constraint and means the modeler listed something twice
    without noticing.

    Checked on any table that declares a grain rather than on facts alone.
    Requiring one is a fact's business — V201 — but a grain that is wrong is
    wrong wherever it appears, and `examples/retail.yaml` puts one on a
    bridge.
    """
    for table in model.tables:
        have = {c.name for c in table.columns}
        seen: set[str] = set()
        for name in (ref.name for ref in table.grain):
            if name in _structured_grain(table):
                continue  # V007: an entry that is not a name at all
            if name not in have:
                yield Finding(
                    table,
                    f"varda:grain names {name!r}, which is not a column "
                    f"of this table",
                )
            elif name in seen:
                yield Finding(
                    table,
                    f"varda:grain names {name!r} twice; a column can only "
                    f"identify a row once",
                )
            seen.add(name)


def _structured_grain(table: Table) -> frozenset[str]:
    """Name the grain entries written as a mapping or list, as read.

    The snapshot reads every grain entry as the text of what was written,
    so `{a: b}` arrives as a name nobody wrote. V007 reports the entry as
    the wrong shape; reporting it again as an unknown column would describe
    a model nobody wrote.
    """
    raw = table.annotations.get("varda:grain")
    entries = raw if isinstance(raw, list) else [raw]
    return frozenset(str(e) for e in entries if isinstance(e, Mapping | list))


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
                    f"role {_shown(column.role)} cannot be part of a grain; "
                    f"a grain is composed of foreign keys and degenerate "
                    f"dimensions",
                )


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
                "in the grain and not required; SQL counts NULLs as "
                "distinct, so the grain's uniqueness does not hold for a "
                "row that has none",
            )


# -------------------------------------------------------------------------
# V3xx — identity
#
# What makes two rows the same thing: the surrogate key facts join to,
# the natural key a loader matches on, and the uniqueness a model
# declares for itself.
# -------------------------------------------------------------------------


@RULES.rule("V301", "error", "Every dimension has exactly one surrogate key")
def v301(model: Model) -> Iterator[Finding]:
    for table in model.dimensions:
        keys = table.surrogate_keys
        if len(keys) == 1:
            continue
        found = ", ".join(c.name for c in keys) or "none"
        yield Finding(
            table,
            f"a dimension needs exactly one SURROGATE_KEY column; "
            f"found {len(keys)} ({found})",
        )


@RULES.rule("V302", "error", "Every dimension has a natural key")
def v302(model: Model) -> Iterator[Finding]:
    """Flag a dimension with no business identity.

    Without a natural key there is nothing for a loader to match on, so every
    load either creates duplicate rows or has the matching rule written
    somewhere the model cannot see.
    """
    for table in model.dimensions:
        if not table.natural_keys:
            yield Finding(
                table,
                "no NATURAL_KEY column; nothing here says what makes two "
                "source rows the same business entity",
            )


@RULES.rule("V303", "error", "Unique keys name real columns")
def v303(model: Model) -> Iterator[Finding]:
    """Flag a ``unique_keys`` entry naming a column the table does not have.

    LinkML accepts one without complaint — a key over a misspelled slot
    loads clean and constrains nothing — so this is the only thing standing
    between a declared uniqueness claim and no constraint at all.
    """
    for table in model.tables:
        for unique in table.unique_keys:
            have = {c.name for c in unique.columns}
            for name in (ref.name for ref in unique.declared):
                if name in have:
                    continue
                yield Finding(
                    unique,
                    f"unique key names {name!r}, which is not a column of "
                    f"{table.name}",
                )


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

    Only where a table declares its own ``unique_keys``, because a declared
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
                "a natural key in none of this table's unique keys; the "
                "identity a loader matches on is not enforced",
            )
        for column in table.durable_keys:
            if column in covered:
                continue
            yield Finding(
                column,
                "a durable key in none of this table's unique keys; nothing "
                "stops two entities sharing it, and every fact reaching "
                "this table by it then reaches both",
            )


@RULES.rule(
    "V306", "error", "A dimension with several natural keys declares them"
)
def v306(model: Model) -> Iterator[Finding]:
    """Flag several natural keys with no ``unique_keys`` to disambiguate them.

    Two columns marked NATURAL_KEY mean one of two things, and a role cannot
    say which. Either they are one compound identity — a store known by its
    chain code and its store number — or they are two alternative ones, a
    product carrying a barcode from one source and a supplier's part number
    from the other. The two want opposite constraints: `UNIQUE (a, b)` for
    the first, `UNIQUE (a)` and `UNIQUE (b)` for the second.

    Varda used to pick the first, silently, for both. On a table that meant
    the second that constraint is weaker than either key alone — two rows may
    share a barcode as long as their part numbers differ — and a NULL on
    either side leaves the row unconstrained altogether, which is the normal
    state of a table loaded from two sources that each fill one column. The
    model passed `--strict` with nothing to say.

    An error rather than a warning because both silent outcomes are wrong:
    the merged constraint enforces something nobody meant, and deriving
    nothing leaves a dimension whose identity the database does not hold.
    The model has to say which, and `unique_keys` is where LinkML already
    says it.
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
            f"{len(keys)} natural keys ({named}) and no unique_keys; one "
            f"compound identity and several alternative ones need different "
            f"constraints, and a role cannot tell them apart",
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
            "the only natural key here, and not required; SQL counts NULLs "
            "as distinct, so the uniqueness over it does not hold for a row "
            "that has none",
        )


@RULES.rule("V308", "error", "A dimension has at most one durable key")
def v308(model: Model) -> Iterator[Finding]:
    """Flag a dimension naming two columns its durable key.

    The durable key is the one identity of an entity that outlives every
    change to it, and a reference with ``varda:lands_on: DURABLE_KEY`` has
    to know which column that is. Two are two answers to the question, and
    a reference resolving to the first by declaration order is a join
    decided by where a slot was written.
    """
    for table in model.dimensions:
        keys = table.durable_keys
        if len(keys) <= ONE_IDENTITY:
            continue
        named = ", ".join(c.name for c in keys)
        yield Finding(
            table,
            f"{len(keys)} columns claim role 'DURABLE_KEY' ({named}); an "
            f"entity has one identity that outlives its versions",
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
                "a durable key that is not required; a version with none "
                "belongs to no entity, and nothing reaching the dimension "
                "by its durable key finds it",
            )


# -------------------------------------------------------------------------
# V4xx — references between tables
#
# Foreign keys and what they may point at. A star becomes a normalized
# schema one wrong reference at a time.
# -------------------------------------------------------------------------


@RULES.rule("V401", "error", "Every fact has at least one foreign key")
def v401(model: Model) -> Iterator[Finding]:
    for table in model.facts:
        if not table.foreign_keys:
            yield Finding(
                table,
                "no FOREIGN_KEY column; a fact with no dimensions cannot "
                "be sliced by anything",
            )


@RULES.rule("V402", "error", "Every foreign key names its target")
def v402(model: Model) -> Iterator[Finding]:
    for table in model.tables:
        for column in table.foreign_keys:
            if column.references is None or not column.references.name:
                yield Finding(
                    column,
                    "FOREIGN_KEY with no varda:references; name the class "
                    "it points at",
                )


@RULES.rule("V403", "error", "Foreign key targets exist")
def v403(model: Model) -> Iterator[Finding]:
    for table in model.tables:
        for column in table.foreign_keys:
            ref = column.references
            if ref is None or not ref.name or ref.target is not None:
                continue
            target = ref.name
            yield Finding(
                column,
                f"references {target!r}, which is not a table in this model",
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
                f"references {target.name!r}, which is a fact; foreign keys "
                f"point at dimensions or bridges",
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
            "no FOREIGN_KEY column; a bridge resolves a many-to-many, and "
            "one that references nothing resolves nothing",
        )


@RULES.rule("V406", "error", "A foreign key lands on a key")
def v406(model: Model) -> Iterator[Finding]:
    """Flag a foreign key naming a table with no surrogate key to join to.

    A bridge is the case. V404 lets a foreign key name one and V103 keeps a
    surrogate key off it, so the reference resolves to a table with nothing
    to land on. Every generator then drops it — no `FOREIGN KEY`, no orphan
    check, no reference in the SQLAlchemy module — and the model passed
    `--strict` stating a join that nothing enforces and nothing tests. A
    check that passes for output that does not say what the model says is
    the failure V804 exists to refuse.

    Reported for bridges only. A dimension with no surrogate key is V301's,
    and a role that is missing is V101's.
    """
    for table in model.tables:
        for column in table.foreign_keys:
            ref = column.references
            target = ref.target if ref is not None else None
            if target is None or not target.is_bridge:
                continue
            if analysis.reference(column) is not None:
                continue  # a bridge carrying a key anyway; V103 reports it
            yield Finding(
                column,
                f"references {target.name!r}, a BRIDGE, which has no "
                f"surrogate key to land on; no FOREIGN KEY or orphan check "
                f"can be generated for it",
            )


@RULES.rule("V407", "error", "A foreign key has the type of its target key")
def v407(model: Model) -> Iterator[Finding]:
    """Flag a foreign key stored as a different type from the key it names.

    A foreign key holds the value of the key it points at, so the two store
    one type or the reference is between things that cannot be equal. LinkML
    does not compare them and neither did anything here: a `string` key
    referencing an `integer` one passed `--strict` and generated DDL that
    DuckDB refuses to create.

    Compared by what each column stores, through its type chain, rather than
    by the range as written. A schema's own ``key: {typeof: integer}``
    references an `integer` key cleanly, because both are integers; a
    `string` column referencing a `uuid` key does not, although `uuid` is
    declared in terms of `string`, because one is a `UUID` and the other a
    `VARCHAR`. See :data:`varda.analysis.STORAGE`.
    """
    for table in model.tables:
        for column in table.foreign_keys:
            found = analysis.reference(column)
            if found is None:
                continue  # V402, V403, V301 or V406 reports why
            mine = analysis.storage(column)
            theirs = analysis.storage(found.key)
            if mine is None or theirs is None or mine == theirs:
                continue  # a range naming nothing is V804's
            yield Finding(
                column,
                f"range {column.range!r} references {found.key}, whose "
                f"range is {found.key.range!r}; a foreign key holds the "
                f"value of the key it points at, so declare it with the "
                f"same range",
            )


@RULES.rule("V410", "error", "Only a foreign key references a table")
def v410(model: Model) -> Iterator[Finding]:
    """Flag `varda:references` on a column whose role is not a foreign key.

    It used to pass. The module's ``info`` then said the column joins the
    table, while the DDL declared no key and the assertions checked none:
    half a foreign key, and nobody told. With this refused, a target means
    a foreign key, which is why a column naming one may leave its role off.
    """
    for table in model.tables:
        for column in table.columns:
            role = column.role
            if (
                not _declares(column, "references")
                or role is None  # V002: a role outside its enum
                or role == ColumnRole.FOREIGN_KEY
            ):
                continue
            yield Finding(
                column,
                f"varda:references on a column whose role is {role}; only "
                "a FOREIGN_KEY references another table. Drop the role to "
                "make this one, or the reference if it is not",
            )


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
    """
    for table in model.facts:
        grain = set(table.grain_columns)
        for column in table.foreign_keys:
            if column.required or column in grain:
                continue
            yield Finding(
                column,
                "a fact foreign key that is not required; a row with none "
                "drops out of every inner join to its dimension, so a total "
                "depends on which dimension it is sliced by. Point it at an "
                "unknown-member row instead",
            )


@RULES.rule("V409", "error", "A foreign key lands on a key its target has")
def v409(model: Model) -> Iterator[Finding]:
    """Flag ``varda:lands_on`` that names no key a reference can reach.

    On a column that is not a foreign key it says where a reference lands
    on a column that makes none. On a foreign key whose target has no
    durable key it names a key that is not there, and every generator would
    drop the reference, the orphan check with it — a stated join that
    nothing enforces and nothing tests, which is what V406 refuses for a
    bridge.

    A target that is not a dimension is V403's, V404's or V406's to report.
    """
    for table in model.tables:
        for column in table.columns:
            if column.lands_on is None:
                continue
            if column.role != "FOREIGN_KEY":
                what = column.role or "column with no role"
                yield Finding(
                    column,
                    f"varda:lands_on on a {what}; it says which key of its "
                    "target a FOREIGN_KEY holds",
                )
                continue
            ref = column.references
            target = ref.target if ref is not None else None
            if target is None or not target.is_dimension:
                continue
            if column.lands_on == "DURABLE_KEY" and not target.durable_keys:
                yield Finding(
                    column,
                    f"lands on the durable key of {target.name}, which has "
                    f"no DURABLE_KEY column; no reference or orphan check "
                    f"can be generated for it",
                )


# -------------------------------------------------------------------------
# V5xx — time
#
# How a table behaves as the data behind it changes: a fact's temporal
# shape, and a dimension's answer to a source that has been updated.
# -------------------------------------------------------------------------


@RULES.rule("V501", "warning", "Every fact declares its temporal shape")
def v501(model: Model) -> Iterator[Finding]:
    for table in model.facts:
        if not _declares(table, "fact_type"):
            yield Finding(
                table,
                "no varda:fact_type; loaders and generators cannot tell an "
                "insert-only table from one updated in place",
            )


@RULES.rule("V502", "warning", "Slowly-changing type is declared")
def v502(model: Model) -> Iterator[Finding]:
    """Flag a dimension that does not say what happens when a value changes.

    A warning rather than an error because a great many dimensions are
    genuinely type 1 and saying so feels like ceremony. It stays a rule
    because "we never decided" and "we decided overwrite" look identical in
    the model and cost very differently two years later.
    """
    for table in model.dimensions:
        if not _declares(table, "scd"):
            yield Finding(
                table,
                "no varda:scd; nothing here says whether history is kept",
            )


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
            continue  # V502 handles the missing case
        for column in table.versioning:
            yield Finding(
                column,
                f"role {str(column.role)!r} versions a row, but "
                f"{table.name} is {table.scd}, which keeps no versions",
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
                "varda:role: VERSION_END with no VERSION_START; an end "
                "bounds nothing on its own",
            )


@RULES.rule("V505", "error", "At most one column per versioning role")
def v505(model: Model) -> Iterator[Finding]:
    """Flag a repeated versioning role on one table.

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
                    f"{len(names)} columns claim role {role!r} "
                    f"({', '.join(sorted(names))}); at most one may",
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

    A start instant and a counter discriminate; `IS_CURRENT` does not. It is
    true of exactly one version, so a key carrying it permits every superseded
    row to repeat — the constraint would be there and mean nothing. All three
    strategies Varda documents pair the flag with a start for this reason.
    """
    for table in model.dimensions:
        marks = (*table.version_starts, *table.version_numbers)
        if table.scd == "TYPE_2" and not marks:
            yield Finding(
                table,
                "TYPE_2 but no VERSION_START or VERSION_NUMBER; nothing "
                "tells one version from another, so no uniqueness can be "
                "generated (IS_CURRENT alone cannot: it marks one row)",
            )


@RULES.rule(
    "V507", "error", "A previous value names another attribute of its table"
)
def v507(model: Model) -> Iterator[Finding]:
    """Flag ``varda:previous_of`` naming nothing a previous value can be of.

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
        what = column.role or "column with no role"
        return (
            f"varda:previous_of on a {what}; a previous value is an ATTRIBUTE"
        )
    if target is None:
        return (
            f"previous_of names {name!r}, which is not a column of {table.name}"
        )
    if target is column:
        return "previous_of names this column itself"
    if target.role != "ATTRIBUTE":
        what = target.role or "column with no role"
        return (
            f"previous_of names {name!r}, a {what}; only an attribute "
            "changes in place"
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
                    f"range {column.range!r} holds the previous value of "
                    f"{current.name}, whose range is {current.range!r}; "
                    f"declare it with the same range",
                )
                continue
            wide, narrow = current.max_length, column.max_length
            if wide is not None and narrow is not None and narrow < wide:
                yield Finding(
                    column,
                    f"max_length {narrow} holds the previous value of "
                    f"{current.name}, whose max_length is {wide}; the "
                    f"longest values would be cut on the first change",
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
                    f"varda:previous_of on a {table.role}, whose rows are "
                    f"not revised; a previous value belongs to a dimension",
                )
            elif table.scd == "TYPE_0":
                yield Finding(
                    column,
                    f"varda:previous_of on {table.name}, which is TYPE_0 "
                    f"and keeps every original value; nothing here has a "
                    f"previous one",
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


@RULES.rule("V601", "error", "Hierarchy levels name real columns")
def v601(model: Model) -> Iterator[Finding]:
    """Flag a level naming a column that does not exist.

    The same check V203 makes of the grain, extended to the reference form.
    A level that names nothing is silently dropped by every generator, so the
    path a reader is offered is shorter than the one the model claims.

    ``country_key.country_name`` has three ways to be wrong and each gets its
    own message, because "not a column" would send a reader looking in the
    wrong table.
    """
    for table in model.tables:
        for hierarchy in table.hierarchies:
            for level in hierarchy.levels:
                if not level.spec.strip():
                    continue  # V006: a level naming no column at all
                message = _level_fault(table, level)
                if message is None:
                    continue
                yield Finding(hierarchy, message)


def _level_fault(table: Table, level: Level) -> str | None:
    """Name what is wrong with one level, or ``None`` when it resolves."""
    if level.is_reference:
        return _reference_fault(table, level)
    if level.column is None:
        return f"level {level.spec!r} is not a column of {table.name}"
    return None


def _reference_fault(table: Table, level: Level) -> str | None:
    """Name what is wrong with a level reaching through a foreign key."""
    near, _, far = level.spec.partition(".")
    if level.via is None:
        return (
            f"level {level.spec!r} reaches through {near!r}, "
            f"which is not a column of {table.name}"
        )
    if level.via.role != "FOREIGN_KEY":
        return (
            f"level {level.spec!r} reaches through {near!r}, which is a "
            f"{level.via.role or 'column with no role'}; only a FOREIGN_KEY "
            "leads to another table"
        )
    if level.via.references is None or not level.via.references.name:
        return (
            f"level {level.spec!r} reaches through {near!r}, which names no "
            "target; see V402"
        )
    if level.column is None:
        return (
            f"level {level.spec!r} names {far!r}, which is not a column of "
            f"{level.via.references}"
        )
    return None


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
                        f"level {level!r} appears more than once",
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
                continue  # another kind has no levels; V608 says if it does
            if len(hierarchy.levels) >= HIERARCHY_MIN_LEVELS:
                continue
            yield Finding(
                hierarchy,
                f"{len(hierarchy.levels)} level(s); a hierarchy needs at "
                "least two, coarsest first",
            )


@RULES.rule("V604", "error", "Hierarchy names are unique within a table")
def v604(model: Model) -> Iterator[Finding]:
    """Flag two hierarchies on one table sharing a name.

    A dimension carrying several paths is the normal case — a date dimension
    has a calendar path and a week path — and the name is the only thing
    telling a reader which one they are drilling. Two of them answering to
    the same name makes the choice unresolvable.
    """
    for table in model.tables:
        seen = set()
        for hierarchy in table.hierarchies:
            if not hierarchy.name:
                yield Finding(
                    table,
                    "a hierarchy with no name; every path needs one",
                )
                continue
            if hierarchy.name in seen:
                yield Finding(
                    table,
                    f"two hierarchies named {hierarchy.name!r}",
                )
            seen.add(hierarchy.name)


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
                        f"level {level.spec!r} is a foreign key, which reads "
                        f"as an integer; name what it points at instead — "
                        f"{level.spec}.<column of {target}>"
                    )
                else:
                    message = (
                        f"level {level.spec!r} is named by a {column.role}, "
                        "which a reader cannot drill; a level is an "
                        "ATTRIBUTE or a NATURAL_KEY"
                    )
                yield Finding(hierarchy, message)


@RULES.rule("V606", "error", "Hierarchies belong to dimensions")
def v606(model: Model) -> Iterator[Finding]:
    """Flag a hierarchy on a fact or a bridge.

    A drill path describes descriptive context, which is what a dimension
    is. A fact is drilled *through* its dimensions, and a bridge exists to
    resolve a many-to-many rather than to be navigated.

    V104 is this check for the other table annotations.
    """
    for table in model.tables:
        if table.role is None or table.is_dimension:
            continue  # V101 reports a missing role
        if not table.hierarchies:
            continue
        yield Finding(
            table,
            f"varda:hierarchies describes a DIMENSION, and {table.name} "
            f"is a {table.role}",
        )


#: The column roles that cannot identify a level's members. A measure is a
#: quantity rather than an identity, and a versioning column separates
#: versions of one member rather than one member from another. Every other
#: role identifies something: keys obviously, and an attribute whenever the
#: modeler says it does.
_NOT_A_KEY = frozenset({"MEASURE"}) | VERSIONING_ROLES


def _key_owner(table: Table, level: Level) -> str:
    """Name the table a level's declared key must be a column of.

    The one the level's column came from. `column` and `key` describe one
    level, so a level written `country_key.country_name` is named and
    identified by DimCountry, and reporting DimCity would send a reader to
    look for the key where it was never meant to be.
    """
    via = level.via
    if level.is_reference and via is not None and via.references is not None:
        return via.references.name or table.name
    return table.name


@RULES.rule("V607", "error", "A declared level key identifies")
def v607(model: Model) -> Iterator[Finding]:
    """Flag a level key naming a column that cannot identify one.

    The key answers "which member", where the level's column answers "what
    is it called". A key column that does not exist identifies nothing, and
    one holding a measure or a version marker identifies the wrong thing.

    A key is looked for in whichever table supplied the level's column, so a
    level reached through a foreign key is keyed in the dimension it names
    rather than in the near table.

    Whether the columns are jointly unique is not checked, for the same
    reason the grain sentence is not: it is a claim about data.
    """
    for table in model.tables:
        for hierarchy in table.hierarchies:
            for level in hierarchy.levels:
                if level.key is None:
                    continue
                name = level.key.name
                column = level.key.target
                if column is None:
                    yield Finding(
                        hierarchy,
                        f"level {level.spec!r} is keyed on {name!r}, "
                        f"which is not a column of {_key_owner(table, level)}",
                    )
                elif column.role in _NOT_A_KEY:
                    yield Finding(
                        hierarchy,
                        f"level {level.spec!r} is keyed on {name!r}, "
                        f"which is a {column.role} and identifies no member",
                    )


#: The fields each kind of hierarchy uses beyond its name and description,
#: and of those the ones it cannot do without. `levels` is V603's to ask
#: for, which says how many.
_USES: dict[HierarchyKind, frozenset[str]] = {
    HierarchyKind.LEVELS: frozenset({"levels", "strict", "complete"}),
    HierarchyKind.PARENT_CHILD: frozenset({"parent"}),
    HierarchyKind.BRIDGED: frozenset(
        {"bridge", "ancestor", "descendant", "depth"}
    ),
}
_NEEDS: dict[HierarchyKind, tuple[str, ...]] = {
    HierarchyKind.LEVELS: (),
    HierarchyKind.PARENT_CHILD: ("parent",),
    HierarchyKind.BRIDGED: ("bridge", "ancestor", "descendant"),
}
_SHARED = frozenset({"name", "description", "kind"})


@RULES.rule("V608", "error", "A hierarchy carries the fields its kind uses")
def v608(model: Model) -> Iterator[Finding]:
    """Flag a hierarchy missing what its kind needs, or holding another's.

    Each kind is read through its own fields and no other's, so a field
    written for the wrong kind reaches no rule and no generator: a
    parent-child path carrying `levels` would pass with drill steps nobody
    drills, and `strict` on a bridge would claim something nothing checks.
    A kind that is not one is V007's.
    """
    for table in model.tables:
        for hierarchy in table.hierarchies:
            kind = hierarchy.kind
            if kind is None:
                continue
            for field in _NEEDS[kind]:
                if field not in hierarchy.written:
                    yield Finding(
                        hierarchy,
                        f"a {kind} hierarchy with no {field}; it says which "
                        f"column holds the tree",
                    )
            stray = sorted(hierarchy.written - _SHARED - _USES[kind])
            if stray:
                yield Finding(
                    hierarchy,
                    f"{', '.join(stray)} on a {kind} hierarchy, which uses "
                    f"{', '.join(sorted(_USES[kind]))}",
                )


def _into(ref: Ref[Column] | None, home: Table, what: str) -> str | None:
    """Say why a field does not name a foreign key into ``home``, if not."""
    if ref is None:
        return None  # V608 reports it
    column = ref.target
    if column is None:
        return f"{what} names {ref.name!r}, which is not a column there"
    if column.role != "FOREIGN_KEY":
        role = column.role or "column with no role"
        return (
            f"{what} names {ref.name!r}, a {role}; it must be a FOREIGN_KEY "
            f"into {home.name}"
        )
    target = column.references.target if column.references else None
    if target is not home:
        named = column.references.name if column.references else "nothing"
        return (
            f"{what} names {ref.name!r}, which references {named}; it must "
            f"reference {home.name}, the table the hierarchy is on"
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

    The bridge must be a BRIDGE, and its ancestor and descendant two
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
        return  # V608 reports it
    if bridge is None or not bridge.is_bridge:
        what = "nothing" if bridge is None else f"a {bridge.role}"
        yield f"bridge names {ref.name!r}, {what}; it must be a BRIDGE"
        return
    for field, part in (
        ("ancestor", hierarchy.ancestor),
        ("descendant", hierarchy.descendant),
    ):
        problem = _into(part, table, field)
        if problem is not None:
            yield problem
    up, down = hierarchy.ancestor, hierarchy.descendant
    same = up is not None and down is not None and up.target is down.target
    if same and up is not None and up.target is not None:
        yield "ancestor and descendant name one column; they are two"
    depth = hierarchy.depth
    if depth is None:
        return
    if depth.target is None:
        yield (
            f"depth names {depth.name!r}, which is not a column of "
            f"{bridge.name}"
        )
    elif analysis.storage(depth.target) != "integer":
        yield (
            f"depth names {depth.name!r}, whose range is "
            f"{depth.target.range!r}; a depth is a whole number of steps"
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


@RULES.rule("V701", "error", "Every measure declares its additivity")
def v701(model: Model) -> Iterator[Finding]:
    for table in model.tables:
        for column in table.measures:
            if column.additivity is None and not _declares(
                column, "additivity"
            ):
                yield Finding(
                    column,
                    "no varda:additivity; a measure nobody has classified "
                    "will be summed by someone",
                )


@RULES.rule("V702", "error", "Semi-additive measures name their exception")
def v702(model: Model) -> Iterator[Finding]:
    for table in model.tables:
        for column in table.measures:
            if column.additivity != "SEMI_ADDITIVE":
                continue
            if any(ref.name for ref in column.semi_additive_keys):
                continue
            yield Finding(
                column,
                "SEMI_ADDITIVE with no varda:semi_additive_over; name the "
                "foreign key it may not be summed across",
            )


@RULES.rule("V703", "error", "The semi-additive exception is a real key")
def v703(model: Model) -> Iterator[Finding]:
    """Flag a semi-additive exception naming a column the fact does not have.

    The failure this catches is silent by construction: a constraint that
    names a non-existent dimension is a constraint that never fires, and it
    looks exactly like one that does.
    """
    for table in model.tables:
        keys = {c.name for c in table.foreign_keys}
        found = ", ".join(sorted(keys)) or "none"
        for column in table.measures:
            seen: set[str] = set()
            for over in (ref.name for ref in column.semi_additive_keys):
                if over in seen:
                    yield Finding(
                        column,
                        f"semi_additive_over names {over!r} twice",
                    )
                elif over and over not in keys:
                    yield Finding(
                        column,
                        f"semi_additive_over names {over!r}, which is not a "
                        f"foreign key of {table.name} (has: {found})",
                    )
                seen.add(over)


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
                "a measure on a dimension; give it role ATTRIBUTE, or move "
                "it to a fact at the grain it is measured at",
            )


@RULES.rule("V705", "warning", "Every measure declares its unit")
def v705(model: Model) -> Iterator[Finding]:
    """Flag a measure with no unit.

    Units are LinkML's own ``unit``, so this rule reads a native rather than
    an annotation. A ``unit`` naming the measure in none of the ways a reader
    would recognize counts as undeclared.
    """
    for table in model.tables:
        for column in table.measures:
            if not (column.unit or "").strip():
                yield Finding(
                    column,
                    "no unit; two measures in different currencies "
                    "add up cleanly and wrongly",
                )


@RULES.rule("V706", "warning", "A fact carries measures, or says it does not")
def v706(model: Model) -> Iterator[Finding]:
    for table in model.facts:
        if table.measures or table.fact_type == "FACTLESS":
            continue
        yield Finding(
            table,
            "no measures; if that is deliberate, declare "
            "varda:fact_type: FACTLESS",
        )


@RULES.rule("V707", "warning", "Decimal measures declare precision and scale")
def v707(model: Model) -> Iterator[Finding]:
    """Flag a decimal measure that does not say what it keeps.

    A warning, and scoped to measures on purpose. Every string column in a
    model could be asked for a width on the same reasoning, and asking would
    fire a dozen times on a small star and be switched off. This fires rarely
    and covers the case that costs money: a measure is the number somebody
    acts on, and a decimal one silently rounded is wrong in the way that
    still looks like an answer.
    """
    for table in model.tables:
        for column in table.measures:
            if not column.parameterizes("precision"):
                continue
            missing = [
                f"varda:{name}"
                for name in ("precision", "scale")
                if column.annotations.text(f"varda:{name}") is None
            ]
            if not missing:
                continue
            yield Finding(
                column,
                f"no {' or '.join(missing)}; a bare NUMERIC is unconstrained "
                f"on PostgreSQL and DECIMAL(18, 3) on DuckDB, so what this "
                f"measure keeps depends on where it lands",
            )


@RULES.rule(
    "V708",
    "error",
    "A semi-additive aggregate belongs to a semi-additive measure",
)
def v708(model: Model) -> Iterator[Finding]:
    """Flag `semi_additive_aggregate` where there is no exception to take.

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
            what = column.additivity or (
                "a measure with no additivity"
                if column.is_measure
                else f"a {column.role or 'column with no role'}"
            )
            yield Finding(
                column,
                f"varda:semi_additive_aggregate on {what}; it says what a "
                "SEMI_ADDITIVE measure takes in place of the sum",
            )


@RULES.rule("V711", "error", "A table's default additivity is NON_ADDITIVE")
def v711(model: Model) -> Iterator[Finding]:
    """Refuse a default under which a forgotten measure would be summed.

    A default classifies every measure that declares nothing, including one
    added later by somebody who never thought about it. Under
    `NON_ADDITIVE` that measure is refused a sum, which is noticed. Under
    `ADDITIVE` a balance would be summed across time, and under
    `SEMI_ADDITIVE` a ratio across everything else: the wrong number V701
    exists to prevent. So only the one is applied.
    """
    for table in model.tables:
        found = table.default_additivity
        if found is None or found == Additivity.NON_ADDITIVE:
            continue
        yield Finding(
            table,
            f"varda:default_additivity is {found}; only NON_ADDITIVE may be "
            "a default, because under any other a measure nobody classified "
            f"would be summed. Declare {found} on each measure instead",
        )


@RULES.rule("V709", "error", "FIRST and LAST order by one dimension")
def v709(model: Model) -> Iterator[Finding]:
    """Flag a first or last value taken across several dimensions at once.

    The last balance across days is the balance on the last day. The last
    across days and scenarios has no meaning until somebody says which of
    the two orders, and the second one is a decision the model has not
    made. MIN, MAX and AVERAGE need no order and are left alone.
    """
    for table in model.tables:
        for column in table.measures:
            chosen = column.semi_additive_aggregate
            n = len(column.semi_additive_keys)
            if chosen not in ORDERED_AGGREGATES or n <= 1:
                continue
            yield Finding(
                column,
                f"{chosen} across {n} dimensions; it takes one member by its "
                "place in an order, so name one dimension, or take MIN, MAX "
                "or AVERAGE",
            )


@RULES.rule("V710", "warning", "A semi-additive measure says what it takes")
def v710(model: Model) -> Iterator[Finding]:
    """Flag a semi-additive measure that names no aggregate.

    Knowing a balance must not be summed across days is half the answer.
    Without the other half every consumer decides alone whether a month of
    balances is the closing one or the average, and two reports answer one
    question two ways. A warning, because a model that leaves it to the
    reader is not wrong — only unfinished.
    """
    for table in model.tables:
        for column in table.measures:
            if column.additivity != "SEMI_ADDITIVE":
                continue
            if _declares(column, "semi_additive_aggregate"):
                continue  # V002 if the value is not one of the enum's
            yield Finding(
                column,
                "SEMI_ADDITIVE with no varda:semi_additive_aggregate; say "
                "what it takes across "
                f"{_keys_named(column)} instead of the sum: LAST, FIRST, "
                "MIN, MAX or AVERAGE",
            )


def _keys_named(column: Column) -> str:
    """Name a measure's semi-additive exception the way a message does."""
    names = [ref.name for ref in column.semi_additive_keys if ref.name]
    return ", ".join(names) or "its exception"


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

    The realistic collision is not two identical `varda:physical_name`
    declarations — it is one declared name meeting one derived from a class
    or slot name. A message that only says "duplicate" sends a reader looking
    for an annotation that is not there.
    """
    if element.physical_declared:
        return f"{element.name} (varda:physical_name)"
    return f"{element.name} (derived)"


@RULES.rule("V801", "error", "Physical table names are unique")
def v801(model: Model) -> Iterator[Finding]:
    """Flag two classes that emit one table.

    Everything is generated into one schema, so a physical name identifies a
    table or it identifies nothing. Two classes sharing one emit two
    `CREATE TABLE` statements for the same name: the database refuses the
    second, and the model quietly describes a table the warehouse does not
    have.

    It happens without anybody writing the same name twice. `DimCustomer`
    and `Dim_Customer` both derive `dim_customer`.
    """
    claimed: dict[str, list[Table]] = {}
    for table in model.tables:
        claimed.setdefault(table.physical.casefold(), []).append(table)
    for _, tables in sorted(claimed.items()):
        if len(tables) < COLLIDING:
            continue
        who = " and ".join(_named_by(t) for t in tables)
        what = _claim([t.physical for t in tables])
        # Reported against a class this model declares, where one of them
        # is. A collision with an imported table is the local model's to
        # fix — it chose the name that clashed — and naming the imported
        # class instead would file the fault under the schema that was
        # there first, where `--skip-imported` would then hide it. Both are
        # named in the message either way, and a model in one file names
        # the same class it always did.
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

    Checked over the induced columns, so a slot inherited from a parent
    collides with a slot declared here exactly as it would if both were
    written in the same class.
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


@RULES.rule("V803", "error", "Type facets are well formed")
def v803(model: Model) -> Iterator[Finding]:
    """Flag a type facet that cannot be emitted as written.

    A facet parameterizes the SQL type — the 80 in `VARCHAR(80)`, the 18 and
    the 2 in `NUMERIC(18, 2)` — so it belongs in the physical band with the
    names, and it fails in the same silent way they do. `varda:max_length`
    on a date parameterizes nothing and is dropped; a scale with no precision
    has no DDL to become. Both leave a model that reads as though it stated
    a width and generates output that never had one.
    """
    for table in model.tables:
        for column in table.columns:
            yield from _facet_faults(column)


def _facet_faults(column: Column) -> Iterator[Finding]:
    """Report every way one column's facets fail to describe a type."""
    declared = {
        name: value
        for name in FACETS
        if (value := column.annotations.text(f"varda:{name}")) is not None
    }
    for name, value in declared.items():
        yield from _one_facet(column, name, value)

    if "scale" in declared and "precision" not in declared:
        yield Finding(
            column,
            "varda:scale with no varda:precision; there is no NUMERIC(, 2) "
            "to emit, and the missing half would have to be invented",
        )
        return

    precision, scale = column.precision, column.scale
    if precision is not None and scale is not None and scale > precision:
        yield Finding(
            column,
            f"varda:scale {scale} is larger than varda:precision "
            f"{precision}; a column cannot keep more digits after the "
            f"decimal point than it keeps in total",
        )


def _one_facet(column: Column, name: str, value: str) -> Iterator[Finding]:
    """Check one facet against the range it parameterizes and its own bound.

    Legality is the column's to answer, because it depends on the whole type
    chain rather than on the name the slot happens to mention — see
    :meth:`varda.model.Column.parameterizes`.
    """
    if not column.parameterizes(name):
        legal = ", ".join(sorted(FACETS[name]))
        resolved = " -> ".join(column.type_chain)
        where = (
            f"a {column.range} column"
            if len(column.type_chain) == 1
            else f"a {column.range} column ({resolved})"
        )
        yield Finding(
            column,
            f"varda:{name} on {where}, where it "
            f"parameterizes nothing; legal on: {legal}",
        )
        return
    parsed = {
        "max_length": column.max_length,
        "precision": column.precision,
        "scale": column.scale,
    }
    if parsed[name] is None:
        least = FACET_MINIMUM[name]
        yield Finding(
            column,
            f"varda:{name} is {value!r}; expected a whole number "
            f"of {least} or more",
        )


@RULES.rule("V804", "error", "Every range names a type the schema knows")
def v804(model: Model) -> Iterator[Finding]:
    """Flag a range that is not a type this schema can resolve.

    LinkML does not object to a range naming nothing, and neither did
    anything here: `range: intger` and `range: uuid` both passed `varda
    check` with no findings and then stopped `varda generate` with a
    GenerationError. A model that validates and cannot be generated from is
    the worst of the two answers, because the first one is the one people
    trust.

    Checked against the schema's own types rather than against the SQL
    generator's table, and the difference is deliberate. `curie` is a real
    LinkML type that Varda has no column type for; that is one generator's
    limit, reported by that generator, and an extension emitting something
    other than DDL may well handle it. A range naming nothing is wrong for
    everybody.

    An enum is a range too, stored as its codes, so long as it has codes. An
    enum with no permissible values — one LinkML fills from a query, say —
    gives a column nothing to hold and nothing to check it against.
    """
    types = model.declared_types
    classes = model.declared_classes
    enums = model.declared_enums
    for table in model.tables:
        for column in table.columns:
            rng = column.range
            if rng in types or (column.enum and column.enum.values):
                continue
            yield Finding(
                column,
                f"range {rng!r} {_range_is(rng, classes, enums)}",
            )


@RULES.rule("V805", "error", "An enum column is wide enough for its codes")
def v805(model: Model) -> Iterator[Finding]:
    """Flag a declared width that a code of the column's enum overruns.

    An enum column is as wide as its longest code unless the model says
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
                    f"varda:max_length is {width}, and {column.range} has "
                    f"codes longer than that: {', '.join(map(repr, long))}. "
                    f"Make it at least {max(map(len, long))}, or leave it "
                    f"out to size the column by its longest code",
                )


@RULES.rule("V806", "error", "A number column's bounds are numbers, in order")
def v806(model: Model) -> Iterator[Finding]:
    """Flag a bound that cannot become a `CHECK`.

    A bound that is not a number, `maximum_value: ten`, and a minimum above
    the maximum, which no row satisfies: either would be a constraint
    nothing can be loaded under, or one silently left out.
    """
    for table in model.tables:
        for column in table.columns:
            if not analysis.numeric(column):
                continue  # V807's
            given = {
                "minimum_value": column.minimum_value,
                "maximum_value": column.maximum_value,
            }
            read = {k: analysis.number(v) for k, v in given.items()}
            for key, value in given.items():
                if value is not None and read[key] is None:
                    yield Finding(
                        column,
                        f"{key} is {value!r}, which is not a number; a "
                        f"{column.range} column is bounded by numbers",
                    )
            low, high = read["minimum_value"], read["maximum_value"]
            if low is not None and high is not None and low > high:
                yield Finding(
                    column,
                    f"minimum_value {analysis.spelled(low)} is above "
                    f"maximum_value {analysis.spelled(high)}; no value "
                    "satisfies both",
                )


@RULES.rule("V807", "warning", "A bound is on a number")
def v807(model: Model) -> Iterator[Finding]:
    """Say which bounds appear in no generated file.

    LinkML allows a bound on any range, and Varda checks them on numbers
    only. On text the order is the database's collation, so one `CHECK`
    accepts different values on two engines; a date's literal is spelled
    differently on each. Said, because a bound the model states and no file
    carries reads as one being kept.
    """
    for table in model.tables:
        for column in table.columns:
            if analysis.numeric(column):
                continue
            declared = [
                k
                for k in ("minimum_value", "maximum_value")
                if getattr(column, k) is not None
            ]
            if declared:
                yield Finding(
                    column,
                    f"{' and '.join(declared)} on a {column.range} column "
                    "appears in no generated file; Varda checks bounds on "
                    "numbers only",
                )


# ---------------------------------------------------------------------------
# V9xx — binding to an ontology
# ---------------------------------------------------------------------------


@RULES.rule("V909", "warning", "What is not bound to the ontology says why")
def v909(model: Model) -> Iterator[Finding]:
    """Flag a table or column that neither means a term nor says why not.

    Binding a model is a job done table by table, and without this nobody
    can tell the column that was left on purpose from the one that was
    forgotten. Bound means a `class_uri` or `slot_uri`, any mapping, or a
    code list whose codes mean terms. Not bound is fine once
    `varda:unbound` gives the reason — `TECHNICAL`, `PENDING`, `EXTERNAL`
    or `OUT_OF_SCOPE` — and the binding report can then show it as a
    decision rather than a gap.

    Silent unless `varda.toml` has a `[bind]` table, so a model that binds
    nothing meets nothing new. `[bind] require` says how far it reaches:
    `tables` (the default), `columns`, or `off`. Surrogate keys, durable
    keys and versioning columns are a star's machinery and are never asked,
    and a table's reason covers its columns.

    Bound and marked unbound at once is reported at either level: one of
    the two is out of date, and a reader cannot tell which.
    """
    settings = model.registry.bind
    if settings is None or settings.require == "off":
        return
    columns = settings.require == "columns"
    for table in model.tables:
        yield from _unbound(
            table,
            bound=bind.table_bound(table),
            asked=True,
            what="what each row is",
            slot="class_uri",
        )
        for column in table.columns:
            asked = columns and bind.column_asked(column)
            yield from _unbound(
                column,
                bound=bind.column_bound(column),
                asked=asked,
                what="what it holds",
                slot="slot_uri",
            )


def _unbound(
    element: Table | Column,
    *,
    bound: bool,
    asked: bool,
    what: str,
    slot: str,
) -> Iterator[Finding]:
    """Report one element for V909: a contradiction, or a missing reason."""
    if bound and element.unbound is not None:
        target = (
            element.uri
            or next((iri for _, iri in element.mappings.items()), None)
            or "the terms its codes mean"
        )
        yield Finding(
            element,
            f"bound to {target} and marked varda:unbound "
            f"{element.unbound}; remove whichever is out of date",
        )
    elif asked and not bound and element.unbound is None:
        yield Finding(
            element,
            f"bound to nothing: give it a {slot} or a mapping to {what}, "
            "or say why not with varda:unbound (TECHNICAL, PENDING, "
            "EXTERNAL or OUT_OF_SCOPE)",
        )


# --- against the pinned ontology ------------------------------------------
#
# V901 to V908 and V910 read the digests `[bind] ontologies` pins, and are
# silent when it pins none. Each looks at what the model binds — a table's
# `class_uri`, a column's `slot_uri`, the mappings of both, and the code
# lists columns hold: an enum's `enum_uri` and each value's `meaning` —
# read as written, never as LinkML would mint them.


def _found(pinned: bind.Pinned, bound: bind.Bound) -> Mapping[str, Any] | None:
    """Find the digest entity a binding names, or ``None``."""
    if bound.iri is None:
        return None
    found = pinned.find(bound.iri)
    return None if found is None else found[1]


@RULES.rule("V901", "error", "A bound IRI is in the pinned ontology")
def v901(model: Model) -> Iterator[Finding]:
    """Flag an IRI that neither a pinned digest nor a standard vocabulary has.

    The ontology is somebody else's, and it moves: a steward renames a
    property, and a column bound to the old IRI now means nothing. Pinned
    digests keep a renamed or retired entity with its replacement, so an
    IRI missing from them is usually a typo, or a term not yet made. The
    message guesses from the name, the way a reviewer would.

    `[bind] standard` names the vocabularies bound to without a digest —
    `rdfs:label` means what it means — and their IRIs are accepted as they
    are. A prefix the model never declared is reported here too: the IRI
    resolves to nothing at all.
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
                f"{bound.said}: the model declares no prefix {prefix}",
            )
            continue
        if pinned.is_standard(bound.iri) or pinned.find(bound.iri):
            continue
        if not pinned.is_own(bound.iri):
            yield Finding(
                bound.element,
                f"{bound.said} is in none of the pinned digests ({labels}); "
                "if it is a standard vocabulary's, name that vocabulary "
                "under [bind] standard",
            )
            continue
        guess = pinned.like(bound.iri)
        hint = (
            f"; did you mean {' or '.join(pinned.label(g) for g in guess)}?"
            if guess
            else ""
        )
        yield Finding(
            bound.element,
            f"{bound.said} is not in the pinned ontology ({labels}){hint}",
        )


#: What each slot names, and how a message says so.
_EXPECTED: Mapping[str, tuple[frozenset[str], str]] = {
    "class_uri": (frozenset({"class"}), "a class"),
    "slot_uri": (bind.PROPERTY_KINDS, "a property"),
    "enum_uri": (frozenset({"term", "group"}), "a term"),
    "meaning": (frozenset({"term", "individual"}), "a term"),
}

_KIND_NAMES: Mapping[str, str] = {
    "term": "a term",
    "class": "a class",
    "object": "an object property",
    "datatype": "a datatype property",
    "annotation": "an annotation property",
    "property": "a property",
    "individual": "an individual",
    "group": "a group of terms",
}


@RULES.rule("V902", "error", "A binding names the right kind of thing")
def v902(model: Model) -> Iterator[Finding]:
    """Flag a class where a property is needed, or a term where a class is.

    A `class_uri` says what each row is, so it names a class. A `slot_uri`
    says what a column holds, so it names a property. A code list's
    `enum_uri` names the term whose kinds the codes are, and each code's
    `meaning` names one of them. A term is not a class — `acme:shipment`
    is the word, `acmeo:Shipment` the class that models it — and the
    message names that class where the ontology has one. A mapping may name
    anything.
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
    if bound.kind == "class_uri" and models:
        return (
            f"; the class that models it is {' or '.join(models)}, or map "
            "the table to the term with exact_mappings"
        )
    if bound.kind == "class_uri":
        return "; map the table to it with exact_mappings instead"
    if bound.kind == "slot_uri":
        return (
            "; a column holds a property's values: name the property, or "
            "map the column to it with a mapping"
        )
    return ""


def _property(
    model: Model, pinned: bind.Pinned, column: Column
) -> tuple[str, Mapping[str, Any]] | None:
    """Find the property a column's `slot_uri` names, if a digest has it."""
    iri = model.expand(column.uri) if column.uri else None
    found = pinned.find(iri) if iri else None
    if iri is None or found is None:
        return None
    if found[1].get("kind") not in bind.PROPERTY_KINDS:
        return None  # V902's
    return iri, found[1]


def _class(model: Model, pinned: bind.Pinned, table: Table) -> str | None:
    """Find the class a table's `class_uri` names, if a digest has it."""
    iri = model.expand(table.uri) if table.uri else None
    return iri if iri and pinned.kind(iri) == "class" else None


@RULES.rule("V903", "warning", "A column's property applies to its table")
def v903(model: Model) -> Iterator[Finding]:
    """Flag a property whose domain does not include the table's class.

    `has shipper` applies to shipments. A column bound to it in a table of
    carriers says carriers have shippers, which the ontology does not say;
    usually the column is in the wrong table, or bound to the wrong
    property. The table's class counts with every class above it, so a
    property of parties applies to a table of shippers.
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
            if domain and not above & set(domain):
                yield Finding(
                    column,
                    f"{pinned.label(prop)} applies to "
                    f"{', '.join(pinned.label(d) for d in domain)}, and the "
                    f"rows of {table.name} are {pinned.label(cls)}",
                )


@RULES.rule(
    "V904", "warning", "A foreign key is bound to a property that links rows"
)
def v904(model: Model) -> Iterator[Finding]:
    """Flag a foreign key bound to anything but a link to the rows it joins.

    A foreign key links a row to a row of another table, which is what an
    object property says: `has shipper` from a shipment to a party. Its
    range should hold the referenced table's rows — the table's class or a
    class above it.

    A range narrower than the referenced table is fine and said nothing
    about: a role-playing dimension holds every party, and `has shipper`
    reaches only the shippers among them. A foreign key bound to a datatype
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
                    f"{_KIND_NAMES.get(str(kind), str(kind))}; a foreign key "
                    "links rows, so it is bound to an object property",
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
    "A key bound to a value reaches it through the target's natural key",
)
def v905(model: Model) -> Iterator[Finding]:
    """Flag a foreign key bound to a datatype property it cannot reach.

    `ship_date_key` is a foreign key into the calendar, and what it means
    is a date: `acmeo:shipDate`, a datatype property. That holds when the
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
                continue  # V402's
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


@RULES.rule(
    "V906", "error", "A value column is bound to a property of its values"
)
def v906(model: Model) -> Iterator[Finding]:
    """Flag a column of values bound to a link, or to another kind of value.

    An object property links things; a column that is not a foreign key
    holds values. `shipper_name` bound to `has shipper` says the name is
    the shipper. A column of codes is the exception — its codes name
    things — and so is never reported here.

    A datatype property's range says what kind of value it holds: a
    string column bound to a date property holds something else than the
    ontology says.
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
            if kind == "object" and column.enum is None:
                yield Finding(
                    column,
                    f"{pinned.label(prop)} links to things, and "
                    f"{column.name} holds values: make it a foreign key to "
                    "the dimension of those things, a code list of them, or "
                    "bind it to a datatype property",
                )
            elif kind == "datatype" and rng and not _fits(column, rng):
                held = ", ".join(r.removeprefix(bind.XSD) for r in rng)
                yield Finding(
                    column,
                    f"{pinned.label(prop)} holds {held}, and {column.name} "
                    f"is {column.range}",
                )


@RULES.rule("V907", "error", "Nothing is bound to a retired term")
def v907(model: Model) -> Iterator[Finding]:
    """Flag a binding to a deprecated or withdrawn term, class or property.

    The steward's decision, arriving with the pinned digest: the term is no
    longer to be used, and the digest says what replaced it and why. A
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


@RULES.rule("V908", "warning", "A code list agrees with the ontology")
def v908(model: Model) -> Iterator[Finding]:
    """Flag codes the ontology does not give, and codes the list lacks.

    A code list's `enum_uri` names a term, and its codes are the codes of
    the terms below it: each value's `meaning` is one of them, and its text
    that term's code. A list `varda bind enums` wrote agrees by
    construction until the digest moves on; a hand-written one is held to
    the same. Where `[bind.enums]` names the list's code system, codes in
    other systems do not count.

    Or it names a group of terms, and its codes are its members' codes,
    as `varda bind enums` writes them from a group.

    Terms below with no code in the ontology are not asked for: the
    ontology's own checks say whether they should have one.
    """
    pinned = model.registry.pinned
    settings = model.registry.bind
    if pinned is None or settings is None:
        return
    systems = {c.name: c.system for c in settings.enums}
    for enum, column in bind.code_lists(model):
        term = model.expand(enum.uri) if enum.uri else None
        found = pinned.find(term) if term else None
        if term is None or found is None:
            continue
        digest, entity = found
        if (
            entity.get("kind") not in {"term", "group"}
            or entity.get("status") in bind.RETIRED
        ):
            continue  # V902's or V907's
        written = systems.get(enum.name)
        system = digest.expand(written) if written else None
        yield from _codes_against(
            model,
            pinned=pinned,
            enum=enum,
            column=column,
            term=term,
            system=system,
        )


def _codes_of(entity: Mapping[str, Any], system: str | None) -> list[str]:
    return [
        str(n["code"])
        for n in entity.get("notations", [])
        if system is None or n.get("system") == system
    ]


def _codes_against(  # noqa: PLR0913 — the one call site names them all
    model: Model,
    *,
    pinned: bind.Pinned,
    enum: Enumeration,
    column: Column,
    term: str,
    system: str | None,
) -> Iterator[Finding]:
    """Compare one code list with the codes its term or group gives."""
    group = pinned.kind(term) == "group"
    below = set(pinned.members(term) if group else pinned.below(term))
    where = "in" if group else "below"
    meant: set[str] = set()
    lead = f"{enum.name}: "
    for value in enum.values:
        if value.meaning is None:
            yield Finding(
                column,
                f"{lead}{value.text} means no term; give it the meaning of "
                f"the term {where} {pinned.curie(term)} it stands for",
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


@RULES.rule("V910", "info", "A binding to a draft term is said")
def v910(model: Model) -> Iterator[Finding]:
    """Note a binding to a term, class or property still in draft.

    Not wrong — a draft is how a term is proposed, and binding data to it
    is often why — but it may still change, and whoever reads the model
    should know the meaning is not settled.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    for bound in bind.bindings(model):
        entity = _found(pinned, bound)
        if entity is not None and entity.get("status") == "draft":
            yield Finding(
                bound.element, f"{bound.said} is still a draft in the ontology"
            )


def _range_is(rng: str, classes: frozenset[str], enums: frozenset[str]) -> str:
    """Say what a range turned out to be, and what to do about it."""
    if rng in classes:
        return (
            "names a class, not a type; a column pointing at another table "
            "is a FOREIGN_KEY whose target is varda:references"
        )
    if rng in enums:
        return (
            "names an enum with no permissible values; a column ranged on "
            "an enum holds one of its codes, and this one lists none"
        )
    return (
        "names no type in this schema. `uuid` is Varda's and needs "
        "`imports: - varda`; anything else is a typo or a type to declare"
    )
