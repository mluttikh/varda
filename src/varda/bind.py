"""Binding a model to an ontology: the pinned digest, and code lists from it.

The ontology is somebody else's: stewards write it, in another repository,
with their own release cycle. What reaches a data package is its *digest*,
one JSON file per release (``ontology-digest/1``, written by termloom), that
lists every term, class and property with its kind, names, status and
replacement, and every term's codes. A data package copies the release's
digest into its repository and names it in ``varda.toml``::

    [bind]
    ontologies = { acme = "meaning/acme-1.4.0.digest.json" }

    [bind.enums]
    TransportModeCode = "acme:transport-mode"

Pinned rather than fetched, so a check gives the same answer offline and on
every machine, and an update to the ontology arrives as a diff somebody
reviews rather than as a build that turned red overnight.

This module reads both, and writes the code lists. Business codes live in
the ontology, as a ``skos:notation`` on each term, so the list of codes a
column may hold is the codes of the terms below one term, or of a group of
terms' members (a list that isn't a branch of the hierarchy). ``varda bind
enums`` writes each list ``[bind.enums]`` names as a LinkML enum, into one
generated file the model imports; from there an enum is an ordinary column
type (see :class:`~varda.snapshot.Enumeration`). A generated file rather than
a lookup at check time, so the model stays a LinkML schema every other tool
can read, and the codes a table accepts are visible in review.

Nothing else in Varda reads this module, and a model with no ``[bind]``
table never meets it.
"""

from __future__ import annotations

import difflib
import json
import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

import yaml

from .snapshot import VERSIONING_ROLES, ColumnRole

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from .registry import Config
    from .snapshot import Column, Enumeration, Mappings, Model, Table

#: The digest format this module reads. A consumer refuses another major
#: version — its fields may mean something else — and ignores fields it
#: does not know, which is how a minor version adds one.
DIGEST_FORMAT = "ontology-digest"
DIGEST_MAJOR = 1

#: Where a term is in its life once nobody should use it. Its codes stay in
#: the digest, so a reader can say what replaced it; they leave the code list.
RETIRED = frozenset({"deprecated", "withdrawn"})

#: Every key ``[bind]`` may carry. Refused rather than ignored, for the
#: reason ``CONFIG_KEYS`` gives: a misspelt key is a setting that silently
#: does nothing.
BIND_KEYS = frozenset(
    {
        "ontologies",
        "codes",
        "enums",
        "require",
        "standard",
        "releases",
        "language",
    }
)

#: Vocabularies ``[bind] standard`` may name by prefix alone. Anything else
#: is named by a prefix a pinned digest declares, or by its namespace IRI.
WELL_KNOWN = MappingProxyType(
    {
        "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
        "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
        "owl": "http://www.w3.org/2002/07/owl#",
        "xsd": "http://www.w3.org/2001/XMLSchema#",
        "skos": "http://www.w3.org/2004/02/skos/core#",
        "dcterms": "http://purl.org/dc/terms/",
        "dc": "http://purl.org/dc/elements/1.1/",
        "schema": "https://schema.org/",
        "foaf": "http://xmlns.com/foaf/0.1/",
        "prov": "http://www.w3.org/ns/prov#",
        "dcat": "http://www.w3.org/ns/dcat#",
        "time": "http://www.w3.org/2006/time#",
        "geo": "http://www.opengis.net/ont/geosparql#",
        "qudt": "http://qudt.org/schema/qudt/",
        "unit": "http://qudt.org/vocab/unit/",
        "quantitykind": "http://qudt.org/vocab/quantitykind/",
    }
)

#: The kinds of digest entity a ``slot_uri`` may name.
PROPERTY_KINDS = frozenset({"object", "datatype", "annotation", "property"})

XSD = "http://www.w3.org/2001/XMLSchema#"
RDFS_LITERAL = "http://www.w3.org/2000/01/rdf-schema#Literal"

#: The XML Schema datatypes a property's range may name for each LinkML
#: type a column can be. A property whose range is none of them holds
#: another kind of value than the column does.
FITS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "integer": frozenset(
            XSD + t
            for t in (
                "integer",
                "int",
                "long",
                "short",
                "decimal",
                "nonNegativeInteger",
                "positiveInteger",
            )
        ),
        "decimal": frozenset(XSD + t for t in ("decimal", "double", "float")),
        "float": frozenset(XSD + t for t in ("decimal", "double", "float")),
        "double": frozenset(XSD + t for t in ("decimal", "double", "float")),
        "string": frozenset({XSD + "string", XSD + "token", RDFS_LITERAL}),
        "date": frozenset({XSD + "date"}),
        "datetime": frozenset({XSD + "dateTime", XSD + "dateTimeStamp"}),
        "boolean": frozenset({XSD + "boolean"}),
        "uri": frozenset({XSD + "anyURI"}),
        "uriorcurie": frozenset({XSD + "anyURI"}),
    }
)

