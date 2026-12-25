"""The mart as RDF: an R2RML mapping an RDF tool can run.

``rdf/mart.r2rml.ttl`` says, in the W3C's R2RML, how each row becomes a
thing of the vocabulary: a row of ``dim_carrier`` is a ``Carrier``, its
name is its ``rdfs:label``, and a shipment's ``carrier_key`` is the
relation ``has carrier`` to it. An engine such as Morph-KGC or Ontop reads
the file beside the database, and answers questions asked in the
vocabulary's words. Varda writes the file and runs no such engine.

**It needs an address for each row**, which only the project can give, so
without ``generators: r2rml: rows:`` nothing is written. A row's address
is that setting, the table's name and the row's natural key:
``https://data.example.org/id/carrier/ACMR``. A fact has the columns of
its grain. A surrogate key is never in an address: a reload may number the
rows anew, and an address has to stay.

**Only what the model says exactly is written.** A table is in the file
when its rows are a kind of thing, and a column when it is a property or a
relation. What is only close or related to a term, asks for one or means
none is left out, and a comment in the file says so and why.

Four things follow from the tables rather than from the vocabulary:

* A join is written as the relation the foreign key means, to the address
  of the row it lands on. Where the property holds a value instead, as
  ``shipped on`` holds a date, it is the other table's natural key.
* A dimension that keeps its history has several rows for one thing. The
  last version describes it; every fact points to the same address.
* A column of codes gives the term each code means, when the column means
  a property that may hold one, such as ``dcterms:type``.
* A value has the datatype of its column, as the XML Schema names it.
* A table that means a relation makes no things: each row is one statement,
  from the row of one table to the row of another.
"""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from . import analysis, relation
from .bind import PROPERTY_KINDS
from .gen_sql import GenerationError, literal, located, quoted
from .project import site as pages
from .project import words
from .snapshot import SlowlyChangingType

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from .bind import Pinned
    from .ext import Context
    from .snapshot import Column, Mappings, Model, Table

ARTIFACT = "rdf/mart.r2rml.ttl"

#: ``rows`` is where the addresses of the rows start.
SETTINGS: dict[str, type] = {"rows": str}

RR = "http://www.w3.org/ns/r2rml#"
XSD = "http://www.w3.org/2001/XMLSchema#"
LITERAL = "http://www.w3.org/2000/01/rdf-schema#Literal"

#: The datatype of each kind of value. Text has none: a plain string.
DATATYPES = {
    "integer": "integer",
    "decimal": "decimal",
    "float": "float",
    "double": "double",
    "boolean": "boolean",
    "date": "date",
    "datetime": "dateTime",
    "time": "time",
}

#: The numbers any other number can be written as, so that a whole number
#: in a property of decimals is a decimal, as the property's rules ask.
WIDER = frozenset({"decimal", "float", "double"})

#: What an address may start with: no space, nor what R2RML's templates
#: and Turtle's brackets keep for themselves.
BASE = re.compile(r"https?://[^\s<>\"{}|\\^`]+[/#]")

#: A name Turtle takes after a prefix without any escaping.
LOCAL = re.compile(r"[A-Za-z_](?:[\w-]*\w)?", re.ASCII)

#: PostgreSQL cuts a longer name, and then the mapping would not find it.
MAX_NAME = 63

WIDTH = 78


def run(ctx: Context) -> dict[str, str]:
    """Run this generator: its artifact, or none without row addresses."""
    rows = str(ctx.settings.get("rows") or "")
    if not rows:
        return {}
    return {
        ARTIFACT: generate(
            ctx.model,
            rows,
            schema=ctx.options.schema,
            imported=ctx.options.imported,
        )
    }


def generate(
    model: Model,
    rows: str,
    *,
    schema: str = "mart",
    imported: str | None = None,
) -> str:
    """Write the mapping of one model, as Turtle.

    Of the tables the run creates. A row of one ``imported`` names as
    elsewhere is still pointed to, by the address the run that creates it
    gives it.
    """
    pinned = model.registry.pinned
    if pinned is None:
        msg = (
            "generators: r2rml: what a row is comes from a vocabulary, and "
            "none is pinned; pin one under vocabulary: in varda.yaml"
        )
        raise GenerationError(msg)
    return _Mapping(
        model, pinned, analysis.Placement(schema, imported), rows
    ).text()


