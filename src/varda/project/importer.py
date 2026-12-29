"""``varda import``: table files from tables somebody has already.

It copies what the tables say: names, types, keys, references, code lists and
bounds. What they do not say, such as over what a measure may be summed, it
leaves out, because ``varda check`` then asks for it. A guess would pass every
check and look like a decision.

Some of what it writes does follow from a name only, such as that ``dim_store``
is a dimension. It says so each time, and it lists what it could not carry.

It reads the tables of :mod:`.found`, wherever they came from.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import source
from .fields import COLUMNS, NAME, WORD
from .found import ImportFailedError
from .reader import NAMING, VERSIONED_BY, VERSIONS, link_column, snake

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from .found import Codes, Column, Found, Table


@dataclass
class Imported:
    """The files of a new project, and what to know about them."""

    #: Each file's text, by its path in the project.
    files: dict[str, str] = field(default_factory=dict)
    #: What follows from a name only, so somebody has to look at it.
    inferred: list[str] = field(default_factory=list)
    #: What is there, but not as it was.
    changed: list[str] = field(default_factory=list)
    #: What is not there.
    left: list[str] = field(default_factory=list)


#: What a table's name says about its kind, before or after its own name.
_KIND = {
    "dimension": r"dim(?:ension)?",
    "fact": r"fct|facts?",
    "bridge": r"bridge|brg",
}
#: How the column of a reference starts and ends, around the role.
_REFERENCE = re.compile(r"(dim_|fk_)?(.+?)(_key|_id|_sk|_fk)?", re.IGNORECASE)
#: A number with such a name stands for something, and is not a measure.
_IDENTIFIES = re.compile(
    r"(?:.*_)?(?:key|id|sk|fk|code|number|no|nr|year)", re.IGNORECASE
)
#: What a version column may be called, and the types it then has.
_VERSION_NAMES = {
    "valid_from": r"(?:row_)?(?:valid|effective|start)_(?:from|date|at)",
    "valid_to": r"(?:row_)?(?:valid|effective|expir\w+|end)_(?:to|date|at)",
    "is_current": r"(?:is_)?current(?:_flag|_row)?|is_current_row",
}
_MOMENTS = ("date", "timestamp", "timestamptz")
#: The kinds of number, and those that are whole.
_WHOLE = frozenset({"integer", "bigint"})
_NUMBERS = _WHOLE | {"decimal", "float", "double"}
#: What a constraint compares: a column, quoted in any engine's way.
_NAMED = r'\(*(?:["`\[](?P<quoted>[^"`\]]+)["`\]]|(?P<name>\w+))\)*'
_NUMBER = r"\(*(?P<{}>-?\d+(?:\.\d+)?)\)*"
_CODES = re.compile(
    _NAMED + r"\s+IN\s*\((?P<codes>\s*'(?:[^']|'')*'"
    r"(?:\s*,\s*'(?:[^']|'')*')*)\s*\)\)*",
    re.IGNORECASE,
)
_BETWEEN = re.compile(
    _NAMED
    + r"\s+BETWEEN\s+"
    + _NUMBER.format("low")
    + r"\s+AND\s+"
    + _NUMBER.format("high"),
    re.IGNORECASE,
)
_BOUND = re.compile(_NAMED + r"\s*(?P<op>>=|<=)\s*" + _NUMBER.format("at"))


def project(found: Found, name: str, schema: str | None = None) -> Imported:
    """Write the files of a project for the tables of one schema."""
    schemas = sorted({t.schema for t in found.tables})
    listed = ", ".join(s or '""' for s in schemas)
    if schema is None and len(schemas) > 1:
        msg = (
            f"the tables are in several schemas ({listed}), and a project has "
            "one; choose it with --schema"
        )
        raise ImportFailedError(msg)
    mine = [t for t in found.tables if schema is None or t.schema == schema]
    if not mine:
        msg = f"there are no tables in the schema {schema}, only in {listed}"
        raise ImportFailedError(msg)
    made = _Importer(mine, name, found.options).run()
    views = [v for where, v in found.views if where == mine[0].schema]
    if views:
        made.left.append(f"views: {', '.join(views)}")
    return made


@dataclass
class _Reading:
    """What is known of one table while its file is made."""

    table: Table
    kind: str
    #: What its name in the database starts with, and its name here.
    start: str
    name: str
    #: The key varda makes for a dimension.
    surrogate: Column | None = None
    #: The version column each word stands for.
    versions: dict[str, Column] = field(default_factory=dict)
    #: The dimension each reference leads to, by the column's name.
    links: dict[str, str] = field(default_factory=dict)
    #: What each column is called here, by its name in the database.
    names: dict[str, str] = field(default_factory=dict)
    codes: dict[str, str] = field(default_factory=dict)
    bounds: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: What tells the rows of a fact apart beside its grain.
    telling: frozenset[str] = frozenset()

    @property
    def housekeeping(self) -> frozenset[str]:
        """Name the version columns, as the database does."""
        return frozenset(c.name for c in self.versions.values())

    @property
    def base(self) -> str:
        return snake(self.name)


class _Importer:
    def __init__(
        self, found: Sequence[Table], name: str, options: Mapping[str, str]
    ) -> None:
        self.project = name
        self.options = options
        self.out = Imported()
        self.lists: dict[str, dict[str, Any]] = {}
        self.known: dict[Any, str] = {}
        self.schema = found[0].schema
        #: What is said once for all the columns it holds for.
        self.together: dict[str, list[str]] = {}
        self.native = any(
            c.codes is not None and c.codes.native
            for t in found
            for c in t.columns.values()
        )
        self.readings = self._readings(found)
        self.naming: dict[str, str] = {}

    def run(self) -> Imported:
        """Make every file."""
        for reading in self.readings:
            self._keys(reading)
        for reading in self.readings:
            self._links(reading)
        self._conventions()
        written = {
            f"tables/{r.base}.yaml": self._table(r) for r in self.readings
        }
        settings: dict[str, Any] = {"name": self.project}
        if self.naming:
            settings["naming"] = self.naming
        settings["options"] = {**self.options, "schema": self.schema}
        if self.native:
            settings["options"]["enums"] = "native"
        self._write("varda.yaml", settings)
        for path, data in written.items():
            self._write(path, data)
        for name, data in self.lists.items():
            self._write(f"codes/{snake(name)}.yaml", data)
        for heading, where in self.together.items():
            group, _, what = heading.partition(": ")
            lines = {"changed": self.out.changed, "left": self.out.left}[group]
            lines.append(f"{what}: {', '.join(where)}")
        return self.out

    def _write(self, path: str, data: Mapping[str, Any]) -> None:
        self.out.files[path] = source.write(_texts(data))

    def _note(self, heading: str, where: object) -> None:
        """Say one thing about many columns in one line."""
        self.together.setdefault(heading, []).append(str(where))

    # --- which table is what ---------------------------------------------

    def _readings(self, found: Sequence[Table]) -> list[_Reading]:
        """Say of each table what kind it is, and name it."""
        led_to = {
            reference.target.table
            for t in found
            for column in t.columns.values()
            for reference in column.references
            if reference.target and reference.target.table is not t
        }
        out: list[_Reading] = []
        for table in found:
            kind, start, stem = _named_kind(table.name)
            if not kind:
                kind, why = _shaped(table, referenced=table in led_to)
                self.out.inferred.append(
                    f"{table.name} is a {kind}, because {why}"
                )
            name = _distinct(_camel(stem), {r.name for r in out})
            out.append(_Reading(table, kind, start, name))
        return out

    def _keys(self, reading: _Reading) -> None:
        """Find the key and the version columns of a dimension."""
        table = reading.table
        if reading.kind != "dimension":
            return
        reading.versions = _versions(table)
        if reading.versions:
            listed = ", ".join(c.name for c in reading.versions.values())
            self.out.inferred.append(
                f"{table.name} is SCD type 2, because it has {listed}"
            )
        key = table.key
        if len(key) == 1:
            reading.surrogate = key[0]
            if not _whole(key[0]):
                self.out.inferred.append(
                    f"{key[0]} is the surrogate key, though it is no "
                    "integer; if the source gives it, it is the natural key"
                )
            return
        if not key and (likely := _likely_key(reading)) is not None:
            reading.surrogate = likely
            self.out.inferred.append(
                f"{likely} is the surrogate key, by its name; there is no "
                "primary key, and varda declares one"
            )
            return
        self.out.changed.append(
            f"{table.name} has no key of one column, so varda adds "
            f"{reading.base}_key, and a primary key on it"
        )

    def _links(self, reading: _Reading) -> None:
        """Find the dimension that each reference leads to."""
        for column in reading.table.columns.values():
            if column is reading.surrogate:
                if column.references:
                    self._note(
                        "left: foreign keys that are the table's own key",
                        column,
                    )
                continue
            if column.name in reading.housekeeping:
                continue
            target = self._declared(column) or self._undeclared(column)
            if target is not None:
                reading.links[column.name] = target.name

    def _declared(self, column: Column) -> _Reading | None:
        """Follow a foreign key to the key of a dimension."""
        for key in column.references:
            if key.alone and key.target is not None:
                there = next(
                    (r for r in self.readings if r.surrogate is key.target),
                    None,
                )
                if there is not None:
                    if key.acts:
                        self._note(
                            "left: what a foreign key does on a change "
                            "(ON DELETE, ON UPDATE, DEFERRABLE)",
                            column,
                        )
                    return there
            self._note(
                "left: foreign keys to something else than the key of a "
                "dimension",
                f"{column} to {key.said}",
            )
        return None

    def _undeclared(self, column: Column) -> _Reading | None:
        """Follow a name that ends as the key of one dimension does.

        Many a warehouse declares no foreign keys. A key called ``id`` says
        nothing, so it needs a name of its own.
        """
        if column.references:
            return None
        name = column.name.lower()
        found = [
            r
            for r in self.readings
            if r.surrogate is not None
            and "_" in _stored(r)
            and f"_{name}".endswith(f"_{_stored(r).lower()}")
            and _alike(r.surrogate, column)
            and r.table is not column.table
        ]
        longest = max((len(_stored(r)) for r in found), default=0)
        found = [r for r in found if len(_stored(r)) == longest]
        if len(found) != 1:
            return None
        self.out.inferred.append(
            f"{column} leads to {found[0].table.name}, by its name; there is "
            "no foreign key, and varda declares one"
        )
        return found[0]

    # --- what things are called -------------------------------------------

    def _conventions(self) -> None:
        """Say once what most names have in common."""
        for kind, usual in NAMING.items():
            starts = Counter(r.start for r in self.readings if r.kind == kind)
            if starts:
                start, many = starts.most_common(1)[0]
                if start != usual and many * 2 > starts.total():
                    self.naming[kind] = start
        dimensions = [r for r in self.readings if r.surrogate is not None]
        keys = {
            _pattern(r.surrogate.name, r.table.name)
            for r in dimensions
            if r.surrogate is not None
        }
        if len(keys) == 1 and len(dimensions) > 1:
            [key] = keys
            if WORD.fullmatch(key.replace("{table}", "t")):
                self.naming["surrogate_key"] = key
        shapes: Counter[str] = Counter()
        for reading in self.readings:
            shapes.update(_role(name)[1] for name in reading.links)
        if shapes:
            shape, many = shapes.most_common(1)[0]
            if shape != link_column("{role}") and many * 2 > shapes.total():
                self.naming["reference"] = shape

    def _name(self, reading: _Reading) -> None:
        """Name every column as a file does, each its own way."""
        taken: set[str] = set()
        words = {c.name: word for word, c in reading.versions.items()}
        if reading.surrogate is not None:
            words[reading.surrogate.name] = self._surrogate(reading)
        for column in reading.table.columns.values():
            if column.name in words:
                reading.names[column.name] = words[column.name]
                taken.add(words[column.name])
        for column in reading.table.columns.values():
            if column.name in words or column.name in reading.links:
                continue
            name = _distinct(_word(column.name), taken)
            reading.names[column.name] = name
            taken.add(name)
        for linked in reading.links:
            role = _word(_role(linked)[0])
            if role in taken:
                role = _distinct(f"{role}_ref", taken)
            reading.names[linked] = role
            taken.add(role)

    def _surrogate(self, reading: _Reading) -> str:
        """Name the key of a dimension, as varda does if it can."""
        usual = f"{reading.base}_key"
        if reading.surrogate is None or "surrogate_key" in self.naming:
            return usual
        stored = reading.surrogate.name
        return stored if WORD.fullmatch(stored) else usual

    # --- a table ----------------------------------------------------------

    def _table(self, reading: _Reading) -> dict[str, Any]:
        """Write one table."""
        table, kind = reading.table, reading.kind
        self._name(reading)
        self._constraints(reading)
        out: dict[str, Any] = {kind: reading.name}
        if table.description:
            out["description"] = table.description
        start = self.naming.get(kind, NAMING[kind])
        if table.name != f"{start}{reading.base}":
            out["physical_name"] = table.name
        if kind == "dimension":
            unique = self._dimension(reading, out)
        else:
            unique = self._grain(reading, out)
        links, columns, measures = self._columns(reading, unique)
        parts = {"dimensions": links, COLUMNS[kind]: columns}
        if kind == "dimension":
            parts = {COLUMNS[kind]: columns, "dimensions": links}
        parts["measures"] = measures
        out |= {k: v for k, v in parts.items() if v}
        self._behind(reading)
        return out

    def _columns(
        self, reading: _Reading, unique: frozenset[str]
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Write every column: the references, the measures and the others."""
        table = reading.table
        links: dict[str, Any] = {}
        columns: dict[str, Any] = {}
        measures: dict[str, Any] = {}
        for column in table.columns.values():
            name = reading.names[column.name]
            if column.name in reading.links:
                links[name] = self._link(reading, column)
            elif column is reading.surrogate:
                made = self._key(reading, column)
                if made:
                    columns[name] = made
            elif column.name in reading.housekeeping:
                made = self._version(name, column)
                if made:
                    columns[name] = made
            elif reading.kind != "dimension" and _measured(
                column, reading, unique
            ):
                measures[name] = self._column(reading, column, required=True)
            else:
                columns[name] = self._column(
                    reading, column, required=name in unique
                )
        if measures:
            self.out.inferred.append(
                f"the measures of {table.name} are {', '.join(measures)}, "
                "being its other numbers"
            )
        return links, columns, measures

    def _dimension(
        self, reading: _Reading, out: dict[str, Any]
    ) -> frozenset[str]:
        """Write how a member is recognized; say which columns that takes."""
        if reading.versions:
            out["scd_type"] = 2
            if list(reading.versions) != list(VERSIONED_BY):
                out["version_columns"] = list(reading.versions)
        name = self._surrogate(reading)
        if name != f"{reading.base}_key":
            out["surrogate_key"] = name
        keys: dict[tuple[str, ...], str] = {}
        # That the surrogate key is unique, the primary key says.
        given = [k for k in reading.table.unique if k[1] != [_stored(reading)]]
        if reading.surrogate is None:
            stored = [c.name for c in reading.table.key]
            given = [("", stored), *given] if stored else given
        for named, columns in given:
            own = [c for c in columns if c not in reading.housekeeping]
            if any(c in reading.links or c == _stored(reading) for c in own):
                self._note(
                    "left: unique keys of a dimension with a reference in them",
                    f"{reading.table.name} ({', '.join(columns)})",
                )
            elif own:
                names = tuple(reading.names[c] for c in own)
                keys.setdefault(names, named)
        if len(keys) == 1:
            [names] = keys
            out["natural_key"] = names[0] if len(names) == 1 else list(names)
            return frozenset(names)
        if keys:
            out["alternate_keys"] = _alternates(keys)
            self.out.inferred.append(
                f"{reading.table.name} has several unique keys, so all are "
                "alternate keys; if one of them is the natural key, say so"
            )
        return frozenset()

    def _grain(self, reading: _Reading, out: dict[str, Any]) -> frozenset[str]:
        """Write what tells the rows apart, where the table says it.

        A number of the table's own does not: that a row has one is no
        answer to what a row is.
        """
        table = reading.table
        key = tuple(c.name for c in table.key)
        unique = {tuple(columns): named for named, columns in table.unique}
        unique.pop(key, None)
        numbered = (
            len(key) == 1
            and key[0] not in reading.links
            and key[0] not in reading.codes
            and (_whole(table.key[0]) or table.key[0].kind == "uuid")
        )
        grain: tuple[str, ...] = ()
        others = dict(unique)
        if key and not numbered:
            grain = key
        elif len(unique) == 1:
            [grain] = unique
            others = {key: "row"} if key else {}
        elif key:
            others[key] = "row"
        if key:
            self._note(
                "changed: primary keys of facts and bridges, which become "
                "unique keys",
                table.name,
            )
        if grain:
            out["grain_columns"] = [reading.names[c] for c in grain]
        elif numbered:
            self.out.inferred.append(
                f"{table.name} does not say its grain: {key[0]} only numbers "
                "the rows"
            )
        kept = {}
        for columns, named in others.items():
            if reading.kind == "fact" and not any(
                _measured(table.columns[c], reading, frozenset())
                for c in columns
            ):
                kept[tuple(reading.names[c] for c in columns)] = named
            else:
                self._note(
                    "left: unique keys beside the grain",
                    f"{table.name} ({', '.join(columns)})",
                )
        if kept:
            out["alternate_keys"] = _alternates(kept)
        reading.telling = frozenset(c for columns in kept for c in columns)
        return frozenset(reading.names[c] for c in grain)

    # --- a column ---------------------------------------------------------

    def _said(self, column: Column) -> dict[str, Any]:
        said = column.description
        return {"description": said} if said else {}

    def _link(self, reading: _Reading, column: Column) -> Any:
        """Write a reference to a dimension."""
        self._type(column)  # that of the key it leads to, but it may be said
        role = reading.names[column.name]
        target = reading.links[column.name]
        key = next(r.surrogate for r in self.readings if r.name == target)
        if key is not None and key.kind != column.kind:
            self._note(
                "changed: references of another type than the key they lead "
                "to, now of its type",
                column,
            )
        details = {"to": target, **self._said(column)}
        if column.nullable:
            details["required"] = False
        usual = self.naming.get("reference") or link_column("{role}")
        if column.name != usual.replace("{role}", role):
            details["physical_name"] = column.name
        return details["to"] if len(details) == 1 else details

    def _key(self, reading: _Reading, column: Column) -> dict[str, Any] | None:
        """Write what a surrogate key says beyond being one."""
        details = {**self._typed(reading, column), **self._said(column)}
        if details.get("type") == "integer":
            del details["type"]
        name = reading.names[column.name]
        usual = self.naming.get("surrogate_key") or name
        if column.name != usual.replace("{table}", reading.table.name):
            details["physical_name"] = column.name
        if reading.table.numbered is column:
            self._note(
                "changed: keys the database numbers, which your load gives "
                "now, unless you set surrogate-keys: sequence",
                column,
            )
        return details or None

    def _version(self, name: str, column: Column) -> dict[str, Any] | None:
        """Write what a version column says beyond what varda does."""
        _, typed, required, _ = VERSIONS[name]
        details: dict[str, Any] = {}
        found = self._type(column)
        if found != typed:
            details["type"] = found
        details |= self._said(column)
        if column.nullable is required:
            details["required"] = not column.nullable
        if column.name != name:
            details["physical_name"] = column.name
        return details or None

    def _column(
        self, reading: _Reading, column: Column, *, required: bool
    ) -> Any:
        """Write a column, or a measure without what it can be summed over."""
        details = {**self._typed(reading, column), **self._said(column)}
        if column.nullable is required:
            details["required"] = not column.nullable
        details |= reading.bounds.get(column.name, {})
        if column.name != reading.names[column.name]:
            details["physical_name"] = column.name
        return details["type"] if set(details) == {"type"} else details

    def _typed(self, reading: _Reading, column: Column) -> dict[str, Any]:
        """Write a type, or nothing where varda has none like it."""
        listed = reading.codes.get(column.name)
        if listed is not None:
            wide = column.length
            return {"type": f"{listed}({wide})" if wide else listed}
        found = self._type(column)
        return {"type": found} if found else {}

    def _type(self, column: Column) -> str:
        """Name a type as a file does, and say what of it is lost."""
        name = column.kind
        if not name:
            called = f" ({column.stored})" if column.stored else ""
            self._note(
                "left: types that varda doesn't have, so choose one",
                f"{column}{called}",
            )
            return ""
        if column.lost:
            self._note(f"changed: {column.lost}", column)
        if name == "text" and column.length:
            return f"text({column.length})"
        if name == "decimal" and column.precision is not None:
            return f"decimal({column.precision},{column.scale or 0})"
        return name

    # --- code lists and bounds --------------------------------------------

    def _constraints(self, reading: _Reading) -> None:
        """Read code lists and bounds, and name the checks that are neither."""
        for column in reading.table.columns.values():
            if column.codes is not None:
                reading.codes[column.name] = self._enum(
                    reading, column, column.codes
                )
        for text in reading.table.checks:
            if not (self._listed(reading, text) or _bounded(reading, text)):
                self._note(
                    "left: CHECK constraints that are no bound and no list of "
                    "codes",
                    f"{reading.table.name} ({text})",
                )

    def _enum(self, reading: _Reading, column: Column, codes: Codes) -> str:
        """Write the code list of a type, once for all its columns."""
        if codes.same in self.known:
            return self.known[codes.same]
        name = self._list_name(reading, column, codes.name)
        self.known[codes.same] = name
        data: dict[str, Any] = {"codes": name}
        if codes.description:
            data["description"] = codes.description
        if self.native and codes.native:
            if codes.stored and codes.stored != snake(name):
                data["physical_name"] = codes.stored
        elif self.native:
            self._note("changed: codes stored as text, now as a type", column)
        meant = codes.meant
        if meant:
            self.out.inferred.append(
                f"the values of {name} in Python are what the source writes "
                "(source_value), as they differ from the codes"
            )
        data["values"] = {
            code: {"source_value": meant[code]} if code in meant else None
            for code in codes.values
        }
        self.lists[name] = data
        return name

    def _listed(self, reading: _Reading, text: str) -> bool:
        """Read ``kind IN ('A', 'B')`` as a code list."""
        found = _CODES.fullmatch(text)
        column = found and _compared(reading.table, found)
        if found is None or column is None or column.kind != "text":
            return False
        if column.name in reading.links or column.name in reading.codes:
            return False
        codes = tuple(
            c.replace("''", "'")
            for c in re.findall(r"'((?:[^']|'')*)'", found["codes"])
        )
        same = (column.name, frozenset(codes))
        if same not in self.known:
            name = self._list_name(reading, column, "")
            self.known[same] = name
            self.lists[name] = {
                "codes": name,
                "values": dict.fromkeys(codes),
            }
        reading.codes[column.name] = self.known[same]
        if self.native:
            self._note("changed: codes stored as text, now as a type", column)
        return True

    def _list_name(self, reading: _Reading, column: Column, named: str) -> str:
        name = _camel(named or column.name)
        if name in self.lists:
            name = f"{reading.name}{_camel(column.name)}"
        return _distinct(name, self.lists)

    # --- what stays behind ------------------------------------------------

    def _behind(self, reading: _Reading) -> None:
        """Name what a table has and a file has no place for."""
        table = reading.table
        for index in table.indexes:
            self._note("left: indexes", index)
        if table.info:
            self._note(
                "left: info of tables",
                f"{table.name} ({', '.join(table.info)})",
            )
        for column in table.columns.values():
            if column.info:
                self._note(
                    "left: info of columns",
                    f"{column} ({', '.join(column.info)})",
                )
            if column.computed:
                self._note("left: how a column is computed", column)
            elif column.default:
                self._note("left: defaults", column)


