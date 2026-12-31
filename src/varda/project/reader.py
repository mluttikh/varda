"""Building the model from table files.

The one module that turns them into a :class:`~varda.snapshot.Model`, and
lenient about it: whatever is wrong stays a problem with a place, and as much
of the model as can be read is built, so an editor can show a half-finished
table.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any

from varda import bind
from varda.analysis import physical_name
from varda.registry import (
    RESERVED_PREFIXES,
    Config,
    Registry,
    installed,
    varda_extension,
)
from varda.snapshot import (
    Additivity,
    Annotations,
    Column,
    ColumnRole,
    Enumeration,
    FactType,
    Hierarchy,
    HierarchyKind,
    Level,
    Mappings,
    Model,
    PermissibleValue,
    Ref,
    ReferencedKey,
    SemiAdditiveAggregate,
    SlowlyChangingType,
    Table,
    TableRole,
    UnboundReason,
    UniqueKey,
    Unit,
    expand_iri,
)

from . import checks, codeowners, fields, source, words
from . import shared as sharing
from .fields import Field, Group, Names, Needs
from .shared import Lent, Shared
from .source import Path, Problem, Source

if TYPE_CHECKING:
    from collections.abc import Iterator

    from varda.ext import Extension

PROJECT = "varda.yaml"
#: What a folder of tables says for all of them. Sorts before the tables,
#: and can be no table's own file.
FOLDER = "_folder.yaml"

ROLES = {
    "dimension": TableRole.DIMENSION,
    "fact": TableRole.FACT,
    "bridge": TableRole.BRIDGE,
}
#: What a table's name starts with in the database, unless ``naming:`` says.
NAMING = {"dimension": "dim_", "fact": "fct_", "bridge": "bridge_"}
#: How ``naming:`` names the keys varda adds, by what each may have in it:
#: the role of a reference, and the name in the database of the dimension.
KEY_NAMING = {
    "surrogate_key": ("{table}",),
    "reference": ("{role}", "{table}"),
}
FACT_TYPES = {
    "transaction": FactType.TRANSACTION,
    "periodic_snapshot": FactType.PERIODIC_SNAPSHOT,
    "accumulating_snapshot": FactType.ACCUMULATING_SNAPSHOT,
    "factless": FactType.FACTLESS,
}
SCD_TYPES = {
    0: SlowlyChangingType.TYPE_0,
    1: SlowlyChangingType.TYPE_1,
    2: SlowlyChangingType.TYPE_2,
}
ADDITIVITY = {
    "additive": Additivity.ADDITIVE,
    "semi_additive": Additivity.SEMI_ADDITIVE,
    "non_additive": Additivity.NON_ADDITIVE,
}
REASONS = {
    "technical": UnboundReason.TECHNICAL,
    "external": UnboundReason.EXTERNAL,
    "out_of_scope": UnboundReason.OUT_OF_SCOPE,
}

#: The columns varda adds to a versioned dimension: role, type, whether it
#: is always filled in, and what to say when nobody described it.
VERSIONS: dict[str, tuple[ColumnRole, str, bool, str]] = {
    "valid_from": (
        ColumnRole.VERSION_START,
        "timestamp",
        True,
        "Start of this version's period, inclusive.",
    ),
    "valid_to": (
        ColumnRole.VERSION_END,
        "timestamp",
        False,
        "End of this version's period, exclusive; open if null.",
    ),
    "is_current": (
        ColumnRole.IS_CURRENT,
        "boolean",
        True,
        "Flags the version in force now.",
    ),
    "version_number": (
        ColumnRole.VERSION_NUMBER,
        "integer",
        True,
        "Counts this entity's versions, from 1.",
    ),
}
VERSIONED_BY = ("valid_from", "valid_to", "is_current")

PROJECT_KEYS = (
    "name",
    "title",
    "description",
    "iri",
    "version",
    "license",
    "sources",
    "site",
    "web_editor",
    "naming",
    "types",
    "defaults",
    "requirements",
    "shared",
    "codeowners",
    "vocabulary",
    "prefixes",
    "options",
    "output",
    "generators",
    "rules",
    "extensions",
)
FOLDER_KEYS = ("title", "description", "defaults", "requirements")
VOCABULARY_KEYS = ("pinned", "releases", "standard", "language")
RULES_KEYS = ("skip", "severity")
#: What the address of a website looks like.
ADDRESS = re.compile(r"https?://[^\s/]+")

#: What a setting has to hold, for those everything here is read with.
SETTING_SHAPES: tuple[tuple[Path, str], ...] = (
    *(
        ((key,), "text")
        for key in ("name", "title", "description", "iri", "version", "site")
    ),
    *(
        ((key,), "names")
        for key in ("naming", "types", "vocabulary", "prefixes", "rules")
    ),
    (("extensions",), "list"),
    (("vocabulary", "pinned"), "names"),
    (("vocabulary", "releases"), "names"),
    (("vocabulary", "standard"), "list"),
    (("vocabulary", "language"), "text"),
    (("rules", "skip"), "list"),
    (("rules", "severity"), "names"),
)
_SHAPES = {
    "text": "write a piece of text here",
    "list": "write a list here, as in [one, two]",
    "names": "write names here, each with what it is, as in {name: value}",
}


@dataclass(frozen=True)
class Credit:
    """The license of the data, or one of the sources it comes from."""

    title: str
    #: Its address, or ``""``.
    url: str = ""

    @classmethod
    def read(cls, said: Any) -> Credit | None:
        """Read one as it is written, or ``None`` when it isn't one."""
        if not isinstance(said, Mapping) or not said.get("title"):
            return None
        url = str(said.get("url") or "").strip()
        return cls(
            " ".join(str(said["title"]).split()),
            url if ADDRESS.match(url) else "",
        )

    def data(self) -> dict[str, str]:
        """Give it as ``bindings.json`` has it."""
        return {"title": self.title} | ({"url": self.url} if self.url else {})


@dataclass(frozen=True)
class Folder:
    """One folder of tables, and what holds for every table in it.

    ``tables/`` itself is the folder with no path, and stands for what
    ``varda.yaml`` says of the whole project.
    """

    path: str
    title: str
    description: str = ""
    #: The values its tables get, those from the folders around it included.
    defaults: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    #: Which folder each of those is from, by group and field.
    given_by: Mapping[tuple[str, str], str] = field(default_factory=dict)
    needs: Needs = field(default_factory=Needs)

    @property
    def file(self) -> str:
        """The file that describes it."""
        return f"tables/{self.path}/{FOLDER}" if self.path else PROJECT


def folder_of(rel: str) -> str:
    """Read which folder a table or a code list is in: ``""`` for none.

    ``tables/transport`` and ``codes/transport`` are one folder.
    """
    return "/".join(rel.split("/")[1:-1])


