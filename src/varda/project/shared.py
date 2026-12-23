"""What other projects give this one: conformed dimensions, and their codes.

``shared: [../conformed]`` in ``varda.yaml`` names the folder of another
project. Its dimensions can then be named as if they were here, with the
bridges, types and code lists they need. Only what this project uses becomes
part of its model, and a fact never does: a fact is one process's own.

Each file is read by the project it is in, with that project's defaults, types
and names in the database, so a dimension is the same one everywhere.
"""

from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any

from . import fields
from .source import Problem, Source

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from .reader import Project

SETTING = "shared"
#: The kinds of table one project can use of another.
KINDS = frozenset({"dimension", "bridge"})


@dataclass(frozen=True)
class Lent:
    """One file of another project."""

    project: Project
    file: str
    kind: str
    #: The other project's folder, as seen from this one.
    origin: str

    @property
    def doc(self) -> Source:
        """What is in it."""
        found = self.project.codes if self.kind == "codes" else None
        return (found or self.project.tables)[self.file]

    @property
    def shown(self) -> str:
        """Where it is, for somebody who stands in this project."""
        return f"{self.origin}/{self.file}"

    @property
    def is_draft(self) -> bool:
        """Say whether its own project still leaves it out."""
        return self.file in self.project.drafts


@dataclass
class Shared:
    """Everything other projects offer, by name."""

    #: Each project once, however many ways lead to it, and its folder.
    projects: dict[str, Project] = field(default_factory=dict)
    tables: dict[str, Lent] = field(default_factory=dict)
    codes: dict[str, Lent] = field(default_factory=dict)
    #: What is wrong with the setting itself.
    problems: list[Problem] = field(default_factory=list)

    @cached_property
    def files(self) -> dict[str, tuple[str, Source]]:
        """Every file of those projects as seen from here, and whose it is."""
        return {
            f"{origin}/{rel}": (origin, doc)
            for origin, other in self.projects.items()
            for rel, doc in (
                *other.tables.items(),
                *other.codes.items(),
                *other.described.items(),
                (other.settings.path.name, other.settings),
            )
        }

    def needed(self, described: Mapping[str, Source]) -> dict[str, Lent]:
        """Find which of the tables these files use, in however many steps."""
        out: dict[str, Lent] = {}
        waiting = [doc.data for doc in described.values()]
        while waiting:
            for name in fields.tables_in(waiting.pop()):
                lent = self.tables.get(name)
                if lent is not None and name not in out:
                    out[name] = lent
                    waiting.append(lent.doc.data)
        return out


def read(
    root: pathlib.Path,
    said: Any,
    load: Callable[[pathlib.Path, tuple[pathlib.Path, ...]], Project],
    above: Sequence[pathlib.Path],
) -> Shared:
    """Read the projects a setting names, and the ones those name in turn.

    ``above`` are the projects on the way here, so that two that share with
    each other are told so instead of being read for ever.
    """
    out = Shared()
    if said is None:
        return out
    if not isinstance(said, list):
        message = "list the folders of other projects, as in [../conformed]"
        out.problems.append(Problem((SETTING,), message))
        return out
    here = (*above, root.resolve())
    seen: set[pathlib.Path] = set()
    for i, one in enumerate(said):
        at = (SETTING, str(i))
        wrong = _unusable(root, one, here)
        if wrong:
            out.problems.append(Problem(at, wrong))
            continue
        found = load(root / str(one), here)
        # The nearest first: what it shares is there for its own tables.
        for project in (found, *found.shared.projects.values()):
            if project.root.resolve() not in seen:
                seen.add(project.root.resolve())
                _add(out, root, project, at)
    return out


def _unusable(
    root: pathlib.Path, one: Any, here: Sequence[pathlib.Path]
) -> str:
    """Say why a folder cannot be shared from, or nothing."""
    if not isinstance(one, str) or not one:
        return "write the folder of another project, as in ../conformed"
    if pathlib.PurePosixPath(one).is_absolute() or (
        pathlib.PureWindowsPath(one).drive
    ):
        return (
            f"{one} is on this computer only; write the way there from this "
            "folder, as in ../conformed"
        )
    if not (root / one / "varda.yaml").is_file():
        return f"there is no project in {one}: it has no varda.yaml"
    if (root / one).resolve() in here:
        return f"{one} shares from this project in turn; one of the two can't"
    return ""


def _add(
    out: Shared, root: pathlib.Path, project: Project, at: tuple[str, ...]
) -> None:
    """Add what one project offers; two of one name are a mistake."""
    origin = pathlib.Path(os.path.relpath(project.root, root)).as_posix()
    out.projects[origin] = project
    offered: list[tuple[dict[str, Lent], str, Lent]] = []
    for name, rel in project.files.items():
        kind = fields.kind_of(project.tables[rel].data) or ""
        if kind in KINDS:
            offered.append((out.tables, name, Lent(project, rel, kind, origin)))
    for rel, doc in project.codes.items():
        if isinstance(doc.data.get("codes"), str):
            lent = Lent(project, rel, "codes", origin)
            offered.append((out.codes, doc.data["codes"], lent))
    for known, name, lent in offered:
        if name in known:
            message = f"{lent.shown} and {known[name].shown} are both {name}"
            out.problems.append(Problem(at, message))
        else:
            known[name] = lent


def clashes(shared: Shared, kind: str, name: str) -> list[Problem]:
    """Refuse a name another project shares already.

    A mart's own ``Customer`` beside the conformed one is how two reports
    come to disagree, so it is a mistake even while nothing uses the other.
    """
    lent = (shared.codes if kind == "codes" else shared.tables).get(name)
    if lent is None:
        return []
    what = "use that one, or give this one another name"
    return [Problem((kind,), f"{lent.shown} is {name} already; {what}")]
