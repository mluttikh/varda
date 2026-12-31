"""The documentation site: one page per table, for people who use the data.

Static files that open from a folder as well as from a web server, so nothing
is fetched and nothing comes from another site. A table's page answers what a
reader asks first: what is its grain, what does it mean, whose is it, and what
can be summed. Each term of dimensional modeling stands with what it means, so
a reader learns the word a modeler uses. The physical names come last.
"""

from __future__ import annotations

import functools
import html
import json
import pathlib
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from functools import cached_property
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from varda import analysis, bind, relation
from varda.snapshot import (
    Column,
    Enumeration,
    Hierarchy,
    HierarchyKind,
    Model,
    PermissibleValue,
    Table,
    UnboundReason,
)

from . import explain, words

if TYPE_CHECKING:
    from .fields import Field, Group
    from .reader import Credit, Folder

STATIC = pathlib.Path(__file__).parent / "static"
#: A copy of termloom's design kit: its colours, shared parts and icons.
#: ``scripts/design_kit.py`` brings a newer one.
KIT = STATIC / "kit"
#: The editor's own files, which its page asks for beside the site's.
EDITS = ("edit.js", "edit.css", "palette.js", "tryout.js", "matrix.js")
#: With more tables than this the overview shows its groups closed.
MANY = 40


@functools.cache
def styles() -> str:
    """Give the one stylesheet of every page: the kit, then varda's own."""
    kit = [KIT / f"{name}.css" for name in ("tokens", "parts", "frame")]
    files = (*kit, STATIC / "site.css")
    return "\n".join(f.read_text(encoding="utf-8") for f in files)


def theme() -> str:
    """Give the script that keeps a page light or dark, as somebody chose."""
    return (KIT / "theme.js").read_text(encoding="utf-8")


@functools.cache
def _icons() -> dict[str, Any]:
    text = (KIT / "icons.json").read_text(encoding="utf-8")
    found: dict[str, Any] = json.loads(text)
    return found


def picture(name: str) -> str:
    """Draw an icon of the kit."""
    return (
        '<svg class="icon" viewBox="0 0 24 24" width="16" height="16" '
        'fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f"{_icons()['icons'][name]}</svg>"
    )


def _status(status: str) -> str:
    """Mark a term's status as its own page does, with the same icon."""
    icon = picture(_icons()["statuses"][status])
    return f'<span class="badge s-{status}">{icon}{status.capitalize()}</span>'


#: The themes to choose from: what the kit's script calls each, its name,
#: and its icon.
THEMES = (
    ("", "System", "monitor"),
    ("light", "Light", "sun"),
    ("dark", "Dark", "moon"),
)


@functools.cache
def theme_button() -> str:
    """Write the top bar's button, which goes to the next theme."""
    names = _join(
        f'<span data-for="{key}">{picture(icon)}{name}</span>'
        for key, name, icon in THEMES
    )
    return (
        '<button type="button" class="theme-toggle js-only" '
        f'data-theme-now="" hidden>{names}</button>'
    )


@functools.cache
def _theme_switch() -> str:
    """Write the footer's three buttons."""
    buttons = _join(
        f'<button type="button" data-theme-choice="{key}" '
        f'aria-pressed="{str(not key).lower()}">{picture(icon)}{name}</button>'
        for key, name, icon in THEMES
    )
    return (
        '<div class="theme-switch js-only" role="group" aria-label="Theme">'
        f"{buttons}</div>"
    )


#: Which word of the documentation a line of a table's facts is about.
ASKED = {
    "Natural key": "natural-key",
    "SCD type": "scd-type",
    "Grain": "grain",
    "Goes together": "goes-with-it",
    "Fact type": "fact-type",
}

#: How a page with a fact box beside it begins.
PAGE = '<div class="page">\n<div class="start">\n'


def _crumbs(up: str, inside: str) -> str:
    """Say where a page is: the way back to the overview, and its folder."""
    home = f'<a href="{up}index.html">Home</a>'
    more = f" &rsaquo; {inside}" if inside else ""
    return (
        f'<nav class="crumbs" aria-label="Where you are">{home}{more}</nav>\n'
    )


def editor(*, token: str = "", assets: str = "", scripts: str = "") -> str:
    """Write the editor's page; ``assets`` is where the site's styles are."""
    page = (STATIC / "edit.html").read_text(encoding="utf-8")
    given = {
        "token": token,
        "assets": assets,
        "scripts": scripts,
        "site": "../" if scripts else "site/",
        "theme": theme_button(),
        "search": picture("search"),
        "file-diff": picture("file-diff"),
    }
    for name, value in given.items():
        page = page.replace(f"{{{{{name}}}}}", value)
    return page


def build(model: Model, *, editor: bool = False) -> dict[str, str]:
    """Write the whole site: each file's path, and what is in it.

    With an ``editor`` beside it (:mod:`.web`), its pages lead there.
    """
    return Site(model, editor=editor).files()


def _credit(said: Credit, rel: str = "") -> str:
    """Write a license or a source, as a link when it has an address."""
    if not said.url:
        return _e(said.title)
    how = f' rel="{rel}"' if rel else ""
    return f'<a href="{_e(said.url)}"{how}>{_e(said.title)}</a>'


def _e(text: object) -> str:
    return html.escape(str(text), quote=True)


def _join(parts: Iterable[str]) -> str:
    return "".join(parts)


def _prose(text: str) -> str:
    """Write a description, with a list's lines as paragraphs."""
    paragraphs = re.split(r"\n\s*\n", text.strip())
    return _join(f"<p>{_e(' '.join(p.split()))}</p>" for p in paragraphs if p)