# ---------------------------------------------------------------------------
# One table's query
# ---------------------------------------------------------------------------


@dataclass
class _Query:
    """The rows of one table, with the keys of the rows they point to."""

    place: analysis.Placement
    table: Table
    #: What is selected: the name it is given, and the expression.
    selected: dict[str, str] = field(default_factory=dict)
    #: Each join, by the column that makes it, and the alias of its rows.
    joins: dict[str, tuple[str, str]] = field(default_factory=dict)

    def take(self, expression: str, name: str) -> str:
        """Select an expression, and say what it is called in the result."""
        if self.selected.get(name) == expression:
            return name
        if name in self.selected or len(name) > MAX_NAME:
            name = f"value_{len(self.selected) + 1}"
        self.selected[name] = expression
        return name

    def join(self, alias: str, column: Column) -> tuple[Table, str]:
        """Join the row a foreign key lands on: its table, and its alias."""
        joined = analysis.reference(column)
        if joined is None:  # `_Mapping.addressed` has looked
            msg = f"{column} joins nothing"
            raise GenerationError(msg)
        by = f"{alias}.{quoted(column.physical)}"
        if by not in self.joins:
            other = f"j{len(self.joins) + 1}"
            line = (
                f"LEFT JOIN {located(self.place, joined.table)} {other}"
                f" ON {other}.{quoted(joined.key.physical)} = {by}"
            )
            self.joins[by] = (line, other)
        return joined.table, self.joins[by][1]

    def key(self, table: Table, alias: str, before: str = "") -> list[str]:
        """Select what names a row of a table: its key's values, in order."""
        out: list[str] = []
        for column in _key(table):
            name = f"{before}{column.physical}"
            if column.references is None:
                value = f"{alias}.{quoted(column.physical)}"
                out.append(self.take(value, name))
            else:
                out += self.key(*self.join(alias, column), f"{name}__")
        return out

    def sql(self) -> str:
        """Write the query."""
        lines = ["SELECT"]
        lines.append(
            ",\n".join(
                f"  {expression} AS {quoted(name)}"
                for name, expression in self.selected.items()
            )
        )
        lines.append(f"FROM {located(self.place, self.table)} t")
        lines += [line for line, _ in self.joins.values()]
        lines += self._last_version()
        return "\n".join(lines)

    def _last_version(self) -> list[str]:
        """Keep one row for each thing, in a table that has its history."""
        table = self.table
        if table.scd != SlowlyChangingType.TYPE_2:
            return []
        marks = table.version_starts or table.version_numbers
        if not marks:
            return []  # V506 reports it
        mark = quoted(marks[0].physical)
        same = " AND ".join(
            f"later.{quoted(c.physical)} = t.{quoted(c.physical)}"
            for c in table.natural_keys
        )
        return [
            "WHERE NOT EXISTS (",
            f"  SELECT 1 FROM {located(self.place, table)} later",  # noqa: S608
            f"  WHERE {same} AND later.{mark} > t.{mark}",
            ")",
        ]


_key = relation.row_key


# ---------------------------------------------------------------------------
# The mapping
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _LeftOut(Exception):  # noqa: N818 — an answer, not a failure
    """Why a table or a column is not in the mapping."""

    why: str


