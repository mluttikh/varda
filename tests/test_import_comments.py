"""An import of tables that varda commented, and of numbers in an order."""

from __future__ import annotations

import pathlib
import runpy
from typing import Any

import pytest
import sqlalchemy as sa
import yaml

from varda import analysis, api, gen_comments, gen_sqlalchemy
from varda.project import commented, from_sqlalchemy, importer

EXAMPLES = pathlib.Path(__file__).parents[1] / "examples"


def module(path: pathlib.Path, source: str) -> sa.MetaData:
    path.write_text(source, encoding="utf-8")
    found: sa.MetaData = runpy.run_path(str(path))["metadata"]
    return found


def again(
    metadata: sa.MetaData, root: pathlib.Path
) -> tuple[importer.Imported, pathlib.Path]:
    made = importer.project(from_sqlalchemy.read(metadata), "again")
    for path, text in made.files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return made, root


@pytest.mark.parametrize("example", ["retail", "snowflake"])
def test_the_comments_are_the_same_again(
    tmp_path: pathlib.Path, example: str
) -> None:
    """Import what varda commented, and generate: nothing is said twice."""
    model = api.load(EXAMPLES / example)
    source = gen_sqlalchemy.generate(model)
    _, root = again(module(tmp_path / "was.py", source), tmp_path / "again")
    now = api.load(root)
    assert set(gen_comments.comments(now)) == set(gen_comments.comments(model))


def test_what_varda_wrote_goes_back_to_its_field(
    tmp_path: pathlib.Path,
) -> None:
    source = gen_sqlalchemy.generate(api.load(EXAMPLES / "logistics"))
    made, root = again(module(tmp_path / "m.py", source), tmp_path / "again")

    def file(name: str) -> Any:
        return yaml.safe_load((root / name).read_text(encoding="utf-8"))

    stock = file("tables/inventory_snapshot.yaml")
    assert stock["grain"] == "one row per SKU per storage location per day"
    # What the term means is no field, so it stays.
    assert stock["description"].endswith(
        "Close to: Inventory (acme:inventory)."
    )
    codes = next(v for k, v in made.files.items() if "direction" in k)
    assert "IN: {title: Inbound shipment}" in codes
    assert any("Shipment (acme:shipment)" in one for one in made.left)
    assert any("comments that varda wrote" in one for one in made.changed)


NAMES = {"heat": "heat", "date_key": "date", "p": "parameter", "m": "mode"}


@pytest.mark.parametrize(
    ("text", "description", "fields"),
    [
        ("How hot", "How hot", {}),
        ("Do not sum the ratios.", "Do not sum the ratios.", {}),
        ("Unit: K. By hand.", "Unit: K. By hand.", {}),
        (
            "How hot. Unit: K. Do not sum.",
            "How hot.",
            {"unit": "K", "additivity": "non_additive"},
        ),
        (
            "Do not sum across date_key.",
            "",
            {"additivity": "semi_additive", "not_additive_over": "date"},
        ),
        (
            "Do not sum across other_key.",
            "Do not sum across other_key.",
            {},
        ),
        (
            (
                "It. What this number is differs per row: see p and m. Add up "
                "or compare only rows with the same p and m."
            ),
            "It.",
            {"means": {"from": ["parameter", "mode"]}},
        ),
        (
            (
                "It. Each row has its own unit, in p: add up or compare only "
                "rows with the same p."
            ),
            "It.",
            {"unit": {"from": "parameter"}},
        ),
    ],
)
def test_a_measure(text: str, description: str, fields: dict[str, Any]) -> None:
    assert commented.measure(text, NAMES) == (description, fields)


def test_what_to_take_instead_of_a_sum_is_read_back() -> None:
    """In the words of each choice, so another wording fails here."""
    for word in ("last", "first", "min", "max", "average"):
        said = next(
            said.format(over="Date")
            for chosen, said in analysis.INSTEAD.items()
            if str(chosen).lower() == word
        )
        _, found = commented.measure(
            f"Do not sum across date_key; {said}.", NAMES
        )
        assert found["aggregate"] == word


def test_codes_that_the_table_does_not_have_stay_in_the_text() -> None:
    text = "Kind. Codes: A = One; B = Two."
    assert commented.codes(text, {"A": None, "B": None}) == (
        "Kind.",
        {"A": "One", "B": "Two"},
        "",
    )
    assert commented.codes(text, {"A": None}) == (text, {}, "")


def test_a_number_that_only_orders_is_no_measure(
    tmp_path: pathlib.Path,
) -> None:
    metadata = sa.MetaData()
    whole = ["channel_index", "fit_order", "month", "stock_level", "days"]
    sa.Table(
        "fct_reading",
        metadata,
        sa.Column("reading_no", sa.Integer, primary_key=True),
        *(sa.Column(n, sa.Integer, nullable=False) for n in whole),
        # In euros, so an amount after all.
        sa.Column("position", sa.Numeric(18, 2), nullable=False),
    )
    made, root = again(metadata, tmp_path)
    said = yaml.safe_load(
        (root / "tables/reading.yaml").read_text(encoding="utf-8")
    )
    assert list(said["measures"]) == ["stock_level", "days", "position"]
    assert set(whole[:3]) < set(said["degenerate_dimensions"])
    assert any("channel_index, fit_order, month" in i for i in made.inferred)