@dataclass
class Project:
    """A folder of table files, read, with everything wrong in it."""

    root: pathlib.Path
    settings: Source
    groups: tuple[Group, ...]
    #: Every table file, by its path from the root.
    tables: dict[str, Source]
    codes: dict[str, Source]
    registry: Registry
    #: What is wrong with the files themselves, by file.
    problems: dict[str, list[Problem]] = field(default_factory=dict)
    #: The files that describe a folder, and each folder by its path.
    described: dict[str, Source] = field(default_factory=dict)
    folders: dict[str, Folder] = field(default_factory=dict)
    #: What other projects give this one.
    shared: Shared = field(default_factory=Shared)
    #: The model of every file, drafts included: for the form and the site.
    model: Model = field(init=False)
    #: Each table's file, by the table's name.
    files: dict[str, str] = field(default_factory=dict)

    @property
    def title(self) -> str:
        """What people call the project."""
        data = self.settings.data
        name = str(data.get("name") or self.root.name)
        return str(data.get("title") or words.spoken(name))

    @property
    def site(self) -> str:
        """The address of its documentation site, ending in ``/``, or ``""``."""
        said = str(self.settings.data.get("site") or "").strip()
        return f"{said.rstrip('/')}/" if ADDRESS.match(said) else ""

    @property
    def license(self) -> Credit | None:
        """What others may use the data under."""
        return Credit.read(self.settings.data.get("license"))

    @property
    def sources(self) -> tuple[Credit, ...]:
        """Where the data comes from, for a source that asks for credit."""
        said = self.settings.data.get("sources")
        found = map(Credit.read, said if isinstance(said, list) else ())
        return tuple(x for x in found if x)

    @property
    def web_editor(self) -> bool:
        """Whether the editor is on that site too."""
        return bool(self.settings.data.get("web_editor"))

    @property
    def sign_in(self) -> str:
        """The address of the service to sign in to GitHub with, or ``""``."""
        said = self.settings.data.get("web_editor")
        found = said.get("sign_in") if isinstance(said, Mapping) else None
        return str(found or "").strip().rstrip("/")

    @property
    def types(self) -> dict[str, dict[str, Any]]:
        """The named types, each as the column details it stands for.

        One of this project goes before one of the same name it is given.
        """
        found = self.settings.data.get("types") or {}
        given: dict[str, dict[str, Any]] = {}
        for project in self.shared.projects.values():
            given = {**project.types, **given}
        return given | {
            str(name): dict(raw) if isinstance(raw, Mapping) else {"type": raw}
            for name, raw in found.items()
        }

    @cached_property
    def names(self) -> Names:
        """What a field may refer to."""
        return Names(
            dimensions=[
                str(s.data["dimension"])
                for s in self.tables.values()
                if isinstance(s.data.get("dimension"), str)
            ]
            + [n for n, t in self.shared.tables.items() if t.kind != "bridge"],
            types=[
                *self.types,
                *self.shared.codes,
                *(
                    str(s.data["codes"])
                    for s in self.codes.values()
                    if isinstance(s.data.get("codes"), str)
                ),
            ],
            bound=[
                str(s.data["codes"])
                for s in self.codes.values()
                if isinstance(s.data.get("codes"), str) and _bound(s.data)
            ]
            + [n for n, c in self.shared.codes.items() if _bound(c.doc.data)],
            measured=[
                str(s.data["codes"])
                for s in self.codes.values()
                if isinstance(s.data.get("codes"), str)
                and fields.has_units(s.data)
            ]
            + [
                n
                for n, c in self.shared.codes.items()
                if fields.has_units(c.doc.data)
            ],
            given=self.types,
            groups=self.groups,
        )

    @cached_property
    def drafts(self) -> frozenset[str]:
        """The files of the tables somebody is still working on."""
        return frozenset(
            r for r, s in self.tables.items() if s.data.get("draft") is True
        )

    @cached_property
    def final(self) -> Model:
        """The model without the drafts: what is checked and generated."""
        if not self.drafts:
            return self.model
        described = set(self.files.values()) - self.drafts
        return _model(
            self, {r: s for r, s in self.tables.items() if r in described}
        )

    def data_of(self, table: Table) -> Mapping[str, Any]:
        """Return a table's file as written, in whichever project it is."""
        lent = self.lent(table)
        if lent is not None:
            return lent.doc.data
        return self.tables[self.files[table.name]].data

    def lent(self, table: Table) -> Lent | None:
        """Return the file of another project a table is from, if it is."""
        return self.shared.tables[table.name] if table.is_imported else None

    def is_draft(self, table: Table) -> bool:
        """Say whether somebody is still working on a table."""
        lent = self.lent(table)
        if lent is not None:
            return lent.is_draft
        return self.files[table.name] in self.drafts

    def folder(self, table: Table) -> Folder:
        """Return the folder one of this project's own tables is in."""
        return self.folders[folder_of(self.files[table.name])]

    def path_of(self, column: Column) -> Path:
        """Say where in its file a column is written, or comes from."""
        return column_path(self.data_of(column.table), column.name)

    def exemptions(self, table: Table) -> dict[Path, dict[str, str]]:
        """List the rules a table skips, by where it says so, with why."""
        data = self.data_of(table)
        said: dict[Path, Any] = {(): data.get("skip")}
        for part in fields.SECTIONS:
            found = data.get(part)
            for name, details in (
                found.items() if isinstance(found, Mapping) else ()
            ):
                if isinstance(details, Mapping):
                    said[part, str(name)] = details.get("skip")
        out = {}
        for path, skipped in said.items():
            reasons = {
                str(code): " ".join(why.split())
                for code, why in (
                    skipped.items() if isinstance(skipped, Mapping) else ()
                )
                if isinstance(why, str) and why.strip()
            }
            if reasons:
                out[path] = reasons
        return out

    def meaning(self, value: Any) -> list[tuple[str, str]]:
        """Read ``means`` as pairs of how close, and which term."""
        if isinstance(value, str):
            return [("is", value)]
        if not isinstance(value, Mapping):
            return []
        return [
            (grade, term)
            for grade in ("is", *fields.GRADES)
            for term in _listed(value.get(grade))
        ]


def is_project(path: str | pathlib.Path) -> bool:
    """Say whether a path is a project: its folder, or its ``varda.yaml``."""
    found = pathlib.Path(path)
    return found.name == PROJECT or (found / PROJECT).is_file()


def load(
    path: str | pathlib.Path,
    above: tuple[pathlib.Path, ...] = (),
    extensions: Sequence[Extension] = (),
) -> Project:
    """Read a project from its folder, or from its ``varda.yaml``.

    ``above`` are the projects that use this one, on the way to it, and
    ``extensions`` are active besides those it names.
    """
    found = pathlib.Path(path)
    root = found.parent if found.name == PROJECT else found
    return build(
        root, source.read(root / PROJECT), texts(root), above, extensions
    )


def texts(root: pathlib.Path) -> dict[str, str]:
    """Read every table, folder and code list file, by its path from the root.

    A table may be in a folder inside ``tables/``, as deep as anybody likes,
    and a code list in one inside ``codes/``.
    """
    found = [
        *sorted((root / "tables").rglob("*.yaml")),
        *sorted((root / "codes").rglob("*.yaml")),
    ]
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in found
    }


