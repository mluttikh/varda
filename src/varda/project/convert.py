"""Turning a LinkML model into table files.

Reads the model the engine built rather than the schema, so whatever the
engine understood is what is written, and derives nothing twice: a column
varda would add by itself is left out, unless somebody described it.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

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

from . import source
from .fields import COLUMNS, DATATYPES
from .reader import (
    ADDITIVITY,
    FACT_TYPES,
    NAMING,
    REASONS,
    ROLES,
    SCD_TYPES,
    VERSIONS,
    link_column,
    snake,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from varda.snapshot import Model

_PREFIX = re.compile(r"^(Dim|Fct|Fact|Bridge|Dimension)(?=[A-Z])")
_TYPES = {linkml: name for name, (linkml, _) in DATATYPES.items()}
_KINDS = {role: kind for kind, role in ROLES.items()}
_VERSION_NAMES = {role: name for name, (role, *_) in VERSIONS.items()}
_ADDITIVITY = {found: word for word, found in ADDITIVITY.items()}
_NOTHING = {reason: word for word, reason in REASONS.items()}


def convert(model: Model) -> tuple[dict[str, str], list[str]]:
    """Write a model as table files: the files, and what was left behind."""
    return _Converter(model).run()


class _Converter:
    def __init__(self, model: Model) -> None:
        self.model = model
        self.left: list[str] = []
        short = {t.name: _PREFIX.sub("", t.name) for t in model.tables}
        twice = [n for n in short.values() if list(short.values()).count(n) > 1]
        self.names = {
            full: full if name in twice else name
            for full, name in short.items()
        }

    def run(self) -> tuple[dict[str, str], list[str]]:
        files = {"varda.yaml": source.write(self._settings())}
        for table in self.model.tables:
            name = snake(self.names[table.name])
            files[f"tables/{name}.yaml"] = source.write(self._table(table))
        for enum in self.model.enums:
            files[f"codes/{snake(enum.name)}.yaml"] = source.write(_codes(enum))
        imported = sorted({t.origin for t in self.model.tables if t.origin})
        self.left += [
            f"the import of {origin}: its tables are now copies in this "
            "project; to share them, convert that file by itself, name its "
            "folder under shared: in varda.yaml, and delete the copies"
            for origin in imported
        ]
        return files, self.left

    def _settings(self) -> dict[str, Any]:
        model = self.model
        out: dict[str, Any] = {"name": model.name}
        if model.title:
            out["title"] = model.title
        out["iri"] = model.schema_id
        if model.version:
            out["version"] = model.version
        used = {p for p in model.prefixes if self._uses(p)}
        if used:
            out["prefixes"] = {p: model.prefixes[p] for p in sorted(used)}
        bound = model.registry.bind
        if bound is not None:
            vocabulary = {
                "pinned": dict(bound.written),
                "standard": list(bound.standard),
                "language": bound.language,
            }
            asked = {
                "off": (),
                "tables": ("table",),
                "columns": ("table", *COLUMNS.values(), "measures"),
            }[bound.require]
            if asked:
                out["requirements"] = {
                    part: {"means": "recommended"} for part in asked
                }
            out["vocabulary"] = {k: v for k, v in vocabulary.items() if v}
        return out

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
        described = self._keys(table, name, out)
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
            or c in described
        }
        measures = {c.name: self._measure(c) for c in table.measures}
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

    def _keys(  # noqa: C901 — one branch per kind of key
        self, table: Table, name: str, out: dict[str, Any]
    ) -> list[Column]:
        """Write how a row is recognized; return derived columns to keep."""
        kept: list[Column] = []
        natural = [c.name for c in table.natural_keys]
        if table.unique_keys and len(natural) > 1:
            out["alternate_keys"] = {
                key.name: _slim(
                    {
                        "columns": [
                            c.name
                            for c in key.columns
                            if c.role == ColumnRole.NATURAL_KEY
                        ],
                        "description": key.description,
                    },
                    "columns",
                )
                for key in table.unique_keys
            }
        elif natural:
            out["natural_key"] = natural[0] if len(natural) == 1 else natural
        for column in table.surrogate_keys:
            if column.name != f"{snake(name)}_key":
                out["surrogate_key"] = column.name
            if column.description or column.range != "integer":
                kept.append(column)
        for column in table.durable_keys:
            standard = column.name == f"{snake(name)}_durable_key"
            out["durable_key"] = True if standard else column.name
            if column.description:
                kept.append(column)
        versions = []
        for column in table.versioning:
            word = _VERSION_NAMES[column.role] if column.role else ""
            versions.append(word)
            if column.name != word:
                self.left.append(
                    f"{column}: becomes {word}, the name varda gives it"
                )
            elif column.description not in {"", VERSIONS[word][3]}:
                kept.append(column)
        if versions and versions != ["valid_from", "valid_to", "is_current"]:
            out["version_columns"] = versions
        return kept

    def _short(self, column: Column) -> str:
        """Name a column as this format does: a link without its ``_key``."""
        if column.role == ColumnRole.FOREIGN_KEY:
            return column.name.removesuffix("_key")
        return column.name

    def _common(self, column: Column) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if column.title:
            out["title"] = column.title
        out["description"] = column.description or None
        bound = _means(column.uri, column.mappings, column)
        if isinstance(bound, dict) and bound.get("wanted"):
            bound = {"wanted": column.description or column.name}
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
        if not column.required:
            details["required"] = False  # type: ignore[assignment]
        plain = link_column(self._short(column))
        if column.physical != plain:
            details["physical_name"] = column.physical
        return _slim(details, "to")

    def _column(self, column: Column) -> Any:
        details = {"type": _type(column), **self._common(column)}
        if column.unit_of_measure is not None:
            details["unit"] = _unit(column.unit_of_measure)
        by_itself = column.role != ColumnRole.ATTRIBUTE and (
            column.role != ColumnRole.NATURAL_KEY
            or len(column.table.natural_keys) == 1
        )
        if column.role == ColumnRole.DEGENERATE_DIMENSION:
            by_itself = column in column.table.grain_columns
        derived = column.role in {
            ColumnRole.SURROGATE_KEY,
            ColumnRole.DURABLE_KEY,
            *(role for role, *_ in VERSIONS.values()),
        }
        if derived:
            if details["type"] in {"integer", "timestamp", "boolean"}:
                del details["type"]
        elif column.required != by_itself:
            details["required"] = column.required
        details |= _bounds(column)
        if column.previous_of is not None:
            details["previous_of"] = column.previous_of.name
        if column.physical != column.name:
            details["physical_name"] = column.physical
        return _slim(details, "type")

    def _measure(self, column: Column) -> Any:
        details: dict[str, Any] = {"type": _type(column)}
        if column.unit_of_measure is not None:
            details["unit"] = _unit(column.unit_of_measure)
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
        details |= _bounds(column)
        if column.physical != column.name:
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
                    step = f"{step} by {level.key.name}"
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
        known = self.model.registry.vocabulary.prefixes
        for tag, value in annotations.items():
            prefix, _, name = tag.partition(":")
            if prefix == "varda":
                continue
            if prefix not in known:
                self.left.append(f"{where}: {tag}, which no extension declares")
                continue
            out.setdefault(prefix, {})[name] = value


def _slim(details: Mapping[str, Any], short: str) -> Any:
    """Drop what is empty, and write the short form where that is all."""
    kept = {k: v for k, v in details.items() if v is not None and v != ""}
    return kept[short] if set(kept) == {short} else kept


def _type(column: Column) -> str:
    base = _TYPES.get(column.range, column.range)
    if column.max_length is not None and column.enum is None:
        return f"{base}({column.max_length})"
    if column.precision is not None:
        return f"{base}({column.precision},{column.scale or 0})"
    return base


def _bounds(column: Column) -> dict[str, Any]:
    found = {
        "minimum": column.minimum_value,
        "maximum": column.maximum_value,
    }
    return {k: v for k, v in found.items() if v is not None}


def _unit(unit: Unit) -> Any:
    kept = {
        name: value
        for name in ("symbol", "ucum_code", "abbreviation", "descriptive_name")
        if (value := getattr(unit, name))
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


def _codes(enum: Enumeration) -> dict[str, Any]:
    out: dict[str, Any] = {"codes": enum.name}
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
            },
            "title",
        )
        or None
        for value in enum.values
    }
    return out