class Site:
    """The pages of one model."""

    def __init__(
        self, model: Model, *, editor: bool = False, explains: bool = True
    ) -> None:
        """Set out to write ``model``."""
        self.editor = editor
        #: Whether its words have a question mark. Not beside the form, which
        #: has them itself.
        self.explains = explains
        # Readers see a draft too, marked as one: it is there to be discussed.
        if model.project is not None:
            model = model.project.model
        self.model = model
        self.groups: tuple[Group, ...] = (
            model.project.groups if model.project is not None else ()
        )
        #: The folders with tables in them, or none when nobody uses folders.
        self.folders: list[tuple[Folder, list[Table]]] = self._in_folders()
        #: What is used of other projects, by the title of each. With the
        #: rest when there are no folders to set it apart from.
        self.shared: dict[str, list[Table]] = defaultdict(list)
        for table in _by_kind(model.tables) if self.folders else ():
            if table.is_imported:
                self.shared[self._lender(table)].append(table)

    def _in_folders(self) -> list[tuple[Folder, list[Table]]]:
        project = self.model.project
        if project is None:
            return []
        found: dict[str, list[Table]] = defaultdict(list)
        for table in _by_kind(self.model.tables):
            if not table.is_imported:
                found[project.folder(table).path].append(table)
        if set(found) <= {""}:
            return []
        # What is in no folder comes last, as the exception it then is.
        order = sorted(found, key=lambda path: (not path, path))
        return [(project.folders[path], found[path]) for path in order]

    def files(self) -> dict[str, str]:
        """Write every page, the search index and the styles."""
        model = self.model
        out = {
            "index.html": self._page("", self._title, self._home(), "home"),
            "vocabulary.html": self._page(
                "", "Terms used", self._vocabulary(), "vocabulary"
            ),
            "model.json": json.dumps(self.data(), indent=1, ensure_ascii=False)
            + "\n",
            "assets/search.js": "window.VARDA_SEARCH = "
            + json.dumps(self._index(), ensure_ascii=False)
            + ";\n",
            "assets/words.js": "window.VARDA_WORDS = "
            + json.dumps(
                {k: [w.text, w.formal] for k, w in explain.words().items()},
                ensure_ascii=False,
            )
            + ";\n",
        }
        for table in model.tables:
            out[self._at(table)] = self._page(
                "../",
                words.title(table),
                self.table(table),
                table.name,
                self._inside(table),
            )
        for enum in model.enums:
            out[f"codes/{slug(enum.name)}.html"] = self._page(
                "../",
                words.spoken(enum.name),
                self.codes(enum),
                enum.name,
                "Code lists",
            )
        for folder, _ in self.folders:
            if folder.path:
                out[_folder_page(folder)] = self._page(
                    "../", folder.title, self.folder(folder), folder.path
                )
        for group, field in self._indexed():
            name = f"{group.name}-{field.name}"
            out[f"fields/{name}.html"] = self._page(
                "../",
                f"Tables by {field.title.lower()}",
                self._by_field(group, field),
                name,
                f"By {_e(field.title.lower())}",
            )
        out["assets/site.css"] = styles()
        for script in (
            KIT / "theme.js",
            STATIC / "matrix.js",
            STATIC / "site.js",
        ):
            out[f"assets/{script.name}"] = script.read_text(encoding="utf-8")
        return out

    # --- the frame ---------------------------------------------------------

    @property
    def _title(self) -> str:
        return self.model.title or words.spoken(self.model.name)

    @staticmethod
    def _at(table: Table) -> str:
        return page_of(table)

    def _indexed(self) -> list[tuple[Group, Field]]:
        """List the fields that get a page of their own: those shown big."""
        return [
            (group, field)
            for group in self.groups
            for field in group.table.values()
            if field.show == "badge"
        ]

    def _page(
        self, up: str, title: str, body: str, here: str, inside: str = ""
    ) -> str:
        """Put the frame around a page: the one termloom's website has."""
        head = title if here == "home" else f"{title} · {self._title}"
        crumbs = "" if here == "home" else _crumbs(up, inside)
        if body.startswith(PAGE):
            # Beside the fact box, so that it starts where the page does.
            body, crumbs = body.replace(PAGE, PAGE + crumbs, 1), ""
        matrix = (
            f'<script src="{up}assets/matrix.js"></script>\n'
            if '<table class="matrix">' in body
            else ""
        )
        finds = "terms and tables" if self._terms() else "tables"
        return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(head)}</title>
<link rel="stylesheet" href="{up}assets/site.css">
<script src="{up}assets/theme.js"></script>
</head>
<body data-up="{up}">
<a class="skip" href="#main">Skip to the page</a>
<header class="top">
<div class="wrap top-inner">
<a class="brand" href="{up}index.html">{_e(self._title)}</a>
{self._switch(up, here)}
<div class="search js-only" role="search">
<input class="input" id="q" type="search" placeholder="Search {finds}"
 aria-label="Search {finds}" autocomplete="off" role="combobox"
 aria-autocomplete="list" aria-expanded="false" aria-controls="results">
<div class="search-pop" hidden><ol id="results" class="results"
 role="listbox" aria-label="Search results"></ol></div>
</div>
{theme_button()}
</div>
</header>
<div class="wrap body">
<details class="menu" open>
<summary>All tables</summary>
{self._nav(up, here)}
</details>
<main id="main">
{crumbs}{body}
</main>
</div>
{self._foot()}
<script src="{up}assets/search.js"></script>
{matrix}<script src="{up}assets/site.js"></script>
</body>
</html>
"""

    def _switch(self, up: str, here: str) -> str:
        """Switch to the vocabulary: its website, when there is one.

        With several vocabularies it is the page of the terms used, which
        links to each. termloom's website has the same switch, to here.
        """
        pinned = self.model.registry.pinned
        if pinned is None or not pinned.digests:
            return ""
        [first, *more] = pinned.digests
        away = None if more else first.site
        at = away or f"{up}vocabulary.html"
        title = first.title if away else "The terms these tables use"
        there = not away and here == "vocabulary"
        mark = ' aria-current="true"'
        return (
            '<nav class="site-switch" aria-label="Vocabulary or data">'
            f'<a href="{_e(at)}" title="{_e(title)}"{mark if there else ""}>'
            f'Vocabulary</a><a href="{up}index.html"'
            f"{'' if there else mark}>Data</a></nav>"
        )

    def _credits(self) -> str:
        """Say what the data may be used under, and where it comes from."""
        project = self.model.project
        if project is None:
            return ""
        said = []
        if project.license:
            said.append(f"License: {_credit(project.license, 'license')}")
        if project.sources:
            named = ", ".join(map(_credit, project.sources))
            said.append(f"Data from {named}")
        return f"<br>{' · '.join(said)}" if said else ""

    def _foot(self) -> str:
        """End each page with the versions of what it was made from."""
        from varda import __version__  # noqa: PLC0415 — it imports this module

        model = self.model
        pinned = model.registry.pinned
        made = [
            self._title + (f" · version {v}" if (v := model.version) else "")
        ]
        made += [
            f"meaning from {digest.title}"
            + (f" {digest.version}" if digest.version else "")
            + (f" ({said})" if (said := digest.license.get("title")) else "")
            for digest in (pinned.digests if pinned else ())
        ]
        return (
            f'<footer class="wrap foot"><span>{_e(" · ".join(made))}'
            f"{self._credits()}</span>"
            f"{_theme_switch()}<span>made with varda {__version__}</span>"
            "</footer>"
        )

    def _nav(self, up: str, here: str) -> str:
        def item(at: str, name: str, key: str, lead: str = "") -> str:
            mark = ' aria-current="page"' if key == here else ""
            return f'<li><a href="{up}{at}"{mark}>{lead}{_e(name)}</a></li>'

        def table(found: Table, lead: str = "") -> str:
            return item(self._at(found), words.title(found), found.name, lead)

        model = self.model
        tables = [
            (name, [table(t) for t in found]) for name, found in self._kinds()
        ]
        if self.folders:
            tables = [
                (
                    folder.title if folder.path else "In no folder",
                    [table(t, _mark(t)) for t in found],
                )
                for folder, found in self.folders
            ]
            tables += [
                (f"Shared by {name}", [table(t, _mark(t)) for t in found])
                for name, found in self.shared.items()
            ]
        groups = [
            ("", [item("index.html", "Overview", "home")]),
            *tables,
            (
                "Code lists",
                [
                    item(f"codes/{slug(e.name)}.html", _short(e), e.name)
                    for e in model.enums
                ],
            ),
            (
                "Look up",
                [
                    item("vocabulary.html", "Terms used", "vocabulary"),
                    *(
                        item(
                            f"fields/{g.name}-{f.name}.html",
                            f"By {f.title.lower()}",
                            f"{g.name}-{f.name}",
                        )
                        for g, f in self._indexed()
                    ),
                ],
            ),
        ]
        return '<nav aria-label="Tables">{}</nav>'.format(
            _join(
                (f"<h2>{_e(name)}</h2>" if name else "")
                + f"<ul>{_join(items)}</ul>"
                for name, items in groups
                if items
            )
        )

    def _kinds(self) -> list[tuple[str, tuple[Table, ...]]]:
        return [
            ("Facts", self.model.facts),
            ("Dimensions", self.model.dimensions),
            ("Bridges", self.model.bridges),
        ]

    def _link(self, table: Table, text: str = "", up: str = "../") -> str:
        name = _e(text or words.title(table))
        return f'<a href="{up}{self._at(table)}">{name}</a>'

    # --- the overview ------------------------------------------------------

    def _home(self) -> str:
        model = self.model
        project = model.project
        said = project.settings.data.get("description") if project else None
        counts = [
            _count(len(found), name[:-1].lower())
            for name, found in self._kinds()
            if found
        ]
        lead = f"<p>{_e(words.sentence(str(said)))}</p>" if said else ""
        if self.folders:
            lists = _join(self._section(f, found) for f, found in self.folders)
            lists += _join(
                self._group(f"Shared by {_e(name)}", found)
                for name, found in self.shared.items()
            )
        else:
            lists = _join(
                self._group(name, found, ask=self._ask(name.lower()[:-1]))
                for name, found in self._kinds()
                if found
            )
        return f"""<header class="intro">