class _Mapping:
    """Write the triples map of each table of one model."""

    def __init__(
        self,
        model: Model,
        pinned: Pinned,
        place: analysis.Placement,
        rows: str,
    ) -> None:
        self.model = model
        self.pinned = pinned
        self.place = place
        self.bases = {t.name: _base(model, t, rows) for t in model.tables}
        self.used: set[str] = {"rr"}
        self._distinct()

    def _distinct(self) -> None:
        """Refuse two tables whose rows would have the same addresses."""
        seen: dict[str, str] = {}
        for table in self.model.tables:
            start = self.start(table)
            prior = seen.setdefault(start, table.name)
            if prior != table.name:
                msg = (
                    f"the rows of {prior} and {table.name} would both be at "
                    f"{start}; rename one of the two tables"
                )
                raise GenerationError(msg)

    def start(self, table: Table) -> str:
        """Say what the addresses of a table's rows start with.

        The table is named as its page on the site is.
        """
        name = PurePosixPath(pages.page_of(table)).stem
        return f"{self.bases[table.name]}{name}/"

    def text(self) -> str:
        """Write the whole file."""
        maps: list[str] = []
        without: list[tuple[str, str]] = []
        for table in self.place.tables(self.model.tables):
            try:
                maps.append(self.table(table))
            except _LeftOut as left:
                without.append((table.name, left.why))
        head = [
            "# Generated by varda. Do not edit.",
            f"# Source: {self.model.source.name}",
            *(f"# Ontology: {d.label}" for d in self.pinned.digests),
            *(["#"] if without else []),
            *_noted("Tables left out:", without),
        ]
        prefixes = {**self.model.prefixes, "rr": RR, "xsd": XSD}
        named = [f"@prefix {p}: <{prefixes[p]}> ." for p in sorted(self.used)]
        return "\n\n".join(["\n".join(head), "\n".join(named), *maps]) + "\n"

    def table(self, table: Table) -> str:
        """Write how the rows of one table become things, or links."""
        if relation.meant(self.model, table):
            return self.links(table)
        kind = self.kind(table)
        query = _Query(self.place, table)
        subject = self.template(table, query.key(table, "t"))
        said: list[str] = []
        without: list[tuple[str, str]] = []
        for column in table.columns:
            try:
                prop, value = self.column(query, column)
            except _LeftOut as left:
                if not words.is_machinery(column) or column.references:
                    without.append((column.physical, left.why))
                continue
            said.append(
                "  rr:predicateObjectMap [\n"
                f"    rr:predicate {self.name(prop)} ;\n"
                f"    rr:objectMap [ {value} ]\n"
                "  ]"
            )
        parts = [
            (
                f"<#{table.name}> a rr:TriplesMap ;\n"
                f"  rr:logicalTable [ rr:sqlQuery {_long(query.sql())} ]"
            ),
            f"  rr:subjectMap [ {subject} ; rr:class {self.name(kind)} ]",
            *said,
        ]
        notes = _noted("Left out:", without)
        return "\n".join([*notes, " ;\n".join(parts) + " ."])

    def links(self, table: Table) -> str:
        """Write how each row of a table links two rows of others."""
        found = relation.read(self.model, table)
        if isinstance(found, str):  # V913 reports it
            raise _LeftOut(found)
        query = _Query(self.place, table)
        subject, goal = (
            self.end(query, end) for end in (found.subject, found.object)
        )
        without = [
            (c.physical, "a row says one relation, and this is no part of it")
            for c in table.columns
            if c not in found.columns and not words.is_machinery(c)
        ]
        parts = [
            (
                f"<#{table.name}> a rr:TriplesMap ;\n"
                f"  rr:logicalTable [ rr:sqlQuery {_long(query.sql())} ]"
            ),
            f"  rr:subjectMap [ {subject} ]",
            (
                "  rr:predicateObjectMap [\n"
                f"    rr:predicate {self.name(found.iri)} ;\n"
                f"    rr:objectMap [ {goal} ]\n"
                "  ]"
            ),
        ]
        notes = _noted("Left out:", without)
        return "\n".join([*notes, " ;\n".join(parts) + " ."])

    def end(self, query: _Query, end: relation.End) -> str:
        """Write the address of the row that one end of a relation names."""
        self.addressed(end.table, ())
        column = end.column
        if column.references is None:
            named = f"t.{quoted(column.physical)}"
            keys = [query.take(named, column.physical)]
        else:
            joined = query.join("t", column)
            keys = query.key(*joined, f"{column.physical}__")
        return self.template(end.table, keys)

    def kind(self, table: Table) -> str:
        """Say what a table's rows are, or why it is not in the file."""
        iri = self.model.expand(table.uri) if table.uri else None
        if iri is None or self.pinned.kind(iri) != "class":
            raise _LeftOut(
                _unsaid(table.mappings, table.wanted, "a kind of thing")
            )
        self.addressed(table, ())
        return iri

    def addressed(self, table: Table, above: tuple[str, ...]) -> None:
        """Make sure a table's rows can have an address."""
        if not _key(table):
            msg = "no natural key or grain to make an address of"
            raise _LeftOut(msg)
        for column in _key(table):
            if column.references is None:
                continue
            joined = analysis.reference(column)
            if joined is None or joined.table.name in (*above, table.name):
                msg = f"{column.name} gives no key for an address"
                raise _LeftOut(msg)
            self.addressed(joined.table, (*above, table.name))

    def template(self, table: Table, names: Iterable[str]) -> str:
        """Write the address of a row, from the columns with its key."""
        # A name in SQL's quotes, there and in `rr:column`, as in the query:
        # without them an engine folds its case as its database does.
        parts = "/".join(f"{{{_escaped(quoted(name))}}}" for name in names)
        return f"rr:template {_quoted(self.start(table) + parts)}"

    # -- One column ---------------------------------------------------------

    def column(self, query: _Query, column: Column) -> tuple[str, str]:
        """Say which property a column is, and what its object is."""
        prop = self.property(column)
        if column.references is not None:
            return prop, self.joined(query, column, prop)
        if column.enum is not None and not self.holds_values(prop):
            return prop, self.coded(query, column, prop)
        value = f"t.{quoted(column.physical)}"
        name = query.take(value, column.physical)
        if "uri" in column.type_chain and not self.holds_values(prop):
            return (
                prop,
                f"rr:column {_quoted(quoted(name))} ; rr:termType rr:IRI",
            )
        if self.pinned.kind(prop) == "object":
            msg = f"{column.uri} is a relation, and this holds a plain value"
            raise _LeftOut(msg)
        return prop, self.value(name, column, prop)

    def property(self, column: Column) -> str:
        """Find the property a column means, or say that it means none."""
        iri = self.model.expand(column.uri) if column.uri else None
        codes = column.enum.values if column.enum else ()
        if not column.uri and any(v.meaning for v in codes):
            msg = (
                "its codes mean terms, and no property says how a row has "
                "one; dcterms:type could"
            )
            raise _LeftOut(msg)
        if iri is None:
            raise _LeftOut(
                _unsaid(column.mappings, column.wanted, "a property")
            )
        kind = self.pinned.kind(iri)
        standard = kind is None and iri.startswith(self.pinned.standard)
        if kind not in PROPERTY_KINDS and not standard:
            msg = f"{column.uri} is not a property"
            raise _LeftOut(msg)
        return iri

    def ranges(self, prop: str) -> tuple[str, ...]:
        """Read what a property holds, as far as the vocabulary says."""
        found = self.pinned.find(prop)
        return tuple(found[1].get("range") or ()) if found else ()

    def holds_values(self, prop: str) -> bool:
        """Flag a property that holds a value, not a link to a thing."""
        return self.pinned.kind(prop) == "datatype" or any(
            r == LITERAL or r.startswith(XSD) for r in self.ranges(prop)
        )

    def joined(self, query: _Query, column: Column, prop: str) -> str:
        """Write what a foreign key gives: a row's address, or its key."""
        joined = analysis.reference(column)
        if joined is None:
            msg = "it joins no table"
            raise _LeftOut(msg)
        other = joined.table
        before = f"{column.physical}__"
        if self.holds_values(prop):
            keys = _key(other)
            if len(keys) != 1 or keys[0].references is not None:
                msg = (
                    f"{column.uri} holds one value, and the key of "
                    f"{other.name} is not one"
                )
                raise _LeftOut(msg)
            _, alias = query.join("t", column)
            name = query.take(
                f"{alias}.{quoted(keys[0].physical)}",
                f"{before}{keys[0].physical}",
            )
            return self.value(name, keys[0], prop)
        try:
            self.kind(other)
        except _LeftOut:
            why = f"it joins {other.name}, which is left out"
            raise _LeftOut(why) from None
        return self.template(other, query.key(*query.join("t", column), before))

    def coded(self, query: _Query, column: Column, prop: str) -> str:
        """Write the term each code means, for a column of codes."""
        values = column.enum.values if column.enum else ()
        terms = {
            v.text: iri
            for v in values
            if v.meaning and (iri := self.model.expand(v.meaning))
        }
        if not terms:
            if self.pinned.kind(prop) == "object":
                msg = "none of its codes means a term"
                raise _LeftOut(msg)
            value = f"t.{quoted(column.physical)}"
            return self.value(query.take(value, column.physical), column, prop)
        cases = "".join(
            f"\n    WHEN {literal(code)} THEN {literal(iri)}"
            for code, iri in terms.items()
        )
        name = query.take(
            f"CASE t.{quoted(column.physical)}{cases}\n  END",
            f"{column.physical}__term",
        )
        return f"rr:column {_quoted(quoted(name))} ; rr:termType rr:IRI"

    def value(self, name: str, column: Column, prop: str) -> str:
        """Write a plain value, with its datatype."""
        kind = DATATYPES.get(column.type_chain[-1])
        if analysis.numeric(column):
            asked = {r.removeprefix(XSD) for r in self.ranges(prop)} & WIDER
            kind = min(asked) if len(asked) == 1 else kind
        said = f"rr:column {_quoted(quoted(name))}"
        if kind is None:
            return said
        return f"{said} ; rr:datatype {self.name(XSD + kind)}"

    # -- Turtle -------------------------------------------------------------

    def name(self, iri: str) -> str:
        """Write an IRI by its prefix where it has one, and note that."""
        prefixes: Mapping[str, str] = {**self.model.prefixes, "xsd": XSD}
        for prefix in sorted(prefixes, key=lambda p: (-len(prefixes[p]), p)):
            local = iri.removeprefix(prefixes[prefix])
            if local != iri and LOCAL.fullmatch(local):
                self.used.add(prefix)
                return f"{prefix}:{local}"
        return f"<{iri}>"


