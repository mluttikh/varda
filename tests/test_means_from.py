"""A value whose meaning is in another column: a parameter and its value."""

from __future__ import annotations

import json
import pathlib
import runpy
from typing import Any

import jsonschema  # type: ignore[import-untyped]
import pytest
import yaml
from test_mcp import tool

from varda import analysis, api, cli, mcp
from varda.ext import Options
from varda.project import site
from varda.project.editor import Editor

SCHEMA = (
    pathlib.Path(__file__).parent
    / "fixtures"
    / "binding-manifest-1.schema.json"
)
FIT = "tables/fit.yaml"
CODES = "codes/fit_parameter.yaml"
FILES = {
    "varda.yaml": "name: mart\nprefixes: {acme: https://acme.example/}\n",
    CODES: """\
codes: FitParameter
description: What the fit of a sensor gives.
values:
  OFFSET: {title: Offset, unit: mK, description: Signal at zero input.}
  GAIN: {title: Gain, unit: {symbol: mK/V, ucum_code: mK/V}}
""",
    "tables/sensor.yaml": """\
dimension: Sensor
description: A sensor.
scd_type: 1
natural_key: code
attributes:
  code: {type: text(10), description: Its code.}
""",
    FIT: """\
fact: Fit
description: The parameters of each fit.
fact_type: transaction
grain: One row per parameter of a fit.
grain_columns: [sensor, fit_number, parameter, mode]
dimensions:
  sensor: Sensor
degenerate_dimensions:
  fit_number: {type: integer, description: Number of the fit.}
  parameter: {type: FitParameter, description: Which parameter it is.}
  mode: {type: integer, description: Number of the vibration mode.}
  unit_name: {type: text(9), description: A unit.}
measures:
  value:
    type: double
    means: {from: parameter}
    additivity: non_additive
    description: The fitted value.
""",
}


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    for name, text in FILES.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def change(root: pathlib.Path, file: str, old: str, new: str) -> None:
    text = (root / file).read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    (root / file).write_text(text.replace(old, new), encoding="utf-8")


def said(root: pathlib.Path) -> list[str]:
    report = api.check(api.load(root))
    return [
        f"{i.severity} {i.message}"
        for i in report.issues
        if i.severity != "info"
    ]


def described(root: pathlib.Path) -> tuple[dict[str, Any], dict[str, str]]:
    """Read the value in the manifest, and everything that is made."""
    made = api.generate(api.load(root), Options(dialect="duckdb")).artifacts
    manifest = json.loads(made["bindings.json"])
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(manifest)
    [value] = [
        c
        for t in manifest["tables"]
        for c in t["columns"]
        if c["name"] == "value"
    ]
    return value, dict(made)


def test_a_value_says_where_its_meaning_is(root: pathlib.Path) -> None:
    """In all that is made, with the unit at the codes and nowhere missed."""
    assert not said(root)
    model = api.load(root)
    table = model.table("Fit")
    assert table is not None
    column = table.column("value")
    assert column is not None
    assert [r.target for r in column.means_from] == [table.column("parameter")]
    assert analysis.unit_codes(column) is table.column("parameter")

    value, made = described(root)
    assert value["means_from"] == ["parameter"]
    assert value["not_summed_over"] == ["parameter"]
    assert "unit" not in value
    comments = made["sql/comments.sql"]
    assert (
        "What this number is differs per row: see parameter. Add up or "
        "compare only rows with the same parameter."
    ) in comments
    assert "OFFSET = Offset (mK); GAIN = Gain (mK/V)" in comments
    reference = next(x for r, x in made.items() if r.endswith("model.md"))
    assert "what it is differs per row: see `parameter`" in reference


