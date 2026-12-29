"""Table files: read, checked, converted to, published and edited.

The example project is the fixture, copied where a test changes it, so what
these tests hold is what somebody trying the format sees.
"""

from __future__ import annotations

import contextlib
import dataclasses
import difflib
import html.parser
import http.client
import http.server
import json
import pathlib
import re
import shutil
import subprocess
import sys
import threading
from typing import TYPE_CHECKING, Any

import jsonschema  # type: ignore[import-untyped]
import pytest
import yaml

from varda import api, cli, linkml
from varda.ext import Extension, ExtensionError, Options
from varda.linkml import settings as linkml_settings
from varda.project import (
    beside,
    editor,
    fields,
    load,
    merge,
    reader,
    schema,
    server,
    site,
)
from varda.project import source as files
from varda.project.editor import EditError, Editor
from varda.snapshot import ColumnRole, Place, UnboundReason

if TYPE_CHECKING:
    from collections.abc import Iterator

    from varda.snapshot import Model

LINKML = pathlib.Path(__file__).parent / "fixtures" / "linkml"
EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
LOGISTICS = EXAMPLES / "logistics"
SITE_LINE = "site: https://mluttikh.github.io/acme-logistics-mart-demo/\n"
MANIFEST_SCHEMA = (
    pathlib.Path(__file__).parent
    / "fixtures"
    / "binding-manifest-1.schema.json"
)


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    """Copy the example project, to change it."""
    root = tmp_path / "logistics"
    shutil.copytree(LOGISTICS, root)
    return root


def change(root: pathlib.Path, file: str, old: str, new: str) -> None:
    path = root / file
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def said(root: pathlib.Path) -> list[str]:
    """Check a project, and write each finding on one line."""
    report = api.check(api.load(root))
    return [
        f"{i.severity} {i.code} {i.subject}: {i.message}"
        for i in report.issues
        if i.severity != "info"
    ]


# ---------------------------------------------------------------------------
# From LinkML
# ---------------------------------------------------------------------------


def described(model: pathlib.Path) -> Model:
    """Read a LinkML model as `varda convert` does."""
    return linkml_settings.Settings.near(model).model(model)


def converted(model: str, out: pathlib.Path) -> pathlib.Path:
    found, _ = linkml.convert(LINKML / model)
    for rel, text in found.items():
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return out


def test_a_converted_model_generates_the_same_files(
    tmp_path: pathlib.Path,
) -> None:
    """The retail example comes out of every generator byte for byte.

    But for the logical names, which lose the ``Dim`` and ``Fct`` that a
    table file has no use for, also as words, and the name of the file read.
    """
    before = api.generate(described(LINKML / "retail.yaml")).artifacts
    root = converted("retail.yaml", tmp_path / "retail")
    after = api.generate(api.load(root)).artifacts
    assert set(before) == set(after)
    for rel, text in before.items():
        short = re.sub(r"\b(Dim|Fct|Bridge)(?=[A-Z])", "", text)
        short = re.sub(
            r'(?<="title": ")(?:Dim|Fct|Bridge) (.)',
            lambda found: found[1].upper(),
            short,
        )
        assert short.replace("retail.yaml", "varda.yaml") == after[rel], rel


def test_a_converted_model_keeps_its_license(tmp_path: pathlib.Path) -> None:
    """LinkML has it as one text."""
    text = (LINKML / "retail.yaml").read_text(encoding="utf-8")
    model = tmp_path / "licensed.yaml"
    model.write_text(f"license: CC0-1.0\n{text}", encoding="utf-8")
    out = tmp_path / "out"
    assert cli.main(["convert", str(model), "--out", str(out)]) == 0
    found = api.load(out).project
    assert found is not None
    assert found.license is not None
    assert found.license.title == "CC0-1.0"


def test_a_harder_model_converts_without_an_error(
    tmp_path: pathlib.Path,
) -> None:
    root = converted("snowflake.yaml", tmp_path / "snowflake")
    assert not said(root)
    before = described(LINKML / "snowflake.yaml")
    after = api.load(root)
    for old, new in zip(before.tables, after.tables, strict=True):
        assert old.physical == new.physical
        assert {c.physical: c.range for c in old.columns} == {
            c.physical: c.range for c in new.columns
        }


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def test_the_example_is_clean() -> None:
    assert not said(LOGISTICS)


def test_the_table_in_the_docs_works(project: pathlib.Path) -> None:
    page = (EXAMPLES.parent / "docs" / "table-files.md").read_text(
        encoding="utf-8"
    )
    blocks = [part.split("```")[0] for part in page.split("```yaml\n")[1:]]
    table, folder, policy = (
        next(b for b in blocks if b.startswith(first))
        for first in ("fact:", "title:", "requirements:")
    )
    wanted = files.parse(pathlib.Path("varda.yaml"), policy).data
    groups = load(project).groups
    assert not [*fields.check_requirements(wanted["requirements"], groups)]
    (project / SHIPMENT).write_text(table, encoding="utf-8")
    (project / TRANSPORT).write_text(folder, encoding="utf-8")
    assert not said(project)


def test_your_own_field_is_asked_for_everywhere(
    project: pathlib.Path,
) -> None:
    """A new file in ``fields/`` is enough: no Python, no registration."""
    (project / "fields" / "retention.yaml").write_text(
        "title: Retention\n"
        "table:\n"
        "  years:\n"
        "    title: Years kept\n"
        "    type: integer\n"
        "    help: How many years a row is kept.\n"
        "    required: true\n",
        encoding="utf-8",
    )
    found = said(project)
    assert len(found) == len(load(project).tables)
    assert all("years" in f and "How many years" in f for f in found)
    built = schema.build(load(project))
    assert "retention" in built["table"]["properties"]
    change(
        project, CARRIER, "attributes:", "retention: {years: 7}\nattributes:"
    )
    assert len(said(project)) == len(found) - 1
    page = site.build(api.load(project))["tables/carrier.html"]
    assert "Years kept" in page


def test_a_table_gets_the_columns_nobody_writes() -> None:
    model = api.load(LOGISTICS)
    table = model.table("Shipment")
    assert table is not None
    assert table.physical == "fct_shipment"
    carrier = table.column("carrier_key")
    assert carrier is not None
    assert carrier.role == ColumnRole.FOREIGN_KEY
    assert carrier.references is not None
    assert carrier.references.target is model.table("Carrier")
    weight = table.column("total_gross_weight_kg")
    assert weight is not None
    # What the named type `weight` in varda.yaml stands for.
    assert (weight.precision, weight.scale, weight.unit) == (12, 1, "kg")


def test_the_vocabulary_says_how_a_term_is_bound() -> None:
    """One word, ``means``: a class, a property and a term each go right."""
    model = api.load(LOGISTICS)
    shipment, warehouse = model.table("Shipment"), model.table("Warehouse")
    party = model.table("Party")
    assert shipment is not None
    assert shipment.uri == "acmeo:Shipment"
    assert warehouse is not None
    assert warehouse.uri is None
    assert warehouse.mappings.exact == ("acme:warehouse",)
    assert party is not None
    country = party.column("country_code")
    assert country is not None
    assert country.unbound == UnboundReason.PENDING
    assert country.wanted == "The country a party is established in"
    assert party.wanted is None


def test_a_request_goes_to_the_vocabulary_in_its_own_words(
    project: pathlib.Path,
) -> None:
    """What the term should mean, not what this one column holds."""

    def wanted() -> dict[str, str]:
        text = api.generate(api.load(project)).artifacts["bindings.json"]
        return {
            w.get("column") or w["table"]: w["description"]
            for w in json.loads(text)["wanted"]
        }

    place = "mart.dim_party.country_code"
    assert wanted()[place] == "The country a party is established in"
    party = "tables/shared/party.yaml"
    # A table asks as a column does, and its text may run over lines.
    change(
        project,
        party,
        "means: acmeo:Party",
        "means:\n  wanted: >-\n    A person or company\n    Acme deals with",
    )
    assert wanted()["mart.dim_party"] == "A person or company Acme deals with"
    # The column has a description of its own, and keeps it.
    text = api.generate(api.load(project)).artifacts["bindings.json"]
    tables = {t["name"]: t for t in json.loads(text)["tables"]}
    columns = {c["name"]: c for c in tables["mart.dim_party"]["columns"]}
    assert columns["country_code"]["description"].endswith("alpha-2.")


