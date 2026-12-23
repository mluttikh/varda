"""Table files: read, checked, converted to, published and edited.

The example project is the fixture, copied where a test changes it, so what
these tests hold is what somebody trying the format sees.
"""

from __future__ import annotations

import html.parser
import http.client
import json
import pathlib
import re
import shutil
import threading
from typing import TYPE_CHECKING

import pytest
import yaml

from varda import api, cli
from varda.project import convert, editor, fields, load, schema, server, site
from varda.project import source as files
from varda.snapshot import ColumnRole, Place, UnboundReason

if TYPE_CHECKING:
    from collections.abc import Iterator

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
LOGISTICS = EXAMPLES / "logistics"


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


def converted(model: str, out: pathlib.Path) -> pathlib.Path:
    found, _ = convert.convert(api.load(EXAMPLES / model))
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
    table file has no use for, and the name of the file read.
    """
    before = api.generate(api.load(EXAMPLES / "retail.yaml")).artifacts
    root = converted("retail.yaml", tmp_path / "retail")
    after = api.generate(api.load(root)).artifacts
    assert set(before) == set(after)
    for rel, text in before.items():
        short = re.sub(r"\b(Dim|Fct|Bridge)(?=[A-Z])", "", text)
        assert short.replace("retail.yaml", "varda.yaml") == after[rel], rel


def test_a_harder_model_converts_without_an_error(
    tmp_path: pathlib.Path,
) -> None:
    root = converted("snowflake.yaml", tmp_path / "snowflake")
    assert not said(root)
    before = api.load(EXAMPLES / "snowflake.yaml")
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
    shown = page.split("```yaml\n")[1].split("```")[0]
    (project / "tables" / "shipment.yaml").write_text(shown, encoding="utf-8")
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
    assert len(found) == len(list((project / "tables").iterdir()))
    assert all("years" in f and "How many years" in f for f in found)
    built = schema.build(load(project))
    assert "retention" in built["table"]["properties"]
    change(project, CARRIER, "columns:", "retention: {years: 7}\ncolumns:")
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
        t.name: t.annotations["ownership:refreshed"] for t in model.tables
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

SHIPMENT = "tables/shipment.yaml"
CARRIER = "tables/carrier.yaml"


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
            SHIPMENT,
            "  steward:",
            "  stewart:",
            (
                f"P001 {SHIPMENT}:10 ownership.stewart: there is no field "
                "stewart in Ownership; did you mean steward?"
            ),
        ),
        (
            SHIPMENT,
            "owner: Transport",
            "owner: Transprot",
            (
                f"P001 {SHIPMENT}:9 ownership.owner: Transprot is not a choice "
                "here; did you mean Transport?"
            ),
        ),
        (
            SHIPMENT,
            "  owner: Transport\n",
            "",
            (
                f"P001 {SHIPMENT}:8 ownership: ownership, owner is missing: "
                "The team that answers questions about this table."
            ),
        ),
        (
            SHIPMENT,
            "to: Carrier,",
            "to: Carier,",
            (
                f"P001 {SHIPMENT}:16 carrier.to: there is no dimension Carier; "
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
                f"P001 {SHIPMENT}:13: this is not readable: use spaces to "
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
                f"P001 {CARRIER}:14 carrier_name: inside {{ }} a comma ends a "
                'text, and "two and three" was left over; put the whole text '
                "in quotes"
            ),
        ),
        (
            SHIPMENT,
            "kind: transaction",
            "kind: transaction\nhistory: fixed",
            (
                f"P001 {SHIPMENT}:4 history: history is for a dimension, not a "
                "fact"
            ),
        ),
        (
            SHIPMENT,
            "type: weight",
            "type: wieght",
            (
                f"P001 {SHIPMENT}:40 total_gross_weight_kg.type: wieght is not "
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
                "P001 varda.yaml:20 vocabluary: there is no setting "
                "vocabluary; did you mean vocabulary?"
            ),
        ),
    ],
)
def test_a_mistake_is_said_once_with_its_line(
    project: pathlib.Path, file: str, old: str, new: str, expected: str
) -> None:
    change(project, file, old, new)
    assert said(project) == [f"error {expected}"]


def test_example_rows_are_checked_against_the_grain(
    project: pathlib.Path,
) -> None:
    change(project, SHIPMENT, "S-26-000418", "S-26-000417")
    (found,) = said(project)
    assert found.startswith(f"warning P101 {SHIPMENT}:55 examples.1")
    assert "what else tells them apart?" in found


def test_an_example_value_has_to_fit(project: pathlib.Path) -> None:
    change(project, CARRIER, "scac: ACMR", "scac: ACMRX")
    (found,) = said(project)
    assert "ACMRX is longer than 4 characters" in found


def test_every_finding_has_a_place(project: pathlib.Path) -> None:
    for old, new in (("sum: always", "sum: maybe"), ("unique:", "uniqe:")):
        change(project, SHIPMENT, old, new)
    for issue in api.check(api.load(project)).issues:
        assert isinstance(issue.subject, Place)
        assert (project / issue.subject.file).is_file()


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def table_files() -> list[str]:
    return [
        p.relative_to(LOGISTICS).as_posix()
        for folder in ("tables", "codes")
        for p in sorted((LOGISTICS / folder).glob("*.yaml"))
    ]


@pytest.mark.parametrize("file", table_files())
def test_opening_and_saving_changes_nothing(file: str) -> None:
    """A file through the form comes back byte for byte."""
    text = (LOGISTICS / file).read_text(encoding="utf-8")
    given = editor.Editor(LOGISTICS).table(file)
    through = json.loads(json.dumps(given["data"]))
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
    for part, docs in (("table", project.tables), ("codes", project.codes)):
        check = jsonschema.Draft7Validator(built[part])
        for doc in docs.values():
            assert not list(check.iter_errors(doc.data)), doc.path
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


def test_the_site_shows_what_an_extension_adds(project: pathlib.Path) -> None:
    pages = site.build(api.load(project))
    page = pages["tables/shipment.html"]
    assert "transport-data@acme.example" in page
    assert "Shipment" in pages["fields/ownership-owner.html"]
    assert "The country a party is established in" in pages["vocabulary.html"]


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
    model = str(EXAMPLES / "retail.yaml")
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


@pytest.mark.parametrize(
    ("command", "instead"),
    [
        (["bind", "fix", "."], "`varda check` names each retired term"),
        (["bind", "suggest", ".", "--apply"], "`varda edit` proposes"),
        (["bind", "enums"], "`varda edit` fills in a code list"),
        (["bind", "pull", "acme", "new.json"], "put the new digest where"),
    ],
)
def test_what_writes_linkml_says_so(
    project: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    instead: str,
) -> None:
    """A command that is not made for table files yet names what is."""
    monkeypatch.chdir(project)
    assert cli.main(command) == cli.EXIT_USAGE
    assert instead in capsys.readouterr().err
    assert not said(project)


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
        "kind",
        "grain",
        "unique",
        "ownership.owner",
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
    assert not given["comments"]
    given["data"]["description"] = "Somebody who moves shipments."
    edit.save(CARRIER, given["data"], given["hash"])
    after = path.read_text(encoding="utf-8")
    assert after.startswith("# Ask Transport first.\ndimension: Carrier\n")
    assert "Somebody who moves shipments." in after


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
    given["data"]["columns"].append(["scac", {"type": "date"}])
    found = edit.preview(CARRIER, given["data"])["findings"]
    assert any("used twice" in f["message"] for f in found)
    with pytest.raises(editor.EditError, match="used twice"):
        edit.save(CARRIER, given["data"], given["hash"])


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