def test_the_module_has_the_units(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _, made = described(root)
    file = tmp_path / "made.py"
    file.write_text(made["python/mart.py"], encoding="utf-8")
    module = runpy.run_path(str(file))
    assert module["FIT_PARAMETER_UNITS"] == {"OFFSET": "mK", "GAIN": "mK/V"}
    fit = module["metadata"].tables["mart.fct_fit"]
    assert fit.c["value"].info["means_from"] == ["parameter"]
    assert "means_from" not in fit.c["parameter"].info


def test_an_assistant_reads_it_at_the_value(root: pathlib.Path) -> None:
    table = tool(mcp.Server(root), "get_table", table="fct_fit")
    columns = {c["name"]: c for c in table["columns"]}
    assert columns["value"]["means_from"] == ["parameter"]
    assert columns["value"]["summing"] == (
        "Never sum. Compare only rows with the same parameter."
    )
    offset, gain = columns["parameter"]["codes"]["values"]
    assert offset["unit"] == "mK"
    assert offset["description"] == "Signal at zero input."
    assert (gain["unit"], gain["unit_code"]) == ("mK/V", "mK/V")


def test_the_site_says_it(root: pathlib.Path) -> None:
    pages = site.build(api.load(root))
    page = pages["tables/fit.html"]
    assert "Differs per row: see parameter" in page
    assert "in the unit of its parameter" in page
    codes = pages["codes/fit-parameter.html"]
    assert "<th>Unit</th>" in codes
    assert "<td>mK/V</td>" in codes


def test_two_columns_can_say_it_together(root: pathlib.Path) -> None:
    """An order and a mode, plain numbers: the unit is then asked for."""
    change(root, FIT, "{from: parameter}", "{from: [fit_number, mode]}")
    [found] = said(root)
    assert "unit is missing" in found
    unit = "{from: [fit_number, mode]}\n    unit: {from: unit_name}"
    change(root, FIT, "{from: [fit_number, mode]}", unit)
    assert not said(root)
    value, made = described(root)
    assert value["means_from"] == ["fit_number", "mode"]
    assert value["not_summed_over"] == ["fit_number", "mode", "unit_name"]
    assert "with the same fit_number and mode." in made["sql/comments.sql"]


def test_a_dimension_can_say_it(root: pathlib.Path) -> None:
    """A measure type dimension: the name of the link, and its key in SQL."""
    new = "{from: sensor}\n    unit: {from: sensor}"
    change(root, FIT, "{from: parameter}", new)
    assert not said(root)
    value, _ = described(root)
    assert value["means_from"] == ["sensor_key"]
    assert value["not_summed_over"] == ["sensor_key"]


def test_a_text_can_differ_per_row_too(root: pathlib.Path) -> None:
    old = "{type: text(9), description: A unit.}"
    new = "{type: text(9), description: A remark., means: {from: mode}}"
    change(root, FIT, old, new)
    assert not said(root)
    _, made = described(root)
    assert "What it is differs per row: see mode." in made["sql/comments.sql"]


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("{from: parameter}", "{from: paramter}", "did you mean parameter"),
        ("{from: parameter}", "{from: value}", "is this column itself"),
        ("{from: parameter}", "{from: }", "say which columns tell"),
        (
            "{from: parameter}",
            "{from: parameter, close: acme:x}",
            "not both",
        ),
        (
            "{from: parameter}",
            "{from: parameter}\n    unit: mK",
            "leave the unit out: the codes of parameter have one",
        ),
        (
            "{from: parameter}",
            "{from: parameter}\n    unit: {from: unit_name}",
            "leave the unit out",
        ),
        (
            "mode: {type: integer,",
            "mode: {type: integer, unit: mK, means: {from: value},",
            "value is a measure",
        ),
        ("sensor: Sensor", "sensor: {to: Sensor, means: {from: mode}}", "only"),
        ("fact_type:", "means: {from: mode}\nfact_type:", "only a column"),
        (
            "additivity: non_additive",
            (
                "additivity: semi_additive\n    aggregate: max"
                "\n    not_additive_over: [sensor, parameter]"
            ),
            "leave parameter out",
        ),
    ],
)
def test_what_cannot_say_it_is_an_error(
    root: pathlib.Path, old: str, new: str, message: str
) -> None:
    change(root, FIT, old, new)
    errors = [x for x in said(root) if x.startswith("error")]
    assert any(message in x for x in errors), errors


