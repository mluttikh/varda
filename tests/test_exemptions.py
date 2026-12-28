"""One table or column that a rule doesn't hold for, and why."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import jsonschema  # type: ignore[import-untyped]
import pytest

from varda import api, cli
from varda.ext import Extension, Finding, RuleSet
from varda.project import editor, schema, site

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

    from varda.snapshot import Model

SUPPLIER = """\
dimension: Supplier
description: Who sells.
scd_type: 1
natural_key: number
attributes: {number: text(20)}
"""
TENDER = """\
fact: Tender
description: A tender.
fact_type: factless
grain: one row per tender
grain_columns: [number]
dimensions:
  awarded_to: {to: Supplier, required: false}
  asked_by: {to: Supplier, required: false}
degenerate_dimensions: {number: text(20)}
"""
FILE = "tables/tender.yaml"
WHY = "A tender without a winner has no supplier"
AWARDED = "awarded_to: {to: Supplier, required: false"


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    write(tmp_path, "varda.yaml", "name: mart\n")
    write(tmp_path, "tables/supplier.yaml", SUPPLIER)
    write(tmp_path, FILE, TENDER)
    return tmp_path


def write(root: pathlib.Path, file: str, text: str) -> None:
    (root / file).parent.mkdir(parents=True, exist_ok=True)
    (root / file).write_text(text, encoding="utf-8")


def on_column(root: pathlib.Path, skip: str) -> None:
    write(root, FILE, TENDER.replace(AWARDED, f"{AWARDED}, skip: {skip}"))


def on_table(root: pathlib.Path, skip: str) -> None:
    write(root, FILE, f"{TENDER}skip: {skip}\n")


def found(root: pathlib.Path) -> list[tuple[str, str]]:
    """List what is found: each rule, and the column or field it is about."""
    issues = api.check(api.load(root)).issues
    return [(i.code, str(i.subject).partition(" ")[2]) for i in issues]


def test_a_column_is_exempted_and_the_next_one_is_not(
    root: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert found(root) == [("V408", "awarded_to"), ("V408", "asked_by")]
    on_column(root, f"{{V408: {WHY}}}")
    assert found(root) == [("V408", "asked_by")]
    report = api.check(api.load(root))
    assert [(i.code, i.reason) for i in report.exempted] == [("V408", WHY)]
    assert cli.main(["check", str(root), "--strict"]) == 1
    assert "1 warnings, 1 exempted" in capsys.readouterr().out


def test_a_table_is_exempted_with_its_columns(root: pathlib.Path) -> None:
    on_table(root, f"{{V408: {WHY}}}")
    assert not found(root)
    assert len(api.check(api.load(root)).exempted) == 2
    assert cli.main(["check", str(root), "--strict"]) == 0


def test_nothing_that_is_generated_changes(root: pathlib.Path) -> None:
    before = api.generate(api.load(root)).artifacts
    on_table(root, f"{{V408: {WHY}}}")
    assert api.generate(api.load(root)).artifacts == before


@pytest.mark.parametrize(
    ("skip", "expected"),
    [
        ("[V408]", "write each rule with the reason"),
        ("V408", "write each rule with the reason"),
        ("{V408: }", "say why V408 doesn't hold here"),
        ("{V408: ' '}", "say why V408 doesn't hold here"),
        ("{V408: true}", "say why V408 doesn't hold here"),
    ],
)
def test_a_reason_is_not_left_out(
    root: pathlib.Path, skip: str, expected: str
) -> None:
    on_column(root, skip)
    report = api.check(api.load(root))
    assert not report.exempted
    (said,) = [i.message for i in report.issues if i.code == "P001"]
    assert expected in said


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("V307", "V307 finds nothing here, so take this out"),
        ("V480", "there is no rule V480; varda rules lists them all"),
        ("V401", "V401 is an error, which can't be skipped for one table"),
        ("P002", "requirements: says what is asked"),
        ("P004", "requirements: says what is asked"),
    ],
)
def test_an_exemption_without_use_is_said(
    root: pathlib.Path, code: str, expected: str
) -> None:
    on_table(root, f"{{V408: {WHY}, {code}: Because}}")
    ((rule, where),) = found(root)
    assert (rule, where) == ("P004", f"skip.{code}")
    (issue,) = api.check(api.load(root)).issues
    assert expected in issue.message
    assert str(issue.subject).startswith(f"{FILE}:10 ")


def test_an_error_stays(root: pathlib.Path) -> None:
    """Also when somebody tries to exempt it."""
    text = TENDER[: TENDER.index("dimensions:")]
    text += "degenerate_dimensions: {number: text(20)}\n"
    write(root, FILE, text)
    assert "V401" in {c for c, _ in found(root)}
    write(root, FILE, f"{text}skip: {{V401: Because}}\n")
    assert "V401" in {c for c, _ in found(root)}
    assert cli.main(["check", str(root)]) == 1


def test_a_rule_that_did_not_run_leaves_its_exemptions(
    root: pathlib.Path,
) -> None:
    on_table(root, f"{{V408: {WHY}}}")
    write(root, "varda.yaml", "name: mart\nrules: {skip: [V408]}\n")
    assert not found(root)
    write(root, "varda.yaml", "name: mart\n")
    assert not api.check(api.load(root), exempt=["V408"]).issues


def test_a_mistake_in_the_file_leaves_its_exemptions(
    root: pathlib.Path,
) -> None:
    """The rule may be silent because of it."""
    text = TENDER.replace(AWARDED, "awarded_to: {to: Suplier, required: false")
    write(root, FILE, f"{text}skip: {{V307: Because}}\n")
    assert "P004" not in {c for c, _ in found(root)}


def test_a_stricter_project_keeps_its_exceptions(root: pathlib.Path) -> None:
    write(root, "varda.yaml", "name: mart\nrules: {severity: {V408: error}}\n")
    on_column(root, f"{{V408: {WHY}}}")
    report = api.check(api.load(root))
    assert [str(i.subject).split()[-1] for i in report.errors] == ["asked_by"]


def test_an_exemption_comes_with_a_shared_dimension(
    tmp_path: pathlib.Path,
) -> None:
    """And one that skips nothing is for its own project to take out."""
    core, mart = tmp_path / "core", tmp_path / "mart"
    optional = SUPPLIER.replace(
        "{number: text(20)}",
        "{number: {type: text(20), required: false, "
        "skip: {V307: The source has none, V707: Because}}}",
    )
    write(core, "varda.yaml", "name: core\n")
    write(core, "tables/supplier.yaml", optional)
    write(mart, "varda.yaml", "name: mart\nshared: [../core]\n")
    write(mart, FILE, f"{TENDER}skip: {{V408: {WHY}}}\n")
    assert not found(mart)
    assert [c for c, _ in found(core)] == ["P004"]


def test_a_rule_of_an_extension_can_be_skipped(root: pathlib.Path) -> None:
    rules = RuleSet(tag="ACME")

    @rules.rule("ACME001", "warning", "A fact has a short name")
    def _(model: Model) -> Iterator[Finding]:
        for table in model.facts:
            yield Finding(table, "too long")

    acme = Extension(name="acme", prefix="acme", rules=rules, rule_tag="ACME")
    on_table(root, f"{{V408: {WHY}}}")
    model = api.load(root, [acme])
    assert [i.code for i in api.check(model).issues] == ["ACME001"]
    on_table(root, f"{{V408: {WHY}, ACME001: Everybody calls it that}}")
    assert not api.check(api.load(root, [acme])).issues


def test_a_type_cannot_skip_a_rule(root: pathlib.Path) -> None:
    write(
        root,
        "varda.yaml",
        "name: mart\ntypes: {code: {type: text(9), skip: {V408: Because}}}\n",
    )
    assert any(
        "a type can't skip a rule" in i.message
        for i in api.check(api.load(root)).issues
    )


def test_the_site_says_why(root: pathlib.Path) -> None:
    on_column(root, f"{{V408: {WHY} & more}}")
    page = str(site.build(api.load(root))["tables/tender.html"])
    part = page.split("<h2>Exemptions</h2>")[1].split("</section>", maxsplit=1)[
        0
    ]
    assert "<dt>Awarded to</dt>" in part
    assert f"{WHY} &amp; more" in part
    assert "V408: Fact foreign keys are required" in part
    other = str(site.build(api.load(root))["tables/supplier.html"])
    assert "Exemptions" not in other


def test_the_form_knows_what_can_be_skipped(root: pathlib.Path) -> None:
    edit = editor.Editor(root)
    given = edit.table(FILE)
    data = given["data"]
    said = {tuple(f["path"]): f for f in edit.preview(FILE, data)["findings"]}
    assert said["dimensions", "awarded_to"]["skip"] == "V408"
    pair = next(p for p in data["dimensions"] if p[0] == "awarded_to")
    # Without a reason yet, the warning is still there.
    pair[1]["skip"] = {"V408": ""}
    shown = edit.preview(FILE, data)
    assert len(shown["findings"]) == 2
    assert "skip" not in shown["text"]
    pair[1]["skip"] = {"V408": WHY}
    assert len(edit.preview(FILE, data)["findings"]) == 1
    edit.save(FILE, data, given["hash"])
    assert found(root) == [("V408", "asked_by")]


def test_the_schema_takes_a_reason_only(root: pathlib.Path) -> None:
    project = api.load(root).project
    assert project is not None
    found = json.loads(json.dumps(schema.build(project)["table"]))
    check = jsonschema.Draft7Validator(found["properties"]["skip"])
    assert check.is_valid({"V408": WHY})
    assert not check.is_valid(["V408"])
    assert not check.is_valid({"V408": ""})