<h1>{_e(self._title)}</h1>
<div class="lead">{lead}</div>
<p class="muted">{_e(words.listed(counts))}</p>
{self._change(".", "")}
</header>
{self.matrix()}
{lists}"""

    def _section(self, folder: Folder, found: list[Table]) -> str:
        """Write one folder of the overview."""
        if not folder.path:
            return self._group("In no folder", found)
        said = folder.description
        lead = f'<p class="muted">{_e(said)}</p>' if said else ""
        return self._group(
            _e(folder.title), found, at=_folder_page(folder), lead=lead
        )

    def _group(
        self,
        name: str,
        found: Sequence[Table],
        *,
        at: str = "",
        ask: str = "",
        lead: str = "",
    ) -> str:
        """Write some tables under a heading, closed when there are many.

        What opens it holds no link of its own: a click there would both go
        somewhere and open it.
        """
        cards = self._cards(found)
        if len(self.model.tables) <= MANY:
            head = f'<a href="{at}">{name}</a>' if at else name
            return f"<section><h2>{head}{ask}</h2>{lead}{cards}</section>"
        if at:
            lead += f'<p><a href="{at}">About this folder</a></p>'
        elif ask:
            lead += f'<p class="muted">What this means{ask}</p>'
        return (
            f'<details class="group"><summary><h2>{name}</h2>'
            f'<span class="count">{len(found)}</span></summary>'
            f"{lead}{cards}</details>"
        )

    def _ask(self, place: str, asked: set[str] | None = None) -> str:
        """Put a question mark beside a word that needs explaining.

        It leads to the documentation, and with JavaScript it opens the
        explanation on the page (``site.js``). With ``asked``, only where the
        page has none for the word yet.
        """
        word = explain.words().get(place)
        if word is None or not self.explains:
            return ""
        if asked is not None:
            if place in asked:
                return ""
            asked.add(place)
        return (
            f' <a class="explain" data-word="{place}" href="{word.page}" '
            f'title="What this means" aria-label="{_e(word.name)}: '
            'what this means">?</a>'
        )

    def _cards(self, tables: Iterable[Table], up: str = "") -> str:
        cards = _join(
            f'<li class="card">{self._link(t, up=up)}'
            f"<p>{_e(words.first_sentence(t.description))}</p>"
            f'<ul class="badges"><li>{_chip(t)}</li>'
            f"{self._badges(t, up=up)}</ul></li>"
            for t in tables
        )
        return f'<ul class="cards">{cards}</ul>'

    def folder(self, folder: Folder) -> str:
        """Write a folder: what it says for its tables, and which they are."""
        project = self.model.project
        found = (
            [
                t
                for t in _by_kind(self.model.tables)
                if not t.is_imported
                and f"{project.folder(t).path}/".startswith(f"{folder.path}/")
            ]
            if project
            else []
        )
        values = {
            f"{group}:{name}": value
            for group, given in folder.defaults.items()
            for name, value in given.items()
        }
        rows = _join(
            f"<dt>{_e(field.title)}</dt>"
            f"<dd>{self._shown_value(field, values[f'{g.name}:{name}'])}"
            f"{_explained(field, values, g)}</dd>"
            for g in self.groups
            for name, field in g.table.items()
            if f"{g.name}:{name}" in values
        )
        shared = (
            f"""<section class="own"><h2>What its tables share</h2>
<p class="muted">Each table has this, unless its own page says otherwise.</p>
<dl>{rows}</dl></section>"""
            if rows
            else ""
        )
        cards = self._cards(found, up="../")
        tables = f"<section><h2>Tables</h2>{cards}</section>" if found else ""
        lists = _join(
            f'<li><a href="../codes/{slug(e.name)}.html">{_e(_short(e))}</a>'
            "</li>"
            for e in self.model.enums
            if self._list_file(e).startswith(f"codes/{folder.path}/")
        )
        if lists:
            tables += f"<section><h2>Code lists</h2><ul>{lists}</ul></section>"
        return f"""<header class="intro">
<p class="kind"><span class="badge">Folder</span>
<code>tables/{_e(folder.path)}</code></p>
<h1>{_e(folder.title)}</h1>
<div class="lead">{_prose(folder.description)}</div>
{self._change(f"tables/{folder.path}/_folder.yaml")}
</header>
{shared}
{tables}"""

    def matrix(self, up: str = "") -> str:
        """Draw the bus matrix: which fact uses which dimension."""
        facts = [*self.model.facts, *self.model.bridges]
        if self.folders:
            # One folder's facts together, as they are of one process.
            ordered = [t for _, found in self.folders for t in found]
            ordered += [t for found in self.shared.values() for t in found]
            facts = [t for t in ordered if t in facts]
        used = {
            c.references.name
            for f in facts
            for c in f.foreign_keys
            if c.references is not None
        }
        dimensions = [d for d in self.model.dimensions if d.name in used]
        if not facts or not dimensions:
            return ""
        heads = _join(
            f'<th scope="col"><span>{self._link(d, up=up)}</span></th>'
            for d in dimensions
        )
        rows = _join(
            f'<tr><th scope="row">{self._link(f, up=up)}</th>'
            + _join(_dot(f, d) for d in dimensions)
            + "</tr>"
            for f in facts
        )
        return f"""<section>
<h2>Bus matrix</h2>
<p class="muted">Which fact uses which dimension. Facts that share a dimension
can be compared by it; a number says it is used in several roles.</p>
<div class="scroll"><table class="matrix">
<thead><tr><td></td>{heads}</tr></thead>
<tbody>{rows}</tbody>
</table></div>
</section>"""

    # --- a table -----------------------------------------------------------

    def table(self, table: Table) -> str:
        """Write everything there is to say about one table."""
        other = _e(words.listed(list(table.aliases)))
        also = (
            f'<p class="muted">Also called {other}.</p>'
            if table.aliases
            else ""
        )
        draft = (
            ' <span class="badge wanted">Draft</span>'
            if self._is_draft(table)
            else ""
        )
        sections = [
            self._star(table),
            self._examples(table),
            self._measures(table),
            self._columns(table),
            self._drills(table),
            self._own(table),
            self._exempted(table),
            self._database(table),
        ]
        rest, rail = _contents(
            "\n".join(p for p in sections if p),
            {c.name for c in table.columns},
        )
        return f"""{PAGE}<header class="intro sheet">