def build(
    root: pathlib.Path,
    settings: Source,
    files: Mapping[str, str],
    above: tuple[pathlib.Path, ...] = (),
    extensions: Sequence[Extension] = (),
) -> Project:
    """Build a project from the text of its files.

    Separate from :func:`load` so an editor can ask what a file would mean
    before it is saved.
    """
    problems: dict[str, list[Problem]] = {}
    settings = _shaped(settings)
    active = [
        *installed(Config(root / PROJECT, settings.data)),
        *extensions,
    ]
    own = _own_groups(root, active, problems)
    groups = [*own, *(fields.given(e) for e in active if e.fields)]
    shared = sharing.read(root, settings.data.get(sharing.SETTING), load, above)
    problems[PROJECT] = [
        *settings.problems,
        *_check_settings(settings.data),
        *fields.check_defaults(settings.data.get("defaults"), groups),
        *fields.check_requirements(settings.data.get("requirements"), groups),
        *codeowners.check(settings.data.get("codeowners"), groups),
        *shared.problems,
    ]
    read = {rel: source.parse(root / rel, text) for rel, text in files.items()}
    described = {r: s for r, s in read.items() if r.endswith(f"/{FOLDER}")}
    project = Project(
        root=root,
        settings=settings,
        groups=tuple(groups),
        tables={
            r: s
            for r, s in read.items()
            if r.startswith("tables/") and r not in described
        },
        codes={
            r: s
            for r, s in read.items()
            if r.startswith("codes/") and r not in described
        },
        registry=_registry(root, settings, active, own, shared),
        problems=problems,
        described=described,
        shared=shared,
    )
    problems[PROJECT] += _other_prefixes(project)
    for rel, doc in described.items():
        problems[rel] = [*doc.problems, *_check_folder(doc.data, groups)]
        if not folder_of(rel):
            message = f"say this in {PROJECT}: it holds for every table"
            problems[rel] = [Problem((), message)]
        elif rel.startswith("codes/"):
            message = (
                f"say this in tables/{folder_of(rel)}/{FOLDER}: a folder is "
                "the same one for tables and for code lists"
            )
            problems[rel] = [Problem((), message)]
    project.folders = _folders(project)
    for rel, doc in project.tables.items():
        folder = project.folders[folder_of(rel)]
        given = _apply_defaults(doc.data, folder.defaults)
        wrong = list(doc.problems)
        if doc.data or not wrong:
            # What is wrong with a default is said once, where it is written.
            wrong += [
                p
                for p in fields.check_table(
                    doc.data, project.names, folder.needs
                )
                if p.path[:2] not in given
            ]
        if rel not in project.drafts:
            wrong += _on_drafts(project, doc.data)
        kind = fields.kind_of(doc.data) or ""
        wrong += sharing.clashes(shared, kind, str(doc.data.get(kind)))
        problems[rel] = wrong
    needs = project.folders[""].needs
    first: dict[str, str] = {}
    for rel, doc in project.codes.items():
        name = str(doc.data.get("codes"))
        other = first.setdefault(name, rel) if _named(doc, "codes") else rel
        problems[rel] = [
            *doc.problems,
            *fields.check_codes(doc.data, needs),
            *sharing.clashes(shared, "codes", name),
        ]
        if other != rel:
            message = f"{other} already describes a code list {name}"
            problems[rel].append(Problem(("codes",), message))
    project.model = _model(project, project.tables)
    return project


def _own_groups(
    root: pathlib.Path,
    active: Sequence[Extension],
    problems: dict[str, list[Problem]],
) -> list[Group]:
    """Read the files of ``fields/``, but for a name that is taken."""
    taken = {e.prefix: f"the extension {e.name}" for e in active if e.fields}
    out: list[Group] = []
    for path in sorted((root / "fields").glob("*.yaml")):
        group, wrong = fields.own(source.read(path))
        owner = taken.get(group.name)
        if owner is None and group.name in RESERVED_PREFIXES:
            owner = "a standard"
        if owner is None:
            out.append(group)
        else:
            message = f"{group.name} is the name of {owner}; rename the file"
            wrong = [*wrong, Problem((), message)]
        problems[f"fields/{path.name}"] = wrong
    return out


def uses(data: Mapping[str, Any], name: str) -> list[Path]:
    """Find where a file names another table, or a code list."""
    out: list[Path] = []
    links = {"dimensions": "to"}
    links |= dict.fromkeys((*fields.COLUMNS.values(), "measures"), "type")
    for part, short in links.items():
        found = data.get(part)
        for key, details in found.items() if isinstance(found, Mapping) else ():
            whole = isinstance(details, Mapping)
            said = details.get(short) if whole else details
            # A code list may have a width: ``type: TransportMode(20)``.
            if str(said).partition("(")[0] == name:
                out.append(
                    (part, str(key), short) if whole else (part, str(key))
                )
    for key, details in _section(data, "hierarchies", "path").items():
        flat = details.get("flattened_in")
        if isinstance(flat, Mapping) and flat.get("bridge") == name:
            out.append(("hierarchies", key, "flattened_in", "bridge"))
    return out


def _on_drafts(project: Project, data: Mapping[str, Any]) -> list[Problem]:
    """Find what a finished table uses that will not be in the database."""
    out = []
    for rel in sorted(project.drafts):
        draft = project.tables[rel].data
        name = str(draft.get(fields.kind_of(draft) or "") or "")
        message = (
            f"{name} is a draft, so nothing is generated for it to point at; "
            "finish it, or make this table a draft too"
        )
        # A code list may have a table's name, and no draft is a code list.
        out += [
            Problem(path, message)
            for path in uses(data, name)
            if name and path[0] in {"dimensions", "hierarchies"}
        ]
    for name, lent in project.shared.tables.items():
        if lent.is_draft:
            message = (
                f"{name} is still a draft in {lent.origin}, so nothing is "
                "generated for it to point at"
            )
            out += [
                Problem(path, message)
                for path in uses(data, name)
                if path[0] in {"dimensions", "hierarchies"}
            ]
    return out


def _shaped(settings: Source) -> Source:
    """Leave out what a setting cannot hold, and say so.

    What reads a setting can then count on its shape, and whoever wrote it
    gets a line rather than a traceback.
    """
    data = dict(settings.data)
    wrong: list[Problem] = []
    for path, shape in SETTING_SHAPES:
        *above, key = path
        holder = data
        if above:
            inside = data.get(above[0])
            holder = dict(inside) if isinstance(inside, Mapping) else {}
        value = holder.get(key)
        if value is None or _is(shape, value):
            continue
        del holder[key]
        if above:
            data[above[0]] = holder
        wrong.append(Problem(path, _SHAPES[shape]))
    return dataclasses.replace(
        settings, data=data, problems=[*settings.problems, *wrong]
    )


def _is(shape: str, value: Any) -> bool:
    """Say whether a value is text, a list of it, or names with values."""
    if shape == "names":
        return isinstance(value, Mapping)
    if shape == "list":
        return isinstance(value, list) and all(
            isinstance(x, str) for x in value
        )
    return not isinstance(value, (Mapping, list, bool))


