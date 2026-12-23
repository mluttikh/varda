"""Which fields there are, and what may be written in each.

Varda's own fields come from ``core.yaml`` and a project's from its
``fields/`` folder, in one language. So an extension's field is completed,
checked, shown in the editor and published exactly as varda's own are.
"""

from __future__ import annotations

import difflib
import functools
import pathlib
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from . import source
from .source import Path, Problem

CORE = pathlib.Path(__file__).parent / "core.yaml"

#: The kinds of table, by the word a file starts with.
KINDS = ("dimension", "fact", "bridge")

#: What a project's own field may hold. Varda's own use a few more.
SIMPLE_TYPES = (
    "text",
    "long text",
    "integer",
    "decimal",
    "boolean",
    "date",
    "email",
    "link",
    "list",
)

#: The LinkML type the engine checks and publishes each as.
ENGINE_TYPES = {
    "integer": "integer",
    "decimal": "decimal",
    "boolean": "boolean",
    "date": "date",
}

#: Where a project's own field may be shown, apart from its own card.
SHOWN = ("badge", "column")

#: The keys a field may be declared with.
FIELD_KEYS = frozenset(
    {"title", "type", "required", "help", "choices", "pattern", "show"}
    | {"example"}
)

NAME = re.compile(r"[A-Z][A-Za-z0-9]*")
WORD = re.compile(r"[a-z][a-z0-9_]*")
DATATYPE = re.compile(r"([A-Za-z_]\w*)(?:\((\d+)(?:\s*,\s*(\d+))?\))?")

#: The types a column may have without anybody declaring them, with the
#: LinkML name of each and what the editor calls it.
DATATYPES = {
    "text": ("string", "Text"),
    "integer": ("integer", "Whole number"),
    "decimal": ("decimal", "Number with decimals"),
    "date": ("date", "Date"),
    "timestamp": ("datetime", "Date and time"),
    "time": ("time", "Time of day"),
    "boolean": ("boolean", "Yes or no"),
    "uuid": ("uuid", "Unique identifier (UUID)"),
    "float": ("float", "Approximate number"),
    "double": ("double", "Approximate number, more precise"),
    "uri": ("uri", "Web address"),
}

DRILL_KEYS = (
    "path",
    "description",
    "strict",
    "complete",
    "tree",
    "flattened_in",
)
GRADES = ("exact", "close", "related", "narrow", "broad")
REASONS = {
    "technical": "It is there for the machinery",
    "external": "It means something defined elsewhere",
    "out_of_scope": "The vocabulary leaves it out on purpose",
}
VERSION_COLUMNS = ("valid_from", "valid_to", "is_current", "version_number")
TAKES = ("last", "first", "min", "max", "average")
UNIT_KEYS = (
    "symbol",
    "ucum_code",
    "abbreviation",
    "descriptive_name",
    "exact_mappings",
)


@dataclass(frozen=True)
class Field:
    """One field: what it is called, what it may hold, where it shows."""

    name: str
    title: str
    type: str = "text"
    help: str = ""
    example: str = ""
    required: bool = False
    essential: bool = False
    choices: Mapping[str, str] = field(default_factory=dict)
    pattern: str = ""
    #: The kinds of table it is for; empty for all of them.
    kinds: tuple[str, ...] = ()
    show: str = ""

    def applies(self, kind: str) -> bool:
        """Say whether a table of this kind has the field."""
        return not self.kinds or kind in self.kinds


@dataclass(frozen=True)
class Group:
    """One file of ``fields/``: a project's own metadata on one subject."""

    name: str
    title: str
    help: str
    table: Mapping[str, Field]
    column: Mapping[str, Field]
    path: pathlib.Path | None = None


def _field(name: str, raw: Mapping[str, Any]) -> Field:
    kinds = raw.get("for", ())
    choices = raw.get("choices") or {}
    return Field(
        name=name,
        title=str(raw.get("title") or name.replace("_", " ").capitalize()),
        type=str(raw.get("type", "choice" if choices else "text")),
        help=str(raw.get("help") or ""),
        example=str(raw.get("example") or ""),
        required=raw.get("required") is True,
        essential=raw.get("essential") is True,
        choices={str(k): str(v or k) for k, v in choices.items()},
        pattern=str(raw.get("pattern") or ""),
        kinds=(kinds,) if isinstance(kinds, str) else tuple(kinds),
        show=str(raw.get("show") or ""),
    )


