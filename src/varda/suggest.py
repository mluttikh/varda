"""``varda bind suggest``: propose bindings for what the model leaves unbound.

The first tier of the link proposer: deterministic, offline, and with a
reason for every proposal. It reads the model and the ontology digests
``[bind]`` pins, and for each table and column that names nothing yet (and
gave no reason not to, with ``varda:unbound``), looks for what it means:

- **A foreign key** joining a table whose rows are a class: the ontology's
  relationship from this table's class to that one. ``carrier_key`` in a
  table of Shipments, joining the Carriers, is *has carrier*.
- **Names**, read as words (``total_gross_weight_kg`` is *total gross weight*,
  the unit left out): a table whose name is a class's is that class
  (``class_uri``); one whose name is a term's, a synonym's or a search-only
  name's (``searchNames``: misspellings and other words people search with) is
  about that term (``exact_mappings``); a table of ``… type`` lists kinds of a
  term. A column whose name is a property's holds that property
  (``slot_uri``), checked against the property's domain and its kind of value.
  A name with more in it than the ontology's — *total* gross weight, inventory
  *snapshot* — is a close match (``close_mappings``).
- **What every table has**: a natural key is the row's identifier
  (``dcterms:identifier``), a ``…_name`` its label (``rdfs:label``), a
  ``…_description`` its description (``dcterms:description``).
- **Code lists**: an enum whose values are the codes (``skos:notation``) of
  the terms below one term is that term's code list, which ``varda bind
  enums`` writes from the ontology.

It proposes only what it can name a reason for, and no retired entity: a
draft is proposed, and the reason says it is one, but an approved entity
that fits as well wins. A name that fits two things equally is left, for
the data team (or the second, AI tier) to decide. Nothing is written
until asked: ``--apply`` writes every proposal, ``--accept`` the ones
named. The model file is edited as text, a line added per binding, so its
comments and layout stay; each edit is read back, and one that doesn't
parse as intended is not written.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import yaml

from . import bind
from .snapshot import ColumnRole

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from .snapshot import Column, Model, Table

RDFS = "http://www.w3.org/2000/01/rdf-schema#"
DCTERMS = "http://purl.org/dc/terms/"
LABEL = f"{RDFS}label"
IDENTIFIER = f"{DCTERMS}identifier"
DESCRIPTION = f"{DCTERMS}description"
XSD = "http://www.w3.org/2001/XMLSchema#"

#: The shortest word a plural *s* is taken off: *gas* stays.
STEM_MIN = 4
#: How many of an enum's values a reason shows.
SHOWN_VALUES = 5
#: Words a table's name starts with that say what part it plays, not what
#: it is about: ``DimCarrier`` is about carriers.
TABLE_WORDS = frozenset({"dim", "dimension", "fct", "fact", "bridge", "brg"})
#: Words a key column's name ends with: ``carrier_key`` holds a carrier.
KEY_WORDS = frozenset({"key", "id", "sk", "fk", "ref"})
#: Units a column's name may end with: ``gross_weight_kg`` is a gross weight.
UNIT_WORDS = frozenset(
    {
        "kg", "g", "mg", "t", "lb", "lbs", "m", "cm", "mm", "km", "m2", "m3",
        "l", "ml", "pct", "percent", "eur", "usd", "gbp", "s", "sec", "secs",
        "min", "mins", "h", "hr", "hrs", "hours", "days",
    }
)  # fmt: skip
#: Words that say a table lists kinds of something: a ``shipping unit
#: type`` table's rows are the kinds of shipping unit.
KIND_WORDS = frozenset({"type", "kind", "category", "class"})
#: Words a fact table's name ends with that say how it records something,
#: not what: an ``inventory snapshot`` table is about inventory.
GRAIN_WORDS = frozenset(
    {
        "snapshot", "event", "history", "log", "line", "transaction",
        "balance", "summary", "daily", "weekly", "monthly", "detail",
        "movement", "status",
    }
)  # fmt: skip
#: Words a relationship's name starts with that a column's name leaves out:
#: ``carrier_key`` is *has carrier*.
VERB_WORDS = frozenset({"has", "is", "uses", "contains", "in", "of", "for"})
#: Names too general to be what a column means just because it has the word
#: in it: a property called *code* is not every ``…_code``.
GENERIC = frozenset(
    {
        "code", "number", "name", "id", "type", "date", "value", "amount",
        "count", "description", "label", "identifier", "status", "key",
        "time", "flag", "text",
    }
)  # fmt: skip
#: A column's kind of value, by LinkML type and XSD datatype, to tell a
#: number from a date: a property of dates is not a column of decimals.
VALUE_KINDS = {
    "number": {
        "integer", "decimal", "float", "double", "int", "long", "short",
        "nonnegativeinteger", "positiveinteger", "unsignedint", "byte",
    },
    "date": {"date", "datetime", "datetimestamp", "time", "gyear"},
    "text": {"string", "normalizedstring", "token", "anyuri"},
    "boolean": {"boolean"},
}  # fmt: skip


@dataclass(frozen=True)
class Suggestion:
    """One binding to write, and why."""

    #: ``DimCarrier`` or ``FctShipment.carrier_key``, as findings name it.
    where: str
    table: str
    #: ``None`` for a table.
    column: str | None
    #: ``class_uri``, ``slot_uri``, ``exact_mappings`` or ``close_mappings``.
    slot: str
    iri: str
    #: How the model file would write it: a CURIE where a prefix fits.
    written: str
    #: ``"Carrier" (acmeo:Carrier)``.
    label: str
    why: str

    @property
    def said(self) -> str:
        """Name the binding as a line of output: ``slot_uri acmeo:x``."""
        return f"{self.slot} {self.written}"


@dataclass(frozen=True)
class CodeList:
    """An enum that is a term's code list, to write with ``bind enums``."""

    enum: str
    #: The first column holding it, as findings name it.
    where: str
    term: str
    #: The term as ``[bind.enums]`` would name it: a CURIE.
    written: str
    label: str
    why: str

    @property
    def command(self) -> str:
        """Give the command that writes it."""
        return f"varda bind enums {self.written} --name {self.enum}"