def _web_editor(said: Any) -> Iterator[Problem]:
    """Check ``web_editor``: yes or no, or yes with where to sign in."""
    if isinstance(said, bool):
        return
    if not isinstance(said, Mapping) or set(said) != {"sign_in"}:
        yield Problem(
            ("web_editor",),
            "write true or false, or sign_in: below it with the address of "
            "the service to sign in with",
        )
    elif not re.match(r"https://[^\s/]+", str(said["sign_in"]).strip()):
        yield Problem(
            ("web_editor", "sign_in"),
            "write the whole address of the service, as in "
            "https://sign-in.example.org",
        )


def _credit(at: Path, said: Any, example: str) -> Iterator[Problem]:
    """Check ``license``, or one of ``sources``: a title, and an address."""
    if (
        not isinstance(said, Mapping)
        or not said.get("title")
        or not _is("text", said["title"])
        or set(said) - {"title", "url"}
    ):
        yield Problem(at, f"write a title and a url, as in {example}")
    elif said.get("url") and not ADDRESS.match(str(said["url"]).strip()):
        yield Problem(
            (*at, "url"), "write the whole address, starting with https://"
        )


def _credits(data: Mapping[str, Any]) -> Iterator[Problem]:
    """Check what the project says of its license and its sources."""
    if data.get("license"):
        yield from _credit(
            ("license",),
            data["license"],
            "{title: CC BY 4.0, "
            "url: https://creativecommons.org/licenses/by/4.0/}",
        )
    source = "{title: Port calls, url: https://data.example.org/ports}"
    said = data.get("sources") or []
    if not isinstance(said, list):
        yield Problem(("sources",), f"write a list here, as in [{source}]")
        return
    for at, one in enumerate(said):
        yield from _credit(("sources", str(at)), one, source)


def _check_settings(data: Mapping[str, Any]) -> list[Problem]:
    """Check ``varda.yaml``'s own keys."""
    out = [
        Problem(
            (key,),
            f"there is no setting {key}{fields.closest(key, PROJECT_KEYS)}",
        )
        for key in data
        if key not in PROJECT_KEYS
    ]
    if not data.get("name"):
        out.append(Problem((), "give the project a name:"))
    if data.get("site") and not ADDRESS.match(str(data["site"]).strip()):
        out.append(
            Problem(
                ("site",),
                "write the whole address of the site, as in "
                "https://data.example.org/",
            )
        )
    out += _web_editor(data.get("web_editor", False))
    out += _credits(data)
    for name, raw in (data.get("types") or {}).items():
        written = raw.get("type") if isinstance(raw, Mapping) else raw
        found = fields.DATATYPE.fullmatch(str(written))
        if found is None or found[1] not in fields.DATATYPES:
            out.append(
                Problem(("types", str(name)), f"{written} is not a type")
            )
        if isinstance(raw, Mapping) and "skip" in raw:
            out.append(
                Problem(
                    ("types", str(name), "skip"),
                    "a type can't skip a rule: say it on each column, with "
                    "the reason that holds there",
                )
            )
        unit = raw.get("unit") if isinstance(raw, Mapping) else None
        if isinstance(unit, Mapping) and "from" in unit:
            out.append(
                Problem(
                    ("types", str(name), "unit"),
                    "a type doesn't know the columns of a table; write "
                    "unit: {from: …} at the measure",
                )
            )
        means = raw.get("means") if isinstance(raw, Mapping) else None
        if isinstance(means, Mapping) and "from" in means:
            out.append(
                Problem(
                    ("types", str(name), "means"),
                    "a type doesn't know the columns of a table; write "
                    "means: {from: …} at the column",
                )
            )
    for name, iri in (data.get("prefixes") or {}).items():
        if not isinstance(iri, str):
            out.append(
                Problem(
                    ("prefixes", str(name)),
                    f"write the address {name} stands for, as in "
                    "https://example.org/terms/",
                )
            )
    out += [
        Problem(
            (part, key),
            f"there is no setting {key}{fields.closest(key, known)}",
        )
        for part, known in (
            ("naming", (*NAMING, *KEY_NAMING)),
            ("vocabulary", VOCABULARY_KEYS),
            ("rules", RULES_KEYS),
        )
        for key in data.get(part) or {}
        if key not in known
    ]
    out += [
        Problem(
            ("naming", kind),
            f"write what the name of a {kind} table starts with, as in "
            f'{NAMING[kind]}, or "" for nothing',
        )
        for kind, start in (data.get("naming") or {}).items()
        if kind in NAMING and not isinstance(start, str)
    ]
    out += _check_key_naming(data.get("naming") or {})
    return out


def _check_key_naming(naming: Mapping[str, Any]) -> Iterator[Problem]:
    """Check how the keys are named: a text, with names varda can fill in."""
    examples = {
        "surrogate_key": 'id or "{table}_id"',
        "reference": '"{role}_id" or "{table}_id"',
    }
    for key, known in KEY_NAMING.items():
        if key not in naming:
            continue
        said, at = naming[key], ("naming", key)
        if not isinstance(said, str) or not said.strip():
            yield Problem(
                at, f"write a name here, in quotes, as in {examples[key]}"
            )
            continue
        rest = said
        for name in known:
            rest = rest.replace(name, "")
        if "{" in rest or "}" in rest:
            found = re.search(r"\{[^{}]*\}", rest)
            what = found[0] if found else "a loose { or }"
            yield Problem(
                at,
                f"{what} stands for nothing here; use {' or '.join(known)}",
            )
        elif key == "reference" and rest == said:
            yield Problem(
                at,
                "every reference of a table would get this one name; put "
                "{role} or {table} in it",
            )


def _check_folder(
    data: Mapping[str, Any], groups: Sequence[Group]
) -> list[Problem]:
    """Check what a folder says of its tables."""
    return [
        *(
            Problem(
                (key,),
                f"there is no field {key} for a folder"
                f"{fields.closest(key, FOLDER_KEYS)}",
            )
            for key in data
            if key not in FOLDER_KEYS
        ),
        *fields.check_defaults(data.get("defaults"), groups),
        *fields.check_requirements(data.get("requirements"), groups),
    ]


def _folders(project: Project) -> dict[str, Folder]:
    """Work out what holds in each folder, from the outermost in.

    A folder needs no file of its own to exist; it is there because a table
    or a code list is in it. What it says goes before what is said around it.
    """
    own = {g.name for g in project.groups if g.table}
    files = (*project.tables, *project.codes, *project.described)
    paths = {folder_of(r) for r in files}
    every = {"", *paths}
    for path in paths:
        steps = path.split("/")
        every |= {"/".join(steps[:i]) for i in range(1, len(steps))}
    out: dict[str, Folder] = {}
    for path in sorted(every):
        around = out.get(path.rpartition("/")[0]) if path else None
        doc = project.described.get(f"tables/{path}/{FOLDER}")
        data = doc.data if doc else {} if path else project.settings.data
        defaults = (
            {k: dict(v) for k, v in around.defaults.items()} if (around) else {}
        )
        given_by = dict(around.given_by) if around else {}
        said = data.get("defaults")
        for group, values in said.items() if isinstance(said, Mapping) else ():
            if group not in own or not isinstance(values, Mapping):
                continue
            for name, value in values.items():
                if value not in (None, "", [], {}):
                    defaults.setdefault(group, {})[name] = value
                    given_by[group, name] = path
        asked = data.get("requirements")
        name = path.rpartition("/")[2]
        out[path] = Folder(
            path=path,
            title=str(data.get("title") or words.spoken(name)),
            description=str(data.get("description") or "") if path else "",
            defaults=defaults,
            given_by=given_by,
            needs=Needs(
                (
                    *(around.needs.said if around else ()),
                    *((asked,) if isinstance(asked, Mapping) else ()),
                )
            ),
        )
    return out


