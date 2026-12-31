"""Changes that reach further than one file: a new name, and taking away.

A table's name is written in every file that uses it, so renaming it is a
change to all of them. Each is worked out as text first, and only the name is
replaced in it, so comments and layout stay as somebody left them. Nothing is
written before the whole project has been read back with the changes in it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import fields, merge, reader, source, words
from .shared import clashes

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

    from .reader import Project
    from .source import Path

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*")


class ChangeError(Exception):
    """A change that would leave the project broken, and why."""


@dataclass
class Change:
    """What a change does to the files, before it is done."""

    #: Every file that gets another text, by its path from the root.
    texts: dict[str, str] = field(default_factory=dict)
    #: The files that go away, or are somewhere else now.
    gone: list[str] = field(default_factory=list)
    #: The file the change is about, where it is afterwards.
    file: str = ""
    #: What changes in the database: each name, and what it becomes.
    physical: list[tuple[str, str]] = field(default_factory=list)
    #: Which other tables name this one.
    users: list[str] = field(default_factory=list)

    def write(self, root: pathlib.Path) -> None:
        """Do it: every new text first, and only then what goes away."""
        for rel, text in self.texts.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        for rel in self.gone:
            (root / rel).unlink()


def kind_and_name(data: Mapping[str, Any]) -> tuple[str, str]:
    """Read what a file describes: ``dimension`` and ``Party``."""
    kind = "codes" if "codes" in data else fields.kind_of(data) or ""
    return kind, str(data.get(kind) or "")


def used_by(project: Project, file: str) -> dict[str, list[Path]]:
    """Find every place in another file that names what this one describes."""
    doc = project.tables.get(file) or project.codes.get(file)
    kind, name = kind_and_name(doc.data if doc else {})
    parts = {"dimensions", "hierarchies"}
    out: dict[str, list[Path]] = {}
    for rel, other in project.tables.items() if name else ():
        found = [
            path
            for path in reader.uses(other.data, name)
            # A code list and a table may have one name; a type is the one,
            # and a dimension or a bridge the other.
            if (path[0] in parts) != (kind == "codes")
        ]
        if found:
            out[rel] = found
    return out


def title_of(project: Project, rel: str) -> str:
    """Say what people call the table in a file."""
    data = project.tables[rel].data
    _, name = kind_and_name(data)
    return str(data.get("title") or words.spoken(name) or rel)


def readable(project: Project) -> None:
    """Refuse while a file cannot be read: what it uses is not known."""
    for rel, doc in {**project.tables, **project.codes}.items():
        if doc.problems:
            msg = (
                f"{rel} cannot be read as it is, so it is not known whether "
                "it uses this table; correct it first"
            )
            raise ChangeError(msg)


def rename(project: Project, file: str, name: str, title: str) -> Change:
    """Give a table or a code list another name, wherever it is written.

    ``name`` is the one in the files, and ``title`` what people typed: it is
    kept as the title when the name alone does not read like it.
    """
    readable(project)
    doc = project.tables.get(file) or project.codes.get(file)
    kind, old = kind_and_name(doc.data if doc else {})
    if doc is None or not old:
        msg = f"there is no table in {file}"
        raise ChangeError(msg)
    free(project, file, kind, name)
    text = source.put(doc.text, (kind,), name) if name != old else doc.text
    shown = title if title and title != words.spoken(name) else ""
    if shown != str(doc.data.get("title") or ""):
        text = merge.replace(text, "title", shown, after=kind)
    # The file goes by the table's name, unless somebody chose another.
    folder, _, own = file.rpartition("/")
    to = file
    if own == f"{reader.snake(old)}.yaml":
        to = f"{folder}/{reader.snake(name)}.yaml"
    if to != file and (project.root / to).exists():
        msg = f"there already is a file {to}"
        raise ChangeError(msg)
    change = Change(texts={to: text}, file=to)
    change.gone = [file] if to != file else []
    for rel, paths in used_by(project, file).items() if name != old else ():
        now = to if rel == file else rel
        new = change.texts.get(now, project.tables[rel].text)
        for path in paths:
            said = project.tables[rel].data
            for step in path:
                said = said.get(step, "") if isinstance(said, dict) else said
            # A code list keeps the width it was given: ``Mode(20)``.
            new = source.put(new, path, str(said).replace(old, name, 1))
        change.texts[now] = new
        if rel != file:
            change.users.append(title_of(project, rel))
    after = after_change(project, change)
    if kind == "codes":
        change.physical = type_names(project, old, after, name)
    else:
        change.physical = physical_names(project, old, after, name)
    return change


def free(project: Project, file: str, kind: str, name: str) -> None:
    """Refuse a name that is no name, or that something else has."""
    if _NAME.fullmatch(name) is None:
        msg = "give it a name of letters and digits, starting with a letter"
        raise ChangeError(msg)
    for wrong in clashes(project.shared, kind, name):
        raise ChangeError(wrong.message)
    others = project.codes if kind == "codes" else project.tables
    for rel, other in others.items():
        if rel != file and kind_and_name(other.data)[1] == name:
            what = "code list" if kind == "codes" else "table"
            msg = f"there already is a {what} {name}, in {rel}"
            raise ChangeError(msg)


def after_change(project: Project, change: Change) -> Project:
    """Read the project with a change in it, and refuse one that breaks it."""
    texts = reader.texts(project.root)
    for rel in change.gone:
        texts.pop(rel, None)
    texts |= change.texts
    after = reader.build(
        project.root, project.settings, dict(sorted(texts.items()))
    )
    if _errors(after) > _errors(project):
        msg = "this would leave a mistake in another file; change it by hand"
        raise ChangeError(msg)
    return after


def _errors(project: Project) -> int:
    return sum(
        p.severity == "error"
        for found in project.problems.values()
        for p in found
    )


def physical_names(
    project: Project, old: str, after: Project, new: str
) -> list[tuple[str, str]]:
    """Compare a table's names in the database before and after."""
    was, now = project.model.table(old), after.model.table(new)
    if was is None or now is None:
        return []
    pairs = [(was.physical, now.physical)]
    pairs += [
        (a.physical, b.physical)
        for a, b in zip(was.columns, now.columns, strict=False)
    ]
    return [(a, b) for a, b in pairs if a != b]