<p class="kind">{_chip(table)}{self._ask(str(table.role or "").lower())}</p>
<h1>{_e(words.title(table))}{draft}</h1>
<div class="lead">{_prose(table.description)}</div>
{also}
{self._row_facts(table)}
</header>
</div>
<div class="page-side">
{self._facts_box(table)}
{rail}
</div>
<div class="rest">
{rest}
</div>
</div>"""

    def _inside(self, table: Table, up: str = "../") -> str:
        """Say which folder a table is in, or which project shares it."""
        project = self.model.project
        if table.is_imported:
            return f"Shared by {_e(self._lender(table))}"
        if project and (folder := project.folder(table)).path:
            return (
                f'<a href="{up}{_folder_page(folder)}">{_e(folder.title)}</a>'
            )
        return ""

    def _facts_box(self, table: Table) -> str:
        """Put beside the page what a reader looks up: whose it is, where."""
        rows = []
        inside = self._inside(table)
        if inside:
            shared = table.is_imported
            rows.append(
                ("Project", _e(self._lender(table)))
                if shared
                else ("Folder", inside)
            )
        for group, field in self._indexed():
            value = table.annotations.get(f"{group.name}:{field.name}")
            at = f"../fields/{group.name}-{field.name}.html"
            links = ", ".join(
                f'<a href="{at}#{slug(str(one))}">{_e(_named(field, one))}</a>'
                for one in field.values(value)
            )
            if links:
                rows.append((_e(field.title), links))
        rows.append(("In the database", f"<code>{_e(table.physical)}</code>"))
        said = _join(f"<dt>{name}</dt><dd>{what}</dd>" for name, what in rows)
        return (
            '<aside class="facts-box" aria-label="About this table">'
            f"<dl>{said}</dl>{self._change(self._file(table))}</aside>"
        )

    def _file(self, table: Table) -> str:
        """Name the file a table is written in, if that is in this project."""
        project = self.model.project
        if project is None or table.is_imported:
            return ""
        return project.files.get(table.name, "")

    def _change(self, file: str, up: str = "../") -> str:
        """Lead to the form of a file, if the website has the editor."""
        if not self.editor or not file:
            return ""
        at = "" if file == "." else f"#/{quote(file)}"
        return (
            f'<p class="change"><a href="{up}edit/index.html{at}">'
            "Propose a change</a></p>"
        )

    def _badges(self, table: Table, up: str = "../") -> str:
        """Show the fields a project wants seen first."""
        out = []
        if self._is_draft(table):
            out.append('<li><span class="badge wanted">Draft</span></li>')
        for group, field in self._indexed():
            value = table.annotations.get(f"{group.name}:{field.name}")
            at = f"{up}fields/{group.name}-{field.name}.html"
            out += [
                f'<li><a class="chip" href="{at}#{slug(str(one))}">'
                f"<span>{_e(field.title)}</span> {_e(_named(field, one))}"
                "</a></li>"
                for one in field.values(value)
            ]
        return _join(out)

    def _is_draft(self, table: Table) -> bool:
        project = self.model.project
        return project is not None and project.is_draft(table)

    def _lender(self, table: Table) -> str:
        """Name the project a table is shared by."""
        project = self.model.project
        lent = project.lent(table) if project else None
        return lent.project.title if lent else str(table.origin or "")

    def _groups_of(self, table: Table) -> tuple[Group, ...]:
        """List the own metadata of the project a table is in."""
        project = self.model.project
        lent = project.lent(table) if project else None
        return lent.project.groups if lent else self.groups

    def _row_facts(self, table: Table) -> str:
        """Say the grain, the type and the keys, each with what it means."""
        out: list[tuple[str, str, str]] = []
        if table.is_dimension:
            keys = [
                (words.titles(k.business), k.description)
                for k in table.unique_keys
            ] or [(words.titles(table.natural_keys), "")]
            out += [("Natural key", *key) for key in keys]
            if table.scd:
                out.append(("SCD type", *words.choice("scd_type", table.scd)))
        else:
            columns = [words.title(c) for c in table.grain_columns]
            said = words.sentence(table.grain_statement or "")
            out.append(("Grain", said, ", ".join(columns)))
            out += [
                ("Also unique", words.titles(k.columns), k.description)
                for k in table.unique_keys
            ]
            out += [
                ("Goes together", self._goes_together(c), "")
                for c in table.columns
                if c.determines
            ]
            out += [
                (
                    "Version",
                    (
                        f"{words.title(c)} as it was on the date of "
                        f"{words.as_of(c)}."
                    ),
                    "",
                )
                for c in table.columns
                if c.as_of is not None and c.as_of.target is not None
            ]
            if table.fact_type:
                found = words.choice("fact_type", table.fact_type)
                out.append(("Fact type", *found))
        asked: set[str] = set()
        rows = [
            f"<dt>{name}{self._ask(ASKED.get(name, ''), asked)}</dt>"
            f"<dd>{_e(said or more)}"
            + (
                f'<span class="definition">{_e(more)}</span>'
                if said and more
                else ""
            )
            + "</dd>"
            for name, said, more in out
            if said or more
        ]
        meaning = self._meaning(table, long=True)
        if meaning:
            linked = relation.of(self.model, table)
            if linked is not None:
                start, goal = (words.title(c) for c in linked.columns)
                said = f"Each row links {start} to {goal}."
                meaning += f'<span class="definition">{_e(said)}</span>'
            rows.append(
                f"<dt>Meaning{self._ask('meaning')}</dt><dd>{meaning}</dd>"
            )
        return f'<dl class="facts">{_join(rows)}</dl>' if rows else ""

    def _goes_together(self, column: Column) -> str:
        """Say what is the same in every row with one number."""
        found = [words.title(r.target) for r in column.determines if r.target]
        said = (
            f"Rows with the same {words.title(column)} have the same "
            f"{words.listed(found)}."
        )
        named = relation.number(self.model, column)
        if not isinstance(named, relation.Named):
            return said
        kind = words.meanings(self.model, _Bound(named.kind))[0]["name"]
        return f"{said} Each number is one {kind[:1].lower()}{kind[1:]}."

    def _meaning(self, element: Any, *, long: bool = False) -> str:
        """Write the terms an element is bound to, or why it has none."""
        out = []
        for term in words.meanings(self.model, element):
            name = _e(term["name"])
            if term["page"]:
                name = f'<a class="term" href="{_e(term["page"])}">{name}</a>'
            else:
                name = f'<span class="term">{name}</span>'
            status = term["status"]
            draft = f" {_status(status)}" if status in words.MARKED else ""
            grade = f"{term['grade']} " if term["grade"] else ""
            said = term["definition"]
            tip = f' title="{_e(said)}"' if said and not long else ""
            text = f"<span{tip}>{_e(grade)}{name}{draft}</span>"
            if long and said:
                text += f'<span class="definition">{_e(said)}</span>'
            out.append(text)
        if out:
            return "<br>".join(out)
        told = getattr(element, "means_from", ())
        if told:
            return f"Differs per row: see {_e(words.named(told))}"
        reason = element.unbound
        if reason is None:
            return ""
        if reason == UnboundReason.PENDING and not long:
            return '<span class="badge wanted">wanted</span>'
        if long:
            return f'<span class="muted">{_e(words.UNBOUND[reason])}</span>'
        return ""

    def _star(self, table: Table) -> str:
        """Draw the table with what it links to, and what links to it."""
        out = [
            (words.title(c), c.references.target)
            for c in table.foreign_keys
            if c.references is not None and c.references.target is not None
        ]
        back = [
            (words.title(c), t)
            for t in self.model.tables
            for c in t.foreign_keys
            if c.references is not None
            and c.references.target is table
            and t is not table
        ]
        if not out and not back:
            return ""
        heading = "Star schema"
        if table.is_dimension:
            heading = "Used by" if back else "References"
            left, right = back, out
        else:
            half = (len(out) + 1) // 2
            left, right = out[:half], out[half:]
        return f"""<section class="star">