def _apply_defaults(
    data: dict[str, Any], defaults: Mapping[str, Mapping[str, Any]]
) -> set[Path]:
    """Fill in what the folder gives and the table leaves out; say what."""
    given: set[Path] = set()
    if fields.kind_of(data) is None:
        return given
    for group, values in defaults.items():
        own = data.get(group)
        if own is not None and not isinstance(own, Mapping):
            continue
        given |= {(group, name) for name in values if name not in (own or {})}
        data[group] = {**values, **(own or {})}
    return given


def _bound(codes: Mapping[str, Any]) -> bool:
    """Say whether a code list, or a code in it, means a term."""
    return isinstance(codes.get("means"), str) or any(
        isinstance(details.get("means"), str)
        for details in _section(codes, "values", "title").values()
    )


def _registry(
    root: pathlib.Path,
    settings: Source,
    active: Sequence[Extension],
    own: Sequence[Group],
    shared: Shared,
) -> Registry:
    """Make the extension set: varda, these checks, and what is active."""
    data = settings.data
    config: dict[str, Any] = {
        k: data[k] for k in ("options", "output", "generators") if k in data
    }
    rules = data.get("rules") or {}
    config["exempt"] = [str(c) for c in rules.get("skip") or []]
    config["severity"] = dict(rules.get("severity") or {})
    vocabulary = data.get("vocabulary") or {}
    # A dimension of another project is bound to what that project pins, so
    # its terms are known here too. This project's own pins go first.
    pinned: dict[str, str] = {}
    standard: list[str] = []
    for project in shared.projects.values():
        pins = project.registry.bind
        if pins is not None:
            there = {n: str(p.resolve()) for n, p in pins.ontologies.items()}
            pinned = {**there, **pinned}
            standard += pins.standard
    pinned |= vocabulary.get("pinned") or {}
    standard = [*(vocabulary.get("standard") or []), *standard]
    if vocabulary or pinned or standard:
        bound = {
            "ontologies": pinned or None,
            "standard": list(dict.fromkeys(standard)) or None,
            "language": vocabulary.get("language"),
            "releases": vocabulary.get("releases"),
        }
        config["bind"] = {k: v for k, v in bound.items() if v is not None}
    return Registry(
        [varda_extension(), checks.EXTENSION, *active],
        Config(path=root / PROJECT, data=config),
        own,
    )


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def snake(name: str) -> str:
    """Turn ``CustomerSegment`` into ``customer_segment``."""
    return physical_name(name)


def key_names(data: Mapping[str, Any]) -> list[str]:
    """Name a dimension's row key, and its durable key when it has one."""
    base = snake(str(data.get("dimension") or ""))
    out = [str(data.get("surrogate_key") or f"{base}_key")]
    durable = data.get("durable_key")
    if durable:
        named = isinstance(durable, str)
        out.append(str(durable) if named else f"{base}_durable_key")
    return out


def link_column(name: str) -> str:
    """Name the column a link to a dimension becomes."""
    return f"{name}_key"


def column_path(data: Mapping[str, Any], name: str) -> Path:
    """Find where in a file a column of the model comes from."""
    for part in (fields.columns_in(data), "measures"):
        if name in (data.get(part) or {}):
            return (part, name)
    for link in data.get("dimensions") or {}:
        if link_column(str(link)) == name:
            return ("dimensions", str(link))
    return ()


def _others(
    data: Mapping[str, Any], details: Mapping[str, Any]
) -> dict[str, Any]:
    """Name the other columns of the table that one refers to.

    Those that are the same in every row with a number, the one that holds
    the unit of each row, those that say what it is, and the one whose date
    decides the version.
    """
    links = data.get("dimensions") or {}

    def called(name: str) -> str:
        return link_column(name) if name in links else name

    out: dict[str, Any] = {}
    named = [called(name) for name in _listed(details.get("determines"))]
    if named:
        out["varda:determines"] = named
    per_row = fields.unit_from(details.get("unit"))
    if per_row:
        out["varda:unit_from"] = called(per_row)
    said = [called(name) for name in fields.means_from(details.get("means"))]
    if said:
        out["varda:means_from"] = said
    if details.get("as_of"):
        head, dot, tail = str(details["as_of"]).partition(".")
        out["varda:as_of"] = f"{called(head)}{dot}{tail}"
    return out


def _listed(value: Any) -> list[str]:
    if value is None:
        return []
    return [str(v) for v in value] if isinstance(value, list) else [str(value)]


def _section(data: Mapping[str, Any], part: str, short: str) -> dict[str, Any]:
    """Read named entries, a short form as the details it stands for."""
    found = data.get(part)
    if not isinstance(found, Mapping):
        return {}
    return {
        str(k): dict(v) if isinstance(v, Mapping) else {short: v}
        for k, v in found.items()
    }


# ---------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------


def _set(obj: object, **values: Any) -> None:
    """Set fields on a frozen element while it is still being built."""
    for name, value in values.items():
        object.__setattr__(obj, name, value)


def _code_lists(project: Project) -> dict[str, Enumeration]:
    """Read every code list there is to use, in the order of their names."""
    found = {
        name: _enum(lent.doc, lent.origin)
        for name, lent in project.shared.codes.items()
    }
    found |= {
        str(s.data["codes"]): _enum(s)
        for s in project.codes.values()
        if _named(s, "codes")
    }
    return dict(sorted(found.items()))


def _prefixes(project: Project) -> dict[str, str]:
    """Say what each prefix stands for, this project's own word last."""
    prefixes = dict(bind.WELL_KNOWN)
    if project.registry.pinned is not None:
        for digest in project.registry.pinned.digests:
            prefixes.update(digest.prefixes)
    # The nearest project last, so that its word goes before the others'.
    for one in (*reversed(project.shared.projects.values()), project):
        said = one.settings.data.get("prefixes") or {}
        prefixes |= {str(k): str(v) for k, v in said.items()}
    return prefixes


def _other_prefixes(project: Project) -> list[Problem]:
    """Refuse a prefix that stands for something else in another project.

    A shared table is read here with this project's prefixes, so its terms
    would become other ones without anybody noticing.
    """
    here = _prefixes(project)
    return [
        Problem(
            (sharing.SETTING,),
            f"the prefix {prefix} stands for {iri} in {origin} and for "
            f"{here[prefix]} here; give one of them another name",
        )
        for origin, other in project.shared.projects.items()
        for prefix, iri in _prefixes(other).items()
        if here[prefix] != iri
    ]


