"""A unit for people is a label; for a program it is a code and a term."""

from __future__ import annotations

import json
import pathlib
from typing import TYPE_CHECKING, Any

import jsonschema  # type: ignore[import-untyped]
import pytest
import yaml

from varda import api, gen_bindings, suggest

if TYPE_CHECKING:
    from varda.ext import Report

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def report(root: pathlib.Path, unit: Any, name: str = "noise") -> Report:
    """Check a fact with one measure, whose unit comes from a named type."""
    (root / "tables").mkdir()
    for file, data in {
        "varda.yaml": {
            "name": "mart",
            "types": {"measured": {"type": "float", "unit": unit}},
        },
        "tables/sensor.yaml": {
            "dimension": "Sensor",
            "description": "A sensor.",
            "scd_type": 1,
            "natural_key": "code",
            "attributes": {"code": "text(9)"},
        },
        "tables/reading.yaml": {
            "fact": "Reading",
            "description": "A reading.",
            "fact_type": "transaction",
            "grain": "one row per reading",
            "grain_columns": ["number"],
            "dimensions": {"sensor": "Sensor"},
            "degenerate_dimensions": {"number": "text(9)"},
            "measures": {
                name: {"type": "measured", "additivity": "non_additive"}
            },
        },
    }.items():
        (root / file).write_text(yaml.safe_dump(data), encoding="utf-8")
    return api.check(api.load(root))


def said(found: Report) -> list[str]:
    return [i.message for i in found.issues if i.code == "V713"]


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        ("mK", {"unit": "mK"}),
        (
            {
                "symbol": "µrad",
                "ucum_code": "urad",
                "exact_mappings": ["unit:MicroRAD", "unit:Other"],
                "has_quantity_kind": "quantitykind:Angle",
            },
            {
                "unit": "µrad",
                "unit_code": "urad",
                "unit_is": "http://qudt.org/vocab/unit/MicroRAD",
                "quantity_kind": "http://qudt.org/vocab/quantitykind/Angle",
            },
        ),
        ({"ucum_code": "m3/h"}, {"unit": "m3/h", "unit_code": "m3/h"}),
    ],
)
def test_the_manifest_carries_all_of_a_unit(
    tmp_path: pathlib.Path, unit: Any, expected: dict[str, str]
) -> None:
    """The label stays where it was, and what a program needs is beside it."""
    found = report(tmp_path, unit)
    assert not found.errors
    manifest = json.loads(gen_bindings.generate(found.model))
    schema = (FIXTURES / "binding-manifest-1.schema.json").read_text(
        encoding="utf-8"
    )
    jsonschema.Draft202012Validator(json.loads(schema)).validate(manifest)
    [column] = [
        c
        for t in manifest["tables"]
        for c in t["columns"]
        if c["name"] == "noise"
    ]
    parts = ("unit", "unit_code", "unit_is", "quantity_kind")
    assert {k: column[k] for k in parts if k in column} == expected


@pytest.mark.parametrize(
    "code",
    [
        *("kg", "urad", "m3/h", "{each}", "[in_i]", "10*3/uL", "Cel", "%"),
        *("kg.m/s2", "m[H2O]", "1", "[arb'U]/mL", "10^-6", "''", "/min"),
        "{twenty-foot}",
    ],
)
def test_v713_leaves_a_ucum_code_alone(
    tmp_path: pathlib.Path, code: str
) -> None:
    assert said(report(tmp_path, {"ucum_code": code})) == []


@pytest.mark.parametrize("code", ["µrad", "m³", "cubic metre", "[in_i", "a!"])
def test_v713_refuses_what_is_no_ucum_code(
    tmp_path: pathlib.Path, code: str
) -> None:
    """A program would look it up, and find nothing."""
    [message] = said(report(tmp_path, {"symbol": "x", "ucum_code": code}))
    assert message.startswith(f"{code} is no UCUM code")


@pytest.mark.parametrize("part", ["has_quantity_kind", "exact_mappings"])
@pytest.mark.parametrize(
    ("term", "wrong"),
    [("banana", True), ("nowhere:Mass", True), ("unit:KiloGM", False)],
)
def test_v713_wants_a_term_that_leads_somewhere(
    tmp_path: pathlib.Path, part: str, term: str, *, wrong: bool
) -> None:
    found = said(report(tmp_path, {"symbol": "kg", part: term}))
    assert [m.split(",")[0] for m in found] == (
        [f"{part} of its unit is {term}"] if wrong else []
    )


@pytest.mark.parametrize(
    ("name", "unit", "expected"),
    [
        ("tilt_urad", {"symbol": "µrad", "ucum_code": "urad"}, "tilt"),
        ("noise_mk", {"ucum_code": "mK"}, "noise"),
        ("speed_km_h", {"ucum_code": "km/h"}, "speed"),
        ("speed_km_per_h", {"ucum_code": "km/h"}, "speed"),
        ("faults_per_h", {"ucum_code": "{fault}/h"}, "fault"),
        ("flow_m3h", {"ucum_code": "m3/h"}, "flow"),
        # What is counted is no unit, and stays.
        ("order_count", {"symbol": "count", "ucum_code": "{count}"}, None),
        ("order_count", "count", None),
        # Without a code, the common ones.
        ("gross_weight_kg", "kg", "gross weight"),
        # A name that is only its unit.
        ("urad", {"ucum_code": "urad"}, None),
    ],
)
def test_a_name_is_read_without_the_unit_of_its_column(
    tmp_path: pathlib.Path, name: str, unit: Any, expected: str | None
) -> None:
    """The column says what its unit is, so no list has to know it."""
    model = report(tmp_path, unit, name).model
    table = model.table("Reading")
    assert table is not None
    column = table.column(name)
    assert column is not None
    found = " ".join(suggest._column_words(column))
    assert found == (expected or name.replace("_", " "))
