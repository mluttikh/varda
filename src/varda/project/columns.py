"""Another name for one column, a measure or a role, wherever it is written.

A table names its own columns in its grain, its keys, its hierarchies and its
example rows, and another table may name them in a hierarchy that goes through
it. :func:`places` finds all of those; the rest is as for a table's name, in
:mod:`~varda.project.changes`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import fields, reader, source, words
from .changes import (
    Change,
    ChangeError,
    after_change,
    kind_and_name,
    physical_names,
    readable,
    title_of,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .reader import Project
    from .source import Path, Source

#: What a short form stands for, by the section it is in.
SHORT = {"dimensions": "to"}


@dataclass
class _Places:
    """Where a name is in one file: as a value, and as a key."""

    values: dict[Path, str] = field(default_factory=dict)
    keys: dict[Path, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _Name:
    """One name of one table, before and after."""

    table: str
    #: Whether it is a dimension it references, whose column is ``…_key``.
    link: bool
    old: str
    new: str

    def column(self, name: str) -> str:
        """Say what the column is called in the model."""
        return reader.link_column(name) if self.link else name


def rename(  # noqa: PLR0913, PLR0917 - what the form knows of the column
    project: Project, file: str, section: str, old: str, name: str, title: str
) -> Change:
    """Give a column, a measure or a role another name, wherever it is.

    ``title`` is what people typed, kept when the name does not read like it.
    """
    readable(project)
    doc = project.tables.get(file)
    entries = doc.data.get(section) if doc else None
    if (
        doc is None
        or section not in {"dimensions", "measures", *fields.COLUMNS.values()}
        or not isinstance(entries, Mapping)
        or old not in entries
    ):
        msg = f"there is no {old} in {file}"
        raise ChangeError(msg)
    if section != "dimensions" and old in fields.derived(doc.data):
        msg = f"varda names {old} itself, after the table or its SCD type"
        raise ChangeError(msg)
    table = kind_and_name(doc.data)[1]
    what = _Name(table, section == "dimensions", old, name)
    _free(project, doc, what)
    change = Change(file=file)
    for rel, other in project.tables.items() if name != old else ():
        found = places(other.data, what, own=rel == file)
        if found.values or found.keys:
            change.texts[rel] = source.edit(
                other.text, found.values, found.keys
            )
            if rel != file:
                change.users.append(title_of(project, rel))
    text = change.texts.get(file, doc.text)
    shown = title if title and title != words.spoken(name) else ""
    details = entries[old]
    had = details.get("title") if isinstance(details, Mapping) else None
    if shown or had:
        # One that is there already may say what the name does too.
        short = SHORT.get(section, "type")
        text = source.titled(
            text, (section, name), title or words.spoken(name), short
        )
    change.texts[file] = text
    after = after_change(project, change)
    now = after.model.table(table)
    if now is None or now.column(what.column(name)) is None:
        msg = f"{name} could not be written; change it by hand"
        raise ChangeError(msg)
    change.physical = physical_names(project, table, after, table)
    return change


def _free(project: Project, doc: Source, what: _Name) -> None:
    """Refuse a name that is no name, or that the table has already."""
    if fields.WORD.fullmatch(what.new) is None:
        msg = "give it a name of letters and digits, starting with a letter"
        raise ChangeError(msg)
    if what.new == what.old:
        return
    table = project.model.table(what.table)
    taken = {c.name for c in table.columns} if table else set()
    if what.new in fields.names_in(doc.data) or what.column(what.new) in taken:
        msg = f"this table already has a column {what.new}"
        raise ChangeError(msg)


def places(data: Mapping[str, Any], what: _Name, *, own: bool) -> _Places:
    """Find every place in a file that means this column."""
    out = _Places()
    if own:
        out.values.update(dict.fromkeys(_named(data, what), what.new))
        out.keys.update(dict.fromkeys(_keyed(data, what), what.new))
    out.values.update(_in_hierarchies(data, what, own=own))
    out.values.update(_in_as_of(data, what, own=own))
    return out


def _keyed(data: Mapping[str, Any], what: _Name) -> Iterator[Path]:
    """Where the name stands before a colon: its entry, and example rows."""
    for part in ("dimensions", fields.columns_in(data), "measures"):
        found = data.get(part)
        if isinstance(found, Mapping) and what.old in found:
            yield (part, what.old)
    rows = data.get("examples")
    for i, row in enumerate(rows if isinstance(rows, list) else ()):
        if isinstance(row, Mapping) and what.old in row:
            yield ("examples", str(i), what.old)


def _named(data: Mapping[str, Any], what: _Name) -> Iterator[Path]:
    """Where one of the table's own fields holds the name."""
    for key in ("grain_columns", "natural_key"):
        yield from _listed(data.get(key), (key,), what.old)
    keys = data.get("alternate_keys")
    for name, held in keys.items() if isinstance(keys, Mapping) else ():
        at: Path = ("alternate_keys", str(name))
        if isinstance(held, Mapping):
            yield from _listed(held.get("columns"), (*at, "columns"), what.old)
        else:
            yield from _listed(held, at, what.old)
    own = fields.columns_in(data)
    for part, key in (
        (own, "previous_of"),
        (own, "determines"),
        ("dimensions", "determines"),
        ("measures", "not_additive_over"),
    ):
        found = data.get(part)
        for name, held in found.items() if isinstance(found, Mapping) else ():
            if isinstance(held, Mapping):
                at = (part, str(name), key)
                yield from _listed(held.get(key), at, what.old)
    for part in (own, "measures"):
        found = data.get(part)
        for name, held in found.items() if isinstance(found, Mapping) else ():
            if isinstance(held, Mapping):
                yield from _per_row(held, (part, str(name)), what.old)


