"""Generate the reference pages from the package itself.

Run before the site build. Nothing it produces is committed —
``docs/reference/`` is git-ignored — which is the point: a hand-written table
of the rules disagrees with the code within two releases, and the
disagreement is invisible because both halves look authoritative.

Everything here reads the same registry ``varda check`` reads, so the docs and
the tool cannot give different answers. It walks *every* active extension
rather than only Varda, so an organization building these docs with its own
extension installed gets its own vocabulary documented for free.

Deliberately writes plain files rather than using a site-generator plugin.
The static-site tooling in this corner of the ecosystem is in flux, and a
script that writes Markdown works with any of them; a plugin binds the docs to
one tool's extension API.
"""

from __future__ import annotations

import dataclasses
import inspect
import pathlib
import subprocess
import sys
from typing import TYPE_CHECKING

from varda.project import checks, fields
from varda.registry import Config, Registry, installed

if TYPE_CHECKING:
    from collections.abc import Mapping

OUT = pathlib.Path(__file__).resolve().parents[1] / "docs" / "reference"

SEVERITY_ICON = {
    "error": ":octicons-x-circle-16:{ .sev-error }",
    "warning": ":octicons-alert-16:{ .sev-warning }",
    "info": ":octicons-info-16:{ .sev-info }",
}

FAMILIES = (
    (
        "P0",
        "The files",
        (
            "Whether the files say what a table file can say. Each finding "
            "names the file and the line, and everything after this reads "
            "what they describe."
        ),
    ),
    (
        "P1",
        "Example rows",
        (
            "Whether a table's own made-up rows agree with what it says: "
            "that its grain tells them apart, and that each value fits its "
            "column. A row that does not is a mistake in one of the two."
        ),
    ),
    (
        "V2",
        "Grain",
        (
            "What one row of a table is — declared as a column set a "
            "validator can test, and as a sentence it cannot."
        ),
    ),
    (
        "V3",
        "Identity",
        (
            "What makes two rows the same thing: the surrogate key facts "
            "join to, the natural key a loader matches on, and the "
            "uniqueness a model declares for itself."
        ),
    ),
    (
        "V4",
        "References between tables",
        (
            "Foreign keys and what they may point at. A star becomes a "
            "normalized schema one wrong reference at a time."
        ),
    ),
    (
        "V5",
        "Time",
        (
            "How a table behaves as the data behind it changes: a fact's "
            "temporal shape, and a dimension's answer to a source that has "
            "been updated."
        ),
    ),
    (
        "V6",
        "Hierarchies",
        (
            "The named paths a dimension is drilled down. The largest band, "
            "and the one whose central claim is least checkable: that a "
            "level is a real column is a question about the schema, and "
            "that each rolls up into exactly one parent is a question about "
            "the data."
        ),
    ),
    (
        "V7",
        "Measures",
        (
            "The most expensive class of error a dimensional model "
            "produces. A structural mistake usually breaks a query; an "
            "additivity mistake returns a number that looks entirely "
            "reasonable and is wrong, to someone who will act on it."
        ),
    ),
    (
        "V8",
        "Physical naming and types",
        (
            "What the generators emit. A physical name identifies one table "
            "or one column, or it identifies nothing; a type facet "
            "parameterizes the emitted type, or it parameterizes nothing."
        ),
    ),
    (
        "V9",
        "Meaning",
        (
            "What a table, a column and a code mean, held against the "
            "vocabulary the project pins. Silent in a project that pins none."
        ),
    ),
)


#: What a heading and an introduction say of each part a field is on.
PARTS = {
    "table": (
        "A table",
        (
            "At the top level of a file in `tables/`, after `dimension:`, "
            "`fact:` or `bridge:` and the name."
        ),
    ),
    "link": (
        "A referenced dimension",
        (
            "Under `dimensions:`, for each role. `carrier: Carrier` is short "
            "for `carrier: {to: Carrier}`."
        ),
    ),
    "column": (
        "An attribute or a degenerate dimension",
        (
            "Under `attributes:` and `degenerate_dimensions:`, for each "
            "column. `scac: text(4)` is short for `scac: {type: text(4)}`."
        ),
    ),
    "measure": ("A measure", "Under `measures:`, for each one."),
    "codes": (
        "A code list",
        "At the top level of a file in `codes/`, after `codes:` and the name.",
    ),
    "value": (
        "A code",
        (
            "Under `values:`, for each code. `ROAD: Road` is short for "
            "`ROAD: {title: Road}`."
        ),
    ),
}