@functools.cache
def core() -> dict[str, dict[str, Field]]:
    """Read varda's own fields, by what they are on."""
    data = source.read(CORE).data
    return {
        part: {name: _field(name, raw) for name, raw in fields.items()}
        for part, fields in data.items()
    }


def own(doc: source.Source) -> tuple[Group, list[Problem]]:
    """Read one of a project's own field files, and what is wrong in it."""
    name = doc.path.stem
    problems = list(doc.problems)
    taken = {*KINDS, *core()["table"], *core()["column"], *core()["measure"]}
    if not WORD.fullmatch(name):
        problems.append(
            Problem((), f"name the file with lowercase letters, not {name}")
        )
    elif name in taken:
        problems.append(
            Problem((), f"{name} is one of varda's own fields; rename the file")
        )
    problems += _unknown(
        doc.data, ("title", "help", "table", "column"), (), "in a field file"
    )
    parts: dict[str, dict[str, Field]] = {"table": {}, "column": {}}
    for part, found in parts.items():
        declared = doc.data.get(part) or {}
        if not isinstance(declared, Mapping):
            problems.append(Problem((part,), "name the fields here"))
            continue
        for key, raw in declared.items():
            raw = raw if raw is not None else {}  # noqa: PLW2901
            problem = list(_declared(part, key, raw))
            problems += problem
            if isinstance(raw, Mapping):
                found[key] = _field(key, raw)
    group = Group(
        name=name,
        title=str(doc.data.get("title") or name.capitalize()),
        help=str(doc.data.get("help") or ""),
        table=parts["table"],
        column=parts["column"],
        path=doc.path,
    )
    return group, problems


def _declared(part: str, key: str, raw: Any) -> Iterator[Problem]:
    """Check how one field is declared."""
    path = (part, key)
    if not WORD.fullmatch(key):
        yield Problem(path, f"write {key} in lowercase, with _ for a space")
    if not isinstance(raw, Mapping):
        yield Problem(path, "say what the field is, such as type: text")
        return
    yield from _unknown(raw, FIELD_KEYS, path, "on a field")
    kind = raw.get("type")
    if kind is not None and kind not in SIMPLE_TYPES:
        yield Problem(
            (*path, "type"), _not_one_of(str(kind), SIMPLE_TYPES, "a type")
        )
    if raw.get("choices") is not None and not isinstance(
        raw["choices"], Mapping
    ):
        yield Problem(
            (*path, "choices"),
            "write each choice with what it means, as in  public: May leave "
            "the company",
        )
    if raw.get("show") is not None and raw["show"] not in SHOWN:
        yield Problem(
            (*path, "show"),
            _not_one_of(str(raw["show"]), SHOWN, "a place to show it"),
        )
    try:
        re.compile(str(raw.get("pattern") or ""))
    except re.error as exc:
        yield Problem((*path, "pattern"), f"this pattern cannot be read: {exc}")


# ---------------------------------------------------------------------------
# Checking what is written
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Names:
    """What the rest of the project holds, for a field that refers to it."""

    dimensions: Sequence[str] = ()
    #: Named types and code lists, which a column's type may name.
    types: Sequence[str] = ()
    groups: Sequence[Group] = ()


def closest(name: str, known: Iterable[str]) -> str:
    """Guess what was meant: ``; did you mean owner?`` or nothing."""
    found = difflib.get_close_matches(name, list(known), n=1, cutoff=0.6)
    return f"; did you mean {found[0]}?" if found else ""


def _not_one_of(value: str, allowed: Iterable[str], what: str) -> str:
    listed = list(allowed)
    guess = closest(value, listed)
    return f"{value} is not {what}{guess or '; use ' + _or(listed)}"