<h2>{heading}</h2>
{self._drawing(table, left, right)}
</section>"""

    def _drawing(
        self,
        table: Table,
        left: list[tuple[str, Table]],
        right: list[tuple[str, Table]],
    ) -> str:
        wide, box, step = 720, 200, 62
        tall = max(len(left), len(right), 1) * step + 16
        middle = tall / 2
        parts: list[str] = []

        def place(side: list[tuple[str, Table]], x: int, edge: int) -> None:
            top = middle - len(side) * step / 2 + step / 2
            for i, (role, other) in enumerate(side):
                y = top + i * step
                near = x + box if x < edge else x
                bend = (near + edge) / 2
                parts.append(
                    f'<path d="M{near} {y} C{bend} {y} {bend} {middle} '
                    f'{edge} {middle}"/>'
                )
                name = words.title(other)
                second = (
                    f'<text class="role" x="{x + 14}" y="{y + 15}">'
                    f"{_e(_clip(name))}</text>"
                    if name.lower() != role.lower()
                    else ""
                )
                lift = -2 if second else 5
                kind = str(other.role or "").lower()
                parts.append(
                    f'<a href="../{self._at(other)}"><g class="node {kind}">'
                    f"<title>{_e(role)}: {_e(name)}</title>"
                    f'<rect x="{x}" y="{y - 23}" width="{box}" height="46" '
                    f'rx="6"/><text x="{x + 14}" y="{y + lift}">'
                    f"{_e(_clip(role))}</text>{second}</g></a>"
                )

        start = (wide - box) // 2
        # With nothing on the right, the drawing ends at the table.
        shown = wide if right else start + box + 1
        half = "" if right else " half"
        place(left, 1, start)
        place(right, wide - box - 1, start + box)
        kind = str(table.role or "").lower()
        parts.append(
            f'<g class="node here {kind}"><rect x="{start}" '
            f'y="{middle - 27}" width="{box}" height="54" rx="6"/>'
            f'<text x="{wide / 2}" y="{middle + 5}" text-anchor="middle">'
            f"{_e(_clip(words.title(table)))}</text></g>"
        )
        return (
            f'<div class="scroll"><svg class="drawing{half}" role="img" '
            f'viewBox="0 0 {shown} {tall}" aria-label="'
            f'{_e(words.title(table))} and the tables it connects to">'
            f"{_join(parts)}</svg></div>"
        )

    def _examples(self, table: Table) -> str:
        project = self.model.project
        if project is None:
            return ""
        rows = project.data_of(table).get("examples")
        if not isinstance(rows, list) or not rows:
            return ""
        rows = [r for r in rows if isinstance(r, Mapping)]
        names = list(dict.fromkeys(n for row in rows for n in row))
        by_name = {
            **{c.name.removesuffix("_key"): c for c in table.foreign_keys},
            **{c.name: c for c in table.columns},
        }
        numeric = {
            n
            for n in names
            if n in by_name
            and by_name[n].references is None
            and analysis.numeric(by_name[n])
        }
        right = {n: " class=number" if n in numeric else "" for n in names}
        heads = _join(
            f"<th{right[n]}>"
            f"{_e(words.title(by_name[n]) if n in by_name else n)}</th>"
            for n in names
        )
        body = _join(
            "<tr>"
            + _join(
                f"<td{right[n]}>{_e(_value(row.get(n)))}</td>" for n in names
            )
            + "</tr>"
            for row in rows
        )
        return f"""<section>
<h2>Example rows</h2>
<div class="scroll"><table class="rows">
<thead><tr>{heads}</tr></thead><tbody>{body}</tbody></table></div>
</section>"""

    def _measures(self, table: Table) -> str:
        if not table.measures:
            return ""
        out = []
        asked: set[str] = set()
        for column in table.measures:
            look, term, more = words.sums(column)
            # At the first of them only: it is the same word at each.
            ask = self._ask("additivity", asked)
            unit = (
                f' <span class="unit">{_e(words.unit(column))}</span>'
                if words.unit(column)
                else ""
            )
            meaning = self._meaning(column)
            out.append(
                f'<li id="{_e(column.name)}"><h3>{_e(words.title(column))}'
                f"{unit}</h3>{_prose(column.description)}"
                f'<p class="sum {look}"><strong>{_e(term)}</strong>{ask} '
                f"{_e(more)}</p>"
                + (
                    f'<p class="means">Meaning: {meaning}</p>'
                    if meaning
                    else ""
                )
                + self._column_extras(column)
                + "</li>"
            )
        return f"""<section>