@dataclass(frozen=True)
class Plan:
    """What ``suggest`` proposes, and what it looked at and left."""

    found: tuple[Suggestion, ...]
    code_lists: tuple[CodeList, ...]
    #: Tables and columns asked for a binding that nothing was found for.
    left: tuple[str, ...]


# ---------------------------------------------------------------------------
# Names as words
# ---------------------------------------------------------------------------


def _stem(word: str) -> str:
    """Fold a plural: *shipments* is *shipment*, *address* stays."""
    if len(word) >= STEM_MIN and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def words(text: str) -> tuple[str, ...]:
    """Read a name as its words, lower case: ``FctShipment`` is two."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    return tuple(
        _stem(w) for w in re.split(r"[^A-Za-z0-9]+", text.lower()) if w
    )


def _within(part: Sequence[str], whole: Sequence[str]) -> bool:
    """Say whether ``part`` stands in ``whole`` as a run of words."""
    n = len(part)
    return 0 < n <= len(whole) and any(
        tuple(whole[i : i + n]) == tuple(part)
        for i in range(len(whole) - n + 1)
    )


def _strip(found: tuple[str, ...], lead: tuple[str, ...]) -> tuple[str, ...]:
    """Drop ``lead`` from the start of ``found`` when more follows."""
    n = len(lead)
    if n and len(found) > n and found[:n] == lead:
        return found[n:]
    return found


def _value_kind(name: str) -> str | None:
    local = re.split(r"[#/:]", name)[-1].lower()
    return next((k for k, v in VALUE_KINDS.items() if local in v), None)


# ---------------------------------------------------------------------------
# The ontology, indexed by name
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Entity:
    """A live entity of a pinned digest, with the names it goes by."""

    iri: str
    kind: str
    raw: Mapping[str, Any]
    #: The words of its name, its synonyms, its search-only names and its
    #: IRI's local name.
    names: tuple[tuple[str, ...], ...]
    label: str
    #: Its name in the digest's language, for a reason.
    name: str = ""
    draft: bool = False
    #: Those of ``names`` that are only search-only names: found by, but
    #: no name of its own, so a reason says so.
    search_only: frozenset[tuple[str, ...]] = frozenset()

    @property
    def note(self) -> str:
        """What a reason adds for a draft."""
        return "; it is still a draft in the ontology" if self.draft else ""


def one(found: Sequence[Entity]) -> Entity | None:
    """Pick the one entity that fits, or the one approved among them."""
    if len(found) == 1:
        return found[0]
    approved = [e for e in found if not e.draft]
    return approved[0] if len(approved) == 1 else None


class Index:
    """The live entities of the pinned digests, by the words of a name."""

    def __init__(self, pinned: bind.Pinned) -> None:
        """Index every live entity of the pinned digests by its names."""
        self.pinned = pinned
        self.entities: dict[str, Entity] = {}
        self.by_name: dict[tuple[str, ...], list[Entity]] = {}
        for digest in pinned.digests:
            for iri, raw in digest.entities.items():
                status = raw.get("status", "approved")
                if iri in self.entities or status in bind.RETIRED:
                    continue
                kind = str(raw.get("kind"))
                names = [words(digest.text(raw.get("name")))]
                other = raw.get("otherNames") or {}
                names += [words(n) for n in other.get(digest.language, [])]
                if kind != "term":  # hasCarrier: its IRI is a name too
                    names.append(words(re.split(r"[#/]", iri)[-1]))
                hidden = raw.get("searchNames") or {}  # termloom 0.5
                only = [
                    w
                    for w in (words(n) for n in hidden.get(digest.language, []))
                    if w and w not in names
                ]
                search_only = frozenset(only)
                found = tuple(dict.fromkeys([*(n for n in names if n), *only]))
                entity = Entity(
                    iri,
                    kind,
                    raw,
                    found,
                    pinned.label(iri),
                    digest.text(raw.get("name")) or digest.curie(iri),
                    status == "draft",
                    search_only,
                )
                self.entities[iri] = entity
                for name in found:
                    self.by_name.setdefault(name, []).append(entity)

    def named(
        self, name: tuple[str, ...], kinds: Iterable[str]
    ) -> list[Entity]:
        """Find the entities of these kinds one of whose names is ``name``."""
        wanted = set(kinds)
        return [e for e in self.by_name.get(name, []) if e.kind in wanted]

    def within(
        self, name: tuple[str, ...], kinds: Iterable[str]
    ) -> list[tuple[Entity, tuple[str, ...]]]:
        """Find the entities with a name standing in ``name``, and that name.

        Only names of two words or more, or of one word that is no general
        word like *code*: those say something on their own.
        """
        wanted = set(kinds)
        out = []
        for entity in self.entities.values():
            if entity.kind not in wanted:
                continue
            fits = [
                n
                for n in entity.names
                if n != name
                and _within(n, name)
                and (len(n) > 1 or n[0] not in GENERIC)
            ]
            if fits:
                out.append((entity, max(fits, key=len)))
        return out

    def name(self, iri: str) -> str:
        """Name an entity for a reason: *Carrier*."""
        found = self.entities.get(iri)
        return found.name if found else self.pinned.curie(iri)

    def classes_of(self, iri: str | None) -> frozenset[str]:
        """Collect a class and every class above it; none for no class."""
        return self.pinned.above(iri) if iri else frozenset()


# ---------------------------------------------------------------------------
# Proposing
# ---------------------------------------------------------------------------


def _subject(table: Table) -> tuple[str, ...]:
    """Read what a table is about as words: ``DimCarrier`` is *carrier*."""
    found = words(table.name)
    while len(found) > 1 and found[0] in TABLE_WORDS:
        found = found[1:]
    return found


def _column_words(column: Column) -> tuple[str, ...]:
    """Read a column's name as words, without a key word or unit at the end."""
    found = words(column.name)
    if len(found) > 1 and found[-1] in UNIT_WORDS:
        found = found[:-1]
    if (
        column.role == ColumnRole.FOREIGN_KEY
        and len(found) > 1
        and found[-1] in KEY_WORDS
    ):
        found = found[:-1]
    return found