def _cell(text: str) -> str:
    """Write text so it stays in one cell of a table."""
    return " ".join(text.split()).replace("|", "\\|")


def _field_rows(declared: Mapping[str, fields.Field]) -> list[str]:
    """Render the fields of one part, in the order the form has them."""
    out = ["| Field | Holds | Asked | Meaning |", "| --- | --- | --- | --- |"]
    for name, one in declared.items():
        kind = f"several: {one.type}" if one.many else one.type
        asked = "always" if one.locked else one.level
        where = f" Only on a {' or '.join(one.kinds)}." if one.kinds else ""
        shown = f" For example `{one.example}`." if one.example else ""
        out.append(
            f"| `{name}` | {_cell(kind)} | {asked} "
            f"| {_cell(one.help + where + shown)} |"
        )
    return [*out, ""]


def _choices(declared: Mapping[str, fields.Field], mark: str) -> list[str]:
    """Render what each field with choices can hold."""
    out: list[str] = []
    for name, one in declared.items():
        if not one.choices:
            continue
        out += [f"{mark} `{name}`", ""]
        for value, helped in one.choices.items():
            title = one.labels.get(value, "")
            text = ". ".join(x.rstrip(".") for x in (title, helped) if x)
            out.append(
                f"- `{value}`: {_cell(text)}." if text else f"- `{value}`"
            )
        out.append("")
    return out


def fields_page() -> str:
    """Build the reference of everything a file can say."""
    out = [
        "# Fields",
        "",
        (
            "Everything a table file and a code list can say, generated from "
            "the declaration the form, the JSON Schema and the checks are "
            "made from. *Asked* is what varda asks out of the box; a project "
            "and a folder say otherwise under "
            "[`requirements:`](../table-files.md)."
        ),
        "",
    ]
    for part, declared in fields.core().items():
        title, said = PARTS[part]
        out += [f"## {title}", "", said, ""]
        out += [*_field_rows(declared), *_choices(declared, "###")]
    for ext in installed(Config()):
        if ext.fields is None:
            continue
        group = fields.given(ext)
        out += [f"## {group.title} — `{group.name}:`", ""]
        if group.help:
            out += [group.help, ""]
        for title, own in (
            ("On a table", group.table),
            ("On a column", group.column),
        ):
            if own:
                out += [f"### {title}", ""]
                out += [*_field_rows(own), *_choices(own, "####")]
    return "\n".join(out)


#: Where each word is met, in the order somebody making a table meets them.
MET = {
    "kind": "The kinds of table",
    "table": "On a table",
    "link": "On a referenced dimension",
    "column": "On a degenerate dimension",
    "measure": "On a measure",
}


#: The choices whose mistakes go unnoticed, and are costly to change later.
COSTLY = (
    ("table", "scd_type"),
    ("table", "grain"),
    ("table", "grain_columns"),
    ("measure", "additivity"),
)


def _more(one: Mapping[str, str]) -> str:
    """Link a word to where the documentation says more about it."""
    return f"[{one['title']}](../{one['read']})"


def databases_page() -> str:
    """Build the page for somebody who knows tables, keys and SQL."""
    parts = {"kind": fields.kinds(), **fields.core()}
    matter = [
        _more(dataclasses.asdict(parts[part][name])) for part, name in COSTLY
    ]
    out = [
        "# If you know databases",
        "",
        (
            "You know tables, keys and SQL. Most words of dimensional "
            "modeling are close to something you know, and each differs from "
            "it in one way that matters. The form of `varda edit` says the "
            "same behind each question mark."
        ),
        "",
        (
            "Some choices are worth the most of your time: "
            f"{', '.join(matter[:-1])} and {matter[-1]}. A wrong one is easy "
            "to miss, and costly to change later."
        ),
        "",
    ]
    for part, declared in parts.items():
        rows = []
        for one in declared.values():
            told = dataclasses.asdict(one)
            for said in (told, *({**told, **o} for o in one.on.values())):
                if said["like"] and (said is told or said["like"] != one.like):
                    cells = _more(said), said["like"], said["but"]
                    rows.append(f"| {' | '.join(map(_cell, cells))} |")
        if rows:
            out += [f"## {MET[part]}", ""]
            out += ["| In Varda | You may know it as | The difference |"]
            out += ["| --- | --- | --- |", *rows, ""]
    return "\n".join([*out, "[See every field](fields.md)"])