#: How much of a model V909 asks to be bound, from least to most: nothing,
#: every table, or every table and column. ``tables`` unless ``[bind]``
#: says otherwise — a model binding its first tables is not met with a
#: finding on every column.
REQUIRE_LEVELS = ("off", "tables", "columns")
DEFAULT_REQUIRE = "tables"

#: The columns that are a star's machinery rather than its meaning, and are
#: never asked for a binding: a warehouse-assigned key and the columns that
#: tell one version of a row from the next. A natural key is not among
#: them; the business's identifier for a thing usually is a term.
MACHINERY = frozenset(
    {ColumnRole.SURROGATE_KEY, ColumnRole.DURABLE_KEY, *VERSIONING_ROLES}
)

#: Where the code lists are written when ``[bind]`` names no file, relative
#: to ``varda.toml``.
DEFAULT_CODES = "codes.yaml"

#: The generated schema's identity. A URN rather than an address, because
#: the file belongs to the data package and the package has no namespace
#: Varda could know; nothing dereferences it.
CODES_ID = "urn:varda:codes"

#: A LinkML enum name, as `[bind.enums]` may write it. Narrower than LinkML
#: allows, so the name is also a Python and SQL identifier in every
#: generator that might one day spell it.
ENUM_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")

HEADER = """\
# Written by `varda bind enums` from the ontology digests varda.toml pins.
# Don't edit it: change [bind.enums] or the ontology, then run
# `varda bind enums` again. `varda verify` fails while it is out of date.
"""


class BindError(Exception):
    """The binding settings or a pinned digest cannot be used as they are.

    Raised with a message meant for the person who wrote them, naming the
    file and what to change; the command line prints it and exits ``1``.
    """


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CodeList:
    """One entry of ``[bind.enums]``: an enum, and the term it lists."""

    name: str
    #: The term whose narrower terms' codes are the list, or the group of
    #: terms whose members' codes are, as written: a CURIE against a
    #: digest's prefixes, or an IRI.
    term: str
    #: The code system to take codes from, as written, or ``None`` to take
    #: the only one the terms below use.
    system: str | None = None


@dataclass(frozen=True)
class Settings:
    """The ``[bind]`` table of a ``varda.toml``, read and checked."""

    #: The config file, for an error message.
    where: str
    #: The file itself; ``varda bind enums TERM`` adds a line to it.
    path: pathlib.Path
    #: Each pinned digest, by the name ``[bind] ontologies`` gives it.
    ontologies: Mapping[str, pathlib.Path]
    #: The file the code lists are written to.
    codes: pathlib.Path
    enums: tuple[CodeList, ...]
    #: One of :data:`REQUIRE_LEVELS`: what V909 asks to be bound.
    require: str = DEFAULT_REQUIRE
    #: Vocabularies bound to without a digest, as written: a prefix or a
    #: namespace IRI. Resolved by :meth:`Pinned.load`.
    standard: tuple[str, ...] = ()
    #: Where each ontology's releases are, by name: a URL with
    #: ``{version}`` in it, or ``github:OWNER/REPO``. ``varda bind pull``
    #: reads it to fetch a version.
    releases: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )
    #: The language the ontology's names and definitions are read in, or
    #: ``None`` for each digest's main language. One setting for every
    #: generator that quotes the ontology, so the comments ``comments.sql``
    #: sets and the ones ``binding_assertions.sql`` expects are the same.
    language: str | None = None
    #: Each digest's path as ``varda.toml`` writes it, so ``varda bind
    #: pull`` can find the text it replaces.
    written: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )

    @classmethod
    def read(cls, config: Config) -> Settings | None:
        """Read ``[bind]``, or ``None`` when the file has none.

        Paths are relative to the config file, so the answer depends on
        where the file is and not on where the command was run.
        """
        raw = config.data.get("bind")
        if raw is None or config.path is None:
            return None
        where = config.where
        if not isinstance(raw, dict):
            msg = f"{where}: bind must be a table"
            raise BindError(msg)
        unknown = sorted(set(raw) - BIND_KEYS)
        if unknown:
            msg = (
                f"{where}: [bind] has unknown key(s) "
                f"{', '.join(repr(k) for k in unknown)}; expected one of "
                f"{', '.join(sorted(BIND_KEYS))}"
            )
            raise BindError(msg)
        root = config.path.parent
        ontologies = raw.get("ontologies", {})
        if not isinstance(ontologies, dict) or not all(
            isinstance(v, str) for v in ontologies.values()
        ):
            msg = (
                f"{where}: [bind] ontologies maps a name to a digest file, "
                'as in ontologies = { acme = "meaning/acme-1.4.0.digest.json" }'
            )
            raise BindError(msg)
        codes = raw.get("codes", DEFAULT_CODES)
        if not isinstance(codes, str) or not codes.strip():
            msg = f"{where}: [bind] codes names a file, as a string"
            raise BindError(msg)
        require = raw.get("require", DEFAULT_REQUIRE)
        if require not in REQUIRE_LEVELS:
            msg = (
                f"{where}: [bind] require is one of "
                f"{', '.join(REQUIRE_LEVELS)}, not {require!r}"
            )
            raise BindError(msg)
        releases = raw.get("releases", {})
        if not isinstance(releases, dict) or not all(
            isinstance(v, str) for v in releases.values()
        ):
            msg = (
                f"{where}: [bind] releases maps a name to where its releases "
                'are, as in releases = { acme = "github:acme/ontology" }'
            )
            raise BindError(msg)
        standard = raw.get("standard", [])
        if not isinstance(standard, list) or not all(
            isinstance(s, str) for s in standard
        ):
            msg = (
                f"{where}: [bind] standard lists vocabularies, as in "
                'standard = ["rdfs", "dcterms", "qudt"]'
            )
            raise BindError(msg)
        language = raw.get("language")
        if language is not None and (
            not isinstance(language, str) or not language.strip()
        ):
            msg = f'{where}: [bind] language is a language tag, as in "nl"'
            raise BindError(msg)
        return cls(
            where=where,
            path=config.path,
            ontologies=MappingProxyType(
                {str(k): root / v for k, v in ontologies.items()}
            ),
            codes=root / codes,
            enums=_code_lists(where, raw.get("enums", {})),
            require=str(require),
            standard=tuple(standard),
            releases=MappingProxyType(dict(releases)),
            language=language,
            written=MappingProxyType(dict(ontologies)),
        )