# --- reading a table ------------------------------------------------------


def _whole(column: Column) -> bool:
    """Say whether a column holds whole numbers, however wide."""
    return column.kind in _WHOLE or (
        column.kind == "decimal"
        and column.precision is not None
        and not column.scale
    )


def _alike(one: Column, other: Column) -> bool:
    """Say whether two columns can hold the same key, whatever the size."""
    return one.kind == other.kind or (_whole(one) and _whole(other))


def _likely_key(reading: _Reading) -> Column | None:
    """Find the key of a dimension that declares none, by its name.

    Many a pipeline makes its tables from a query, and those have no keys.
    An ``_id`` may well be the source's, and is in each version of a row. So
    it counts only for a number or a uuid, where there are no versions.
    """
    named = {c.name.lower(): c for c in reading.table.columns.values()}
    stems = (reading.base, reading.table.name.lower())
    for end in ("key", "sk"):
        for stem in stems:
            if found := named.get(f"{stem}_{end}"):
                return found
    if not reading.versions:
        for name in (*(f"{stem}_id" for stem in stems), "id"):
            found = named.get(name)
            if found and (_whole(found) or found.kind == "uuid"):
                return found
    return None


def _named_kind(name: str) -> tuple[str, str, str]:
    """Read a table's kind from its name: the kind, the start, the rest."""
    for kind, words in _KIND.items():
        if found := re.fullmatch(rf"((?:{words})_)(.+)", name, re.IGNORECASE):
            return kind, found[1], found[2]
        titled = re.fullmatch(rf"((?i:{words}))([A-Z].*)", name)
        if titled and name[0].isupper() and not name.isupper():
            return kind, titled[1], titled[2]
        if found := re.fullmatch(rf"(.+)_(?:{words})", name, re.IGNORECASE):
            return kind, "", found[1]
    return "", "", name


