"""What the browser editor asks for: a project, a file, and what it would be.

Apart from the server, so every answer can be tested without one. Everything
the form shows comes from the field definitions and everything it saves goes
through the writer, so the form and the file are two views of one thing.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import pathlib
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from varda import analysis, api, bind, suggest
from varda.snapshot import Column, Place, Table, UnboundReason

from . import (
    beside,
    changes,
    checks,
    columns,
    fields,
    merge,
    pending,
    reader,
    schema,
    site,
    source,
    tryout,
    words,
)
from .source import Problem

if TYPE_CHECKING:
    from .fields import Field

_NAME = "[a-z][a-z0-9_]*"
#: The files the editor may read and write, and nothing else.
FILE = re.compile(
    rf"tables/({_NAME}/)*{_NAME}\.yaml"
    rf"|tables/({_NAME}/)+{re.escape(reader.FOLDER)}"
    rf"|codes/({_NAME}/)*{_NAME}\.yaml"
)

ENTRIES = fields.SHORT

#: The order a table's fields are written in; a project's own groups come
#: before the dimensions, columns and measures.
ORDER = (
    *("codes", "dimension", "fact", "bridge", "draft"),
    *("title", "description"),
    *("fact_type", "scd_type", "default_additivity"),
    *("grain", "grain_columns", "physical_name"),
    *("alternate_keys", "natural_key", "surrogate_key", "durable_key"),
    *("version_columns", "means", "also_called"),
)
LAST = (
    *("dimensions", "degenerate_dimensions", "attributes", "measures"),
    *("values", "hierarchies", "examples"),
)
#: Fields nobody would ask every table for, left off the list of what can be
#: required. A file may still name them.
SELDOM = frozenset(
    {
        "draft",
        "title",
        "physical_name",
        "surrogate_key",
        "durable_key",
        "joins_on",
    }
    | {"alternate_keys", "version_columns", "default_additivity", "required"}
    | {"previous_of", "minimum", "maximum", "not_additive_over", "aggregate"}
    | {"determines", "as_of", "skip"}
)
#: What the parts of a project are called where one says what they need.
PARTS = {
    "table": "Every table",
    "fact": "Facts",
    "dimension": "Dimensions",
    "bridge": "Bridges",
    "dimensions": "Dimension roles",
    "degenerate_dimensions": "Degenerate dimensions",
    "attributes": "Attributes",
    "measures": "Measures",
    "codes": "Code lists",
    "values": "Codes",
}


class EditError(Exception):
    """A request the editor turns down, with a reason for the person."""


class StaleError(EditError):
    """The file changed since it was opened."""


@dataclasses.dataclass(frozen=True)
class _Kept:
    """What some files held before a change and after it."""

    before: dict[str, str | None]
    after: dict[str, str | None]


def _codes(data: Mapping[str, Any]) -> list[str]:
    """List the codes of a code list, and what people call each."""
    out = []
    values = data.get("values")
    for code, said in values.items() if isinstance(values, Mapping) else ():
        title = said.get("title") if isinstance(said, Mapping) else said
        out += [str(code), str(title or "")]
    return [text for text in out if text]


class Editor:
    """Answers for one project, read from its folder every time.

    That means a change made in another editor is never missed. It is quick
    because :func:`.source.parse` keeps what each text says: a quarter of a
    second for 380 tables, and a few hundredths for ten.
    """

    def __init__(
        self, root: pathlib.Path, before: Mapping[str, str] | None = None
    ) -> None:
        """Edit the project in ``root``.

        ``before`` are the files to compare with, where there is no Git.
        """
        self.root = root
        self.before = before
        #: What was deleted since the editor started, to put it back.
        self._kept: dict[str, _Kept] = {}

    # --- reading -----------------------------------------------------------

    def project(self) -> dict[str, Any]:
        """Describe the project: its tables, fields, types and terms."""
        project = reader.load(self.root)
        model = project.model
        issues = api.check(model).issues
        counts: dict[str, int] = {}
        for issue in issues:
            if isinstance(issue.subject, Place) and issue.severity != "info":
                file = issue.subject.file
                counts[file] = counts.get(file, 0) + 1
        core = fields.core()
        return {
            "title": model.title or words.spoken(model.name),
            "tables": [
                {
                    "file": project.files[t.name],
                    "name": t.name,
                    "title": words.title(t),
                    "kind": str(t.role or "").lower(),
                    "description": " ".join(t.description.split()),
                    "short": words.first_sentence(t.description),
                    "open": counts.get(project.files[t.name], 0),
                    "draft": project.files[t.name] in project.drafts,
                    "folder": project.folder(t).path,
                    "shown": {
                        key: [str(v) for v in field.values(found)]
                        for key, field, tag in _shown(project)
                        if (found := t.annotations.get(tag)) is not None
                    },
                    "links": [
                        c.references.name
                        for c in t.foreign_keys
                        if c.references is not None
                    ],
                    "dates": _dates(t),
                }
                for t in model.tables
                if not t.is_imported
            ],
            "many": site.MANY,
            "shared": self._shared(project),
            "codes": [
                {
                    "file": rel,
                    "name": str(doc.data.get("codes") or rel),
                    "title": words.spoken(str(doc.data.get("codes") or rel)),
                    "description": str(doc.data.get("description") or ""),
                    "short": words.first_sentence(
                        str(doc.data.get("description") or "")
                    ),
                    "open": counts.get(rel, 0),
                    "folder": reader.folder_of(rel),
                }
                # By name, whatever folder each is in.
                for rel, doc in sorted(
                    project.codes.items(),
                    key=lambda x: (x[0].rpartition("/")[2], x[0]),
                )
            ],
            "broken": [
                {"file": rel, "message": p.message, "line": p.line}
                for rel, found in project.problems.items()
                for p in found
                if rel not in project.files.values() and p.severity == "error"
            ],
            "folders": [
                _folder(project, folder) for folder in project.folders.values()
            ],
            "shown": [
                {"key": key, "title": field.title}
                for key, field, _ in _shown(project)
            ],
            "asked": self._asked(project),
            "levels": fields.LEVELS,
            "columns": fields.COLUMNS,
            "fields": {
                part: [_field(f) for f in found.values()]
                for part, found in core.items()
            },
            "kinds": {n: _field(f) for n, f in fields.kinds().items()},
            "groups": [
                {
                    "name": g.name,
                    "title": g.title,
                    "help": g.help,
                    "table": [_field(f) for f in g.table.values()],
                    "column": [_field(f) for f in g.column.values()],
                }
                for g in project.groups
            ],
            "types": self._types(project),
            "terms": self._terms(project),
            "grades": list(fields.GRADES),
            "reasons": fields.REASONS,
            "versions": list(fields.VERSION_COLUMNS),
        }

    @staticmethod
    def _asked(project: reader.Project) -> dict[str, Any]:
        """Describe what a project can ask for, and what it asks for now."""
        parts = []
        common = {n for n, f in fields.core()["table"].items() if not f.kinds}
        common |= {g.name for g in project.groups}
        for part, known in fields.parts(project.groups).items():
            rows: list[dict[str, Any]] = []
            for name, found in known.items():
                if name in SELDOM or (part in fields.KINDS and name in common):
                    continue
                if isinstance(found, Mapping):
                    rows += [_row(f, (name, n)) for n, f in found.items()]
                else:
                    rows.append(_row(found, (name,)))
            parts.append({"part": part, "title": PARTS[part], "rows": rows})
        return {
            "parts": parts,
            "said": project.settings.data.get("requirements") or {},
            "hash": _hash(project.settings.text),
            "declared": _levels(project, fields.Needs()),
        }

    @staticmethod
    def _shared(project: reader.Project) -> list[dict[str, Any]]:
        """List the dimensions other projects offer, the ones in use marked.

        They are changed where they are, so there is no file to open here.
        """
        used = {t.name: t for t in project.model.tables if t.is_imported}
        out = []
        for name, lent in project.shared.tables.items():
            data = lent.doc.data
            if lent.is_draft or (lent.kind != "dimension" and name not in used):
                continue
            out.append(
                {
                    "name": name,
                    "title": str(data.get("title") or words.spoken(name)),
                    "kind": lent.kind,
                    "description": " ".join(
                        str(data.get("description") or "").split()
                    ),
                    "short": words.first_sentence(
                        str(data.get("description") or "")
                    ),
                    "by": lent.project.title,
                    "from": lent.origin,
                    "used": name in used,
                    "page": site.page_of(used[name]) if name in used else "",
                    "links": fields.tables_in(data),
                    "dates": _dates(used[name]) if name in used else [],
                }
            )
        return out

    @staticmethod
    def _types(project: reader.Project) -> dict[str, list[dict[str, str]]]:
        named = [
            {"name": n, "title": words.spoken(n), "help": schema.type_help(t)}
            for n, t in project.types.items()
        ]
        found = {
            name: lent.doc.data for name, lent in project.shared.codes.items()
        }
        found |= {
            doc.data["codes"]: doc.data
            for doc in project.codes.values()
            if isinstance(doc.data.get("codes"), str)
        }
        lists = [
            {
                "name": name,
                "title": words.spoken(name),
                "help": ", ".join(list(map(str, data.get("values") or {}))[:6]),
            }
            for name, data in sorted(found.items())
        ]
        base = [
            {"name": n, "title": label, "help": ""}
            for n, (_, label) in fields.DATATYPES.items()
        ]
        return {"named": named, "codes": lists, "base": base}

    @staticmethod
    def _terms(project: reader.Project) -> list[dict[str, Any]]:
        """List the terms, with the codes below each for a code list."""
        found = schema.terms(project)
        pinned = project.registry.pinned
        if pinned is None:
            return found
        for term in found:
            if term["kind"] != "term":
                continue
            wanted = bind.CodeList(name="", term=term["curie"], system=None)
            try:
                resolved = bind.resolve(pinned.digests, wanted)
            except bind.BindError:
                continue  # nothing below it has a code
            term["codes"] = [
                [c.code, {"title": c.name, "means": pinned.curie(c.term)}]
                for c in resolved.codes
            ]
        return found

    def table(self, file: str) -> dict[str, Any]:
        """Open one file for the form."""
        path = self._path(file)
        if not path.is_file():
            msg = f"there is no file {file}"
            raise EditError(msg)
        doc = source.read(path)
        return {
            "file": file,
            "data": _open(doc.data),
            "hash": _hash(doc.text),
            "readable": not doc.problems,
        }

    # --- the vocabulary's editor -------------------------------------------

    def beside(self) -> dict[str, Any]:
        """Describe the editors of the vocabularies that run now."""
        try:
            return {"beside": beside.look(reader.load(self.root))}
        except beside.BesideError as exc:
            return {"beside": [], "problem": str(exc)}

    def manifest(self) -> str:
        """Write the binding manifest of the files as they are now."""
        made = api.generate(api.load(self.root), only=["bindings"], force=True)
        return next(iter(made.artifacts.values()))

    def place(self, name: str) -> dict[str, Any]:
        """Find the file and the field of a table or column.

        By its name in the database, as the manifest gives it to others, or
        by the name people use, as in a request for a term.
        """
        project = reader.load(self.root)
        for listed in json.loads(self.manifest())["tables"]:
            table = project.model.table(listed["model"])
            if table is None or table.name not in project.files:
                continue
            found = {
                "file": project.files[table.name],
                "path": [],
            }
            if name in {listed["name"], table.name}:
                return found
            for column in table.columns:
                if name in {
                    f"{listed['name']}.{column.physical}",
                    str(column),
                }:
                    return {**found, "path": list(project.path_of(column))}
        msg = f"there is no table or column {name} here"
        raise EditError(msg)

    def _path(self, file: str) -> pathlib.Path:
        if FILE.fullmatch(file) is None:
            msg = f"{file} is not a file this editor changes"
            raise EditError(msg)
        path = self.root / file
        if not path.resolve().is_relative_to(self.root.resolve()):
            msg = f"{file} is outside this project"
            raise EditError(msg)
        return path

    # --- what it would be --------------------------------------------------

    def preview(
        self, file: str, data: Mapping[str, Any], was: str | None = None
    ) -> dict[str, Any]:
        """Say what a file would be with this in it, and what is wrong.

        ``was`` is the file the form was filled from, if there is one yet.
        """
        self._path(file)
        plain, twice = _close(data)
        old = self._path(was) if was else None
        text = _written(
            old.read_text(encoding="utf-8") if old and old.is_file() else "",
            plain,
        )
        project = self._with(file, text, was)
        model = project.model
        table = next(
            (t for t in model.tables if project.files.get(t.name) == file), None
        )
        listed = project.codes.get(file)
        folder = (
            project.folders.get(reader.folder_of(file))
            if file in project.described
            else None
        )
        shown = (
            table
            or folder
            or (model.enum(str(listed.data.get("codes"))) if listed else None)
        )
        findings = [_finding(p, "error") for p in twice]
        findings += [
            _finding(p, p.severity) for p in project.problems.get(file, ())
        ]
        findings += [
            {
                "path": list(i.subject.path),
                "message": i.message,
                "severity": str(i.severity),
                "missing": False,
                "page": i.rule.page,
                # The rule to skip here, if it can be.
                "skip": i.code if checks.skippable(i.rule) else "",
            }
            for i in api.check(model).issues
            if isinstance(i.subject, Place)
            and i.subject.file == file
            and i.code not in {"P001", "P002"}
        ]
        findings += _blocked(project, file)
        return {
            "text": text,
            "html": site.preview(model, shown) if shown else "",
            "findings": findings,
            "suggestions": _suggestions(project, table) if table else {},
            "asked": _requests(project, table) if table else {},
            "tried": tryout.tried(model, plain),
            "gaps": _gaps(project, folder.path) if folder else [],
        }

    def _with(
        self, file: str, text: str, was: str | None = None
    ) -> reader.Project:
        """Read the project as if one file already held ``text``."""
        settings = source.read(self.root / reader.PROJECT)
        texts = reader.texts(self.root)
        texts.pop(was or file, None)
        texts[file] = text
        return reader.build(self.root, settings, dict(sorted(texts.items())))

    def requirements(self, said: Mapping[str, Any]) -> dict[str, Any]:
        """Say what asking for this would mean for the tables there are."""
        path = self.root / reader.PROJECT
        text = self._settings(said)
        settings = source.parse(path, text)
        project = reader.build(self.root, settings, reader.texts(self.root))
        return {
            "text": text,
            "findings": [
                _finding(p, p.severity)
                for p in project.problems[reader.PROJECT]
            ],
            "gaps": _gaps(project, ""),
        }

    def _settings(self, said: Mapping[str, Any]) -> str:
        text = (self.root / reader.PROJECT).read_text(encoding="utf-8")
        return merge.replace(text, "requirements", _trim(said))

    # --- saving ------------------------------------------------------------

    def save(
        self,
        file: str,
        data: Mapping[str, Any],
        opened: str | None,
        was: str | None = None,
    ) -> dict[str, Any]:
        """Write a file, unless somebody else changed it in the meantime.

        ``opened`` is the hash of the text the form was filled from, or
        ``None`` for a new file. ``was`` is where that text is, for a table
        that goes to another folder.
        """
        path = self._path(file)
        old = self._path(was) if was else path
        plain, twice = _close(data)
        if twice:
            raise EditError(twice[0].message)
        if path.exists() and (opened is None or old != path):
            msg = f"there already is a file {file}; choose another name"
            raise EditError(msg)
        before = ""
        if opened is not None:
            before = _unchanged(old, was or file, opened)
        text = _written(before, plain)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if old != path and opened is not None:
            old.unlink()  # what it held is in the new place now
        return {"file": file, "hash": _hash(text)}

    def rename(
        self,
        file: str,
        name: str,
        title: str,
        opened: str | None,
        *,
        only_say: bool = False,
    ) -> dict[str, Any]:
        """Give a table, a code list or a folder another name everywhere.

        With ``only_say``, say what would change and change nothing.
        """
        path = self._path(file)
        if opened is not None:
            _unchanged(path, file, opened)
        project = reader.load(self.root)
        title = " ".join(title.split())
        try:
            if path.name == reader.FOLDER:
                here = reader.folder_of(file)
                if only_say:
                    return {"file": file, "physical": [], "users": []}
                to = changes.rename_folder(project, here, name, title)
                file = f"tables/{to}/{reader.FOLDER}"
                return {"file": file, "physical": [], "users": []}
            change = changes.rename(project, file, name, title)
        except changes.ChangeError as exc:
            raise EditError(str(exc)) from exc
        if not only_say:
            change.write(self.root)
        return {
            "file": change.file,
            "physical": change.physical,
            "users": change.users,
        }

    def rename_column(
        self, file: str, given: Mapping[str, Any], opened: str | None
    ) -> dict[str, Any]:
        """Give a column, a measure or a role another name everywhere.

        ``given`` is what the form sends: the section and the name it has, the
        name and title it gets, and ``only_say`` to change nothing yet.
        """
        path = self._path(file)
        if opened is None:
            msg = f"there is no file {file}"
            raise EditError(msg)
        _unchanged(path, file, opened)
        section, old, name, title = (
            " ".join(str(given.get(key) or "").split())
            for key in ("section", "old", "name", "title")
        )
        project = reader.load(self.root)
        try:
            change = columns.rename(project, file, section, old, name, title)
        except changes.ChangeError as exc:
            raise EditError(str(exc)) from exc
        if given.get("only_say") is not True:
            change.write(self.root)
        return {
            "file": file,
            "physical": change.physical,
            "users": change.users,
        }

    def delete(self, file: str, opened: str | None) -> dict[str, Any]:
        """Take a file away, and remember it to put it back."""
        path = self._path(file)
        project = reader.load(self.root)
        try:
            change = changes.delete(project, file)
        except changes.ChangeError as exc:
            raise EditError(str(exc)) from exc
        if opened is None or not path.is_file():
            msg = f"there is no file {file}"
            raise EditError(msg)
        _unchanged(path, file, opened)
        self._do(file, change)
        if path.name == reader.FOLDER and not any(path.parent.iterdir()):
            path.parent.rmdir()
        return {"file": file}

    def _do(self, file: str, change: changes.Change) -> None:
        """Make a change, and remember what was there to put it back."""
        paths = {*change.texts, *change.gone}
        before = {rel: self._now(rel) for rel in paths}
        change.write(self.root)
        self._kept[file] = _Kept(before, {rel: self._now(rel) for rel in paths})

    def _now(self, rel: str) -> str | None:
        path = self.root / rel
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def restore(self, file: str) -> dict[str, Any]:
        """Put back what was deleted or undone, just as it was."""
        kept = self._kept.get(file)
        if kept is None or any(
            self._now(rel) != text for rel, text in kept.after.items()
        ):
            msg = f"{file} cannot be put back"
            raise EditError(msg)
        back = {r: t for r, t in kept.before.items() if t is not None}
        gone = [
            r
            for r, text in kept.after.items()
            if r not in back and text is not None
        ]
        changes.Change(texts=back, gone=gone).write(self.root)
        del self._kept[file]
        return {"file": file, "now": file}

    # --- since the last commit ---------------------------------------------

    def differing(self) -> list[pending.Pending] | None:
        """List what differs from the last commit, or from what was given."""
        if self.before is None:
            return pending.since_commit(self.root)
        return pending.since(self.root, self.before)

    def changes(self) -> dict[str, Any]:
        """List what differs from the last commit, by table."""
        found = self.differing()
        if found is None:
            return {"committed": False, "changes": []}
        groups = reader.load(self.root).groups if found else ()
        return {
            "committed": True,
            "changes": [
                {
                    "file": p.file,
                    "title": p.title,
                    "kind": p.kind,
                    "state": p.state,
                    "once": p.once,
                    "what": pending.differences(p, groups),
                }
                for p in found
            ],
        }

    def undo(self, file: str, *, only_say: bool = False) -> dict[str, Any]:
        """Put a file back as it was in the last commit.

        ``now`` is where it is afterwards. ``with`` are the titles of what
        goes back with it, as one would be a mistake without the other.
        """
        found = self.differing() or []
        project = reader.load(self.root)
        try:
            change, also = pending.undo(project, found, file)
        except changes.ChangeError as exc:
            raise EditError(str(exc)) from exc
        if not only_say:
            self._do(file, change)
        now = next(p.was for p in found if p.file == file)
        return {"file": file, "now": now, "with": [p.title for p in also]}

    def places(self) -> dict[str, Any]:
        """List every column to go to, with all that people call it."""
        project = reader.load(self.root)
        model = project.model
        also: dict[str, list[str]] = {
            file: _codes(doc.data) for file, doc in project.codes.items()
        }
        columns = []
        for table in model.tables:
            if table.is_imported or table.name not in project.files:
                continue
            file = project.files[table.name]
            also[file] = [table.physical, *words.known_as(model, table)]
            columns += [
                {
                    "title": words.title(column),
                    "in": words.title(table),
                    "file": file,
                    "path": list(project.path_of(column)),
                    "also": [column.physical, *words.known_as(model, column)],
                    "about": " ".join(column.description.split()),
                }
                for column in table.columns
                if not words.is_machinery(column)
            ]
        return {"also": also, "columns": columns}

    def save_requirements(
        self, said: Mapping[str, Any], opened: str
    ) -> dict[str, Any]:
        """Write ``requirements:`` into ``varda.yaml``, and nothing else."""
        path = self.root / reader.PROJECT
        _unchanged(path, reader.PROJECT, opened)
        text = self._settings(said)
        path.write_text(text, encoding="utf-8")
        return {"file": reader.PROJECT, "hash": _hash(text)}


# ---------------------------------------------------------------------------
# Between the file and the form
# ---------------------------------------------------------------------------


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _unchanged(path: pathlib.Path, file: str, opened: str) -> str:
    """Read a file that must still hold what the form was filled from."""
    if not path.exists():
        msg = f"{file} was removed since you opened it"
        raise StaleError(msg)
    now = path.read_text(encoding="utf-8")
    if _hash(now) != opened:
        msg = (
            f"{file} was changed outside this window since you opened it; "
            "open it again to see that, then make your change"
        )
        raise StaleError(msg)
    return now


def _dates(table: Table) -> list[tuple[str, str, bool]]:
    """List the dates of a dimension, and which one it is known by.

    What a link to a version can go by. That it is known by two columns says
    of neither that it is *the* date.
    """
    if not table.is_dimension:
        return []
    keys = table.natural_keys
    return [
        (c.name, words.title(c), keys == (c,))
        for c in table.columns
        if analysis.is_dated(c) and c.role in {"NATURAL_KEY", "ATTRIBUTE"}
    ]


def _shown(project: reader.Project) -> list[tuple[str, Field, str]]:
    """List the own fields to group tables by: key, field and annotation."""
    return [
        (f"{g.name}.{f.name}", f, f"{g.name}:{f.name}")
        for g in project.groups
        for f in g.table.values()
        if f.show == "badge"
    ]


def _folder(project: reader.Project, folder: reader.Folder) -> dict[str, Any]:
    """Describe a folder: what its tables get, and what they are asked."""
    given: dict[str, dict[str, Any]] = {}
    for (group, name), path in folder.given_by.items():
        source_of = project.folders[path]
        given.setdefault(group, {})[name] = {
            "value": folder.defaults[group][name],
            "from": source_of.title if path else "the project",
        }
    return {
        "path": folder.path,
        "title": folder.title,
        "description": folder.description,
        "described": folder.file in project.described,
        "defaults": given,
        "levels": _levels(project, folder.needs),
    }


def _levels(
    project: reader.Project, needs: fields.Needs
) -> dict[str, dict[str, str]]:
    """Say how much each field is asked for, by kind of file.

    Under ``table`` is what holds for a table of any kind, which is what a
    folder inside this one starts from.
    """
    out: dict[str, dict[str, str]] = {}
    known = fields.parts(project.groups)
    for kind in ("table", *fields.KINDS, "codes"):
        here: dict[str, str] = {}
        sections = ("values",) if kind == "codes" else tuple(fields.SECTIONS)
        for part in (kind, *sections):
            if part == "values" and kind != "codes":
                continue
            of = "table" if part in {"table", *fields.KINDS} else part
            lead = "" if part == kind else f"{part}."
            on = kind if kind in fields.KINDS else ""
            for name, found in known[part].items():
                if isinstance(found, Mapping):
                    for n, f in found.items():
                        level = needs.level(f, of, on, name)
                        here[f"{lead}{name}.{n}"] = level
                else:
                    here[f"{lead}{name}"] = needs.level(found, of, on)
        out[kind] = here
    return out


def _row(declared: Field, path: tuple[str, ...]) -> dict[str, Any]:
    return {
        "path": list(path),
        "title": declared.title,
        "help": declared.help,
        "locked": declared.locked,
    }


def _blocked(project: reader.Project, file: str) -> list[dict[str, Any]]:
    """Say of a draft which finished tables cannot do without it."""
    if file not in project.drafts:
        return []
    users = [
        changes.title_of(project, rel)
        for rel in changes.used_by(project, file)
        if rel not in project.drafts
    ]
    if not users:
        return []
    verb, of = ("use", "aren't drafts") if users[1:] else ("uses", "isn't one")
    message = (
        f"{words.listed(users)} {verb} this draft and {of}, so nothing can be "
        "generated until this table is finished"
    )
    return [_finding(Problem(("draft",), message), "error")]


def _gaps(project: reader.Project, folder: str) -> list[dict[str, Any]]:
    """Count what is not filled in yet, by table, in a folder or below it."""
    out = []
    for name, rel in project.files.items():
        inside = f"{reader.folder_of(rel)}/"
        if folder and not inside.startswith(f"{folder}/"):
            continue
        found = [p for p in project.problems[rel] if p.missing]
        table = project.model.table(name)
        if found and table is not None:
            wrong = [
                ".".join((*p.path, p.missing))
                for p in found
                if p.severity == "error"
            ]
            out.append(
                {
                    "file": rel,
                    "title": words.title(table),
                    "draft": rel in project.drafts,
                    "required": wrong,
                    "recommended": len(found) - len(wrong),
                }
            )
    return sorted(
        out, key=lambda g: (g["draft"], -len(g["required"]), g["title"])
    )


def _field(declared: Field) -> dict[str, Any]:
    out = dataclasses.asdict(declared)
    # In a list, because a browser reorders the keys of an object that are
    # numbers, and the order of choices is the author's.
    out["choices"] = [
        [value, declared.labels.get(value, value), said]
        for value, said in declared.choices.items()
    ]
    out["kinds"] = list(declared.kinds)
    return out


def _open(data: Mapping[str, Any]) -> dict[str, Any]:
    """Give a file to the form: every entry a pair of its name and details."""
    out = dict(data)
    for section, short in ENTRIES.items():
        found = data.get(section)
        if isinstance(found, Mapping):
            out[section] = [
                [
                    name,
                    dict(details)
                    if isinstance(details, Mapping)
                    else ({} if details is None else {short: details}),
                ]
                for name, details in found.items()
            ]
    return out


def _close(
    data: Mapping[str, Any],
) -> tuple[dict[str, Any], list[Problem]]:
    """Read a form back: pairs as names, short forms short, in one order."""
    problems: list[Problem] = []
    plain: dict[str, Any] = {}
    for key, value in data.items():
        short = ENTRIES.get(key)
        if short is None or not isinstance(value, list):
            kept = _trim(value)
        else:
            entries: dict[str, Any] = {}
            for name, details in value:
                if name in entries:
                    message = f"{name} is used twice in this table"
                    problems.append(Problem((key, name), message))
                    continue
                found = _trim(details) or {}
                entries[str(name)] = (
                    found[short] if set(found) == {short} else found or None
                )
            kept = entries
        if kept not in (None, "", [], {}):
            plain[key] = kept
    first = [k for k in ORDER if k in plain]
    last = [k for k in LAST if k in plain]
    own = [k for k in plain if k not in {*first, *last}]
    if "dimension" in plain and "dimensions" in last:
        # On a dimension its attributes say more than what it references.
        last.remove("dimensions")
        at = last.index("attributes") + 1 if "attributes" in last else 0
        last.insert(at, "dimensions")
    return {k: plain[k] for k in (*first, *own, *last)}, problems


def rewritten(before: str, data: Mapping[str, Any]) -> str:
    """Write a file's data over its text, as saving it in the form does."""
    return _written(before, _close(_open(data))[0])


