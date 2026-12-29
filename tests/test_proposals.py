"""What ``varda bind suggest`` proposes for names of a real mart."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from varda import api, suggest

if TYPE_CHECKING:
    import pathlib

NS = "https://acme.example/"
SETTINGS = """\
name: mart
prefixes: {acme: https://acme.example/}
vocabulary:
  pinned: {acme: acme.digest.json}
  standard: [rdfs, dcterms]
"""
DATATYPE = "http://www.w3.org/2001/XMLSchema#"


def entity(kind: str, name: str, **more: Any) -> dict[str, Any]:
    local = name.replace(" ", "-")
    if kind != "term":
        local = "".join(w.title() for w in name.split())
    return {
        "iri": f"{NS}{local}",
        "kind": kind,
        "status": "approved",
        "name": {"en": name},
        **more,
    }


VOCABULARY = [
    *(entity("class", n) for n in ("machine", "recipe", "tool", "coil")),
    *(entity("term", n) for n in ("customer", "tension", "wire diameter")),
    entity(
        "object",
        "uses tool",
        domain=[f"{NS}Machine"],
        range=[f"{NS}Tool"],
    ),
    entity("datatype", "weight", range=[f"{DATATYPE}decimal"]),
    entity("datatype", "scrapped", range=[f"{DATATYPE}boolean"]),
    entity("datatype", "comment"),
]


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    digest = {
        "format": "ontology-digest/1",
        "ontology": {
            "name": "acme",
            "version": "1.0.0",
            "defaultLanguage": "en",
            "prefixes": {"acme": NS},
        },
        "entities": VOCABULARY,
        "groups": [],
    }
    write(tmp_path, "varda.yaml", SETTINGS)
    write(tmp_path, "acme.digest.json", json.dumps(digest))
    return tmp_path


def write(root: pathlib.Path, file: str, text: str) -> None:
    (root / file).parent.mkdir(parents=True, exist_ok=True)
    (root / file).write_text(text, encoding="utf-8")


def dimension(root: pathlib.Path, name: str, rest: str) -> None:
    write(
        root,
        f"tables/{name.lower()}.yaml",
        f"dimension: {name}\ndescription: Something.\nscd_type: 1\n{rest}",
    )


def proposed(root: pathlib.Path) -> dict[str, str]:
    model = api.load(root)
    errors = api.check(model).errors
    assert not errors, errors
    return {
        s.where: s.means.removeprefix("means: ")
        for s in suggest.plan(model).found
    }


def test_a_part_of_a_key_identifies_nothing(root: pathlib.Path) -> None:
    lot = (
        "natural_key: [plant, lot_number, year]\n"
        "attributes: {plant: text(9), lot_number: text(9), year: integer}\n"
    )
    dimension(root, "Lot", lot)
    assert proposed(root) == {}


def test_a_key_of_one_column_does(root: pathlib.Path) -> None:
    """Also an alternate one, beside another of two columns."""
    spool = (
        "natural_key: code\n"
        "alternate_keys: {by_barcode: [barcode], by_place: [rack, slot]}\n"
        "attributes: {code: text(9), barcode: text(9), rack: text(9), "
        "slot: text(9)}\n"
    )
    dimension(root, "Spool", spool)
    assert proposed(root) == {
        "Spool.code": "dcterms:identifier",
        "Spool.barcode": "dcterms:identifier",
    }


def test_the_version_does_not_make_a_key_composite(
    root: pathlib.Path,
) -> None:
    spool = (
        "natural_key: code\n"
        "alternate_keys: {by_barcode: [barcode]}\n"
        "attributes: {code: text(9), barcode: text(9)}\n"
    )
    dimension(root, "Spool", spool)
    path = root / "tables" / "spool.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace("scd_type: 1", "scd_type: 2"), encoding="utf-8"
    )
    assert set(proposed(root)) == {"Spool.code", "Spool.barcode"}


@pytest.mark.parametrize(
    ("grain", "expected"),
    [
        ("[run_number]", {"Run.run_number": "dcterms:identifier"}),
        ("[run_number, step]", {}),
    ],
)
def test_a_facts_own_number_only_when_it_is_the_grain(
    root: pathlib.Path, grain: str, expected: dict[str, str]
) -> None:
    code = "natural_key: code\nattributes: {code: text(9)}\n"
    dimension(root, "Place", code)
    write(
        root,
        "tables/run.yaml",
        "fact: Run\ndescription: A run.\nfact_type: factless\n"
        f"grain: one row per run\ngrain_columns: {grain}\n"
        "degenerate_dimensions: {run_number: text(9), step: integer}\n"
        "dimensions: {place: Place}\n",
    )
    found = proposed(root)
    assert found.pop("Place.code") == "dcterms:identifier"
    assert found == expected


def test_a_yes_or_no_is_close_to_nothing(root: pathlib.Path) -> None:
    """Unless the vocabulary has a yes or no by that name."""
    lot = (
        "natural_key: code\n"
        "attributes:\n"
        "  code: text(9)\n"
        "  is_customer: boolean\n"
        "  has_weight: boolean\n"
        "  has_comment: boolean\n"
        "  is_scrapped: boolean\n"
        "  end_customer: text(9)\n"
        "  net_weight: decimal\n"
    )
    dimension(root, "Lot", lot)
    assert proposed(root) == {
        "Lot.code": "dcterms:identifier",
        "Lot.is_scrapped": "{close: acme:Scrapped}",
        "Lot.end_customer": "{close: acme:customer}",
        "Lot.net_weight": "{close: acme:Weight}",
    }


def test_a_title_says_what_a_short_name_leaves_out(
    root: pathlib.Path,
) -> None:
    wdg = (
        "title: Winding recipe\n"
        "natural_key: code\n"
        "attributes:\n"
        "  code: text(9)\n"
        "  tns: {type: decimal, title: Tension}\n"
        "  tns_max: {type: decimal, title: Maximum tension}\n"
        "  dia: {type: decimal, also_called: [Wire diameter]}\n"
        "  wgt: {type: decimal, title: Weight}\n"
    )
    dimension(root, "Wdg", wdg)
    found = proposed(root)
    del found["Wdg.code"]
    assert found == {
        "Wdg": "{close: acme:Recipe}",
        "Wdg.tns": "acme:tension",
        "Wdg.tns_max": "{close: acme:tension}",
        "Wdg.dia": "acme:wire-diameter",
        "Wdg.wgt": "acme:Weight",
    }
    why = {s.where: s.why for s in suggest.plan(api.load(root)).found}
    assert why["Wdg"] == "its title has the class's, recipe, and more: winding"
    assert why["Wdg.tns"] == "its title is the term's: tension"
    assert why["Wdg.dia"] == "its other name is the term's: wire diameter"


def test_the_name_goes_before_the_title(root: pathlib.Path) -> None:
    coil = (
        "title: Recipe\nnatural_key: code\n"
        "attributes: {code: text(9), tension: {type: decimal, "
        "title: Wire diameter}}\n"
    )
    dimension(root, "Coil", coil)
    found = proposed(root)
    assert found["Coil"] == "acme:Coil"
    assert found["Coil.tension"] == "acme:tension"


def test_the_settings_of_a_machine_are_no_machine(root: pathlib.Path) -> None:
    """Nor does what they refer to become what a machine uses."""
    code = "natural_key: code\nattributes: {code: text(9)}\n"
    dimension(root, "Tool", code)
    dimension(root, "MachineSettings", f"{code}dimensions: {{tool: Tool}}\n")
    dimension(root, "Machine", f"{code}dimensions: {{tool: Tool}}\n")
    found = proposed(root)
    assert found["Machine.tool_key"] == "acme:UsesTool"
    assert "MachineSettings" not in found
    assert "MachineSettings.tool_key" not in found
