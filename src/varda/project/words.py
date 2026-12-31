"""Saying what the model holds: the term for it, and what the term means."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from varda import analysis
from varda.snapshot import Additivity, Column, ColumnRole, Table

from . import fields

if TYPE_CHECKING:
    from collections.abc import Iterable

    from varda.snapshot import Model, Ref

_SPLIT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

_END = re.compile(r"(?<=[.!?])(?<!\.[A-Za-z]\.) (?![a-z])")

KIND = {"DIMENSION": "Dimension", "FACT": "Fact", "BRIDGE": "Bridge"}
GRADE = {
    "is": "",
    "exact": "",
    "close": "close to",
    "related": "related to",
    "narrow": "wider than",
    "broad": "a kind of",
    "unqualified": "see",
}
ENTITY = {
    "term": "Term",
    "class": "Class",
    "object": "Relationship",
    "individual": "Individual",
    "group": "Group of terms",
}
#: The statuses worth a mark beside a term: approved is the usual one.
MARKED = frozenset({"draft", "deprecated", "withdrawn"})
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


def titles(columns: Iterable[Column]) -> str:
    """Say what people call each of several columns, in one line."""
    return ", ".join(map(title, columns))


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


def first_sentence(text: str) -> str:
    """Read a text's first sentence, for a list.

    An abbreviation such as "U.S." doesn't end it, and neither does a full
    stop that goes on without a capital.
    """
    return _END.split(" ".join(text.split()), maxsplit=1)[0]


def listed(names: list[str], word: str = "and") -> str:
    """Join names as a sentence does."""
    if len(names) < 2:  # noqa: PLR2004
        return "".join(names)
    return f"{', '.join(names[:-1])} {word} {names[-1]}"


def choice(name: str, value: object) -> tuple[str, str]:
    """Give a choice of one of varda's own table fields: its term, its help.

    From the field's own declaration, so the site and the form explain a
    periodic snapshot in the same words.
    """
    declared = fields.core()["table"][name]
    key = str(value).removeprefix("TYPE_").lower()
    return declared.labels.get(key, key), declared.choices.get(key, "")


def kind_of_value(column: Column) -> str:
    """Name a column's type, with its size: ``Decimal (18,2)``."""
    if column.enum is not None:
        return f"One of {len(column.enum.values)} codes"
    names = dict(fields.DATATYPES.values())
    label = names.get(column.range, column.range)
    if column.range == "string" and column.max_length is not None:
        return f"{label} ({column.max_length})"
    if column.range == "decimal" and column.precision is not None:
        return f"{label} ({column.precision},{column.scale or 0})"
    return label


def held(written: str) -> str:
    """Name a type as it is written: ``text(12)`` as ``Text (12)``."""
    found = fields.DATATYPE.fullmatch(written)
    if found is None:
        return written
    base, *sizes = found.groups()
    label = fields.DATATYPES.get(base, ("", base))[1]
    size = ",".join(s for s in sizes if s)
    return f"{label} ({size})" if size else label


def limits(column: Column) -> str:
    """Say between which values a number lies."""
    low, high = column.minimum_value, column.maximum_value
    if low is not None and high is not None:
        return f"{low} to {high}"
    if low is not None:
        return f"minimum {low}"
    return f"maximum {high}" if high is not None else ""


def unit_column(column: Column) -> str:
    """Say what people call the column with each row's unit: "currency"."""
    ref = column.unit_from
    if ref is None:
        return ""
    return within(ref.target) if ref.target else ref.name


def unit(column: Column) -> str:
    """Say what a number is in: "EUR", or "in the row's currency"."""
    per_row = unit_column(column)
    if per_row:
        return f"in the row's {per_row}"
    codes = analysis.unit_codes(column)
    if codes is not None:
        return f"in the unit of its {within(codes)}"
    return column.unit or ""


def named(refs: Iterable[Ref[Column]]) -> str:
    """Name some columns as people call them: "name and mode"."""
    return listed([within(r.target) if r.target else r.name for r in refs])


def sums(column: Column) -> tuple[str, str, str]:
    """Say over what a measure sums: how it looks, the term, and what it is."""
    look, term, said = _sums(column)
    per_row = named(analysis.alike(column))
    if not per_row:
        return look, term, said
    if column.additivity == Additivity.ADDITIVE:
        look, said = "partly", "Sum over every other dimension."
    does = (
        "Compare"
        if column.additivity == Additivity.NON_ADDITIVE
        else "Add up or compare"
    )
    return look, term, f"{said} {does} only rows with the same {per_row}."