<h2>Measures{self._ask("measures")}</h2>
<ul class="measures">{_join(out)}</ul>
</section>"""

    def _shown(self, table: Table) -> list[tuple[Group, Field]]:
        """List the columns' own fields that get a column in the list."""
        return [
            (group, field)
            for group in self._groups_of(table)
            for field in group.column.values()
            if field.show == "column"
        ]

    def _columns(self, table: Table) -> str:
        """List what is in the table, apart from its measures."""
        found = [
            c
            for c in table.columns
            if not c.is_measure and not words.is_machinery(c)
        ]
        links = [c for c in found if c.references is not None]
        own = [c for c in found if c.references is None]
        named = "Attributes"
        if table.is_fact:
            named = "Degenerate dimensions"
        lists = [
            self._column_list(table, "Dimensions", links),
            self._column_list(table, named, own),
        ]
        if table.is_dimension:
            lists.reverse()
        return _join(lists)

    def _column_list(
        self, table: Table, heading: str, found: list[Column]
    ) -> str:
        if not found:
            return ""
        shown = [
            (g, f)
            for g, f in self._shown(table)
            if any(f"{g.name}:{f.name}" in c.annotations for c in found)
        ]
        extra = _join(f"<th>{_e(f.title)}</th>" for _, f in shown)
        meanings = {c.name: self._column_meaning(c) for c in found}
        means = "<th>Meaning</th>" if any(meanings.values()) else ""
        links = heading == "Dimensions"
        first, second = ("Role", "Dimension") if links else ("Name", "Type")
        place = slug(heading) if links or table.is_fact else ""
        if links and table.is_dimension:
            place = "referenced-dimensions"
        rows = []
        for column in found:
            name = _e(words.title(column))
            if column.references is not None and column.references.target:
                target = column.references.target
                holds = self._link(target)
            elif column.enum is not None:
                at = f"../codes/{slug(column.enum.name)}.html"
                codes = ", ".join(column.enum.codes[:4])
                more = ", …" if len(column.enum.codes) > 4 else ""  # noqa: PLR2004
                holds = f'<a href="{at}">{_e(codes)}{more}</a>'
            else:
                holds = _e(words.kind_of_value(column))
                limits = words.limits(column)
                holds += f", {_e(limits)}" if limits else ""
            marks = (
                "" if column.required else '<span class="badge">optional</span>'
            )
            if column in table.natural_keys:
                marks = '<span class="badge key">natural key</span>'
            elif column in table.grain_columns:
                marks = '<span class="badge key">grain</span>'
            said = " ".join(column.description.split())
            own = _join(
                f'<td data-label="{_e(f.title)}">'
                f"{self._own_value(f, column, g)}</td>"
                for g, f in shown
            )
            rows.append(
                f'<tr id="{_e(column.name)}"><th scope="row">{name} {marks}'
                f"{f'<p>{_e(said)}</p>' if said else ''}</th>"
                f'<td data-label="{second}">{holds}</td>'
                + (
                    f'<td data-label="Meaning">{meanings[column.name]}</td>'
                    if means
                    else ""
                )
                + f"{own}</tr>"
            )
        return f"""<section>
<h2>{heading}{self._ask(place)}</h2>
<table class="columns">
<thead><tr><th>{first}</th><th>{second}</th>{means}{extra}</tr></thead>
<tbody>{_join(rows)}</tbody></table>
</section>"""

    def _column_meaning(self, column: Column) -> str:
        """Write what a column means, or what its codes are kinds of."""
        own = self._meaning(column)
        joins = words.relationship(self.model, column)
        if joins:
            own += f'<span class="definition">{_e(joins)}</span>'
        if own or column.enum is None or column.enum.uri is None:
            return own
        term = words.meanings(self.model, _Bound(column.enum.uri))[0]
        return f"a kind of {_term(term)}"

    def _own_value(self, field: Field, element: Any, group: Group) -> str:
        """Write the value of a project's own field."""
        value = element.annotations.get(f"{group.name}:{field.name}")
        return self._shown_value(field, value)

    @staticmethod
    def _shown_value(field: Field, value: Any) -> str:
        """Write a field's value, or each of several."""
        return ", ".join(
            Site._shown_one(field, one) for one in field.values(value)
        )

    @staticmethod
    def _shown_one(field: Field, value: Any) -> str:
        text = _e(_named(field, _value(value)))
        if field.type == "email":
            return f'<a href="mailto:{text}">{text}</a>'
        if field.type == "link" and re.match(r"https?://", str(value)):
            return f'<a href="{text}">{text}</a>'
        said = field.choices.get(str(value))
        if said and said != str(value):
            return f'<span title="{_e(said)}">{text}</span>'
        return text

    def _column_extras(self, column: Column) -> str:
        """Write every own field a measure has, as there is no table of them."""
        out = [
            f"{_e(field.title)}: {self._own_value(field, column, group)}"
            for group in self._groups_of(column.table)
            for field in group.column.values()
            if f"{group.name}:{field.name}" in column.annotations
        ]
        return f'<p class="muted">{" · ".join(out)}</p>' if out else ""

    def _drills(self, table: Table) -> str:
        if not table.hierarchies:
            return ""
        out = []
        for hierarchy in table.hierarchies:
            said = (
                _prose(hierarchy.description) if hierarchy.description else ""
            )
            out.append(
                f"<li><h3>{_e(words.spoken(hierarchy.name))}</h3>"
                f"{said}{_steps(hierarchy)}</li>"
            )
        return f"""<section>
<h2>Hierarchies</h2>
<ul class="drills">{_join(out)}</ul>
</section>"""

    def _own(self, table: Table) -> str:
        """Write a card for each of a project's own groups of fields."""
        cards = []
        for group in self._groups_of(table):
            rows = _join(
                f"<dt>{_e(field.title)}</dt>"
                f"<dd>{self._own_value(field, table, group)}"
                f"{_explained(field, table.annotations, group)}</dd>"
                for field in group.table.values()
                if f"{group.name}:{field.name}" in table.annotations
            )
            if rows:
                cards.append(
                    f'<section class="own"><h2>{_e(group.title)}</h2>'
                    f"<dl>{rows}</dl></section>"
                )
        return _join(cards)

    def _exempted(self, table: Table) -> str:
        """Say which rules don't hold for the table or a column, and why."""
        project = self.model.project
        if project is None:
            return ""
        titles = {r.code: r.title for r in self.model.registry.rules}
        of = {project.path_of(c): words.title(c) for c in table.columns}
        of[()] = "The whole table"
        rows = _join(
            f"<dt>{_e(of.get(path) or words.spoken(path[-1]))}</dt>"
            f"<dd>{_e(why)}"
            f'<span class="definition">{_e(code)}: '
            f"{_e(titles.get(code, ''))}</span></dd>"
            for path, reasons in project.exemptions(table).items()
            for code, why in reasons.items()
        )
        return (
            f'<section class="own"><h2>Exemptions</h2><dl>{rows}</dl></section>'
            if rows
            else ""
        )

    def _database(self, table: Table) -> str:
        """End with what the database calls it all, folded away."""
        rows = _join(
            f"<tr><td><code>{_e(c.physical)}</code></td>"
            f"<td>{_e(words.title(c))}</td>"
            f"<td><code>{_e(self._sql_types.get((table.name, c.name), ''))}"
            f"</code></td><td>{'not null' if c.required else ''}</td></tr>"
            for c in table.columns
        )
        return f"""<details class="database" id="physical-table">
<summary>Physical table</summary>
<p><code>{_e(table.physical)}</code></p>
<div class="scroll"><table class="rows"><thead><tr><th>Column</th>
<th>Name</th><th>Type</th><th></th></tr></thead>
<tbody>{rows}</tbody></table></div>
</details>"""

    @cached_property
    def _sql_types(self) -> dict[tuple[str, str], str]:
        from varda import gen_sql  # noqa: PLC0415 — only this section needs it

        try:
            sql = gen_sql.dialect(self.model.registry.options.dialect)
        except gen_sql.GenerationError:
            return {}
        out = {}
        for table in self.model.tables:
            for column in table.columns:
                try:
                    out[table.name, column.name] = gen_sql.sql_type(column, sql)
                except gen_sql.GenerationError:
                    continue
        return out

    # --- the other pages ---------------------------------------------------

    def codes(self, enum: Enumeration) -> str:
        """Write a code list, each code with what it stands for."""
        read = any(v.source_values for v in enum.values)

        def source(value: PermissibleValue) -> str:
            shown = [_e(s) or "&quot;&quot;" for s in value.source_values]
            listed = ", ".join(f"<code>{s}</code>" for s in shown)
            return f"<td>{listed}</td>" if read else ""

        measured = any(v.unit for v in enum.values)

        def unit(value: PermissibleValue) -> str:
            return f"<td>{_e(value.unit or '')}</td>" if measured else ""

        rows = _join(
            f"<tr><td><code>{_e(v.text)}</code></td>"
            f"<td>{_e(v.title or v.description or '')}</td>"
            f"{source(v)}"
            f"{unit(v)}"
            f"<td>{self._code_meaning(v.meaning)}</td></tr>"
            for v in enum.values
        )
        head = "<th>Source value</th>" if read else ""
        head += "<th>Unit</th>" if measured else ""
        used = [
            (t, c)
            for t in self.model.tables
            for c in t.columns
            if c.enum is enum
        ]
        where = _join(
            f"<li>{self._link(t)}, {_e(words.within(c))}</li>" for t, c in used
        )
        return f"""<header class="intro">
<p class="kind"><span class="badge">Code list</span></p>
<h1>{_e(_short(enum))}</h1>
<div class="lead">{_prose(enum.description)}</div>
{self._change(self._list_file(enum))}
</header>
<section><div class="scroll"><table class="rows">
<thead><tr><th>Code</th><th>Name</th>{head}<th>Meaning</th></tr></thead>
<tbody>{rows}</tbody></table></div></section>
<section><h2>Used in</h2><ul>{where}</ul></section>"""

    def _list_file(self, enum: Enumeration) -> str:
        project = self.model.project
        lists = project.codes.items() if project else ()
        return next(
            (rel for rel, doc in lists if doc.data.get("codes") == enum.name),
            "",
        )

    def _code_meaning(self, term: str | None) -> str:
        if term is None:
            return ""
        found = words.meanings(self.model, _Bound(term))[0]
        name = _e(found["name"])
        if found["page"]:
            name = f'<a class="term" href="{_e(found["page"])}">{name}</a>'
        said = found["definition"]
        return name + (f'<p class="muted">{_e(said)}</p>' if said else "")

    def _by_field(self, group: Group, field: Field) -> str:
        found: dict[str, list[Table]] = defaultdict(list)
        for table in self.model.tables:
            value = table.annotations.get(f"{group.name}:{field.name}")
            for one in dict.fromkeys(map(str, field.values(value) or [""])):
                found[one].append(table)
        order = [c for c in field.choices if c in found]
        order += sorted(v for v in found if v and v not in order)
        if "" in found:
            order.append("")
        sections = _join(
            f'<section id="{slug(value)}"><h2>'
            f"{_e(_named(field, value) if value else 'Nothing filled in')}"
            "</h2>"
            + (
                f'<p class="muted">{_e(said)}</p>'
                if (said := field.choices.get(value)) and said != value
                else ""
            )
            + "<ul>"
            + _join(
                f"<li>{self._link(t)} "
                f'<span class="muted">'
                f"{_e(words.first_sentence(t.description))}</span></li>"
                for t in found[value]
            )
            + "</ul></section>"
            for value in order
        )
        return f"""<header class="intro">
<h1>Tables by {_e(field.title.lower())}</h1>
<div class="lead">{_prose(field.help)}</div></header>
{sections}"""

    def _vocabulary(self) -> str:
        """List each term with where it is used, and the ones still wanted."""
        used: dict[str, tuple[dict[str, str], list[str]]] = {}
        wanted: list[str] = []
        answers = {str(a.element): a for a in bind.answers(self.model)}
        for table in self.model.tables:
            elements: list[Table | Column] = [table, *table.columns]
            for element in elements:
                where = self._where(table, element)
                for term in words.meanings(self.model, element):
                    entry = used.setdefault(term["iri"], (term, []))
                    grade = f" ({term['grade']})" if term["grade"] else ""
                    entry[1].append(where + _e(grade))
                if element.unbound == UnboundReason.PENDING:
                    said = _e(words.first_sentence(_wish(element)))
                    answer = self._answer(answers.get(str(element)))
                    wanted.append(f"<li>{said} <br>{where}{answer}</li>")
        # A code list and its codes mean terms too, wherever a table uses it.
        for enum in self.model.enums:
            at = f'<a href="codes/{slug(enum.name)}.html">'
            listed = f"{at}{_e(_short(enum))}</a>"
            for uri, code in (
                (enum.uri, ""),
                *((v.meaning, v.text) for v in enum.values),
            ):
                if uri is None:
                    continue
                for term in words.meanings(self.model, _Bound(uri)):
                    entry = used.setdefault(term["iri"], (term, []))
                    own = f", code {_e(code)}" if code else ", the code list"
                    entry[1].append(listed + own)
        rows = _join(
            f"<tr><th scope=row>{_term(term)}"
            f"{_said(term['definition'])}"
            f'</th><td data-label="Used by">{"<br>".join(places)}</td></tr>'
            for term, places in sorted(
                used.values(), key=lambda u: u[0]["name"].lower()
            )
        )
        missing = (
            f"""<section><h2>Terms still wanted</h2>
<p class="muted">The tables hold these, and use no term of the vocabulary
for them yet.</p><ul class="wanted">{_join(wanted)}</ul></section>"""
            if wanted
            else ""
        )
        return f"""<header class="intro"><h1>Terms used</h1>
<div class="lead"><p>The terms these tables use, and which table, column or
code holds what each one means.</p></div></header>
{missing}
<section><h2>Terms in use</h2>
<table class="columns"><thead><tr><th>Term</th><th>Used by</th></tr></thead>
<tbody>{rows}</tbody></table></section>"""

    def _answer(self, answer: bind.Answer | None) -> str:
        """Say what the vocabulary's keepers answered to a request."""
        if answer is None:
            return ""
        if answer.iri is None:
            return f"<br><b>The vocabulary said no:</b> {_e(answer.why)}"
        term = words.entry(self.model, answer.iri)
        return f"<br><b>The vocabulary has it now:</b> {_term(term)}"

    def _where(self, table: Table, element: Table | Column) -> str:
        if isinstance(element, Table):
            return self._link(table, up="")
        name = _e(words.within(element))
        at = f"{self._at(table)}#{_e(element.name)}"
        return f'{self._link(table, up="")}, <a href="{at}">{name}</a>'

    # --- for machines ------------------------------------------------------

    def _index(self) -> list[dict[str, str]]:
        """List what search finds, with the other names it is found by.

        The terms the model uses are in it too, and lead to the vocabulary's
        website. A link to one shows a card made from the same entry.
        """
        out: list[dict[str, str]] = []
        for table in self.model.tables:
            kind = words.KIND.get(str(table.role), "Table")
            at = self._at(table)
            also = [table.physical, *words.known_as(self.model, table)]
            out.append(
                {
                    "n": words.title(table),
                    "k": kind,
                    "u": at,
                    "a": " ".join(also),
                    "d": words.first_sentence(table.description),
                }
            )
            for column in table.columns:
                if words.is_machinery(column):
                    continue
                also = [column.physical]
                also += words.known_as(self.model, column)
                out.append(
                    {
                        "n": words.title(column),
                        "k": f"in {words.title(table)}",
                        "u": f"{at}#{column.name}",
                        "a": " ".join(also),
                        "d": words.first_sentence(column.description),
                    }
                )
        out += [
            {
                "n": _short(e),
                "k": "Code list",
                "u": f"codes/{slug(e.name)}.html",
                "a": " ".join([*e.codes, *(v.title or "" for v in e.values)]),
                "d": words.first_sentence(e.description),
            }
            for e in self.model.enums
        ]
        return out + self._terms()

    def _terms(self) -> list[dict[str, str]]:
        """List the terms the model uses that have a page to go to."""
        model = self.model
        pinned = model.registry.pinned
        if pinned is None:
            return []
        used = [
            term["iri"]
            for table in model.tables
            for element in (table, *table.columns)
            for term in words.meanings(model, element)
        ]
        for enum in model.enums:
            meant = [enum.uri, *(v.meaning for v in enum.values)]
            used += [model.expand(m) or m for m in meant if m]
        out = []
        for iri in words.with_terms(model, used):
            found = pinned.find(iri)
            if found is None or not found[0].site or not found[1].get("page"):
                continue
            digest, entity = found
            name = digest.text(entity.get("name"))
            entry = {
                "n": name,
                "k": words.ENTITY.get(str(entity.get("kind")), "Property"),
                "u": f"{digest.site}{entity['page']}",
                "a": " ".join(
                    n for n in words.names_of(model, [iri]) if n != name
                ),
                "d": words.first_sentence(
                    digest.text(entity.get("definition"))
                ),
                "s": str(entity.get("status") or ""),
                "w": digest.modules.get(str(entity.get("module")), ""),
            }
            instead = [
                pinned.label(i).partition(" (")[0].strip('"')
                for i in entity.get("replacedBy") or []
            ]
            if instead:
                entry["r"] = words.listed(instead, "or")
            if any(
                digest.text(term[1].get("name")) == name
                for t in entity.get("terms") or []
                if (term := pinned.find(t)) is not None
            ):
                # Its term of the same name is found instead; the card stays.
                entry["c"] = "1"
            out.append(entry)
        return out

    def data(self) -> dict[str, Any]:
        """Give the model as plain data, for whatever else wants to read it."""
        return {
            "format": "varda-model/0",
            "name": self.model.name,
            "title": self._title,
            "tables": [self._table_data(t) for t in self.model.tables],
        }

    def _table_data(self, table: Table) -> dict[str, Any]:
        project = self.model.project
        return {
            "name": table.name,
            "title": words.title(table),
            "kind": str(table.role or "").lower(),
            "description": table.description,
            "folder": project.folder(table).path
            if project and not table.is_imported
            else "",
            "shared_from": table.origin,
            "draft": self._is_draft(table),
            "physical_name": table.physical,
            "grain": table.grain_statement,
            "means": words.meanings(self.model, table),
            "fields": self._own_data(table),
            "columns": [
                {
                    "name": c.name,
                    "title": words.title(c),
                    "role": str(c.role or "").lower(),
                    "description": c.description,
                    "physical_name": c.physical,
                    "type": c.range,
                    "required": c.required,
                    "references": c.references.name if c.references else None,
                    "unit": c.unit,
                    "unit_from": c.unit_from.name if c.unit_from else None,
                    "means_from": [r.name for r in c.means_from],
                    "means": words.meanings(self.model, c),
                    "fields": self._own_data(c),
                }
                for c in table.columns
            ],
        }

    def _own_data(self, element: Table | Column) -> dict[str, Any]:
        return {
            tag: value
            for tag, value in element.annotations.items()
            if not tag.startswith("varda:")
        }