def _shaped(table: Table, *, referenced: bool) -> tuple[str, str]:
    """Read a table's kind from its shape, and say why."""
    links = [c for c in table.columns.values() if c.references]
    if referenced:
        return "dimension", "another table references it"
    if not links:
        return "dimension", "it references no table"
    if len(links) == 2 and len(table.columns) <= 3:  # noqa: PLR2004 - a pair
        return "bridge", "it is little more than two references"
    return "fact", "it references others and none references it"


def _versions(table: Table) -> dict[str, Column]:
    """Find the version columns, if it has a start and another one."""
    out: dict[str, Column] = {}
    for word, pattern in _VERSION_NAMES.items():
        typed = ("boolean",) if word == "is_current" else _MOMENTS
        found = [
            c
            for c in table.columns.values()
            if re.fullmatch(pattern, c.name, re.IGNORECASE) and c.kind in typed
        ]
        if len(found) == 1:
            out[word] = found[0]
    return out if "valid_from" in out and len(out) > 1 else {}


def _measured(
    column: Column, reading: _Reading, unique: frozenset[str]
) -> bool:
    """Say whether a number can be a measure: it stands for nothing else."""
    return (
        column.kind in _NUMBERS
        and column.name not in reading.links
        and column.name not in reading.codes
        and reading.names[column.name] not in unique | reading.telling
        and column not in reading.table.key
        and _IDENTIFIES.fullmatch(column.name) is None
    )


