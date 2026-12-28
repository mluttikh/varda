"""Following the vocabulary: what ``varda bind`` does with table files.

What a digest says, and what replaces a retired term, is worked out in
:mod:`varda.bind`, :mod:`varda.pin`, :mod:`varda.fix` and
:mod:`varda.suggest`. Here is what that does to the files: a term is written
after ``means:``, and a code list is a file of its own. A code list that means
a term holds the codes the vocabulary has below that term.
"""

from __future__ import annotations

import pathlib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from varda import bind, fix, pin
from varda.bind import BindError

from . import (
    changes,
    checks,
    editor,
    fields,
    merge,
    packages,
    reader,
    source,
)

if TYPE_CHECKING:
    from varda.suggest import Suggestion

    from .reader import Project
    from .source import Path


# ---------------------------------------------------------------------------
# Where a term is written
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Use:
    """One term in one file, after ``means:``."""

    file: str
    path: Path
    written: str
    #: The term in full, or ``None`` when nobody declares its prefix.
    iri: str | None
    #: The file, the line and the column, as every finding names it.
    where: str


def uses(project: Project) -> Iterator[Use]:
    """Find every term this project's own files name, drafts included."""
    for rel, doc in (*project.tables.items(), *project.codes.items()):
        for at, inside, written in _terms(doc.data):
            iri = project.model.expand(written)
            where = str(checks.place(project, rel, at))
            yield Use(rel, (*at, *inside), written, iri, where)


def _terms(data: Mapping[str, Any]) -> Iterator[tuple[Path, Path, str]]:
    """Walk the terms of one file: its ``means:``, where in it, and the term."""
    places: list[tuple[Path, Any]] = [((), data)]
    for section in editor.ENTRIES:
        found = data.get(section)
        if isinstance(found, Mapping):
            places += [((section, str(n)), d) for n, d in found.items()]
    for at, held in places:
        means = held.get("means") if isinstance(held, Mapping) else None
        here = (*at, "means")
        if isinstance(means, str):
            yield here, (), means
        if not isinstance(means, Mapping):
            continue
        for grade in ("is", *fields.GRADES):
            value = means.get(grade)
            if isinstance(value, str):
                yield here, (grade,), value
            elif isinstance(value, list):
                for i, one in enumerate(value):
                    yield here, (grade, str(i)), str(one)


# ---------------------------------------------------------------------------
# What a command does
# ---------------------------------------------------------------------------


@dataclass
class Done:
    """What changes in the files, and what there is to say about it."""

    #: Each file that gets another text.
    texts: dict[str, str] = field(default_factory=dict)
    said: list[str] = field(default_factory=list)
    #: What somebody has to decide.
    left: list[str] = field(default_factory=list)
    #: Codes with another name than their term, which somebody may have chosen.
    named: list[str] = field(default_factory=list)
    #: Codes that went, which loaded rows can still hold.
    gone: list[str] = field(default_factory=list)

    def write(self, root: pathlib.Path) -> None:
        """Write the files."""
        changes.Change(texts=self.texts).write(root)


def _pinned(project: Project) -> bind.Pinned:
    found = project.registry.pinned
    if found is None:
        msg = (
            "no vocabulary is pinned; `varda bind pull NAME FILE` pins one, "
            "from the digest termloom publishes"
        )
        raise BindError(msg)
    return found


def follow(project: Project, *, replaced: bool) -> Done:
    """Write what the vocabulary calls a retired term now: ``bind fix``."""
    pinned = _pinned(project)
    edits: dict[str, dict[Path, str]] = {}
    out = Done()
    for use in uses(project):
        if use.iri is None:
            continue
        found = fix.successor(pinned, use.iri, replaced=replaced)
        if isinstance(found, str):
            out.left.append(f"{use.where}: {use.written} {found}")
        elif found is not None:
            new = fix.written(project.model, use.written, found[0])
            edits.setdefault(use.file, {})[use.path] = new
            out.said.append(f"{use.where}: {use.written} -> {new} ({found[1]})")
    for rel, edit in edits.items():
        doc = project.tables.get(rel) or project.codes[rel]
        out.texts[rel] = source.edit(doc.text, edit)
    for origin, other in project.shared.projects.items():
        if any(
            use.iri and fix.successor(pinned, use.iri, replaced=True)
            for use in uses(other)
        ):
            out.left.append(
                f"{origin} uses retired terms too: "
                + (
                    "run `varda bind fix` where the package is made"
                    if origin.startswith(packages.PACKAGE)
                    else f"run `varda bind fix {other.root}`"
                )
            )
    return out