class _Bound:
    """Something bound to one term, for reading a code's meaning."""

    def __init__(self, uri: str) -> None:
        from varda.snapshot import Mappings  # noqa: PLC0415

        self.uri = uri
        self.mappings = Mappings()


def page_of(table: Table) -> str:
    """Say where a table's page is in the site."""
    return f"tables/{slug(table.name)}.html"


def place_of(column: Column) -> str | None:
    """Say where a column is on its table's page: ``None`` when it isn't.

    A key that is there for the database only has no line of its own.
    """
    if words.is_machinery(column) and not column.is_measure:
        return None
    return f"{page_of(column.table)}#{quote(column.name)}"


def preview(model: Model, shown: Table | Enumeration | Folder) -> str:
    """Write one page on its own, styles included, for the editor."""
    pages = Site(model, explains=False)
    if isinstance(shown, Table):
        body = pages.table(shown)
    elif isinstance(shown, Enumeration):
        body = pages.codes(shown)
    else:
        body = pages.folder(shown)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<style>{styles()}</style><script>{theme()}</script></head>"
        f'<body class="preview"><main id="main">{body}</main></body></html>'
    )


def _contents(body: str, taken: set[str]) -> tuple[str, str]:
    """Give each part of a page an address, and list them beside it."""
    parts: list[tuple[str, str]] = []

    def named(found: re.Match[str]) -> str:
        at = slug(html.unescape(found[2]))
        while at in taken or at in dict(parts):
            at += "-part"
        parts.append((at, found[2]))
        return f'<section{found[1]} id="{at}">\n<h2>{found[2]}{found[3]}</h2>'

    body = re.sub(
        r"<section([^>]*)>\s*<h2>([^<]+?)((?: <a [^>]*>\?</a>)?)</h2>",
        named,
        body,
    )
    parts.append(("physical-table", "Physical table"))
    if len(parts) < 3:  # noqa: PLR2004 - two need no list
        return body, ""
    items = _join(f'<li><a href="#{at}">{name}</a></li>' for at, name in parts)
    return body, (
        '<nav class="rail" aria-label="On this page">'
        f'<p class="rail-head">On this page</p><ol>{items}</ol></nav>'
    )


