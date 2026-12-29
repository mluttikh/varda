"""Findings about table files: what is wrong, where, and in plain words.

Two halves. The rules here are the ones only this format needs: whether the
files say what a table file can say, and whether the example rows agree with
the table. The engine's own rules run as they always do, and :func:`placed`
gives their findings a file and a line, and words the file uses.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from varda.ext import Extension, Finding, Issue, RuleSet, Severity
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
    from varda.ext import Rule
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


@RULES.rule("P004", "warning", "An exemption still has something to skip")
def p004(model: Model) -> Iterator[Finding]:
    """Flag a ``skip:`` that skips nothing.

    Its rule finds nothing there any more, or there is no such rule, or it is
    one that can't be skipped. Left in, it would hide the next mistake, and
    its reason would be read as if it still held.

    An error can't be skipped, as the table contradicts itself or can't be
    generated. Neither can a field that is asked for: ``requirements:`` says
    that.
    """
    rules = {r.code: r for r in model.registry.rules}
    for project, rel, path, code in _exemptions(model):
        rule = rules.get(code)
        if rule is None:
            said = f"there is no rule {code}; varda rules lists them all"
        elif code in ASKING:
            said = f"{code} can't be skipped; requirements: says what is asked"
        elif not skippable(rule):
            said = f"{code} is an error, which can't be skipped for one table"
        else:
            continue  # whether it finds something, only the engine knows
        yield Finding(place(project, rel, (*path, "skip", code)), said)


#: The rules about what a file has to say, and about exemptions.
ASKING = frozenset({"P001", "P002", "P003", "P004"})


def skippable(rule: Rule) -> bool:
    """Say whether one table or column can be exempted from a rule."""
    return rule.severity != Severity.ERROR and rule.code not in ASKING


def _exemptions(model: Model) -> Iterator[tuple[Project, str, Path, str]]:
    """List what this project's own tables skip, and where."""
    project = model.project
    if project is None:
        return
    for table in model.tables:
        if table.is_imported or table.name not in project.files:
            continue
        for path, reasons in project.exemptions(table).items():
            for code in reasons:
                yield project, project.files[table.name], path, code


def exempted(
    model: Model, issues: Iterable[Issue], ran: Collection[str]
) -> tuple[list[Issue], list[Issue]]:
    """Take out what the files exempt, and name an exemption without use.

    ``issues`` have their places already, and ``ran`` are the codes of the
    rules that did: one that is skipped for the whole project says nothing
    of its exemptions.
    """
    said = _reasons(model)
    kept, out = [], []
    used: set[tuple[str, Path, str]] = set()
    for issue in issues:
        at = issue.subject
        # The nearest one: the column's own before its table's.
        found = isinstance(at, Place) and max(
            (
                one
                for one in said.get((at.file, issue.code), ())
                if at.path[: len(one[0])] == one[0]
            ),
            key=lambda one: len(one[0]),
            default=None,
        )
        if found and isinstance(at, Place):
            used.add((at.file, found[0], issue.code))
            out.append(dataclasses.replace(issue, reason=found[1]))
        else:
            kept.append(issue)
    kept += _unused(model, ran, used)
    return sorted(kept, key=_order), out


def _reasons(model: Model) -> dict[tuple[str, str], list[tuple[Path, str]]]:
    """List why, by file and rule: each place in the file with its reason."""
    project = model.project
    rules = {r.code: r for r in model.registry.rules}
    out: dict[tuple[str, str], list[tuple[Path, str]]] = {}
    if project is None:
        return out
    for table in model.tables:
        lent = project.lent(table)
        rel = lent.shown if lent else project.files.get(table.name, "")
        for path, reasons in project.exemptions(table).items():
            for code, why in reasons.items():
                if code in rules and skippable(rules[code]):
                    out.setdefault((rel, code), []).append((path, why))
    return out


