"""What changed in a project since the last commit, and undoing a part of it.

Git knows which files changed. This says it as a person would: which table is
new, has another name or is in another folder, and which columns and fields
differ. Undoing one table can't leave another with a mistake, so what depends
on it goes back too.
"""

from __future__ import annotations

import pathlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from . import changes, fields, git, reader, source, words
from .changes import Change

#: Where the files are that the editor changes.
PLACES = ("tables", "codes", reader.PROJECT)
#: How much of a file must be the same to call it the same table, renamed.
ALIKE = 0.5


@dataclass(frozen=True)
class Pending:
    """One file that differs from the last commit."""

    #: Where it is, or was when it is deleted.
    file: str
    #: Where the last commit has it, or ``""`` for a new one.
    was: str
    #: Its text in the last commit, and now: ``None`` when there is none.
    before: str | None
    now: str | None

    @cached_property
    def old(self) -> dict[str, Any]:
        """What it held in the last commit."""
        return source.parse(pathlib.Path(), self.before or "").data

    @cached_property
    def new(self) -> dict[str, Any]:
        """What it holds now."""
        return source.parse(pathlib.Path(), self.now or "").data

    @cached_property
    def is_broken(self) -> bool:
        """Say whether it can't be read as it is now, half-written perhaps."""
        found = source.parse(pathlib.Path(), self.now or "")
        return bool(found.problems) and not found.data

    @property
    def state(self) -> str:
        """Say in a word what happened to it."""
        if self.before is None:
            return "new"
        if self.now is None:
            return "deleted"
        if not self.is_broken and self._name(self.old) != self._name(self.new):
            return "renamed"
        return "changed" if self.file == self.was else "moved"

    @staticmethod
    def _name(data: Mapping[str, Any]) -> str:
        return changes.kind_and_name(data)[1]

    @property
    def kind(self) -> str:
        """Say what it describes, such as ``fact``, ``codes`` or ``folder``."""
        if self.file == reader.PROJECT:
            return "project"
        if self.file.endswith(f"/{reader.FOLDER}"):
            return "folder"
        return changes.kind_and_name(self.new or self.old)[0]

    def _title(self, data: Mapping[str, Any], file: str) -> str:
        if self.kind == "project":
            return "Project settings"
        if self.kind == "folder":
            own = reader.folder_of(file).rpartition("/")[2]
        else:
            own = self._name(data) or pathlib.PurePosixPath(file).stem
        return str(data.get("title") or words.spoken(own))

    @property
    def title(self) -> str:
        """What people call it."""
        old = self.now is None or self.is_broken
        return self._title(self.old if old else self.new, self.file)

    @property
    def once(self) -> str:
        """What people called it, or where it was, if that is different."""
        if self.state == "renamed":
            return self._title(self.old, self.was)
        if self.state == "moved":
            return reader.folder_of(self.was)
        return ""


def since_commit(root: pathlib.Path) -> list[Pending] | None:
    """List what differs from the last commit; ``None`` without a commit."""
    if not git.committed(root):
        return None
    files = [f for f in git.touched(root, *PLACES) if _is_ours(root, f)]
    return _differ(root, files, git.last(root, files))


def since(root: pathlib.Path, before: Mapping[str, str]) -> list[Pending]:
    """List what differs from the files as they were ``before``."""
    now = {reader.PROJECT, *reader.texts(root), *before}
    files = [f for f in sorted(now) if _is_ours(root, f)]
    return _differ(root, files, before)


def _differ(
    root: pathlib.Path, files: Iterable[str], before: Mapping[str, str]
) -> list[Pending]:
    found = []
    for file in files:
        path = root / file
        now = path.read_text(encoding="utf-8") if path.is_file() else None
        old = before.get(file)
        # Git also lists a file whose last change was undone by hand.
        if old != now:
            was = "" if old is None else file
            found.append(Pending(file, was, old, now))
    return sorted(_paired(found), key=lambda p: (p.title.lower(), p.file))


def _is_ours(root: pathlib.Path, file: str) -> bool:
    return _is_place(file) and not (root / file).is_symlink()


