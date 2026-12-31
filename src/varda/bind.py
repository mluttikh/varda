"""Binding a model to a vocabulary: the pinned digest, and codes from it.

The vocabulary is somebody else's: stewards write it, in another repository,
with their own release cycle. What reaches a project is its *digest*, one
JSON file per release (``ontology-digest/1``, written by termloom), that
lists every term, class and property with its kind, names, status and
replacement, and every term's codes. A project keeps a copy of the release's
digest and names it in ``varda.yaml``::

    vocabulary:
      pinned: {acme: meaning/acme-1.4.0.digest.json}

Pinned rather than fetched, so a check gives the same answer offline and on
every machine, and an update to the vocabulary arrives as a diff somebody
reviews rather than as a build that turned red overnight.

This module reads that. Business codes are in the vocabulary too, as a
``skos:notation`` on each term, so the codes a column may hold are the codes
of the terms below one term, or of a group of terms' members (a list that
isn't a branch of the hierarchy): :func:`resolve` lists them.
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from .snapshot import VERSIONING_ROLES, ColumnRole, UnboundReason

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator, Mapping, Sequence
    from collections.abc import Set as AbstractSet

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

#: Every key the settings may carry. Refused rather than ignored: a misspelt
#: key is a setting that silently does nothing.
BIND_KEYS = frozenset(
    {
        "ontologies",
        "standard",
        "releases",
        "language",
    }
)

#: Vocabularies ``standard:`` may name by prefix alone. Anything else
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

#: The kinds of digest entity a column may mean.
PROPERTY_KINDS = frozenset({"object", "datatype", "annotation", "property"})

XSD = "http://www.w3.org/2001/XMLSchema#"
RDFS_LITERAL = "http://www.w3.org/2000/01/rdf-schema#Literal"

#: The XML Schema datatypes a property's range may name for each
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
        "json": frozenset({"http://www.w3.org/1999/02/22-rdf-syntax-ns#JSON"}),
        "variant": frozenset(
            {"http://www.w3.org/1999/02/22-rdf-syntax-ns#JSON"}
        ),
        "uri": frozenset({XSD + "anyURI"}),
        "uriorcurie": frozenset({XSD + "anyURI"}),
    }
)


#: The columns that are a star's machinery rather than its meaning, and are
#: never asked for a binding: a warehouse-assigned key and the columns that
#: tell one version of a row from the next. A natural key is not among
#: them; the business's identifier for a thing usually is a term.
MACHINERY = frozenset(
    {ColumnRole.SURROGATE_KEY, ColumnRole.DURABLE_KEY, *VERSIONING_ROLES}
)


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
    """A code list somebody wants, and the term it lists."""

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
    """What ``vocabulary:`` in a ``varda.yaml`` says, read and checked."""

    #: The file, for an error message.
    where: str
    #: Each pinned digest, by the name ``pinned:`` gives it.
    ontologies: Mapping[str, pathlib.Path]
    #: Vocabularies bound to without a digest, as written: a prefix or a
    #: namespace IRI. Resolved by :meth:`Pinned.load`.
    standard: tuple[str, ...] = ()
    #: Where each ontology's releases are, by name: a URL with
    #: ``{version}`` in it, or ``github:OWNER/REPO``, with a
    #: company's own host before it if need be. ``varda bind pull``
    #: reads it to fetch a version.
    releases: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )
    #: The language the ontology's names and definitions are read in, or
    #: ``None`` for each digest's main language. One setting for every
    #: generator that quotes the ontology, so the comments ``comments.sql``
    #: sets and the ones ``binding_assertions.sql`` expects are the same.
    language: str | None = None

    @classmethod
    def read(cls, config: Config) -> Settings | None:
        """Read ``vocabulary:``, or ``None`` when the file has none.

        Paths are relative to the config file, so the answer depends on
        where the file is and not on where the command was run.
        """
        raw = config.data.get("bind")
        if raw is None or config.path is None:
            return None
        where = config.where
        if not isinstance(raw, dict):
            msg = f"{where}: vocabulary: holds names and values"
            raise BindError(msg)
        unknown = sorted(set(raw) - BIND_KEYS)
        if unknown:
            msg = (
                f"{where}: vocabulary: has unknown key(s) "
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
                f"{where}: pinned: under vocabulary: maps a name to a digest "
                "file, as in pinned: {acme: meaning/acme-1.4.0.digest.json}"
            )
            raise BindError(msg)
        releases = raw.get("releases", {})
        if not isinstance(releases, dict) or not all(
            isinstance(v, str) for v in releases.values()
        ):
            msg = (
                f"{where}: releases: under vocabulary: maps a name to where "
                "its releases are, as in releases: {acme: 'github:acme/terms'}"
            )
            raise BindError(msg)
        standard = raw.get("standard", [])
        if not isinstance(standard, list) or not all(
            isinstance(s, str) for s in standard
        ):
            msg = (
                f"{where}: standard: under vocabulary: lists vocabularies, "
                "as in standard: [rdfs, dcterms, qudt]"
            )
            raise BindError(msg)
        language = raw.get("language")
        if language is not None and (
            not isinstance(language, str) or not language.strip()
        ):
            msg = (
                f"{where}: language: under vocabulary: is a language tag, "
                "such as nl"
            )
            raise BindError(msg)
        return cls(
            where=where,
            ontologies=MappingProxyType(
                {str(k): root / v for k, v in ontologies.items()}
            ),
            standard=tuple(standard),
            releases=MappingProxyType(dict(releases)),
            language=language,
        )


# ---------------------------------------------------------------------------
# What a model says it means
# ---------------------------------------------------------------------------


def table_bound(table: Table) -> bool:
    """Say whether a table names what each of its rows is.

    What it is, or what it is close or related to, where the table is about
    a term without its rows being one.
    """
    return table.uri is not None or bool(table.mappings)


def column_bound(column: Column) -> bool:
    """Say whether a column names what it holds.

    As for a table, or through a code list that means a term or whose codes
    do, which is what ``varda bind enums`` writes.
    """
    if column.uri is not None or column.mappings:
        return True
    enum = column.enum
    return enum is not None and (
        enum.uri is not None or any(v.meaning for v in enum.values)
    )


def source_name(model: Model) -> str:
    """Name the project as its manifest does, for others to refer to."""
    given = model.registry.settings("bindings").get("source")
    return str(given or model.name)


def request(element: Table | Column) -> str:
    """Say what a term asked for should mean: what the manifest asks."""
    return element.wanted or element.description


@dataclass(frozen=True)
class Answer:
    """What the ontology's keepers said to one ``means: {wanted: …}``."""

    element: Table | Column
    digest: Digest
    #: The term, class or property that answers it; ``None`` for a no.
    iri: str | None
    #: Why there is none.
    why: str = ""