def _code_lists(where: str, raw: object) -> tuple[CodeList, ...]:
    """Read ``[bind.enums]``: a name to a term, or to a term and a system."""
    if not isinstance(raw, dict):
        msg = f"{where}: [bind.enums] must be a table"
        raise BindError(msg)
    out: list[CodeList] = []
    for name, value in raw.items():
        if not ENUM_NAME.fullmatch(name):
            msg = (
                f"{where}: [bind.enums] {name!r} is not an enum name; use "
                "letters, digits and underscores, starting with a letter"
            )
            raise BindError(msg)
        if isinstance(value, str):
            out.append(CodeList(name, value))
            continue
        if (
            isinstance(value, dict)
            and isinstance(value.get("term"), str)
            and isinstance(value.get("system", ""), str)
            and set(value) <= {"term", "system"}
        ):
            out.append(CodeList(name, value["term"], value.get("system")))
            continue
        msg = (
            f"{where}: [bind.enums] {name} names a term, as in "
            f'{name} = "acme:transport-mode", or a term and a code system, '
            f'as in {name} = {{ term = "…", system = "…" }}'
        )
        raise BindError(msg)
    return tuple(out)


# ---------------------------------------------------------------------------
# What a model says it means
# ---------------------------------------------------------------------------


def table_bound(table: Table) -> bool:
    """Say whether a table names what each of its rows is.

    A ``class_uri``, or any mapping: an exact match, or a close or related
    one where the table is about a term without being one of them. Read as
    written — the IRI LinkML would mint from the class name is not a
    binding, and the snapshot never holds it.
    """
    return table.uri is not None or bool(table.mappings)


def column_bound(column: Column) -> bool:
    """Say whether a column names what it holds.

    A ``slot_uri`` or any mapping, as for a table, or a code list whose
    codes mean terms: the enum's ``enum_uri`` or a ``meaning`` on any value.
    A column of codes is bound through them, which is what ``varda bind
    enums`` writes.
    """
    if column.uri is not None or column.mappings:
        return True
    enum = column.enum
    return enum is not None and (
        enum.uri is not None or any(v.meaning for v in enum.values)
    )


def column_asked(column: Column) -> bool:
    """Say whether V909 asks this column for a binding or a reason.

    Not the machinery of a star, and not in a table that gave a reason of
    its own, which covers its columns.
    """
    return column.role not in MACHINERY and column.table.unbound is None


@dataclass(frozen=True)
class Bound:
    """One IRI the model binds something to, and where it wrote it."""

    #: Where a finding goes: the table or column, or for a code list the
    #: first column holding it.
    element: Table | Column
    #: ``class_uri``, ``slot_uri``, ``mapping``, ``enum_uri`` or ``meaning``.
    kind: str
    #: How a message names the slot: ``exact_mappings``, ``the meaning of
    #: ROAD``.
    slot: str
    written: str
    #: The IRI in full, or ``None`` when its prefix is not declared.
    iri: str | None
    #: ``TransportModeCode: `` for a code list's, so the message names it.
    lead: str = ""

    @property
    def said(self) -> str:
        """Name the binding as the model wrote it.

        ``slot_uri acmeo:x``; a code's meaning the other way round,
        ``acme:rail-transport (the meaning of RAIL)``, so every message
        reads on from the IRI.
        """
        if self.kind == "meaning":
            return f"{self.lead}{self.written} ({self.slot})"
        return f"{self.lead}{self.slot} {self.written}"