def published(root: pathlib.Path) -> dict[str, Any]:
    """Write a project's manifest, in the format termloom publishes."""
    text = api.generate(api.load(root)).artifacts["bindings.json"]
    manifest: dict[str, Any] = json.loads(text)
    schema = json.loads(MANIFEST_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(manifest)
    return manifest


def test_every_page_in_the_manifest_is_on_the_site(
    project: pathlib.Path,
) -> None:
    """What links to a table or a column lands on it."""
    change(
        project, "varda.yaml", SITE_LINE, "site: https://data.example.org/a\n"
    )
    manifest = published(project)
    assert manifest["source"]["site"] == "https://data.example.org/a/"
    pages = site.build(api.load(project))
    for table in manifest["tables"]:
        assert table["page"] in pages, table["name"]
        for column in table["columns"]:
            if column["role"] == "surrogate_key":
                assert "page" not in column, column["name"]
                continue
            page, _, place = column["page"].partition("#")
            assert page == table["page"]
            assert f' id="{place}"' in pages[page], column["name"]


def test_the_manifest_is_beside_the_site_wherever_else_it_goes(
    project: pathlib.Path,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A vocabulary reads it there, also when `output:` moves it.

    The workflow that publishes the site writes it with `generate --out`,
    which a move takes away from there. Without a move it does that still.
    """
    plain = tmp_path / "plain"
    assert cli.main(["site", str(project), "--out", str(plain)]) == 0
    assert not (plain / "bindings.json").exists()
    with (project / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write("\noutput:\n  bindings: made/meaning.json\n")
    out = tmp_path / "www"
    capsys.readouterr()
    assert cli.main(["site", str(project), "--out", str(out)]) == 0
    assert "made/meaning.json" in capsys.readouterr().out
    more = ["--only", "bindings", "--out", str(out)]
    assert cli.main(["generate", str(project), *more]) == 0
    moved = (project / "made/meaning.json").read_text(encoding="utf-8")
    assert (out / "bindings.json").read_text(encoding="utf-8") == moved


def test_without_a_site_the_manifest_has_no_pages(
    project: pathlib.Path,
) -> None:
    change(project, "varda.yaml", SITE_LINE, "")
    manifest = published(project)
    assert "site" not in manifest["source"]
    assert "page" not in json.dumps(manifest["tables"])


def test_the_license_and_the_sources_are_given(
    project: pathlib.Path,
) -> None:
    """At the foot of every page, and in the manifest: as links, as text.

    The license of the vocabulary's texts comes with its digest.
    """
    said_of = """
license: {title: CC BY 4.0, url: "https://example.org/by"}
sources:
  - {title: Ports <all>, url: "https://example.org/ports?a=1&b=2"}
  - title: Our own desk
"""
    with (project / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write(said_of)
    digest = next((project / "meaning").glob("*.json"))
    raw = json.loads(digest.read_text(encoding="utf-8"))
    raw["ontology"]["license"] = {"title": "CC0"}
    digest.write_text(json.dumps(raw), encoding="utf-8")
    foot = (
        '<br>License: <a href="https://example.org/by" rel="license">'
        'CC BY 4.0</a> · Data from <a href="https://example.org/ports?a=1'
        '&amp;b=2">Ports &lt;all&gt;</a>, Our own desk</span>'
    )
    built = site.build(api.load(project))
    pages = {k: v for k, v in built.items() if '<footer class="wrap' in v}
    assert len(pages) > 5
    for name, page in pages.items():
        assert foot in page, name
        assert "(CC0)<br>" in page, name
    source = published(project)["source"]
    assert source["license"] == {
        "title": "CC BY 4.0",
        "url": "https://example.org/by",
    }
    assert source["sources"][1] == {"title": "Our own desk"}


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        ("license: CC-BY-4.0", "license: write a title and a url, as in"),
        ("license: {url: 'https://e.org/'}", "license: write a title and"),
        ("license: {title: X, url: e.org}", "write the whole address"),
        ("sources: Ports", "sources: write a list here"),
        ("sources: [Ports]", "write a title and a url"),
        ("sources: [{title: X, link: Y}]", "write a title and a url"),
    ],
)
def test_a_license_that_is_none_is_said(
    project: pathlib.Path, setting: str, message: str
) -> None:
    """And the project is read all the same."""
    with (project / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write(f"\n{setting}\n")
    assert any(message in x for x in said(project)), said(project)
    found = api.load(project).project
    assert found is not None
    assert not any(x.url for x in found.sources)
    assert found.license is None or not found.license.url


def test_the_manifest_calls_a_table_what_people_call_it() -> None:
    """With a title it has none of, the name of its model in words."""
    titles = {t["name"]: t["title"] for t in published(LOGISTICS)["tables"]}
    assert titles["mart.fct_shipment"] == "Shipment"
    assert titles["mart.dim_storage_location"] == "Storage location"
    assert titles["mart.dim_sku"] == "SKU"


def test_the_manifest_says_who_answers_for_a_table(
    project: pathlib.Path,
) -> None:
    """From the field the project keeps its owners in."""

    def owners() -> dict[str, str | None]:
        return {t["name"]: t.get("owner") for t in published(project)["tables"]}

    # Said by its folder, and by nobody but the project's own field.
    assert owners()["mart.fct_shipment"] == "Transport"
    settings = project / "varda.yaml"
    before = settings.read_text(encoding="utf-8")

    def named(field: str) -> None:
        settings.write_text(
            before.replace(
                "generators:\n",
                f"generators:\n  bindings: {{owner: {field}}}\n",
            ),
            encoding="utf-8",
        )

    named("ownership.steward")
    assert owners()["mart.fct_shipment"] == "transport-data@acme.example"
    named("ownership.boss")
    with pytest.raises(
        api.GeneratorFailedError, match=r"no table has a field ownership\.boss"
    ):
        owners()


def test_an_owner_on_github_has_its_mark(project: pathlib.Path) -> None:
    """Several stand after one another, as on the table's page."""
    own = project / "fields/ownership.yaml"
    own.write_text(
        "title: Ownership\ntable:\n"
        "  owner: {title: Owner, type: github, many: true}\n"
        "  steward: {title: Steward}\n",
        encoding="utf-8",
    )
    for path in (project / "tables").rglob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        path.write_text(
            re.sub(r"owner: [^,}]+", "owner: [mona, acme/data]", text),
            encoding="utf-8",
        )
    made = api.generate(api.load(project), force=True).artifacts
    tables = json.loads(made["bindings.json"])["tables"]
    assert {t["owner"] for t in tables} == {"@mona, @acme/data"}


def test_a_field_file_is_an_extension() -> None:
    model = api.load(LOGISTICS)
    table = model.table("Shipment")
    assert table is not None
    assert table.annotations["ownership:owner"] == "Transport"
    assert "ownership:owner" in model.vocabulary.declared("table")
    # And reaches the generators that never heard of table files.
    docs = api.generate(model).artifacts["docs/model.md"]
    assert "Transport" in docs


def test_a_default_holds_until_a_table_says_otherwise() -> None:
    model = api.load(LOGISTICS)
    refreshed = {
        t.name: t.annotations["source:refreshed"] for t in model.tables
    }
    assert refreshed["Carrier"] == "daily"
    assert refreshed["Shipment"] == "hourly"


def test_values_are_read_as_they_are_written() -> None:
    """No Norway problem, no lost zeros, and dates that stay text."""
    text = "a: NO\nb: 007\nc: 2026-03-31\nd: yes\ne: true\nf: 1.50\ng: 12"
    data = files.parse(pathlib.Path("x.yaml"), text).data
    assert data == {
        "a": "NO",
        "b": "007",
        "c": "2026-03-31",
        "d": "yes",
        "e": True,
        "f": 1.5,
        "g": 12,
    }


# ---------------------------------------------------------------------------
# Mistakes
# ---------------------------------------------------------------------------

SHIPMENT = "tables/transport/shipment.yaml"
CARRIER = "tables/transport/carrier.yaml"
TRANSPORT = "tables/transport/_folder.yaml"
PARTY = "tables/shared/party.yaml"
WAREHOUSING = "tables/warehousing/_folder.yaml"


@pytest.mark.parametrize(
    ("file", "old", "new", "expected"),
    [
        (
            SHIPMENT,
            "grain:",
            "grian:",
            (
                f"P001 {SHIPMENT}:4 grian: there is no field grian on a table; "
                "did you mean grain?"
            ),
        ),
        (
            PARTY,
            "steward:",
            "stewart:",
            (
                f"P001 {PARTY}:7 ownership.stewart: there is no field stewart "
                "in Ownership; did you mean steward?"
            ),
        ),
        (
            PARTY,
            "owner: Customer care",
            "owner: Custommer care",
            (
                f"P001 {PARTY}:7 ownership.owner: Custommer care is not a "
                "choice here; did you mean Customer care?"
            ),
        ),
        (
            PARTY,
            "owner: Customer care, ",
            "",
            (
                f"P001 {PARTY}:7 ownership: ownership, owner is missing: The "
                "team that answers questions about this table."
            ),
        ),
        (
            # What five tables get from it is wrong once, and here.
            TRANSPORT,
            "owner: Transport",
            "owner: Transprot",
            (
                f"P001 {TRANSPORT}:6 defaults.ownership.owner: Transprot is "
                "not a choice here; did you mean Transport?"
            ),
        ),
        (
            WAREHOUSING,
            "examples: required",
            "examples: always",
            (
                f"P001 {WAREHOUSING}:8 requirements.fact.examples: always is "
                "not a level; use required, recommended or optional"
            ),
        ),
        (
            "varda.yaml",
            "  measures: {unit: required,",
            "  dimensions: {to: optional}\n  measures: {unit: required,",
            (
                "P001 varda.yaml:28 requirements.dimensions.to: to is always "
                "required: varda cannot build the table without it"
            ),
        ),
        (
            # The words of the first version of this format.
            SHIPMENT,
            "fact_type: transaction",
            "kind: transaction",
            (
                f"P001 {SHIPMENT}:3 kind: there is no field kind on a table; "
                "it is fact_type now"
            ),
        ),
        (
            SHIPMENT,
            "to: Carrier,",
            "to: Carier,",
            (
                f"P001 {SHIPMENT}:13 carrier.to: there is no dimension Carier; "
                "did you mean Carrier?"
            ),
        ),
        (
            SHIPMENT,
            "means: acmeo:Shipment",
            "means: acmeo:Shipmnt",
            (
                f"V901 {SHIPMENT}:6 means: acmeo:Shipmnt is not in the "
                'vocabulary (acme); did you mean "Shipment" (acmeo:Shipment)?'
            ),
        ),
        (
            SHIPMENT,
            "  shipped_date: {",
            "\tshipped_date: {",
            (
                f"P001 {SHIPMENT}:10: this is not readable: use spaces to "
                "indent, not tabs"
            ),
        ),
        (
            SHIPMENT,
            "description: A shipment",
            "description: Note: a shipment",
            (
                f"P001 {SHIPMENT}:2: this is not readable: there is a colon "
                "inside a text; put the text in quotes"
            ),
        ),
        (
            CARRIER,
            "{type: name,",
            "{type: name, description: One, two and three,",
            (
                f"P001 {CARRIER}:13 carrier_name: inside {{ }} a comma ends a "
                'text, and "two and three" was left over; put the whole text '
                "in quotes"
            ),
        ),
        (
            SHIPMENT,
            "fact_type: transaction",
            "fact_type: transaction\nscd_type: 0",
            (
                f"P001 {SHIPMENT}:4 scd_type: scd_type is for a dimension, not "
                "a fact"
            ),
        ),
        (
            SHIPMENT,
            "type: weight",
            "type: wieght",
            (
                f"P001 {SHIPMENT}:37 total_gross_weight_kg.type: wieght is not "
                "a type; did you mean weight?"
            ),
        ),
        (
            SHIPMENT,
            "means: acmeo:Shipment\n",
            "means: acmeo:Shipment\nmeans: acmeo:Party\n",
            (
                f"P001 {SHIPMENT}:7 means: means is written twice; only one of "
                "them would count"
            ),
        ),
        (
            "varda.yaml",
            "vocabulary:",
            "vocabluary:",
            (
                "P001 varda.yaml:36 vocabluary: there is no setting "
                "vocabluary; did you mean vocabulary?"
            ),
        ),
        (
            "varda.yaml",
            "site: https://",
            "site: ",
            (
                "P001 varda.yaml:5 site: write the whole address of the site, "
                "as in https://data.example.org/"
            ),
        ),
    ],
)
def test_a_mistake_is_said_once_with_its_line(
    project: pathlib.Path, file: str, old: str, new: str, expected: str
) -> None:
    change(project, file, old, new)
    assert said(project) == [f"error {expected}"]


def test_a_bridge_that_needs_another_column_is_told_the_way_out(
    tmp_path: pathlib.Path,
) -> None:
    """Neither message sends the reader to the other one.

    A bridge has no degenerate dimensions, and no attribute can be in a
    grain, so each message has to name the kind of table that can hold it.
    """
    (tmp_path / "tables").mkdir()
    for name, text in {
        "varda.yaml": "name: rail\n",
        "tables/station.yaml": (
            "dimension: Station\nscd_type: 1\nnatural_key: station_code\n"
            "attributes: {station_code: text(8)}\n"
        ),
        "tables/affected.yaml": (
            "bridge: Affected\n"
            "grain: one row per station per disruption\n"
            "grain_columns: [disruption, station]\n"
            "dimensions: {station: Station}\n"
            "attributes: {disruption: integer}\n"
        ),
    }.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert [m for m in said(tmp_path) if "V204" in m] == [
        (
            "error V204 tables/affected.yaml:5 disruption.grain_columns: a "
            "bridge's grain is the dimensions it links; make this a fact if "
            "another column tells its rows apart"
        )
    ]
    change(
        tmp_path,
        "tables/affected.yaml",
        "attributes:",
        "degenerate_dimensions:",
    )
    assert any(
        "is for a fact, not a bridge; use attributes, or make this a fact if "
        "it tells the rows apart" in m
        for m in said(tmp_path)
    )


def test_example_rows_are_checked_against_the_grain(
    project: pathlib.Path,
) -> None:
    change(project, SHIPMENT, "S-26-000418", "S-26-000417")
    (found,) = said(project)
    assert found.startswith(f"warning P101 {SHIPMENT}:52 examples.1")
    assert "what else tells them apart?" in found


TRACKED = """alternate_keys:
  by_carrier:
    columns: [carrier, tracking_number]
    description: A carrier uses a number once.
"""


def test_a_fact_can_have_a_second_key(project: pathlib.Path) -> None:
    """The source numbers its rows, and something else tells them apart too.

    It names dimensions as the grain does, and is a constraint, a check and a
    line on the page. A key of measures, one that has all of the grain, and
    one of nothing each get a message of their own.
    """
    change(project, SHIPMENT, "dimensions:\n", TRACKED + "dimensions:\n")
    assert not said(project)
    model = api.load(project)
    fact = model.table("Shipment")
    assert fact is not None
    [key] = fact.unique_keys
    assert [c.name for c in key.columns] == ["carrier_key", "tracking_number"]
    options = dataclasses.replace(
        model.registry.options, constraints="enforced"
    )
    made = api.generate(model, options).artifacts
    pair = '("carrier_key", "tracking_number")'
    assert f"UNIQUE {pair}" in made["sql/mart.sql"]
    asserted = dataclasses.replace(options, constraints="asserted")
    checks = api.generate(model, asserted).artifacts["sql/assertions.sql"]
    assert f"fct_shipment: UNIQUE {pair}" in checks
    page = site.build(model)["tables/shipment.html"]
    assert "<dt>Also unique</dt><dd>Carrier, Tracking number<" in page
    reference = next(t for r, t in made.items() if r.endswith("model.md"))
    assert (
        "**Also unique on:** `carrier_key`, `tracking_number` — A carrier"
        in reference
    )

    named = "columns: [carrier, tracking_number]"
    for columns, wrong in {
        "[carrier, unit_count]": "unit_count is not a dimension or "
        "degenerate dimension of this table",
        "[shipment_number, carrier]": "holds every column of the grain",
        "[]": "list the columns that tell the rows apart",
    }.items():
        change(project, SHIPMENT, named, f"columns: {columns}")
        assert any(wrong in line for line in said(project)), columns
        named = f"columns: {columns}"


def test_example_rows_are_checked_against_every_key(
    project: pathlib.Path,
) -> None:
    """Of a fact, and of a dimension that several sources identify."""
    change(project, SHIPMENT, "dimensions:\n", TRACKED + "dimensions:\n")
    doc = files.read(project / SHIPMENT).data
    one, two, *_ = [
        {k: r.get(k) for k in ("carrier", "tracking_number")}
        for r in doc["examples"]
    ]
    assert not said(project)
    text = (project / SHIPMENT).read_text(encoding="utf-8")
    for key in one:
        text = text.replace(f"{key}: {two[key]}", f"{key}: {one[key]}")
    (project / SHIPMENT).write_text(text, encoding="utf-8")
    (found,) = said(project)
    assert "the same carrier and tracking_number, which is the alternate" in (
        found
    )


def test_a_new_name_reaches_the_keys_of_a_fact(project: pathlib.Path) -> None:
    """A dimension's role, and a column, in the key as in the grain."""
    change(project, SHIPMENT, "dimensions:\n", TRACKED + "dimensions:\n")
    rename_column(project, (SHIPMENT, "dimensions", "carrier"), "haulier")
    text = (project / SHIPMENT).read_text(encoding="utf-8")
    assert "columns: [haulier, tracking_number]" in text
    assert not said(project)


def test_what_a_number_determines_follows_a_new_name(
    project: pathlib.Path,
) -> None:
    unit = "tables/transport/shipment_unit.yaml"
    old = "    description: The shipment this unit travels in.\n"
    new = f"{old}    determines: [shipping_unit_type]\n"
    change(project, unit, old, new)
    assert not said(project)
    rename_column(project, (unit, "dimensions", "shipping_unit_type"), "kind")
    text = (project / unit).read_text(encoding="utf-8")
    assert "determines: [kind]" in text
    assert not said(project)


def test_what_a_number_determines_is_kept_from_linkml(
    tmp_path: pathlib.Path,
) -> None:
    schema = yaml.safe_load(
        (LINKML / "retail.yaml").read_text(encoding="utf-8")
    )
    slots = schema["classes"]["FctSale"]["attributes"]
    slots["order_number"]["annotations"]["varda:determines"] = [
        "date_key",
        "order_line",
    ]
    slots["order_line"] = {
        "range": "integer",
        "description": "The line.",
        "annotations": {"varda:role": "DEGENERATE_DIMENSION"},
    }
    model = tmp_path / "retail.yaml"
    model.write_text(yaml.safe_dump(schema), encoding="utf-8")
    out = tmp_path / "mart"
    assert cli.main(["convert", str(model), "--out", str(out)]) == 0
    sale = files.read(out / "tables" / "sale.yaml").data
    found = sale["degenerate_dimensions"]["order_number"]["determines"]
    assert found == ["date", "order_line"]


def test_a_second_key_of_a_linkml_fact_is_kept(tmp_path: pathlib.Path) -> None:
    """It was left behind, as only a dimension could have one."""
    schema = (LINKML / "retail.yaml").read_text(encoding="utf-8")
    assert "  FctSale:\n" in schema
    schema = schema.replace(
        "  FctSale:\n",
        "  FctSale:\n    unique_keys:\n      by_line:\n"
        "        unique_key_slots: [order_number, date_key]\n",
    )
    model = tmp_path / "retail.yaml"
    model.write_text(schema, encoding="utf-8")
    out = tmp_path / "mart"
    assert cli.main(["convert", str(model), "--out", str(out)]) == 0
    sale = (out / "tables" / "sale.yaml").read_text(encoding="utf-8")
    assert "by_line: [order_number, date]" in sale


def test_an_example_value_has_to_fit(project: pathlib.Path) -> None:
    change(project, CARRIER, "scac: ACMR", "scac: ACMRX")
    (found,) = said(project)
    assert "ACMRX is longer than 4 characters" in found


def test_every_finding_has_a_place(project: pathlib.Path) -> None:
    for old, new in (
        ("additivity: additive", "additivity: maybe"),
        ("grain_columns:", "grain_colums:"),
    ):
        change(project, SHIPMENT, old, new)
    for issue in api.check(api.load(project)).issues:
        assert isinstance(issue.subject, Place)
        assert (project / issue.subject.file).is_file()


# ---------------------------------------------------------------------------
# Folders, and what has to be filled in
# ---------------------------------------------------------------------------


def policy(root: pathlib.Path, said: dict[str, object]) -> None:
    """Replace what the project asks for."""
    path = root / "varda.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(merge.replace(text, "requirements", said), encoding="utf-8")


def test_a_table_gets_what_its_folder_says() -> None:
    """The nearest wins: the table, its folder, then the project."""
    model = api.load(LOGISTICS)
    said = {t.name: t.annotations for t in model.tables}
    assert said["Carrier"]["ownership:owner"] == "Transport"
    assert said["Sku"]["source:system"] == "WMS"
    assert said["Party"]["ownership:owner"] == "Customer care"
    assert said["Carrier"]["source:refreshed"] == "daily"
    assert said["Shipment"]["source:refreshed"] == "hourly"


def test_a_folder_in_a_folder_adds_to_it(project: pathlib.Path) -> None:
    inner = project / "tables" / "transport" / "units"
    inner.mkdir()
    (inner / "_folder.yaml").write_text(
        "defaults:\n  ownership: {owner: Warehousing}\n", encoding="utf-8"
    )
    name = "shipment_unit.yaml"
    (project / "tables" / "transport" / name).rename(inner / name)
    table = api.load(project).table("ShipmentUnit")
    assert table is not None
    assert table.annotations["ownership:owner"] == "Warehousing"
    assert table.annotations["source:system"] == "TMS"
    assert not said(project)


def test_moving_a_table_changes_nothing_else(project: pathlib.Path) -> None:
    """Folders are for people: no name in the database depends on one."""
    before = api.generate(api.load(project)).artifacts
    for path in sorted((project / "tables").rglob("*.yaml")):
        if path.name != "_folder.yaml":
            path.rename(project / "tables" / path.name)
    policy(project, {})
    after = api.generate(api.load(project)).artifacts
    assert before["sql/mart.sql"] == after["sql/mart.sql"]


def test_one_name_in_two_folders_is_a_mistake(project: pathlib.Path) -> None:
    shutil.copy(project / CARRIER, project / "tables" / "shared")
    assert any("Carrier" in f and "P001" in f for f in said(project))


def test_the_top_folder_is_the_project_itself(project: pathlib.Path) -> None:
    (project / "tables" / "_folder.yaml").write_text(
        "title: All\n", encoding="utf-8"
    )
    (found,) = said(project)
    assert "varda.yaml" in found


@pytest.mark.parametrize(
    ("level", "expected"),
    [("required", "error P001"), ("recommended", "warning P002")],
)
def test_a_project_decides_what_is_asked_for(
    project: pathlib.Path, level: str, expected: str
) -> None:
    policy(project, {"dimension": {"also_called": level}})
    found = said(project)
    assert found
    assert all(f.startswith(expected) for f in found)
    assert all("also_called is missing" in f for f in found)
    assert any("tables/shared/date.yaml" in f for f in found)
    # A dimension is asked for it, and a fact is not.
    assert not any("inventory_snapshot" in f for f in found)


def test_a_folder_can_ask_for_more_or_less(project: pathlib.Path) -> None:
    policy(project, {"table": {"also_called": "required"}})
    everywhere = said(project)
    with (project / TRANSPORT).open("a", encoding="utf-8") as file:
        file.write(
            "requirements:\n"
            "  table: {also_called: optional}\n"
            "  measures: {title: recommended}\n"
        )
    found = said(project)
    assert any("tables/transport/" in f for f in everywhere)
    inside = [f for f in found if "tables/transport/" in f]
    assert inside
    assert all("title is missing" in f for f in inside)
    assert not any("title is missing" in f for f in found if f not in inside)
    assert any("also_called is missing" in f for f in found)


@pytest.mark.parametrize(
    "name",
    [
        "description",
        "fact_type",
        "scd_type",
        "grain",
        "grain_columns",
        "additivity",
    ],
)
def test_what_is_optional_may_be_left_out(
    project: pathlib.Path, name: str
) -> None:
    """Every generator works with a table that does not say it."""
    part = "measures" if name == "additivity" else "table"
    policy(project, {part: {name: "optional"}})
    for path in (project / "tables").rglob("*.yaml"):
        data = files.read(path).data
        data.pop(name, None)
        for measure in data.get("measures", {}).values():
            if name == "additivity":
                for key in (name, "not_additive_over", "aggregate"):
                    measure.pop(key, None)
        path.write_text(files.write(data), encoding="utf-8")
    model = api.load(project)
    assert not said(project)
    assert api.generate(model).artifacts
    assert site.build(model)


def test_replacing_a_section_keeps_the_comments() -> None:
    text = (LOGISTICS / "varda.yaml").read_text(encoding="utf-8")
    new = merge.replace(text, "requirements", {"table": {"means": "optional"}})
    lines = [x for x in text.splitlines() if x.startswith("#")]
    assert lines == [x for x in new.splitlines() if x.startswith("#")]
    data = files.parse(pathlib.Path("varda.yaml"), new).data
    assert data["requirements"] == {"table": {"means": "optional"}}
    gone = merge.replace(text, "requirements", {})
    data = files.parse(pathlib.Path("varda.yaml"), gone).data
    assert "requirements" not in data
    assert "vocabulary" in data


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def table_files() -> list[str]:
    return [
        p.relative_to(LOGISTICS).as_posix()
        for folder in ("tables", "codes")
        for p in sorted((LOGISTICS / folder).rglob("*.yaml"))
    ]


@pytest.mark.parametrize("file", table_files())
def test_opening_and_saving_changes_nothing(file: str) -> None:
    """A file through the form comes back byte for byte."""
    text = (LOGISTICS / file).read_text(encoding="utf-8")
    given = editor.Editor(LOGISTICS).table(file)
    through = json.loads(json.dumps(given["data"]))
    found = editor.Editor(LOGISTICS).preview(file, through, file)
    assert found["text"] == text
    # The same goes for one that is written from nothing.
    found = editor.Editor(LOGISTICS).preview(file, through)
    assert found["text"] == text


@pytest.mark.parametrize(
    "value",
    [
        "NO",
        "a: b",
        "007",
        "- x",
        "#1",
        "it's",
        'say "hi"',
        "yes",
        "1e3",
        "é, è",
        "{a}",
        "x" * 200,
        "word " * 40,
        "2026-03-31",
        "null",
    ],
)
def test_what_is_written_reads_back(value: str) -> None:
    data = {"fact": "A", "description": value, "means": {"wanted": value}}
    text = files.write(data)
    # `write` compares by its own reader; this asks another one, which may
    # only differ where a text looks like a date to it.
    other = yaml.safe_load(text)["description"]
    assert " ".join(str(other).split()) == " ".join(value.split())


# ---------------------------------------------------------------------------
# The schema, the site and the commands
# ---------------------------------------------------------------------------


def test_the_schema_accepts_the_example() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    project = load(LOGISTICS)
    built = schema.build(project)
    settings = files.read(LOGISTICS / "varda.yaml")
    for part, docs in (
        ("table", project.tables),
        ("codes", project.codes),
        ("folder", project.described),
        ("project", {"varda.yaml": settings}),
    ):
        check = jsonschema.Draft7Validator(built[part])
        for doc in docs.values():
            assert not list(check.iter_errors(doc.data)), doc.path
    # And every setting there is, whether the example has it or not.
    assert set(built["project"]["properties"]) >= set(reader.PROJECT_KEYS)
    owner = built["table"]["properties"]["ownership"]["properties"]["owner"]
    assert "Transport" in [c["const"] for c in owner["anyOf"]]


class _Links(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self.ids: set[str] = set()

    def handle_starttag(
        self,
        tag: str,  # noqa: ARG002 — the parser gives it
        attrs: list[tuple[str, str | None]],
    ) -> None:
        for name, value in attrs:
            if name in {"href", "src"} and value:
                self.links.append(value)
            elif name == "id" and value:
                self.ids.add(value)


def test_every_link_in_the_site_leads_somewhere() -> None:
    pages = site.build(api.load(LOGISTICS))
    read = {}
    for rel, text in pages.items():
        if rel.endswith(".html"):
            read[rel] = _Links()
            read[rel].feed(text)
    for rel, found in read.items():
        for link in found.links:
            if "://" in link or link.startswith("mailto:"):
                continue
            path, _, anchor = link.partition("#")
            here = pathlib.PurePosixPath(rel).parent
            to = rel
            if path:
                parts: list[str] = []
                for part in (here / path).parts:
                    if part == "..":
                        parts.pop()
                    else:
                        parts.append(part)
                to = "/".join(parts)
            assert to in pages, f"{rel} links to {link}"
            if anchor and to in read:
                assert anchor in read[to].ids, f"{rel} links to {link}"


def test_a_join_is_explained_in_the_words_of_the_vocabulary(
    project: pathlib.Path,
) -> None:
    """How many each side has, from the digest; nothing when it can't say."""
    said = "Many-to-one: exactly one Shipper per Shipment; any number of"
    page = site.build(api.load(project))["tables/shipment.html"]
    assert page.count(said) == 1
    row = page.partition('id="shipper_key"')[2].partition("</tr>")[0]
    assert said in row
    # A date is no relationship, and a measure is about one without being it.
    for other in ("shipped_date_key", "unit_count"):
        row = page.partition(f'id="{other}"')[2].partition("</tr>")[0]
        assert "to-one" not in row.partition("</li>")[0], other
    path = project / "meaning" / "acme.digest.json"
    digest = json.loads(path.read_text(encoding="utf-8"))
    for entity in digest["entities"]:
        if entity["iri"].endswith("hasShipper"):
            entity["relationship"]["text"] = "one <b>Shipper</b>"
        else:
            entity.pop("relationship", None)  # as before termloom 0.14
    path.write_text(json.dumps(digest), encoding="utf-8")
    page = site.build(api.load(project))["tables/shipment.html"]
    assert "Many-to-one: one &lt;b&gt;Shipper&lt;/b&gt;." in page
    assert page.count("-to-") == 1


def found_in(pages: dict[str, str]) -> list[dict[str, str]]:
    """Read the search of a site."""
    text = pages["assets/search.js"].removeprefix("window.VARDA_SEARCH = ")
    out: list[dict[str, str]] = json.loads(text.rstrip().removesuffix(";"))
    return out


def test_the_search_finds_a_term_and_the_table_that_holds_it(
    project: pathlib.Path,
) -> None:
    """By any name either has, also one the table's own file doesn't give."""
    change(project, "tables/transport/shipment.yaml", "[consignment]", "[]")
    pages = site.build(api.load(project))
    found = [e for e in found_in(pages) if "consignment" in e["a"]]
    shown = [(e["n"], e["k"], e["u"]) for e in found if "c" not in e]
    at = "https://mluttikh.github.io/acme-logistics-demo/"
    assert shown == [
        ("Shipment", "Fact", "tables/shipment.html"),
        ("Shipment", "Term", f"{at}c/shipment.html"),
    ]
    # Every term a page links to has an entry, for its card.
    cards = {e["u"] for e in found_in(pages)}
    for rel, text in pages.items():
        for link in re.findall(r'class="term" href="([^"]+)"', text):
            assert link in cards, f"{rel} links to {link}"
    # Only the terms the model uses: the vocabulary has its own search.
    assert f"{at}c/lead-time.html" not in cards
    assert all(e["u"].startswith((at, "tables/", "codes/")) for e in found)


def test_a_term_no_longer_in_use_says_so_beside_the_column(
    project: pathlib.Path,
) -> None:
    path = project / "meaning" / "acme.digest.json"
    digest = json.loads(path.read_text(encoding="utf-8"))
    for entity in digest["entities"]:
        if entity["iri"].endswith("trackingNumber"):
            entity["status"] = "deprecated"
            entity["replacedBy"] = [
                e["iri"]
                for e in digest["entities"]
                if e["iri"].endswith("grossWeight")
            ]
    path.write_text(json.dumps(digest), encoding="utf-8")
    pages = site.build(api.load(project))
    row = pages["tables/shipment.html"].partition('id="tracking_number"')[2]
    row = row.split("</tr>")[0]
    assert '<span class="badge s-deprecated"><svg class="icon"' in row
    assert "Deprecated</span>" in row
    [term] = [e for e in found_in(pages) if e["n"] == "tracking number"]
    assert (term["s"], term["r"]) == ("deprecated", "gross weight")
    assert term["w"] == "Shipping"


def test_without_a_vocabulary_the_search_has_no_terms(
    tmp_path: pathlib.Path,
) -> None:
    (tmp_path / "varda.yaml").write_text("name: plain\n", encoding="utf-8")
    pages = site.build(api.load(tmp_path))
    assert found_in(pages) == []


def test_the_manifest_can_be_read_as_rdf(project: pathlib.Path) -> None:
    """With the context termloom publishes, each meaning is a statement."""
    rdflib = pytest.importorskip("rdflib")
    manifest = published(project)
    name = manifest["@context"].rsplit("/", 1)[-1]
    fixture = pathlib.Path(__file__).parent / "fixtures" / name
    context = json.loads(fixture.read_text(encoding="utf-8"))
    manifest["@context"] = context["@context"]
    graph = rdflib.Graph()
    graph.parse(data=json.dumps(manifest), format="json-ld")
    rows = graph.query(
        """
        PREFIX csvw: <http://www.w3.org/ns/csvw#>
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rr: <http://www.w3.org/ns/r2rml#>
        SELECT ?table ?column ?means WHERE {
          ?t rr:tableName ?table ; csvw:column/rdf:rest*/rdf:first ?c .
          ?c csvw:name ?column ; rr:predicate ?means .
        }"""
    )
    assert {tuple(map(str, row)) for row in rows} == {
        (table["name"], column["name"], column["is"])
        for table in manifest["tables"]
        for column in table["columns"]
        if "is" in column
    }
    sdo = rdflib.Namespace("https://schema.org/")
    units = {
        (str(graph.value(column, sdo.unitText)), str(code), str(code.datatype))
        for column, code in graph.subject_objects(sdo.unitCode)
    }
    ucum = "http://qudt.org/schema/qudt/UCUMcs"
    assert ("kg", "kg", ucum) in units
    assert ("pieces", "{each}", ucum) in units
    skos = rdflib.Namespace("http://www.w3.org/2004/02/skos/core#")
    codes = {
        (str(graph.value(code, skos.notation)), str(term))
        for code, term in graph.subject_objects(skos.exactMatch)
    }
    assert codes == {
        (code["code"], code["means"])
        for codes in manifest["code_lists"]
        for code in codes["codes"]
        if "means" in code
    }


def test_the_site_shows_what_an_extension_adds(project: pathlib.Path) -> None:
    pages = site.build(api.load(project))
    page = pages["tables/shipment.html"]
    assert "transport-data@acme.example" in page
    assert "Shipment" in pages["fields/ownership-owner.html"]
    assert "The country a party is established in" in pages["vocabulary.html"]


def test_the_site_follows_the_folders(project: pathlib.Path) -> None:
    pages = site.build(api.load(project))
    folder = pages["folders/transport.html"]
    assert "../tables/shipment.html" in folder
    assert "Transport management system" in folder
    assert "tables/sku.html" not in folder.split("<main", 1)[1]
    assert "../folders/transport.html" in pages["tables/shipment.html"]
    # Without folders the site is by kind of table, as it is for LinkML.
    for path in sorted((project / "tables").rglob("*.yaml")):
        if path.name == "_folder.yaml":
            path.unlink()
        else:
            path.rename(project / "tables" / path.name)
    pages = site.build(api.load(project))
    assert not any(rel.startswith("folders/") for rel in pages)
    assert "<h2>Dimensions</h2>" in pages["index.html"]


def test_the_site_shows_text_as_text(project: pathlib.Path) -> None:
    change(project, CARRIER, "Rhine Road Freight", "<script>x</script>")
    change(project, CARRIER, "A transport company", "<b>A</b> company")
    pages = site.build(api.load(project))
    for text in pages.values():
        assert "<script>x" not in text
        assert "<b>A</b>" not in text or text.startswith(("{", "window."))


def test_the_commands(
    tmp_path: pathlib.Path,
    project: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "mart"
    model = str(LINKML / "retail.yaml")
    assert cli.main(["convert", model, "--out", str(out)]) == 0
    assert cli.main(["check", str(out), "--strict"]) == 0
    assert cli.main(["convert", model, "--out", str(out)]) == cli.EXIT_USAGE
    assert cli.main(["site", str(project), "--out", str(tmp_path / "s")]) == 0
    assert (tmp_path / "s" / "index.html").is_file()
    built = str(tmp_path / "out")
    assert cli.main(["generate", str(project), "--out", built]) == 0
    assert cli.main(["verify", str(project), "--out", built]) == 0
    assert cli.main(["site", str(tmp_path)]) == cli.EXIT_USAGE
    assert "is not a project" in capsys.readouterr().err


def test_schema_leaves_an_editors_settings_alone(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = project / ".vscode" / "settings.json"
    settings.parent.mkdir()
    settings.write_text('{"editor.fontSize": 15}', encoding="utf-8")
    assert cli.main(["schema", str(project)]) == 0
    assert settings.read_text(encoding="utf-8") == '{"editor.fontSize": 15}'
    assert "yaml.schemas" in capsys.readouterr().out
    assert (project / ".varda" / "table.schema.json").is_file()


# ---------------------------------------------------------------------------
# The editor
# ---------------------------------------------------------------------------


def test_a_new_table_starts_with_what_is_still_missing(
    project: pathlib.Path,
) -> None:
    given = {"fact": "Claim", "dimensions": [["party", {"to": "Party"}]]}
    found = editor.Editor(project).preview("tables/claim.yaml", given)
    missing = {".".join(f["path"]) for f in found["findings"] if f["missing"]}
    assert missing == {
        "description",
        "fact_type",
        "grain",
        "grain_columns",
        "means",
        "ownership.owner",
        "ownership.steward",
        "source.system",
    }
    assert "Claim" in found["html"]
    assert not (project / "tables" / "claim.yaml").exists()


def test_a_meaning_is_proposed(project: pathlib.Path) -> None:
    change(
        project,
        SHIPMENT,
        "carrier: {to: Carrier, means: acmeo:hasCarrier}",
        "carrier: Carrier",
    )
    edit = editor.Editor(project)
    given = edit.table(SHIPMENT)["data"]
    found = edit.preview(SHIPMENT, given)["suggestions"]
    assert found["dimensions.carrier.means"]["term"] == "acmeo:hasCarrier"


def test_saving_keeps_the_comment_a_file_opens_with(
    project: pathlib.Path,
) -> None:
    path = project / CARRIER
    text = path.read_text(encoding="utf-8")
    path.write_text(f"# Ask Transport first.\n{text}", encoding="utf-8")
    edit = editor.Editor(project)
    given = edit.table(CARRIER)
    given["data"]["description"] = "Somebody who moves shipments."
    edit.save(CARRIER, given["data"], given["hash"])
    after = path.read_text(encoding="utf-8")
    assert after.startswith("# Ask Transport first.\ndimension: Carrier\n")
    assert "Somebody who moves shipments." in after


COMMENTED = """\
# Ask Transport first.

fact: Parcel  # one box
grain_columns: [parcel_no]

# --- who ---

dimensions:
  # The one who pays.
  sender: {to: Party, means: acmeo:hasShipper}
  day: Date  # local time

  # --- where ---

  # Not the driver.
  carrier:
    to: Carrier  # as booked
    # Said by Transport.
    title: Haulier
degenerate_dimensions:
    parcel_no: code # on the label
    # Ends the list.
measures:
  weight:
    type: decimal(12,1)
    unit: kg
    additivity: additive
    # In a sentence.
    description: >-
      The weight
      of the box.
  # Still to do: volume.
examples:
  # A small one.
  - {parcel_no: A1, weight: 1}
  - {parcel_no: A2, weight: 2}  # heavier
# The end.
"""


def comments(text: str) -> list[str]:
    return [
        line[line.index("#") :] for line in text.splitlines() if "#" in line
    ]


def lines_changed(before: str, after: str) -> list[str]:
    found = difflib.ndiff(before.splitlines(), after.splitlines())
    return [line for line in found if line[0] in "+-"]


def test_a_change_leaves_every_other_line_alone() -> None:
    data = files.parse(pathlib.Path(), COMMENTED).data
    assert merge.update(COMMENTED, data) == COMMENTED
    data["dimensions"]["carrier"]["title"] = "Carrier"
    data["measures"]["weight"]["unit"] = "g"
    data["grain_columns"] = ["parcel_no", "day"]
    data["examples"][1] = {"parcel_no": "A2", "weight": 3}
    first = {"fact": "Parcel", "fact_type": "transaction"}
    data = {**first, **data}
    assert lines_changed(COMMENTED, merge.update(COMMENTED, data)) == [
        "+ fact_type: transaction",
        "- grain_columns: [parcel_no]",
        "+ grain_columns: [parcel_no, day]",
        "-     title: Haulier",
        "+     title: Carrier",
        "-     unit: kg",
        "+     unit: g",
        "-   - {parcel_no: A2, weight: 2}  # heavier",
        "+   - {parcel_no: A2, weight: 3}  # heavier",
    ]


def test_an_entry_takes_its_comments_along() -> None:
    """Up and down, and away; what is about others stays."""
    data = files.parse(pathlib.Path(), COMMENTED).data
    was = data["dimensions"]
    data["dimensions"] = {n: was[n] for n in ("carrier", "sender", "day")}
    new = merge.update(COMMENTED, data)
    assert sorted(comments(new)) == sorted(comments(COMMENTED))
    assert "  # Not the driver.\n  carrier:\n" in new
    assert "  # The one who pays.\n  sender:" in new
    del data["dimensions"]["carrier"]
    del data["examples"][0]
    gone = set(comments(COMMENTED)) - set(comments(merge.update(new, data)))
    assert gone == {
        "# Not the driver.",
        "# as booked",
        "# Said by Transport.",
        "# A small one.",
    }


def test_a_value_in_another_form_keeps_its_comments() -> None:
    data = files.parse(pathlib.Path(), COMMENTED).data
    data["dimensions"]["carrier"] = "Carrier"
    data["dimensions"]["day"] = {"to": "Date", "title": "Day"}
    data["degenerate_dimensions"]["parcel_no"] = {"type": "text(9)"}
    data["measures"]["weight"]["description"] = "Its weight."
    new = merge.update(COMMENTED, data)
    assert files.parse(pathlib.Path(), new).data == data
    assert sorted(comments(new)) == sorted(comments(COMMENTED))


@pytest.mark.parametrize("file", table_files())
def test_no_comment_is_lost_wherever_it_is(
    project: pathlib.Path, file: str
) -> None:
    """Above and beside each line, through any one change in the form."""
    path = project / file
    lines = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        pad = line[: len(line) - len(line.lstrip())]
        folded = line.endswith(">-") or ":" not in line
        lines += [f"{pad}# above {n}"] if ":" in line else []
        lines += [line if folded else f"{line}  # beside {n}"]
    text = "\n".join(lines) + "\n"
    path.write_text(text, encoding="utf-8")
    edit = editor.Editor(project)
    given = edit.table(file)
    data = given["data"]
    assert edit.preview(file, data, file)["text"] == text
    data["description"] = "Another one."
    for section in ("dimensions", "attributes", "measures", "values"):
        for _, details in data.get(section, []):
            details["title"] = "Another title"
    found = edit.preview(file, data, file)
    assert sorted(comments(found["text"])) == sorted(comments(text))
    edit.save(file, data, given["hash"])
    assert path.read_text(encoding="utf-8") == found["text"]


def test_saving_over_somebody_elses_change_is_refused(
    project: pathlib.Path,
) -> None:
    edit = editor.Editor(project)
    given = edit.table(CARRIER)
    change(project, CARRIER, "moves shipments", "carries goods")
    with pytest.raises(editor.StaleError, match="changed outside"):
        edit.save(CARRIER, given["data"], given["hash"])
    with pytest.raises(editor.EditError, match="already is a file"):
        edit.save(CARRIER, given["data"], None)
    assert "carries goods" in (project / CARRIER).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "file",
    [
        "../outside.yaml",
        "tables/../varda.yaml",
        "/etc/hosts",
        "varda.yaml",
        "tables/x.yaml/../../y.yaml",
        "tables/Å.yaml",
        "tables/_folder.yaml",
        "tables/transport/../../varda.yaml",
    ],
)
def test_the_editor_touches_table_files_only(
    project: pathlib.Path, file: str
) -> None:
    edit = editor.Editor(project)
    with pytest.raises(editor.EditError):
        edit.table(file)
    with pytest.raises(editor.EditError):
        edit.save(file, {"fact": "X"}, None)


def test_two_columns_of_one_name_are_not_saved(project: pathlib.Path) -> None:
    edit = editor.Editor(project)
    given = edit.table(CARRIER)
    given["data"]["attributes"].append(["scac", {"type": "date"}])
    found = edit.preview(CARRIER, given["data"])["findings"]
    assert any("used twice" in f["message"] for f in found)
    with pytest.raises(editor.EditError, match="used twice"):
        edit.save(CARRIER, given["data"], given["hash"])


def test_a_table_can_go_to_another_folder(project: pathlib.Path) -> None:
    edit = editor.Editor(project)
    given = edit.table(CARRIER)
    to = "tables/shared/carrier.yaml"
    found = edit.preview(to, given["data"])
    assert {".".join(f["path"]) for f in found["findings"]} == {
        "ownership.owner",
        "ownership.steward",
        "source.system",
    }
    text = (project / CARRIER).read_text(encoding="utf-8")
    with pytest.raises(editor.EditError, match="already is a file"):
        edit.save(PARTY, given["data"], given["hash"], CARRIER)
    with pytest.raises(editor.StaleError):
        edit.save(to, given["data"], "0", CARRIER)
    assert (project / CARRIER).read_text(encoding="utf-8") == text
    edit.save(to, given["data"], given["hash"], CARRIER)
    assert not (project / CARRIER).exists()
    assert (project / to).read_text(encoding="utf-8") == text


def test_the_policy_is_edited_with_its_effect(project: pathlib.Path) -> None:
    edit = editor.Editor(project)
    asked = edit.project()["asked"]
    wanted = {**asked["said"], "dimension": {"also_called": "required"}}
    found = edit.requirements(wanted)
    gaps = {g["title"]: g["required"] for g in found["gaps"]}
    assert gaps["Date"] == ["also_called"]
    assert "Shipment" not in gaps
    assert not said(project)  # nothing is written yet
    edit.save_requirements(wanted, asked["hash"])
    assert all("also_called is missing" in f for f in said(project))
    with pytest.raises(editor.StaleError):
        edit.save_requirements({}, asked["hash"])


# ---------------------------------------------------------------------------
# Drafts, another name, and taking away
# ---------------------------------------------------------------------------

UNFINISHED = "fact: Claim\ndraft: true\ndimensions:\n  party: Party\n"


def test_a_draft_holds_up_nothing(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """What is generated is what it would be without the draft."""
    before = api.generate(api.load(project)).artifacts
    path = project / "tables" / "claim.yaml"
    path.write_text(UNFINISHED, encoding="utf-8")
    model = api.load(project)
    assert api.generate(model, strict=True).artifacts == before
    issues = [i for i in api.check(model).issues if i.code == "P003"]
    assert {i.severity for i in issues} == {"info"}
    assert any("grain is missing" in i.message for i in issues)
    assert cli.main(["check", str(project), "--strict"]) == 0
    assert "(1 draft left out)" in capsys.readouterr().out
    # Without the word it is an unfinished table like any other.
    change(project, "tables/claim.yaml", "draft: true", "draft: false")
    assert any("grain is missing" in f for f in said(project))


def test_a_draft_is_on_the_site_and_says_so(project: pathlib.Path) -> None:
    path = project / "tables" / "claim.yaml"
    path.write_text(UNFINISHED, encoding="utf-8")
    pages = site.build(api.load(project))
    # Not to be confused with a term that is a draft in the vocabulary.
    mark = '<span class="badge wanted">Draft</span>'
    assert mark in pages["tables/claim.html"]
    assert mark not in pages["tables/shipment.html"]
    tables = json.loads(pages["model.json"])["tables"]
    assert [t["name"] for t in tables if t["draft"]] == ["Claim"]


def test_a_finished_table_cannot_use_a_draft(project: pathlib.Path) -> None:
    """Its foreign key would point at a table nobody makes."""
    change(project, CARRIER, "description:", "draft: true\ndescription:")
    (found,) = said(project)
    assert found.startswith(f"error P001 {SHIPMENT}:13 carrier.to: Carrier is")
    edit = editor.Editor(project)
    findings = edit.preview(CARRIER, edit.table(CARRIER)["data"])["findings"]
    assert [f["path"] for f in findings if f["severity"] == "error"] == [
        ["draft"]
    ]
    change(project, SHIPMENT, "description:", "draft: true\ndescription:")
    assert not said(project)


def test_a_table_can_use_a_draft_code_lists_name(
    project: pathlib.Path,
) -> None:
    """Tables and code lists are named apart, so one is not the other."""
    path = project / "tables" / "mode.yaml"
    path.write_text(
        "dimension: TransportModeCode\ndraft: true\n", encoding="utf-8"
    )
    assert not said(project)


def rename(
    root: pathlib.Path, file: str, name: str, title: str
) -> dict[str, object]:
    edit = editor.Editor(root)
    return edit.rename(file, name, title, edit.table(file)["hash"])


def everything(root: pathlib.Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*.yaml"))
    }


def test_a_new_name_is_new_everywhere(project: pathlib.Path) -> None:
    """Every file that uses it follows, with its comments where they were."""
    change(project, SHIPMENT, "  shipper:", "  # who sends it\n  shipper:")
    before = everything(project)
    found = rename(project, PARTY, "Partner", "Partner")
    assert found == {
        "file": "tables/shared/partner.yaml",
        "physical": [
            ("dim_party", "dim_partner"),
            ("party_key", "partner_key"),
        ],
        "users": ["Shipment"],
    }
    shipment = (project / SHIPMENT).read_text(encoding="utf-8")
    assert "  # who sends it\n  shipper: {to: Partner," in shipment
    assert "consignee: {to: Partner," in shipment
    assert not said(project)
    rename(project, "tables/shared/partner.yaml", "Party", "Party")
    assert everything(project) == before


def test_a_code_lists_new_name_reaches_its_columns(
    project: pathlib.Path,
) -> None:
    found = rename(
        project, "codes/transport_mode_code.yaml", "ModeCode", "Mode code"
    )
    assert found["users"] == ["Transport mode"]
    assert not said(project)


def test_what_people_typed_is_kept_as_the_title(project: pathlib.Path) -> None:
    rename(project, CARRIER, "Haulier3PL", "Haulier (3PL)")
    text = (project / "tables/transport/haulier3_pl.yaml").read_text(
        encoding="utf-8"
    )
    assert text.startswith("dimension: Haulier3PL\ntitle: Haulier (3PL)\n")
    # A file that goes by another name than its table keeps it.
    (project / PARTY).rename(project / "tables/shared/people.yaml")
    found = rename(project, "tables/shared/people.yaml", "Partner", "Partner")
    assert found["file"] == "tables/shared/people.yaml"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Date", "already is a table Date"),
        ("", "letters and digits"),
        ("A b", "letters and digits"),
    ],
)
def test_a_name_that_cannot_be_is_refused(
    project: pathlib.Path, name: str, expected: str
) -> None:
    before = everything(project)
    with pytest.raises(editor.EditError, match=expected):
        rename(project, PARTY, name, name)
    assert everything(project) == before


def test_saying_what_a_name_would_change_changes_nothing(
    project: pathlib.Path,
) -> None:
    before = everything(project)
    edit = editor.Editor(project)
    given = edit.table(PARTY)["hash"]
    found = edit.rename(PARTY, "Partner", "Partner", given, only_say=True)
    assert found["users"] == ["Shipment"]
    with pytest.raises(editor.StaleError):
        edit.rename(PARTY, "Partner", "Partner", "0")
    assert everything(project) == before


def test_a_file_nobody_can_read_stops_both(project: pathlib.Path) -> None:
    """It may use the table, and nobody would know."""
    change(project, SHIPMENT, "  shipped_date: {", "\tshipped_date: {")
    with pytest.raises(editor.EditError, match="cannot be read"):
        rename(project, PARTY, "Partner", "Partner")
    edit = editor.Editor(project)
    with pytest.raises(editor.EditError, match="cannot be read"):
        edit.delete(PARTY, edit.table(PARTY)["hash"])


def test_a_table_in_use_is_not_deleted(project: pathlib.Path) -> None:
    edit = editor.Editor(project)
    with pytest.raises(editor.EditError, match="Shipment uses it"):
        edit.delete(CARRIER, edit.table(CARRIER)["hash"])
    with pytest.raises(editor.EditError, match="are in this folder"):
        edit.delete(TRANSPORT, edit.table(TRANSPORT)["hash"])
    with pytest.raises(editor.StaleError):
        edit.delete(SHIPMENT, "0")
    assert everything(project) == everything(LOGISTICS)


@pytest.fixture
def snowflake(tmp_path: pathlib.Path) -> pathlib.Path:
    """Convert the example with a tree, a bridge and levels in other tables."""
    root = tmp_path / "snowflake"
    model = str(LINKML / "snowflake.yaml")
    assert cli.main(["convert", model, "--out", str(root)]) == 0
    return root


def rename_column(
    root: pathlib.Path, at: tuple[str, str, str], name: str, title: str = ""
) -> dict[str, object]:
    edit = editor.Editor(root)
    file, section, old = at
    given = {"section": section, "old": old, "name": name, "title": title}
    return edit.rename_column(file, given, edit.table(file)["hash"])


@pytest.mark.parametrize("example", ["project", "snowflake"])
def test_any_column_can_have_another_name(
    example: str, request: pytest.FixtureRequest
) -> None:
    """Nothing new is wrong with it, and back again is as it was."""
    root = request.getfixturevalue(example)
    before = everything(root)
    findings = sorted(i.code for i in api.check(api.load(root)).issues)
    for file, doc in reader.load(root).tables.items():
        for section in ("dimensions", fields.columns_in(doc.data), "measures"):
            for name, held in (doc.data.get(section) or {}).items():
                if name in fields.derived(doc.data):
                    continue
                rename_column(root, (file, section, name), "another")
                report = api.check(api.load(root))
                found = sorted(i.code for i in report.issues)
                assert found == findings, (file, name)
                title = held.get("title", "") if isinstance(held, dict) else ""
                rename_column(root, (file, section, "another"), name, title)
                assert everything(root) == before, (file, name)


def test_a_columns_new_name_goes_everywhere(snowflake: pathlib.Path) -> None:
    """Into the levels of another table too, and into what goes by a key."""
    at = ("tables/country.yaml", "attributes", "country_name")
    found = rename_column(snowflake, at, "short_name")
    assert found["physical"] == [("country_name", "short_name")]
    assert found["users"] == ["City"]
    city = (snowflake / "tables/city.yaml").read_text(encoding="utf-8")
    assert "country.short_name > region.region_name > city_name" in city
    at = ("tables/product.yaml", "attributes", "gtin")
    rename_column(snowflake, at, "barcode")
    product = (snowflake / "tables/product.yaml").read_text(encoding="utf-8")
    assert "columns: [barcode]" in product
    assert "path: brand > product_name by barcode" in product
    at = ("tables/reporting.yaml", "dimensions", "manager")
    assert rename_column(snowflake, at, "boss")["users"] == ["Employee"]
    text = (snowflake / "tables/employee.yaml").read_text(encoding="utf-8")
    assert "from: boss, to: employee" in text
    # The employee's own link has the name too, and is another column.
    assert "{tree: manager," in text


def test_a_columns_title_is_kept(project: pathlib.Path) -> None:
    """In each way an entry can be written, and beside its comments."""
    change(project, SHIPMENT, "  shipper:", "  # who sends it\n  shipper:")
    typed = "Number, on the label"
    for section, name in {
        "degenerate_dimensions": "shipment_number",
        "dimensions": "shipper",
        "measures": "unit_count",
    }.items():
        new = f"{name}_x"
        rename_column(project, (SHIPMENT, section, name), new, typed)
        data = reader.load(project).tables[SHIPMENT].data
        assert data[section][new]["title"] == typed
        assert name not in data[section]
    text = (project / SHIPMENT).read_text(encoding="utf-8")
    assert "  # who sends it\n  shipper_x:" in text
    assert not said(project)


@pytest.mark.parametrize(
    ("at", "name", "expected"),
    [
        ((PARTY, "attributes", "party_code"), "party_name", "already has"),
        ((PARTY, "attributes", "party_code"), "party_key", "already has"),
        ((PARTY, "attributes", "party_code"), "Party code", "letters and"),
        ((PARTY, "attributes", "nothing"), "other", "there is no nothing"),
        ((PARTY, "examples", "0"), "other", "there is no 0"),
        (
            ("tables/shared/date.yaml", "attributes", "date_key"),
            "day_key",
            "varda names date_key itself",
        ),
    ],
)
def test_a_column_name_that_cannot_be_is_refused(
    project: pathlib.Path, at: tuple[str, str, str], name: str, expected: str
) -> None:
    before = everything(project)
    with pytest.raises(editor.EditError, match=expected):
        rename_column(project, at, name)
    assert everything(project) == before


def test_what_is_deleted_can_come_back(project: pathlib.Path) -> None:
    edit = editor.Editor(project)
    before = everything(project)
    edit.delete(SHIPMENT, edit.table(SHIPMENT)["hash"])
    assert not (project / SHIPMENT).exists()
    edit.restore(SHIPMENT)
    assert everything(project) == before
    with pytest.raises(editor.EditError, match="cannot be put back"):
        edit.restore(SHIPMENT)


def test_a_folder_gets_another_name(project: pathlib.Path) -> None:
    before = api.generate(api.load(project)).artifacts
    edit = editor.Editor(project)
    given = edit.table(TRANSPORT)["hash"]
    with pytest.raises(editor.EditError, match="already is a folder"):
        edit.rename(TRANSPORT, "shared", "Shared", given)
    found = edit.rename(TRANSPORT, "moving_goods", "Moving goods", given)
    assert found["file"] == "tables/moving_goods/_folder.yaml"
    assert not (project / "tables" / "transport").exists()
    model = api.load(project)
    assert model.project is not None
    assert model.project.folders["moving_goods"].title == "Moving goods"
    assert api.generate(model).artifacts == before


def test_an_empty_folder_goes_and_comes_back(project: pathlib.Path) -> None:
    edit = editor.Editor(project)
    file = "tables/claims/_folder.yaml"
    given = edit.save(file, {"title": "Claims"}, None)
    edit.delete(file, given["hash"])
    assert not (project / "tables" / "claims").exists()
    edit.restore(file)
    assert (project / file).is_file()


def test_the_order_in_the_file_is_the_order_everywhere(
    project: pathlib.Path,
) -> None:
    edit = editor.Editor(project)
    given = edit.table(SHIPMENT)
    given["data"]["measures"].reverse()
    edit.save(SHIPMENT, given["data"], given["hash"])
    sql = api.generate(api.load(project)).artifacts["sql/mart.sql"]
    table = re.split(r"CREATE TABLE \S*fct_shipment\W", sql)[1]
    assert table.index("total_gross_weight_kg") < table.index("unit_count")


# ---------------------------------------------------------------------------
# Fields of one's own: several values, and names on GitHub
# ---------------------------------------------------------------------------

DOCUMENTS = """\
title: Source
table:
  documents: {title: Document types, many: true, show: badge}
  layers: {many: true, choices: {raw: As it came, clean: Checked}}
"""


@pytest.fixture
def documents(project: pathlib.Path) -> pathlib.Path:
    """Describe the source by its documents, instead of by its system."""
    for path in [*project.glob("tables/**/*.yaml"), project / "varda.yaml"]:
        text = path.read_text(encoding="utf-8")
        text = re.sub(r"(?m)^ *source: \{.*\}\n", "", text)
        path.write_text(text.replace("defaults:\n\n", ""), encoding="utf-8")
    (project / "fields" / "source.yaml").write_text(DOCUMENTS, encoding="utf-8")
    return project


def add(root: pathlib.Path, file: str, line: str) -> None:
    with (root / file).open("a", encoding="utf-8") as out:
        out.write(f"{line}\n")


def test_a_field_can_hold_several_values(documents: pathlib.Path) -> None:
    add(documents, SHIPMENT, "source: {documents: [Order, Status]}")
    add(documents, CARRIER, "source: {documents: Status, layers: [raw, clean]}")
    assert not said(documents)
    model = api.load(documents)
    carrier = model.table("Carrier")
    assert carrier is not None
    assert carrier.annotations["source:documents"] == ["Status"]
    page = site.build(model)["fields/source-documents.html"]
    order, status = page.split('id="order"')[1].split('id="status"')
    assert "Shipment" in order
    assert "Carrier" not in order.split("</section>")[0]
    assert "Carrier" in status.split("</section>")[0]
    assert "Shipment" in status.split("</section>")[0]
    tables = editor.Editor(documents).project()["tables"]
    shown = {t["name"]: t["shown"].get("source.documents") for t in tables}
    assert shown["Shipment"] == ["Order", "Status"]
    assert shown["Carrier"] == ["Status"]
    assert shown["Party"] is None


def test_each_of_several_values_is_checked(documents: pathlib.Path) -> None:
    add(documents, CARRIER, "source: {layers: [raw, claen]}")
    (found,) = said(documents)
    assert "claen" in found
    assert "clean" in found


def test_several_where_one_is_asked_is_said(project: pathlib.Path) -> None:
    change(project, CARRIER, "description:", "ownership: {owner: [A, B]}\nx:")
    assert any("one value here, not a list" in f for f in said(project))


def test_a_list_is_said_with_many(documents: pathlib.Path) -> None:
    change(
        documents, "fields/source.yaml", "many: true, show", "type: list, show"
    )
    assert any("write many: true" in f for f in said(documents))


def test_the_schema_offers_one_value_or_several(
    documents: pathlib.Path,
) -> None:
    project = api.load(documents).project
    assert project is not None
    built = schema.build(project)["table"]
    given = built["properties"]["source"]["properties"]["layers"]["anyOf"]
    assert given[1]["type"] == "array"
    assert [c["const"] for c in given[1]["items"]["anyOf"]] == ["raw", "clean"]


@pytest.fixture
def owned(project: pathlib.Path) -> pathlib.Path:
    """Name the owners on GitHub, in a repository with more in it."""
    change(
        project,
        "fields/ownership.yaml",
        "    show: badge\n    choices:\n"
        "      Transport: The transport planning team\n"
        "      Warehousing: The warehouse operations team\n"
        "      Customer care: The team that knows the customers\n"
        "      Data platform: The team that runs the warehouse itself\n",
        "    show: badge\n    type: github\n    many: true\n",
    )
    for path in project.glob("tables/**/*.yaml"):
        text = path.read_text(encoding="utf-8")
        for old, new in {
            "Transport": "acme/transport",
            "Warehousing": "acme/warehousing",
            "Customer care": "[mona, hubot]",
            "Data platform": '"@acme/platform"',
        }.items():
            text = text.replace(f"owner: {old}", f"owner: {new}")
        path.write_text(text, encoding="utf-8")
    change(
        project,
        "varda.yaml",
        "requirements:",
        "codeowners: ownership.owner\nrequirements:",
    )
    (project.parent / ".git").mkdir()
    return project


def owners(root: pathlib.Path) -> str:
    path = root.parent / ".github" / "CODEOWNERS"
    return path.read_bytes().decode("utf-8")


def test_owners_are_asked_by_github(
    owned: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A folder has one line, and a table one where it differs."""
    assert not said(owned)
    command = ["codeowners", str(owned)]
    assert cli.main([*command, "--check"]) == 1
    assert not (owned.parent / ".github").exists()
    assert cli.main(command) == 0
    assert cli.main([*command, "--check"]) == 0
    # Nobody is named for the project, so not for a code list in no folder.
    said_so = capsys.readouterr().out.splitlines()[0]
    assert said_so.startswith("no owner for ShipmentDirectionCode, ")
    assert "Carrier" not in said_so
    assert [x for x in owners(owned).splitlines() if x[0] == "/"] == [
        "/logistics/tables/transport/ @acme/transport",
        "/logistics/tables/warehousing/ @acme/warehousing",
        "/logistics/tables/shared/date.yaml @acme/platform",
        "/logistics/tables/shared/party.yaml @mona @hubot",
    ]
    # Another name is another file, and so another line.
    rename(owned, PARTY, "Partner", "Partner")
    assert cli.main([*command, "--check"]) == 1
    assert cli.main(command) == 0
    assert "/shared/partner.yaml @mona @hubot" in owners(owned)
    assert "party.yaml" not in owners(owned)


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_other_lines_of_codeowners_stay(owned: pathlib.Path, end: str) -> None:
    path = owned.parent / ".github" / "CODEOWNERS"
    path.parent.mkdir()
    path.write_bytes(f"# ours{end}* @boss{end}".encode())
    assert cli.main(["codeowners", str(owned)]) == 0
    first = owners(owned)
    assert first.startswith(f"# ours{end}* @boss{end}{end}# varda:begin")
    assert first.count("\n") == first.count(end)
    path.write_bytes(f"{first}/infra/ @ops{end}".encode())
    change(owned, TRANSPORT, "acme/transport", "acme/moving")
    assert cli.main(["codeowners", str(owned)]) == 0
    assert owners(owned) == (
        first.replace("@acme/transport", "@acme/moving") + f"/infra/ @ops{end}"
    )
    # A mark somebody took away leaves no telling whose line is whose.
    path.write_bytes(owners(owned).replace("# varda:end", "# end").encode())
    before = owners(owned)
    assert cli.main(["codeowners", str(owned)]) == 1
    assert owners(owned) == before


def test_a_draft_has_an_owner_too(owned: pathlib.Path) -> None:
    """Its file is in the repository, and somebody may change it."""
    path = owned / "tables" / "claim.yaml"
    path.write_text(
        f"{UNFINISHED}ownership: {{owner: mona}}\n", encoding="utf-8"
    )
    assert cli.main(["codeowners", str(owned)]) == 0
    assert "/logistics/tables/claim.yaml @mona" in owners(owned)


@pytest.mark.parametrize(
    ("where", "new", "expected"),
    [
        ((TRANSPORT, "acme/transport"), "The team", "not a name on GitHub"),
        ((TRANSPORT, "acme/transport"), "@acme/transport", "cannot be read"),
        ((SHIPMENT, "  carrier:"), "\tcarrier:", "cannot be read"),
        (("varda.yaml", "ownership.owner"), "ownership.boss", "has a field"),
        (
            ("varda.yaml", "ownership.owner"),
            "ownership.steward",
            "type: github",
        ),
        (("varda.yaml", "codeowners: ownership.owner\n"), "", "does not say"),
    ],
)
def test_owners_nobody_can_be_sure_of_are_not_written(
    owned: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    where: tuple[str, str],
    new: str,
    expected: str,
) -> None:
    """Leaving somebody out would let a change through without them."""
    assert cli.main(["codeowners", str(owned)]) == 0
    before = owners(owned)
    change(owned, *where, new)
    assert cli.main(["codeowners", str(owned)]) == 1
    assert expected in capsys.readouterr().err
    assert owners(owned) == before


def test_owners_need_a_repository_and_plain_names(
    owned: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (owned / "tables/transport").rename(owned / "tables/our transport")
    assert cli.main(["codeowners", str(owned)]) == 1
    assert "another name" in capsys.readouterr().err
    (owned.parent / ".git").rmdir()
    assert cli.main(["codeowners", str(owned)]) == 1
    assert "not in a git repository" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Sharing dimensions between projects
# ---------------------------------------------------------------------------


@pytest.fixture
def mart(project: pathlib.Path) -> pathlib.Path:
    """Split the example: a mart, and the conformed dimensions beside it.

    The mart is left without the types, the code lists and the vocabulary,
    so it has those from the other project too.
    """
    conformed = project.parent / "conformed"
    shutil.copytree(project, conformed)
    for folder in ("transport", "warehousing"):
        shutil.rmtree(conformed / "tables" / folder)
    for folder in ("tables/shared", "codes", "meaning"):
        shutil.rmtree(project / folder)
    change(conformed, "varda.yaml", "Acme Logistics data mart", "Conformed")
    path = project / "varda.yaml"
    text = path.read_text(encoding="utf-8")
    start, end = text.index("# Types you can"), text.index("# What each table")
    text = f"{text[:start]}shared: [../conformed]\n{text[end:]}"
    path.write_text(text[: text.index("# The vocabulary")], encoding="utf-8")
    return project


def test_a_shared_dimension_is_the_same_one(mart: pathlib.Path) -> None:
    """The two together make what the one project did, file by file."""
    assert not said(mart)
    one = api.generate(api.load(LOGISTICS)).artifacts
    assert api.generate(api.load(mart), strict=True).artifacts == one
    party = api.load(mart).table("Party")
    assert party is not None
    assert party.origin == "../conformed"


def test_only_what_is_used_comes_along(mart: pathlib.Path) -> None:
    """And never a fact, nor what is wrong with what nobody uses."""
    tables = mart.parent / "conformed" / "tables"
    (tables / "unused.yaml").write_text("dimension: Unused\n", encoding="utf-8")
    (tables / "sale.yaml").write_text("fact: Sale\n", encoding="utf-8")
    model = api.load(mart)
    assert model.table("Unused") is None
    assert model.table("Sale") is None
    assert not said(mart)
    # A mart may have a fact of its own by that name, and use the dimension.
    (mart / "tables" / "sale.yaml").write_text(
        "fact: Sale\ndraft: true\n", encoding="utf-8"
    )
    assert not said(mart)
    change(mart, SHIPMENT, "to: Carrier", "to: Unused")
    found = said(mart)
    assert any("../conformed/tables/unused.yaml:1" in f for f in found)


def test_a_shared_table_can_be_somewhere_else(
    mart: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Its project checked it already, and may have made it already."""
    model = str(mart)
    assert cli.main(["check", model, "--skip-imported"]) == 0
    assert "11 tables checked (2 imported, not reported)" in (
        capsys.readouterr().out
    )
    out = mart.parent / "out"
    run = [model, "--out", str(out), "--imported-in", "core", "--only", "sql"]
    assert cli.main(["generate", *run]) == 0
    sql = (out / "sql/mart.sql").read_text(encoding="utf-8")
    assert 'CREATE TABLE "mart"."dim_carrier"' in sql
    assert 'dim_party" (\n' not in sql
    assert "-- shipper_key references core.dim_party.party_key" in sql
    assert cli.main(["verify", *run]) == 0


def test_what_is_wrong_elsewhere_says_where(
    mart: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the file and the line, and it can be left to its owner."""
    conformed = mart.parent / "conformed"
    change(conformed, PARTY, "scd_type: 1", "scd_type: 9")
    (found,) = said(mart)
    assert found.startswith("error P001 ../conformed/tables/shared/party.yaml:")
    (issue,) = [
        i for i in api.check(api.load(mart)).issues if i.severity == "error"
    ]
    assert issue.origin == "../conformed"
    assert cli.main(["check", str(mart)]) == 1
    assert "../conformed" in capsys.readouterr().out
    assert cli.main(["check", str(mart), "--skip-imported"]) == 0


def test_a_shared_draft_cannot_be_used_yet(mart: pathlib.Path) -> None:
    conformed = mart.parent / "conformed"
    change(conformed, PARTY, "description:", "draft: true\ndescription:")
    found = said(mart)
    assert len(found) == 2  # shipper and consignee
    assert all("Party is still a draft in ../conformed" in f for f in found)


def test_one_name_is_one_dimension(mart: pathlib.Path) -> None:
    path = mart / "tables" / "party.yaml"
    path.write_text("dimension: Party\n", encoding="utf-8")
    expected = "../conformed/tables/shared/party.yaml is Party already"
    assert any(expected in f for f in said(mart))
    path.unlink()
    with pytest.raises(editor.EditError, match="is Party already"):
        rename(mart, CARRIER, "Party", "Party")


def test_a_prefix_is_one_vocabulary_in_both(mart: pathlib.Path) -> None:
    """Otherwise a shared table would mean something else in the mart."""
    add(mart, "varda.yaml", "prefixes: {acmeo: 'https://example.org/other#'}")
    (found,) = [f for f in said(mart) if "the prefix" in f]
    assert "acmeo stands for" in found
    assert "in ../conformed and for https://example.org/other# here" in found


def test_a_mart_does_not_need_the_same_metadata(mart: pathlib.Path) -> None:
    """A shared table shows what its own project keeps of it."""
    shutil.rmtree(mart / "fields")
    path = mart / "varda.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text[: text.index("# What each table")], encoding="utf-8")
    for path in (mart / "tables").rglob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        text = re.sub(
            r"(?m)^(ownership|source|defaults):.*\n(  .*\n)*", "", text
        )
        path.write_text(text, encoding="utf-8")
    assert not said(mart)
    pages = site.build(api.load(mart))
    assert "Customer care" in pages["tables/party.html"]


def test_a_new_name_stays_in_its_own_project(mart: pathlib.Path) -> None:
    conformed = mart.parent / "conformed"
    before = everything(conformed)
    rename(mart, CARRIER, "Haulier", "Haulier")
    at = (SHIPMENT, "dimensions", "shipper")
    rename_column(mart, at, "sender")
    assert not said(mart)
    assert everything(conformed) == before


def test_sharing_goes_on_through_a_project(mart: pathlib.Path) -> None:
    """Two ways to one project are one project, whichever is nearer."""
    calendar = mart.parent / "calendar"
    conformed = mart.parent / "conformed"
    (calendar / "tables").mkdir(parents=True)
    (calendar / "varda.yaml").write_text(
        "name: calendar\ntypes: {name: text(9)}\nnaming: {dimension: cal_}\n",
        encoding="utf-8",
    )
    text = (conformed / "tables/shared/date.yaml").read_text(encoding="utf-8")
    text = re.sub(r"(?m)^(ownership|source|means): .*\n", "", text)
    (calendar / "tables" / "date.yaml").write_text(text, encoding="utf-8")
    (conformed / "tables/shared/date.yaml").unlink()
    add(conformed, "varda.yaml", "shared: [../calendar]")
    for given in ("[../conformed]", "[../conformed, ../calendar]"):
        path = mart / "varda.yaml"
        found = path.read_text(encoding="utf-8")
        path.write_text(
            re.sub(r"(?m)^shared: .*$", f"shared: {given}", found),
            encoding="utf-8",
        )
        assert not said(mart)
        date = api.load(mart).table("Date")
        assert date is not None
        # Its names are the ones its own project gives it.
        assert (date.origin, date.physical) == ("../calendar", "cal_date")


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("../conformed", "list the folders"),
        ("[../nowhere]", "there is no project in ../nowhere"),
        ("[/srv/conformed]", "on this computer only"),
        ("[3]", "write the folder"),
        ("[.]", "shares from this project in turn"),
    ],
)
def test_a_project_that_cannot_be_shared_from_is_said(
    mart: pathlib.Path, given: str, expected: str
) -> None:
    change(mart, "varda.yaml", "[../conformed]", given)
    assert any(expected in f for f in said(mart) if "varda.yaml" in f)


def test_two_projects_that_share_with_each_other(mart: pathlib.Path) -> None:
    add(mart.parent / "conformed", "varda.yaml", "shared: [../logistics]")
    found = said(mart)
    assert any("../logistics shares from this project" in f for f in found)


def test_the_site_says_who_shares_a_table(mart: pathlib.Path) -> None:
    pages = site.build(api.load(mart))
    assert "Shared by Conformed" in pages["index.html"]
    assert "Shared by Conformed" in pages["tables/party.html"]
    # With the metadata its own project has for it.
    assert "Customer care" in pages["tables/party.html"]
    assert "Party" in pages["index.html"].split("Bus matrix")[1]
    tables = json.loads(pages["model.json"])["tables"]
    found = {t["name"]: t["shared_from"] for t in tables}
    assert found["Party"] == "../conformed"
    assert found["Shipment"] is None


def test_the_form_offers_what_is_shared(mart: pathlib.Path) -> None:
    edit = editor.Editor(mart)
    given = edit.project()
    assert "Party" not in {t["name"] for t in given["tables"]}
    (party,) = [t for t in given["shared"] if t["name"] == "Party"]
    assert party["by"] == "Conformed"
    assert party["used"] is True
    assert party["page"] == "tables/party.html"
    codes = {c["name"] for c in given["types"]["codes"]}
    assert "TransportModeCode" in codes
    with pytest.raises(editor.EditError, match="not a file this editor"):
        edit.table("../conformed/tables/shared/party.yaml")
    found = edit.preview(SHIPMENT, edit.table(SHIPMENT)["data"])
    assert not [f for f in found["findings"] if f["severity"] == "error"]
    model = api.load(mart)
    assert model.project is not None
    offered = json.dumps(schema.build(model.project)["table"]["definitions"])
    assert "Shared by ../conformed." in offered


def test_a_model_with_imports_says_what_became_of_them(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (LINKML / "retail.yaml").read_text(encoding="utf-8")
    (tmp_path / "core.yaml").write_text(text, encoding="utf-8")
    (tmp_path / "mart.yaml").write_text(
        "id: https://example.org/mart\nname: mart\nimports: [core]\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    model = str(tmp_path / "mart.yaml")
    assert cli.main(["convert", model, "--out", str(out)]) == 0
    assert "copied: the tables of core.yaml" in capsys.readouterr().out


HARD = """
id: https://example.org/m
name: m
imports: [varda, linkml:types]
default_range: string
types:
  money: {typeof: decimal}
enums:
  Transport_Mode:
    permissible_values:
      ROAD: {close_mappings: [skos:Concept]}
      RAIL: {}
classes:
  dim_thing:
    description: A thing.
    annotations: {varda:role: DIMENSION, varda:scd: TYPE_2}
    unique_keys:
      code: {unique_key_slots: [thing_code, vf]}
      ref: {unique_key_slots: [source_ref, vf]}
    attributes:
      thing_key:
        range: integer
        required: true
        description: |-
          Made by the loader,
          and by nobody else.
        annotations: {varda:role: SURROGATE_KEY}
      thing_code:
        required: true
        annotations: {varda:role: NATURAL_KEY, varda:max_length: 9}
      source_ref:
        required: true
        annotations: {varda:role: ATTRIBUTE, varda:max_length: 9}
      Mode:
        range: Transport_Mode
        annotations: {varda:role: ATTRIBUTE, varda:max_length: 10}
      price:
        range: money
        minimum_value: "-0.000001"
        maximum_value: "99999999999999.99"
        annotations:
          {varda:role: ATTRIBUTE, varda:precision: 18, varda:scale: 6,
           acme:tier: gold}
      since:
        range: date
        minimum_value: "2000-01-01"
        annotations: {varda:role: ATTRIBUTE}
      vf: {range: datetime, annotations: {varda:role: VERSION_START}}
"""
HARD_SETTINGS = """
exempt = ["V707"]

[severity]
V807 = "info"

[options]
schema = "wh"

[[extension]]
name = "acme"
prefix = "acme"
profile = "acme.yaml"
"""
HARD_PROFILE = """
id: https://example.org/acme
name: acme
prefixes: {acme: https://example.org/acme/}
default_prefix: acme
default_range: string
enums:
  Tier: {permissible_values: {gold: {description: The best.}, tin: {}}}
classes:
  Column:
    annotations: {acme:applies_to: column}
    attributes:
      tier: {range: Tier, description: How good it is.}
"""


def test_nothing_is_lost_without_a_word(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every table comes out the same, and what does not come along is said."""
    (tmp_path / "m.yaml").write_text(HARD, encoding="utf-8")
    (tmp_path / "varda.toml").write_text(HARD_SETTINGS, encoding="utf-8")
    (tmp_path / "acme.yaml").write_text(HARD_PROFILE, encoding="utf-8")
    out = tmp_path / "out"
    source_file = str(tmp_path / "m.yaml")
    assert cli.main(["convert", source_file, "--out", str(out)]) == 0
    said_so = capsys.readouterr().out
    assert "changed: dim_thing.vf is called valid_from now" in said_so
    assert "is still vf in the database" in said_so
    assert "left behind: the minimum 2000-01-01 of dim_thing.since" in said_so
    assert "left behind: the close mapping of Transport_Mode.ROAD" in said_so
    assert said(out) == []

    text = (out / "tables/thing.yaml").read_text(encoding="utf-8")
    assert "dimension: Thing" in text
    assert "mode: TransportMode(10)" in text
    assert "Made by the loader, and by nobody else." in " ".join(text.split())
    assert "type: money" in text
    settings = (out / "varda.yaml").read_text(encoding="utf-8")
    assert "money: decimal(18,6)" in settings
    assert "skip: [V707]" in settings

    before = api.generate(
        described(tmp_path / "m.yaml"), Options(schema="wh")
    ).artifacts
    after = api.generate(api.load(out)).artifacts

    def lines(sql: str) -> list[str]:
        """Read what the statements say, in whatever order they say it."""
        kept = [x.strip().rstrip(",") for x in sql.splitlines()]
        return sorted(x for x in kept if x and not x.startswith("--"))

    assert lines(before["sql/mart.sql"]) == lines(after["sql/mart.sql"])
    assert '"mode" VARCHAR(10)' in after["sql/mart.sql"]
    assert "99999999999999.99" in after["sql/mart.sql"]


def test_a_code_list_keeps_its_width_when_it_is_renamed(
    project: pathlib.Path,
) -> None:
    mode = "tables/transport/transport_mode.yaml"
    change(
        project, mode, "type: TransportModeCode", "type: TransportModeCode(20)"
    )
    assert said(project) == []
    edit = editor.Editor(project)
    given = edit.table(MODES)["hash"]
    edit.rename(MODES, "ModeCode", "Mode code", given)
    text = (project / mode).read_text(encoding="utf-8")
    assert "transport_mode_code: {type: ModeCode(20)," in text


# ---------------------------------------------------------------------------
# An extension: fields and rules in a package
# ---------------------------------------------------------------------------


@pytest.fixture
def extended(project: pathlib.Path) -> pathlib.Path:
    """Use Acme's extension, which asks every table for a cost center."""
    add(project, "varda.yaml", "extensions: [acme_ext]")
    for path in project.glob("tables/**/*.yaml"):
        if path.name != "_folder.yaml":
            said = "acme: {cost_center: CC-1, retention_days: 365}"
            add(project, path.relative_to(project).as_posix(), said)
    return project


def test_an_extension_brings_fields_and_rules(extended: pathlib.Path) -> None:
    """Both are checked in the file, as varda's own are."""
    assert not said(extended)
    carrier = "tables/transport/carrier.yaml"
    change(extended, carrier, "cost_center: CC-1, ", "")
    change(extended, SHIPMENT, "retention_days: 365", "sensitivity: public")
    change(extended, "tables/warehousing/sku.yaml", "365", "a year")
    found = said(extended)
    assert [x.split(":")[0] for x in found if carrier in x] == [
        f"error P001 {carrier}"
    ]
    assert any("cost_center is missing: The cost center" in x for x in found)
    assert any("a year is not a whole number" in x for x in found)
    assert any(
        x.startswith(f"error P001 {SHIPMENT}") and "sensitivity" in x
        for x in found
    )
    assert any(
        x.startswith(f"error ACME101 {SHIPMENT}") and "retention_days" in x
        for x in found
    )


def test_the_form_offers_an_extensions_fields(extended: pathlib.Path) -> None:
    model = api.load(extended)
    assert model.project is not None
    built = json.dumps(schema.build(model.project))
    assert "The cost center that pays for this table's storage." in built
    page = json.dumps(editor.Editor(extended).project())
    assert "Named access list only." in page
    assert "Retention" in site.build(model)["tables/shipment.html"]


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("acme", "acme is the name of the extension acme; rename the file"),
        ("varda", "rename the file"),
    ],
)
def test_a_field_file_cannot_take_an_extensions_name(
    extended: pathlib.Path, name: str, message: str
) -> None:
    path = extended / "fields" / f"{name}.yaml"
    path.write_text("table: {a: {help: A.}}\n", encoding="utf-8")
    [found] = [x for x in said(extended) if f"fields/{name}.yaml" in x]
    assert message in found


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (None, "there is no field file"),
        ("table: {a: {typ: text}}", "gov.yaml:1 there is no field typ"),
        ("tabel: {a: {}}", "tabel"),
    ],
)
def test_an_extension_with_a_wrong_field_file_is_refused(
    tmp_path: pathlib.Path, text: str | None, message: str
) -> None:
    """Whoever ships it hears it, before anybody writes a table with it."""
    path = tmp_path / "gov.yaml"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    gov = Extension(name="gov", prefix="gov", fields=path)
    with pytest.raises(ExtensionError, match=re.escape(message)):
        api.load(LOGISTICS, [gov])


# ---------------------------------------------------------------------------
# varda.yaml, and what is no project
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        ("vocabulary: {standard: rdfs}", "vocabulary.standard: write a list"),
        ("vocabulary: {pinned: [a]}", "vocabulary.pinned: write names here"),
        ("vocabulary: acme", "vocabulary: write names here"),
        ("vocabulary: {pined: {}}", "did you mean pinned?"),
        ("naming: dim_", "naming: write names here"),
        ("naming: {dimensoin: d_}", "did you mean dimension?"),
        ("naming: {refrence: x}", "did you mean reference?"),
        ("naming: {surrogate_key: }", "naming.surrogate_key: write a name"),
        ("naming: {reference: {role}}", "naming.reference: write a name"),
        ('naming: {surrogate_key: "{role}_id"}', "{role} stands for nothing"),
        ('naming: {reference: "{key}_{role}"}', "{key} stands for nothing"),
        ('naming: {reference: "{role_id"}', "a loose { or } stands for"),
        ("naming: {reference: id}", "every reference of a table would get"),
        ("naming: {fact: }", "naming.fact: write what the name of a fact"),
        ("naming: {fact: [f_]}", "naming.fact: write what the name of a fact"),
        ("rules: {skip: V707}", "rules.skip: write a list"),
        ("rules: {skp: [V707]}", "did you mean skip?"),
        ("types: [money]", "types: write names here"),
        ("prefixes: {ex: 3}", "prefixes.ex: write the address ex stands for"),
        ("title: [A, B]", "title: write a piece of text"),
        ("extensions: 3", "extensions: write a list"),
    ],
)
def test_a_setting_of_another_shape_is_said(
    project: pathlib.Path, setting: str, message: str
) -> None:
    """With its line, whatever else would have read it."""
    path = project / "varda.yaml"
    text = path.read_text(encoding="utf-8")
    key = setting.partition(":")[0]
    text = re.sub(rf"(?m)^{key}:.*\n(?:[ #].*\n)*", "", text)
    path.write_text(f"{text}\n{setting}\n", encoding="utf-8")
    line = len(path.read_text(encoding="utf-8").splitlines())
    found = [x for x in said(project) if f"varda.yaml:{line} " in x]
    assert any(message in x for x in found), said(project)


