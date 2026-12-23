"""Findings about table files: what is wrong, where, and in plain words.

Two halves. The rules here are the ones only this format needs: whether the
files say what a table file can say, and whether the example rows agree with
the table. The engine's own rules run as they always do, and :func:`reword`
gives their findings a file and a line, and words the file uses.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from varda.ext import Extension, Finding, Issue, RuleSet
from varda.snapshot import (
    Column,
    ColumnRole,
    Element,
    Enumeration,
    Hierarchy,
    PermissibleValue,
    Place,
    Table,
    UniqueKey,
)

from . import fields

if TYPE_CHECKING:
    from varda.snapshot import Model

    from .reader import Project
    from .source import Path, Problem

RULES = RuleSet(tag="P")


def _label(path: Path) -> str:
    """Name a place in a file the way a reader would."""
    if path and path[0] in fields.SECTIONS:
        path = path[1:]
    return ".".join(path)


def place(project: Project, rel: str, path: Path, line: int = 0) -> Place:
    """Point at a place in one of the files, another project's included."""
    origin, doc = project.shared.files.get(rel, (None, None))
    if doc is not None:
        line = line or doc.line(path)
        return Place(rel, line, path, _label(path), origin)
    if not line:
        docs = {
            **project.tables,
            **project.codes,
            **project.described,
            project.settings.path.name: project.settings,
        }
        doc = docs.get(rel)
        line = doc.line(path) if doc is not None else 1
    return Place(file=rel, line=line, path=path, label=_label(path))


def _in_use(model: Model) -> dict[str, list[Problem]]:
    """Find what is wrong in other projects with what this model uses.

    With its tables and code lists, and with the files that hold for all of
    them. Not with a draft: using one is this project's mistake.
    """
    project = model.project
    if project is None:
        return {}
    shared = project.shared
    used = [shared.tables[t.name] for t in model.tables if t.is_imported]
    used += [shared.codes[e.name] for e in model.enums if e.origin]
    files = {lent.shown for lent in used if not lent.is_draft}
    return {
        shown: found
        for origin, other in shared.projects.items()
        for rel, found in other.problems.items()
        if (shown := f"{origin}/{rel}") in files
        or (used and rel not in other.tables and rel not in other.codes)
    }


def _aside(model: Model) -> frozenset[str]:
    """List the drafts this model leaves out, which its rules leave alone.

    The form asks about the model with the drafts in it, to say of each what
    it would say of a finished table.
    """
    project = model.project
    if project is None or model is project.model:
        return frozenset()
    return project.drafts


def _problems(model: Model, severity: str) -> Iterator[Finding]:
    project = model.project
    if project is None:
        return
    aside = _aside(model)
    for rel, found in {**project.problems, **_in_use(model)}.items():
        if rel in aside:
            continue
        for problem in found:
            if problem.severity == severity:
                yield Finding(
                    place(project, rel, problem.path, problem.line),
                    problem.message,
                )


@RULES.rule("P001", "error", "The files say what a table file can say")
def p001(model: Model) -> Iterator[Finding]:
    """Flag a field nobody declared, a missing one, and a value it can't hold.

    Every field is declared in one language, varda's own and a project's, so
    this one rule covers a misspelled measure and a wrong cost center alike.
    What is missing is an error where ``requirements:`` calls it required.
    """
    yield from _problems(model, "error")


@RULES.rule("P002", "warning", "Nothing recommended is left out")
def p002(model: Model) -> Iterator[Finding]:
    """Flag what ``requirements:`` calls recommended and a file leaves out."""
    yield from _problems(model, "warning")


@RULES.rule("P003", "info", "What a draft still needs")
def p003(model: Model) -> Iterator[Finding]:
    """Name each draft, and what it needs before it can be finished.

    Never more than information: nothing is generated for a draft, so
    nothing in one can be wrong in the database.
    """
    project = model.project
    if project is None:
        return
    for rel in sorted(_aside(model)):
        yield Finding(
            place(project, rel, ("draft",)),
            "a draft, so nothing is generated for this table",
        )
        for problem in project.problems[rel]:
            yield Finding(
                place(project, rel, problem.path, problem.line),
                problem.message,
            )


@RULES.rule("P101", "warning", "Example rows differ where they must")
def p101(model: Model) -> Iterator[Finding]:
    """Flag two example rows with one natural key, or the same grain.

    One of the two is wrong, the rows or the grain, and a wrong grain found
    here is one no loaded table has to be rebuilt for.
    """
    for project, rel, data in _with_examples(model):
        kind = fields.kind_of(data)
        unique = data.get(
            "natural_key" if kind == "dimension" else "grain_columns"
        )
        names = unique if isinstance(unique, list) else [unique]
        seen: dict[tuple[str, ...], int] = {}
        for i, row in enumerate(data["examples"]):
            values = [row.get(n) for n in names]
            if None in values:
                continue
            found = tuple(map(str, values))
            if found in seen and data.get("scd_type") != fields.VERSIONED:
                same = " and ".join(str(n) for n in names)
                what = (
                    "the natural key"
                    if kind == "dimension"
                    else "all of the grain; what else tells them apart?"
                )
                yield Finding(
                    place(project, rel, ("examples", str(i))),
                    f"example rows {seen[found] + 1} and {i + 1} have the "
                    f"same {same}, which is {what}",
                )
            seen.setdefault(found, i)


