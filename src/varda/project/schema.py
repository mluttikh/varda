"""A JSON Schema of the files, so any editor completes and explains them.

Made from the same field definitions as the checks and the form, a project's
own included, and from the project itself: a link completes to the dimensions
there are, and ``means`` to the terms of the vocabulary. It is for completion
and help. The checks say what is wrong, in better words than a schema can.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from . import fields, words

if TYPE_CHECKING:
    from varda.bind import Digest

    from .fields import Field
    from .reader import Project

FOLDER = ".varda"
DRAFT = "http://json-schema.org/draft-07/schema#"
#: Which files each schema is for.
FILES: dict[str, str | list[str]] = {
    "table": ["tables/**/*.yaml", "!tables/**/_folder.yaml"],
    "folder": "tables/**/_folder.yaml",
    "codes": "codes/**/*.yaml",
    "fields": "fields/*.yaml",
    "project": "varda.yaml",
}


def build(project: Project) -> dict[str, dict[str, Any]]:
    """Build the schema of each kind of file."""
    return _Builder(project).all()


def files(project: Project) -> dict[str, str]:
    """Write the schemas, and the settings that make VS Code use them."""
    out = {
        f"{FOLDER}/{name}.schema.json": _json(schema)
        for name, schema in build(project).items()
    }
    out[".vscode/settings.json"] = _json(
        {
            "yaml.schemas": {
                f"./{FOLDER}/{name}.schema.json": pattern
                for name, pattern in FILES.items()
            },
            "yaml.format.enable": False,
        }
    )
    return out


def _json(data: Any) -> str:
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


def _choices(found: Mapping[str, str]) -> list[dict[str, Any]]:
    """Offer each choice with what it means beside it."""
    return [{"const": k, "description": v} for k, v in found.items()]


def _choices_of(declared: Field) -> list[dict[str, Any]]:
    """Offer a field's own choices, each with its term and what that means."""
    out = []
    for value, said in declared.choices.items():
        label = declared.labels.get(value, value)
        text = ": ".join(t for t in (label, said) if t and t != value)
        out.append(
            {
                "const": int(value) if value.isdecimal() else value,
                "description": text or value,
            }
        )
    return out


def _object(
    properties: Mapping[str, Any], required: Iterable[str] = ()
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "type": "object",
        "properties": dict(properties),
        "additionalProperties": False,
    }
    needed = list(required)
    return {**out, "required": needed} if needed else out