def test_a_table_name_can_start_with_nothing(project: pathlib.Path) -> None:
    add(project, "varda.yaml", 'naming: {dimension: ""}')
    assert not said(project)
    carrier = api.load(project).table("Carrier")
    assert carrier is not None
    assert carrier.physical == "carrier"


@pytest.mark.parametrize(
    ("made", "what"),
    [("surrogate_key: id", "surrogate"), ("durable_key: id", "durable")],
)
@pytest.mark.parametrize(
    "key", ["natural_key: id", "alternate_keys: {source: id}"]
)
def test_a_key_varda_adds_is_not_the_key_of_the_source(
    tmp_path: pathlib.Path, made: str, what: str, key: str
) -> None:
    """The source's column became varda's, and its unique key was gone."""
    (tmp_path / "tables").mkdir()
    (tmp_path / "varda.yaml").write_text("name: mart\n", encoding="utf-8")
    (tmp_path / "tables" / "customer.yaml").write_text(
        f"dimension: Customer\ndescription: Who buys.\nscd_type: 1\n"
        f"{made}\n{key}\nattributes: {{id: text(20)}}\n",
        encoding="utf-8",
    )
    assert any(
        f"id is the {what} key of this table, which varda adds" in x
        for x in said(tmp_path)
    )


NUMBERS = """\
title: XML
column:
  value: {title: XML value}
  several: {many: true}
  code: {pattern: '[0-9]\\.[0-9]{2}'}
  asked: {choices: {true: Asked, false: Not asked}}
  count: {type: integer}
  share: {type: decimal}
"""