def _written(before: str, plain: dict[str, Any]) -> str:
    """Write what the form holds over what the file had."""
    had = source.parse(pathlib.Path(), before).data
    for section, short in ENTRIES.items():
        old, new = had.get(section), plain.get(section)
        if isinstance(old, Mapping) and isinstance(new, Mapping):
            # The form gives `code` for `{type: code}`, which says the same.
            plain[section] = {
                name: old[name]
                if name in old and old[name] == {short: details}
                else details
                for name, details in new.items()
            }
    return merge.update(before, plain)


#: The fields in which an empty text is a value.
_EMPTY_COUNTS = frozenset(
    name
    for part in fields.core().values()
    for name, declared in part.items()
    if declared.empty
)


def _trim(value: Any) -> Any:
    """Leave out whatever the form left empty."""
    if isinstance(value, str):
        return " ".join(value.split()) or None
    if isinstance(value, Mapping):
        kept = {
            str(k): (v if v or v == "" else None)
            if k in _EMPTY_COUNTS
            else _trim(v)
            for k, v in value.items()
        }
        return {k: v for k, v in kept.items() if v is not None} or None
    if isinstance(value, Sequence):
        return [v for v in map(_trim, value) if v is not None] or None
    return value


def _finding(problem: Problem, severity: str) -> dict[str, Any]:
    path = list(problem.path)
    if problem.missing:
        path.append(problem.missing)
    return {
        "path": path,
        "message": problem.message,
        "severity": severity,
        "missing": bool(problem.missing),
    }