def rules_page() -> str:
    """Build the conformance-rule reference."""
    found = Registry.of(checks.EXTENSION, *installed(Config()))
    registered = found.rules
    overrides = found.severities
    out = [
        "# Rules",
        "",
        (
            f"{len(registered)} rules, generated from the registry. "
            "`varda rules` prints the same list."
        ),
        "",
        (
            "Severity is what the rule ships with. A project overrides it "
            "under `rules:` in `varda.yaml`, and an extension may propose a "
            "different default — see [Extending](../extending.md#severity)."
        ),
        "",
    ]
    for prefix, title, blurb in FAMILIES:
        group = [r for r in registered if r.code.startswith(prefix)]
        if not group:
            continue
        out += [f"## {title}", "", blurb, ""]
        for rule in group:
            code, rule_title = rule.code, rule.title
            effective = overrides.get(code, rule.severity)
            icon = SEVERITY_ICON.get(effective, "")
            out += [
                f"### `{code}` {{ #{code.lower()} }}",
                "",
                f"{icon} **{effective}** — {rule_title}",
                "",
            ]
            if rule.doc:
                # `inspect.cleandoc`, not `textwrap.dedent`. A docstring's
                # first line is flush against the opening quotes while the
                # rest is indented, so the *common* prefix dedent looks for
                # is empty and it strips nothing — leaving four spaces on
                # every continuation line, which Markdown renders as a code
                # block. The reasoning then arrives as monospace with a copy
                # button instead of as prose.
                out += [inspect.cleandoc(rule.doc), ""]
    return "\n".join(out)


def cli_page() -> str:
    """Build the command reference from the CLI's own help output.

    Captured by running the tool rather than by introspecting ``argparse``.
    Reaching into a parser's private attributes would document a structure
    that happens to exist today; running ``--help`` documents exactly what a
    user sees.
    """
    out = [
        "# Command line",
        "",
        (
            "Exit codes are part of the contract, because these run in CI: "
            "`0` success, `1` the model or the run failed, `2` the "
            'invocation was wrong. A tool that returns `0` for "I could not '
            'tell" is one that turns a red build green.'
        ),
        "",
    ]
    for cmd in (
        "",
        "init",
        "check",
        "serve",
        "edit",
        "generate",
        "verify",
        "doctor",
        "upgrade",
        "site",
        "schema",
        "codeowners",
        "bind",
        "bind pull",
        "bind enums",
        "bind suggest",
        "bind fix",
        "rules",
        "ext",
        "convert",
    ):
        tail = cmd.split()
        argv = [sys.executable, "-m", "varda", *tail, "--help"]
        result = subprocess.run(  # noqa: S603
            argv, capture_output=True, encoding="utf-8", check=False
        )
        heading = f"`varda {cmd}`" if cmd else "`varda`"
        out += [
            f"## {heading}",
            "",
            "```console",
            result.stdout.strip(),
            "```",
            "",
        ]
    return "\n".join(out)


def main() -> None:
    """Write every generated reference page."""
    OUT.mkdir(parents=True, exist_ok=True)
    for filename, builder in (
        ("fields.md", fields_page),
        ("if-you-know-databases.md", databases_page),
        ("rules.md", rules_page),
        ("cli.md", cli_page),
    ):
        (OUT / filename).write_text(builder() + "\n", encoding="utf-8")
        sys.stdout.write(f"wrote docs/reference/{filename}\n")


if __name__ == "__main__":
    main()
