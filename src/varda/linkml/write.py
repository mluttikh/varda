"""Turning a LinkML model into table files.

Reads the model the engine built rather than the schema, so whatever the
engine understood is what is written, and derives nothing twice: a column
varda would add by itself is left out, unless somebody described it.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from varda import analysis
from varda.project import source
from varda.project.fields import (
    COLUMNS,
    DATATYPES,
    NAME,
    UNIT_KEYS,
    VERSIONED,
    WORD,
)
from varda.project.reader import (
    ADDITIVITY,
    FACT_TYPES,
    NAMING,
    REASONS,
    ROLES,
    SCD_TYPES,
    VERSIONED_BY,
    VERSIONS,
    link_column,
    snake,
)
from varda.snapshot import (
    Additivity,
    Column,
    ColumnRole,
    Enumeration,
    Hierarchy,
    HierarchyKind,
    Mappings,
    Table,
    Unit,
)

from . import read

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

    from varda.snapshot import Model

    from .settings import Settings

_PREFIX = re.compile(
    r"^((Dim|Fct|Fact|Bridge|Dimension)(?=[A-Z])|(dim|fct|fact|bridge)_)"
)
_TYPES = {
    **{linkml: name for name, (linkml, _) in DATATYPES.items()},
    "uriorcurie": "uri",
    "ncname": "text",
}
_KINDS = {role: kind for kind, role in ROLES.items()}
_VERSION_NAMES = {role: name for name, (role, *_) in VERSIONS.items()}
_ADDITIVITY = {found: word for word, found in ADDITIVITY.items()}
_FIELD_TYPES = {
    **{name: name for name in ("integer", "decimal", "boolean", "date")},
    "float": "decimal",
    "double": "decimal",
    "uri": "link",
}
_NOTHING = {reason: word for word, reason in REASONS.items()}
_MADE = {ColumnRole.SURROGATE_KEY, ColumnRole.DURABLE_KEY, *_VERSION_NAMES}
#: The annotations of varda's own that are carried over, under any name.
_CARRIED = frozenset(
    f"varda:{name}"
    for name in (
        *("role", "grain", "grain_statement", "hierarchies", "fact_type"),
        *("scd", "default_additivity", "physical_name", "unbound"),
        *("references", "lands_on", "previous_of", "additivity"),
        *("determines", "unit_from", "means_from", "as_of"),
        *("semi_additive_over", "semi_additive_aggregate"),
        *("max_length", "precision", "scale"),
    )
)


def convert(
    model: Model, settings: Settings
) -> tuple[dict[str, str], list[str]]:
    """Write a model as table files: the files, and what was left behind."""
    return _Converter(model, settings).run()


class _Converter:
    def __init__(self, model: Model, settings: Settings) -> None:
        self.model = model
        self.settings = settings
        self.left: list[str] = []
        self.files: dict[str, str] = {}
        self.names = _distinct(
            {t.name: _camel(_PREFIX.sub("", t.name)) for t in model.tables},
            {t.name: _camel(t.name) for t in model.tables},
        )
        self.enums = _distinct({e.name: _camel(e.name) for e in model.enums})
        self.types = self._named_types()
        #: The columns of the table being written that are in a key of their
        #: own, beside the natural key.
        self.alternates: set[str] = set()

    def run(self) -> tuple[dict[str, str], list[str]]:
        self._write("varda.yaml", self._settings())
        for table in self.model.tables:
            name = snake(self.names[table.name])
            self._write(f"tables/{name}.yaml", self._table(table))
        for prefix, profile in self.settings.profiles.items():
            self._fields(prefix, profile)
        for enum in self.model.enums:
            name = self.enums[enum.name]
            self._write(f"codes/{snake(name)}.yaml", self._codes(enum, name))
        imported = sorted({t.origin for t in self.model.tables if t.origin})
        self.left += [
            f"copied: the tables of {origin}, an import of the model, into "
            "this project; to share them, convert that file by itself, name "
            "its folder under shared: in varda.yaml, and delete the copies"
            for origin in imported
        ]
        return self.files, self.left

    def _write(self, rel: str, data: Mapping[str, Any]) -> None:
        """Add one file, beside another that would have the same name."""
        stem, twice = rel.removesuffix(".yaml"), 2
        while rel in self.files:
            rel, twice = f"{stem}_{twice}.yaml", twice + 1
        self.files[rel] = source.write(data)

    def _fields(self, prefix: str, profile: pathlib.Path) -> None:
        """Turn a profile ``varda.toml`` names into a file of ``fields/``."""
        view = read.schema(profile)
        out: dict[str, Any] = {}
        if view.schema.title:
            out["title"] = str(view.schema.title)
        if view.schema.description:
            out["help"] = " ".join(str(view.schema.description).split())
        for cls in view.schema.classes.values():
            part = read.text(cls, f"{prefix}:applies_to")
            if part not in {"table", "column"}:
                continue
            fields = out.setdefault(part, {})
            for name, slot in (cls.attributes or {}).items():
                if str(slot.range) in view.schema.classes:
                    self.left.append(
                        f"left behind: the field {prefix}:{name}, which holds "
                        "fields of its own"
                    )
                    continue
                fields[str(name)] = _field(view, slot)
        self._write(f"fields/{prefix}.yaml", out)

    def _named_types(self) -> dict[str, str]:
        """Find the model's own types, and what each stands for.

        A named type here has its size too, which LinkML says per column. So
        a type is kept by name where every column gives it one size, and
        written out in full on each column where they differ.
        """
        found: dict[str, set[str]] = {}
        for table in self.model.tables:
            for column in table.columns:
                if column.enum is None and column.range not in _TYPES:
                    found.setdefault(column.range, set()).add(_type(column))
        return {
            name: next(iter(sizes))
            for name, sizes in sorted(found.items())
            if len(sizes) == 1
            and WORD.fullmatch(name)
            and name not in DATATYPES
            and _type_known(self.model, name)
        }

    def _settings(self) -> dict[str, Any]:
        model = self.model
        out: dict[str, Any] = {"name": model.name}
        if model.title:
            out["title"] = model.title
        said = read.description(model.source)
        if said:
            out["description"] = said
        out["iri"] = model.schema_id
        if model.version:
            out["version"] = model.version
        if licensed := read.schema(model.source).schema.license:
            out["license"] = {"title": str(licensed)}
        used = {p for p in model.prefixes if self._uses(p)}
        if used:
            out["prefixes"] = {p: model.prefixes[p] for p in sorted(used)}
        if self.types:
            out["types"] = self.types
        bound = self.settings.bind
        if bound is not None:
            vocabulary = {
                "pinned": {
                    name: self._pinned(path)
                    for name, path in bound.ontologies.items()
                },
                "releases": dict(bound.releases),
                "standard": list(bound.standard),
                "language": bound.language,
            }
            asked = {
                "off": (),
                "tables": ("table",),
                "columns": ("table", *COLUMNS.values(), "measures"),
            }[(self.settings.data.get("bind") or {}).get("require", "tables")]
            if asked:
                out["requirements"] = {
                    part: {"means": "recommended"} for part in asked
                }
            out["vocabulary"] = {k: v for k, v in vocabulary.items() if v}
        return out | self._run()

    def _run(self) -> dict[str, Any]:
        """Carry what ``varda.toml`` says of a run."""
        said = self.settings.data
        rules = {
            "skip": [c for c in said.get("exempt") or [] if self._rule(c)],
            "severity": {
                c: level
                for c, level in (said.get("severity") or {}).items()
                if self._rule(c)
            },
        }
        out = {
            "options": said.get("options"),
            "output": said.get("output"),
            "generators": said.get("generator"),
            "extensions": said.get("extensions"),
            "rules": {k: v for k, v in rules.items() if v},
        }
        if said.get("output"):
            self.left.append(
                "changed: the paths of [output] in varda.toml now start at "
                "the folder varda.yaml is in"
            )
        return {k: v for k, v in out.items() if v}

    def _rule(self, code: str) -> bool:
        """Say whether a rule is still there, and name one that is not."""
        found = self.model.registry.rule(str(code)) is not None
        if not found:
            self.left.append(
                f"left behind: what varda.toml says of the rule {code}, which "
                "is no rule any more"
            )
        return found

    def _pinned(self, path: pathlib.Path) -> str:
        """Copy a pinned digest into the project; return where it is."""
        rel = f"meaning/{path.name}"
        self.files[rel] = path.read_text(encoding="utf-8")
        return rel

    def _uses(self, prefix: str) -> bool:
        """Say whether anything in the model is bound with a prefix."""
        found: list[str | None] = [e.uri for e in self.model.enums]
        found += [v.meaning for e in self.model.enums for v in e.values]
        for table in self.model.tables:
            elements: list[Table | Column] = [table, *table.columns]
            for element in elements:
                found.append(element.uri)
                found += [term for _, term in element.mappings.items()]
        return any(term and term.startswith(f"{prefix}:") for term in found)

    def _table(  # noqa: C901 — one branch per optional field
        self, table: Table
    ) -> dict[str, Any]:
        kind = _KINDS[table.role] if table.role else "dimension"
        name = self.names[table.name]
        out: dict[str, Any] = {kind: name}
        if table.title:
            out["title"] = table.title
        out["description"] = table.description or None
        for word, fact_type in FACT_TYPES.items():
            if table.fact_type == fact_type:
                out["fact_type"] = word
        for number, scd in SCD_TYPES.items():
            if table.scd == scd:
                out["scd_type"] = number
        if table.default_additivity is not None:
            out["default_additivity"] = _ADDITIVITY[table.default_additivity]
        if table.grain_statement:
            out["grain"] = " ".join(table.grain_statement.split())
        if table.grain:
            out["grain_columns"] = [
                self._short(r.target) if r.target else r.name
                for r in table.grain
            ]
        if table.physical != f"{NAMING[kind]}{snake(name)}":
            out["physical_name"] = table.physical
        made = self._keys(table, name, out)
        out["means"] = _means(table.uri, table.mappings, table)
        out["also_called"] = list(table.aliases) or None
        self._own(table.annotations, str(table), out)
        links = {
            self._short(c): self._link(c)
            for c in table.columns
            if c.role == ColumnRole.FOREIGN_KEY
        }
        columns = {
            c.name: self._column(c)
            for c in table.columns
            if c.role
            in {
                ColumnRole.ATTRIBUTE,
                ColumnRole.NATURAL_KEY,
                ColumnRole.DEGENERATE_DIMENSION,
            }
        }
        columns = {_word(k): v for k, v in columns.items()} | made
        measures = {_word(c.name): self._measure(c) for c in table.measures}
        parts = {"dimensions": links, COLUMNS[kind]: columns}
        if kind == "dimension":
            parts = {COLUMNS[kind]: columns, "dimensions": links}
        parts["measures"] = measures
        out |= {k: v for k, v in parts.items() if v}
        if table.hierarchies:
            out["hierarchies"] = {
                h.name: self._drill(h) for h in table.hierarchies
            }
        return {k: v for k, v in out.items() if v is not None}

    def _keys(
        self, table: Table, name: str, out: dict[str, Any]
    ) -> dict[str, Any]:
        """Write how a row is recognized.

        Returns the columns varda adds by itself that say something of their
        own, which is the only reason to list one.
        """
        made: dict[str, Any] = {}
        natural = [_word(c.name) for c in table.natural_keys]
        alternate = self._alternates(table, natural)
        # On a dimension these make a column a natural key.
        named = alternate if table.is_dimension else []
        self.alternates = {c for _, cols, _ in named for c in cols}
        if alternate:
            out["alternate_keys"] = {
                key: _slim({"columns": cols, "description": said}, "columns")
                for key, cols, said in alternate
            }
        natural = [n for n in natural if n not in self.alternates]
        if natural:
            out["natural_key"] = natural[0] if len(natural) == 1 else natural
        for column in table.surrogate_keys:
            key = _word(column.name)
            if key != f"{snake(name)}_key":
                out["surrogate_key"] = key
            made[key] = self._made(column, key, "integer")
        for column in table.durable_keys:
            key = _word(column.name)
            standard = key == f"{snake(name)}_durable_key"
            out["durable_key"] = True if standard else key
            made[key] = self._made(column, key, "integer")
        versions = []
        for column in table.versioning:
            word = _VERSION_NAMES[column.role] if column.role else ""
            versions.append(word)
            _, typed, required, said = VERSIONS[word]
            made[word] = self._made(
                column, word, typed, required=required, said=said
            )
            if column.name != word:
                self.left.append(
                    f"changed: {column} is called {word} now, and is still "
                    f"{column.physical} in the database"
                )
        if versions and versions != list(VERSIONED_BY):
            out["version_columns"] = versions
        if not versions and table.scd == SCD_TYPES[VERSIONED]:
            self.left.append(
                f"changed: {table} is type 2 without a version column, so "
                f"varda now adds {', '.join(VERSIONED_BY)}"
            )
        return {k: v for k, v in made.items() if v}

    def _alternates(
        self, table: Table, natural: list[str]
    ) -> list[tuple[str, list[str], str]]:
        """List the keys that are more than the natural key said again."""
        out: list[tuple[str, list[str], str]] = []
        grain = {c.name for c in table.grain_columns}
        for key in table.unique_keys:
            columns = [c for c in key.columns if c.role not in _VERSION_NAMES]
            names = [
                _word(c.name) if table.is_dimension else self._short(c)
                for c in columns
            ]
            allowed = {ColumnRole.NATURAL_KEY, ColumnRole.ATTRIBUTE}
            if table.is_fact:
                allowed = {
                    ColumnRole.FOREIGN_KEY,
                    ColumnRole.DEGENERATE_DIMENSION,
                }
            if {c.name for c in key.columns} == grain:
                continue
            can = table.is_dimension or table.is_fact
            if can and all(c.role in allowed for c in columns):
                out.append((_word(key.name), names, key.description))
                continue
            listed = ", ".join(c.name for c in key.columns)
            self.left.append(
                f"left behind: the unique key {key.name} of {table} "
                f"({listed}); a key of a dimension's attributes comes over, "
                "or one of a fact's dimensions and degenerate dimensions"
            )
        if len(natural) == 1 and [names for _, names, _ in out] == [natural]:
            return []
        return out

    def _made(
        self,
        column: Column,
        name: str,
        typed: str,
        *,
        required: bool = True,
        said: str = "",
    ) -> dict[str, Any]:
        """Write what a column says that varda adds, beyond what it is."""
        details = {"type": self._type(column), **self._common(column)}
        if details["type"] == typed:
            del details["type"]
        if details["description"] == said:
            del details["description"]
        if (
            column.required != required
            and column.role != ColumnRole.SURROGATE_KEY
        ):
            details["required"] = column.required
        if column.physical != name:
            details["physical_name"] = column.physical
        return {k: v for k, v in details.items() if v is not None and v != ""}

    def _short(self, column: Column) -> str:
        """Name a column as this format does: a link without its ``_key``."""
        name = _word(column.name)
        if column.role == ColumnRole.FOREIGN_KEY:
            return name.removesuffix("_key")
        return name

    def _determined(self, column: Column) -> list[str]:
        """Name what is the same in every row with one value."""
        return [
            self._short(ref.target) if ref.target else _word(ref.name)
            for ref in column.determines
        ]

    def _type(self, column: Column) -> str:
        """Write a column's type: a code list, a named type, or one of ours."""
        if column.enum is not None:
            name = self.enums.get(column.enum.name, column.enum.name)
            wide = column.max_length
            return name if wide is None else f"{name}({wide})"
        if column.range in self.types:
            return column.range
        if not any(t in _TYPES for t in column.type_chain):
            self.left.append(
                f"changed: the type {column.range} of {column} is text now"
            )
        return _type(column)

    def _common(self, column: Column) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if column.title:
            out["title"] = column.title
        out["description"] = column.description or None
        bound = _means(column.uri, column.mappings, column)
        if isinstance(bound, dict) and bound.get("wanted"):
            bound = {"wanted": column.description or column.name}
        told = [
            self._short(r.target) if r.target else r.name
            for r in column.means_from
        ]
        if told:
            bound = {"from": told[0] if len(told) == 1 else told}
        out["means"] = bound
        out["also_called"] = list(column.aliases) or None
        self._own(column.annotations, str(column), out)
        return out

    def _link(self, column: Column) -> Any:
        target = column.references.name if column.references else ""
        details = {"to": self.names.get(target, target)}
        if column.lands_on is not None and "DURABLE" in column.lands_on:
            details["joins_on"] = "durable_key"
        details |= self._common(column)
        if column.determines:
            details["determines"] = self._determined(column)  # type: ignore[assignment]
        if column.as_of is not None:
            when = column.as_of
            named = (
                self._short(when.target) if when.target else _word(when.name)
            )
            held = column.as_of_attribute
            details["as_of"] = f"{named}.{_word(held)}" if held else named
        if not column.required:
            details["required"] = False  # type: ignore[assignment]
        plain = link_column(self._short(column))
        if column.physical != plain:
            details["physical_name"] = column.physical
        return _slim(details, "to")

    def _column(self, column: Column) -> Any:
        details = {"type": self._type(column), **self._common(column)}
        if column.unit_of_measure is not None:
            details["unit"] = _unit(column.unit_of_measure)
        if column.unit_from is not None:
            unit = column.unit_from
            named = self._short(unit.target) if unit.target else unit.name
            details["unit"] = {"from": named}
        name = _word(column.name)
        by_itself = False
        if name in self.alternates or column.role == ColumnRole.NATURAL_KEY:
            by_itself = not self.alternates
        elif column.role == ColumnRole.DEGENERATE_DIMENSION or (
            not column.table.is_dimension
        ):
            by_itself = column in column.table.grain_columns
        if column.required != by_itself:
            details["required"] = column.required
        details |= self._bounds(column)
        if column.previous_of is not None:
            details["previous_of"] = _word(column.previous_of.name)
        if column.determines:
            details["determines"] = self._determined(column)
        if column.physical != name:
            details["physical_name"] = column.physical
        return _slim(details, "type")

    def _measure(self, column: Column) -> Any:
        details: dict[str, Any] = {"type": self._type(column)}
        if column.unit_of_measure is not None:
            details["unit"] = _unit(column.unit_of_measure)
        if column.unit_from is not None:
            unit = column.unit_from
            named = self._short(unit.target) if unit.target else unit.name
            details["unit"] = {"from": named}
        if column.additivity == Additivity.SEMI_ADDITIVE:
            over = [
                self._short(r.target) if r.target else r.name
                for r in column.semi_additive_keys
            ]
            details["additivity"] = "semi_additive"
            details["not_additive_over"] = over[0] if len(over) == 1 else over
            if column.semi_additive_aggregate:
                take = str(column.semi_additive_aggregate).lower()
                details["aggregate"] = take
        elif column.additivity is not None and not column.additivity_from_table:
            details["additivity"] = _ADDITIVITY[column.additivity]
        details |= self._common(column)
        if not column.required:
            details["required"] = False
        details |= self._bounds(column)
        if column.physical != _word(column.name):
            details["physical_name"] = column.physical
        return _slim(details, "type")

    def _drill(self, hierarchy: Hierarchy) -> Any:  # noqa: C901 — by kind
        details: dict[str, Any] = {}
        if hierarchy.kind == HierarchyKind.LEVELS:
            steps = []
            for level in hierarchy.levels:
                step = level.spec
                if level.via is not None:
                    step = f"{self._short(level.via)}.{step.partition('.')[2]}"
                if level.key is not None:
                    step = f"{step} by {_word(level.key.name)}"
                steps.append(step)
            details["path"] = " > ".join(steps)
        elif hierarchy.kind == HierarchyKind.PARENT_CHILD and hierarchy.parent:
            details["tree"] = hierarchy.parent.name.removesuffix("_key")
        elif hierarchy.bridge:
            flat = {"bridge": self.names.get(hierarchy.bridge.name)}
            for word, ref in (
                ("from", hierarchy.ancestor),
                ("to", hierarchy.descendant),
                ("depth", hierarchy.depth),
            ):
                if ref is not None:
                    flat[word] = ref.name.removesuffix("_key")
            details["tree"] = str(hierarchy.name)
            details["flattened_in"] = flat
        details["description"] = " ".join(hierarchy.description.split()) or None
        if hierarchy.strict:
            details["strict"] = True
        if not hierarchy.complete:
            details["complete"] = False
        return _slim(details, "path")

    def _own(
        self, annotations: Mapping[str, Any], where: str, out: dict[str, Any]
    ) -> None:
        """Carry an extension's values into the group its field file names."""
        known = {
            *self.settings.profiles,
            *self.model.registry.vocabulary.groups,
        }
        for tag, value in annotations.items():
            prefix, _, name = tag.partition(":")
            if tag in _CARRIED:
                continue
            if prefix == "varda" or prefix not in known:
                self.left.append(
                    f"left behind: {tag} on {where}, which no extension "
                    "declares"
                )
                continue
            if isinstance(value, dict) or (
                isinstance(value, list)
                and any(isinstance(v, dict) for v in value)
            ):
                self.left.append(
                    f"left behind: {tag} on {where}, which holds fields of "
                    "its own"
                )
                continue
            out.setdefault(prefix, {})[name] = value

    def _bounds(self, column: Column) -> dict[str, Any]:
        """Write the minimum and the maximum, where the column is a number."""
        out: dict[str, Any] = {}
        for word, value in (
            ("minimum", column.minimum_value),
            ("maximum", column.maximum_value),
        ):
            if value is None:
                continue
            found = analysis.number(value) if analysis.numeric(column) else None
            if found is None:
                self.left.append(
                    f"left behind: the {word} {value} of {column}; it is not "
                    "a number, so nothing ever checked it"
                )
            elif found == found.to_integral_value():
                out[word] = int(found)
            else:
                # Quoted where a float would round it.
                exact = Decimal(repr(float(found))) == found
                out[word] = float(found) if exact else str(found)
        return out

    def _codes(self, enum: Enumeration, name: str) -> dict[str, Any]:
        """Write a code list, and say what about its codes is left out."""
        self.left += [
            f"left behind: {tag}, an annotation on {enum.name}"
            for tag in enum.annotations
        ]
        for value in enum.values:
            self.left += [
                f"left behind: {tag}, an annotation on {enum.name}.{value.text}"
                for tag in value.annotations
            ]
            self.left += [
                f"left behind: the {grade} mapping of {enum.name}.{value.text} "
                f"to {term}"
                for grade, term in value.mappings.items()
            ]
        return _codes(enum, name)