def _model(project: Project, described: Mapping[str, Source]) -> Model:
    data = project.settings.data
    prefixes = _prefixes(project)
    known = _code_lists(project)
    reader = _Reader(project, known, prefixes)
    tables: list[Table] = []
    seen: set[str] = set()
    for rel, doc in described.items():
        kind = fields.kind_of(doc.data)
        if kind is None or not _named(doc, kind):
            continue
        name = str(doc.data[kind])
        if name in seen:
            other = project.files[name]
            project.problems[rel].append(
                Problem((kind,), f"{other} already describes a table {name}")
            )
            continue
        seen.add(name)
        project.files[name] = rel
        tables.append(reader.table(kind, name, doc.data))
    for name, lent in project.shared.needed(described).items():
        if name not in seen:
            of = _Reader(lent.project, known, prefixes)
            table = of.table(lent.kind, name, lent.doc.data)
            _set(table, origin=lent.origin)
            tables.append(table)
    used = {c.enum.name for t in tables for c in t.columns if c.enum}
    enums = tuple(e for n, e in known.items() if not e.origin or n in used)
    # By their names in the database, so facts, dimensions and bridges stay
    # together in every generated file.
    tables.sort(key=lambda t: t.physical)
    name = str(data.get("name") or project.root.name)
    model = Model(
        source=project.root / PROJECT,
        schema_id=str(data.get("iri") or f"https://varda.invalid/{name}"),
        name=name,
        title=str(data["title"]) if data.get("title") else None,
        version=str(data["version"]) if data.get("version") else None,
        tables=tuple(tables),
        prefixes=dict(sorted(prefixes.items())),
        enums=enums,
        registry=project.registry,
        project=project,
    )
    _set(model, _by_name={t.name: t for t in tables})
    for table in tables:
        _set(table, model=model)
    for table in tables:
        _resolve(model, table, project.data_of(table))
    return model


def _named(doc: Source, key: str) -> bool:
    return isinstance(doc.data.get(key), str) and bool(doc.data[key])


def _enum(doc: Source, origin: str | None = None) -> Enumeration:
    """Read one code list."""
    data = doc.data
    values = []
    reads = fields.core()["value"]["source_value"]
    for code, details in _section(data, "values", "title").items():
        means = details.get("means")
        values.append(
            PermissibleValue(
                text=code,
                description=str(details.get("description") or ""),
                title=str(details["title"]) if details.get("title") else None,
                meaning=means if isinstance(means, str) else None,
                mappings=Mappings(),
                source_values=tuple(
                    map(str, reads.values(details.get("source_value")))
                ),
                unit_of_measure=_unit(details.get("unit")),
            )
        )
    means = data.get("means")
    return Enumeration(
        name=str(data["codes"]),
        description=str(data.get("description") or ""),
        uri=means if isinstance(means, str) else None,
        values=tuple(values),
        physical=str(data.get("physical_name") or snake(str(data["codes"]))),
        origin=origin,
        storage=str(data["storage"]) if data.get("storage") else None,
    )


def _resolve(model: Model, table: Table, data: Mapping[str, Any]) -> None:
    """Fill in what names another table, now that every table is there."""
    for column in table.columns:
        reference = column.references
        if reference is None:
            continue
        target = model.table(reference.name)
        _set(column, references=Ref(reference.name, target))
        if column.physical_from_naming:
            called = target.physical if target else snake(reference.name)
            _set(column, physical=column.physical.replace("{table}", called))
        if target is None:
            continue
        durable = column.lands_on == ReferencedKey.DURABLE_KEY
        keys = target.durable_keys if durable else target.surrogate_keys
        if keys:
            # A link holds the value of the key it lands on, so it has its
            # type, size included; nobody writes it twice.
            _set(
                column,
                range=keys[0].range,
                type_chain=keys[0].type_chain,
                max_length=keys[0].max_length,
                precision=keys[0].precision,
                scale=keys[0].scale,
            )
    _set(table, hierarchies=_drills(model, table, data))


def _drills(
    model: Model, table: Table, data: Mapping[str, Any]
) -> tuple[Hierarchy, ...]:
    out: list[Hierarchy] = []
    for name, details in _section(data, "hierarchies", "path").items():
        flat = details.get("flattened_in")
        steps = [s.strip() for s in str(details.get("path") or "").split(">")]
        kind = HierarchyKind.LEVELS
        parent = bridge = ancestor = descendant = depth = None
        if isinstance(flat, Mapping):
            kind = HierarchyKind.BRIDGED
            found = model.table(str(flat.get("bridge")))
            bridge = Ref(str(flat.get("bridge")), found)
            ancestor = _far(found, link_column(str(flat.get("from"))))
            descendant = _far(found, link_column(str(flat.get("to"))))
            if flat.get("depth"):
                depth = _far(found, str(flat["depth"]))
        elif details.get("tree"):
            kind = HierarchyKind.PARENT_CHILD
            column = link_column(str(details["tree"]))
            parent = Ref(column, table.column(column))
        levels = (
            tuple(_level(model, table, s) for s in steps if s)
            if kind == HierarchyKind.LEVELS
            else ()
        )
        hierarchy = Hierarchy(
            name=name,
            description=str(details.get("description") or ""),
            kind=kind,
            levels=levels,
            parent=parent,
            bridge=bridge,
            ancestor=ancestor,
            descendant=descendant,
            depth=depth,
            strict=details.get("strict") is True,
            complete=details.get("complete") is not False,
        )
        _set(hierarchy, table=table)
        for level in levels:
            _set(level, hierarchy=hierarchy)
        out.append(hierarchy)
    return tuple(out)


def _far(table: Table | None, name: str) -> Ref[Column]:
    return Ref(name, table.column(name) if table is not None else None)


def _level(model: Model, table: Table, step: str) -> Level:
    """Read one step: a column, or ``country.name`` through a link."""
    spec, _, key = (part.strip() for part in step.partition(" by "))
    head, dot, tail = spec.partition(".")
    via = None
    owner = table
    column = table.column(head)
    if dot:
        via = table.column(link_column(head))
        spec = f"{link_column(head)}.{tail}"
        column = None
        if via is not None and via.references is not None:
            found = model.table(via.references.name)
            owner = found or table
            column = found.column(tail) if found is not None else None
    return Level(
        spec=spec,
        via=via,
        column=column,
        key=Ref(key, owner.column(key)) if key else None,
    )