@RULES.rule("P102", "warning", "Example values fit their columns")
def p102(model: Model) -> Iterator[Finding]:
    """Flag an example value the column could not hold."""
    for project, rel, data in _with_examples(model):
        table = model.table(str(data[fields.kind_of(data) or ""]))
        if table is None:
            continue
        for i, row in enumerate(data["examples"]):
            for name, value in row.items():
                column = table.column(name)
                problem = (
                    column and value is not None and _misfit(column, value)
                )
                if problem:
                    yield Finding(
                        place(project, rel, ("examples", str(i), str(name))),
                        f"{value} {problem}",
                    )


def _with_examples(
    model: Model,
) -> Iterator[tuple[Project, str, Mapping[str, Any]]]:
    project = model.project
    if project is None:
        return
    for rel, doc in project.tables.items():
        rows = doc.data.get("examples")
        if (
            rel not in _aside(model)
            and isinstance(rows, list)
            and all(isinstance(r, Mapping) for r in rows)
            and fields.kind_of(doc.data)
        ):
            yield project, rel, doc.data


_SHAPES = {
    "integer": (r"[-+]?\d+", "is not a whole number"),
    "decimal": (r"[-+]?\d+(\.\d+)?", "is not a number"),
    "date": (r"\d{4}-\d\d-\d\d", "is not a date; write it as 2026-03-31"),
    "boolean": (r"True|False", "is not true or false"),
}


def _misfit(column: Column, value: object) -> str:
    """Say why a column could not hold a value, or nothing."""
    if column.role == ColumnRole.FOREIGN_KEY:
        return ""  # an example names the member, not its key
    if column.enum is not None and str(value) not in column.enum.codes:
        codes = column.enum.codes
        return f"is not a code of {column.enum.name}: {', '.join(codes)}"
    pattern, said = _SHAPES.get(column.range, ("", ""))
    if pattern and not re.fullmatch(pattern, str(value)):
        return said
    if column.max_length is not None and len(str(value)) > column.max_length:
        return f"is longer than {column.max_length} characters"
    return ""


#: These checks, registered as any extension's are.
EXTENSION = Extension(
    name="table files", prefix="project", rules=RULES, rule_tag="P", origin=""
)


# ---------------------------------------------------------------------------
# The engine's findings, in this format's words
# ---------------------------------------------------------------------------

#: Rules whose subject the P rules already cover, in better words.
COVERED = frozenset(
    {
        *("V001", "V002", "V003", "V004", "V005", "V006", "V007"),
        *("V101", "V102", "V103", "V104", "V201", "V202", "V203", "V301"),
        *(
            "V302",
            "V303",
            "V402",
            "V403",
            "V410",
            "V501",
            "V502",
            "V601",
            "V604",
        ),
        *("V606", "V607", "V608", "V701", "V702", "V703", "V710", "V711"),
        *("V803", "V804", "V705", "V909"),
    }
)

#: What to say instead of the engine's message, by rule.
PLAIN = {
    "V204": "a measure cannot be part of the grain; use dimensions and "
    "degenerate dimensions",
    "V207": "this is part of the grain, so it is required",
    "V306": "say with alternate_keys: whether these are one key together or "
    "several",
    "V307": "a natural key is required",
    "V309": "a durable key is required",
    "V401": "a fact needs at least one dimension, or there is nothing to "
    "group and filter it by",
    "V404": "this references a fact; reference a dimension",
    "V405": "a bridge relates dimensions, and this one references none",
    "V406": "this references a bridge, which has no surrogate key; reference "
    "a dimension",
    "V408": "rows without this dimension drop out of every report that uses "
    'it; reference an "unknown" member instead of leaving it empty',
    "V409": "the dimension has no durable key; add durable_key: true to it",
    "V506": "nothing tells one version from another; add valid_from or "
    "version_number to version_columns",
    "V509": "a type 0 dimension never changes, so nothing has a previous value",
    "V602": "a level is in this hierarchy twice",
    "V603": "a hierarchy needs at least two levels, coarse to fine",
    "V704": "a dimension has no measures; make this an attribute",
    "V706": "a fact without measures; add one, or say fact_type: factless",
    "V707": "say how many digits to keep, as in decimal(18,2), or use a named "
    "type such as money",
    "V709": "first and last need one dimension to go by; name one, or take "
    "min, max or average",
    "V806": "the minimum is above the maximum",
    "V807": "only a number can have a minimum and a maximum",
}

