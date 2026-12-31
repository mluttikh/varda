"""Documentation generation.

Emits one Markdown reference for the whole model. The audience is an analyst
deciding whether a table answers their question, so the ordering is facts
first — a fact is what someone starts from — and the grain sentence is given
the most prominent position it can have.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from . import analysis
from .snapshot import (
    Additivity,
    HierarchyKind,
    ReferencedKey,
)

if TYPE_CHECKING:
    from .ext import Context
    from .snapshot import Column, Hierarchy, Level, Model, Table
    from .vocabulary import Vocabulary

#: Below this, a level identifies itself and there is nothing to qualify.
IDENTITY_IS_COMPOUND = 2

#: How each additivity reads to the person deciding whether to sum. Keyed by
#: the enum and read by subscript, so a value added to `Additivity` without
#: a phrase here is a `KeyError` in the suite rather than a page that prints
#: the raw name and reads as though it meant to.
ADDITIVITY = {
    Additivity.ADDITIVE: "sums across every dimension",
    Additivity.SEMI_ADDITIVE: "does not sum across",
    Additivity.NON_ADDITIVE: "never sum; recompute from components",
}


def _cell(text: str) -> str:
    """Render text so it stays inside one cell of a Markdown table.

    A row is one line split on `|`, so a description holding either is a
    row with more cells than the header, or a row cut short and the rest of
    it printed as a paragraph. Line breaks collapse to spaces, and a pipe is
    escaped — which GFM honors inside a code span too, so a physical name
    holding one stays one cell.
    """
    return " ".join(text.split()).replace("|", "\\|")


def _shown(value: object) -> str:
    """Write an extension's value as text a reader takes in at a glance.

    A list joined with commas, a structured value as its fields, a date in
    ISO 8601 and a flag as YAML writes it. Not escaped here: the caller
    puts it in a cell.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dict):
        return ", ".join(f"{k}: {_shown(v)}" for k, v in value.items())
    if isinstance(value, list):
        return ", ".join(_shown(v) for v in value)
    return str(value)


def _tagged(prefix: str, values: dict[str, object]) -> list[tuple[str, str]]:
    """Pair each of one extension's annotations with its value, as text."""
    return [(f"`{prefix}:{n}`", _shown(v)) for n, v in values.items()]


def _extended(table: Table, vocabulary: Vocabulary) -> list[str]:
    """Render a table's extension annotations as a table of their own.

    A table rather than more lines among the facts: an organization's
    catalogue may put six or more on every table, and a line apiece runs
    into one paragraph. What :func:`varda.analysis.extension_annotations`
    chooses, which is what the module's ``info`` carries.
    """
    found = analysis.extension_annotations(table, "table", vocabulary)
    rows = [
        f"| {tag} | {_cell(text)} |"
        for prefix, values in found.items()
        for tag, text in _tagged(prefix, values)
    ]
    if not rows:
        return []
    return [
        "**Extension annotations:**",
        "",
        "| Annotation | Value |",
        "| --- | --- |",
        *rows,
        "",
    ]


def _semi_additive(column: Column, phrase: str) -> str:
    """Finish a semi-additive measure's phrase with what it cannot cross.

    The keys as written, and what to do instead where the model says so.
    """
    names = [f"`{ref.name}`" for ref in column.semi_additive_keys if ref.name]
    if names:
        phrase = f"{phrase} {', '.join(names)}"
    instead = analysis.instead_of_sum(column)
    return f"{phrase}; {instead}" if instead else phrase


def _reaches(column: Column) -> list[str]:
    """Name the other table or column a column is defined by, if any.

    What a foreign key reaches, and by which key if not the usual one; and
    the attribute a previous value holds the earlier value of.
    """
    out: list[str] = []
    if column.references is not None and column.references.name:
        target = f"→ `{column.references}`"
        if column.lands_on == ReferencedKey.DURABLE_KEY:
            target = f"{target}, by its durable key"
        out.append(target)
    if column.previous_of is not None and column.previous_of.name:
        out.append(f"`{column.previous_of}` before its last change")
    when = analysis.as_of_words(column)
    if when:
        out.append(f"the version in force on {when}")
    if column.determines:
        named = ", ".join(f"`{ref}`" for ref in column.determines)
        out.append(f"each has one {named}")
    return out