def _mapped(
    model: Model, element: Table | Column, mappings: Mappings
) -> Iterator[Bound]:
    for kind, written in mappings.items():
        slot = "mappings" if kind == "unqualified" else f"{kind}_mappings"
        yield Bound(element, "mapping", slot, written, model.expand(written))


def code_lists(model: Model) -> list[tuple[Enumeration, Column]]:
    """Each enum a column holds, with the first column holding it."""
    first: dict[str, tuple[Enumeration, Column]] = {}
    for table in model.tables:
        for column in table.columns:
            if column.enum is not None:
                first.setdefault(column.enum.name, (column.enum, column))
    return list(first.values())


def bindings(model: Model) -> Iterator[Bound]:
    """Walk every IRI the model binds a table, column or code to."""
    for table in model.tables:
        if table.uri is not None:
            yield Bound(
                table,
                "class_uri",
                "class_uri",
                table.uri,
                model.expand(table.uri),
            )
        yield from _mapped(model, table, table.mappings)
        for column in table.columns:
            if column.uri is not None:
                yield Bound(
                    column,
                    "slot_uri",
                    "slot_uri",
                    column.uri,
                    model.expand(column.uri),
                )
            yield from _mapped(model, column, column.mappings)
    for enum, column in code_lists(model):
        lead = f"{enum.name}: "
        if enum.uri is not None:
            yield Bound(
                column,
                "enum_uri",
                "enum_uri",
                enum.uri,
                model.expand(enum.uri),
                lead,
            )
        for value in enum.values:
            if value.meaning is not None:
                yield Bound(
                    column,
                    "meaning",
                    f"the meaning of {value.text}",
                    value.meaning,
                    model.expand(value.meaning),
                    lead,
                )


# ---------------------------------------------------------------------------
# The digest
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Digest:
    """One pinned ontology digest, read and indexed."""

    #: The name ``[bind] ontologies`` gives it.
    name: str
    path: pathlib.Path
    title: str
    version: str | None
    #: The address of the ontology's website, ending in ``/``, or ``None``.
    site: str | None
    #: The ontology's main language, the one names are read in.
    language: str
    prefixes: Mapping[str, str]
    #: Every entity, by IRI, as the file holds it.
    entities: Mapping[str, Mapping[str, Any]]
    #: Each term's narrower terms: the terms naming it in ``broader``.
    narrower: Mapping[str, tuple[str, ...]]
    #: Each group of terms (``groups``, since termloom 0.8), by IRI, with
    #: ``kind`` "group": members in the group's order when it has one.
    groups: Mapping[str, Mapping[str, Any]] = field(
        default_factory=lambda: MappingProxyType({})
    )

    @classmethod
    def load(cls, name: str, path: pathlib.Path) -> Digest:
        """Read a digest, refusing a format this module does not know."""
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            msg = f"no such digest: {path} (named {name} in [bind] ontologies)"
            raise BindError(msg) from None
        return cls.parse(name, path, text)

    @classmethod
    def parse(cls, name: str, path: pathlib.Path, text: str) -> Digest:
        """Read a digest from its text; ``path`` is where it is, or goes."""
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            msg = f"{path} is not JSON: {exc}"
            raise BindError(msg) from None
        found = str(raw.get("format", "")) if isinstance(raw, dict) else ""
        if found != f"{DIGEST_FORMAT}/{DIGEST_MAJOR}":
            msg = f"{path} is not an {DIGEST_FORMAT}/{DIGEST_MAJOR} file" + (
                f" (it says {found})" if found else ""
            )
            raise BindError(msg)
        ontology = raw.get("ontology", {})
        entities = {str(e["iri"]): e for e in raw.get("entities", [])}
        below: dict[str, list[str]] = {}
        for iri, entity in entities.items():
            for broader in entity.get("broader", []):
                below.setdefault(str(broader), []).append(iri)
        languages = ontology.get("languages") or ["en"]
        groups = {
            str(g["iri"]): {**g, "kind": "group"}
            for g in raw.get("groups", [])
            if isinstance(g, dict) and "iri" in g
        }
        return cls(
            name=name,
            path=path,
            title=str(ontology.get("title", name)),
            version=ontology.get("version"),
            site=ontology.get("site"),
            language=str(ontology.get("defaultLanguage") or languages[0]),
            prefixes=MappingProxyType(dict(ontology.get("prefixes", {}))),
            entities=MappingProxyType(entities),
            narrower=MappingProxyType(
                {k: tuple(sorted(v)) for k, v in below.items()}
            ),
            groups=MappingProxyType(groups),
        )

    def thing(self, iri: str) -> Mapping[str, Any] | None:
        """Find an entity or a group of terms by IRI."""
        return self.entities.get(iri) or self.groups.get(iri)

    def members(self, iri: str) -> list[str]:
        """List a group's terms, in its order.

        A group in it gives its own terms in its place. Each term comes
        once; a group holding itself stops there.
        """
        out: list[str] = []
        seen: set[str] = set()

        def walk(group: str) -> None:
            if group in seen:
                return
            seen.add(group)
            for member in self.groups[group].get("members", []):
                if member in self.groups:
                    walk(member)
                elif member not in out:
                    out.append(member)

        walk(iri)
        return out

    @property
    def label(self) -> str:
        """Name the digest and its version, for a message."""
        return f"{self.name} {self.version}" if self.version else self.name

    def text(self, texts: Mapping[str, str] | None) -> str:
        """Read a name or definition in the main language, or any."""
        if not texts:
            return ""
        return str(texts.get(self.language) or next(iter(texts.values())))

    def expand(self, written: str) -> str | None:
        """Read a CURIE against this digest's prefixes; an IRI as itself."""
        if "://" in written or written.startswith("urn:"):
            return written
        prefix, sep, local = written.partition(":")
        if not sep or prefix not in self.prefixes:
            return None
        return self.prefixes[prefix] + local

    def curie(self, iri: str) -> str:
        """Shorten an IRI by the longest namespace that fits, if any does."""
        best = ""
        for prefix, namespace in self.prefixes.items():
            if iri.startswith(namespace) and len(namespace) > len(
                self.prefixes.get(best, "")
            ):
                best = prefix
        return f"{best}:{iri[len(self.prefixes[best]) :]}" if best else iri

    def below(self, iri: str) -> list[str]:
        """Every term below one, at any depth, each once, sorted."""
        seen: set[str] = set()
        todo = list(self.narrower.get(iri, ()))
        while todo:
            found = todo.pop()
            if found not in seen:
                seen.add(found)
                todo.extend(self.narrower.get(found, ()))
        return sorted(seen)