def _or(words: Sequence[str]) -> str:
    if len(words) < 2:  # noqa: PLR2004
        return "".join(words)
    return f"{', '.join(words[:-1])} or {words[-1]}"


def _unknown(
    data: Mapping[str, Any], known: Iterable[str], path: Path, where: str
) -> Iterator[Problem]:
    known = list(known)
    for key in data:
        if key not in known:
            message = f"there is no field {key} {where}{closest(key, known)}"
            yield Problem((*path, key), message)


def _meant(data: Mapping[str, Any], known: Iterable[str]) -> set[str]:
    """Collect what misspelled fields were meant to be: not missing too."""
    known = list(known)
    return {
        guess
        for key in data
        if key not in known
        for guess in difflib.get_close_matches(key, known, n=1, cutoff=0.6)
    }


def kind_of(data: Mapping[str, Any]) -> str | None:
    """Read which kind of table a file describes."""
    return next((k for k in KINDS if k in data), None)


def names_in(data: Mapping[str, Any]) -> list[str]:
    """List the dimensions, columns and measures a table names."""
    out: list[str] = []
    for part in ("dimensions", "columns", "measures"):
        found = data.get(part)
        if isinstance(found, Mapping):
            out += [str(k) for k in found]
    return out


def check_table(data: Mapping[str, Any], names: Names) -> Iterator[Problem]:
    """Check everything one table file says, against the fields there are."""
    kinds = [k for k in KINDS if k in data]
    if len(kinds) != 1:
        yield Problem(
            (),
            "start the file with dimension:, fact: or bridge:, and the "
            "table's name"
            if not kinds
            else f"a table is one thing, not {_or(kinds)} at once",
        )
        return
    kind = kinds[0]
    name = data[kind]
    if not isinstance(name, str) or not NAME.fullmatch(name):
        yield Problem(
            (kind,),
            "a table's name is one or more words written together, each with "
            "a capital, as in StoreVisit",
        )
    fields = {n: f for n, f in core()["table"].items() if f.applies(kind)}
    others = set(core()["table"]) - set(fields)
    for key in data:
        if key in others:
            wanted = _or(core()["table"][key].kinds)
            yield Problem((key,), f"{key} is for a {wanted}, not a {kind}")
    rest = {k: v for k, v in data.items() if k not in others and k != kind}
    yield from _check(rest, fields, (), names, data, "on a table")
    if kind == "dimension" and not data.get("key") and not data.get("keys"):
        yield Problem(
            (),
            "say how you recognize one: add key: and the column",
            missing="key",
        )


def _check(  # noqa: PLR0913, PLR0917
    data: Mapping[str, Any],
    fields: Mapping[str, Field],
    path: Path,
    names: Names,
    table: Mapping[str, Any],
    where: str,
) -> Iterator[Problem]:
    """Check one set of fields, a project's own groups included."""
    part = "table" if path == () else "column"
    groups = {g.name: g for g in names.groups if getattr(g, part)}
    yield from _unknown(data, [*fields, *groups], path, where)
    meant = _meant(data, [*fields, *groups])
    for name, declared in fields.items():
        value = data.get(name)
        at = (*path, name)
        if value in (None, "", [], {}):
            if declared.required and name not in meant:
                yield Problem(path, _missing(declared), missing=name)
            continue
        yield from _value(value, declared, at, names, table)
    for name, group in groups.items():
        values = data.get(name) or {}
        at = (*path, name)
        if not isinstance(values, Mapping):
            yield Problem(at, f"write the fields of {name} under it")
            continue
        declared_here: Mapping[str, Field] = getattr(group, part)
        yield from _unknown(values, declared_here, at, f"in {group.title}")
        meant = _meant(values, declared_here)
        for key, declared in declared_here.items():
            value = values.get(key)
            if value in (None, "", [], {}):
                if declared.required and key not in meant:
                    yield Problem(at, _missing(declared, group), missing=key)
                continue
            yield from _value(value, declared, (*at, key), names, table)


