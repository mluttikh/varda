"""What a type says for every measure, and what a folder can't say."""

from __future__ import annotations

import pathlib
import re

import pytest
import yaml

from varda import api

PAGE = pathlib.Path(__file__).parents[1] / "docs" / "concepts.md"
CUSTOMER = """\
dimension: Customer
description: Who orders.
scd_type: 1
natural_key: number
attributes: {number: text(20), credit_limit: money}
"""
SALE = """\
fact: Sale
description: A sale.
fact_type: transaction
grain: one row per order
grain_columns: [number]
dimensions: {customer: Customer}
degenerate_dimensions: {number: text(20)}
measures:
  net_amount: money
  price: unit_price
  deposit: {type: money, additivity: non_additive}
"""


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    """Make a mart with the types that the page has."""
    page = PAGE.read_text(encoding="utf-8")
    (types,) = [
        x
        for x in re.findall(r"```yaml\n(types:[\s\S]*?)```", page)
        if "additivity" in x
    ]
    write(tmp_path, "varda.yaml", f"name: mart\n{types}")
    write(tmp_path, "tables/sales/customer.yaml", CUSTOMER)
    write(tmp_path, "tables/sales/sale.yaml", SALE)
    return tmp_path


def write(root: pathlib.Path, file: str, text: str) -> None:
    (root / file).parent.mkdir(parents=True, exist_ok=True)
    (root / file).write_text(text, encoding="utf-8")


def found(root: pathlib.Path) -> list[str]:
    return [i.message for i in api.check(api.load(root)).issues]


def test_a_type_says_the_additivity(root: pathlib.Path) -> None:
    """And a measure can still say otherwise."""
    assert not found(root)
    sale = api.load(root).table("Sale")
    assert sale is not None
    assert {c.name: str(c.additivity) for c in sale.measures} == {
        "net_amount": "ADDITIVE",
        "price": "NON_ADDITIVE",
        "deposit": "NON_ADDITIVE",
    }


@pytest.mark.parametrize("word", ["additive", "semi_additive", "aditive"])
def test_the_opposite_is_not_proposed(root: pathlib.Path, word: str) -> None:
    write(
        root,
        "tables/sales/sale.yaml",
        SALE.replace("grain:", f"default_additivity: {word}\ngrain:", 1),
    )
    (said,) = found(root)
    assert "only non_additive can be a default" in said
    assert "types:" in said
    assert "did you mean" not in said


def test_a_misspelled_default_is_still_guessed(root: pathlib.Path) -> None:
    write(
        root,
        "tables/sales/sale.yaml",
        SALE.replace("grain:", "default_additivity: nonadditive\ngrain:", 1),
    )
    assert any("did you mean non_additive?" in x for x in found(root))


@pytest.mark.parametrize("file", ["varda.yaml", "tables/sales/_folder.yaml"])
@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("default_additivity", "non_additive", "under types: in varda.yaml"),
        ("additivity", "additive", "under types: in varda.yaml"),
        ("fact_type", "transaction", "say fact_type in each table"),
        ("scd_type", 1, "say scd_type in each table"),
    ],
)
def test_a_default_says_where_it_belongs(
    root: pathlib.Path, file: str, name: str, value: object, expected: str
) -> None:
    path = root / file
    before = path.read_text(encoding="utf-8") if path.exists() else ""
    more = yaml.safe_dump({"defaults": {name: value}})
    write(root, file, f"{before}{more}")
    (said,) = found(root)
    assert said.startswith("defaults are for your own metadata only")
    assert expected in said


def test_an_unknown_default_is_said_as_before(root: pathlib.Path) -> None:
    write(root, "tables/sales/_folder.yaml", "defaults: {owner: {a: b}}\n")
    assert found(root) == ["there is no field owner of your own"]