def digests(settings: Settings) -> tuple[Digest, ...]:
    """Read every digest ``[bind]`` pins, in the order it names them."""
    if not settings.ontologies:
        msg = (
            f"{settings.where}: [bind] pins no ontology digest; add one, as in "
            'ontologies = { acme = "meaning/acme-1.4.0.digest.json" }'
        )
        raise BindError(msg)
    return tuple(Digest.load(n, p) for n, p in settings.ontologies.items())


@dataclass(frozen=True)
class Pinned:
    """Every digest ``[bind]`` pins, read as one ontology, for the rules.

    Several digests are one ontology to a rule: an IRI is found in
    whichever holds it. ``standard`` vocabularies are bound to without a
    digest — ``rdfs:label`` means what it means — so an IRI in one is
    accepted and nothing more is said about it.
    """

    digests: tuple[Digest, ...]
    #: The namespaces of the ``standard`` vocabularies.
    standard: tuple[str, ...]

    @classmethod
    def load(cls, settings: Settings) -> Pinned | None:
        """Read the pinned digests, or ``None`` when ``[bind]`` pins none."""
        if not settings.ontologies:
            return None
        found = digests(settings)
        namespaces = []
        for written in settings.standard:
            namespace = _namespace(found, written)
            if namespace is None:
                msg = (
                    f"{settings.where}: [bind] standard names {written!r}, "
                    "which is neither a prefix a pinned digest declares, "
                    "nor one Varda knows, nor a namespace IRI; write the "
                    "vocabulary's namespace IRI"
                )
                raise BindError(msg)
            namespaces.append(namespace)
        return cls(digests=found, standard=tuple(namespaces))

    def find(self, iri: str) -> tuple[Digest, Mapping[str, Any]] | None:
        """Find an entity, and the digest it is in."""
        for digest in self.digests:
            entity = digest.thing(iri)
            if entity is not None:
                return digest, entity
        return None

    def kind(self, iri: str) -> str | None:
        """Read an entity's kind, or ``None`` for one no digest holds."""
        found = self.find(iri)
        return None if found is None else str(found[1].get("kind"))

    @cached_property
    def namespaces(self) -> frozenset[str]:
        """Every namespace the pinned entities' IRIs are in."""
        return frozenset(
            _namespace_of(iri) for d in self.digests for iri in d.entities
        )

    def is_own(self, iri: str) -> bool:
        """Say whether an IRI is in a namespace the ontology itself uses.

        Such an IRI missing from the digest is a typo or a term not yet
        made; any other is in a vocabulary nobody pinned.
        """
        return _namespace_of(iri) in self.namespaces

    def is_standard(self, iri: str) -> bool:
        """Say whether an IRI is in a vocabulary bound without a digest."""
        return any(iri.startswith(ns) for ns in self.standard)

    def label(self, iri: str) -> str:
        """Name an entity for a message: ``"Shipment" (acmeo:Shipment)``."""
        found = self.find(iri)
        if found is None:
            return self.curie(iri)
        digest, entity = found
        name = digest.text(entity.get("name"))
        short = digest.curie(iri)
        return f'"{name}" ({short})' if name else short

    def curie(self, iri: str) -> str:
        """Shorten an IRI by the first digest with a namespace for it."""
        for digest in self.digests:
            short = digest.curie(iri)
            if short != iri:
                return short
        return iri

    def above(self, iri: str) -> frozenset[str]:
        """Collect a class and every class above it, at any distance."""
        seen = {iri}
        todo = [iri]
        while todo:
            found = self.find(todo.pop())
            for parent in found[1].get("superclasses", []) if found else ():
                if parent not in seen:
                    seen.add(parent)
                    todo.append(parent)
        return frozenset(seen)

    def below(self, term: str) -> list[str]:
        """List every term below one, at any depth."""
        found = self.find(term)
        return found[0].below(term) if found else []

    def members(self, group: str) -> list[str]:
        """List a group's terms, in its order."""
        found = self.find(group)
        return (
            found[0].members(group)
            if found and group in found[0].groups
            else []
        )

    def like(self, iri: str) -> list[str]:
        """Guess what an IRI no digest holds was meant to be.

        Its local name, letters and digits only and case ignored, against
        every live entity's local name and name. A rename usually keeps
        most of a name, and a typo all but one letter of it.
        """
        local = _plain(re.split(r"[/#:]", iri)[-1])
        if not local:
            return []
        candidates: dict[str, str] = {}
        for digest in self.digests:
            for other, entity in digest.entities.items():
                if entity.get("status") in RETIRED:
                    continue
                candidates.setdefault(
                    _plain(re.split(r"[/#]", other)[-1]), other
                )
                name = _plain(digest.text(entity.get("name")))
                if name:
                    candidates.setdefault(name, other)
        close = difflib.get_close_matches(
            local, list(candidates), n=2, cutoff=0.75
        )
        return sorted({candidates[c] for c in close})