def _is_place(file: str) -> bool:
    top, *rest = file.split("/")
    if not rest:
        return file == reader.PROJECT
    listed = top == "tables" or (top == "codes" and len(rest) == 1)
    return listed and file.endswith(".yaml") and ".." not in rest


def ours(files: Mapping[str, str]) -> dict[str, str]:
    """Keep the files that somebody can change in the form."""
    return {file: text for file, text in files.items() if _is_place(file)}


def _paired(found: list[Pending]) -> list[Pending]:
    """See one file that went and one that came as the same table.

    Git calls a table with another name, or in another folder, one file less
    and one more.
    """
    gone = [p for p in found if p.now is None]
    out = [p for p in found if p.now is not None]
    # First those that kept their name, so a likeness never takes their place.
    for least in (None, ALIKE):
        for old in list(gone):
            alike = [
                (_likeness(old, p) if least else 1.0, n)
                for n, p in enumerate(out)
                if p.before is None
                and p.kind == old.kind
                and (least or (p.kind != "folder" and _same_name(old, p)))
            ]
            best, at = max(alike, default=(0.0, -1))
            if best >= (least or 1.0):
                came = out[at]
                out[at] = Pending(came.file, old.file, old.before, came.now)
                gone.remove(old)
    return [*out, *gone]


def _same_name(old: Pending, new: Pending) -> bool:
    kind, name = changes.kind_and_name(new.new)
    return name != "" and changes.kind_and_name(old.old) == (kind, name)


def _likeness(old: Pending, new: Pending) -> float:
    """Say how many lines two files share, the one with the name aside."""
    mine, other = (
        {line.strip() for line in (text or "").splitlines()[1:]} - {""}
        for text in (old.before, new.now)
    )
    most = max(len(mine), len(other))
    return len(mine & other) / most if most else 0.0


# --- in words --------------------------------------------------------------


def differences(
    found: Pending, groups: Iterable[fields.Group] = ()
) -> list[str]:
    """Say what is different in a file that was and still is there."""
    if found.before is None or found.now is None:
        return []
    if found.is_broken:
        return ["It cannot be read as it is now"]
    known = fields.parts(tuple(groups))
    part = found.kind if found.kind in known else "table"
    old, new = found.old, found.new
    out: list[str] = []
    also: list[str] = []
    for key in dict.fromkeys((*old, *new)):
        was, now = old.get(key), new.get(key)
        if was == now and not _reordered(was, now):
            continue
        if key == found.kind:
            continue  # its name: `once` says what it was
        if key in fields.SHORT:
            out += _entries(key, was or {}, now or {}, known.get(key, {}))
        else:
            also += _called(key, was, now, known[part])
    if also:
        out.append(f"{'Also' if out else 'Different'}: {words.listed(also)}")
    if not out and found.state == "changed":
        out.append("Only comments, or how it is written")
    return out


def _reordered(was: Any, now: Any) -> bool:
    return isinstance(was, Mapping) and list(was) != list(now)


def _called(
    key: str, was: Any, now: Any, known: Mapping[str, Any]
) -> list[str]:
    """Name a field that differs, or those of a group that do."""
    declared = known.get(key)
    if isinstance(declared, fields.Field):
        return [_lower(declared.title)]
    if not isinstance(declared, Mapping):
        return [_lower(words.spoken(key))]
    was, now = (v if isinstance(v, Mapping) else {} for v in (was, now))
    return [
        _lower(declared[name].title if name in declared else name)
        for name in dict.fromkeys((*was, *now))
        if was.get(name) != now.get(name)
    ]


def _lower(title: str) -> str:
    """Write a title inside a sentence: "Cost center", but "SLA"."""
    second = title[1:2]
    return title if second.isupper() else title[:1].lower() + title[1:]