def _sums(column: Column) -> tuple[str, str, str]:
    if column.additivity == Additivity.ADDITIVE:
        return "yes", "Additive", "Sum over every dimension."
    if column.additivity == Additivity.SEMI_ADDITIVE:
        over = [
            within(r.target) if r.target else r.name
            for r in column.semi_additive_keys
        ]
        named = listed(over) or "some dimensions"
        take = analysis.instead_of_sum(column, named)
        tail = f"; {take}" if take else ""
        said = f"Do not sum over {named}{tail}."
        return "partly", "Semi-additive", said
    if column.additivity == Additivity.NON_ADDITIVE:
        return "no", "Non-additive", "Never sum."
    return "unsaid", "Additivity unknown", "Nobody said over what it sums."


def as_of(column: Column) -> str:
    """Name what a version goes by, and which date of it: Month (Last day)."""
    when = column.as_of.target if column.as_of else None
    date = analysis.as_of_date(column)
    if when is None or date is None or date is when:
        return title(when) if when else ""
    return f"{title(when)} ({title(date)})"


def is_machinery(column: Column) -> bool:
    """Say whether a column is there for the database, not for a reader."""
    return column.role in {ColumnRole.SURROGATE_KEY, ColumnRole.DURABLE_KEY}


def meanings(model: Model, element: Any) -> list[dict[str, str]]:
    """Read what an element means: each term with its name and definition."""
    written = [("is", element.uri)] if element.uri else []
    written += list(element.mappings.items())
    return [
        {**entry(model, term), "grade": GRADE[grade]} for grade, term in written
    ]


def entry(model: Model, term: str) -> dict[str, str]:
    """Read one term the pinned vocabulary may have, with its definition."""
    pinned = model.registry.pinned
    iri = model.expand(term) or term
    # A whole address has no short name in it: `//example.org/x` is none.
    short = "" if "://" in term else term.partition(":")[2]
    out = {
        "grade": "",
        "curie": term,
        "iri": iri,
        "name": short or term,
        "definition": "",
        "page": "",
        "status": "",
        "kind": "",
    }
    found = pinned.find(iri) if pinned is not None else None
    if found is not None:
        digest, entity = found
        page = entity.get("page")
        out["name"] = digest.text(entity.get("name")) or out["name"]
        out["definition"] = digest.text(entity.get("definition"))
        out["status"] = str(entity.get("status") or "")
        out["kind"] = str(entity.get("kind") or "")
        if page and digest.site:
            out["page"] = f"{digest.site}{page}"
    return out


def names_of(model: Model, iris: Iterable[str]) -> list[str]:
    """List every name of some terms, and of the terms they stand beside.

    A class has one name, and the term it models has the others: "Shipment"
    and "consignment". Names in every language, and those that only a search
    knows.
    """
    pinned = model.registry.pinned
    out: dict[str, None] = {}
    for iri in with_terms(model, iris):
        found = pinned.find(iri) if pinned is not None else None
        if found is None:
            continue
        entity = found[1]
        out.update(dict.fromkeys((entity.get("name") or {}).values()))
        for key in ("otherNames", "searchNames"):
            for names in (entity.get(key) or {}).values():
                out.update(dict.fromkeys(names))
    return list(out)


def known_as(model: Model, element: Table | Column) -> list[str]:
    """List what people call a table or column: by its aliases and its terms.

    A term that no pinned digest holds has only the name it is written with.
    """
    found = meanings(model, element)
    names = [*element.aliases, *(t["name"] for t in found)]
    names += names_of(model, [t["iri"] for t in found])
    return list(dict.fromkeys(names))


def with_terms(model: Model, iris: Iterable[str]) -> list[str]:
    """Add the terms that classes and properties model, each once."""
    pinned = model.registry.pinned
    out: dict[str, None] = {}
    for iri in iris:
        out[iri] = None
        found = pinned.find(iri) if pinned is not None else None
        if found is not None:
            out.update(dict.fromkeys(found[1].get("terms") or []))
    return list(out)


def relationship(model: Model, column: Column) -> str:
    """Say how many rows each side of a join has, as the vocabulary has it.

    "Many-to-one: exactly one Shipper per Shipment; …", from the digest
    (since termloom 0.14), or "" when the column joins nothing, does not
    mean a relationship, or the digest doesn't say.
    """
    pinned = model.registry.pinned
    if column.references is None or not column.uri or pinned is None:
        return ""
    found = pinned.find(model.expand(column.uri) or column.uri)
    said = found[1].get("relationship") if found is not None else None
    if not isinstance(said, dict) or not said.get("text"):
        return ""
    shape = str(said.get("shape") or "").capitalize()
    return sentence(f"{shape}: {said['text']}" if shape else said["text"])
