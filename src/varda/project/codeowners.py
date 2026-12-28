"""Who GitHub asks to review a change to a file: the ``CODEOWNERS`` file.

A project names the field that says so, ``codeowners: ownership.owner``, and
this writes what the tables and their folders have in it as the lines GitHub
reads. A code list has the owner of the folder it is in. The lines go between
two marks, so the rest of the file stays whoever's it was, and two projects in
one repository each keep their own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import fields
from .source import Problem

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator, Sequence

    from .fields import Field, Group
    from .reader import Project

SETTING = "codeowners"
#: Where GitHub looks, in its order. It reads the first one there is.
PLACES = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")
#: What GitHub reads as more than itself in a path.
SPECIAL = re.compile(r"[\s\[\]*?!#\\]")


class OwnersError(Exception):
    """The lines cannot be written, and why."""


@dataclass(frozen=True)
class Plan:
    """What the file is to hold."""

    path: pathlib.Path
    text: str
    changed: bool
    #: The tables and code lists nobody is named for.
    unowned: tuple[str, ...] = ()

    def write(self) -> None:
        """Write the file, with the line ends it had."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.text, encoding="utf-8", newline="")


def _field(said: Any, groups: Sequence[Group]) -> Field | None:
    """Find the field a project names, such as ``ownership.owner``."""
    group, _, name = str(said).partition(".")
    return next((g.table.get(name) for g in groups if g.name == group), None)


def check(said: Any, groups: Sequence[Group]) -> Iterator[Problem]:
    """Check that the setting names a field with names on GitHub in it."""
    if said is None:
        return
    found = _field(said, groups)
    if found is None:
        yield Problem(
            (SETTING,),
            f"no table has a field {said}; name one of your own, as in "
            "ownership.owner",
        )
    elif found.type != "github":
        yield Problem(
            (SETTING,), f"{said} holds no names on GitHub; make it type: github"
        )


def plan(project: Project) -> Plan:
    """Work out the file: the marked lines new, and all others as they are."""
    said = project.settings.data.get(SETTING)
    if said is None:
        msg = (
            f"{project.settings.path} does not say which field has the "
            "owners; add a line such as  codeowners: ownership.owner"
        )
        raise OwnersError(msg)
    field = _field(said, project.groups)
    for problem in check(said, project.groups):
        raise OwnersError(problem.message)
    # A file nobody can read may name an owner, who would be left out.
    for doc in (project.settings, *project.described.values()):
        if doc.problems:
            msg = f"{doc.path} cannot be read; run varda check"
            raise OwnersError(msg)
    root = project.root.resolve()
    top = next(
        (p for p in (root, *root.parents) if (p / ".git").exists()), None
    )
    if top is None or field is None:
        msg = f"{project.root} is not in a git repository"
        raise OwnersError(msg)
    base = root.relative_to(top).as_posix()
    lines, unowned = _lines(project, field, "" if base == "." else f"/{base}")
    path = next((top / p for p in PLACES if (top / p).is_file()), None)
    before = path.read_bytes().decode("utf-8") if path else ""
    text = _placed(before, base, lines)
    return Plan(path or top / PLACES[0], text, text != before, unowned)


def _lines(
    project: Project, field: Field, base: str
) -> tuple[list[str], tuple[str, ...]]:
    """Write a line for each folder and table with owners of its own.

    The last line that matches a file is the one GitHub goes by, so a folder
    comes before what is in it. A table its folder speaks for needs no line,
    and neither does the next one somebody adds there. ``codes/transport`` is
    the same folder as ``tables/transport``, so it has the same owners.
    """
    group = str(project.settings.data[SETTING]).partition(".")[0]
    lines: list[str] = []
    of_folder: dict[str, list[str]] = {}
    for path, folder in project.folders.items():
        owners = _owners(
            field, folder.defaults.get(group, {}).get(field.name), path
        )
        of_folder[path] = owners
        around = of_folder.get(path.rpartition("/")[0], []) if path else []
        if owners != around:
            where = f"/tables/{path}/" if path else "/tables/"
            lines.append(_line(base + where, owners))
            where = where.replace("/tables/", "/codes/", 1)
            if any(f"/{file}".startswith(where) for file in project.codes):
                lines.append(_line(base + where, owners))
    unowned = []
    known = {file: table for table, file in project.files.items()}
    for file in sorted(project.tables):
        if file not in known or project.tables[file].problems:
            msg = f"{file} cannot be read as a table; run varda check"
            raise OwnersError(msg)
        table = project.model.table(known[file])
        value = (
            table.annotations.get(f"{group}:{field.name}") if table else None
        )
        owners = _owners(field, value, file)
        if not owners:
            unowned.append(known[file])
        if owners != of_folder[_folder(file)]:
            lines.append(_line(f"{base}/{file}", owners))
    unowned += [
        str(doc.data.get("codes") or file)
        for file, doc in project.codes.items()
        if not of_folder[_folder(file)]
    ]
    return lines, tuple(unowned)


def _folder(file: str) -> str:
    """Read which folder a table or a code list is in."""
    return file.partition("/")[2].rpartition("/")[0]


def _owners(field: Field, value: Any, where: str) -> list[str]:
    for problem in fields.problems_in(value, field):
        msg = f"{where or 'varda.yaml'}: {problem}"
        raise OwnersError(msg)
    return [f"@{name}" for name in dict.fromkeys(field.values(value))]


def _line(path: str, owners: Sequence[str]) -> str:
    """Write one line. Without an owner it takes the folder's away."""
    if SPECIAL.search(path):
        msg = (
            f"{path} has a space or a sign in it that GitHub reads as "
            "something else; give it another name"
        )
        raise OwnersError(msg)
    return " ".join((path, *owners))


def _placed(before: str, base: str, lines: Sequence[str]) -> str:
    """Put the lines where they were, or after everything else."""
    end = "\r\n" if "\r\n" in before else "\n"
    first, last = f"# varda:begin {base}", f"# varda:end {base}"
    block = [
        first,
        "# Written by `varda codeowners`; change the owners in the table files",
        *lines,
        last,
    ]
    written = before.splitlines()
    marks = [i for i, text in enumerate(written) if text in (first, last)]
    if not marks:
        rest = [*written, *([""] if written else [])]
        return end.join([*rest, *block, ""]) if lines else before
    if [written[i] for i in marks] != [first, last]:
        msg = (
            f"CODEOWNERS needs one line {first!r} with one line {last!r} "
            "after it; put them right, or take both away"
        )
        raise OwnersError(msg)
    start, stop = marks
    kept = [*written[:start], *(block if lines else []), *written[stop + 1 :]]
    return end.join([*kept, ""])