def _entries(
    section: str, was: Any, now: Any, known: Mapping[str, Any]
) -> list[str]:
    """Say which columns came, went, or say something else."""
    if not (isinstance(was, Mapping) and isinstance(now, Mapping)):
        return [f"Different: {words.spoken(section).lower()}"]
    came = [n for n in now if n not in was]
    went = [n for n in was if n not in now]
    out = []
    for old in list(went):
        # What says the same under another name was given that name.
        same = next((n for n in came if _same(was[old], now[n])), None)
        if same is not None:
            went.remove(old)
            came.remove(same)
            out.append(
                f"{_entry(old, was[old])} is now {_entry(same, now[same])}"
            )
    if came:
        out.append(f"New: {words.listed([_entry(n, now[n]) for n in came])}")
    if went:
        out.append(f"Gone: {words.listed([_entry(n, was[n]) for n in went])}")
    for name in now:
        if name not in was or was[name] == now[name]:
            continue
        a, b = (
            v if isinstance(v, Mapping) else {fields.SHORT[section]: v}
            for v in (was[name], now[name])
        )
        keys = [k for k in dict.fromkeys((*a, *b)) if a.get(k) != b.get(k)]
        parts = [t for k in keys for t in _called(k, a.get(k), b.get(k), known)]
        if parts:
            out.append(f"{_entry(name, now[name])}: {words.listed(parts)}")
    kept = [n for n in was if n in now]
    if kept != [n for n in now if n in was]:
        out.append(f"The order of the {words.spoken(section).lower()}")
    return out


def _entry(name: str, details: Any) -> str:
    title = details.get("title") if isinstance(details, Mapping) else ""
    return str(title or words.spoken(str(name)))


def _same(was: Any, now: Any) -> bool:
    if not (isinstance(was, Mapping) and isinstance(now, Mapping)):
        return False
    a, b = ({k: v for k, v in d.items() if k != "title"} for d in (was, now))
    return len(a) > 1 and a == b  # two that only have one type are just alike


# --- undoing ---------------------------------------------------------------


def undo(
    project: reader.Project, found: list[Pending], file: str
) -> tuple[Change, list[Pending]]:
    """Put a file back as the last commit has it, and what can't do without.

    A fact that uses a new dimension goes back with that dimension: alone it
    would name something that isn't there. Everything together is the last
    commit, so this always comes to an end.
    """
    first = next((p for p in found if p.file == file), None)
    if first is None:
        msg = f"{file} is as it was in the last commit"
        raise changes.ChangeError(msg)
    going = [first]
    before = _errors(project)
    while True:
        change = _back(going)
        after = _errors(_with(project, change))
        rest = [p for p in found if p not in going]
        wrong = {f for f, n in after.items() if n > before.get(f, 0)}
        more = [p for p in rest if p.file in wrong or _needed(p, going, wrong)]
        if not more:
            return change, going[1:]
        going += more


def _back(going: list[Pending]) -> Change:
    change = Change()
    for each in going:
        if each.before is not None:
            change.texts[each.was] = each.before
    change.gone = [
        p.file
        for p in going
        if p.now is not None and p.file not in change.texts
    ]
    return change


def _with(project: reader.Project, change: Change) -> reader.Project:
    texts = reader.texts(project.root)
    for rel in change.gone:
        texts.pop(rel, None)
    texts |= change.texts
    settings = project.settings
    if (said := texts.pop(reader.PROJECT, None)) is not None:
        settings = source.parse(project.root / reader.PROJECT, said)
    return reader.build(project.root, settings, dict(sorted(texts.items())))


def _errors(project: reader.Project) -> dict[str, int]:
    return {
        rel: sum(p.severity == "error" for p in found)
        for rel, found in project.problems.items()
    }


def _needed(other: Pending, going: list[Pending], wrong: set[str]) -> bool:
    """Say whether a file has what one that goes back asks for, or its name."""
    name = changes.kind_and_name(other.old)[1]
    if other.state not in {"deleted", "renamed", "new"}:
        return other.kind == "project" and bool(wrong & {p.was for p in going})
    now = changes.kind_and_name(other.new)
    for each in going:
        if each.was in wrong and name and reader.uses(each.old, name):
            return True
        # Two tables can't have one name.
        was = changes.kind_and_name(each.old)
        if each.state in {"deleted", "renamed"} and now[1] and now == was:
            return True
    return False