def answers(model: Model) -> Iterator[Answer]:
    """Find the answers to what this model still asks for.

    An answer is to the words of a request. When somebody has changed them
    since, the answer is to another question, and is left out. So is one
    that names an entity the digest lacks or has retired.
    """
    pinned = model.registry.pinned
    if pinned is None:
        return
    given = {
        (str(r.get("id")), str(r.get("asked"))): (digest, r)
        for digest in reversed(pinned.digests)
        for r in digest.requests
        if r.get("source") == source_name(model)
    }
    for table in model.tables if given else ():
        if table.is_imported:  # its own project is answered
            continue
        elements: list[Table | Column] = [table, *table.columns]
        for element in elements:
            if element.unbound != UnboundReason.PENDING:
                continue
            found = given.get((str(element), request(element)))
            if found is None:
                continue
            digest, said = found
            if said.get("status") == "declined":
                yield Answer(element, digest, None, str(said.get("why") or ""))
                continue
            iri = str(said.get("iri"))
            thing = pinned.find(iri)
            if thing and thing[1].get("status") not in RETIRED:
                yield Answer(element, digest, iri)


@dataclass(frozen=True)
class Bound:
    """One IRI the model binds something to, and where it wrote it."""

    #: Where a finding goes: the table or column, or for a code list the
    #: first column holding it.
    element: Table | Column
    #: What it says something of: a ``table``, a ``column``, ``codes`` or one
    #: ``code``; or ``mapping``, for what is only close or related.
    kind: str
    written: str
    #: The IRI in full, or ``None`` when its prefix is not declared.
    iri: str | None
    #: ``TransportModeCode: `` for a code list's, so the message names it.
    lead: str = ""
    #: The code that means it, for one of a code list.
    code: str = ""

    @property
    def said(self) -> str:
        """Name the term as written, and the code it is the meaning of."""
        of = f" (the meaning of {self.code})" if self.code else ""
        return f"{self.lead}{self.written}{of}"


def _mapped(
    model: Model, element: Table | Column, mappings: Mappings
) -> Iterator[Bound]:
    for _, written in mappings.items():  # noqa: PERF102 - no dict
        yield Bound(element, "mapping", written, model.expand(written))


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
            yield Bound(table, "table", table.uri, model.expand(table.uri))
        yield from _mapped(model, table, table.mappings)
        for column in table.columns:
            if column.uri is not None:
                yield Bound(
                    column, "column", column.uri, model.expand(column.uri)
                )
            yield from _mapped(model, column, column.mappings)
    for enum, column in code_lists(model):
        lead = f"{enum.name}: "
        if enum.uri is not None:
            yield Bound(column, "codes", enum.uri, model.expand(enum.uri), lead)
        for value in enum.values:
            if value.meaning is not None:
                yield Bound(
                    column,
                    "code",
                    value.meaning,
                    model.expand(value.meaning),
                    lead,
                    value.text,
                )


