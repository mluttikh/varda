"""What other projects give this one: conformed dimensions, and their codes.

``shared: [../conformed]`` in ``varda.yaml`` names the folder of another
project. Its dimensions can then be named as if they were here, with the
bridges, types and code lists they need. Only what this project uses becomes
part of its model, and a fact never does: a fact is one process's own.

The other project may be in an installed Python package too, as in
``package:acme_core/model``. See :mod:`.packages`.

Each file is read by the project it is in, with that project's defaults, types
and names in the database, so a dimension is the same one everywhere.
"""

from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any

from . import fields, packages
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
    #: The other project's folder, as seen from this one, or as
    #: ``package:acme_core/model``: the same on every computer.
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
        folder, wrong = _folder(root, one, here)
        if folder is None:
            out.problems.append(Problem(at, wrong))
            continue
        found = load(folder, here)
        named = str(one) if _is_packaged(one) else ""
        # The nearest first: what it shares is there for its own tables.
        offers = {named.rstrip("/"): found}
        for way, project in found.shared.projects.items():
            packaged = named and not _is_packaged(way)
            offers[packages.beside(named, way) if packaged else way] = project
        for way, project in offers.items():
            if project.root.resolve() not in seen:
                seen.add(project.root.resolve())
                origin = way if _is_packaged(way) else _way(root, project)
                _add(out, origin, project, at)
    return out


def _is_packaged(said: Any) -> bool:
    return isinstance(said, str) and said.startswith(packages.PACKAGE)


def _way(root: pathlib.Path, project: Project) -> str:
    """Say how to get from one project's folder to another's."""
    return pathlib.Path(os.path.relpath(project.root, root)).as_posix()


def _folder(
    root: pathlib.Path, one: Any, here: Sequence[pathlib.Path]
) -> tuple[pathlib.Path | None, str]:
    """Find the folder a project is shared from, or say why there is none."""
    if _is_packaged(one):
        folder, wrong = packages.find(one)
    else:
        wrong = _unusable(root, one)
        folder = None if wrong else root / one
    if folder is not None and folder.resolve() in here:
        return None, (
            f"{one} shares from this project in turn; one of the two can't"
        )
    return folder, wrong


def _unusable(root: pathlib.Path, one: Any) -> str:
    """Say why a folder cannot be shared from, or nothing."""
    if not isinstance(one, str) or not one:
        return "write the folder of another project, as in ../conformed"
    if one.startswith(packages.OTHERS):
        return f"for an installed package, write {packages.EXAMPLE}"
    if pathlib.PurePosixPath(one).is_absolute() or (
        pathlib.PureWindowsPath(one).drive
    ):
        return (
            f"{one} is on this computer only; write the way there from this "
            "folder, as in ../conformed"
        )
    if not (root / one / "varda.yaml").is_file():
        return f"there is no project in {one}: it has no varda.yaml"
    return ""


def _add(
    out: Shared, origin: str, project: Project, at: tuple[str, ...]
) -> None:
    """Add what one project offers; two of one name are a mistake."""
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
