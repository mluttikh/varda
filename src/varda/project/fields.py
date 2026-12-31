"""Which fields there are, and what may be written in each.

Varda's own fields come from ``core.yaml`` and a project's from its
``fields/`` folder, in one language. So an extension's field is completed,
checked, shown in the editor and published exactly as varda's own are.
"""

from __future__ import annotations

import dataclasses
import difflib
import functools
import pathlib
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any

from varda.analysis import number
from varda.ext import DOCS, Extension, ExtensionError

from . import source
from .source import Path, Problem

CORE = pathlib.Path(__file__).parent / "core.yaml"

#: The kinds of table, by the word a file starts with.
KINDS = ("dimension", "fact", "bridge")
#: Where a table lists the columns of its own, by its kind.
COLUMNS = {
    "dimension": "attributes",
    "fact": "degenerate_dimensions",
    "bridge": "attributes",
}
#: The sections that hold named entries, and which fields those have.
SECTIONS = {
    "dimensions": "link",
    "degenerate_dimensions": "column",
    "attributes": "column",
    "measures": "measure",
    "values": "value",
}
#: The sections that are names with details, and which one an entry that says
#: a single thing means by it.
SHORT = {
    "dimensions": "to",
    "degenerate_dimensions": "type",
    "attributes": "type",
    "measures": "type",
    "hierarchies": "path",
    "alternate_keys": "columns",
    "values": "title",
}
#: How much a field is asked for: a gap is an error, a warning, or nothing.
LEVELS = {
    "required": "An error until it is filled in, and nothing is generated.",
    "recommended": "A warning until it is filled in.",
    "optional": "Nobody asks for it.",
}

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
    "github",
)


#: Those that hold something else than text.
NOT_TEXT = frozenset({"integer", "decimal", "boolean"})

#: Where a project's own field may be shown, apart from its own card.
SHOWN = ("badge", "column")

#: The keys a field may be declared with.
FIELD_KEYS = frozenset(
    {"title", "type", "required", "help", "choices", "pattern", "show"}
    | {"example", "many"}
)

NAME = re.compile(r"[A-Z][A-Za-z0-9]*")
WORD = re.compile(r"[a-z][a-z0-9_]*")
#: A person, or a team after its organization. A company that manages its
#: people's accounts has names with an underscore.
GITHUB = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9-]*(_[A-Za-z0-9]+)?(/[A-Za-z0-9][\w-]*)?",
    re.ASCII,
)
DATATYPE = re.compile(r"([A-Za-z_]\w*)(?:\((\d+)(?:\s*,\s*(\d+))?\))?")

#: The types a column may have without anybody declaring them, with the
#: name the engine has for each and what the editor calls it.
DATATYPES = {
    "text": ("string", "Text"),
    "integer": ("integer", "Integer"),
    "bigint": ("bigint", "Big integer"),
    "decimal": ("decimal", "Decimal"),
    "date": ("date", "Date"),
    "timestamp": ("datetime", "Timestamp"),
    "timestamptz": ("timestamptz", "Timestamp with time zone"),
    "time": ("time", "Time"),
    "boolean": ("boolean", "Boolean"),
    "uuid": ("uuid", "UUID"),
    "json": ("json", "JSON"),
    "variant": ("variant", "Variant"),
    "float": ("float", "Float"),
    "double": ("double", "Double"),
    "uri": ("uri", "URI"),
}