def _written(model: Model, iri: str) -> str:
    """Write an IRI as the model would: a CURIE where a prefix fits."""
    best = ""
    for name, namespace in model.prefixes.items():
        if iri.startswith(namespace) and len(namespace) > len(
            model.prefixes.get(best, "")
        ):
            best = name
    return f"{best}:{iri[len(model.prefixes[best]) :]}" if best else iri


class Proposer:
    """Works out the proposals for one model."""

    def __init__(self, model: Model, pinned: bind.Pinned) -> None:
        """Start on a model, with the digests it is bound to."""
        self.model = model
        self.index = Index(pinned)
        #: Each table's class: the one it binds, or the one proposed for it.
        self.classes: dict[str, tuple[str, bool]] = {}

    def suggestion(
        self,
        table: Table,
        column: Column | None,
        slot: str,
        entity: Entity,
        why: str,
    ) -> Suggestion:
        """Make a proposal for a table, or for one of its columns."""
        where = table.name if column is None else f"{table.name}.{column.name}"
        return Suggestion(
            where,
            table.name,
            None if column is None else column.name,
            slot,
            entity.iri,
            _written(self.model, entity.iri),
            entity.label,
            why,
        )

    # -- tables --------------------------------------------------------------

    def table(self, table: Table) -> Suggestion | None:
        """Propose what a table's rows are, or what it is about."""
        subject = _subject(table)
        found = self.table_by_name(table, subject)
        if found is not None:
            return found
        close = self.close(subject, ["class", "term"], tail=GRAIN_WORDS)
        if close is None:
            return None
        entity, name = close
        extra = " ".join(w for w in subject if w not in name)
        whose = (
            f"a search-only name of the {entity.kind} {entity.name}"
            if name in entity.search_only
            else f"the {entity.kind}'s"
        )
        why = (
            f"its name has {whose}, {' '.join(name)}, and more: "
            f"{extra}{entity.note}"
        )
        return self.suggestion(table, None, "close_mappings", entity, why)

    def table_by_name(
        self, table: Table, subject: tuple[str, ...]
    ) -> Suggestion | None:
        """Propose what a table is by its name: a class, a term, its kinds."""
        names = [
            subject,
            *(words(n) for n in (table.title, *table.aliases) if n),
        ]
        for name in names:
            said = " ".join(name)
            cls = one(self.index.named(name, ["class"]))
            if cls is not None:
                why = f"its name is the class's: {said}{cls.note}"
                return self.suggestion(table, None, "class_uri", cls, why)
            term = one(self.index.named(name, ["term"]))
            if term is not None:
                modelled = one(
                    [
                        self.index.entities[c]
                        for c in term.raw.get("classes", [])
                        if c in self.index.entities
                    ]
                )
                if modelled is not None:
                    why = (
                        f"its name is the term {term.name}'s, which the "
                        f"class {modelled.name} models{modelled.note}"
                    )
                    return self.suggestion(
                        table, None, "class_uri", modelled, why
                    )
                if name in term.search_only:
                    why = (
                        f"its name is a search-only name of the term "
                        f"{term.name}: {said}{term.note}"
                    )
                else:
                    why = f"its name is the term's: {said}{term.note}"
                return self.suggestion(table, None, "exact_mappings", term, why)
        if len(subject) > 1 and subject[-1] in KIND_WORDS:
            kinds = " ".join(subject[:-1])
            term = one(
                [
                    t
                    for t in self.index.named(subject[:-1], ["term"])
                    if self.index.pinned.below(t.iri)
                ]
            )
            if term is not None:
                n = len(self.index.pinned.below(term.iri))
                why = (
                    f"its rows are kinds of {kinds}, and the term has {n} "
                    f"below it{term.note}"
                )
                return self.suggestion(table, None, "exact_mappings", term, why)
        return None

    def close(
        self,
        name: tuple[str, ...],
        kinds: Sequence[str],
        tail: frozenset[str] = frozenset(),
    ) -> tuple[Entity, tuple[str, ...]] | None:
        """Find the entity whose name stands in ``name`` with more around.

        Only where the entity's name is the head of ``name`` (*gross weight*
        in *total gross weight*), or what follows it is in ``tail``
        (*inventory* in *inventory snapshot*): *shipment* in *shipment unit*
        names something else, a unit. The longest such name; a class before a
        term; an approved entity before a draft.
        """
        found = []
        for entity, part in self.index.within(name, kinds):
            n = len(part)
            ends = [
                i + n
                for i in range(len(name) - n + 1)
                if name[i : i + n] == part
            ]
            if any(e == len(name) or set(name[e:]) <= tail for e in ends):
                found.append((entity, part))
        if not found:
            return None
        longest = max(len(p) for _, p in found)
        best = [f for f in found if len(f[1]) == longest]
        for pick in (
            [f for f in best if f[0].kind == "class"],
            best,
        ):
            chosen = one([e for e, _ in pick])
            if chosen is not None:
                return next(f for f in pick if f[0] is chosen)
        return None

    # -- columns -------------------------------------------------------------

    def column(self, table: Table, column: Column) -> Suggestion | None:
        """Propose what a column holds."""
        cls = self.classes.get(table.name)
        if column.role == ColumnRole.FOREIGN_KEY:
            return self.foreign_key(table, column, cls)
        return self.by_name(table, column, cls) or self.standard(table, column)

    def foreign_key(
        self, table: Table, column: Column, cls: tuple[str, bool] | None
    ) -> Suggestion | None:
        """Propose the relationship a foreign key's join follows."""
        target = column.references.target if column.references else None
        joined = self.classes.get(target.name) if target is not None else None
        if target is None or joined is None or cls is None:
            return None
        above, joined_above = (
            self.index.classes_of(cls[0]),
            self.index.classes_of(joined[0]),
        )
        fits = []
        for entity in self.index.entities.values():
            if entity.kind not in ("object", "property"):
                continue
            domain = entity.raw.get("domain") or []
            range_ = entity.raw.get("range") or []
            if not range_ or (domain and not set(domain) & above):
                continue
            if any(
                r in joined_above or joined[0] in self.index.classes_of(r)
                for r in range_
            ):
                fits.append(entity)
        name = _column_words(column)
        if len(fits) > 1:  # several fit: the one whose name is the column's
            fits = [
                e
                for e in fits
                if any(
                    n == name or (n[0] in VERB_WORDS and n[1:] == name)
                    for n in e.names
                )
            ]
        chosen = one(fits)
        if chosen is None:
            return None
        why = (
            f"joins {target.name}, whose rows are {self.index.name(joined[0])}"
            + (" (proposed above)" if joined[1] else "")
            + f"; {chosen.name} goes from {self.index.name(cls[0])} to "
            + " or ".join(self.index.name(r) for r in chosen.raw["range"])
            + chosen.note
        )
        return self.suggestion(table, column, "slot_uri", chosen, why)

    def by_name(
        self, table: Table, column: Column, cls: tuple[str, bool] | None
    ) -> Suggestion | None:
        """Propose the property a column's name is, or has in it."""
        name = _column_words(column)
        names = [name]
        bare = _strip(name, _subject(table))
        if bare != name:
            names.append(bare)
        kinds = ["datatype", "property"]
        above = self.index.classes_of(cls[0]) if cls else frozenset()
        mine = _value_kind(column.range) if column.range else None

        def fit(entity: Entity) -> bool:
            theirs = [_value_kind(r) for r in entity.raw.get("range") or []]
            return (
                mine is None or not theirs or mine in theirs or None in theirs
            )

        def domain(entity: Entity) -> str | None:
            """Why its domain doesn't fit, or ``None`` when it does."""
            dom = entity.raw.get("domain") or []
            if cls is None or not dom or set(dom) & above:
                return None
            names = " or ".join(self.index.name(d) for d in dom)
            return (
                f"its domain is {names}, and this table's rows are "
                f"{self.index.name(cls[0])}"
            )

        for n in names:
            entity = one([e for e in self.index.named(n, kinds) if fit(e)])
            if entity is None:
                continue
            off = domain(entity)
            if off is None:
                said = " ".join(n)
                why = f"its name is the property's: {said}{entity.note}"
                return self.suggestion(table, column, "slot_uri", entity, why)
            why = f"its name is the property's, but {off}{entity.note}"
            return self.suggestion(table, column, "close_mappings", entity, why)
        found = self.close(name, kinds)
        if found is None or not fit(found[0]):
            return None
        entity, part = found
        extra = " ".join(w for w in name if w not in part)
        why = (
            f"its name has the property's, {' '.join(part)}, and more: "
            f"{extra}{entity.note}"
        )
        return self.suggestion(table, column, "close_mappings", entity, why)

    def standard(self, table: Table, column: Column) -> Suggestion | None:
        """Propose the identifier, label or description every table has."""
        if column.enum is not None:
            return None  # a column of codes is bound through its codes
        name = _column_words(column)
        bare = _strip(name, _subject(table))
        own = bare != name or len(name) == 1
        if column.role == ColumnRole.NATURAL_KEY:
            iri, why = (
                IDENTIFIER,
                "the table's natural key: what identifies a row",
            )
        elif (
            column.role == ColumnRole.DEGENERATE_DIMENSION
            and own
            and bare[-1:] in (("number",), ("code",), ("id",))
        ):
            iri, why = (
                IDENTIFIER,
                f"the {' '.join(_subject(table))}'s own {bare[-1]}",
            )
        elif column.role == ColumnRole.ATTRIBUTE and own and bare == ("name",):
            iri, why = LABEL, f"the {' '.join(_subject(table))}'s name"
        elif (
            column.role == ColumnRole.ATTRIBUTE
            and own
            and bare == ("description",)
        ):
            iri, why = (
                DESCRIPTION,
                f"the {' '.join(_subject(table))}'s description",
            )
        else:
            return None
        entity = self.index.entities.get(iri)
        if entity is None:
            if not self.index.pinned.is_standard(iri):
                return None  # neither in a digest nor bound without one
            entity = Entity(
                iri, "datatype", {}, (), self.index.pinned.curie(iri)
            )
        return self.suggestion(table, column, "slot_uri", entity, why)

    # -- code lists ----------------------------------------------------------

    def code_lists(self, settings: bind.Settings | None) -> list[CodeList]:
        """Find the enums whose values are the codes below one term."""
        listed = (
            {c.name for c in settings.enums} if settings is not None else set()
        )
        lists: dict[str, set[str]] = {}
        for entity in self.index.entities.values():
            if entity.kind != "term":
                continue
            codes: set[str] = set()
            for below in self.index.pinned.below(entity.iri):
                found = self.index.entities.get(below)  # live: drafts too
                if found is not None:
                    codes |= {
                        str(n["code"]) for n in found.raw.get("notations", [])
                    }
            if codes:
                lists[entity.iri] = codes
        out = []
        for enum, column in bind.code_lists(self.model):
            if (
                enum.name in listed
                or enum.uri is not None
                or any(v.meaning for v in enum.values)
            ):
                continue
            values = {v.text for v in enum.values}
            fits = [
                (len(c), iri)
                for iri, c in lists.items()
                if len(values) > 1 and values <= c
            ]
            if not fits:
                continue
            fits.sort()
            if len(fits) > 1 and fits[0][0] == fits[1][0]:
                continue  # two lists fit as well: the data team decides
            iri = fits[0][1]
            entity = self.index.entities[iri]
            shown = ", ".join(sorted(values)[:SHOWN_VALUES]) + (
                ", …" if len(values) > SHOWN_VALUES else ""
            )
            n = len(lists[iri])
            why = (
                f"its values ({shown}) are codes of the terms below "
                f"{entity.label}"
                + ("" if n == len(values) else f", which has {n}")
            )
            out.append(
                CodeList(
                    enum.name,
                    str(column),
                    iri,
                    self.index.pinned.curie(iri),
                    entity.label,
                    why,
                )
            )
        return out

    # -- all -----------------------------------------------------------------

    def plan(self, settings: bind.Settings | None) -> Plan:
        """Propose for every table and column asked, tables first."""
        for table in self.model.tables:
            iri = self.model.expand(table.uri) if table.uri else None
            if iri:
                self.classes[table.name] = (iri, False)
        tables = [
            t
            for t in self.model.tables
            if not t.is_imported and t.unbound is None
        ]
        found: list[Suggestion] = []
        left: list[str] = []
        for table in tables:
            if bind.table_bound(table):
                continue
            proposal = self.table(table)
            if proposal is None:
                left.append(table.name)
                continue
            found.append(proposal)
            if proposal.slot == "class_uri":
                self.classes[table.name] = (proposal.iri, True)
        for column in (c for t in tables for c in t.columns if _asked(c)):
            proposal = self.column(column.table, column)
            if proposal is not None:
                found.append(proposal)
            elif column.enum is None:  # one of codes: see code_lists
                left.append(str(column))
        order = {t.name: i for i, t in enumerate(self.model.tables)}
        found.sort(key=lambda s: (order.get(s.table, 0), s.column is not None))
        return Plan(tuple(found), tuple(self.code_lists(settings)), tuple(left))