def _summed(column: Column, additivity: Additivity) -> str:
    """Say how a measure is summed, and whether its table said so for it."""
    phrase = ADDITIVITY[additivity]
    if additivity == Additivity.SEMI_ADDITIVE:
        phrase = _semi_additive(column, phrase)
    if column.additivity_from_table:
        # Said, so a reader can tell a measure somebody classified from one
        # its table classified for it.
        phrase += " (the table's default)"
    return phrase


def _per_row(column: Column) -> list[str]:
    """Say what a column gets from others: what it is, and its unit."""
    notes = []
    if column.means_from:
        told = " and ".join(f"`{ref}`" for ref in column.means_from)
        also = "; add up or compare only rows with the same"
        tail = f"{also} {told}" if column.is_measure else ""
        notes.append(f"what it is differs per row: see {told}{tail}")
    if column.unit_from is not None:
        notes.append(
            f"unit: in `{column.unit_from}`; add up or compare only rows "
            "with the same one"
        )
    return notes


def _columns(table: Table, vocabulary: Vocabulary) -> list[str]:
    rows = [
        "| Column | Role | Type | Notes |",
        "| --- | --- | --- | --- |",
    ]
    for column in table.columns:
        notes = _reaches(column)
        if column.additivity:
            notes.append(_summed(column, column.additivity))
        if column.unit:
            notes.append(f"unit: `{column.unit}`")
        notes += _per_row(column)
        if analysis.bounds(column) != (None, None):
            notes.append(analysis.within(column))
        # The width, for the person writing the query rather than the one
        # reading the DDL. Spelled out rather than shown as `VARCHAR(80)`,
        # because this page describes the model and the SQL type is one
        # generator's rendering of it.
        if column.max_length is not None:
            notes.append(f"at most {column.max_length} characters")
        if column.precision is not None:
            kept = f"{column.precision} digits"
            if column.scale is not None:
                kept += f", {column.scale} after the point"
            notes.append(kept)
        # Before the description, with the other facts: a column's own
        # classification is what a reader scans the column for.
        found = analysis.extension_annotations(column, "column", vocabulary)
        notes += [
            f"{tag} {text}"
            for prefix, values in found.items()
            for tag, text in _tagged(prefix, values)
        ]
        if column.description:
            notes.append(column.description)
        cells = (
            f"`{column.physical}`",
            column.role or "—",
            column.range,
            "; ".join(notes) or "—",
        )
        rows.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    return rows


def _level(level: Level) -> str:
    """Render one drill-path step.

    Falls back to what was written when the level does not resolve, so a
    model that has not passed `check` still documents rather than raising.
    """
    if level.column is None:
        return f"`{level.spec}`"
    if level.via is not None and level.via.references is not None:
        return f"`{level.via.references}.{level.column.name}`"
    return f"`{level.column.name}`"


def _identity_note(hierarchy: Hierarchy) -> str | None:
    """Say what the finest level needs beside it to name one member.

    The concepts page argues that what names a level is not what identifies
    it — `city_name` holds "Springfield" for cities in three states — and
    the drill path, which is a list of names, cannot show that.
    :func:`varda.analysis.identities` can, and this says it.

    The identity is rendered whole rather than as the finest key plus what
    qualifies it, which reads wrong wherever a level declares a key: the
    merchandise path drills `brand → product_name` and is identified by
    `brand, gtin`, so naming `gtin` as the thing needing qualification put a
    column in the sentence that the path above it never mentions. The tuple
    is the answer, and stating it needs no cases.

    Only the finest level. Every coarser one's identity is a prefix of it,
    so listing them all repeats the same path at increasing lengths.
    """
    if not hierarchy.levels:
        return None
    identity = analysis.identities(hierarchy)[-1]
    if len(identity) < IDENTITY_IS_COMPOUND:
        return None  # the level identifies itself; nothing to qualify
    named = ", ".join(f"`{c.name}`" for c in identity)
    return (
        f"one member is {named} together — a name at one level "
        f"repeats under a different parent"
    )