def _stored(reading: _Reading) -> str:
    return reading.surrogate.name if reading.surrogate is not None else ""


def _compared(table: Table, found: re.Match[str]) -> Column | None:
    """Find the column that a constraint compares, in any case."""
    name = found["quoted"] or found["name"]
    alike = [
        c
        for c in table.columns.values()
        if c.name.casefold() == name.casefold()
    ]
    return table.columns.get(name) or (alike[0] if len(alike) == 1 else None)


def _limits(table: Table, text: str) -> tuple[Column | None, dict[str, str]]:
    """Read a constraint as one column's bounds; no column if it is another."""
    if between := _BETWEEN.fullmatch(text):
        return _compared(table, between), {
            "minimum": between["low"],
            "maximum": between["high"],
        }
    found: dict[str, str] = {}
    columns: set[Column | None] = set()
    for part in re.split(r"\s+AND\s+", text, flags=re.IGNORECASE):
        bound = _BOUND.fullmatch(part)
        word = "minimum" if bound and bound["op"] == ">=" else "maximum"
        if bound is None or word in found:
            return None, {}
        found[word] = bound["at"]
        columns.add(_compared(table, bound))
    return (columns.pop() if len(columns) == 1 else None), found


def _bounded(reading: _Reading, text: str) -> bool:
    """Read a constraint as the least and the most a number may be."""
    column, found = _limits(reading.table, text)
    if column is None or column is reading.surrogate:
        return False
    if column.name in reading.links or column.kind not in _NUMBERS:
        return False
    mine = reading.bounds.setdefault(column.name, {})
    if set(mine) & set(found):
        return False
    for word, value in found.items():
        # Quoted where a float would write it another way.
        number = int(value) if "." not in value else float(value)
        mine[word] = number if str(number) == value else value
    return True


