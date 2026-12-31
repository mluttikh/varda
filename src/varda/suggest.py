"""``varda bind suggest``: propose bindings for what the model leaves unbound.

The first tier of the link proposer: deterministic, offline, and with a
reason for every proposal. It reads the model and the pinned digests,
and for each table and column that names nothing yet (and
gave no reason not to), looks for what it means:

- **A foreign key** joining a table whose rows are a class: the ontology's
  relationship from this table's class to that one. ``carrier_key`` in a
  table of Shipments, joining the Carriers, is *has carrier*.
- **Names**, read as words (``total_gross_weight_kg`` is *total gross weight*,
  the unit left out): a table whose name is a class's is that class
  (``means:``); one whose name is a term's, a synonym's or a search-only
  name's (``searchNames``: misspellings and other words people search with) is
  about that term; a table of ``… type`` lists kinds of a
  term. A column whose name is a property's holds that property
  checked against the property's domain and its kind of value.
  A name with more in it than the ontology's — *total* gross weight, inventory
  *snapshot* — is a close match (``means: {close: …}``). A yes or no is never
  close to a term: *is customer* is no customer. After the name come the title
  and the other names, which say in words what ``wdg_tns`` leaves out.
- **What every table has**: a natural key of one column is the row's identifier
  (``dcterms:identifier``), a ``…_name`` its label (``rdfs:label``), a
  ``…_description`` its description (``dcterms:description``).
- **Code lists**: an enum whose values are the codes (``skos:notation``) of
  the terms below one term is that term's code list, which ``varda bind
  enums`` writes from the ontology.

It proposes only what it can name a reason for, and no retired entity: a
draft is proposed, and the reason says it is one, but an approved entity
that fits as well wins. A name that fits two things equally is left, for
the data team (or the second, AI tier) to decide. Nothing is written until
asked, by :mod:`varda.project.binding`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from . import bind, relation
from .snapshot import Column, ColumnRole, Table

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from .snapshot import Model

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
#: A column's kind of value, by its type and the XSD datatype, to tell a
#: number from a date: a property of dates is not a column of decimals.
VALUE_KINDS = {
    "number": {
        "integer", "decimal", "float", "double", "int", "long", "short",
        "bigint",
        "nonnegativeinteger", "positiveinteger", "unsignedint", "byte",
    },
    "date": {
        "date", "datetime", "datetimestamp", "timestamptz", "time", "gyear",
    },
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
    iri: str
    #: How the model file would write it: a CURIE where a prefix fits.
    written: str
    #: ``"Carrier" (acmeo:Carrier)``.
    label: str
    why: str
    #: Whether it is only close to what the table or column is.
    close: bool = False
    #: Whether it answers what the table or column asked for.
    answer: bool = False

    @property
    def means(self) -> str:
        """The line to write: ``means: acmeo:x``."""
        term = f"{{close: {self.written}}}" if self.close else self.written
        return f"means: {term}"


@dataclass(frozen=True)
class CodeList:
    """An enum that is a term's code list, to write with ``bind enums``."""

    enum: str
    #: The first column holding it, as findings name it.
    where: str
    term: str
    #: The term as a file would name it: a CURIE.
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
    #: What the vocabulary's keepers said no to: where, and why.
    declined: tuple[tuple[str, str], ...] = ()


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


def _without_unit(column: Column, found: tuple[str, ...]) -> tuple[str, ...]:
    """Leave out the column's own unit, where its UCUM code ends the name.

    ``speed_km_h`` with the code ``km/h`` is a speed. The label would not do:
    with the unit *count*, ``order_count`` would be an order. UCUM has such
    words in braces, as they are no units.
    """
    unit = column.unit_of_measure
    code = unit.ucum_code if unit is not None else None
    plain = re.sub(r"\{[^}]*\}|[^A-Za-z0-9]", "", code or "").lower()
    if not re.search("[a-z]", plain):
        return found
    for start in range(len(found) - 1, 0, -1):
        ending = "".join(word for word in found[start:] if word != "per")
        if ending == plain:
            rest = found[:start]
            return rest[:-1] if len(rest) > 1 and rest[-1] == "per" else rest
    return found


def _column_words(column: Column, text: str = "") -> tuple[str, ...]:
    """Read a column's name as words, without a key word or unit at the end.

    Or ``text``, another name it goes by.
    """
    found = words(text or column.name)
    measured = _without_unit(column, found)
    if measured != found:
        found = measured
    elif len(found) > 1 and found[-1] in UNIT_WORDS:
        found = found[:-1]
    if (
        column.role == ColumnRole.FOREIGN_KEY
        and len(found) > 1
        and found[-1] in KEY_WORDS
    ):
        found = found[:-1]
    return found