def _missing(declared: Field, group: Group | None = None) -> str:
    where = f"{group.name}, " if group else ""
    tail = f": {declared.help}" if declared.help else ""
    return f"{where}{declared.name} is missing{tail}"


def _value(
    value: Any,
    declared: Field,
    path: Path,
    names: Names,
    table: Mapping[str, Any],
) -> Iterator[Problem]:
    """Check one value against its field's type."""
    check = CHECKS.get(declared.type)
    if check is not None:
        yield from check(value, declared, path, names, table)
    if (
        declared.pattern
        and isinstance(value, (str, int))
        and not re.fullmatch(declared.pattern, str(value))
    ):
        yield Problem(
            path, f"{value} does not look right: {declared.help or 'see help'}"
        )


# Each check has one signature, whether or not it needs all of it.
# ruff: noqa: ARG001


def _is_text(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if isinstance(value, (Mapping, list)):
        yield Problem(path, "write this as a text")
    elif declared.type == "email" and "@" not in str(value):
        yield Problem(path, f"{value} is not an e-mail address")
    elif declared.type == "link" and "://" not in str(value):
        yield Problem(path, f"{value} is not a web address")
    elif declared.type == "date" and not re.fullmatch(
        r"\d{4}-\d\d-\d\d", str(value)
    ):
        yield Problem(path, f"write the date as 2026-03-31, not {value}")


def _is_choice(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if str(value) not in declared.choices:
        yield Problem(
            path, _not_one_of(str(value), declared.choices, "a choice here")
        )


def _is_number(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    whole = declared.type == "integer"
    if isinstance(value, bool) or not isinstance(
        value, int if whole else (int, float)
    ):
        what = "whole number" if whole else "number"
        yield Problem(path, f"{value} is not a {what}")


def _is_flag(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if not isinstance(value, bool) and not (
        declared.type == "boolean or name" and isinstance(value, str)
    ):
        yield Problem(path, f"answer with true or false, not {value}")


def _is_list(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if isinstance(value, Mapping):
        yield Problem(path, "write a list, as in [one, two]")


def _is_columns(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    listed = value if isinstance(value, list) else [value]
    allowed = names_in(table)
    if declared.name == "key":
        allowed = [str(k) for k in table.get("columns") or {}]
    seen: set[str] = set()
    for name in map(str, listed):
        if name in seen:
            yield Problem(path, f"{name} is listed twice")
        elif name not in allowed:
            what = "column" if declared.name == "key" else "dimension or column"
            yield Problem(
                path,
                f"{name} is not a {what} of this table"
                f"{closest(name, allowed) or '; add it first'}",
            )
        seen.add(name)


def _is_datatype(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    found = DATATYPE.fullmatch(str(value))
    if found is None:
        yield Problem(path, f"{value} is not a type; write it as in text(20)")
        return
    base, first, second = found.groups()
    known = [*DATATYPES, *names.types]
    if base not in known:
        yield Problem(path, _not_one_of(base, known, "a type"))
    elif first and base not in {"text", "decimal"}:
        yield Problem(path, f"{base} takes no length")
    elif second and base == "text":
        yield Problem(path, "text takes one length, as in text(20)")


def _is_dimension(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if str(value) not in names.dimensions:
        guess = closest(str(value), names.dimensions)
        yield Problem(
            path,
            f"there is no dimension {value}"
            f"{guess or '; make it first, in a file of its own'}",
        )


def _is_meaning(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if isinstance(value, str):
        return
    if not isinstance(value, Mapping):
        yield Problem(path, "write a term, such as acme:shipment")
        return
    yield from _unknown(
        value, ("is", *GRADES, "wanted", "nothing"), path, "in means"
    )
    reason = value.get("nothing")
    if reason is not None and reason not in REASONS:
        yield Problem(
            (*path, "nothing"), _not_one_of(str(reason), REASONS, "a reason")
        )


def _is_unit(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if isinstance(value, Mapping):
        yield from _unknown(value, UNIT_KEYS, path, "in a unit")


def _is_sum(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if not isinstance(value, Mapping):
        if str(value) not in declared.choices:
            yield Problem(
                path,
                f"{value} is not an answer; use always, never, or "
                "{except: date, take: last}",
            )
        return
    yield from _unknown(value, ("except", "take"), path, "in sum")
    over = value.get("except")
    links = list(table.get("dimensions") or {})
    if over is None:
        yield Problem(path, "say which dimension it may not be added up over")
    for name in over if isinstance(over, list) else [over] if over else []:
        if name not in links:
            yield Problem(
                (*path, "except"),
                f"{name} is not a dimension of this table"
                f"{closest(str(name), links)}",
            )
    if value.get("take") is None:
        yield Problem(
            path,
            "say what to take instead of adding up: " + _or(TAKES),
            severity="warning",
        )
    elif value["take"] not in TAKES:
        yield Problem(
            (*path, "take"), _not_one_of(str(value["take"]), TAKES, "an answer")
        )


def _entries(
    value: Any, path: Path, short: str
) -> Iterator[tuple[str, Path, Mapping[str, Any]]]:
    """Walk named entries, a short form read as the details it stands for."""
    for name, entry in value.items():
        details = entry if isinstance(entry, Mapping) else {short: entry}
        yield str(name), (*path, str(name)), details


def _is_entries(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    """Check dimensions, columns or measures: names with details."""
    if not isinstance(value, Mapping):
        yield Problem(path, f"write each of the {path[-1]} as a name, then :")
        return
    links = declared.type == "links"
    part = "link" if links else str(path[-1]).removesuffix("s")
    fields = core()[part]
    short = "to" if links else "type"
    everything = names_in(table)
    derived = _derived(table)
    for name, at, details in _entries(value, path, short):
        if not WORD.fullmatch(name):
            yield Problem(at, f"write {name} in lowercase, with _ for a space")
        if everything.count(name) > 1:
            yield Problem(at, f"{name} is used twice in this table")
        if name in derived:
            # A column varda makes, listed to describe it.
            fields_here = {
                k: Field(**{**f.__dict__, "required": False})
                for k, f in fields.items()
            }
        else:
            fields_here = dict(fields)
        if (
            part == "measure"
            and not details.get("sum")
            and not table.get("sum")
        ):
            yield Problem(
                at,
                "say whether it may be added up: sum: always, sum: never, or "
                "sum: {except: date, take: last}",
                missing="sum",
            )
        yield from _check(
            details, fields_here, at, names, table, f"on a {part}"
        )


def _derived(table: Mapping[str, Any]) -> set[str]:
    """Name the columns varda adds to a dimension by itself."""
    kind = kind_of(table)
    if kind != "dimension":
        return set()
    from .reader import key_names  # noqa: PLC0415 — the reader imports this

    return set(key_names(table)) | set(VERSION_COLUMNS)


def _is_drills(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if not isinstance(value, Mapping):
        yield Problem(path, "name each path, as in  place: country > city")
        return
    allowed = names_in(table)
    for _, at, details in _entries(value, path, "path"):
        yield from _unknown(
            details,
            DRILL_KEYS,
            at,
            "on a drill path",
        )
        if details.get("path") is None and details.get("tree") is None:
            yield Problem(at, "write the path, as in country > city")
        for step in str(details.get("path") or "").split(">"):
            named = [w.strip() for w in step.split(" by ")]
            for word in filter(None, named[:1] if "." in step else named):
                head = word.partition(".")[0]
                if head not in allowed:
                    yield Problem(
                        at,
                        f"{head} is not a column of this table"
                        f"{closest(head, allowed)}",
                    )


def _is_named_keys(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if not isinstance(value, Mapping):
        yield Problem(path, "name each key, and list its columns")
        return
    columns = Field("key", "Key")
    for _, at, details in _entries(value, path, "columns"):
        yield from _unknown(details, ("columns", "description"), at, "on a key")
        listed = details.get("columns") or []
        yield from _is_columns(listed, columns, at, names, table)


def _is_versions(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    listed = [value] if isinstance(value, str) else value
    for name in listed:
        if name not in VERSION_COLUMNS:
            yield Problem(
                path, _not_one_of(str(name), VERSION_COLUMNS, "one of them")
            )


def _is_rows(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if not isinstance(value, list) or not all(
        isinstance(row, Mapping) for row in value
    ):
        yield Problem(path, "write each row as names with values")
        return
    allowed = names_in(table)
    for i, row in enumerate(value):
        yield from _unknown(row, allowed, (*path, str(i)), "in this table")


def _is_values(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if not isinstance(value, Mapping):
        yield Problem(path, "write each code with its name, as in  SEA: By sea")
        return
    for _, at, details in _entries(value, path, "title"):
        yield from _check(
            details, core()["value"], at, Names(), {}, "on a code"
        )


#: How a value of each type is checked. A type is one of these or nothing
#: checks it, which the tests refuse.
CHECKS = {
    "text": _is_text,
    "long text": _is_text,
    "email": _is_text,
    "link": _is_text,
    "date": _is_text,
    "choice": _is_choice,
    "decimal": _is_number,
    "integer": _is_number,
    "boolean": _is_flag,
    "boolean or name": _is_flag,
    "list": _is_list,
    "column": _is_columns,
    "columns": _is_columns,
    "datatype": _is_datatype,
    "dimension": _is_dimension,
    "meaning": _is_meaning,
    "unit": _is_unit,
    "sum": _is_sum,
    "links": _is_entries,
    "entries": _is_entries,
    "drills": _is_drills,
    "keys": _is_named_keys,
    "versions": _is_versions,
    "rows": _is_rows,
    "values": _is_values,
}


def check_codes(data: Mapping[str, Any]) -> Iterator[Problem]:
    """Check a code list file."""
    name = data.get("codes")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        yield Problem(
            (), "start the file with codes: and a name, as in TransportMode"
        )
    rest = {k: v for k, v in data.items() if k != "codes"}
    yield from _check(rest, core()["codes"], (), Names(), {}, "on a code list")


# ---------------------------------------------------------------------------
# To the engine
# ---------------------------------------------------------------------------


def is_field_file(path: pathlib.Path) -> bool:
    """Tell a field file from a LinkML profile, which always has an ``id``."""
    if path.parent.name != "fields":
        return False
    return "id" not in source.read(path).data


def as_profile(path: pathlib.Path) -> str:
    """Write a field file as the LinkML profile the engine reads.

    The engine learns what an extension declares from a LinkML schema. This
    makes that schema, so a field file needs no other change to it.
    """
    import yaml  # noqa: PLC0415

    group, _ = own(source.read(path))
    base = "".join(word.capitalize() for word in group.name.split("_"))
    enums: dict[str, Any] = {}
    classes: dict[str, Any] = {}
    for part in ("table", "column"):
        attributes: dict[str, Any] = {}
        for name, declared in getattr(group, part).items():
            entry: dict[str, Any] = {"range": "string"}
            if declared.help:
                entry["description"] = declared.help
            if declared.required:
                entry["required"] = True
            if declared.type == "list":
                entry["multivalued"] = True
            if declared.choices:
                label = "".join(w.capitalize() for w in name.split("_"))
                enum = f"{base}{part.capitalize()}{label}"
                enums[enum] = {
                    "permissible_values": {
                        code: {"description": text}
                        for code, text in declared.choices.items()
                    }
                }
                entry["range"] = enum
            elif declared.type in ENGINE_TYPES:
                entry["range"] = ENGINE_TYPES[declared.type]
            attributes[name] = entry
        if attributes:
            classes[f"{base}{part.capitalize()}Fields"] = {
                "annotations": {f"{group.name}:applies_to": part},
                "attributes": attributes,
            }
    iri = f"https://varda.invalid/fields/{group.name}"
    return yaml.safe_dump(
        {
            "id": iri,
            "name": group.name,
            "prefixes": {
                "linkml": "https://w3id.org/linkml/",
                group.name: f"{iri}/",
            },
            "default_prefix": group.name,
            "default_range": "string",
            "imports": ["linkml:types"],
            "enums": enums,
            "classes": classes,
        },
        sort_keys=False,
        allow_unicode=True,
    )