# --- names ----------------------------------------------------------------


def _word(name: str) -> str:
    """Name a column as a file does."""
    if WORD.fullmatch(name):
        return name
    plain = re.sub(r"\W+", "_", name).strip("_")
    plain = plain.lower() if plain.isupper() else snake(plain)
    return plain if WORD.fullmatch(plain) else f"c_{plain}"


def _camel(name: str) -> str:
    """Name a table or a code list as a file does: ``StoreVisit``."""
    lowered = name.lower() if name.isupper() else name
    words = re.split(r"[^A-Za-z0-9]+", lowered)
    made = "".join(w[:1].upper() + w[1:] for w in words)
    return made if NAME.fullmatch(made) else f"T{made}"


def _distinct(name: str, taken: Iterable[str]) -> str:
    """Keep a name apart from those there are, as a file's name too."""
    others, mine, number = {snake(one) for one in taken}, name, 2
    while snake(mine) in others:
        mine, number = f"{name}{number}", number + 1
    return mine


def _role(column: str) -> tuple[str, str]:
    """Take a reference's name apart: the role, and what is around it."""
    found = _REFERENCE.fullmatch(column)
    if found is None:
        return column, "{role}"
    start, role, end = found.groups()
    return role, f"{start or ''}{{role}}{end or ''}"


def _pattern(key: str, table: str) -> str:
    """Write the name of a key as ``naming:`` does."""
    if key.startswith(f"{table}_"):
        return f"{{table}}{key.removeprefix(table)}"
    return key


def _alternates(keys: Mapping[tuple[str, ...], str]) -> dict[str, Any]:
    """Write unique keys, each by the name it has or that of its columns."""
    out: dict[str, Any] = {}
    for columns, named in keys.items():
        name = _distinct(_word(named or "_".join(columns)), out)
        out[name] = list(columns)
    return out


def _texts(value: Any) -> Any:
    """Make a text of somebody's own kind plain."""
    if isinstance(value, dict):
        return {str(k): _texts(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_texts(v) for v in value]
    return str(value) if isinstance(value, str) else value
