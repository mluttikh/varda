"""Saying what the model holds in words a reader outside the team knows."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from varda.snapshot import (
    Additivity,
    Column,
    ColumnRole,
    FactType,
    SlowlyChangingType,
    Table,
)

if TYPE_CHECKING:
    from varda.snapshot import Model

_SPLIT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

KIND = {"DIMENSION": "Dimension", "FACT": "Fact", "BRIDGE": "Bridge"}
WRITTEN = {
    FactType.TRANSACTION: "A row is written when something happens.",
    FactType.PERIODIC_SNAPSHOT: "Rows are written once per period, as a "
    "measurement at that moment.",
    FactType.ACCUMULATING_SNAPSHOT: "A row is written once per process, and "
    "updated as the process moves along.",
    FactType.FACTLESS: "A row is written when something happens. There is "
    "nothing to measure, only to count.",
}
CHANGES = {
    SlowlyChangingType.TYPE_0: "Values never change.",
    SlowlyChangingType.TYPE_1: "When a value changes, only the latest is kept.",
    SlowlyChangingType.TYPE_2: "When a value changes, a new version is "
    "added, so older facts keep what held at the time.",
}
GRADE = {
    "is": "",
    "exact": "",
    "close": "close to",
    "related": "related to",
    "narrow": "wider than",
    "broad": "a kind of",
    "unqualified": "see",
}
AGGREGATE = {
    "LAST": "take the last value instead",
    "FIRST": "take the first value instead",
    "MIN": "take the lowest value instead",
    "MAX": "take the highest value instead",
    "AVERAGE": "take the average instead",
}
UNBOUND = {
    "TECHNICAL": "Technical: it has no meaning outside the database.",
    "PENDING": "Wanted: the vocabulary has no term for this yet.",
    "EXTERNAL": "Means something that is defined elsewhere.",
    "OUT_OF_SCOPE": "Outside the vocabulary, on purpose.",
}


def spoken(name: str) -> str:
    """Write a name as words: ``StorageLocation`` as "Storage location"."""
    words = _SPLIT.sub(" ", name).replace("_", " ").split()
    text = " ".join(
        w if w.isupper() and len(w) > 1 else w.lower() for w in words
    )
    return text[:1].upper() + text[1:]


def title(element: Table | Column) -> str:
    """Say what people call a table or a column."""
    if element.title:
        return element.title
    name = element.name
    if isinstance(element, Column):
        if element.references is not None:
            name = name.removesuffix("_key")
        if element.unit:
            # The unit is shown beside the name wherever it matters.
            name = name.removesuffix(f"_{element.unit.lower()}")
    return spoken(name)


def within(element: Table | Column) -> str:
    """Name an element in the middle of a sentence: "SKU description"."""
    return " ".join(
        word if word[1:] != word[1:].lower() else word.lower()
        for word in title(element).split()
    )


def sentence(text: str) -> str:
    """Start with a capital and end with a full stop."""
    text = " ".join(text.split())
    if not text:
        return ""
    text = text[:1].upper() + text[1:]
    return text if text[-1] in ".!?" else f"{text}."


def listed(names: list[str], word: str = "and") -> str:
    """Join names as a sentence does."""
    if len(names) < 2:  # noqa: PLR2004
        return "".join(names)
    return f"{', '.join(names[:-1])} {word} {names[-1]}"


def kind_of_value(column: Column) -> str:
    """Say what a column holds, without a type's name."""
    if column.enum is not None:
        return f"One of {len(column.enum.values)} codes"
    plain = {
        "integer": "Whole number",
        "date": "Date",
        "datetime": "Date and time",
        "time": "Time of day",
        "boolean": "Yes or no",
        "uuid": "Unique identifier",
        "uri": "Web address",
        "float": "Approximate number",
        "double": "Approximate number",
    }
    if column.range == "string":
        if column.max_length is None:
            return "Text"
        return f"Text, up to {column.max_length} characters"
    if column.range == "decimal":
        digits = column.scale or 0
        if not digits:
            return "Number"
        return f"Number, {digits} decimal{'s' if digits > 1 else ''}"
    return plain.get(column.range, column.range)


def held(written: str) -> str:
    """Say what a type holds, as it is written: ``text(12)``."""
    found = re.fullmatch(r"(\w+)(?:\((\d+)(?:\s*,\s*(\d+))?\))?", written)
    if found is None:
        return written
    base, first, second = found.groups()
    if base == "text":
        return f"Text, up to {first} characters" if first else "Text"
    if base == "decimal":
        digits = int(second or 0)
        return f"Number, {digits} decimal{'s' if digits > 1 else ''}"
    known = {
        "integer": "Whole number",
        "date": "Date",
        "timestamp": "Date and time",
        "boolean": "Yes or no",
    }
    return known.get(base, base)


def limits(column: Column) -> str:
    """Say between which values a number lies."""
    low, high = column.minimum_value, column.maximum_value
    if low is not None and high is not None:
        return f"from {low} to {high}"
    if low is not None:
        return f"{low} or more"
    return f"{high} or less" if high is not None else ""


def sums(column: Column) -> tuple[str, str]:
    """Say whether a measure adds up: a short answer, and how."""
    if column.additivity == Additivity.ADDITIVE:
        return "yes", "Add it up over anything."
    if column.additivity == Additivity.SEMI_ADDITIVE:
        over = [
            within(r.target) if r.target else r.name
            for r in column.semi_additive_keys
        ]
        take = AGGREGATE.get(str(column.semi_additive_aggregate), "")
        tail = f"; {take}" if take else ""
        return "partly", f"Add it up, but not over {listed(over)}{tail}."
    if column.additivity == Additivity.NON_ADDITIVE:
        return "no", "Never add it up."
    return "", "Nobody said whether it may be added up."


def is_machinery(column: Column) -> bool:
    """Say whether a column is there for the database, not for a reader."""
    return column.role in {ColumnRole.SURROGATE_KEY, ColumnRole.DURABLE_KEY}


def meanings(model: Model, element: Any) -> list[dict[str, str]]:
    """Read what an element means: each term with its name and definition."""
    pinned = model.registry.pinned
    written = [("is", element.uri)] if element.uri else []
    written += list(element.mappings.items())
    out = []
    for grade, term in written:
        iri = model.expand(term) or term
        entry = {
            "grade": GRADE[grade],
            "curie": term,
            "iri": iri,
            "name": term.partition(":")[2] or term,
            "definition": "",
            "page": "",
            "status": "",
            "kind": "",
        }
        found = pinned.find(iri) if pinned is not None else None
        if found is not None:
            digest, entity = found
            page = entity.get("page")
            entry["name"] = digest.text(entity.get("name")) or entry["name"]
            entry["definition"] = digest.text(entity.get("definition"))
            entry["status"] = str(entity.get("status") or "")
            entry["kind"] = str(entity.get("kind") or "")
            if page and digest.site:
                entry["page"] = f"{digest.site}{page}"
        out.append(entry)
    return out