def _namespace_of(iri: str) -> str:
    """Cut an IRI after its last ``/`` or ``#``: its namespace."""
    cut = max(iri.rfind("/"), iri.rfind("#"))
    return iri[: cut + 1]


def _plain(text: str) -> str:
    """Fold a name to lower-case letters and digits, for comparing."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _namespace(found: Sequence[Digest], written: str) -> str | None:
    """Resolve one ``[bind] standard`` entry to a namespace IRI."""
    if "://" in written or written.startswith("urn:"):
        return written
    for digest in found:
        if written in digest.prefixes:
            return digest.prefixes[written]
    return WELL_KNOWN.get(written)


# ---------------------------------------------------------------------------
# Code lists
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Code:
    """One code of a list, and the term it stands for."""

    code: str
    term: str
    name: str
    definition: str
    status: str | None


@dataclass(frozen=True)
class Resolved:
    """A code list, with the codes the pinned digest gives it."""

    wanted: CodeList
    digest: Digest
    term: str
    system: str | None
    codes: tuple[Code, ...]
    #: Codes of retired terms below the term: left out of the list, and
    #: reported, so nobody wonders where a code went.
    retired: tuple[Code, ...]

    @property
    def title(self) -> str:
        """The term's name, the enum's title."""
        return self.digest.text(
            (self.digest.thing(self.term) or {}).get("name")
        )


def _find(found: Sequence[Digest], written: str) -> tuple[Digest, str]:
    """Find the digest holding an entity, from a CURIE or an IRI."""
    expanded = [(d, d.expand(written)) for d in found]
    for digest, iri in expanded:
        if iri is not None and digest.thing(iri) is not None:
            return digest, iri
    if not any(iri for _, iri in expanded):
        names = ", ".join(sorted({p for d in found for p in d.prefixes}))
        msg = (
            f"{written}: none of the pinned digests declares its prefix; "
            f"they declare {names}"
        )
        raise BindError(msg)
    labels = ", ".join(d.label for d in found)
    msg = f"{written} is not in the pinned digest ({labels})"
    raise BindError(msg)


def resolve(found: Sequence[Digest], wanted: CodeList) -> Resolved:
    """Collect the codes of the terms below a term, in one code system.

    Every term below it at any depth, not only the next level: a code list
    of warehouse kinds holds the kinds of a kind too. A term with no code is
    skipped — the ontology's own checks say whether it should have one — and
    a retired one is left out and reported.

    Or the codes of a group of terms' members: the choices a system offers,
    picked from any level. An ordered group's codes keep its order (the
    steps of a process); any other list is sorted by code.
    """
    digest, term = _find(found, wanted.term)
    entity = digest.thing(term) or {}
    kind = entity.get("kind")
    group = kind == "group"
    if kind not in {"term", "group"}:
        msg = (
            f"{wanted.name}: {wanted.term} is a {kind}, not a term; a code "
            "list is the codes of the terms below a term, or of a group of "
            "terms' members"
        )
        raise BindError(msg)
    if entity.get("status") in RETIRED:
        instead = [digest.curie(i) for i in entity.get("replacedBy", [])]
        msg = f"{wanted.name}: {wanted.term} is {entity['status']}" + (
            f"; use {' or '.join(instead)}" if instead else ""
        )
        raise BindError(msg)

    terms = digest.members(term) if group else digest.below(term)
    by_system = _by_system(digest, terms)
    system = _system(digest, wanted, by_system)
    codes = by_system.get(system, [])
    if not (group and entity.get("ordered")):
        codes = sorted(codes, key=lambda c: c.code)
    live = tuple(c for c in codes if c.status not in RETIRED)
    if not live:
        within = f" in {digest.curie(system)}" if system else ""
        which = "member of" if group else "term below"
        msg = f"{wanted.name}: no {which} {wanted.term} has a code{within}"
        raise BindError(msg)
    seen: dict[str, Code] = {}
    for code in live:
        if code.code in seen:
            msg = (
                f"{wanted.name}: {code.code} is the code of both "
                f"{digest.curie(seen[code.code].term)} and "
                f"{digest.curie(code.term)}"
            )
            raise BindError(msg)
        seen[code.code] = code
    return Resolved(
        wanted=wanted,
        digest=digest,
        term=term,
        system=system,
        codes=live,
        retired=tuple(c for c in codes if c.status in RETIRED),
    )


def _by_system(
    digest: Digest, terms: Sequence[str]
) -> dict[str | None, list[Code]]:
    """Sort the codes of some terms by their code system, in their order."""
    out: dict[str | None, list[Code]] = {}
    for iri in terms:
        below = digest.entities.get(iri, {})
        for notation in below.get("notations", []):
            out.setdefault(notation.get("system"), []).append(
                Code(
                    code=str(notation["code"]),
                    term=iri,
                    name=digest.text(below.get("name")),
                    definition=digest.text(below.get("definition")),
                    status=below.get("status"),
                )
            )
    return out


def _system(
    digest: Digest,
    wanted: CodeList,
    by_system: Mapping[str | None, Sequence[Code]],
) -> str | None:
    """Settle the code system: the one asked for, or the only one used."""
    if wanted.system is not None:
        system = digest.expand(wanted.system)
        if system is None:
            msg = f"{wanted.name}: {wanted.system} has an unknown prefix"
            raise BindError(msg)
        return system
    if len(by_system) > 1:
        names = ", ".join(
            digest.curie(s) if s else "(no system)"
            for s in sorted(by_system, key=str)
        )
        msg = (
            f"{wanted.name}: the terms {_where(digest, wanted.term)} "
            f"{wanted.term} have codes in "
            f"{len(by_system)} systems ({names}); say which, as in "
            f'{wanted.name} = {{ term = "{wanted.term}", system = "…" }}'
        )
        raise BindError(msg)
    return next(iter(by_system), None)


def _where(digest: Digest, term: str) -> str:
    """Say where a list's terms are: in a group, or below a term."""
    return "in" if (digest.expand(term) or "") in digest.groups else "below"


