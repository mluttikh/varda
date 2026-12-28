"""What a source writes for a code, and how a load gets from it to the code."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

import pytest

from varda import api
from varda.project import editor, schema, site
from varda.project.editor import Editor
from varda.project.reader import load

if TYPE_CHECKING:
    import pathlib

LOT = """\
dimension: Lot
description: What a contract is for.
scd_type: 1
natural_key: lot_number
attributes:
  lot_number: text(20)
  kind: ContractKind
"""
KINDS = """\
codes: ContractKind
description: What a contract is for.
values:
  PUBLIC_WORKS: {title: Public works, source_value: public-works}
  SUPPLIES: {title: Supplies, source_value: [supplies, goods]}
  01: {title: Services, source_value: 1.10}
  UNKNOWN: {title: Unknown, source_value: ""}
  OTHER: Given by the load
"""
FILE = "codes/contract_kind.yaml"


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    for file, text in {
        "varda.yaml": "name: mart\n",
        "tables/lot.yaml": LOT,
        FILE: KINDS,
    }.items():
        (tmp_path / file).parent.mkdir(exist_ok=True)
        (tmp_path / file).write_text(text, encoding="utf-8")
    return tmp_path


def errors(root: pathlib.Path) -> list[str]:
    report = api.check(api.load(root))
    return [i.message for i in report.issues if i.severity == "error"]


def module(root: pathlib.Path) -> dict[str, Any]:
    made = api.generate(api.load(root)).artifacts["python/mart.py"]
    out: dict[str, Any] = {}
    exec(made, out)  # noqa: S102 — made just now
    return out


def test_the_module_leads_from_the_source_to_the_code(
    root: pathlib.Path,
) -> None:
    """Each is the code as the database holds it, whatever Python calls it."""
    assert not errors(root)
    made = module(root)
    found = made["CONTRACT_KIND_FROM_SOURCE"]
    assert found == {
        "public-works": "PUBLIC_WORKS",
        "supplies": "SUPPLIES",
        "goods": "SUPPLIES",
        "1.10": "01",
        "": "UNKNOWN",
    }
    assert all(isinstance(c, made["ContractKind"]) for c in found.values())
    assert made["ContractKind"].PUBLIC_WORKS == "PUBLIC_WORKS"


def test_a_list_without_source_values_has_no_lookup(
    root: pathlib.Path,
) -> None:
    text = re.sub(r", source_value: (\[.*?\]|[^}]*)", "", KINDS)
    (root / FILE).write_text(text, encoding="utf-8")
    assert not any("FROM_SOURCE" in name for name in module(root))


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("goods", "public-works", "public-works is the source value of PUBLIC"),
        ("[supplies, goods]", '""', '"" is the source value of SUPPLIES'),
        ("goods", "supplies", "supplies is listed twice"),
        ('source_value: ""', "source_value: ", 'write "" for an empty text'),
        ("goods", "null", 'write "" for an empty text'),
        ("goods", "{a: b}", "write this as a text"),
    ],
)
def test_a_source_value_leads_to_one_code(
    root: pathlib.Path, old: str, new: str, message: str
) -> None:
    (root / FILE).write_text(KINDS.replace(old, new), encoding="utf-8")
    assert any(message in x for x in errors(root)), errors(root)


def test_an_empty_text_counts_as_filled_in(root: pathlib.Path) -> None:
    (root / "varda.yaml").write_text(
        "name: mart\nrequirements: {values: {source_value: required}}\n",
        encoding="utf-8",
    )
    (found,) = errors(root)
    assert found.startswith("source_value is missing")


def test_the_form_keeps_an_empty_source_value(root: pathlib.Path) -> None:
    """It leaves out what nobody filled in, and this is filled in."""
    form = Editor(root)
    data = json.loads(json.dumps(form.table(FILE)))["data"]
    values = dict(data["values"])
    values["UNKNOWN"]["title"] = "Not known"
    values["SUPPLIES"]["source_value"] = ["", "supplies"]
    values["PUBLIC_WORKS"]["source_value"] = []
    text = editor.rewritten(KINDS, {**data, "values": values})
    assert "UNKNOWN: {title: Not known, source_value: ''}" in text
    assert "SUPPLIES: {title: Supplies, source_value: ['', supplies]}" in text
    assert "PUBLIC_WORKS: Public works\n" in text
    assert "source_value: 1.10}" in text


def test_the_site_and_the_editor_know_it(root: pathlib.Path) -> None:
    page = site.build(api.load(root))["codes/contract-kind.html"]
    assert "<th>Source value</th>" in page
    assert "<code>supplies</code>, <code>goods</code>" in page
    assert "<code>&quot;&quot;</code>" in page
    assert "source_value" in json.dumps(schema.build(load(root))["codes"])