def _explained(field: Field, values: Mapping[str, Any], group: Group) -> str:
    """Say what a choice means, beside it. Several each say it on hover."""
    value = str(values.get(f"{group.name}:{field.name}"))
    said = field.choices.get(value)
    if not said or said == value:
        return ""
    return f' <span class="muted">{_e(said)}</span>'


def _by_kind(tables: Iterable[Table]) -> list[Table]:
    """Put the facts first, then the dimensions and the bridges."""
    order = ("FACT", "DIMENSION", "BRIDGE")
    return sorted(
        tables, key=lambda t: (order.index(str(t.role)), words.title(t))
    )


def _folder_page(folder: Folder) -> str:
    return f"folders/{slug(folder.path)}.html"


def _chip(table: Table) -> str:
    role = str(table.role or "")
    return (
        f'<span class="badge {role.lower()}">'
        f"{words.KIND.get(role, 'Table')}</span>"
    )


def _mark(table: Table) -> str:
    """Mark a table's kind with its first letter, where kinds are mixed."""
    kind = words.KIND.get(str(table.role), "Table")
    return f'<span class="mark {kind.lower()}" title="{kind}">{kind[0]}</span> '


def _said(text: str) -> str:
    return f"<p>{_e(text)}</p>" if text else ""


def _named(field: Field, value: Any) -> str:
    """Write one value as people know it: a name on GitHub has an ``@``."""
    return f"@{value}" if field.type == "github" else str(value)


def slug(name: str) -> str:
    """Write a name as part of an address: ``train-service``."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", name)
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "none"


def _short(enum: Enumeration) -> str:
    """Name a code list without the word that says it is one."""
    return words.spoken(enum.name.removesuffix("Code").removesuffix("Codes"))


def _count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def _clip(text: str, most: int = 24) -> str:
    return text if len(text) <= most else f"{text[: most - 1].rstrip()}…"


def _wish(element: Table | Column) -> str:
    """Say what a wanted term should mean."""
    return element.wanted or element.description or words.title(element)


def _value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _dot(fact: Table, dimension: Table) -> str:
    """Write one place of the matrix: used how often, and in what roles."""
    roles = [
        words.within(c)
        for c in fact.foreign_keys
        if c.references is not None and c.references.name == dimension.name
    ]
    if not roles:
        return "<td></td>"
    said = f"{words.title(fact)} by {words.listed(roles)}"
    mark = len(roles) if len(roles) > 1 else ""
    return (
        f'<td><span class="dot" title="{_e(said)}">{mark}'
        f'<span class="hide">{_e(said)}</span></span></td>'
    )


def _term(term: Mapping[str, str]) -> str:
    name = _e(term["name"])
    if term["page"]:
        return f'<a class="term" href="{_e(term["page"])}">{name}</a>'
    return f'<span class="term">{name}</span>'


def _steps(hierarchy: Hierarchy) -> str:
    if hierarchy.kind != HierarchyKind.LEVELS:
        said = "A parent-child hierarchy: each row names its parent."
        return f'<p class="muted">{said}</p>'
    names = [
        words.title(level.column) if level.column else level.spec
        for level in hierarchy.levels
    ]
    items = _join(f"<li>{_e(name)}</li>" for name in names)
    return f'<ol class="path">{items}</ol>'