def _asked(column: Column) -> bool:
    """Say whether a column wants a proposal: asked, unbound, no reason."""
    return (
        bind.column_asked(column)
        and column.unbound is None
        and not bind.column_bound(column)
    )


def plan(model: Model, settings: bind.Settings | None) -> Plan:
    """Work out what to propose for a model bound to pinned digests."""
    pinned = model.registry.pinned
    if pinned is None:
        return Plan((), (), ())
    return Proposer(model, pinned).plan(settings)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

_KEY = re.compile(r"(\s*)([A-Za-z_][\w:.-]*)\s*:(.*)")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _content(line: str) -> bool:
    """Say whether a line holds YAML, not only a comment or nothing."""
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def _end(lines: Sequence[str], start: int) -> int:
    """Find the line after the block whose key is on line ``start``."""
    indent = _indent(lines[start])
    for i in range(start + 1, len(lines)):
        if _content(lines[i]) and _indent(lines[i]) <= indent:
            return i
    return len(lines)


def _children(lines: Sequence[str], start: int) -> Iterator[tuple[int, str]]:
    """List each key right inside the block on line ``start``, and its line."""
    end = _end(lines, start)
    inner = next(
        (_indent(x) for x in lines[start + 1 : end] if _content(x)), None
    )
    if inner is None:
        return
    for i in range(start + 1, end):
        match = _KEY.fullmatch(lines[i].rstrip("\n"))
        if match and _content(lines[i]) and len(match.group(1)) == inner:
            yield i, match.group(2)