def _base(model: Model, table: Table, rows: str) -> str:
    """Say where the addresses of a table's rows start.

    A shared table's rows have the addresses its own project gives them,
    so that a carrier is one thing whichever mart it is read from. Where
    that project gives none, this one's.
    """
    if table.origin and model.project:
        owner = model.project.shared.projects.get(table.origin)
        said = owner.settings.data.get("generators") if owner else None
        ours = said.get("r2rml") if isinstance(said, dict) else None
        rows = (ours.get("rows") if isinstance(ours, dict) else None) or rows
    if not BASE.fullmatch(rows):
        msg = (
            f"generators: r2rml: rows: is {rows!r}; give the address the "
            "rows are under, ending in / or #, as in "
            "https://data.example.org/id/"
        )
        raise GenerationError(msg)
    return rows


def _unsaid(mappings: Mappings, wanted: str | None, needed: str) -> str:
    """Say why something without an exact meaning is left out."""
    if wanted:
        return "its term is asked for, and not there yet"
    for grade, term in mappings.items():
        if grade == "exact":
            return f"it means {term}, which is a term and not {needed}"
        if grade in {"narrow", "broad"}:
            return f"{term} is {grade}er than what it is"
        said = "close" if grade == "close" else "related"
        return f"it is only {said} to {term}"
    return "it means nothing in the vocabulary"


def _noted(title: str, said: Iterable[tuple[str, str]]) -> Iterator[str]:
    """Write what is left out, as comments."""
    first = True
    for name, why in said:
        if first:
            yield f"# {title}"
            first = False
        yield from textwrap.wrap(
            f"{name}: {why}",
            WIDTH,
            initial_indent="# - ",
            subsequent_indent="#   ",
            break_long_words=False,
            break_on_hyphens=False,
        )


def _escaped(name: str) -> str:
    """Write a column's name inside a template's braces."""
    return re.sub(r"([\\{}])", r"\\\1", name)


def _quoted(text: str) -> str:
    """Write a text on one line, as Turtle does."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _long(text: str) -> str:
    """Write a text of several lines, as Turtle does."""
    safe = text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    inside = textwrap.indent(safe, "    ")
    return f'"""\n{inside}\n  """'