class _Builder:
    def __init__(self, project: Project) -> None:
        self.project = project
        self.definitions = {
            "term": self._terms(),
            "type": self._types(),
            "dimension": {
                "anyOf": [
                    {"const": s.data["dimension"], "description": _said(s.data)}
                    for s in project.tables.values()
                    if isinstance(s.data.get("dimension"), str)
                ]
                + [
                    {
                        "const": name,
                        "description": f"{_said(lent.doc.data)} Shared by "
                        f"{lent.origin}.".strip(),
                    }
                    for name, lent in project.shared.tables.items()
                    if lent.kind == "dimension"
                ]
                or [{"type": "string"}]
            },
        }

    def all(self) -> dict[str, dict[str, Any]]:
        core = fields.core()
        codes = self._fields(core["codes"], "")
        codes["properties"] = {
            "codes": {"type": "string", "description": "The code list's name."},
            **codes["properties"],
        }
        return {
            "table": self._document(self._table(), "A table"),
            "codes": self._document(codes, "A code list"),
            "fields": self._document(_field_file(), "Your own fields"),
            "folder": self._document(self._folder(), "A folder of tables"),
            "project": self._document(self._settings(), "A project"),
        }

    def _document(self, schema: dict[str, Any], title: str) -> dict[str, Any]:
        return {
            "$schema": DRAFT,
            "title": title,
            **schema,
            "definitions": self.definitions,
        }

    def _terms(self) -> dict[str, Any]:
        """Offer every term the vocabulary has and still wants used."""
        found = [
            {
                "const": t["curie"],
                "title": t["name"],
                "description": f"{t['name']}: {t['definition']}".strip(": "),
            }
            for t in terms(self.project)
        ]
        # A term may be new since the schema was made, so any text is fine.
        return {"anyOf": [*found, {"type": "string"}]}

    def _types(self) -> dict[str, Any]:
        project = self.project
        named = [
            {"const": name, "description": type_help(details)}
            for name, details in project.types.items()
        ]
        lists = [
            {"const": s.data["codes"], "description": _said(s.data)}
            for s in (
                *project.codes.values(),
                *(lent.doc for lent in project.shared.codes.values()),
            )
            if isinstance(s.data.get("codes"), str)
        ]
        base = [
            {"const": name, "description": label}
            for name, (_, label) in fields.DATATYPES.items()
        ]
        sized = {
            "type": "string",
            "pattern": (
                r"^((text|uri|[A-Z]\w*)\(\d+\)|decimal\(\d+(, *\d+)?\))$"
            ),
        }
        return {"anyOf": [*named, *lists, *base, sized]}

    def _table(self) -> dict[str, Any]:
        core = fields.core()["table"]
        out = self._fields(core, "table")
        out["properties"] = {
            **{
                kind: {"type": "string", "description": found.explained()}
                for kind, found in fields.kinds().items()
            },
            **out["properties"],
        }
        del out["required"]
        rules = []
        for kind in fields.KINDS:
            needed = [n for n in core if self._needed(core[n], kind)]
            others = [n for n, f in core.items() if not f.applies(kind)]
            others += [k for k in fields.KINDS if k != kind]
            rules.append(
                {
                    "if": {"required": [kind]},
                    "then": {
                        "required": needed,
                        "properties": dict.fromkeys(others, False),
                    },
                }
            )
        return {**out, "allOf": rules}

    def _needed(self, declared: Field, kind: str) -> bool:
        """Say whether every table of a kind must have a field.

        Wherever it is, because a schema does not know the folder. An own
        field is left to the checks, as a folder may give its value.
        """
        return (
            declared.applies(kind)
            and declared.name != "natural_key"  # or alternate_keys
            and all(
                folder.needs.level(declared, "table", kind) == "required"
                for folder in self.project.folders.values()
            )
        )

    def _shared(self) -> dict[str, Any]:
        """Describe what a folder, or the project, says for its tables."""
        levels = {"anyOf": _choices(fields.LEVELS)}
        asked: dict[str, Any] = {}
        for part, known in fields.parts(self.project.groups).items():
            here: dict[str, Any] = {}
            for name, found in known.items():
                if isinstance(found, Mapping):
                    here[name] = _object(
                        {
                            n: {"description": f.help or f.title, **levels}
                            for n, f in found.items()
                        }
                    )
                elif not found.locked:
                    said = found.help or found.title
                    here[name] = {"description": said, **levels}
            asked[part] = _object(here)
        own = {
            g.name: _object({n: self._field(f) for n, f in g.table.items()})
            for g in self.project.groups
            if g.table
        }
        return {
            "defaults": {
                "description": "The values each table gets, unless it has "
                "its own.",
                **_object(own),
            },
            "requirements": {
                "description": "How much each field is asked for: required, "
                "recommended or optional.",
                **_object(asked),
            },
        }

    def _folder(self) -> dict[str, Any]:
        return _object(
            {
                "title": {"type": "string", "description": "What people see."},
                "description": {
                    "type": "string",
                    "description": "What the tables in it have in common.",
                },
                **self._shared(),
            }
        )

    def _settings(self) -> dict[str, Any]:
        text = {"type": "string"}
        credit = _object({"title": text, "url": text}, ["title"])
        return _object(
            {
                "name": {**text, "description": "The model's name."},
                "title": {**text, "description": "What people see."},
                "description": text,
                "iri": {**text, "description": "What identifies the model."},
                "version": {"type": ["string", "number"]},
                "license": {
                    **credit,
                    "description": "The license others may use the data "
                    "under. The site and bindings.json say it.",
                },
                "sources": {
                    "type": "array",
                    "items": credit,
                    "description": "Where the data comes from, such as an "
                    "open data set that asks for credit.",
                },
                "site": {
                    **text,
                    "description": "The address its documentation site is "
                    "published at. bindings.json then has a link to each "
                    "table's page.",
                },
                "types": {
                    "type": "object",
                    "description": "Types to use in every table, such as "
                    "money: decimal(18,2).",
                },
                **self._shared(),
                "shared": {
                    "type": "array",
                    "items": text,
                    "description": "The folders of other projects whose "
                    "dimensions this one uses, such as ../conformed, or "
                    "package:acme_core/model in an installed package.",
                },
                "web_editor": {
                    "anyOf": [
                        {"type": "boolean"},
                        _object(
                            {
                                "sign_in": {
                                    **text,
                                    "description": "The address of the "
                                    "service that signs people in with "
                                    "GitHub, so that nobody needs a token.",
                                }
                            },
                            ["sign_in"],
                        ),
                    ],
                    "description": "Whether varda site puts the editor on "
                    "the website too, for anybody to propose a change.",
                },
                "codeowners": {
                    **text,
                    "description": "The field that says who reviews a table, "
                    "such as ownership.owner, for varda codeowners.",
                },
                "vocabulary": _object(
                    {
                        "pinned": {
                            "type": "object",
                            "description": "Each vocabulary's digest file.",
                        },
                        "releases": {
                            "type": "object",
                            "description": "Where the releases of each are, "
                            "for varda bind pull: github:OWNER/REPO, "
                            "github:HOST/OWNER/REPO for a server of your own, "
                            "or an address with {version} in it.",
                        },
                        "standard": {
                            "type": "array",
                            "description": "Well-known vocabularies to use "
                            "without a digest, such as rdfs.",
                        },
                        "language": text,
                    }
                ),
                "naming": {
                    **_object(
                        {
                            **dict.fromkeys(fields.KINDS, text),
                            "surrogate_key": {
                                **text,
                                "description": "What a surrogate key is "
                                "called, such as id. {table} is the physical "
                                "name of its dimension.",
                            },
                            "reference": {
                                **text,
                                "description": "What a foreign key is "
                                "called, such as dim_{role}_id. {role} is "
                                "the role of the dimension, and {table} its "
                                "physical name.",
                            },
                        }
                    ),
                    "description": "What a physical name starts with, such "
                    "as fact: fct_, and what the keys are called.",
                },
                **{
                    name: {"type": "object"}
                    for name in ("prefixes", "options", "output", "rules")
                },
                "generators": {
                    "type": "object",
                    "description": "What a generator needs to know that no "
                    "table says, by the generator's name.",
                    "additionalProperties": {"type": "object"},
                    "properties": {
                        "r2rml": _object(
                            {
                                "rows": {
                                    **text,
                                    "description": "Where the address of "
                                    "each row starts, such as "
                                    "https://data.example.org/id/. varda "
                                    "generate then writes how to read the "
                                    "tables as RDF.",
                                }
                            }
                        )
                    },
                },
                "extensions": {"type": ["object", "array"]},
            }
        )

    def _fields(
        self, declared: Mapping[str, Field], part: str
    ) -> dict[str, Any]:
        """Describe a set of fields, and the project's own beside them."""
        properties = {n: self._field(f) for n, f in declared.items()}
        for group in self.project.groups if part else ():
            own = getattr(group, "table" if part == "table" else "column")
            if own:
                described = _object({n: self._field(f) for n, f in own.items()})
                described["description"] = group.help or group.title
                properties[group.name] = described
        needed = [n for n, f in declared.items() if f.locked]
        out = _object(properties, needed)
        out.setdefault("required", [])
        return out

    def _field(self, declared: Field) -> dict[str, Any]:
        return {
            "description": declared.explained(),
            **self._shape(declared),
        }

    def _shape(self, declared: Field) -> dict[str, Any]:
        if declared.many:
            one = self._shape(dataclasses.replace(declared, many=False))
            return {"anyOf": [one, {"type": "array", "items": one}]}
        text: dict[str, Any] = {"type": ["string", "number"]}
        if declared.empty:
            # What a source writes may be a word such as true.
            text = {"type": ["string", "number", "boolean"]}
        names = {"type": ["string", "array"]}
        if declared.type in {"links", "entries"}:
            of = fields.SECTIONS[declared.name]
            described = self._fields(fields.core()[of], of)
            short = "dimension" if of == "link" else "type"
            described.pop("required")
            return {
                "type": "object",
                "additionalProperties": {
                    "anyOf": [
                        {"$ref": f"#/definitions/{short}"},
                        described,
                    ]
                },
            }
        shapes: dict[str, dict[str, Any]] = {
            "choice": {"anyOf": _choices_of(declared)},
            "roles": names,
            "meaning": {"anyOf": [{"$ref": "#/definitions/term"}, _meaning()]},
            "datatype": {"$ref": "#/definitions/type"},
            "dimension": {"$ref": "#/definitions/dimension"},
            "columns": names,
            "list": names,
            "versions": {
                "type": "array",
                "items": {"enum": list(fields.VERSION_COLUMNS)},
            },
            "boolean": {"type": "boolean"},
            "boolean or name": {"type": ["boolean", "string"]},
            "decimal": {
                "anyOf": [
                    {"type": "number"},
                    # In quotes, for a number a float would round.
                    {"type": "string", "pattern": r"^-?\d+(\.\d+)?$"},
                ]
            },
            "integer": {"type": "integer"},
            "unit": {
                "type": ["string", "object"],
                "properties": {
                    "from": {
                        "type": "string",
                        "description": "The dimension or column that holds "
                        "the unit of each row, such as currency.",
                    },
                    "symbol": {
                        "type": "string",
                        "description": "What people read, such as kg.",
                    },
                    "ucum_code": {
                        "type": "string",
                        "description": "The unit's code in UCUM, for "
                        "programs, such as kg, urad or {each}.",
                    },
                    "exact_mappings": {
                        "type": ["string", "array"],
                        "description": "The same unit elsewhere, such as "
                        "unit:KiloGM in QUDT.",
                    },
                    "has_quantity_kind": {
                        "type": "string",
                        "description": "What it measures, such as "
                        "quantitykind:Mass in QUDT.",
                    },
                },
            },
            "rows": {"type": "array", "items": {"type": "object"}},
            "drills": {"type": "object"},
            "keys": {"type": "object"},
            "reasons": {
                "type": "object",
                "additionalProperties": {"type": "string", "minLength": 1},
            },
        }
        if declared.type == "values":
            value = self._fields(fields.core()["value"], "")
            value.pop("required")
            return {
                "type": "object",
                "additionalProperties": {
                    "anyOf": [{"type": ["string", "null"]}, value]
                },
            }
        kind = "choice" if declared.choices else declared.type
        out = shapes.get(kind, text)
        if declared.pattern:
            out = {**out, "pattern": f"^(?:{declared.pattern})$"}
        return out