def resolve_all(settings: Settings) -> tuple[Resolved, ...]:
    """Resolve every code list ``[bind.enums]`` names, sorted by name."""
    found = digests(settings)
    return tuple(
        resolve(found, wanted)
        for wanted in sorted(settings.enums, key=lambda w: w.name)
    )


# ---------------------------------------------------------------------------
# The generated schema
# ---------------------------------------------------------------------------


def _scalar(text: str) -> str:
    """Write a YAML scalar plainly when that reads back as the same text.

    A code such as ``01``, ``NO`` or ``N/A: none`` would read back as a
    number, a boolean or a mapping, so anything that does not survive the
    round trip as itself is quoted.
    """
    if text and not text.startswith((" ", "-", "?", "!", "&", "*", "'", '"')):
        try:
            if yaml.safe_load(text) == text and "\n" not in text:
                return text
        except yaml.YAMLError:
            pass
    return json.dumps(text, ensure_ascii=False)


def render(resolved: Sequence[Resolved]) -> str:
    """Write the code lists as one LinkML schema, deterministically.

    By hand rather than through a YAML dumper, so the layout — and so the
    diff when the ontology changes — is this function's to decide: one
    block per enum, one per code, the codes in order. Only the prefixes the
    file uses are declared.
    """
    used: dict[str, str] = {}

    def curie(digest: Digest, iri: str) -> str:
        short = digest.curie(iri)
        if short != iri:
            prefix = short.partition(":")[0]
            used[prefix] = digest.prefixes[prefix]
        return short

    body: list[str] = []
    for found in resolved:
        digest = found.digest
        definition = digest.text(
            (digest.thing(found.term) or {}).get("definition")
        )
        body += [
            f"  {found.wanted.name}:",
            f"    title: {_scalar(found.title)}",
        ]
        if definition:
            body.append(f"    description: {_scalar(definition)}")
        body += [
            f"    enum_uri: {_scalar(curie(digest, found.term))}",
            f"    # From {digest.label}"
            + (
                f", in code system {digest.curie(found.system)}"
                if found.system
                else ""
            )
            + ".",
            "    permissible_values:",
        ]
        for code in found.codes:
            body.append(f"      {_scalar(code.code)}:")
            if code.name:
                body.append(f"        title: {_scalar(code.name)}")
            if code.definition:
                body.append(f"        description: {_scalar(code.definition)}")
            body.append(f"        meaning: {_scalar(curie(digest, code.term))}")

    head = [
        HEADER.rstrip("\n"),
        f"id: {CODES_ID}",
        "name: codes",
        "title: Code lists from the ontology",
    ]
    if used:
        head.append("prefixes:")
        head += [f"  {p}: {_scalar(ns)}" for p, ns in sorted(used.items())]
    return "\n".join([*head, "enums:", *body]) + "\n"