def _per_row(held: Mapping[str, Any], at: Path, name: str) -> Iterator[Path]:
    """Where a column says what tells its meaning or its unit in each row."""
    for key in ("unit", "means"):
        said = held.get(key)
        if isinstance(said, Mapping):
            yield from _listed(said.get("from"), (*at, key, "from"), name)


def _listed(value: Any, path: Path, name: str) -> Iterator[Path]:
    """Find a name that stands alone or in a list."""
    if isinstance(value, list):
        for i, one in enumerate(value):
            if str(one) == name:
                yield (*path, str(i))
    elif value is not None and str(value) == name:
        yield path


def _in_hierarchies(
    data: Mapping[str, Any], what: _Name, *, own: bool
) -> Iterator[tuple[Path, str]]:
    """Find the name in the drill paths, each with what it becomes."""
    found = data.get("hierarchies")
    for name, held in found.items() if isinstance(found, Mapping) else ():
        at: Path = ("hierarchies", str(name))
        short = not isinstance(held, Mapping)
        details = {"path": held} if short else held
        flat = details.get("flattened_in")
        if isinstance(flat, Mapping):
            if str(flat.get("bridge")) == what.table:
                for key in ("from", "to") if what.link else ("depth",):
                    if str(flat.get(key)) == what.old:
                        yield (*at, "flattened_in", key), what.new
            continue
        if own and what.link and str(details.get("tree")) == what.old:
            yield (*at, "tree"), what.new
        path = str(details.get("path") or "")
        steps = [_step(data, s, what, own=own) for s in path.split(">")]
        if ">".join(steps) != path:
            yield at if short else (*at, "path"), ">".join(steps)


def _in_as_of(
    data: Mapping[str, Any], what: _Name, *, own: bool
) -> Iterator[tuple[Path, str]]:
    """Find the name in ``as_of``, alone or as ``month.last_day``."""
    links = data.get("dimensions")
    if not isinstance(links, Mapping):
        return
    for name, held in links.items():
        said = held.get("as_of") if isinstance(held, Mapping) else None
        if said is None:
            continue
        head, dot, tail = str(said).partition(".")
        link = links.get(head)
        to = link.get("to") if isinstance(link, Mapping) else link
        if own and head == what.old:
            head = what.new
        if dot and str(to) == what.table and tail == what.old:
            tail = what.new
        if f"{head}{dot}{tail}" != str(said):
            yield ("dimensions", str(name), "as_of"), f"{head}{dot}{tail}"


def _step(data: Mapping[str, Any], step: str, what: _Name, *, own: bool) -> str:
    """Rename within one step, such as ``country.name by country_code``."""
    spec, by, key = step.partition(" by ")
    head, dot, tail = spec.partition(".")
    #: Whose column the last word is: this table's, or the one it goes to.
    there = own
    if dot:
        links = data.get("dimensions")
        link = links.get(head.strip()) if isinstance(links, Mapping) else None
        to = link.get("to") if isinstance(link, Mapping) else link
        there = str(to) == what.table
        tail = _word(tail, what, in_model=True) if there else tail
    if own:
        # A step names a dimension by its role only before a dot.
        head = _word(head, what, in_model=False)
    if there:
        key = _word(key, what, in_model=True)
    return f"{head}{dot}{tail}{by}{key}"


def _word(text: str, what: _Name, *, in_model: bool) -> str:
    """Put the new name for the old one, and leave the spaces around it."""
    old, new = what.old, what.new
    if in_model:
        old, new = what.column(old), what.column(new)
    return re.sub(rf"^(\s*){re.escape(old)}(\s*)$", rf"\g<1>{new}\g<2>", text)