def _meaning() -> dict[str, Any]:
    term = {"$ref": "#/definitions/term"}
    grades = {
        "is": "It is exactly this.",
        "exact": "The same thing, in another vocabulary.",
        "close": "Almost the same thing.",
        "related": "It has to do with this.",
        "narrow": "This is one kind of it.",
        "broad": "It is one kind of this.",
    }
    return _object(
        {
            **{
                g: {
                    "description": said,
                    "anyOf": [term, {"type": "array", "items": term}],
                }
                for g, said in grades.items()
            },
            "from": {
                "description": "The dimensions or columns that say what it "
                "is in each row, such as the name of a parameter.",
                "anyOf": [
                    {"type": "string"},
                    {"type": "array", "items": {"type": "string"}},
                ],
            },
            "wanted": {
                "type": "string",
                "description": "The vocabulary has no term for it yet: say "
                "what it means, and it goes on the list.",
            },
            "nothing": {
                "description": "It needs no term, and this is why.",
                "anyOf": _choices(fields.REASONS),
            },
        }
    )


def _field_file() -> dict[str, Any]:
    text = {"type": "string"}
    field = _object(
        {
            "title": {**text, "description": "What people see."},
            "type": {
                "enum": list(fields.SIMPLE_TYPES),
                "description": "What it holds; text when you leave it out.",
            },
            "help": {
                **text,
                "description": "Shown while somebody fills it in.",
            },
            "example": text,
            "many": {
                "type": "boolean",
                "description": "Whether it may hold several values.",
            },
            "required": {
                "type": "boolean",
                "description": "Whether every table must have it, unless "
                "requirements: in varda.yaml or a folder says otherwise.",
            },
            "choices": {
                "type": "object",
                "description": "Each choice, with what it means.",
            },
            "pattern": {
                **text,
                "description": "A regular expression the value must match.",
            },
            "show": {
                "enum": list(fields.SHOWN),
                "description": "Also show it as a badge beside the title, or "
                "as a column in the list of columns.",
            },
        }
    )
    part = {"type": "object", "additionalProperties": field}
    return _object(
        {
            "title": {**text, "description": "What people see."},
            "help": {**text, "description": "What these fields are for."},
            "table": {**part, "description": "Fields every table has."},
            "column": {**part, "description": "Fields every column has."},
        }
    )