def _unused(
    model: Model, ran: Collection[str], used: Collection[tuple[str, Path, str]]
) -> Iterator[Issue]:
    """Name each exemption from a rule that ran and found nothing there."""
    rules = {r.code: r for r in model.registry.rules}
    rule = rules.get("P004")
    if rule is None or rule.code not in ran:
        return
    severity = model.registry.severities.get(rule.code, rule.severity)
    for project, rel, path, code in _exemptions(model):
        if code not in ran or not skippable(rules[code]):
            continue
        # What is wrong with the file may be why the rule is silent.
        broken = any(p.severity == "error" for p in project.problems[rel])
        if (rel, path, code) not in used and not broken:
            at = place(project, rel, (*path, "skip", code))
            message = f"{code} finds nothing here, so take this out"
            yield Issue(rule, severity, at, message)


@RULES.rule("P101", "warning", "Example rows differ where they must")
def p101(model: Model) -> Iterator[Finding]:
    """Flag two example rows with the same key, or the same grain.

    One of the two is wrong, the rows or the grain, and a wrong grain found
    here is one no loaded table has to be rebuilt for.
    """
    for project, rel, data in _with_examples(model):
        if data.get("scd_type") == fields.VERSIONED:
            continue  # each version of a member has its keys again
        for names, what in _row_keys(data):
            seen: dict[tuple[str, ...], int] = {}
            for i, row in enumerate(data["examples"]):
                values = [row.get(n) for n in names]
                if None in values:
                    continue
                found = tuple(map(str, values))
                if found in seen:
                    yield Finding(
                        place(project, rel, ("examples", str(i))),
                        f"example rows {seen[found] + 1} and {i + 1} have the "
                        f"same {' and '.join(names)}, which is {what}",
                    )
                seen.setdefault(found, i)


def _row_keys(data: Mapping[str, Any]) -> Iterator[tuple[list[str], str]]:
    """List what tells the rows of a table apart, and how a message says so."""
    main, what = (
        "grain_columns",
        "all of the grain; what else tells them apart?",
    )
    if fields.kind_of(data) == "dimension":
        main, what = "natural_key", "the natural key"
    keys = data.get("alternate_keys")
    named = [(data.get(main), what)]
    for name, key in keys.items() if isinstance(keys, Mapping) else ():
        columns = key.get("columns") if isinstance(key, Mapping) else key
        named.append((columns, f"the alternate key {name}"))
    for columns, said in named:
        if columns:
            listed = columns if isinstance(columns, list) else [columns]
            yield list(map(str, listed)), said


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


def _shape(column: Column) -> tuple[str, str]:
    """Give what a value of a column looks like, and what is said if not."""
    return next(
        (_SHAPES[t] for t in column.type_chain if t in _SHAPES), ("", "")
    )


def _misfit(column: Column, value: object) -> str:
    """Say why a column could not hold a value, or nothing."""
    if column.role == ColumnRole.FOREIGN_KEY:
        return ""  # an example names the member, not its key
    if column.enum is not None and str(value) not in column.enum.codes:
        codes = column.enum.codes
        return f"is not a code of {column.enum.name}: {', '.join(codes)}"
    pattern, said = _shape(column)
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
# Where in the files each finding is
# ---------------------------------------------------------------------------


#: The field a rule is about, so a finding stands beside it in the form and
#: points at its line in the file.
ABOUT = {
    **dict.fromkeys(
        (f"V9{n:02}" for n in (1, 2, 3, 4, 5, 6, 7, 9, 10)),
        "means",
    ),
    "V204": "grain_columns",
    "V208": "determines",
    "V401": "dimensions",
    "V411": "as_of",
    "V706": "measures",
    "V707": "type",
    "V806": "minimum",
    "V808": "type",
}


def placed(model: Model, issues: Iterable[Issue]) -> list[Issue]:
    """Give each finding a file and a line."""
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
            if (at.file, (*at.path, about)) in broken:
                continue  # the same
            at = place(project, at.file, (*at.path, about))
        out.append(dataclasses.replace(issue, subject=at))
    return sorted(out, key=_order)


def _order(issue: Issue) -> tuple[bool, str, int, str]:
    at = issue.subject
    file, line = (at.file, at.line) if isinstance(at, Place) else ("", 0)
    return issue.severity != "error", file, line, issue.code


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