def propose(project: Project, chosen: Sequence[Suggestion]) -> Done:
    """Write proposals after ``means:`` in the files they are about."""
    out = Done()
    wanted: dict[str, dict[str, Any]] = {}
    for one in chosen:
        table = project.model.table(one.table)
        column = table.column(one.column) if table and one.column else None
        path = project.path_of(column) if column else ()
        if table is None or (one.column and not path):
            out.left.append(f"{one.where}: {one.means}")
            continue
        rel = project.files[table.name]
        if rel not in wanted:
            # As written: what its folder says for it isn't in its own file.
            text = project.tables[rel].text
            wanted[rel] = source.parse(project.root / rel, text).data
        data = wanted[rel]
        _put(data, path, {"close": one.written} if one.close else one.written)
        out.said.append(one.where)
    for rel, data in wanted.items():
        out.texts[rel] = editor.rewritten(project.tables[rel].text, data)
    return out


def _put(data: dict[str, Any], path: Path, term: Any) -> None:
    """Give a table, or a column of it, a meaning."""
    if not path:
        data["means"] = term
        return
    section, name = path
    entries = dict(data[section])
    details = entries[name]
    if not isinstance(details, Mapping):
        short = editor.ENTRIES[section]
        details = {} if details is None else {short: details}
    entries[name] = {**details, "means": term}
    data[section] = entries


# ---------------------------------------------------------------------------
# Code lists
# ---------------------------------------------------------------------------


@dataclass
class _Synced:
    """A code list as the vocabulary has it, beside how it was."""

    values: dict[str, Any]
    said: list[str] = field(default_factory=list)
    #: What is in the file and not in the vocabulary. Never taken away.
    left: list[str] = field(default_factory=list)
    named: list[str] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)


def codes(
    project: Project,
    term: str | None = None,
    *,
    name: str | None = None,
    system: str | None = None,
) -> Done:
    """Bring the code lists up to date: ``bind enums``.

    Every list of this project that means a term, or only the one that
    ``term`` is for, which is made if it isn't there.
    """
    out = Done()
    if term is not None:
        rel, text, data = _listed(project, term, name, system)
        _bring(project, rel, text, data, out, system=system)
        return out
    pinned = _pinned(project)
    for rel, doc in project.codes.items():
        iri = _term_of(project, doc.data)
        # Most lists only say what they are about: nobody keeps codes there.
        if iri is not None and pinned.codes_of(iri):
            _bring(project, rel, doc.text, doc.data, out)
    return out


def _bring(  # noqa: PLR0913 — one file, and what to do with it
    project: Project,
    rel: str,
    text: str,
    data: Mapping[str, Any],
    out: Done,
    *,
    system: str | None = None,
    was: Mapping[str, str] | None = None,
) -> None:
    """Bring one code list up to date, and say what that took.

    ``was`` has the names that the codes' terms had. A code that still has
    that name follows the term to its new one.
    """
    try:
        found = _synced(project, data, system, was)
    except BindError as exc:
        if system is not None or not text:
            raise
        out.left.append(str(exc))
        return
    label = str(data["codes"])
    out.said += [f"{label}: {line}" for line in found.said]
    out.left += [f"{label}: {line}" for line in found.left]
    out.named += [f"{label}: {line}" for line in found.named]
    out.gone += [f"{label} {code}" for code in found.gone]
    new = editor.rewritten(text, {**data, "values": found.values})
    if new != text:
        out.texts[rel] = new


def _term_of(project: Project, data: Mapping[str, Any]) -> str | None:
    """Say which term, or group of terms, a code list has the codes of."""
    pinned = project.registry.pinned
    written = data.get("means")
    iri = project.model.expand(written) if isinstance(written, str) else None
    if pinned is None or iri is None:
        return None
    return iri if pinned.kind(iri) in {"term", "group"} else None


def _names(project: Project, data: Mapping[str, Any]) -> dict[str, str]:
    """Give the name that the vocabulary has for each code of a list."""
    iri = _term_of(project, data) or ""
    pinned = _pinned(project)
    system = pinned.code_system(iri, _codes_in(data))
    wanted = bind.CodeList(str(data["codes"]), pinned.curie(iri), system)
    found = bind.resolve(pinned.digests, wanted).codes
    return {c.code: c.name for c in found}