def _said(data: Mapping[str, Any]) -> str:
    return str(data.get("description") or "")


def type_help(details: Mapping[str, Any]) -> str:
    """Say what a named type is: "Decimal (12,1), in kg"."""
    unit = details.get("unit")
    if isinstance(unit, Mapping):
        unit = unit.get("symbol") or unit.get("ucum_code")
    held = words.held(str(details.get("type")))
    return f"{held}, in {unit}" if unit else held


def page_of(digest: Digest, entity: Mapping[str, Any]) -> str:
    """Find a term's page on the vocabulary's own site, if it has one."""
    page = entity.get("page")
    return f"{digest.site}{page}" if digest.site and page else ""


KIND_WORDS = {
    "class": "kind of thing",
    "term": "term",
    "individual": "thing",
    "group": "group of terms",
    "object": "relation",
}


def terms(project: Project) -> list[dict[str, Any]]:
    """List the vocabulary's terms for a picker, with names in its language.

    One list for the schema, the form and the site, so all three offer and
    call a term the same.
    """
    pinned = project.registry.pinned
    if pinned is None:
        return []
    out = [term for digest in pinned.digests for term in terms_of(digest)]
    return sorted(out, key=_by_name)


def _by_name(term: Mapping[str, Any]) -> tuple[str, str]:
    return str(term["name"]).lower(), str(term["curie"])


def terms_of(digest: Digest) -> list[dict[str, Any]]:
    """List one vocabulary's terms, those in use only, by name."""
    out = []
    for iri, entity in digest.entities.items():
        if entity.get("status") in {"deprecated", "withdrawn"}:
            continue
        short = digest.curie(iri)
        kind = str(entity.get("kind"))
        other = entity.get("otherNames") or {}
        out.append(
            {
                "curie": short,
                "iri": iri,
                "name": digest.text(entity.get("name")) or short,
                "definition": digest.text(entity.get("definition")),
                "kind": kind,
                "says": KIND_WORDS.get(kind, "property"),
                "status": entity.get("status") or "",
                "page": page_of(digest, entity),
                "also": [n for names in other.values() for n in names],
                #: The classes that model a term: for what a row is, the
                #: class says it better than the word.
                "classes": [digest.curie(c) for c in entity.get("classes", [])],
            }
        )
    return sorted(out, key=_by_name)