@pytest.mark.parametrize(
    "text",
    ["1", "0", "-3", "1.10", "2.0", "1e3", ".5", "+49", "007", "true", "no"],
)
def test_a_text_that_looks_like_a_number_stays_as_written(
    project: pathlib.Path, text: str
) -> None:
    """An unquoted ``1.10`` was 1.1 to whoever looked it up."""
    (project / "fields" / "xml.yaml").write_text(NUMBERS, encoding="utf-8")
    change(
        project,
        CARRIER,
        "{type: name,",
        f"{{type: name, xml: {{value: {text}, several: [{text}, a]}},",
    )
    assert not said(project)
    carrier = api.load(project).table("Carrier")
    assert carrier is not None
    column = carrier.column("carrier_name")
    assert column is not None
    assert column.annotations["xml:value"] == text
    assert column.annotations["xml:several"] == [text, "a"]


def test_a_number_is_still_a_number(project: pathlib.Path) -> None:
    (project / "fields" / "xml.yaml").write_text(NUMBERS, encoding="utf-8")
    own = "xml: {count: 10, share: 1.10, code: 1.10, asked: true}"
    change(project, CARRIER, "{type: name,", f"{{type: name, {own},")
    assert not said(project)
    carrier = api.load(project).table("Carrier")
    assert carrier is not None
    column = carrier.column("carrier_name")
    assert column is not None
    found = column.annotations
    assert found["xml:count"] == 10
    assert found["xml:share"] == pytest.approx(1.1)
    assert not isinstance(found["xml:share"], str)
    assert (found["xml:code"], found["xml:asked"]) == ("1.10", "true")