def _synced(
    project: Project,
    data: Mapping[str, Any],
    system: str | None = None,
    was: Mapping[str, str] | None = None,
) -> _Synced:
    """Work out a code list from its term; keep what people wrote in it."""
    pinned = _pinned(project)
    iri = _term_of(project, data) or ""
    held = data.get("values")
    had: dict[str, Any] = dict(held) if isinstance(held, Mapping) else {}
    label = str(data["codes"])
    wanted = bind.CodeList(
        label, pinned.curie(iri), system or pinned.code_system(iri, set(had))
    )
    given = {c.code: c for c in bind.resolve(pinned.digests, wanted).codes}
    out = _Synced({})
    names = list(had)
    before = -1
    for code, found in given.items():
        term = pinned.curie(found.term)
        if code not in had:
            # Beside its neighbours, as the vocabulary has them.
            names.insert(before + 1, code)
            had[code] = {"title": found.name, "means": term}
            out.said.append(f"+ {code} {found.name}")
        else:
            had[code] = _meaning(project, code, had[code], term, out)
            title = _title_of(had[code])
            if title is not None and title != found.name:
                if was and title == was.get(code):
                    had[code] = {**had[code], "title": found.name}
                    out.said.append(f"{code} is now called {found.name}")
                else:
                    out.named.append(
                        f"{code} is {title} here, and {found.name} there"
                    )
        before = names.index(code)
    for code in names:
        meant = _means_of(had[code])
        full = project.model.expand(meant) if meant else None
        entity = pinned.find(full) if full else None
        status = entity[1].get("status") if entity else None
        if code in given:
            out.values[code] = had[code]
        elif status in bind.RETIRED:
            out.said.append(f"- {code}, as {meant} is {status}")
            out.gone.append(code)
        else:
            out.values[code] = had[code]
            out.left.append(
                f"{code} is not a code of {wanted.term} in the vocabulary"
            )
    return out


def _title_of(details: Any) -> str | None:
    title = details.get("title") if isinstance(details, Mapping) else None
    return title if isinstance(title, str) else None


def _means_of(details: Any) -> str | None:
    term = details.get("means") if isinstance(details, Mapping) else None
    return term if isinstance(term, str) else None


def _meaning(
    project: Project, code: str, details: Any, term: str, out: _Synced
) -> Any:
    """Give a code that is there its term, unless somebody chose another."""
    if not isinstance(details, Mapping):
        details = {} if details is None else {"title": details}
    pinned = _pinned(project)
    old = _means_of(details)
    if old is None and details.get("means") is not None:
        return details  # how it relates is somebody's own judgement
    iri = project.model.expand(old) if old else None
    if old is not None and iri == project.model.expand(term):
        return details
    found = pinned.find(iri) if iri else None
    if old is None or (found and found[1].get("status") in bind.RETIRED):
        out.said.append(f"{code} means {term}")
        return {**details, "means": term}
    out.left.append(f"{code} means {old}, and is the code of {term}")
    return details


def _codes_in(data: Mapping[str, Any]) -> set[str]:
    held = data.get("values")
    return set(held) if isinstance(held, Mapping) else set()


_File = tuple[str, str, dict[str, Any]]


def _lists_of(project: Project, iri: str, system: str | None) -> list[_File]:
    """Find the code lists of a term: all, or those in one code system."""
    pinned = _pinned(project)
    asked = project.model.expand(system) if system else None
    return [
        (rel, doc.text, doc.data)
        for rel, doc in project.codes.items()
        if _term_of(project, doc.data) == iri
        and (
            asked is None
            or pinned.held_system(iri, _codes_in(doc.data)) in {None, asked}
        )
    ]


def _only(
    lists: Sequence[_File], curie: str, name: str | None, systems: int
) -> _File:
    """Give the one code list of a term, or say what to choose.

    A term has one list for each code system: a second list of the same
    codes would only drift away from the first.
    """
    rel, _, data = lists[0]
    if name is not None:
        msg = f"{data['codes']} is the code list of {curie} already, in {rel}"
        if systems > len(lists):
            msg += "; for its codes in another code system, add --system"
        raise BindError(msg)
    if len(lists) > 1:
        names = ", ".join(str(one["codes"]) for _, _, one in lists)
        msg = (
            f"{curie} has {len(lists)} code lists ({names}); choose one with "
            "--name"
        )
        raise BindError(msg)
    return lists[0]


