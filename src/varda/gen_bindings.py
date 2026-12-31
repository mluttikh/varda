"""The binding manifest: what each table and column means, as data.

``bindings.json``, in the ``binding-manifest/1`` format whose JSON Schema
termloom publishes. It is what the ontology's side reads to say where data
uses a term — termloom never reads a model — so it holds everything a reader
of the database needs and nothing they could not see in it: each table and
column under its physical name, what it is (``is``: the class or
property it means) and what it is about (``about``: the terms it means more
loosely, each with how closely), the
code lists with the term each code means, and the dimensional facts only a
star knows — role, grain, joins, units and what may be summed. No data
values; codes only.

A project that says where its documentation site is, ``site:``, gives each
table and column the address of its page there, so what reads the manifest can
link to it.

Written for every model, bound or not. A manifest without a single IRI
still says what each table is a row of and how they join, and the binding
rules, not this file, are where a missing binding is reported.

The file is JSON-LD as well: its ``@context`` says what each field is in RDF,
for whoever wants to load it beside the vocabulary.

IRIs are written in full, as in the digest, so a reader needs no prefix
map. Deterministic like every generator: the producer is named without its
version, because a manifest that changed with every upgrade of Varda would
make ``varda verify`` fail on a model nobody touched.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from . import analysis, bind, relation
from .gen_sql import GenerationError
from .project import site as pages
from .project import words
from .snapshot import UnboundReason

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .ext import Context
    from .snapshot import (
        Column,
        Enumeration,
        Mappings,
        Model,
        PermissibleValue,
        Ref,
        Table,
    )

FORMAT = "binding-manifest/1"
#: What each field is in RDF, as a JSON-LD context that termloom publishes
#: beside the schema. With this line the same file is JSON-LD. Varda never
#: reads it, so nothing here needs a connection.
CONTEXT = (
    "https://mluttikh.github.io/termloom/schemas/"
    "binding-manifest-1.context.json"
)
ARTIFACT = "bindings.json"

#: What ``[generator.bindings]`` may say about the source, each overriding
#: what varda.yaml says: its ``name``, ``title`` and ``version``. And which
#: of the project's own fields has a table's owner, as in ``ownership.owner``.
SETTINGS: dict[str, type] = {
    "source": str,
    "title": str,
    "version": str,
    "repository": str,
    "owner": str,
}

#: The field with a table's owner, until a project names another.
OWNER = "ownership.owner"

#: How a mapping's grade is written: SKOS's words, and ``unspecified`` for
#: an ungraded one.
MATCH = {
    "exact": "exact",
    "close": "close",
    "related": "related",
    "narrow": "narrow",
    "broad": "broad",
    "unqualified": "unspecified",
}


def run(ctx: Context) -> dict[str, str]:
    """Run this generator and return its artifact."""
    return {
        ARTIFACT: generate(
            ctx.model,
            schema=ctx.options.schema,
            engine=ctx.options.dialect,
            settings=dict(ctx.settings),
            imported=ctx.options.imported,
        )
    }


def generate(
    model: Model,
    *,
    schema: str = "mart",
    engine: str = "postgres",
    settings: dict[str, Any] | None = None,
    imported: str | None = None,
) -> str:
    """Write the manifest for one model, as JSON text.

    Of the tables the run creates: one ``imported`` names as elsewhere is
    in the manifest of the run that creates it, and named where it is by a
    column joining it.
    """
    place = analysis.Placement(schema, imported)
    created = place.tables(model.tables)
    given = settings or {}
    owners = _owners(model, given.get("owner"))
    manifest = _compact(
        {
            "@context": CONTEXT,
            "format": FORMAT,
            "source": {
                "name": given.get("source") or model.name,
                "title": given.get("title") or model.title,
                "version": given.get("version") or model.version,
                **_credits(model),
                "engine": engine,
                "schema": schema or None,
                "repository": given.get("repository"),
                "site": _site(model),
                "links": _links(model),
                "producer": "varda",
            },
            "ontologies": _ontologies(model),
            "tables": [_table(model, place, t, owners) for t in created],
            "code_lists": [_code_list(model, e) for e, _ in _lists(model)],
            "wanted": _wanted(place, created),
        }
    )
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def _compact(value: Any) -> Any:
    """Leave out what is absent: ``None``, an empty list, an empty table.

    ``False`` and ``0`` stay; they are answers.
    """
    if isinstance(value, dict):
        out = {k: _compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v not in (None, [], {})}
    if isinstance(value, list):
        return [_compact(v) for v in value]
    return value


def _ontologies(model: Model) -> list[dict[str, Any]]:
    """Name the digests the model was checked against."""
    pinned = model.registry.pinned
    if pinned is None:
        return []
    return [
        {
            "name": d.name,
            "title": d.title,
            "version": d.version,
            "site": d.site,
        }
        for d in pinned.digests
    ]


def _iri(model: Model, written: str | None) -> str | None:
    """Write an IRI in full; one the model cannot expand, as written."""
    if written is None:
        return None
    return model.expand(written) or written


def _about(model: Model, mappings: Mappings) -> list[dict[str, str]]:
    return [
        {"iri": _iri(model, iri) or iri, "match": MATCH[kind]}
        for kind, iri in mappings.items()
    ]


def _reason(reason: UnboundReason | None) -> str | None:
    return None if reason is None else reason.value.lower()


def _physical(table: Table, name: str) -> str:
    """Name one of a table's columns as the database does.

    By name, among the table's own columns, rather than through the
    reference: a name that resolves to nothing is a rule's finding, and
    the manifest writes it as the model did.
    """
    found = table.column(name)
    return found.physical if found is not None else name


def _site(model: Model) -> str | None:
    """Say where the project's documentation site is, if it has one."""
    return (model.project.site or None) if model.project else None