def _find(lines: Sequence[str], start: int, key: str) -> int | None:
    """Find the line of ``key`` right inside the block on line ``start``.

    Only a key that opens a block of its own (nothing after the colon but a
    comment): an inline mapping, ``x: {range: y}``, can't take a line.
    """
    for i, name in _children(lines, start):
        if name == key:
            rest = _KEY.fullmatch(lines[i].rstrip("\n"))
            tail = rest.group(3).strip() if rest else ""
            return i if not tail or tail.startswith("#") else None
    return None


def _top(lines: Sequence[str], key: str) -> int | None:
    for i, line in enumerate(lines):
        match = _KEY.fullmatch(line.rstrip("\n"))
        if match and not match.group(1) and match.group(2) == key:
            tail = match.group(3).strip()
            return i if not tail or tail.startswith("#") else None
    return None


def _insert(text: str, suggestion: Suggestion) -> str | None:
    """Add a suggestion's line to the model file's text, or ``None``."""
    lines = text.splitlines(keepends=True)
    at = _top(lines, "classes")
    at = _find(lines, at, suggestion.table) if at is not None else None
    if at is not None and suggestion.column is not None:
        at = _find(lines, at, "attributes")
        at = _find(lines, at, suggestion.column) if at is not None else None
    if at is None:
        return None
    keys = list(_children(lines, at))
    if not keys:
        return None
    if any(name == suggestion.slot for _, name in keys):
        return None
    after = at + 1
    for i, name in keys:  # after a title, description or aliases at the top
        if name not in ("title", "description", "aliases"):
            break
        after = _end(lines, i)
    indent = " " * _indent(lines[keys[0][0]])
    value = (
        suggestion.written
        if suggestion.slot.endswith("_uri")
        else f"[{suggestion.written}]"
    )
    newline = "\r\n" if lines[at].endswith("\r\n") else "\n"
    lines.insert(after, f"{indent}{suggestion.slot}: {value}{newline}")
    return "".join(lines)