def _listed(
    project: Project, term: str, name: str | None, system: str | None
) -> _File:
    """Find the code list for a term, or start one: its file, text and data."""
    pinned = _pinned(project)
    iri = project.model.expand(term) or term
    curie = pinned.curie(iri)
    wanted = bind.CodeList(name or term, curie, system)
    for rel, doc in project.codes.items():
        if name == str(doc.data.get("codes")):
            if doc.data.get("means") and _term_of(project, doc.data) != iri:
                msg = f"{name} means another term; change {rel} first"
                raise BindError(msg)
            return rel, doc.text, {**doc.data, "means": curie}
    lists = _lists_of(project, iri, system)
    if lists:
        return _only(lists, curie, name, len(pinned.codes_of(iri)))
    found = bind.resolve(pinned.digests, wanted)
    name = name or bind.enum_name(found.title)
    if name is None:
        msg = f"{term}: its name makes no name for a list; give one with --name"
        raise BindError(msg)
    try:
        changes.free(project, "", "codes", name)
    except changes.ChangeError as exc:
        msg = f"{exc}; give another name with --name"
        if any(
            doc.data.get("codes") == name and not doc.data.get("means")
            for doc in project.codes.values()
        ):
            msg += f", or add the terms to that list with --name {name}"
        raise BindError(msg) from None
    rel = f"codes/{reader.snake(name)}.yaml"
    if (project.root / rel).exists():
        msg = f"there already is a file {rel}; give another name with --name"
        raise BindError(msg)
    entity = found.digest.thing(found.term) or {}
    said = found.digest.text(entity.get("definition"))
    data = {"codes": name, "description": said, "means": curie, "values": {}}
    return rel, "", {k: v for k, v in data.items() if v != ""}


# ---------------------------------------------------------------------------
# Another release
# ---------------------------------------------------------------------------


def pull(
    root: pathlib.Path, name: str, where: str, *, replace: bool = False
) -> tuple[pin.Pulled, Done]:
    """Pin another release, and keep the code lists that were up to date so.

    A list that differed from the vocabulary before is left as it is, since
    somebody may have had a reason. So is a code's name that isn't the one its
    term had.
    """
    project = reader.load(root)
    vocabulary = project.settings.data.get("vocabulary") or {}
    own = vocabulary.get("pinned") or {}
    settings = project.registry.bind
    if name not in own and settings and name in settings.ontologies:
        origin = next(
            o
            for o, other in project.shared.projects.items()
            if other.registry.bind and name in other.registry.bind.ontologies
        )
        msg = f"{name} is pinned in {origin}, so pull it there, for all"
        raise BindError(msg)
    exact = pathlib.Path(where).is_file() or "://" in where
    if not exact and name not in (vocabulary.get("releases") or {}):
        msg = (
            f"{where} is not a file, nor a URL, and varda.yaml doesn't say "
            f"where the releases of {name} are; add to vocabulary:  "
            f"releases: {{{name}: 'github:OWNER/REPO'}}"
        )
        raise BindError(msg)
    fresh = {
        rel: _names(project, doc.data)
        for rel, doc in project.codes.items()
        if _term_of(project, doc.data) and _is_fresh(project, doc.data)
    }
    pulled = pin.pull(
        project.registry.config, name, where, _in_yaml, replace=replace
    )
    out = Done()
    if pulled.unchanged:
        return pulled, out
    now = reader.load(root)
    for rel, doc in now.codes.items():
        if rel in fresh:
            _bring(now, rel, doc.text, doc.data, out, was=fresh[rel])
    out.write(root)
    return pulled, out


def _is_fresh(project: Project, data: Mapping[str, Any]) -> bool:
    try:
        found = _synced(project, data)
    except BindError:
        return False
    return not found.said and not found.left


def _in_yaml(text: str, name: str, relative: str) -> str:
    """Point ``vocabulary: pinned:`` at a digest, for :func:`varda.pin.pull`."""
    data = source.parse(pathlib.Path(), text).data
    vocabulary = data.get("vocabulary") or {}
    pinned = {**(vocabulary.get("pinned") or {}), name: relative}
    return merge.replace(text, "vocabulary", {**vocabulary, "pinned": pinned})


def renamed(project: Project, digest: bind.Digest) -> bool:
    """Whether the files name a term by an identifier it no longer has."""
    things = (digest.thing(use.iri) for use in uses(project) if use.iri)
    return any(thing is not None and thing.get("renamed") for thing in things)


def answered(project: Project, name: str) -> Iterator[str]:
    """Say which requests of these files a pinned vocabulary has answered."""
    for one in bind.answers(project.model):
        if one.digest.name != name:
            continue
        if one.iri is None:
            yield f"{one.element}: no: {one.why}"
        else:
            term = project.model.registry.pinned
            label = term.label(one.iri) if term else one.iri
            yield f"{one.element}: {label}"


def moved(project: Project, pulled: pin.Pulled) -> Iterator[str]:
    """Say what a release changed about the terms the files name."""
    if pulled.old is None:
        return
    for use in uses(project):
        if use.iri is None:
            continue
        for phrase in pin.what_changed(
            pulled.new,
            pulled.old.thing(use.iri),
            pulled.new.thing(use.iri),
        ):
            yield f"{use.where}: {use.written} {phrase}"