def _credits(model: Model) -> dict[str, Any]:
    """Give the license of the data, and the sources it comes from."""
    project = model.project
    if project is None:
        return {}
    said = project.license
    return {
        "license": said.data() if said else None,
        "sources": [source.data() for source in project.sources],
    }


def _links(model: Model) -> dict[str, str] | None:
    """Say how the editor on that site opens a table or column, if it is there.

    By link relation (RFC 6861), as a template (RFC 6570) that is relative
    to the site, as a page is.
    """
    project = model.project
    if project is None or not project.site or not project.web_editor:
        return None
    return {"edit-form": "edit/#/at/{place}"}


def _owners(model: Model, said: str | None) -> dict[str, str]:
    """Say who answers for each table, by its name, as its page does.

    A project's fields are its own, so one without ``ownership.owner`` has
    no owners to write. One that names another field has to have it.
    """
    at = said or OWNER
    group, _, name = at.partition(".")
    groups = model.project.groups if model.project else ()
    field = next((g.table.get(name) for g in groups if g.name == group), None)
    if field is None:
        if said is None:
            return {}
        msg = (
            f"generators: bindings: owner: no table has a field {said}; "
            f"name one of your own, as in {OWNER}"
        )
        raise GenerationError(msg)
    mark = "@" if field.type == "github" else ""
    return {
        table.name: ", ".join(
            f"{mark}{one}"
            for one in field.values(table.annotations.get(f"{group}:{name}"))
        )
        for table in model.tables
    }


def _table(
    model: Model,
    place: analysis.Placement,
    table: Table,
    owners: Mapping[str, str],
) -> dict[str, Any]:
    """Describe one table and its columns."""
    linked = relation.meant(model, table)
    return {
        "name": place.dotted(table),
        "model": table.name,
        "role": table.role.value.lower() if table.role else None,
        "title": words.title(table),
        "description": table.description or None,
        "page": pages.page_of(table) if _site(model) else None,
        "owner": owners.get(table.name) or None,
        "grain": [_physical(table, r.name) for r in table.grain],
        "grain_statement": table.grain_statement,
        # `is` is the class of each row. A row that is a link has none, so
        # its relation is what the table is about, exactly.
        "is": None if linked else _iri(model, table.uri),
        "about": [
            *([{"iri": linked, "match": "exact"}] if linked else []),
            *_about(model, table.mappings),
        ],
        "unbound": _reason(table.unbound),
        "columns": [_column(model, place, c) for c in table.columns],
    }