def _word(name: str) -> str:
    """Name a column as a file does, which most models already do."""
    return name if WORD.fullmatch(name) else snake(name)


def _camel(name: str) -> str:
    """Name a table or a code list as a file does: ``StoreVisit``."""
    if NAME.fullmatch(name):
        return name
    words = re.split(r"[^A-Za-z0-9]+", name)
    return "".join(w[:1].upper() + w[1:] for w in words)


def _distinct(
    names: Mapping[str, str], longer: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Keep two names apart that would become one."""
    given = list(names.values())
    out: dict[str, str] = {}
    for full, name in names.items():
        mine = name
        if longer is not None and given.count(name) > 1:
            mine = longer[full]
        base, number = mine, 2
        while mine in out.values():
            mine, number = f"{base}{number}", number + 1
        out[full] = mine
    return out


def _slim(details: Mapping[str, Any], short: str) -> Any:
    """Drop what is empty, and write the short form where that is all."""
    kept = {k: v for k, v in details.items() if v is not None and v != ""}
    return kept[short] if set(kept) == {short} else kept


def _field(view: Any, slot: Any) -> dict[str, Any]:
    """Write how a profile declares one annotation, as a field."""
    enum = view.schema.enums.get(str(slot.range))
    out: dict[str, Any] = {
        "title": str(slot.title) if slot.title else None,
        "type": None if enum else _FIELD_TYPES.get(str(slot.range), "text"),
        "help": " ".join(str(slot.description or "").split()) or None,
        "required": True if slot.required else None,
        "many": True if slot.multivalued else None,
        "pattern": str(slot.pattern) if slot.pattern else None,
    }
    if enum is not None:
        out["choices"] = {
            str(code): " ".join(str(value.description or "").split()) or None
            for code, value in enum.permissible_values.items()
        }
    return {k: v for k, v in out.items() if v is not None}


def _type_known(model: Model, name: str) -> bool:
    """Say whether a type of the model stands for one there is here."""
    return any(
        t in _TYPES
        for table in model.tables
        for column in table.columns
        if column.range == name
        for t in column.type_chain
    )


def _type(column: Column) -> str:
    """Write a type in full, without the name a model gave it."""
    base = next((_TYPES[t] for t in column.type_chain if t in _TYPES), "text")
    if column.max_length is not None:
        return f"{base}({column.max_length})"
    if column.precision is not None:
        return f"{base}({column.precision},{column.scale or 0})"
    return base


def _unit(unit: Unit) -> Any:
    kept = {
        name: value
        for name in UNIT_KEYS
        if name != "exact_mappings" and (value := getattr(unit, name))
    }
    if unit.exact_mappings:
        kept["exact_mappings"] = list(unit.exact_mappings)
    return kept["symbol"] if set(kept) == {"symbol"} else kept


def _means(uri: str | None, mappings: Mappings, element: Any) -> Any:
    out: dict[str, Any] = {}
    if uri:
        out["is"] = uri
    for grade, term in mappings.items():
        out.setdefault("exact" if grade == "unqualified" else grade, []).append(
            term
        )
    if element.unbound is not None and not out:
        word = _NOTHING.get(element.unbound)
        return {"nothing": word} if word else {"wanted": element.description}
    out = {k: v[0] if len(v) == 1 else v for k, v in out.items() if v}
    if not isinstance(out.get("is", ""), str):
        return out
    if uri:
        out["is"] = uri
    if set(out) == {"is"}:
        return out["is"]
    return out or None


def _codes(enum: Enumeration, name: str) -> dict[str, Any]:
    out: dict[str, Any] = {"codes": name}
    if enum.description:
        out["description"] = enum.description
    if enum.uri:
        out["means"] = enum.uri
    out["values"] = {
        value.text: _slim(
            {
                "title": value.title,
                "description": value.description,
                "means": value.meaning,
                "unit": value.unit_of_measure and _unit(value.unit_of_measure),
            },
            "title",
        )
        or None
        for value in enum.values
    }
    return out