@dataclass(frozen=True)
class _Reader:
    """What every table is read against."""

    project: Project
    enums: Mapping[str, Enumeration]
    prefixes: Mapping[str, str]

    def table(self, kind: str, name: str, data: Mapping[str, Any]) -> Table:
        """Read one file as a table, all but what names another one."""
        naming = self.project.settings.data.get("naming") or {}
        stored = data.get("physical_name")
        annotations: dict[str, Any] = {"varda:role": str(ROLES[kind])}
        uri, mappings, unbound = self._means(data.get("means"), annotations)
        wanted = _wanted(data.get("means"))
        unique = [
            link_column(n) if n in (data.get("dimensions") or {}) else n
            for n in _listed(data.get("grain_columns"))
        ]
        if unique:
            annotations["varda:grain"] = unique
        if data.get("grain"):
            annotations["varda:grain_statement"] = str(data["grain"])
        fact_type = FACT_TYPES.get(str(data.get("fact_type")))
        if fact_type is not None:
            annotations["varda:fact_type"] = str(fact_type)
        scd = _scd(data)
        if scd is not None:
            annotations["varda:scd"] = str(scd)
        default = ADDITIVITY.get(str(data.get("default_additivity")))
        if default is not None:
            annotations["varda:default_additivity"] = str(default)
        self._own(data, "table", annotations)
        table = Table(
            name=name,
            physical=str(stored)
            if stored
            else f"{naming.get(kind, NAMING[kind])}{snake(name)}",
            physical_declared=bool(stored),
            role=ROLES[kind],
            fact_type=fact_type,
            scd=scd,
            default_additivity=default,
            grain=(),
            grain_statement=str(data["grain"]) if data.get("grain") else None,
            hierarchies=(),
            unique_keys=(),
            columns=(),
            description=str(data.get("description") or ""),
            title=str(data["title"]) if data.get("title") else None,
            aliases=tuple(_listed(data.get("also_called"))),
            uri=uri,
            mappings=mappings,
            unbound=unbound,
            wanted=wanted,
            origin=None,
            annotations=Annotations(annotations),
        )
        columns = tuple(self._columns(table, kind, data, unique))
        by_name = {c.name: c for c in reversed(columns)}
        _set(table, columns=columns, _by_name=by_name)
        for column in columns:
            _set(column, table=table)
            raw = column.annotations.text("varda:previous_of")
            if raw is not None:
                _set(column, previous_of=Ref(raw, table.column(raw)))
            unit = column.annotations.text("varda:unit_from")
            if unit is not None:
                _set(column, unit_from=Ref(unit, table.column(unit)))
            said = column.annotations.get("varda:means_from") or ()
            _set(
                column, means_from=tuple(Ref(n, table.column(n)) for n in said)
            )
            when = column.annotations.text("varda:as_of")
            if when is not None:
                head, _, tail = when.partition(".")
                _set(
                    column,
                    as_of=Ref(head, table.column(head)),
                    as_of_attribute=tail or None,
                )
            over = column.annotations.get("varda:semi_additive_over") or ()
            _set(
                column,
                semi_additive_keys=tuple(Ref(n, table.column(n)) for n in over),
                determines=tuple(
                    Ref(n, table.column(n))
                    for n in column.annotations.get("varda:determines") or ()
                ),
            )
        _set(
            table,
            grain=tuple(Ref(n, by_name.get(n)) for n in unique),
            unique_keys=_unique_keys(table, data),
        )
        return table

    def _columns(
        self,
        table: Table,
        kind: str,
        data: Mapping[str, Any],
        unique: Sequence[str],
    ) -> list[Column]:
        """Read every column, the ones nobody writes included.

        In one order for every table: keys, dimensions, columns, measures,
        versions. A dimension's links come after its own columns.
        """
        given = _section(data, fields.columns_in(data), "type")
        links = [
            self._link(table, name, details, data)
            for name, details in _section(data, "dimensions", "to").items()
        ]
        keys: list[Column] = []
        versions: list[Column] = []
        plain = ColumnRole.DEGENERATE_DIMENSION
        if kind != "fact":
            plain = ColumnRole.ATTRIBUTE
        if kind == "dimension":
            several = isinstance(data.get("alternate_keys"), Mapping)
            row_key, *durable = key_names(data)
            keys.append(
                self._column(
                    table,
                    row_key,
                    {"type": "integer", **given.pop(row_key, {})},
                    ColumnRole.SURROGATE_KEY,
                    required=True,
                    # A key the table names itself is called that.
                    pattern=""
                    if data.get("surrogate_key")
                    else self._pattern("surrogate_key").replace(
                        "{table}", table.physical
                    ),
                )
            )
            keys += [
                self._column(
                    table,
                    name,
                    given.pop(name),
                    ColumnRole.NATURAL_KEY,
                    required=not several,
                )
                for name in _natural(data)
                if name in given
            ]
            keys += [
                self._column(
                    table,
                    name,
                    {"type": "integer", **given.pop(name, {})},
                    ColumnRole.DURABLE_KEY,
                    required=True,
                )
                for name in durable
            ]
            for name in _versions(data):
                role, typed, required, said = VERSIONS[name]
                details = {
                    "type": typed,
                    "description": said,
                    **given.pop(name, {}),
                }
                versions.append(
                    self._column(table, name, details, role, required=required)
                )
        own = [
            self._column(
                table,
                name,
                details,
                plain,
                required=name in unique,
                extra=_others(data, details),
            )
            for name, details in given.items()
        ]
        measures = [
            self._column(
                table,
                name,
                details,
                ColumnRole.MEASURE,
                required=True,
                extra=_others(data, details),
            )
            for name, details in _section(data, "measures", "type").items()
        ]
        middle = [*own, *links] if kind == "dimension" else [*links, *own]
        return [*keys, *middle, *measures, *versions]

    def _link(
        self,
        table: Table,
        name: str,
        details: Mapping[str, Any],
        data: Mapping[str, Any],
    ) -> Column:
        target = str(details.get("to") or "")
        extra = {"varda:references": target, **_others(data, details)}
        if details.get("joins_on") == "durable_key":
            extra["varda:lands_on"] = "DURABLE_KEY"
        column = self._column(
            table,
            link_column(name),
            {**details, "type": "integer"},
            ColumnRole.FOREIGN_KEY,
            required=True,
            extra=extra,
            # What its table is called is known once every table is read.
            pattern=self._pattern("reference").replace("{role}", snake(name)),
        )
        if table.is_dimension and name in _natural(data):
            _set(column, identifies=True)
        return column

    def _pattern(self, key: str) -> str:
        """Read how ``naming:`` names a kind of key, or ``""``."""
        naming = self.project.settings.data.get("naming") or {}
        said = naming.get(key)
        return said.strip() if isinstance(said, str) else ""

    def _column(  # noqa: PLR0913
        self,
        table: Table,
        name: str,
        details: Mapping[str, Any],
        role: ColumnRole,
        *,
        required: bool,
        extra: Mapping[str, Any] | None = None,
        pattern: str = "",
    ) -> Column:
        """Read one column.

        ``pattern`` is its name in the database as ``naming:`` has it, which
        holds unless the column says its own.
        """
        typed = str(details.get("type") or "text")
        named = self.project.types.get(typed)
        if named is not None:
            # What a named type says holds unless the column says otherwise.
            details = {**named, **details}
            typed = str(named.get("type") or "text")
        found = fields.DATATYPE.fullmatch(typed)
        base, first, second = found.groups() if found else (typed, None, None)
        enum = self.enums.get(base)
        rng = fields.DATATYPES.get(base, (base, ""))[0]
        annotations: dict[str, Any] = {"varda:role": str(role)}
        annotations.update(extra or {})
        if first and (enum is not None or rng in {"string", "uri"}):
            annotations["varda:max_length"] = int(first)
        if first and rng == "decimal":
            annotations["varda:precision"] = int(first)
            annotations["varda:scale"] = int(second or 0)
        additivity = self._sum(table, details, role, annotations)
        if details.get("previous_of"):
            annotations["varda:previous_of"] = str(details["previous_of"])
        uri, mappings, unbound = self._means(details.get("means"), annotations)
        self._own(details, "column", annotations)
        stored = details.get("physical_name")
        said = details.get("required")
        wanted = _wanted(details.get("means"))
        description = str(details.get("description") or wanted or "")
        wider = "string" if enum else fields.COMES_DOWN_TO.get(rng)
        chain = (rng, wider) if wider else (rng,)
        take = annotations.get("varda:semi_additive_aggregate")
        return Column(
            name=name,
            physical=str(stored or pattern or physical_name(name)),
            physical_declared=bool(stored),
            physical_from_naming=bool(pattern and not stored),
            role=role,
            range=rng,
            type_chain=chain,
            enum=enum,
            required=required if said is None else said is True,
            references=(
                Ref(str(extra["varda:references"]), None)
                if extra and "varda:references" in extra
                else None
            ),
            lands_on=(
                ReferencedKey.DURABLE_KEY
                if extra and "varda:lands_on" in extra
                else None
            ),
            previous_of=None,
            additivity=additivity,
            semi_additive_keys=(),
            semi_additive_aggregate=(
                SemiAdditiveAggregate(take)
                if take in set(SemiAdditiveAggregate)
                else None
            ),
            unit_of_measure=_unit(details.get("unit")),
            max_length=annotations.get("varda:max_length"),
            precision=annotations.get("varda:precision"),
            scale=annotations.get("varda:scale"),
            description=description,
            title=str(details["title"]) if details.get("title") else None,
            aliases=tuple(_listed(details.get("also_called"))),
            uri=uri,
            mappings=mappings,
            unbound=unbound,
            wanted=wanted,
            annotations=Annotations(annotations),
            minimum_value=details.get("minimum"),
            maximum_value=details.get("maximum"),
        )

    def _sum(
        self,
        table: Table,
        details: Mapping[str, Any],
        role: ColumnRole,
        annotations: dict[str, Any],
    ) -> Additivity | None:
        """Read over which dimensions a measure can be summed."""
        if role != ColumnRole.MEASURE:
            return None
        found = ADDITIVITY.get(str(details.get("additivity")))
        if found is None:
            return table.default_additivity
        annotations["varda:additivity"] = str(found)
        if found == Additivity.SEMI_ADDITIVE:
            annotations["varda:semi_additive_over"] = [
                link_column(n)
                for n in _listed(details.get("not_additive_over"))
            ]
            if details.get("aggregate"):
                annotations["varda:semi_additive_aggregate"] = str(
                    details["aggregate"]
                ).upper()
        return found

    def _means(
        self, value: Any, annotations: dict[str, Any]
    ) -> tuple[str | None, Mappings, UnboundReason | None]:
        """Read ``means``: what it is, what it is like, or why neither.

        The pinned vocabulary says what kind of thing a term is, so nobody
        has to know that a class is bound one way and a term another.
        """
        uri: str | None = None
        graded: dict[str, list[str]] = {g: [] for g in fields.GRADES}
        for grade, term in self.project.meaning(value):
            if grade != "is":
                graded[grade].append(term)
            elif self._kind(term) in {"term", "individual", "group"}:
                graded["exact"].append(term)
            else:
                # A wrong kind too: the rule that says so names it.
                uri = term
        reason: UnboundReason | None = None
        if isinstance(value, Mapping):
            reason = REASONS.get(str(value.get("nothing")))
            if value.get("wanted"):
                reason = UnboundReason.PENDING
        if reason is not None:
            annotations["varda:unbound"] = str(reason)
        return uri, Mappings(**{g: tuple(t) for g, t in graded.items()}), reason

    def _kind(self, term: str) -> str | None:
        pinned = self.project.registry.pinned
        iri = expand_iri(term, self.prefixes)
        if pinned is None or iri is None:
            return None
        return pinned.kind(iri)

    def _own(
        self, data: Mapping[str, Any], part: str, annotations: dict[str, Any]
    ) -> None:
        """Carry the project's own fields to where the engine reads them."""
        for group in self.project.groups:
            values = data.get(group.name)
            if not isinstance(values, Mapping):
                continue
            declared: Mapping[str, Field] = getattr(group, part)
            for name, one in declared.items():
                found = one.values(values.get(name))
                if found:
                    annotations[f"{group.name}:{name}"] = (
                        found if one.many else found[0]
                    )