def type_names(
    project: Project, old: str, after: Project, new: str
) -> list[tuple[str, str]]:
    """Compare what a code list's type is called, if it is a type at all."""
    model = project.model
    was, now = model.enum(old), after.model.enum(new)
    if was is None or now is None:
        return []
    if not was.is_type(model.registry.options.enums):
        return []
    return (
        [(was.physical, now.physical)] if was.physical != now.physical else []
    )


def rename_folder(project: Project, path: str, name: str, title: str) -> str:
    """Give a folder another name, with everything in it; say its new path.

    No table's name depends on the folder it is in, so no other file changes.
    """
    roots = [project.root / top for top in ("tables", "codes")]
    if not path or path not in project.folders:
        msg = f"there is no folder {path}"
        raise ChangeError(msg)
    if re.fullmatch(r"[a-z][a-z0-9_]*", name) is None:
        msg = "give it a name of letters and digits, starting with a letter"
        raise ChangeError(msg)
    around = path.rpartition("/")[0]
    to = f"{around}/{name}" if around else name
    if to != path and any((root / to).exists() for root in roots):
        msg = f"there already is a folder {to}"
        raise ChangeError(msg)
    doc = project.described.get(f"tables/{path}/{reader.FOLDER}")
    shown = title if title != words.spoken(name) else ""
    text = doc.text if doc else ""
    if shown != str((doc.data if doc else {}).get("title") or ""):
        text = (
            merge.replace(text, "title", shown, after="")
            if doc
            else source.write({"title": shown})
        )
    if to != path:
        for root in roots:
            if (root / path).is_dir():
                (root / path).rename(root / to)
    if text:
        file = roots[0] / to / reader.FOLDER
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    return to


def delete(project: Project, file: str) -> Change:
    """Take a file away, unless something still needs it."""
    if file.endswith(f"/{reader.FOLDER}"):
        inside = file.removesuffix(reader.FOLDER)
        tables = [
            title_of(project, r) for r in project.tables if r.startswith(inside)
        ]
        # A code list there has its owner from this file too.
        lists = inside.replace("tables/", "codes/", 1)
        tables += [
            words.spoken(kind_and_name(doc.data)[1]) or rel
            for rel, doc in project.codes.items()
            if rel.startswith(lists)
        ]
        folders = [
            r for r in project.described if r.startswith(inside) and r != file
        ]
        if tables or folders:
            what = words.listed(tables) if tables else "another folder"
            msg = (
                f"{what} {'are' if len(tables) > 1 else 'is'} in this folder; "
                "move or delete what is in it first"
            )
            raise ChangeError(msg)
        return Change(gone=[file], file=file)
    readable(project)
    users = [title_of(project, r) for r in used_by(project, file) if r != file]
    if users:
        msg = (
            f"{words.listed(users)} {'use' if len(users) > 1 else 'uses'} it; "
            "take it out there first"
        )
        raise ChangeError(msg)
    return Change(gone=[file], file=file)
