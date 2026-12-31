"""The database's own comments: what each table and column means.

``sql/comments.sql`` sets a comment on every table and column that has
something to say, built from the model and from the pinned ontology. It
is what every SQL tool shows beside a column, and what an agent reads
from the catalog (``information_schema``, ``duckdb_columns()``) before it
writes a query. The prototype found these the output that paid most for
least: an agent that read them summed what may be summed and joined on
what it should.

Each comment says, in this order: the data team's description; what the
row or column is in the ontology, with the term's name and definition;
what it is about; its codes and the term each code means; its unit; what
it must not be summed over; and what it joins. The definition is read in
``vocabulary: language:``, or the ontology's main language.

Written for every model. Without a pinned ontology there is no definition
to quote, and the rest still says what a reader needs. A table or column
with nothing to say gets no statement, so a comment the model stopped
giving stays in the database until someone clears it.

Because the text comes from the pinned digest, pulling a release that
rewords a definition changes this file, and ``varda verify`` fails until it
is regenerated: a stale comment cannot ship.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import analysis, relation
from .gen_sql import (
    DEFAULT_DIALECT,
    GenerationError,
    dialect,
    literal,
    qualified,
    quoted,
)
from .project import words
from .snapshot import Additivity, UnboundReason

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .bind import Digest, Pinned
    from .ext import Context
    from .snapshot import Column, Enumeration, Mappings, Model, Table

ARTIFACT = "sql/comments.sql"

#: What a comment says. `full` is the description and all else the model
#: knows of the column. `description` is that text only, to the letter, for
#: a database whose comments are written by hand and have to stay the same.
COMMENT_MODES = ("full", "description")

#: The mode assumed when none is named.
DEFAULT_COMMENTS = "full"

#: The most codes a comment lists before it says how many more there are.
#: A comment is read in a column list; the full list is in the manifest.
MAX_CODES = 30

#: SQL Server keeps a description as a ``sql_variant`` of at most 7,500
#: bytes, which is 3,750 characters of ``NVARCHAR``. A longer one is cut,
#: and says so.
SQLSERVER_LIMIT = 3750

#: How each mapping grade reads in a sentence. Narrow and broad
#: mappings name the term that is narrower or broader than the column.
GRADES = {
    "exact": "Same as",
    "close": "Close to",
    "related": "Related to",
    "narrow": "Narrower term",
    "broad": "Broader term",
    "unqualified": "About",
}


def run(ctx: Context) -> dict[str, str]:
    """Run this generator and return its artifact."""
    return {
        ARTIFACT: generate(
            ctx.model,
            schema=ctx.options.schema,
            dialect_name=ctx.options.dialect,
            imported=ctx.options.imported,
            mode=ctx.options.comments,
        )
    }


def language_of(model: Model) -> str | None:
    """Read the language definitions are quoted in, if one is chosen."""
    settings = model.registry.bind
    return settings.language if settings is not None else None


def comments(  # noqa: PLR0913 — one keyword per option, all optional
    model: Model,
    *,
    schema: str = "mart",
    dialect_name: str = DEFAULT_DIALECT,
    language: str | None = None,
    imported: str | None = None,
    mode: str = DEFAULT_COMMENTS,
) -> list[tuple[str, str | None, str]]:
    """List every comment the model gives: table, column (or ``None``), text.

    The text as the database will hold it, so on SQL Server cut to its
    limit. ``binding_assertions.sql`` reads the same list, to say which
    comments the database holds differently. Of the tables the run creates
    only: one ``imported`` names as elsewhere is the creating run's to
    comment on. Raises :class:`~varda.gen_sql.GenerationError` for a
    ``mode`` that is none of :data:`COMMENT_MODES`.
    """
    if mode not in COMMENT_MODES:
        known = ", ".join(COMMENT_MODES)
        msg = f"unknown comments mode {mode!r}. Known modes: {known}"
        raise GenerationError(msg)
    full = mode == "full"
    sql = dialect(dialect_name)
    place = analysis.Placement(schema, imported)
    words = _Words(model, language or language_of(model))
    out: list[tuple[str, str | None, str]] = []
    for table in place.tables(analysis.creation_order(model)):
        text = words.table(table) if full else table.description
        if text:
            out.append((table.physical, None, _held(sql.name, text)))
        for column in table.columns:
            text = words.column(column, place) if full else column.description
            if text:
                out.append(
                    (table.physical, column.physical, _held(sql.name, text))
                )
    return out


def generate(  # noqa: PLR0913 — one keyword per option, all optional
    model: Model,
    *,
    schema: str = "mart",
    dialect_name: str = DEFAULT_DIALECT,
    language: str | None = None,
    imported: str | None = None,
    mode: str = DEFAULT_COMMENTS,
) -> str:
    """Render every comment the model gives as one runnable script."""
    sql = dialect(dialect_name)
    lines = [
        "-- Generated by varda. Do not edit.",
        f"-- Source: {model.source.name}",
        f"-- Dialect: {sql.name}",
    ]
    pinned = model.registry.pinned
    lines += (
        [f"-- Ontology: {d.label}" for d in pinned.digests] if pinned else []
    )
    said = comments(
        model,
        schema=schema,
        dialect_name=dialect_name,
        language=language,
        imported=imported,
        mode=mode,
    )
    if not schema and sql.name == "sqlserver" and said:
        lines += ["", "DECLARE @schema sysname = SCHEMA_NAME();"]
    current = None
    for table, column, text in said:
        if table != current:
            lines.append("")
            current = table
        lines += _set(sql.name, schema, table, column, text)
    return "\n".join(lines) + "\n"


def _held(engine: str, text: str) -> str:
    """Cut a comment as the engine would keep it: SQL Server's limit."""
    if engine == "sqlserver" and len(text) > SQLSERVER_LIMIT:
        return text[: SQLSERVER_LIMIT - 1] + "…"
    return text