def _suggestions(
    project: reader.Project, table: Table
) -> dict[str, dict[str, str]]:
    """Propose what an element may mean, by the path of its field."""
    bind.Settings.read(project.registry.config)
    out: dict[str, dict[str, str]] = {}
    paths = {str(table): (), **_columns(project, table)}
    plan = suggest.plan(project.model)
    for found in plan.found:
        if found.where in paths:
            out[".".join((*paths[found.where], "means"))] = {
                "term": found.written,
                "grade": "close" if found.close else "is",
                "why": found.why,
            }
    for where, why in plan.declined:
        if where in paths:
            out[".".join((*paths[where], "means"))] = {"declined": why}
    return out


def _requests(
    project: reader.Project, table: Table
) -> dict[str, dict[str, str]]:
    """Say what is asked of the vocabulary, by the path of its field.

    As the manifest does, and ``near``: something the table means already,
    so whoever starts the term starts it among its neighbours.
    """
    places: list[tuple[Table | Column, tuple[str, ...]]] = [(table, ())]
    places += [(c, path) for c in table.columns if (path := project.path_of(c))]
    known = [
        said
        for element, _ in places
        for said in (element.uri, *(i for _, i in element.mappings.items()))
        if said
    ]
    near = next((project.model.expand(k) or k for k in known), "")
    return {
        ".".join((*path, "means")): {
            "id": str(element),
            "asked": bind.request(element),
            "near": near,
        }
        for element, path in places
        if element.unbound == UnboundReason.PENDING
    }


def _columns(
    project: reader.Project, table: Table
) -> dict[str, tuple[str, ...]]:
    """Find where each column is in its table's file, if it is in it."""
    found = {str(c): project.path_of(c) for c in table.columns}
    return {where: path for where, path in found.items() if path}