def test_only_one_code_list_has_the_unit(root: pathlib.Path) -> None:
    old = "mode: {type: integer,"
    change(root, FIT, old, "mode: {type: FitParameter,")
    change(root, FIT, "{from: parameter}", "{from: [parameter, mode]}")
    assert any("codes of parameter and of mode" in x for x in said(root))


def test_a_type_has_no_other_unit(root: pathlib.Path) -> None:
    file = root / "varda.yaml"
    text = file.read_text(encoding="utf-8")
    types = "types:\n  heat: {type: double, unit: mK}\n"
    file.write_text(text + types, encoding="utf-8")
    change(root, FIT, "type: double", "type: heat")
    assert any("take a type without one" in x for x in said(root))
    types = "types:\n  heat: {type: double, means: {from: mode}}\n"
    file.write_text(text + types, encoding="utf-8")
    assert any("doesn't know the columns" in x for x in said(root))


@pytest.mark.parametrize(
    ("unit", "message"),
    [
        ("", "warning unit is missing: other codes have one"),
        ("unit: temperature", "is what the numbers measure"),
        ("unit: {ucum_code: m K}", "is no UCUM code"),
        ("unit: {from: mode}", "a code has one unit"),
    ],
)
def test_the_unit_of_a_code_is_checked(
    root: pathlib.Path, unit: str, message: str
) -> None:
    change(root, CODES, "unit: mK,", f"{unit}," if unit else "")
    assert any(message in x for x in said(root)), said(root)


def test_a_name_that_may_be_empty_is_looked_for(root: pathlib.Path) -> None:
    change(root, FIT, "fit_number, parameter, mode]", "fit_number, mode]")
    assert not said(root)
    _, made = described(root)
    assert "which says what it is" in made["sql/expectations.sql"]


def test_the_name_follows_a_new_name(root: pathlib.Path) -> None:
    change(root, FIT, "{from: parameter}", "{from: [parameter, mode]}")
    edit = Editor(root)
    seen = edit.table(FIT)["hash"]
    given = {"section": "degenerate_dimensions", "old": "parameter"}
    edit.rename_column(FIT, {**given, "name": "quantity"}, seen)
    text = (root / FIT).read_text(encoding="utf-8")
    assert "means: {from: [quantity, mode]}" in text
    assert not said(root)


def test_the_form_asks_about_rows_with_one_name(root: pathlib.Path) -> None:
    change(root, FIT, "{from: parameter}", "{from: [parameter, mode]}")
    edit = Editor(root)
    tried = edit.preview(FIT, edit.table(FIT)["data"])["tried"]
    found = tried["measures.value.additivity"]
    assert "with the same parameter and mode" in found["say"]


def test_it_is_kept_from_linkml(tmp_path: pathlib.Path) -> None:
    """With the unit of a code, which LinkML has a place for."""
    source = SCHEMA.parent / "linkml" / "retail.yaml"
    schema = yaml.safe_load(source.read_text(encoding="utf-8"))
    slots = schema["classes"]["FctSale"]["attributes"]
    name, slot = next(
        (n, s)
        for n, s in slots.items()
        if (s.get("annotations") or {}).get("varda:role") == "MEASURE"
    )
    slot["annotations"]["varda:means_from"] = ["date_key", "store_key"]
    codes = {"GAIN": {"title": "Gain", "unit": {"symbol": "mK/V"}}}
    schema["enums"] = {"FitParameter": {"permissible_values": codes}}
    slots["parameter"] = {
        "range": "FitParameter",
        "annotations": {"varda:role": "DEGENERATE_DIMENSION"},
    }
    model = tmp_path / "retail.yaml"
    model.write_text(yaml.safe_dump(schema), encoding="utf-8")
    out = tmp_path / "mart"
    assert cli.main(["convert", str(model), "--out", str(out)]) == 0
    sale = yaml.safe_load(
        (out / "tables" / "sale.yaml").read_text(encoding="utf-8")
    )
    assert sale["measures"][name]["means"] == {"from": ["date", "store"]}
    [file] = (out / "codes").glob("*.yaml")
    kept = yaml.safe_load(file.read_text(encoding="utf-8"))["values"]
    assert kept == {"GAIN": {"title": "Gain", "unit": "mK/V"}}