def _placed(data: Any, suggestion: Suggestion) -> Any:
    """Read back, from the parsed file, what a suggestion's slot holds."""
    try:
        element = data["classes"][suggestion.table]
        if suggestion.column is not None:
            element = element["attributes"][suggestion.column]
        return element.get(suggestion.slot)
    except (KeyError, TypeError, AttributeError):
        return None


def _without(data: Any, suggestion: Suggestion) -> Any:
    element = data["classes"][suggestion.table]
    if suggestion.column is not None:
        element = element["attributes"][suggestion.column]
    element.pop(suggestion.slot, None)
    return data


def apply(
    text: str, suggestions: Iterable[Suggestion]
) -> tuple[str, tuple[Suggestion, ...], tuple[Suggestion, ...]]:
    """Write suggestions into a model file's text.

    Returns the text, the suggestions written, and those that could not be:
    an element written in another file, as an inline mapping, or one whose
    edit would not read back as exactly that one binding added.
    """
    written: list[Suggestion] = []
    left: list[Suggestion] = []
    before = yaml.safe_load(text)
    for suggestion in suggestions:
        edited = _insert(text, suggestion)
        if edited is None:
            left.append(suggestion)
            continue
        try:
            data = yaml.safe_load(edited)
        except yaml.YAMLError:
            left.append(suggestion)
            continue
        want = (
            suggestion.written
            if suggestion.slot.endswith("_uri")
            else [suggestion.written]
        )
        if (
            _placed(data, suggestion) != want
            or _without(data, suggestion) != before
        ):
            left.append(suggestion)
            continue
        text, before = edited, yaml.safe_load(edited)
        written.append(suggestion)
    return text, tuple(written), tuple(left)