#: The field a rule is about, so a finding stands beside it in the form and
#: points at its line in the file.
ABOUT = {
    **dict.fromkeys(
        (f"V9{n:02}" for n in (1, 2, 3, 4, 5, 6, 7, 9, 10)),
        "means",
    ),
    "V204": "grain_columns",
    "V401": "dimensions",
    "V706": "measures",
    "V707": "type",
    "V806": "minimum",
}

#: The engine's words, and this format's.
_WORDS = (
    (r"\b(class|slot|enum)_uri (?=\S+:)", ""),
    (r"\b(exact|close|related|narrow|broad)_mappings (?=\S+:)", ""),
    (r", or map the table to the term with exact_mappings", ""),
    (
        r"is a class, not a property; a column holds .*$",
        (
            "is a kind of thing; a dimension needs a relation and a column a "
            'property, such as "has carrier"'
        ),
    ),
    (r"\ban object property\b", "a relation"),
    (r"\ba datatype property\b", "a property"),
    (r"\ban annotation property\b", "a property"),
    (r"\ba class\b", "a kind of thing"),
    (r"; map the table to it with exact_mappings instead", ""),
    (r", or map the column to it with a mapping", ""),
    (r"the model declares no prefix (\S+)", r"nothing says what \1 stands for"),
    (
        (
            r"; if it is a standard vocabulary's, name that vocabulary under "
            r"\[bind\] standard"
        ),
        (
            "; if it is from a standard vocabulary, name that under "
            "vocabulary: standard: in varda.yaml"
        ),
    ),
    (r"the pinned digests", "the vocabularies in use"),
    (r"(the )?pinned ontology", "the vocabulary"),
    (r"\bontology\b", "vocabulary"),
    (r"varda:unbound \w+", "as having no meaning"),
    (r"varda:max_length", "the length"),
    (r"varda:previous_of", "previous_of"),
)


def reword(model: Model, issues: Iterable[Issue]) -> list[Issue]:
    """Give each finding a file and a line, and plain words."""
    project = model.project
    if project is None:
        return list(issues)
    broken = {
        (rel, problem.path)
        for rel, found in {**project.problems, **_in_use(model)}.items()
        for problem in found
        if problem.severity == "error"
    }
    # With a type nobody knows, its unit and digits cannot be judged yet.
    untyped = {(rel, path[:-1]) for rel, path in broken if "type" in path[-1:]}
    out: list[Issue] = []
    for issue in issues:
        if issue.code in COVERED:
            continue
        subject = issue.subject
        if isinstance(subject, Place):
            out.append(issue)
            continue
        at = locate(project, subject)
        if at is None or (at.file, at.path) in broken:
            continue  # already said, as what is wrong with the file
        if (at.file, at.path) in untyped and issue.code == "V707":
            continue
        about = ABOUT.get(issue.code)
        if about and isinstance(subject, (Table, Column)):
            at = place(project, at.file, (*at.path, about))
        message = _said(issue)
        if message:
            out.append(dataclasses.replace(issue, subject=at, message=message))
    return sorted(out, key=_order)


def _order(issue: Issue) -> tuple[bool, str, int, str]:
    at = issue.subject
    file, line = (at.file, at.line) if isinstance(at, Place) else ("", 0)
    return issue.severity != "error", file, line, issue.code


def _said(issue: Issue) -> str:
    if issue.code in PLAIN:
        return PLAIN[issue.code]
    message = issue.message
    for found, better in _WORDS:
        message = re.sub(found, better, message)
    return message


def locate(project: Project, subject: Element) -> Place | None:
    """Find where in the files an element of the model is written."""
    if isinstance(subject, Place):
        return subject
    if isinstance(subject, (Enumeration, PermissibleValue)):
        enum = subject if isinstance(subject, Enumeration) else subject.enum
        if enum.origin is not None:
            return place(project, project.shared.codes[enum.name].shown, ())
        for listed, doc in project.codes.items():
            if doc.data.get("codes") == enum.name:
                return place(project, listed, ())
        return None
    table = subject if isinstance(subject, Table) else subject.table
    lent = project.lent(table)
    rel = lent.shown if lent else project.files.get(table.name)
    if rel is None:
        return None
    path: Path = ()
    if isinstance(subject, Column):
        path = project.path_of(subject) or (subject.name,)
    elif isinstance(subject, Hierarchy):
        path = ("hierarchies", subject.name)
    elif isinstance(subject, UniqueKey):
        path = ("alternate_keys", subject.name)
    return place(project, rel, path)