# ---------------------------------------------------------------------------
# The digest
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Digest:
    """One pinned ontology digest, read and indexed."""

    #: The name ``pinned:`` gives it.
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
    #: The title of each of the ontology's modules, by its id.
    modules: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )
    #: What the ontology's keepers answered to the terms data asked for
    #: (``requests``, since termloom 0.14), as the file holds each.
    requests: tuple[Mapping[str, Any], ...] = ()
    #: How the editor on that website opens something, by link relation, as
    #: the file has it (``links``, since termloom 0.14).
    links: Mapping[str, Any] = field(
        default_factory=lambda: MappingProxyType({})
    )
    #: The license its texts may be used under, as the file has it
    #: (``license``, since termloom 0.15).
    license: Mapping[str, Any] = field(
        default_factory=lambda: MappingProxyType({})
    )

    @classmethod
    def load(cls, name: str, path: pathlib.Path) -> Digest:
        """Read a digest, refusing a format this module does not know."""
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            msg = f"no such digest: {path} (pinned as {name})"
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
            modules=MappingProxyType(
                {
                    str(m["id"]): str(m.get("title") or m["id"])
                    for m in ontology.get("modules") or []
                    if isinstance(m, dict) and "id" in m
                }
            ),
            requests=tuple(
                r for r in raw.get("requests") or [] if isinstance(r, dict)
            ),
            links=MappingProxyType(dict(ontology.get("links") or {})),
            license=MappingProxyType(dict(ontology.get("license") or {})),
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
    """Read every digest ``vocabulary:`` pins, in the order it names them."""
    if not settings.ontologies:
        msg = (
            f"{settings.where}: no vocabulary is pinned; add one under "
            "vocabulary:, as in pinned: {acme: meaning/acme-1.4.0.digest.json}"
        )
        raise BindError(msg)
    return tuple(Digest.load(n, p) for n, p in settings.ontologies.items())


@dataclass(frozen=True)
class Pinned:
    """Every digest ``vocabulary:`` pins, read as one ontology, for the rules.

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
        """Read the pinned digests, or ``None`` when none is pinned."""
        if not settings.ontologies:
            return None
        found = digests(settings)
        namespaces = []
        for written in settings.standard:
            namespace = _namespace(found, written)
            if namespace is None:
                msg = (
                    f"{settings.where}: standard: names {written!r}, "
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

    def codes_of(self, iri: str) -> dict[str, set[str]]:
        """Collect the codes below a term, or in a group, by code system."""
        out: dict[str, set[str]] = {}
        group = self.kind(iri) == "group"
        for term in self.members(iri) if group else self.below(iri):
            found = self.find(term)
            for one in found[1].get("notations", []) if found else ():
                held = out.setdefault(one.get("system") or "", set())
                held.add(str(one["code"]))
        return out

    def held_system(self, iri: str, codes: AbstractSet[str]) -> str | None:
        """Tell which code system these codes of a term are in, if any."""
        known = self.codes_of(iri)
        if len(known) == 1:
            return next(iter(known)) or None
        return self.code_system(iri, codes)

    def code_system(self, iri: str, codes: AbstractSet[str]) -> str | None:
        """Tell which code system a list of a term is in, by its codes.

        A term may have a code in each of several: the warehouse system's,
        and a customs authority's. The one that holds most of the list is
        meant; ``None`` when there is one system only, or no telling.
        """
        known = self.codes_of(iri)
        fits = sorted((len(held & codes), name) for name, held in known.items())
        if len(fits) < 2 or fits[-1][0] == fits[-2][0]:  # noqa: PLR2004
            return None
        return fits[-1][1] or None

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
    """Resolve one ``standard:`` entry to a namespace IRI."""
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
        named = sorted(digest.curie(s) for s in by_system if s)
        names = ", ".join(
            [*named, *(["no system"] if None in by_system else [])]
        )
        msg = (
            f"{wanted.name}: the terms {_where(digest, wanted.term)} "
            f"{wanted.term} have codes in "
            f"{len(by_system)} systems ({names}); choose one, as in "
            f"--system {named[0]}"
        )
        raise BindError(msg)
    return next(iter(by_system), None)


def _where(digest: Digest, term: str) -> str:
    """Say where a list's terms are: in a group, or below a term."""
    return "in" if (digest.expand(term) or "") in digest.groups else "below"


# ---------------------------------------------------------------------------
# The generated schema
# ---------------------------------------------------------------------------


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