def _natural(data: Mapping[str, Any]) -> list[str]:
    """List the columns a dimension's rows are recognized by."""
    out = _listed(data.get("natural_key"))
    for details in _section(data, "alternate_keys", "columns").values():
        out += _listed(details.get("columns"))
    return list(dict.fromkeys(out))


def _wanted(means: Any) -> str | None:
    """Read what a term the vocabulary lacks should mean."""
    said = means.get("wanted") if isinstance(means, Mapping) else None
    return str(said).strip() or None if said else None


def _scd(data: Mapping[str, Any]) -> SlowlyChangingType | None:
    said = data.get("scd_type")
    return SCD_TYPES.get(said) if isinstance(said, int) else None


def _versions(data: Mapping[str, Any]) -> list[str]:
    if data.get("scd_type") != fields.VERSIONED:
        return []
    said = _listed(data.get("version_columns")) or list(VERSIONED_BY)
    return [name for name in said if name in VERSIONS]


def _unique_keys(
    table: Table, data: Mapping[str, Any]
) -> tuple[UniqueKey, ...]:
    """Make the unique keys, with the version column where there is one."""
    versions = [
        n for n in _versions(data) if n in {"valid_from", "version_number"}
    ][:1]
    # A file names a dimension by its role, in a key as in a fact's grain.
    links = data.get("dimensions") or {}

    def called(names: Any) -> list[str]:
        return [link_column(n) if n in links else n for n in _listed(names)]

    found: list[tuple[str, list[str], str]] = [
        (
            name,
            [*called(details.get("columns")), *versions],
            str(details.get("description") or ""),
        )
        for name, details in _section(data, "alternate_keys", "columns").items()
    ]
    key = called(data.get("natural_key"))
    if len(key) > 1:
        found.append(("natural_key", [*key, *versions], ""))
    out = []
    for name, columns, description in sorted(found):
        unique = UniqueKey(
            name=name,
            declared=tuple(Ref(c, table.column(c)) for c in columns),
            description=description,
        )
        _set(unique, table=table)
        out.append(unique)
    return tuple(out)


def _unit(value: Any) -> Unit | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        return Unit(symbol=str(value))
    if "from" in value:
        return None  # each row has its own, in the column named there
    known = {k: v for k, v in value.items() if k in fields.UNIT_KEYS}
    known["exact_mappings"] = tuple(_listed(known.get("exact_mappings")))
    return Unit(**known)