def test_a_version_keeps_its_last_zero(project: pathlib.Path) -> None:
    add(project, "varda.yaml", "version: 1.10")
    assert api.load(project).version == "1.10"


def test_a_change_beside_a_number_leaves_it_as_written() -> None:
    """The form gets the file as JSON, which knows no 1.10."""
    text = "a: {value: 1.10, all: [2.0, 1.10], call: +49, name: x}\n"
    data = json.loads(json.dumps(files.parse(pathlib.Path(), text).data))
    data["a"]["name"] = "y"
    assert merge.update(text, data) == text.replace("name: x", "name: y")


def test_what_is_no_project_is_told_apart(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A LinkML model gets the command that makes a project of it."""
    model = LINKML / "retail.yaml"
    assert cli.main(["check", str(model)]) == cli.EXIT_USAGE
    said_so = capsys.readouterr().err
    assert f"`varda convert {model} --out FOLDER`" in said_so
    assert cli.main(["check", str(tmp_path)]) == cli.EXIT_USAGE
    assert "it has no varda.yaml" in capsys.readouterr().err


def test_only_converting_needs_linkml(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An installation without `varda[linkml]` does everything else."""
    program = (
        "import sys\n"
        "class Without:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.partition('.')[0].startswith('linkml'):\n"
        "            raise ModuleNotFoundError(f'no {name}', name=name)\n"
        "sys.meta_path.insert(0, Without())\n"
        "from varda import cli\n"
        "sys.exit(cli.main(sys.argv[1:]))\n"
    )
    monkeypatch.chdir(tmp_path)

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - this very interpreter
            [sys.executable, "-c", program, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    done = run("generate", str(LOGISTICS), "--out", "out", "--strict")
    assert done.returncode == 0, done.stderr
    told = run("convert", str(LINKML / "retail.yaml"), "--out", "made")
    assert told.returncode == cli.EXIT_USAGE
    assert 'pip install "varda[linkml]"' in told.stderr


# ---------------------------------------------------------------------------
# Following the vocabulary
# ---------------------------------------------------------------------------

ACME = "https://example.org/acme/def/"
MODES = "codes/transport_mode_code.yaml"


@pytest.fixture
def release(tmp_path: pathlib.Path) -> pathlib.Path:
    """Write the next release: renames, a term replaced, and a new code."""
    text = (LOGISTICS / "meaning/acme.digest.json").read_text(encoding="utf-8")
    digest = json.loads(text)
    digest["ontology"]["version"] = "1.5.0"
    found = {e["iri"]: e for e in digest["entities"]}

    def copied(old: str, new: str, **more: object) -> None:
        digest["entities"].append(
            {**found[ACME + old], "iri": ACME + new, **more}
        )

    for old, new in (
        ("ontology/Carrier", "ontology/TransportCompany"),
        ("rail-transport", "train-transport"),
    ):
        copied(old, new)
        found[ACME + old].update(
            status="deprecated", replacedBy=[ACME + new], renamed=True
        )
    found[ACME + "sea-transport"].update(
        status="deprecated", replacedBy=[ACME + "air-transport"]
    )
    found[ACME + "ontology/Party"].update(
        status="deprecated", replacedBy=[ACME + "ontology/Shipment"]
    )
    codes = [{"code": "BARGE", "system": ACME + "transport-codes"}]
    copied("road-transport", "barge", name={"en": "Barge"}, notations=codes)
    path = tmp_path / "release.json"
    path.write_text(json.dumps(digest), encoding="utf-8")
    return path


def test_a_new_release_is_pinned_with_its_codes(
    project: pathlib.Path,
    release: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The digest, the setting and the code list change; nothing else does."""
    change(project, MODES, "  RAIL:", "  # By train.\n  RAIL:")
    before = everything(project)
    monkeypatch.chdir(project / "tables")
    assert cli.main(["bind", "pull", "acme", str(release)]) == 0
    out = capsys.readouterr().out
    assert "acmeo:Carrier was renamed to acmeo:TransportCompany" in out
    assert "+ BARGE Barge" in out
    after = everything(project)
    changed = {rel for rel in after if after[rel] != before[rel]}
    assert changed == {"varda.yaml", MODES}
    assert lines_changed(before["varda.yaml"], after["varda.yaml"]) == [
        "-   pinned: {acme: meaning/acme.digest.json}",
        "+   pinned: {acme: meaning/acme-1.5.0.digest.json}",
    ]
    assert after[MODES].endswith(
        "  # By train.\n"
        "  RAIL: {title: Rail, means: acme:train-transport}\n"
        "  AIR: {title: Air, means: acme:air-transport}\n"
        "  BARGE: {title: Barge, means: acme:barge}\n"
    )
    assert [p.name for p in (project / "meaning").iterdir()] == [
        "acme-1.5.0.digest.json"
    ]
    assert cli.main(["bind", "pull", "acme", str(release)]) == 0
    assert "pinned already" in capsys.readouterr().out


def test_a_renamed_term_is_compared_with_its_new_self(
    project: pathlib.Path,
    release: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """What termloom leaves of the old name isn't a change of meaning."""
    digest = json.loads(release.read_text(encoding="utf-8"))
    found = {e["iri"]: e for e in digest["entities"]}
    for field in ("domain", "range", "definition", "superclasses"):
        found[ACME + "ontology/Carrier"].pop(field, None)
    found[ACME + "ontology/TransportCompany"]["definition"] = {"en": "New."}
    release.write_text(json.dumps(digest), encoding="utf-8")
    where = ["--model", str(project)]
    assert cli.main(["bind", "pull", "acme", str(release), *where]) == 0
    out = capsys.readouterr().out
    said = [line for line in out.splitlines() if "acmeo:Carrier " in line]
    assert len(said) == 2
    assert said[0].endswith("was renamed to acmeo:TransportCompany")
    assert said[1].endswith("has a new definition")
    assert "varda bind fix" in out


def test_a_release_that_changes_nothing_here_says_so(
    project: pathlib.Path,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    text = (project / "meaning/acme.digest.json").read_text(encoding="utf-8")
    digest = json.loads(text)
    digest["ontology"]["version"] = "1.5.0"
    release = tmp_path / "same.json"
    release.write_text(json.dumps(digest), encoding="utf-8")
    where = ["--model", str(project)]
    assert cli.main(["bind", "pull", "acme", str(release), *where]) == 0
    out = capsys.readouterr().out
    assert "none of the terms these files name has changed" in out
    assert "varda bind fix" not in out


def test_a_list_that_differed_is_left_by_a_pull(
    project: pathlib.Path, release: pathlib.Path
) -> None:
    change(
        project, MODES, "  AIR: {title: Air, means: acme:air-transport}\n", ""
    )
    before = (project / MODES).read_text(encoding="utf-8")
    where = ["--model", str(project)]
    assert cli.main(["bind", "pull", "acme", str(release), *where]) == 0
    assert (project / MODES).read_text(encoding="utf-8") == before
    # Until somebody asks for it.
    assert cli.main(["bind", "enums", *where]) == 0
    text = (project / MODES).read_text(encoding="utf-8")
    assert "  AIR: {title: Air transport, means: acme:air-transport}" in text


def test_a_code_follows_the_name_of_its_term(
    project: pathlib.Path,
    release: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A name that somebody chose stays, and is only told about."""
    change(project, MODES, "title: Road,", "title: Road transport,")
    digest = json.loads(release.read_text(encoding="utf-8"))
    for entity in digest["entities"]:
        if entity["iri"] in {ACME + "road-transport", ACME + "air-transport"}:
            entity["name"] = {"en": f"New {entity['name']['en']}"}
    release.write_text(json.dumps(digest), encoding="utf-8")
    where = ["--model", str(project)]
    assert cli.main(["bind", "pull", "acme", str(release), *where]) == 0
    out = capsys.readouterr().out
    assert "TransportModeCode: ROAD is now called New Road transport" in out
    assert "AIR is now called" not in out
    # The rows were loaded before the code went.
    assert "can still hold TransportModeCode SEA: the binding" in out
    text = (project / MODES).read_text(encoding="utf-8")
    assert "ROAD: {title: New Road transport, means: acme:road-" in text
    assert "AIR: {title: Air, means: acme:air-transport}" in text
    assert cli.main(["bind", "enums", *where]) == 0
    out = capsys.readouterr().out
    assert "AIR is Air here, and New Air transport there" in out
    assert "ROAD is" not in out
    assert "have the vocabulary's codes" in out
    assert (project / MODES).read_text(encoding="utf-8") == text


def test_a_code_nobody_else_knows_stays(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (project / MODES).read_text(encoding="utf-8")
    text = text.replace(", means: acme:road-transport", "")
    text = text.replace("acme:sea-transport", "acme:rail-transport")
    (project / MODES).write_text(f"{text}  PIPE: Pipeline\n", encoding="utf-8")
    assert cli.main(["bind", "enums", "--model", str(project)]) == 0
    out = capsys.readouterr().out
    assert "PIPE is not a code of acme:transport-mode" in out
    assert "SEA means acme:rail-transport, and is the code of" in out
    after = (project / MODES).read_text(encoding="utf-8")
    assert "  PIPE: Pipeline\n" in after
    assert "ROAD: {title: Road, means: acme:road-transport}" in after


def test_a_code_list_is_made_from_a_term(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    where = ["--model", str(project)]
    enums = ["bind", "enums", "acme:transport-mode", *where]
    assert cli.main([*enums, "--name", "Mode"]) == 1
    assert "TransportModeCode is the code list of" in capsys.readouterr().err
    given = (project / MODES).read_text(encoding="utf-8")
    (project / MODES).unlink()
    assert cli.main(enums) == 0
    assert "`type: TransportModeCode`" in capsys.readouterr().out
    made = files.parse(
        pathlib.Path(), (project / MODES).read_text(encoding="utf-8")
    ).data
    was = files.parse(pathlib.Path(), given).data
    assert set(made["values"]) == set(was["values"])
    assert not said(project)
    # One that is there without a term gets it.
    (project / MODES).write_text(
        re.sub(r",? ?means: [\w:-]+\n?", "", given), encoding="utf-8"
    )
    assert cli.main([*enums, "--name", "TransportModeCode"]) == 0
    text = (project / MODES).read_text(encoding="utf-8")
    assert files.parse(pathlib.Path(), text).data == was
    assert cli.main(["bind", "enums", "acme:nothing", *where]) == 1
    assert cli.main(["bind", "enums", "--name", "X", *where]) == cli.EXIT_USAGE


def coded(root: pathlib.Path, *codes: str, system: str = "") -> None:
    """Add a mode of transport to the vocabulary for each of these codes."""
    path = root / "meaning" / "acme.digest.json"
    digest = json.loads(path.read_text(encoding="utf-8"))
    sea = next(
        e for e in digest["entities"] if e["iri"] == f"{ACME}sea-transport"
    )
    where = system or sea["notations"][0]["system"]
    digest["entities"] += [
        {
            **sea,
            "iri": f"{ACME}mode-{n}{len(system)}",
            "name": {"en": f"Mode {n}"},
            "notations": [{"code": code, "system": where}],
        }
        for n, code in enumerate(codes)
    ]
    path.write_text(json.dumps(digest), encoding="utf-8")


def test_a_code_reads_back_as_itself(project: pathlib.Path) -> None:
    """In YAML, `NO` is false, `01` is one and `#1` is nothing at all."""
    awkward = ["01", "1.0", "NO", "N/A: none", "#1", "- x", "a b", "null", "~"]
    coded(project, *awkward)
    assert cli.main(["bind", "enums", "--model", str(project)]) == 0
    read = files.read(project / MODES).data["values"]
    assert set(awkward) < set(read)
    assert not [x for x in said(project) if MODES in x]


def test_codes_from_another_system_are_asked_for(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A list that is there says which it is in by the codes it has."""
    coded(project, "4", system=f"{ACME}customs")
    where = ["--model", str(project)]
    assert cli.main(["bind", "enums", *where]) == 0
    assert "4" not in files.read(project / MODES).data["values"]
    new = ["bind", "enums", "acme:transport-mode", *where]
    (project / MODES).unlink()
    assert cli.main(new) == 1
    assert "have codes in 2 systems" in capsys.readouterr().err
    assert cli.main([*new, "--system", "acme:customs"]) == 0
    assert list(files.read(project / MODES).data["values"]) == ["4"]


def test_a_term_has_a_code_list_for_each_system(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The codes of the warehouse, say, and those of customs."""
    coded(project, "4", system=f"{ACME}customs")
    where = ["--model", str(project)]
    new = ["bind", "enums", "acme:transport-mode", *where]
    before = (project / MODES).read_text(encoding="utf-8")
    assert cli.main([*new, "--name", "CustomsMode"]) == 1
    assert "add --system" in capsys.readouterr().err
    customs = [*new, "--system", "acme:customs"]
    assert cli.main(customs) == 1  # the other list has the term's name
    assert "give another name with --name" in capsys.readouterr().err
    assert cli.main([*customs, "--name", "CustomsMode"]) == 0
    made = files.read(project / "codes" / "customs_mode.yaml").data
    assert list(made["values"]) == ["4"]
    assert (project / MODES).read_text(encoding="utf-8") == before
    assert not [x for x in said(project) if "V908" in x]
    # Each is kept up to date on its own.
    capsys.readouterr()
    assert cli.main(["bind", "enums", *where]) == 0
    assert cli.main(customs) == 0
    assert capsys.readouterr().out.count("nothing to write") == 2
    assert cli.main(new) == 1
    assert "(CustomsMode, TransportModeCode)" in capsys.readouterr().err
    assert cli.main([*customs, "--name", "Another"]) == 1
    assert "CustomsMode is the code list of" in capsys.readouterr().err


def test_a_list_without_a_term_is_offered_for_it(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (project / MODES).read_text(encoding="utf-8")
    text = re.sub(r"^means: .*\n", "", text, flags=re.MULTILINE)
    (project / MODES).write_text(text, encoding="utf-8")
    new = ["bind", "enums", "acme:transport-mode", "--model", str(project)]
    assert cli.main(new) == 1
    assert "with --name TransportModeCode" in capsys.readouterr().err


def test_the_codes_of_a_group_keep_its_order(project: pathlib.Path) -> None:
    path = project / "meaning" / "acme.digest.json"
    digest = json.loads(path.read_text(encoding="utf-8"))
    members = ["sea-transport", "air-transport", "road-transport"]
    digest["groups"].append(
        {
            "iri": f"{ACME}booking-modes",
            "name": {"en": "Booking modes"},
            "members": [f"{ACME}{m}" for m in members],
            "ordered": True,
        }
    )
    path.write_text(json.dumps(digest), encoding="utf-8")
    new = ["bind", "enums", "acme:booking-modes", "--model", str(project)]
    assert cli.main(new) == 0
    made = files.read(project / "codes" / "booking_modes_code.yaml").data
    assert list(made["values"]) == ["SEA", "AIR", "ROAD"]


def test_retired_terms_are_followed(
    project: pathlib.Path,
    release: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A rename always, a replacement when asked, and only after `means:`."""
    change(
        project, CARRIER, "means: acmeo:Carrier", "means: acmeo:Carrier  # !"
    )
    add(project, CARRIER, "# Was acmeo:Carrier.")
    where = ["--model", str(project)]
    assert cli.main(["bind", "pull", "acme", str(release), *where]) == 0
    before = everything(project)
    assert cli.main(["bind", "fix", str(project), "--dry-run"]) == 1
    assert everything(project) == before
    capsys.readouterr()
    assert cli.main(["bind", "fix", str(project)]) == 0
    out = capsys.readouterr().out
    assert "party.yaml:5 means: acmeo:Party is deprecated; use" in out
    after = everything(project)
    assert lines_changed(before[CARRIER], after[CARRIER]) == [
        "- means: acmeo:Carrier  # !",
        "+ means: acmeo:TransportCompany  # !",
    ]
    assert [r for r in after if after[r] != before[r]] == [CARRIER]
    # What is left has been said, so not that there is nothing.
    assert cli.main(["bind", "fix", str(project)]) == 0
    out = capsys.readouterr().out
    assert "acmeo:Party is deprecated" in out
    assert "nothing in" not in out
    assert cli.main(["bind", "fix", str(project), "--replaced"]) == 0
    assert "means: acmeo:Shipment" in everything(project)[PARTY]
    assert cli.main(["bind", "fix", str(project), "--dry-run"]) == 0
    capsys.readouterr()
    assert cli.main(["bind", "fix", str(project)]) == 0
    assert "names a retired term" in capsys.readouterr().out


def test_a_proposal_is_written_where_it_belongs(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = everything(project)
    change(project, SHIPMENT, ", means: acmeo:hasCarrier}", "}")
    change(project, CARRIER, "means: acmeo:Carrier\n", "")
    suggest = ["bind", "suggest", str(project)]
    assert cli.main(suggest) == 0
    assert "Carrier: means: acmeo:Carrier" in capsys.readouterr().out
    assert cli.main([*suggest, "--accept", "Nobody"]) == cli.EXIT_USAGE
    assert cli.main([*suggest, "--accept", "Carrier"]) == 0
    after = everything(project)
    assert after[CARRIER] == before[CARRIER]
    assert after[SHIPMENT] != before[SHIPMENT]
    assert cli.main([*suggest, "--apply"]) == 0
    text = (project / SHIPMENT).read_text(encoding="utf-8")
    assert "carrier: {to: Carrier, means: acmeo:hasCarrier}" in text


def test_a_shared_vocabulary_is_pulled_where_it_is(
    mart: pathlib.Path,
    release: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pull = ["bind", "pull", "acme", str(release), "--model"]
    assert cli.main([*pull, str(mart)]) == 1
    assert "pinned in ../conformed, so pull it there" in capsys.readouterr().err
    assert cli.main([*pull, str(mart.parent / "conformed")]) == 0
    capsys.readouterr()
    assert cli.main(["bind", "fix", str(mart)]) == 0
    assert "../conformed uses retired terms too" in capsys.readouterr().out


def test_where_the_releases_are_is_a_setting(
    project: pathlib.Path,
    release: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pull = ["bind", "pull", "acme", "1.5.0", "--model", str(project)]
    assert cli.main(pull) == 1
    assert "releases: {acme: 'github:OWNER/REPO'}" in capsys.readouterr().err
    address = f"'{release.parent.as_uri()}/{{version}}.json'"
    release.rename(release.with_name("1.5.0.json"))
    change(
        project,
        "varda.yaml",
        "  standard: [rdfs",
        f"  releases: {{acme: {address}}}\n  standard: [rdfs",
    )
    assert not said(project)
    assert cli.main(pull) == 0
    assert "pinned acme 1.5.0" in capsys.readouterr().out


@pytest.fixture
def running(project: pathlib.Path) -> Iterator[server.Server]:
    """Serve the editor on a free port."""
    found = server.Server(project, 0)
    thread = threading.Thread(target=found.serve_forever, daemon=True)
    thread.start()
    yield found
    found.shutdown()
    found.server_close()


def call(
    running: server.Server,
    path: str,
    headers: dict[str, str],
    body: object = None,
) -> int:
    port = running.server_address[1]
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    text = None if body is None else json.dumps(body)
    link.request("GET" if text is None else "POST", path, text, headers)
    status = link.getresponse().status
    link.close()
    return status


def test_the_server_answers_its_own_page_only(running: server.Server) -> None:
    """Another site can reach a local port; it must not get anywhere."""
    token = {"X-Varda-Token": running.token}
    save = {"file": "tables/x.yaml", "data": {"fact": "X"}, "hash": None}
    assert running.server_address[0] == "127.0.0.1"
    assert call(running, "/", {}) == 200
    assert call(running, "/api/project", token) == 200
    assert call(running, "/api/project", {}) == 404
    assert call(running, "/", {"Host": "evil.example"}) == 403
    assert call(running, "/api/save", {}, save) == 403
    evil = {**token, "Origin": "https://evil.example"}
    assert call(running, "/api/save", evil, save) == 403
    assert not (running.editor.root / "tables" / "x.yaml").exists()
    assert call(running, "/api/save", token, save) == 200
    assert call(running, "/api/save", token, save) == 400
    assert call(running, "/site/tables/shipment.html", {}) == 200


def test_every_field_type_has_a_check_or_is_free_text() -> None:
    """A type in ``core.yaml`` that nothing knows would check nothing."""
    used = {f.type for part in fields.core().values() for f in part.values()}
    page = (server.STATIC / "edit.js").read_text(encoding="utf-8")
    drawn = page[page.index("const controls = {") :]
    for name in (used | set(fields.SIMPLE_TYPES)) - {"links", "entries"}:
        assert name in fields.CHECKS, name
        known = re.search(rf'[\s".]{re.escape(name)}"?(\]| =|:)', drawn)
        assert known or name in {"keys", "values"}, name


def test_the_schema_says_what_the_form_does(project: pathlib.Path) -> None:
    """Whoever writes the file by hand reads the same, and where more is."""
    said = json.dumps(schema.build(reader.load(project)))
    for one in (fields.kinds()["fact"], fields.core()["table"]["grain"]):
        assert json.dumps(one.explained())[1:-1] in said
        assert one.explained().startswith(one.help)
        assert f"\n\n{one.formal}.\n\nRead more: " in one.explained()


def test_the_form_gets_what_each_kind_of_table_is(
    project: pathlib.Path,
) -> None:
    """The kinds are explained beside the fields, and are no field."""
    given = Editor(project).project()
    assert set(given["kinds"]) == set(fields.KINDS)
    assert "It often needs" in given["kinds"]["bridge"]["help"]
    assert "kind" not in given["fields"]


# ---------------------------------------------------------------------------
# What a choice does
# ---------------------------------------------------------------------------


def tried(root: pathlib.Path, file: str, **said: Any) -> dict[str, Any]:
    """Read what the form is told, with some of a file's fields changed."""
    edit = Editor(root)
    data = {**edit.table(file)["data"], **said}
    found: dict[str, Any] = edit.preview(file, data)["tried"]
    return found


def test_a_grain_says_which_rows_it_refuses(project: pathlib.Path) -> None:
    """With a column taken out, the two example rows are one row."""
    whole = tried(project, STOCK)["grain_columns"]
    assert whole == {
        "say": "Two rows with the same Snapshot date, Warehouse, Storage "
        "location and SKU can't both exist."
    }
    less = ["warehouse", "storage_location", "sku"]
    found = tried(project, STOCK, grain_columns=less)["grain_columns"]
    assert found["so"].endswith("that differ only in Snapshot date.")
    assert found["rows"] == "Your example rows 1 and 2 are then the same row."
    assert "grain_columns" not in tried(project, STOCK, grain_columns=[])
    many = tried(project, SHIPMENT)["grain_columns"]["so"]
    assert "in other columns, such as Shipped date, Shipper or" in many


def test_a_measure_is_asked_about_and_not_judged(
    project: pathlib.Path,
) -> None:
    """Two rows with its own number, and an answer for each dimension."""
    where = "measures.quantity_on_hand.additivity"
    found = tried(project, STOCK)[where]
    assert found["say"] == "Take two rows that both say 480 pieces."
    assert found["ask"].startswith("Is 960 pieces the right total")
    assert found["over"][0] == ["snapshot_date", "Snapshot date"]
    assert found["now"] == {
        "snapshot_date": False,
        "warehouse": True,
        "storage_location": True,
        "sku": True,
    }
    assert tried(project, STOCK, dimensions=[]) == {}


@pytest.mark.parametrize(
    ("measure", "now"),
    [
        ({"additivity": "additive"}, {"day": True, "shop": True}),
        ({"additivity": "non_additive"}, {"day": False, "shop": False}),
        ({"additivity": "semi_additive"}, {}),
        ({}, {}),
    ],
)
def test_an_additivity_reads_as_answers(
    project: pathlib.Path, measure: dict[str, str], now: dict[str, bool]
) -> None:
    """Not said is not answered, and neither is half of it."""
    links = [
        ["day", {"to": "Date"}],
        ["shop", {"to": "Party"}],
        ["shop_now", {"to": "Party", "joins_on": "durable_key"}],
    ]
    found = tried(
        project,
        STOCK,
        dimensions=links,
        measures=[["amount", {"type": "integer", **measure}]],
        examples=[{"amount": "none"}, {"amount": 0}],
    )["measures.amount.additivity"]
    assert found["now"] == now
    # No example row has a number, and one member is asked about once.
    assert found["say"] == "Take two rows that both say 100."
    assert [role for role, _ in found["over"]] == ["day", "shop"]


def test_a_change_is_followed_under_each_type(project: pathlib.Path) -> None:
    """With a code of its own, as another value would be another member's."""
    found = tried(project, "tables/warehousing/warehouse.yaml")["scd_type"]
    assert found["say"] == (
        "Say that the warehouse type of AMS1 changes from DC (Distribution "
        "centre) to FC (Fulfilment centre) on 1 June."
    )
    assert found["columns"] == ["Warehouse code", "Warehouse type"]
    assert found["cases"]["0"]["rows"] == [["AMS1", "DC"]]
    assert found["cases"]["1"]["rows"] == [["AMS1", "FC"]]
    assert found["cases"]["2"]["columns"][:2] == ["Valid from", "Valid to"]
    assert [row[:4] for row in found["cases"]["2"]["rows"]] == [
        ["AMS1", "DC", "2026-01-01", "2026-06-01"],
        ["AMS1", "FC", "2026-06-01", ""],
    ]
    counted = tried(
        project,
        "tables/warehousing/warehouse.yaml",
        version_columns=["version_number"],
        examples=[],
    )["scd_type"]
    assert counted["say"].startswith("Say that the warehouse type of one ware")
    assert counted["cases"]["2"]["rows"] == [["DC", "1"], ["FC", "2"]]
    # A carrier has no code list, and its name is no other carrier's.
    usual = tried(project, "tables/transport/carrier.yaml")["scd_type"]
    assert usual["say"].startswith("Say that a customer moves from Utrecht")


@pytest.mark.parametrize("example", ["logistics", "retail", "snowflake"])
def test_every_table_can_be_tried(example: str) -> None:
    """Whatever a table has or lacks, the form says what its choices do."""
    root = EXAMPLES / example
    edit = Editor(root)
    for file, doc in reader.load(root).tables.items():
        found = edit.preview(file, edit.table(file)["data"])["tried"]
        for name in doc.data.get("measures") or {}:
            assert found[f"measures.{name}.additivity"]["now"], file
        key = "scd_type" if "dimension" in doc.data else "grain_columns"
        assert found[key]["say"], file


# ---------------------------------------------------------------------------
# A term asked for, and its answer
# ---------------------------------------------------------------------------

STOCK = "tables/warehousing/inventory_snapshot.yaml"

ON_HAND = "The number of units of a SKU in stock at one moment"
COUNTRY = "The country a party is established in"


@pytest.fixture
def answered(project: pathlib.Path) -> pathlib.Path:
    """Pin a digest that answers both requests of the example."""
    path = project / "meaning/acme.digest.json"
    digest = json.loads(path.read_text(encoding="utf-8"))
    digest["entities"].append(
        {
            "iri": ACME + "quantity-on-hand",
            "kind": "term",
            "name": {"en": "Quantity on hand"},
            "definition": {"en": ON_HAND},
            "status": "approved",
            "page": "c/quantity-on-hand.html",
        }
    )
    digest["requests"] = [
        {
            "source": "logistics",
            "id": "InventorySnapshot.quantity_on_hand",
            "asked": ON_HAND,
            "status": "answered",
            "iri": ACME + "quantity-on-hand",
        },
        {
            "source": "logistics",
            "id": "Party.country_code",
            "asked": COUNTRY,
            "status": "declined",
            "why": "Use the ISO country codes.",
        },
    ]
    path.write_text(json.dumps(digest), encoding="utf-8")
    return project


def notes(root: pathlib.Path) -> list[str]:
    """Read what `varda check` says about answers."""
    issues = api.check(api.load(root)).issues
    return [f"{i.subject}: {i.message}" for i in issues if i.code == "V911"]


def test_a_request_has_an_identifier(project: pathlib.Path) -> None:
    text = api.generate(api.load(project)).artifacts["bindings.json"]
    assert {w["id"]: w["description"] for w in json.loads(text)["wanted"]} == {
        "Party.country_code": COUNTRY,
        "InventorySnapshot.quantity_on_hand": ON_HAND,
    }


def test_an_answer_is_offered_where_it_was_asked_for(
    answered: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """From an empty meaning to a filled-in one, with one command."""
    country, stock = notes(answered)
    assert "will not have the term asked for: Use the ISO country" in country
    assert '"Quantity on hand" (acme:quantity-on-hand)' in stock
    assert not said(answered), "an answer stops nobody"
    where = "InventorySnapshot.quantity_on_hand"
    suggest = ["bind", "suggest", str(answered)]
    assert cli.main(suggest) == 0
    out = capsys.readouterr().out
    assert f"{where}: means: acme:quantity-on-hand" in out
    assert f"the answer to what you asked for: {ON_HAND}" in out
    assert "Party.country_code: Use the ISO country codes." in out
    before = everything(answered)
    assert cli.main([*suggest, "--accept", where]) == 0
    after = everything(answered)
    assert lines_changed(before[STOCK], after[STOCK]) == [
        f"-     means: {{wanted: {ON_HAND}}}",
        "+     means: acme:quantity-on-hand",
    ]
    assert [r for r in after if after[r] != before[r]] == [STOCK]
    assert len(notes(answered)) == 1
    assert not said(answered)


def test_an_answer_to_other_words_is_no_answer(
    answered: pathlib.Path,
) -> None:
    change(answered, STOCK, ON_HAND, "The stock at the end of a day")
    assert [n for n in notes(answered) if "quantity" in n] == []
    # Nor is one to another project, or with a term that is retired.
    change(answered, STOCK, "The stock at the end of a day", ON_HAND)
    assert len(notes(answered)) == 2
    path = answered / "meaning/acme.digest.json"
    text = path.read_text(encoding="utf-8")
    retired = text.replace(
        '"status": "approved", "page": "c/quan',
        '"status": "deprecated", "page": "c/quan',
    )
    assert retired != text
    path.write_text(retired, encoding="utf-8")
    assert len(notes(answered)) == 1
    path.write_text(text, encoding="utf-8")
    change(answered, "varda.yaml", "name: logistics", "name: finance")
    assert notes(answered) == []


def test_a_table_is_answered_with_a_class(answered: pathlib.Path) -> None:
    change(answered, PARTY, "means: acmeo:Party", "means: {wanted: A firm}")
    path = answered / "meaning/acme.digest.json"
    digest = json.loads(path.read_text(encoding="utf-8"))
    digest["requests"].append(
        {
            "source": "logistics",
            "id": "Party",
            "asked": "A firm",
            "status": "answered",
            "iri": ACME + "ontology/Party",
        }
    )
    path.write_text(json.dumps(digest), encoding="utf-8")
    suggest = ["bind", "suggest", str(answered), "--accept", "Party"]
    assert cli.main(suggest) == 0
    text = (answered / PARTY).read_text(encoding="utf-8")
    assert "means: acmeo:Party" in text


def test_a_pull_lists_the_answers(
    answered: pathlib.Path,
    project: pathlib.Path,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    release = tmp_path / "next.json"
    path = answered / "meaning/acme.digest.json"
    release.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    shutil.copy(LOGISTICS / "meaning/acme.digest.json", path)
    pull = ["bind", "pull", "acme", str(release), "--model", str(project)]
    assert cli.main(pull) == 0
    out = capsys.readouterr().out
    assert "answers to what these files ask for:" in out
    assert "Party.country_code: no: Use the ISO country codes." in out
    assert "`varda bind suggest" in out


def test_the_form_and_the_site_show_the_answers(
    answered: pathlib.Path,
) -> None:
    edit = editor.Editor(answered)
    stock = edit.preview(STOCK, edit.table(STOCK)["data"])["suggestions"]
    assert stock["measures.quantity_on_hand.means"]["term"] == (
        "acme:quantity-on-hand"
    )
    party = edit.preview(PARTY, edit.table(PARTY)["data"])
    assert party["suggestions"]["attributes.country_code.means"] == {
        "declined": "Use the ISO country codes."
    }
    page = site.build(api.load(answered))["vocabulary.html"]
    assert "<b>The vocabulary has it now:</b>" in page
    assert "<b>The vocabulary said no:</b> Use the ISO country codes." in page


# --- the vocabulary's editor beside this one ---------------------------------

#: What termloom's editor offers, as it writes it.
LINKS = (
    '"/edit/#iri={iri}"; rel="edit-form", '
    '"/edit/#new=&name={name}&definition={definition}&answers={request}'
    '&near={near}"; rel="create-form"'
)


@contextlib.contextmanager
def vocabulary_editor(
    digest: dict[str, Any], links: str = LINKS
) -> Iterator[str]:
    """Serve a digest as the editor of a vocabulary does."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

        def do_GET(self) -> None:
            self.send_response(200 if self.path == "/api/digest.json" else 404)
            self.send_header("Link-Template", links)
            self.end_headers()
            self.wfile.write(json.dumps(digest).encode())

    made = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=made.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{made.server_address[1]}/"
    finally:
        made.shutdown()
        made.server_close()


def look_at(project: pathlib.Path, address: str) -> list[dict[str, Any]]:
    local = f"vocabulary: {{acme: '{address}'}}\n"
    (project / "varda.local.yaml").write_text(local, encoding="utf-8")
    found = Editor(project).beside()
    assert "problem" not in found
    return list(found["beside"])


def test_the_vocabularys_editor_says_what_no_release_has(
    project: pathlib.Path,
) -> None:
    path = project / "meaning/acme.digest.json"
    digest = json.loads(path.read_text(encoding="utf-8"))
    digest["entities"].append(
        {
            "iri": ACME + "quantity-on-hand",
            "kind": "term",
            "name": {"en": "Quantity on hand"},
        }
    )
    digest["requests"] = [
        {
            "source": "logistics",
            "id": "InventorySnapshot.quantity_on_hand",
            "asked": ON_HAND,
            "status": "answered",
            "iri": ACME + "quantity-on-hand",
        },
        {"source": "another", "id": "X", "asked": "Y", "why": "Z"},
    ]
    with vocabulary_editor(digest) as address:
        [found] = look_at(project, address)
        digest["entities"] = digest["entities"][-1:]
        assert look_at(project, address) == [], "another vocabulary is open"
    assert look_at(project, address) == [], "it was stopped"
    assert [t["curie"] for t in found["terms"]] == ["acme:quantity-on-hand"]
    assert found["open"] == f"{address}edit/#iri={{iri}}"
    assert found["new"].startswith(f"{address}edit/#new=")
    assert [(r["id"], r["term"], r["name"]) for r in found["requests"]] == [
        (
            "InventorySnapshot.quantity_on_hand",
            "acme:quantity-on-hand",
            "Quantity on hand",
        )
    ]


def test_an_editor_gives_links_to_itself_only() -> None:
    here = "http://127.0.0.1:8001/"
    links = '"https://evil.example/{iri}"; rel="edit-form", "/a"; rel="next"'
    assert beside.offers(links, here) == {"next": f"{here}a"}
    assert set(beside.offers(LINKS, here)) == {"edit-form", "create-form"}


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("vocabulary: {acme: 'https://evil.example/'}", "on this computer"),
        ("vocabulary: {acme: 'http://127.0.0.1.x.example'}", "this computer"),
        ("vocabulary: {other: 'http://127.0.0.1:1/'}", "no vocabulary other"),
        ("vocabulary: [acme]", "gives each vocabulary"),
        ("vocabulary: {", "cannot be read"),
    ],
)
def test_the_local_file_names_an_editor_on_this_computer(
    project: pathlib.Path, text: str, problem: str
) -> None:
    (project / "varda.local.yaml").write_text(text, encoding="utf-8")
    found = Editor(project).beside()
    assert found["beside"] == []
    assert problem in found["problem"]


def test_without_a_local_file_the_usual_address_is_looked_at(
    project: pathlib.Path,
) -> None:
    assert beside.addresses(project, ["acme"]) == {"acme": beside.USUAL}
    local = project / "varda.local.yaml"
    local.write_text("vocabulary: {acme: false}", encoding="utf-8")
    assert beside.addresses(project, ["acme"]) == {}


def test_a_column_is_found_by_the_name_others_know(
    project: pathlib.Path,
) -> None:
    editor = Editor(project)
    column = {"file": STOCK, "path": ["measures", "quantity_on_hand"]}
    name = "fct_inventory_snapshot.quantity_on_hand"
    assert editor.place(f"mart.{name}") == column
    assert editor.place("InventorySnapshot.quantity_on_hand") == column
    link = {"file": STOCK, "path": ["dimensions", "warehouse"]}
    assert editor.place("mart.fct_inventory_snapshot.warehouse_key") == link
    table = {"file": STOCK, "path": []}
    assert editor.place("mart.fct_inventory_snapshot") == table
    with pytest.raises(EditError, match="no table or column x"):
        editor.place("x")


def test_the_form_says_what_is_asked_and_what_is_near(
    project: pathlib.Path,
) -> None:
    editor = Editor(project)
    said = editor.preview(STOCK, editor.table(STOCK)["data"])["asked"]
    request = said["measures.quantity_on_hand.means"]
    assert request["id"] == "InventorySnapshot.quantity_on_hand"
    assert request["asked"] == ON_HAND
    assert request["near"].startswith(ACME)


def test_the_editor_serves_the_manifest_with_the_way_in(
    running: server.Server,
) -> None:
    """Also while a table is wrong: whoever corrects it wants to open it."""
    change(running.editor.root, STOCK, "additivity: semi_additive", "")
    port = running.server_address[1]
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    link.request("GET", "/bindings.json")
    answer = link.getresponse()
    assert json.loads(answer.read())["source"]["name"] == "logistics"
    assert answer.headers["Link-Template"] == '"/#/at/{place}"; rel="edit-form"'
    link.close()
    assert call(running, "/bindings.json", {"Host": "evil.example"}) == 403


# --- a unit that differs per row -------------------------------------------

CURRENCY = """\
dimension: Currency
description: A currency that amounts are in.
scd_type: 1
natural_key: code
means: {nothing: external}
attributes:
  code:
    type: text(3)
    description: The ISO 4217 code.
    means: {nothing: external}
"""
VALUE = """\
  declared_value:
    type: decimal(18,2)
    unit: {from: currency}
    additivity: additive
    description: What the shipper says the goods are worth.
    means: {nothing: external}
"""


@pytest.fixture
def valued(project: pathlib.Path) -> pathlib.Path:
    """Give a shipment a value, in the currency of its shipper."""
    file = project / "tables" / "transport" / "currency.yaml"
    file.write_text(CURRENCY, encoding="utf-8")
    role = "  currency: {to: Currency, means: {nothing: external}}\n"
    change(
        project,
        SHIPMENT,
        "degenerate_dimensions:\n",
        role + "degenerate_dimensions:\n",
    )
    change(project, SHIPMENT, "examples:\n", VALUE + "examples:\n")
    return project


def test_a_unit_can_differ_per_row(valued: pathlib.Path) -> None:
    """Whoever reads of the amount reads which rows add up."""
    assert not said(valued)
    model = api.load(valued)
    table = model.table("Shipment")
    assert table is not None
    column = table.column("declared_value")
    assert column is not None
    assert column.unit is None
    assert column.unit_from is not None
    assert column.unit_from.target is table.column("currency_key")
    made = api.generate(model, Options(dialect="duckdb")).artifacts
    comment = "only rows with the same currency_key."
    assert (
        f"in currency_key: add up or compare {comment}"
        in made["sql/comments.sql"]
    )
    assert '"unit_from": "currency_key"' in made["python/mart.py"]
    reference = next(x for r, x in made.items() if r.endswith("model.md"))
    assert "unit: in `currency_key`; add up or compare only rows" in reference
    manifest = json.loads(made["bindings.json"])
    [value] = [
        c
        for t in manifest["tables"]
        for c in t["columns"]
        if c["name"] == "declared_value"
    ]
    assert value["additivity"] == "additive"
    assert value["unit_from"] == "currency_key"
    assert value["not_summed_over"] == ["currency_key"]
    assert "unit" not in value
    page = site.build(model)["tables/shipment.html"]
    assert "in the row&#x27;s currency" in page
    assert (
        "Sum over every other dimension. Add up or compare only rows with "
        "the same currency."
    ) in page


@pytest.mark.parametrize(
    ("unit", "message"),
    [
        ("{from: curency}", "is not a dimension or degenerate dimension"),
        ("{from: curency}", "currency"),
        ("{from: unit_count}", "unit_count is a measure"),
        ("{from: declared_value}", "is this column itself"),
        ("{from: }", "say which column holds the unit"),
        ("{from: currency, symbol: EUR}", "not both"),
        ("{form: currency}", "from"),
    ],
)
def test_a_wrong_column_for_a_unit_is_an_error(
    valued: pathlib.Path, unit: str, message: str
) -> None:
    change(valued, SHIPMENT, "unit: {from: currency}", f"unit: {unit}")
    [found] = [x for x in said(valued) if x.startswith("error")]
    assert message in found


def test_the_unit_of_a_row_is_said_once(valued: pathlib.Path) -> None:
    """A stock's value has a date it is not summed over, and a currency."""
    old = "    additivity: additive\n    description: What the shipper"
    semi = (
        "    additivity: semi_additive\n    not_additive_over: {}\n"
        "    aggregate: last\n    description: What the shipper"
    )
    change(valued, SHIPMENT, old, semi.format("[shipped_date, currency]"))
    [found] = said(valued)
    assert "leave currency out" in found
    change(valued, SHIPMENT, "[shipped_date, currency]", "shipped_date")
    assert not said(valued)
    page = site.build(api.load(valued))["tables/shipment.html"]
    assert "take the last value there. Add up or compare only rows" in page


def test_a_named_type_has_no_unit_of_a_row(valued: pathlib.Path) -> None:
    text = (valued / "varda.yaml").read_text(encoding="utf-8")
    assert "\ntypes:\n" in text
    change(
        valued,
        "varda.yaml",
        "\ntypes:\n",
        "\ntypes:\n  money: {type: decimal, unit: {from: currency}}\n",
    )
    assert any("a type doesn't know the columns" in x for x in said(valued))


def test_the_column_of_a_unit_follows_a_new_name(valued: pathlib.Path) -> None:
    rename_column(valued, (SHIPMENT, "dimensions", "currency"), "paid_in")
    text = (valued / SHIPMENT).read_text(encoding="utf-8")
    assert "unit: {from: paid_in}" in text
    assert not said(valued)


def test_the_form_asks_about_rows_in_one_currency(
    valued: pathlib.Path,
) -> None:
    found = tried(valued, SHIPMENT)["measures.declared_value.additivity"]
    assert found["say"].startswith("Take two rows with the same currency that")
    assert "currency" not in dict(found["over"])
    other = tried(valued, SHIPMENT)["measures.unit_count.additivity"]
    assert "currency" in dict(other["over"])


def test_a_unit_that_differs_per_row_is_kept_from_linkml(
    tmp_path: pathlib.Path,
) -> None:
    schema = yaml.safe_load(
        (LINKML / "retail.yaml").read_text(encoding="utf-8")
    )
    slots = schema["classes"]["FctSale"]["attributes"]
    name, slot = next(
        (n, s)
        for n, s in slots.items()
        if (s.get("annotations") or {}).get("varda:role") == "MEASURE"
    )
    slot.pop("unit", None)
    slot["annotations"]["varda:unit_from"] = "date_key"
    model = tmp_path / "retail.yaml"
    model.write_text(yaml.safe_dump(schema), encoding="utf-8")
    out = tmp_path / "mart"
    assert cli.main(["convert", str(model), "--out", str(out)]) == 0
    sale = files.read(out / "tables" / "sale.yaml").data
    assert sale["measures"][name]["unit"] == {"from": "date"}
