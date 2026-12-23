"""What the browser editor asks for: a project, a file, and what it would be.

Apart from the server, so every answer can be tested without one. Everything
the form shows comes from the field definitions and everything it saves goes
through the writer, so the form and the file are two views of one thing.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from varda import api, bind, suggest
from varda.snapshot import Place, Table

from . import fields, reader, schema, site, source, words
from .source import Problem

if TYPE_CHECKING:
    import pathlib

    from .fields import Field

#: The files the editor may read and write, and nothing else.
FILE = re.compile(r"(tables|codes)/[a-z][a-z0-9_]*\.yaml")

#: The sections that are names with details, and each one's short form.
ENTRIES = {
    "dimensions": "to",
    "columns": "type",
    "measures": "type",
    "drill": "path",
    "values": "title",
}

#: The order a table's fields are written in; a project's own groups come
#: before the dimensions, columns and measures.
ORDER = (
    *("codes", "dimension", "fact", "bridge", "title", "description"),
    *("kind", "history", "sum", "grain", "unique", "stored_as"),
    *("keys", "key", "surrogate_key", "durable_key", "versioned_by"),
    *("means", "also_called"),
)
LAST = ("dimensions", "columns", "measures", "values", "drill", "examples")


class EditError(Exception):
    """A request the editor turns down, with a reason for the person."""


class StaleError(EditError):
    """The file changed since it was opened."""


class Editor:
    """Answers for one project, read from its folder every time.

    Reading it takes a few hundredths of a second, and means a change made
    in another editor is never missed.
    """

    def __init__(self, root: pathlib.Path) -> None:
        """Edit the project in ``root``."""
        self.root = root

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
                    "open": counts.get(project.files[t.name], 0),
                    "links": [
                        c.references.name
                        for c in t.foreign_keys
                        if c.references is not None
                    ],
                }
                for t in model.tables
            ],
            "codes": [
                {
                    "file": rel,
                    "name": str(doc.data.get("codes") or rel),
                    "title": words.spoken(str(doc.data.get("codes") or rel)),
                    "description": str(doc.data.get("description") or ""),
                    "open": counts.get(rel, 0),
                }
                for rel, doc in project.codes.items()
            ],
            "broken": [
                {"file": rel, "message": p.message, "line": p.line}
                for rel, found in project.problems.items()
                for p in found
                if rel not in project.files.values() and p.severity == "error"
            ],
            "fields": {
                part: [_field(f) for f in found.values()]
                for part, found in core.items()
            },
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
            "defaults": dict(project.defaults),
            "types": self._types(project),
            "terms": self._terms(project),
            "grades": list(fields.GRADES),
            "reasons": fields.REASONS,
            "takes": list(fields.TAKES),
            "versions": list(fields.VERSION_COLUMNS),
        }

    @staticmethod
    def _types(project: reader.Project) -> dict[str, list[dict[str, str]]]:
        named = [
            {"name": n, "title": words.spoken(n), "help": schema.type_help(t)}
            for n, t in project.types.items()
        ]
        lists = [
            {
                "name": e.name,
                "title": words.spoken(e.name),
                "help": ", ".join(e.codes[:6]),
            }
            for e in project.model.enums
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
            "comments": source.has_comments(doc.text),
            "readable": not doc.problems,
        }

    def _path(self, file: str) -> pathlib.Path:
        if FILE.fullmatch(file) is None:
            msg = f"{file} is not a file this editor changes"
            raise EditError(msg)
        return self.root / file

    # --- what it would be --------------------------------------------------

    def preview(self, file: str, data: Mapping[str, Any]) -> dict[str, Any]:
        """Say what a file would be with this in it, and what is wrong."""
        self._path(file)
        plain, twice = _close(data)
        text = source.write(plain)
        project = self._with(file, text)
        model = project.model
        table = next(
            (t for t in model.tables if project.files[t.name] == file), None
        )
        listed = project.codes.get(file)
        shown = table or (
            model.enum(str(listed.data.get("codes"))) if listed else None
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
            }
            for i in api.check(model).issues
            if isinstance(i.subject, Place)
            and i.subject.file == file
            and i.code not in {"P001", "P002"}
        ]
        return {
            "text": text,
            "html": site.preview(model, shown) if shown else "",
            "findings": findings,
            "suggestions": _suggestions(project, table) if table else {},
        }

    def _with(self, file: str, text: str) -> reader.Project:
        """Read the project as if one file already held ``text``."""
        settings = source.read(self.root / reader.PROJECT)
        texts = reader.texts(self.root)
        texts[file] = text
        return reader.build(self.root, settings, dict(sorted(texts.items())))

    # --- saving ------------------------------------------------------------

    def save(
        self, file: str, data: Mapping[str, Any], opened: str | None
    ) -> dict[str, Any]:
        """Write a file, unless somebody else changed it in the meantime.

        ``opened`` is the hash of the text the form was filled from, or
        ``None`` for a new file.
        """
        path = self._path(file)
        plain, twice = _close(data)
        if twice:
            raise EditError(twice[0].message)
        header = ""
        if path.exists():
            now = path.read_text(encoding="utf-8")
            if opened is None:
                msg = f"there already is a file {file}; choose another name"
                raise EditError(msg)
            if _hash(now) != opened:
                msg = (
                    f"{file} was changed outside this window since you "
                    "opened it; open it again to see that, then make your "
                    "change"
                )
                raise StaleError(msg)
            header = source.header_of(now)
        elif opened is not None:
            msg = f"{file} was removed since you opened it"
            raise StaleError(msg)
        text = source.write(plain, header)
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return {"file": file, "hash": _hash(text)}


# ---------------------------------------------------------------------------
# Between the file and the form
# ---------------------------------------------------------------------------


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _field(declared: Field) -> dict[str, Any]:
    out = dataclasses.asdict(declared)
    # Pairs, because a browser reorders the keys of an object that are
    # numbers, and the order of choices is the author's.
    out["choices"] = list(declared.choices.items())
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
        # On a dimension its own columns say more than what it links to.
        last.remove("dimensions")
        at = last.index("columns") + 1 if "columns" in last else 0
        last.insert(at, "dimensions")
    return {k: plain[k] for k in (*first, *own, *last)}, problems


def _trim(value: Any) -> Any:
    """Leave out whatever the form left empty."""
    if isinstance(value, str):
        return " ".join(value.split()) or None
    if isinstance(value, Mapping):
        kept = {str(k): _trim(v) for k, v in value.items()}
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
    settings = bind.Settings.read(project.registry.config)
    out: dict[str, dict[str, str]] = {}
    for found in suggest.plan(project.model, settings).found:
        if found.table != table.name:
            continue
        path: tuple[str, ...] = ()
        if found.column is not None:
            column = table.column(found.column)
            if column is None:
                continue
            path = project.path_of(column)
            if not path:
                continue
        close = found.slot == "close_mappings"
        out[".".join((*path, "means"))] = {
            "term": found.written,
            "grade": "close" if close else "is",
            "why": found.why,
        }
    return out