def _path(hierarchy: Hierarchy) -> str:
    """Render how a hierarchy is drilled, by the kind of path it is."""
    match hierarchy.kind:
        case HierarchyKind.PARENT_CHILD:
            return f"a tree, each row's parent named by `{hierarchy.parent}`"
        case HierarchyKind.BRIDGED:
            path = (
                f"a tree, flattened into `{hierarchy.bridge}` "
                f"(`{hierarchy.ancestor}` → `{hierarchy.descendant}`"
            )
            depth = f", `{hierarchy.depth}` steps" if hierarchy.depth else ""
            return f"{path}{depth})"
        case _:
            path = " → ".join(_level(lv) for lv in hierarchy.levels)
            guarantees = [
                *(["strict"] if hierarchy.strict else []),
                *([] if hierarchy.complete else ["may skip levels"]),
            ]
            if guarantees:
                path = f"{path} ({', '.join(guarantees)})"
            return path


def _table(table: Table, vocabulary: Vocabulary) -> str:
    lines = [f"### {table.name}", ""]
    if table.description:
        lines += [table.description, ""]
    facts = [f"**Physical name:** `{table.physical}`"]
    # The sentence leads and the columns follow, because the audience for
    # this page is deciding whether a table answers their question and the
    # sentence is the part that tells them. The columns matter to whoever
    # writes the query afterwards, which is why they get their own label
    # rather than being folded into the same line.
    if table.grain_statement:
        facts.append(f"**Grain:** {table.grain_statement}")
    if table.grain:
        cols = ", ".join(f"`{c}`" for c in table.grain)
        facts.append(f"**Unique on:** {cols}")
    for key in () if table.is_dimension else table.unique_keys:
        cols = ", ".join(f"`{c.name}`" for c in key.columns)
        said = f" — {key.description}" if key.description else ""
        facts.append(f"**Also unique on:** {cols}{said}")
    if table.fact_type:
        facts.append(f"**Fact type:** {table.fact_type}")
    if table.scd:
        facts.append(f"**Slowly-changing:** {table.scd}")
    # Rendered coarsest-first with arrows, which is the direction a reader
    # drills rather than the direction the columns happen to be declared in.
    # A level reached through a foreign key is shown qualified by the table
    # it came from, because `country_name` alone leaves a reader looking for
    # a column this table does not have.
    for hierarchy in table.hierarchies:
        line = f"**Drill path** ({hierarchy.name}): {_path(hierarchy)}"
        if hierarchy.description:
            line = f"{line} — {hierarchy.description}"
        facts.append(line)
        note = _identity_note(hierarchy)
        if note:
            facts.append(f"**Unique within the path:** {note}")
    # A list, one fact an item. As lines alone they were one paragraph:
    # Markdown joins lines that no blank line parts, so the page read
    # "`fct_sale` Grain: one row per…" as a single run-on sentence. Two
    # trailing spaces would break the line where Markdown is strict, but an
    # editor strips them, and Python-Markdown has no other hard break.
    lines += [
        *(f"- {fact}" for fact in facts),
        "",
        *_extended(table, vocabulary),
        *_columns(table, vocabulary),
        "",
    ]
    return "\n".join(lines)


def generate(model: Model) -> str:
    """Render the model as a Markdown reference."""
    out = [
        "# Model reference",
        "",
        "Generated by varda. Do not edit.",
        "",
        f"Source: `{model.source.name}`",
        "",
    ]
    for heading, tables in (
        ("Facts", model.facts),
        ("Dimensions", model.dimensions),
        ("Bridges", model.bridges),
    ):
        if not tables:
            continue
        out += [f"## {heading}", ""]
        out += [_table(t, model.vocabulary) for t in tables]
    return "\n".join(out).rstrip() + "\n"


def run(ctx: Context) -> dict[str, str]:
    """Run this generator and return its artifacts."""
    return {"docs/model.md": generate(ctx.model)}