class _Words:
    """Compose the comments of one model, in one language."""

    def __init__(self, model: Model, language: str | None) -> None:
        self.model = model
        self.pinned: Pinned | None = model.registry.pinned
        self.language = language

    def table(self, table: Table) -> str:
        """Say what one table holds and what each row is."""
        parts = [table.description]
        if table.grain_statement:
            parts.append(_sentence(f"Grain: {table.grain_statement}"))
        if table.uri:
            found = relation.of(self.model, table)
            lead = "Each row is"
            if found is not None:
                start, goal = (c.physical for c in found.columns)
                lead = f"Each row links {start} to {goal} by"
            parts.append(self._meaning(lead, table.uri))
        parts += self._about(table.mappings)
        if table.unbound == UnboundReason.PENDING:
            parts.append("Its term is not in the ontology yet.")
        return _join(parts)

    def column(self, column: Column, place: analysis.Placement) -> str:
        """Say what one column holds, means and joins."""
        parts = [column.description]
        if column.uri:
            parts.append(self._meaning("Is", column.uri))
        parts += self._about(column.mappings)
        if column.unbound == UnboundReason.PENDING:
            parts.append("Its term is not in the ontology yet.")
        if column.determines:
            same = ", ".join(
                analysis.physical(ref) or ref.name for ref in column.determines
            )
            parts.append(f"The same in every row with one value: {same}.")
        when = analysis.as_of_words(column)
        if when:
            parts.append(f"The version in force on {when}.")
        if column.enum is not None:
            parts.append(self._codes(column.enum))
        if column.unit:
            parts.append(f"Unit: {column.unit}.")
        parts.append(_summing(column))
        parts.append(_per_row(column))
        if column.unit_from is not None:
            held = _physical(column, column.unit_from.name)
            parts.append(
                f"Each row has its own unit, in {held}: add up or compare "
                f"only rows with the same {held}."
            )
        joined = analysis.reference(column)
        if joined is not None:
            parts.append(
                f"Joins {place.dotted(joined.table)} on "
                f"{joined.key.physical}, many rows to one."
            )
        return _join(parts)

    def _entity(self, iri: str) -> tuple[str, str, str]:
        """Read a term's short name, name and definition."""
        if self.pinned is None:
            return iri, "", ""
        short = self.pinned.curie(iri)
        found = self.pinned.find(iri)
        if found is None:
            return short, "", ""
        digest, entity = found
        return (
            short,
            self._text(digest, entity.get("name")),
            self._text(digest, entity.get("definition")),
        )

    def _text(self, digest: Digest, texts: Mapping[str, str] | None) -> str:
        """Read a text in the asked language, or as the digest would."""
        if texts and self.language and texts.get(self.language):
            return str(texts[self.language])
        return digest.text(texts)

    def _iri(self, written: str) -> str:
        return self.model.expand(written) or written

    def _named(self, written: str) -> str:
        """Name a term: ``Shipment (acmeo:Shipment)``, or its short name."""
        short, name, _ = self._entity(self._iri(written))
        if self.pinned is None:
            short = written
        return f"{name} ({short})" if name else short

    def _meaning(self, lead: str, written: str) -> str:
        """Say what a binding is: its name, short name and definition."""
        named = self._named(written)
        definition = self._entity(self._iri(written))[2]
        if definition:
            return f"{lead} {named}: {_sentence(definition)}"
        return f"{lead} {named}."

    def _about(self, mappings: Mappings) -> list[str]:
        """Say what a table or column is about, short of being it."""
        return [
            f"{GRADES[grade]}: {self._named(written)}."
            for grade, written in mappings.items()
        ]

    def _codes(self, enum: Enumeration) -> str:
        """List a column's codes, each with the term it means."""
        values = enum.values
        shown = []
        for value in values[:MAX_CODES]:
            name = ""
            if value.meaning:
                name = self._entity(self._iri(value.meaning))[1]
            name = name or value.title or ""
            said = f"{value.text} = {name}" if name else value.text
            shown.append(f"{said} ({value.unit})" if value.unit else said)
        more = len(values) - MAX_CODES
        tail = f"; and {more} more" if more > 0 else ""
        lead = "Codes"
        if enum.uri:
            lead += f", each a kind of {self._named(enum.uri)}"
        return f"{lead}: {'; '.join(shown)}{tail}."