def _called(
    element: Table | Column,
) -> list[tuple[tuple[str, ...], str]]:
    """List what a table or column is called, as words, and which name it is.

    Its own name first: a title only counts where the name says nothing.
    """

    def read(text: str = "") -> tuple[str, ...]:
        if isinstance(element, Column):
            return _column_words(element, text)
        return words(text) if text else _subject(element)

    out = [(read(), "its name")]
    given = [(element.title, "its title")]
    given += [(alias, "its other name") for alias in element.aliases]
    for text, what in given:
        name = read(text) if text else ()
        if name and name not in [n for n, _ in out]:
            out.append((name, what))
    return out


def _kinds(entity: Entity) -> list[str | None]:
    """List the kinds of value a property has, ``None`` for an unknown one."""
    return [_value_kind(r) for r in entity.raw.get("range") or []]


def _fits(column: Column, entity: Entity) -> bool:
    """Say whether a column can hold a property's kind of value."""
    mine = _value_kind(column.range) if column.range else None
    theirs = _kinds(entity)
    return mine is None or not theirs or mine in theirs or None in theirs


def _part_of_a_key(column: Column) -> bool:
    """Say whether a column identifies a row only together with others."""
    keys = [k.business for k in column.table.unique_keys]
    grain = column.table.grain_columns
    if column.role == ColumnRole.DEGENERATE_DIMENSION:
        keys.append(grain)
    return (column,) not in keys and any(column in k for k in keys)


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
        #: Each table's term, where it is about one and not a class.
        self.terms: dict[str, str] = {}

    def suggestion(
        self,
        table: Table,
        column: Column | None,
        entity: Entity,
        why: str,
        *,
        close: bool = False,
    ) -> Suggestion:
        """Make a proposal for a table, or for one of its columns."""
        where = table.name if column is None else f"{table.name}.{column.name}"
        return Suggestion(
            where,
            table.name,
            None if column is None else column.name,
            entity.iri,
            _written(self.model, entity.iri),
            entity.label,
            why,
            close,
        )

    # -- tables --------------------------------------------------------------

    def table(self, table: Table) -> Suggestion | None:
        """Propose what a table's rows are, or what it is about."""
        found = self.table_by_name(table)
        if found is not None:
            return found
        for called, what in _called(table):
            close = self.close(called, ["class", "term"], tail=GRAIN_WORDS)
            if close is None:
                continue
            entity, name = close
            extra = " ".join(w for w in called if w not in name)
            whose = (
                f"a search-only name of the {entity.kind} {entity.name}"
                if name in entity.search_only
                else f"the {entity.kind}'s"
            )
            why = (
                f"{what} has {whose}, {' '.join(name)}, and more: "
                f"{extra}{entity.note}"
            )
            return self.suggestion(table, None, entity, why, close=True)
        return None

    def table_by_name(self, table: Table) -> Suggestion | None:
        """Propose what a table is by its name: a class, a term, its kinds."""
        for name, what in _called(table):
            said = " ".join(name)
            cls = one(self.index.named(name, ["class"]))
            if cls is not None:
                why = f"{what} is the class's: {said}{cls.note}"
                return self.suggestion(table, None, cls, why)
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
                        f"{what} is the term {term.name}'s, which the "
                        f"class {modelled.name} models{modelled.note}"
                    )
                    return self.suggestion(table, None, modelled, why)
                if name in term.search_only:
                    why = (
                        f"{what} is a search-only name of the term "
                        f"{term.name}: {said}{term.note}"
                    )
                else:
                    why = f"{what} is the term's: {said}{term.note}"
                return self.suggestion(table, None, term, why)
        subject = _subject(table)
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
                return self.suggestion(table, None, term, why)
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
        for thing in relation.holders(self.model, column):
            # About what determines it, before the row itself.
            other = (thing.kind, False)
            found = (
                self.foreign_key(table, column, other)
                if column.role == ColumnRole.FOREIGN_KEY
                else self.by_name(table, column, other)
            )
            if found is not None and not found.close:
                return found
        if column.role == ColumnRole.FOREIGN_KEY:
            return self.foreign_key(table, column, cls) or self.term_by_name(
                table, column
            )
        named = self.by_name(table, column, cls)
        if named is not None and not named.close:
            return named
        return (
            self.term_by_name(table, column)
            or named
            or self.standard(table, column)
            or self.close_term(table, column)
        )

    def says_no_more(
        self, table: Table | None, name: tuple[str, ...], term: Entity
    ) -> bool:
        """Say whether a column's term is what a table is about already."""
        if table is None:
            return False
        about = self.terms.get(table.name)
        cls = self.classes.get(table.name)
        return (
            name == _subject(table)
            or term.iri == about
            or (cls is not None and cls[0] in term.raw.get("classes", []))
        )

    def term_by_name(self, table: Table, column: Column) -> Suggestion | None:
        """Propose the term a column's name is.

        A vocabulary need not have properties: many start as a list of terms,
        and *arrival delay* says as much there. Not the term that the table is
        about, or the one a foreign key joins: *carrier* there says no more
        than the join does. A column of codes is bound through its codes.
        """
        if column.enum is not None:
            return None
        subject = _subject(table)
        names: list[tuple[tuple[str, ...], str]] = []
        for name, what in _called(column):
            names.append((name, what))
            bare = _strip(name, subject)
            if bare == name:  # duration, of a disruption
                names.append(((*subject, *name), f"{what}, after the table's,"))
            elif len(bare) > 1 or bare[0] not in GENERIC:
                names.append((bare, what))
        joined = column.references.target if column.references else None
        for n, lead in names:
            term = one(self.index.named(n, ["term"]))
            if term is None or any(
                self.says_no_more(t, n, term) for t in (table, joined)
            ):
                continue
            said = " ".join(n)
            why = (
                f"{lead} is a search-only name of the term {term.name}: "
                if n in term.search_only
                else f"{lead} is the term's: "
            )
            return self.suggestion(
                table, column, term, f"{why}{said}{term.note}"
            )
        return None

    def close_term(self, table: Table, column: Column) -> Suggestion | None:
        """Propose the term a column's name ends with: *planned arrival*.

        Not for a yes or no: whether there is an alarm is close to no alarm.
        """
        if column.enum is not None or column.range == "boolean":
            return None
        for name, what in _called(column):
            found = self.close(name, ["term"])
            if found is None or self.says_no_more(table, found[1], found[0]):
                continue
            entity, part = found
            whose = (
                f"a search-only name of the term {entity.name}"
                if part in entity.search_only
                else "the term's"
            )
            extra = " ".join(w for w in name if w not in part)
            why = (
                f"{what} has {whose}, {' '.join(part)}, and more: "
                f"{extra}{entity.note}"
            )
            return self.suggestion(table, column, entity, why, close=True)
        return None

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
        names = [name for name, _ in _called(column)]
        if len(fits) > 1:  # several fit: the one whose name is the column's
            fits = [
                e
                for e in fits
                if any(
                    n in names or (n[0] in VERB_WORDS and n[1:] in names)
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
        return self.suggestion(table, column, chosen, why)

    def by_name(
        self, table: Table, column: Column, cls: tuple[str, bool] | None
    ) -> Suggestion | None:
        """Propose the property a column's name is, or has in it."""
        names = []
        for name, what in _called(column):
            names.append((name, what))
            bare = _strip(name, _subject(table))
            if bare != name:
                names.append((bare, what))
        kinds = ["datatype", "property"]
        above = self.index.classes_of(cls[0]) if cls else frozenset()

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

        for n, what in names:
            entity = one(
                [e for e in self.index.named(n, kinds) if _fits(column, e)]
            )
            if entity is None:
                continue
            off = domain(entity)
            if off is None:
                said = " ".join(n)
                why = f"{what} is the property's: {said}{entity.note}"
                return self.suggestion(table, column, entity, why)
            why = f"{what} is the property's, but {off}{entity.note}"
            return self.suggestion(table, column, entity, why, close=True)
        return self.close_property(table, column)

    def close_property(self, table: Table, column: Column) -> Suggestion | None:
        """Propose the property a column's name ends with.

        For a yes or no only one that is a yes or no as well: whether there
        is a weight is close to no weight.
        """
        for name, what in _called(column):
            found = self.close(name, ["datatype", "property"])
            if found is None or not _fits(column, found[0]):
                continue
            entity, part = found
            if column.range == "boolean" and "boolean" not in _kinds(entity):
                continue
            extra = " ".join(w for w in name if w not in part)
            why = (
                f"{what} has the property's, {' '.join(part)}, and more: "
                f"{extra}{entity.note}"
            )
            return self.suggestion(table, column, entity, why, close=True)
        return None

    def standard(self, table: Table, column: Column) -> Suggestion | None:
        """Propose the identifier, label or description every table has."""
        if column.enum is not None:
            return None  # a column of codes is bound through its codes
        name = _column_words(column)
        bare = _strip(name, _subject(table))
        own = bare != name or len(name) == 1
        named = own and bare == ("name",)
        alone = not _part_of_a_key(column)
        if column.role == ColumnRole.NATURAL_KEY and not named and alone:
            iri, why = (
                IDENTIFIER,
                "the table's natural key: what identifies a row",
            )
        elif (
            column.role == ColumnRole.DEGENERATE_DIMENSION
            and own
            and alone
            and bare[-1:] in (("number",), ("code",), ("id",))
        ):
            iri, why = (
                IDENTIFIER,
                f"the {' '.join(_subject(table))}'s own {bare[-1]}",
            )
        elif named and column.role in (
            ColumnRole.ATTRIBUTE,
            ColumnRole.NATURAL_KEY,
        ):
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
        return self.suggestion(table, column, entity, why)

    # -- code lists ----------------------------------------------------------

    def code_lists(self) -> list[CodeList]:
        """Find the enums whose values are the codes below one term."""
        lists: dict[tuple[str, str], set[str]] = {}  # by term and code system
        for entity in self.index.entities.values():
            if entity.kind != "term":
                continue
            for below in self.index.pinned.below(entity.iri):
                found = self.index.entities.get(below)  # live: drafts too
                for n in found.raw.get("notations", []) if found else ():
                    key = (entity.iri, n.get("system") or "")
                    lists.setdefault(key, set()).add(str(n["code"]))
        out = []
        for enum, column in bind.code_lists(self.model):
            if enum.uri is not None or any(v.meaning for v in enum.values):
                continue
            values = {v.text for v in enum.values}
            fits = [
                (len(c), *key)
                for key, c in lists.items()
                if len(values) > 1 and values <= c
            ]
            if not fits:
                continue
            fits.sort()
            if len(fits) > 1 and fits[0][0] == fits[1][0]:
                continue  # two lists fit as well: the data team decides
            n, iri, _ = fits[0]
            entity = self.index.entities[iri]
            shown = ", ".join(sorted(values)[:SHOWN_VALUES]) + (
                ", …" if len(values) > SHOWN_VALUES else ""
            )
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

    # -- answers -------------------------------------------------------------

    def answers(self) -> tuple[list[Suggestion], list[tuple[str, str]]]:
        """Propose what was asked for and is there now; list what is not."""
        found: list[Suggestion] = []
        declined: list[tuple[str, str]] = []
        for answer in bind.answers(self.model):
            element = answer.element
            asked = bind.request(element)
            if answer.iri is None:
                declined.append((str(element), answer.why))
                continue
            entity = self.index.entities.get(answer.iri)
            if entity is None:  # a group of terms: no kind to propose
                continue
            column = element if isinstance(element, Column) else None
            table = element if isinstance(element, Table) else element.table
            why = f"it is the answer to what you asked for: {asked}"
            offer = self.suggestion(table, column, entity, why + entity.note)
            found.append(replace(offer, answer=True))
            if column is None and entity.kind == "class":
                self.classes[table.name] = (entity.iri, True)
        return found, declined

    # -- all -----------------------------------------------------------------

    def bound(self) -> None:
        """Note what each table that means something is about."""
        for table in self.model.tables:
            iri = self.model.expand(table.uri) if table.uri else None
            if iri and not relation.meant(self.model, table):
                self.classes[table.name] = (iri, False)
                if self.index.pinned.kind(iri) == "term":
                    self.terms[table.name] = iri

    def about(self, proposal: Suggestion) -> None:
        """Note what a table is about, once that is proposed."""
        if self.index.pinned.kind(proposal.iri) == "class":
            self.classes[proposal.table] = (proposal.iri, True)
        elif not proposal.close:
            self.terms[proposal.table] = proposal.iri

    def plan(self) -> Plan:
        """Propose for every table and column asked, tables first."""
        self.bound()
        tables = [
            t
            for t in self.model.tables
            if not t.is_imported and t.unbound is None
        ]
        found, declined = self.answers()
        left: list[str] = []
        for table in tables:
            if bind.table_bound(table):
                continue
            proposal = self.table(table)
            if proposal is None:
                left.append(table.name)
                continue
            found.append(proposal)
            self.about(proposal)
        ends = {
            str(end)
            for t in tables
            if (linked := relation.of(self.model, t))
            for end in linked.columns
        }  # the table's own meaning says what these are
        for column in (
            c
            for t in tables
            for c in t.columns
            if _asked(c) and str(c) not in ends
        ):
            proposal = self.column(column.table, column)
            if proposal is not None:
                found.append(proposal)
            elif column.enum is None:  # one of codes: see code_lists
                left.append(str(column))
        order = {t.name: i for i, t in enumerate(self.model.tables)}
        found.sort(key=lambda s: (order.get(s.table, 0), s.column is not None))
        return Plan(
            tuple(found),
            tuple(self.code_lists()),
            tuple(left),
            tuple(declined),
        )


def _asked(column: Column) -> bool:
    """Say whether a column wants a proposal: asked, unbound, no reason."""
    return (
        column.role not in bind.MACHINERY
        and column.table.unbound is None
        and column.unbound is None
        and not column.means_from
        and not bind.column_bound(column)
    )


def plan(model: Model) -> Plan:
    """Work out what to propose for a model bound to pinned digests."""
    pinned = model.registry.pinned
    if pinned is None:
        return Plan((), (), ())
    return Proposer(model, pinned).plan()