def _column(
    model: Model, place: analysis.Placement, column: Column
) -> dict[str, Any]:
    """Describe one column: what it holds, means and joins."""
    joined = analysis.reference(column)
    return {
        "name": column.physical,
        "model": column.name if column.name != column.physical else None,
        "type": column.type_chain[-1],
        "required": column.required,
        "role": column.role.value.lower() if column.role else None,
        "title": column.title,
        "description": column.description or None,
        "page": pages.place_of(column) if _site(model) else None,
        "joins": place.dotted(joined.table) if joined else None,
        "on": joined.key.physical if joined else None,
        "is": _iri(model, column.uri),
        "of": _of(model, column),
        "about": _about(model, column.mappings),
        "codes": column.enum.name if column.enum else None,
        "unit": column.unit,
        **_unit(model, column),
        "unit_from": (
            _physical(column.table, column.unit_from.name)
            if column.unit_from
            else None
        ),
        "means_from": [
            _physical(column.table, r.name) for r in column.means_from
        ],
        "additivity": (
            column.additivity.value.lower() if column.additivity else None
        ),
        "not_summed_over": [
            _physical(column.table, r.name)
            for r in (*column.semi_additive_keys, *_alike(column))
        ],
        "aggregate": (
            column.semi_additive_aggregate.value.lower()
            if column.semi_additive_aggregate
            else None
        ),
        "unbound": _reason(column.unbound),
    }


def _alike(column: Column) -> tuple[Ref[Column], ...]:
    """List what a measure is not summed over because of what it holds."""
    return analysis.alike(column) if column.is_measure else ()


def _unit(
    model: Model, column: Column | PermissibleValue
) -> dict[str, str | None]:
    """Give a unit's code and terms: a label is for people, not to join on."""
    unit = column.unit_of_measure
    if unit is None:
        return {}
    return {
        "unit_code": unit.ucum_code,
        "unit_is": _iri(model, next(iter(unit.exact_mappings), None)),
        "quantity_kind": _iri(model, unit.has_quantity_kind),
    }


def _of(model: Model, column: Column) -> dict[str, str] | None:
    """Say what a column is about, when that isn't the row.

    The train service whose operator is in each of its stops: what the
    number in another column stands for.
    """
    thing = relation.owner(model, column)
    if thing is None:
        return None
    return {"column": thing.column.physical, "is": thing.kind}


def _lists(model: Model) -> list[tuple[Enumeration, Column]]:
    """Each code list a column holds, sorted by name."""
    return sorted(bind.code_lists(model), key=lambda pair: pair[0].name)


def _code_list(model: Model, enum: Enumeration) -> dict[str, Any]:
    """Describe one code list: its term, its code system, each code."""
    return {
        "name": enum.name,
        "kinds_of": _iri(model, enum.uri),
        "system": _system(model, enum),
        "codes": [
            {
                "code": v.text,
                "means": _iri(model, v.meaning),
                "title": v.title,
                "description": v.description or None,
                "unit": v.unit,
                **_unit(model, v),
            }
            for v in enum.values
        ],
    }


def _system(model: Model, enum: Enumeration) -> str | None:
    """Name the code system every code of a list is a notation in.

    Read from the pinned digests: the system in which each code is the
    notation of the term it means. ``None`` when nothing is pinned, or the
    codes are not all one system's.
    """
    pinned = model.registry.pinned
    if pinned is None or not enum.values:
        return None
    common: set[str] | None = None
    for value in enum.values:
        meaning = _iri(model, value.meaning)
        found = pinned.find(meaning) if meaning else None
        if found is None:
            return None
        systems = {
            str(n.get("system"))
            for n in found[1].get("notations", [])
            if n.get("code") == value.text and n.get("system")
        }
        common = systems if common is None else common & systems
    return next(iter(common)) if common and len(common) == 1 else None


def _wanted(
    place: analysis.Placement, tables: tuple[Table, ...]
) -> list[dict[str, str]]:
    """List what the data team asks the ontology for.

    Every table and column that says ``means: {wanted: …}``: meant to mean
    a term the ontology does not have yet. The request is what the term
    should mean, in the words after ``wanted``, or else what the table or
    column is said to hold. termloom starts a term's definition with it.
    ``id`` is the name people use, which the answer comes back with.
    """
    out: list[dict[str, str]] = []
    for table in tables:
        name = place.dotted(table)
        if table.unbound == UnboundReason.PENDING:
            out.append(
                {
                    "id": str(table),
                    "table": name,
                    "description": bind.request(table),
                }
            )
        for column in table.columns:
            if column.unbound != UnboundReason.PENDING:
                continue
            out.append(
                {
                    "id": str(column),
                    "column": f"{name}.{column.physical}",
                    "description": bind.request(column),
                }
            )
    return out