def written(settings: Settings) -> str:
    """Render the code lists file as ``varda bind enums`` would write it."""
    return render(resolve_all(settings))


def stale(settings: Settings) -> bool:
    """Whether the code lists file differs from what the digests give.

    Missing counts as differing. The question ``varda verify`` asks, so a
    digest updated without the file being written again fails the build.
    """
    if not settings.enums:
        return False
    try:
        on_disk = settings.codes.read_text(encoding="utf-8")
    except FileNotFoundError:
        return True
    return on_disk != written(settings)


# ---------------------------------------------------------------------------
# Adding a code list
# ---------------------------------------------------------------------------


def enum_name(title: str) -> str | None:
    """Make an enum name from a term's name.

    ``Transport mode`` gives ``TransportModeCode``. ``None`` when the name
    holds nothing an identifier can start with, and the person must choose.
    """
    ascii_only = (
        unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    )
    words = re.findall(r"[A-Za-z0-9]+", ascii_only)
    name = "".join(w[:1].upper() + w[1:] for w in words)
    if not name or not name[0].isalpha():
        return None
    return name if name.endswith("Code") else f"{name}Code"


def add(
    settings: Settings,
    term: str,
    *,
    name: str | None = None,
    system: str | None = None,
) -> CodeList:
    """Add a code list to ``[bind.enums]``, checked, and return it.

    Resolved against the digests before anything is written, so a term that
    gives no list never reaches the file. The config file is edited as text
    — one line added — so its comments and layout survive; the result is
    read back, and nothing is written if it does not parse.
    """
    found = digests(settings)
    digest, iri = _find(found, term)
    if name is None:
        name = enum_name(digest.text((digest.thing(iri) or {}).get("name")))
        if name is None:
            msg = f"{term}: its name makes no enum name; give one with --name"
            raise BindError(msg)
    if not ENUM_NAME.fullmatch(name):
        msg = (
            f"{name!r} is not an enum name; use letters, digits and "
            "underscores, starting with a letter"
        )
        raise BindError(msg)
    for listed in settings.enums:
        same = (d.expand(listed.term) for d in found)
        if listed.name == name or iri in same:
            msg = (
                f"[bind.enums] already lists {listed.term} as {listed.name}; "
                "change or remove that line first"
            )
            raise BindError(msg)
    wanted = CodeList(name, term, system)
    resolve(found, wanted)

    value = json.dumps(term)
    if system is not None:
        value = f"{{ term = {value}, system = {json.dumps(system)} }}"
    text = settings.path.read_text(encoding="utf-8")
    edited = _with_line(text, f"{name} = {value}")
    try:
        tomllib.loads(edited)
    except tomllib.TOMLDecodeError as exc:
        msg = (
            f"{settings.where}: could not add {name} to [bind.enums] ({exc}); "
            f"add `{name} = {value}` to it by hand"
        )
        raise BindError(msg) from None
    settings.path.write_text(edited, encoding="utf-8")
    return wanted


def _with_line(text: str, line: str) -> str:
    """Add a line at the end of ``[bind.enums]``, or add the table."""
    lines = text.splitlines()
    header = re.compile(r"\s*\[bind\.enums\]\s*(#.*)?")
    start = next((i for i, x in enumerate(lines) if header.fullmatch(x)), None)
    if start is None:
        tail = "" if not text or text.endswith("\n") else "\n"
        return f"{text}{tail}\n[bind.enums]\n{line}\n"
    end = start + 1
    for i in range(start + 1, len(lines)):
        if lines[i].lstrip().startswith("["):
            break
        if lines[i].strip() and not lines[i].lstrip().startswith("#"):
            end = i + 1
    lines.insert(end, line)
    return "\n".join(lines) + "\n"


def describe(found: Resolved) -> Iterable[str]:
    """Say what one code list holds, and what it left out."""
    codes = ", ".join(c.code for c in found.codes)
    n = len(found.codes)
    yield (
        f"{found.wanted.name}: {n} code{'s' if n != 1 else ''} "
        f"{_where(found.digest, found.term)} "
        f"{found.digest.curie(found.term)} ({codes})"
    )
    for code in found.retired:
        yield (
            f"  left out {code.code}: {found.digest.curie(code.term)} "
            f"is {code.status}"
        )