#: What an engine's type is a kind of. A generator that knows no `bigint`
#: then still writes a whole number, and a rule about whole numbers holds
#: for both.
COMES_DOWN_TO = {
    "bigint": "integer",
    "timestamptz": "datetime",
    "uuid": "string",
    "json": "string",
    "variant": "string",
    "uri": "string",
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
#: The SCD type that keeps every version of a member.
VERSIONED = 2
VERSION_COLUMNS = ("valid_from", "valid_to", "is_current", "version_number")
UNIT_KEYS = (
    "symbol",
    "ucum_code",
    "abbreviation",
    "descriptive_name",
    "iec61360code",
    "has_quantity_kind",
    "derivation",
    "exact_mappings",
)


def docs(page: str) -> str:
    """Make the address of a page of the documentation from its file."""
    return DOCS + page.replace(".md", "/", 1)


@dataclass(frozen=True)
class Field:
    """One field: what it is called, what it may hold, where it shows."""

    name: str
    title: str
    type: str = "text"
    help: str = ""
    example: str = ""
    #: How much it is asked for, until a project says otherwise.
    level: str = "optional"
    #: Whether varda cannot do without it, so that no project can either.
    locked: bool = False
    essential: bool = False
    #: Each choice with what it means, and with what it is called.
    choices: Mapping[str, str] = field(default_factory=dict)
    labels: Mapping[str, str] = field(default_factory=dict)
    pattern: str = ""
    #: The kinds of table it is for; empty for all of them.
    kinds: tuple[str, ...] = ()
    #: Another title or help on one kind of table.
    on: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    show: str = ""
    #: Whether it may hold several values.
    many: bool = False
    #: Whether an empty text is a value, and not a field left open.
    empty: bool = False
    #: Whose word it is and what they call it, and where the documentation
    #: explains it in full.
    formal: str = ""
    read: str = ""

    def explained(self) -> str:
        """Say all of the help in one text, for where there is no form."""
        said = self.help or self.title
        if self.example:
            said = f"{said} For example: {self.example}"
        if self.formal:
            said = f"{said}\n\n{self.formal}."
        if self.read:
            said = f"{said}\n\nRead more: {docs(self.read)}"
        return said

    def values(self, raw: Any) -> list[Any]:
        """List what is written here, however many that is, without the ``@``.

        One value of a field that takes several needs no brackets, and a
        GitHub name no ``@``, which YAML only takes in quotes. Nor does a
        text that looks like a number: it is the text somebody wrote.
        """
        if self.is_open(raw):
            return []
        found = raw if self.many and isinstance(raw, list) else [raw]
        if self.type not in NOT_TEXT:
            found = [
                source.as_text(v) if isinstance(v, (int, float)) else v
                for v in found
            ]
        if self.type != "github":
            return list(found)
        return [v.removeprefix("@") if isinstance(v, str) else v for v in found]

    def is_open(self, raw: Any) -> bool:
        """Say whether nothing is filled in here."""
        return raw in (None, "", [], {}) and not (self.empty and raw == "")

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
    choices = {
        str(k): v if isinstance(v, Mapping) else {"help": v}
        for k, v in (raw.get("choices") or {}).items()
    }
    level = "required" if raw.get("required") is True else "optional"
    return Field(
        name=name,
        title=str(raw.get("title") or name.replace("_", " ").capitalize()),
        type=str(raw.get("type", "choice" if choices else "text")),
        help=str(raw.get("help") or ""),
        example=str(raw.get("example") or ""),
        level=str(raw.get("level") or level),
        locked=raw.get("locked") is True,
        essential=raw.get("essential") is True,
        choices={k: str(v.get("help") or "") for k, v in choices.items()},
        labels={k: str(v.get("title") or k) for k, v in choices.items()},
        pattern=str(raw.get("pattern") or ""),
        kinds=(kinds,) if isinstance(kinds, str) else tuple(kinds),
        on=raw.get("on") or {},
        show=str(raw.get("show") or ""),
        many=raw.get("many") is True,
        empty=raw.get("empty") is True,
        formal=str(raw.get("formal") or ""),
        read=str(raw.get("read") or ""),
    )


@functools.cache
def _core() -> dict[str, dict[str, Field]]:
    data = source.read(CORE).data
    return {
        part: {name: _field(name, raw) for name, raw in fields.items()}
        for part, fields in data.items()
    }


def core() -> dict[str, dict[str, Field]]:
    """Read varda's own fields, by what they are on."""
    return {p: found for p, found in _core().items() if p != "kind"}


def kinds() -> dict[str, Field]:
    """Read what each kind of table is, explained as the fields are."""
    return _core()["kind"]


def given(ext: Extension) -> Group:
    """Read the field file of an extension, or refuse the extension."""
    if ext.fields is None or not ext.fields.is_file():
        msg = f"{ext.name}: there is no field file {ext.fields}"
        raise ExtensionError(msg)
    doc = source.read(ext.fields)
    group, problems = own(doc, ext.prefix)
    if problems:
        first = problems[0]
        line = first.line or doc.line(first.path)
        msg = f"{ext.name}: {ext.fields.name}:{line} {first.message}"
        raise ExtensionError(msg)
    return group


def own(doc: source.Source, called: str = "") -> tuple[Group, list[Problem]]:
    """Read one of a project's own field files, and what is wrong in it.

    The file's name is the group's, but for the one of an extension: that is
    ``called`` after the extension's prefix.
    """
    name = called or doc.path.stem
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
    if kind == "list":
        yield Problem(
            (*path, "type"), "write many: true for a field with several values"
        )
    elif kind is not None and kind not in SIMPLE_TYPES:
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
    #: The code lists bound to the vocabulary, which say what a column means.
    bound: Sequence[str] = ()
    #: The code lists with a unit at one or more of their codes.
    measured: Sequence[str] = ()
    #: What each named type gives a column besides its type, such as a unit.
    given: Mapping[str, Iterable[str]] = field(default_factory=dict)
    groups: Sequence[Group] = ()


@dataclass(frozen=True)
class Needs:
    """How much each field is asked for, in one folder of the project.

    The answers of ``requirements:``, the project's first and then those of
    each folder down to this one. The last that mentions a field decides.
    """

    said: tuple[Mapping[str, Any], ...] = ()

    def level(
        self, declared: Field, part: str, kind: str = "", group: str = ""
    ) -> str:
        """Say how much a field is asked for.

        ``part`` is ``table`` or ``codes`` for a field of the file itself,
        and the section's name for one of an entry. What is said of one kind
        of table goes before what the same place says of every table.
        """
        found = declared.level
        if declared.locked:
            return found
        parts = (part, kind) if part == "table" and kind else (part,)
        for rules in self.said:
            for name in parts:
                at = rules.get(name)
                if group:
                    at = at.get(group) if isinstance(at, Mapping) else None
                if isinstance(at, Mapping) and at.get(declared.name) in LEVELS:
                    found = str(at[declared.name])
        return found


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


#: What the first version of this format called some fields. Whoever tried
#: it has files with these words, and no way to guess the new ones.
RENAMED = {
    "kind": "fact_type",
    "history": "scd_type",
    "unique": "grain_columns",
    "key": "natural_key",
    "keys": "alternate_keys",
    "drill": "hierarchies",
    "versioned_by": "version_columns",
    "by": "joins_on",
    "at_least": "minimum",
    "at_most": "maximum",
    "previous": "previous_of",
    "stored_as": "physical_name",
}


def _now(key: str, known: Sequence[str]) -> str:
    """Find what a field is called now, if it had another name before."""
    if key == "columns":
        return next((c for c in COLUMNS.values() if c in known), "")
    if key == "sum":
        return next((n for n in known if n.endswith("additivity")), "")
    found = RENAMED.get(key, "")
    return found if found in known else ""


def _unknown(
    data: Mapping[str, Any], known: Iterable[str], path: Path, where: str
) -> Iterator[Problem]:
    known = list(known)
    for key in data:
        if key not in known:
            now = _now(key, known)
            guess = f"; it is {now} now" if now else closest(key, known)
            message = f"there is no field {key} {where}{guess}"
            yield Problem((*path, key), message)


def _meant(data: Mapping[str, Any], known: Iterable[str]) -> set[str]:
    """Collect what misspelled fields were meant to be: not missing too."""
    known = list(known)
    out: set[str] = set()
    for key in data:
        if key not in known:
            out.add(_now(key, known))
            out |= set(difflib.get_close_matches(key, known, n=1, cutoff=0.6))
    return out


def kind_of(data: Mapping[str, Any]) -> str | None:
    """Read which kind of table a file describes."""
    return next((k for k in KINDS if k in data), None)


def columns_in(data: Mapping[str, Any]) -> str:
    """Name the section where a table lists the columns of its own."""
    return COLUMNS.get(kind_of(data) or "", "attributes")


def tables_in(data: Mapping[str, Any]) -> list[str]:
    """List the other tables a file names: dimensions, and bridges."""
    out: list[str] = []
    found = data.get("dimensions")
    for held in found.values() if isinstance(found, Mapping) else ():
        to = held.get("to") if isinstance(held, Mapping) else held
        out.append(str(to))
    found = data.get("hierarchies")
    for held in found.values() if isinstance(found, Mapping) else ():
        flat = held.get("flattened_in") if isinstance(held, Mapping) else None
        if isinstance(flat, Mapping):
            out.append(str(flat.get("bridge")))
    return out


def names_in(data: Mapping[str, Any]) -> list[str]:
    """List the dimensions, columns and measures a table names."""
    out: list[str] = []
    for part in ("dimensions", columns_in(data), "measures"):
        found = data.get(part)
        if isinstance(found, Mapping):
            out += [str(k) for k in found]
    return out


def check_table(
    data: Mapping[str, Any], names: Names, needs: Needs
) -> Iterator[Problem]:
    """Check everything one table file says, against the fields there are."""
    kinds = [k for k in KINDS if k in data]
    if not kinds and "codes" in data:
        yield Problem((), "a code list goes in codes/, not in tables/")
        return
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
            instead = COLUMNS[kind]
            use = f"; use {instead}" if key in COLUMNS.values() else ""
            if kind == "bridge" and key == "degenerate_dimensions":
                # Attributes describe a bridge's row and cannot identify it.
                use += ", or make this a fact if it tells the rows apart"
            yield Problem((key,), f"{key} is for a {wanted}, not a {kind}{use}")
    rest = {k: v for k, v in data.items() if k not in others and k != kind}
    # Something else in the file says it already.
    said = {"natural_key"} if data.get("alternate_keys") else set()
    at = _Place((), "table", names, needs, data, said)
    yield from _check(rest, fields, at, "on a table")
    yield from _check_entries(data, names, needs)


@dataclass(frozen=True)
class _Place:
    """Where a set of fields is, and what checking it takes."""

    path: Path
    #: ``table``, ``codes``, or the section an entry is in.
    part: str
    names: Names
    needs: Needs
    table: Mapping[str, Any]
    #: Fields that need no filling in here, whatever a project asks for.
    said: AbstractSet[str] = frozenset()

    def gap(
        self, declared: Field, group: Group | None = None
    ) -> Iterator[Problem]:
        """Report a field that is not filled in, if anybody asks for it."""
        level = self.needs.level(
            declared,
            self.part,
            kind_of(self.table) or "",
            group.name if group else "",
        )
        if level == "optional" or (not group and declared.name in self.said):
            return
        path = (*self.path, group.name) if group else self.path
        yield Problem(
            path,
            _missing(declared, group),
            severity="error" if level == "required" else "warning",
            missing=declared.name,
        )


def _check(
    data: Mapping[str, Any],
    fields: Mapping[str, Field],
    place: _Place,
    where: str,
) -> Iterator[Problem]:
    """Check one set of fields, a project's own groups included."""
    path, names, table = place.path, place.names, place.table
    of = "table" if place.part == "table" else "column"
    groups = {
        g.name: g
        for g in names.groups
        if getattr(g, of) and place.part not in {"codes", "values"}
    }
    yield from _unknown(data, [*fields, *groups], path, where)
    meant = _meant(data, [*fields, *groups])
    for name, declared in fields.items():
        value = data.get(name)
        at = (*path, name)
        if declared.is_open(value):
            if name not in meant:
                yield from place.gap(declared)
            continue
        yield from _value(value, declared, at, names, table)
    for name, group in groups.items():
        values = data.get(name) or {}
        at = (*path, name)
        if not isinstance(values, Mapping):
            yield Problem(at, f"write the fields of {name} under it")
            continue
        declared_here: Mapping[str, Field] = getattr(group, of)
        yield from _unknown(values, declared_here, at, f"in {group.title}")
        meant = _meant(values, declared_here)
        for key, declared in declared_here.items():
            value = values.get(key)
            if value in (None, "", [], {}):
                if key not in meant:
                    yield from place.gap(declared, group)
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
    """Check one value against its field's type, or each of several."""
    if declared.many:
        one = dataclasses.replace(declared, many=False)
        for item in value if isinstance(value, list) else [value]:
            yield from _value(item, one, path, names, table)
        return
    if isinstance(value, list) and declared.type in (*SIMPLE_TYPES, "choice"):
        yield Problem(path, "write one value here, not a list")
        return
    if declared.type == "github":
        (value,) = declared.values(value) or [value]
    check = CHECKS.get(declared.type)
    if check is not None:
        yield from check(value, declared, path, names, table)
    if declared.choices and declared.type in SIMPLE_TYPES:
        yield from _is_choice(value, declared, path, names, table)
    if (
        declared.pattern
        and isinstance(value, (str, int, float))
        and not re.fullmatch(declared.pattern, source.as_text(value))
    ):
        yield Problem(
            path, f"{value} does not look right: {declared.help or 'see help'}"
        )


def problems_in(value: Any, declared: Field) -> list[str]:
    """Say what is wrong with one value of a project's own field."""
    if value in (None, "", [], {}):
        return []
    found = _value(value, declared, (), Names(), {})
    return [problem.message for problem in found]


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
    elif declared.type == "github" and not GITHUB.fullmatch(str(value)):
        yield Problem(
            path,
            f"{value} is not a name on GitHub; write a person as mona and a "
            "team as acme/transport",
        )
    elif declared.type == "date" and not re.fullmatch(
        r"\d{4}-\d\d-\d\d", str(value)
    ):
        yield Problem(path, f"write the date as 2026-03-31, not {value}")


def _is_choice(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    said = source.as_text(value)
    if path == ("default_additivity",) and not said.startswith("non"):
        # The nearest word is the opposite of what was meant.
        yield Problem(
            path,
            "only non_additive can be a default: a measure that is wrongly "
            "summed gives no error. Say additivity on each measure, or once "
            "in a type of your own under types: in varda.yaml",
        )
    elif said not in declared.choices:
        yield Problem(
            path, _not_one_of(said, declared.choices, "a choice here")
        )


def _is_number(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    whole = declared.type == "integer"
    if not whole and isinstance(value, str) and number(value) is not None:
        return  # Quoted, for a number that a float would round.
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


def _as_list(value: Any) -> list[Any]:
    if value in (None, ""):
        return []
    return value if isinstance(value, list) else [value]


def _choice_of(declared: Field, table: Any) -> tuple[list[str], str]:
    """List the names a field of columns can take, and say what they are."""
    own = columns_in(table)
    plain = [str(k) for k in table.get(own) or {}]
    links = [str(k) for k in table.get("dimensions") or {}]
    word = own[:-1].replace("_", " ")
    match declared.name:
        case "previous_of":
            return plain, "attribute"
        case "natural_key":
            return [*plain, *links], "attribute or referenced dimension"
        case "not_additive_over":
            return links, "dimension"
        case "alternate_keys":
            # A fact's. What a row measures doesn't say which row it is (V204).
            return [*links, *plain], f"dimension or {word}"
        case "determines" | "as_of":
            return [*links, *plain], "dimension or degenerate dimension"
        case _:
            return names_in(table), "column"


def _before_dot(value: Any, table: Any) -> str:
    """Give the link before a dot, or all of it if that is no link."""
    head, _, tail = str(value).partition(".")
    return (
        head if tail and head in (table.get("dimensions") or {}) else str(value)
    )


def _is_columns(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    listed = value if isinstance(value, list) else [value]
    allowed, what = _choice_of(declared, table)
    article = "an" if what.startswith("attribute") else "a"
    made = _made_keys(table) if declared.name == "natural_key" else {}
    if declared.name == "as_of":
        # ``month.last_day``: the dimension says whether it has that one.
        listed = [_before_dot(value, table)]
    seen: set[str] = set()
    for name in map(str, listed):
        if name in seen:
            yield Problem(path, f"{name} is listed twice")
        elif name in made:
            # One column can't be both, and the source's would be lost.
            yield Problem(
                path,
                f"{name} is the {made[name]} of this table, which varda adds "
                "itself; give the key of the source another name",
            )
        elif declared.name in {"determines", "as_of"} and name == path[-2]:
            yield Problem(path, f"{name} is this column itself")
        elif declared.name == "determines" and name in (
            table.get("measures") or {}
        ):
            yield Problem(
                path,
                f"{name} is a measure, and one that is the same in several "
                f"rows is counted more than once; it belongs in a table with "
                f"one row for each {path[-2]}",
            )
        elif name not in allowed:
            yield Problem(
                path,
                f"{name} is not {article} {what} of this table"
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
    elif first and base in {*DATATYPES} - {"text", "uri", "decimal"}:
        yield Problem(path, f"{base} takes no length")
    elif first and base in names.given:
        yield Problem(path, f"{base} has its length where it is named")
    elif second and base != "decimal":
        yield Problem(path, f"{base} takes one length, as in {base}(20)")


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
    if "from" in value:
        yield from _is_from(value, path, table)
        return
    yield from _unknown(
        value, ("is", *GRADES, "wanted", "nothing", "from"), path, "in means"
    )
    reason = value.get("nothing")
    if reason is not None and reason not in REASONS:
        yield Problem(
            (*path, "nothing"),
            _not_one_of(str(reason), REASONS, "a reason")
            + ". If the vocabulary has no term for it yet, write "
            "{wanted: what it should mean}",
        )


def _is_from(
    value: Mapping[str, Any], path: Path, table: Any
) -> Iterator[Problem]:
    """Check the columns that say what a column holds in each row."""
    own = columns_in(table) if table else ""
    if path[0] not in {own, "measures"}:
        yield Problem(
            (*path, "from"),
            "only a column or a measure can mean something else in each row",
        )
        return
    if len(value) > 1:
        yield Problem(
            path,
            "a column means the same in every row, or it has from; not both",
        )
    named = means_from(value)
    if not named:
        yield Problem(
            path, "say which columns tell what it is, as in {from: name}"
        )
    allowed = [str(k) for s in ("dimensions", own) for k in table.get(s) or {}]
    at = (*path, "from")
    for name in named:
        if name == path[-2]:
            yield Problem(at, f"{name} is this column itself")
        elif name in (table.get("measures") or {}):
            yield Problem(
                at, f"{name} is a measure, and can't say what another one is"
            )
        elif name not in allowed:
            what = own[:-1].replace("_", " ")
            yield Problem(
                at,
                f"{name} is not a dimension or {what} of this table"
                f"{closest(name, allowed) or '; add it first'}",
            )


def means_from(means: Any) -> list[str]:
    """Name the columns that say what a column holds in each row."""
    found = means.get("from") if isinstance(means, Mapping) else None
    return list(dict.fromkeys(str(one) for one in _as_list(found) if one))


def _is_unit(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if not isinstance(value, Mapping):
        return
    if "from" not in value:
        yield from _unknown(value, (*UNIT_KEYS, "from"), path, "in a unit")
        return
    if path[0] == "values":
        yield Problem(
            (*path, "from"), "a code has one unit; write it, such as kg"
        )
        return
    if len(value) > 1:
        yield Problem(
            path, "a unit is the same in every row, or it has from; not both"
        )
    name = unit_from(value)
    own = columns_in(table)
    allowed = [str(k) for s in ("dimensions", own) for k in table.get(s) or {}]
    if not name:
        yield Problem(
            path, "say which column holds the unit, as in {from: currency}"
        )
    elif name == path[-2]:
        yield Problem((*path, "from"), f"{name} is this column itself")
    elif name in (table.get("measures") or {}):
        yield Problem(
            (*path, "from"), f"{name} is a measure, and can't hold a unit"
        )
    elif name not in allowed:
        what = own[:-1].replace("_", " ")
        yield Problem(
            (*path, "from"),
            f"{name} is not a dimension or {what} of this table"
            f"{closest(name, allowed) or '; add it first'}",
        )


def unit_from(unit: Any) -> str:
    """Name the column that holds the unit of each row, if one does."""
    found = unit.get("from") if isinstance(unit, Mapping) else None
    return found if isinstance(found, str) else ""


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
    """Check that a section holds names with details, in the right words."""
    if not isinstance(value, Mapping):
        yield Problem(path, f"write each of the {path[-1]} as a name, then :")


def _check_entries(
    table: Mapping[str, Any], names: Names, needs: Needs
) -> Iterator[Problem]:
    """Check every dimension, column and measure of a table."""
    kind = kind_of(table) or ""
    everything = names_in(table)
    made = derived(table)
    for section in ("dimensions", COLUMNS[kind], "measures"):
        value = table.get(section)
        if not isinstance(value, Mapping) or (
            not core()["table"][section].applies(kind)
        ):
            continue
        part = SECTIONS[section]
        fields = core()[part]
        short = "to" if part == "link" else "type"
        one = section.removesuffix("s").replace("_", " ")
        for name, at, details in _entries(value, (section,), short):
            if not WORD.fullmatch(name):
                yield Problem(
                    at, f"write {name} in lowercase, with _ for a space"
                )
            if everything.count(name) > 1:
                yield Problem(at, f"{name} is used twice in this table")
            said = _said_elsewhere(details, names, table)
            if name in made:
                # A column varda makes, listed to describe it.
                said = {*fields}
            place = _Place(at, section, names, needs, table, said)
            yield from _check(details, fields, place, f"on a {one}")
            yield from _one_unit(details, at, names, table)
            if part == "measure":
                yield from _additivity(details, at)


def _measured(
    details: Mapping[str, Any], names: Names, table: Mapping[str, Any]
) -> list[str]:
    """Name the columns whose codes say what unit a column is in."""
    own = table.get(columns_in(table))
    out = []
    for name in means_from(details.get("means")):
        held = own.get(name) if isinstance(own, Mapping) else None
        typed = held.get("type") if isinstance(held, Mapping) else held
        if str(typed).partition("(")[0] in names.measured:
            out.append(name)
    return out


def _one_unit(
    details: Mapping[str, Any],
    at: Path,
    names: Names,
    table: Mapping[str, Any],
) -> Iterator[Problem]:
    """Check that one thing says what a number is in, and not two."""
    held = _measured(details, names, table)
    if len(held) > 1:
        yield Problem(
            (*at, "means"),
            f"the codes of {' and of '.join(held)} have a unit; leave it to "
            "one of them",
        )
    typed = str(details.get("type"))
    if held and details.get("unit"):
        yield Problem(
            (*at, "unit"),
            f"leave the unit out: the codes of {held[0]} have one",
        )
    elif held and "unit" in names.given.get(typed, ()):
        yield Problem(
            (*at, "type"),
            f"{typed} has a unit, and so do the codes of {held[0]}; take a "
            "type without one",
        )


def _said_elsewhere(
    details: Mapping[str, Any], names: Names, table: Mapping[str, Any]
) -> set[str]:
    """List what an entry leaves out because something else says it."""
    out = set()
    if table.get("default_additivity"):
        out.add("additivity")
    whole = table.get("means")
    if isinstance(whole, Mapping) and whole.keys() & {"wanted", "nothing"}:
        out.add("means")  # why the table has no term holds for what is in it
    typed = str(details.get("type"))
    if typed.partition("(")[0] in names.bound:
        out.add("means")  # its codes have a meaning
    out |= set(names.given.get(typed, ()))
    base = typed.partition("(")[0]
    if _measured(details, names, table):
        out.add("unit")
    if "type" in details and base not in {*DATATYPES, *names.types}:
        out.add("unit")  # perhaps the type that was meant has one
    return out


def _additivity(details: Mapping[str, Any], at: Path) -> Iterator[Problem]:
    """Check that a semi-additive measure, and no other, names its limits."""
    semi = details.get("additivity") == "semi_additive"
    unit = unit_from(details.get("unit"))
    if unit and unit in _as_list(details.get("not_additive_over")):
        yield Problem(
            (*at, "not_additive_over"),
            f"leave {unit} out: the unit is from there, which already says "
            "that only rows with the same one add up",
        )
    for name in means_from(details.get("means")):
        if name in _as_list(details.get("not_additive_over")):
            yield Problem(
                (*at, "not_additive_over"),
                f"leave {name} out: it says what the number is, so only rows "
                "with the same one add up",
            )
    if semi and not details.get("not_additive_over"):
        yield Problem(
            at,
            "not_additive_over is missing: the dimensions this semi-additive "
            "measure is not summed over",
            missing="not_additive_over",
        )
    if semi and not details.get("aggregate"):
        yield Problem(
            at,
            "aggregate is missing: what to take over those dimensions "
            "instead of the sum",
            severity="warning",
            missing="aggregate",
        )
    if details.get("additivity") and not semi:
        for name in ("not_additive_over", "aggregate"):
            if details.get(name):
                yield Problem(
                    (*at, name), f"{name} is for a semi_additive measure"
                )


def derived(table: Mapping[str, Any]) -> set[str]:
    """Name the columns varda adds to a dimension by itself."""
    kind = kind_of(table)
    if kind != "dimension":
        return set()
    from .reader import key_names  # noqa: PLC0415 — the reader imports this

    return set(key_names(table)) | set(VERSION_COLUMNS)


def _made_keys(table: Mapping[str, Any]) -> dict[str, str]:
    """Name the keys varda adds to a dimension, each with what it is."""
    from .reader import key_names  # noqa: PLC0415 — the reader imports this

    return dict(
        zip(key_names(table), ("surrogate key", "durable key"), strict=False)
    )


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
    said = "natural_key" if kind_of(table) == "dimension" else declared.name
    columns = Field(said, declared.title)
    whole = set(map(str, _as_list(table.get("grain_columns"))))
    for _, at, details in _entries(value, path, "columns"):
        yield from _unknown(details, ("columns", "description"), at, "on a key")
        listed = _as_list(details.get("columns"))
        if not listed:
            yield Problem(at, "list the columns that tell the rows apart")
            continue
        yield from _is_columns(listed, columns, at, names, table)
        if whole and whole <= set(map(str, listed)):
            yield Problem(
                at,
                "this holds every column of the grain, which tells the rows "
                "apart already; name the other columns that do",
                severity="warning",
            )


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


def _is_reasons(
    value: Any, declared: Field, path: Path, names: Names, table: Any
) -> Iterator[Problem]:
    if not isinstance(value, Mapping):
        yield Problem(
            path,
            "write each rule with the reason that it doesn't hold here, as in "
            "{V408: An open tender has no winner}",
        )
        return
    for code, reason in value.items():
        if not isinstance(reason, str) or not reason.strip():
            yield Problem(
                (*path, str(code)), f"say why {code} doesn't hold here"
            )


#: How a value of each type is checked. A type is one of these or nothing
#: checks it, which the tests refuse.
CHECKS = {
    "text": _is_text,
    "long text": _is_text,
    "email": _is_text,
    "link": _is_text,
    "github": _is_text,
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
    "roles": _is_columns,
    "links": _is_entries,
    "entries": _is_entries,
    "drills": _is_drills,
    "keys": _is_named_keys,
    "versions": _is_versions,
    "rows": _is_rows,
    "values": _is_values,
    "reasons": _is_reasons,
}


def check_codes(
    data: Mapping[str, Any], needs: Needs | None = None
) -> Iterator[Problem]:
    """Check a code list file."""
    needs = needs or Needs()
    name = data.get("codes")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        yield Problem(
            (), "start the file with codes: and a name, as in TransportMode"
        )
    rest = {k: v for k, v in data.items() if k != "codes"}
    at = _Place((), "codes", Names(), needs, {})
    yield from _check(rest, core()["codes"], at, "on a code list")
    values = data.get("values")
    if isinstance(values, Mapping):
        for _, path, details in _entries(values, ("values",), "title"):
            place = _Place(path, "values", Names(), needs, {})
            yield from _check(details, core()["value"], place, "on a code")
        yield from _source_values(values)
        yield from _units(values)


def has_units(data: Mapping[str, Any]) -> bool:
    """Say whether a code of this list has a unit."""
    values = data.get("values")
    return isinstance(values, Mapping) and any(
        isinstance(one, Mapping) and one.get("unit") for one in values.values()
    )


def _units(values: Mapping[str, Any]) -> Iterator[Problem]:
    """Ask for the unit of each code, where one of them has a unit."""
    if not has_units({"values": values}):
        return
    for code, path, details in _entries(values, ("values",), "title"):
        if not details.get("unit"):
            yield Problem(
                path,
                f"unit is missing: other codes have one, and nobody knows "
                f"what a number of {code} is in. Write 1 if it has none",
                severity="warning",
                missing="unit",
            )


def _source_values(values: Mapping[str, Any]) -> Iterator[Problem]:
    """Check that what a source writes leads to one code."""
    declared = core()["value"]["source_value"]
    seen: dict[str, str] = {}
    for code, path, details in _entries(values, ("values",), "title"):
        if "source_value" not in details:
            continue
        at = (*path, "source_value")
        said = details["source_value"]
        if said is None or (isinstance(said, list) and None in said):
            yield Problem(
                at,
                'write "" for an empty text, "null" in quotes for that word, '
                "or leave source_value out",
            )
            continue
        for one in declared.values(said):
            if not isinstance(one, str):
                continue  # said already
            shown = one or '""'
            if one not in seen:
                seen[one] = code
            elif seen[one] == code:
                yield Problem(at, f"{shown} is listed twice")
            else:
                yield Problem(
                    at,
                    f"{shown} is the source value of {seen[one]} already, and "
                    "one value cannot lead to two codes",
                )


# ---------------------------------------------------------------------------
# What a project or a folder says for all its tables
# ---------------------------------------------------------------------------


def parts(groups: Sequence[Group]) -> dict[str, dict[str, Any]]:
    """List every field ``requirements:`` may name, by where it is.

    Each part holds fields, and a project's own groups as fields by name.
    """
    here = core()
    own = {g.name: g.table for g in groups if g.table}
    below = {g.name: g.column for g in groups if g.column}
    out: dict[str, dict[str, Any]] = {"table": {**here["table"], **own}}
    for kind in KINDS:
        found = {n: f for n, f in here["table"].items() if f.applies(kind)}
        out[kind] = {**found, **own}
    for section, part in SECTIONS.items():
        more = {} if part == "value" else below
        out[section] = {**here[part], **more}
    out["codes"] = dict(here["codes"])
    return out


def check_requirements(said: Any, groups: Sequence[Group]) -> Iterator[Problem]:
    """Check ``requirements:``, a project's or a folder's."""
    root = ("requirements",)
    if said is None:
        return
    if not isinstance(said, Mapping):
        yield Problem(root, "name a part, such as table: or measures:")
        return
    known = parts(groups)
    for part, wanted in said.items():
        if part not in known:
            yield Problem(
                (*root, part), _not_one_of(str(part), known, "a part of a file")
            )
        elif wanted is not None:
            yield from _wanted(wanted, known[part], (*root, part))


def _wanted(
    said: Any, known: Mapping[str, Any], path: Path
) -> Iterator[Problem]:
    if not isinstance(said, Mapping):
        yield Problem(path, "write each field with required or recommended")
        return
    yield from _unknown(said, known, path, "here")
    for name, level in said.items():
        declared, at = known.get(name), (*path, name)
        if isinstance(declared, Mapping):
            yield from _wanted(level, declared, at)
        elif declared is None:
            continue
        elif str(level) not in LEVELS:
            yield Problem(at, _not_one_of(str(level), LEVELS, "a level"))
        elif declared.locked and level != "required":
            yield Problem(
                at,
                f"{name} is always required: varda cannot build the table "
                "without it",
            )


#: What a type can say for every measure that has it.
TYPED = frozenset({"additivity", "default_additivity"})


def check_defaults(said: Any, groups: Sequence[Group]) -> Iterator[Problem]:
    """Check ``defaults:``, the values tables get unless they differ."""
    root = ("defaults",)
    if said is None:
        return
    if not isinstance(said, Mapping):
        yield Problem(root, "name a group of your own fields, then its values")
        return
    known = {g.name: g for g in groups if g.table}
    ours = {
        k for k in said if k not in known and k in {*core()["table"], *TYPED}
    }
    for name in sorted(ours):
        where = (
            "say additivity in a type of your own, under types: in varda.yaml"
            if name in TYPED
            else f"say {name} in each table"
        )
        yield Problem(
            (*root, name), f"defaults are for your own metadata only; {where}"
        )
    others = {k: v for k, v in said.items() if k not in ours}
    yield from _unknown(others, known, root, "of your own")
    for name, values in said.items():
        group, at = known.get(name), (*root, name)
        if group is None:
            continue
        if not isinstance(values, Mapping):
            yield Problem(at, f"write the fields of {name} under it")
            continue
        yield from _unknown(values, group.table, at, f"in {group.title}")
        for key, value in values.items():
            declared = group.table.get(key)
            if declared is not None and value not in (None, "", [], {}):
                yield from _value(value, declared, (*at, key), Names(), {})