def _per_row(column: Column) -> str:
    """Say which columns tell what this one holds, if it differs per row."""
    if not column.means_from:
        return ""
    said = [_physical(column, ref.name) for ref in column.means_from]
    named = words.listed(said)
    if not column.is_measure:
        return f"What it is differs per row: see {named}."
    return (
        f"What this number is differs per row: see {named}. Add up or compare "
        f"only rows with the same {named}."
    )


def _summing(column: Column) -> str:
    """Say what a measure must not be summed over, if anything."""
    if column.additivity == Additivity.NON_ADDITIVE:
        return "Do not sum."
    if column.additivity != Additivity.SEMI_ADDITIVE:
        return ""
    over = ", ".join(
        _physical(column, r.name) for r in column.semi_additive_keys
    )
    instead = analysis.instead_of_sum(column)
    take = f"; {instead}" if instead else ""
    return f"Do not sum across {over}{take}."


def _physical(column: Column, name: str) -> str:
    """Name a column of the same table as the database does."""
    found = column.table.column(name)
    return found.physical if found is not None else name


def _sentence(text: str) -> str:
    """End a text with a full stop unless it ends with one already."""
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _join(parts: list[str]) -> str:
    """Join the parts that say something into one paragraph."""
    return " ".join(_sentence(p) for p in parts if p and p.strip())


def _set(
    engine: str, schema: str, table: str, column: str | None, text: str
) -> list[str]:
    """Render the statement setting one comment."""
    if engine == "sqlserver":
        return _described(schema, table, column, text)
    target = qualified(schema, table)
    if column is None:
        return [f"COMMENT ON TABLE {target} IS {literal(text)};"]
    return [f"COMMENT ON COLUMN {target}.{quoted(column)} IS {literal(text)};"]


def _described(
    schema: str, table: str, column: str | None, text: str
) -> list[str]:
    """Set SQL Server's ``MS_Description``, replacing any already set.

    SQL Server has no ``COMMENT ON``. A description is an extended property,
    and adding one that exists is an error, so the file drops it first: run
    twice, it gives the same database as run once.
    """
    text = _held("sqlserver", text)
    obj = "N" + literal(
        f"{_bracketed(schema)}.{_bracketed(table)}"
        if schema
        else _bracketed(table)
    )
    # The procedure takes a name or a variable and not a call, so without
    # a schema the file declares the default one at its top, as `@schema`.
    owner = f"N{literal(schema)}" if schema else "@schema"
    levels = (
        f"@level0type = N'SCHEMA', @level0name = {owner}, "
        f"@level1type = N'TABLE', @level1name = N{literal(table)}"
    )
    minor = "0"
    if column is not None:
        name = "N" + literal(column)
        levels += f", @level2type = N'COLUMN', @level2name = {name}"
        minor = f"COLUMNPROPERTY(OBJECT_ID({obj}), {name}, 'ColumnId')"
    named = "@name = N'MS_Description'"
    # Every name in it is rendered by `literal`, never pasted in.
    exists = (
        "IF EXISTS (SELECT 1 FROM sys.extended_properties"  # noqa: S608
        f" WHERE class = 1 AND major_id = OBJECT_ID({obj})"
        f" AND minor_id = {minor} AND name = N'MS_Description')"
    )
    value = f"@value = N{literal(text)}"
    return [
        exists,
        f"    EXEC sys.sp_dropextendedproperty {named}, {levels};",
        f"EXEC sys.sp_addextendedproperty {named}, {value}, {levels};",
    ]


def _bracketed(name: str) -> str:
    """Quote an identifier the way ``OBJECT_ID`` reads it in any session."""
    return "[" + name.replace("]", "]]") + "]"
