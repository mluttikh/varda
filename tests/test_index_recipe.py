"""The indexes of a mart are the reader's own, and the page says how."""

from __future__ import annotations

import pathlib
import re
import sys
from typing import TYPE_CHECKING

import pytest
import sqlalchemy as sa

from varda import api
from varda.ext import Options

if TYPE_CHECKING:
    from collections.abc import Iterator

PAGE = pathlib.Path(__file__).parents[1] / "docs" / "getting-started.md"
CUSTOMER = """\
dimension: Customer
description: Who orders.
scd_type: 1
natural_key: customer_number
attributes: {customer_number: text(20), country: text(2)}
"""
LINE = """\
fact: OrderLine
description: A line of an order.
fact_type: factless
grain: one row per line of an order
grain_columns: [order_number]
dimensions: {customer: Customer}
degenerate_dimensions: {order_number: text(20)}
"""


@pytest.fixture
def recipe(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[str]:
    """Generate the module the page imports; give the two pieces of code."""
    (tmp_path / "tables").mkdir()
    for file, text in {
        "varda.yaml": "name: mart\n",
        "tables/customer.yaml": CUSTOMER,
        "tables/order_line.yaml": LINE,
    }.items():
        (tmp_path / file).write_text(text, encoding="utf-8")
    made = api.generate(api.load(tmp_path), Options(schema="")).artifacts
    (tmp_path / "mart.py").write_text(made["python/mart.py"], encoding="utf-8")
    monkeypatch.syspath_prepend(tmp_path)
    monkeypatch.delitem(sys.modules, "mart", raising=False)
    page = PAGE.read_text(encoding="utf-8")
    section = page.split("### Add indexes\n")[1].split("\n## ")[0]
    yield "\n".join(re.findall(r"```python.*\n([\s\S]*?)```", section))
    sys.modules.pop("mart", None)


def test_the_recipe_adds_indexes_to_tables_that_are_there(recipe: str) -> None:
    """And doing it again does nothing."""
    import mart  # type: ignore[import-not-found]  # noqa: PLC0415

    engine = sa.create_engine("sqlite://")
    mart.metadata.create_all(engine)
    for _ in range(2):
        sys.modules.pop("mart")
        exec(recipe, {"engine": engine})  # noqa: S102 — the page's own
    found = sa.inspect(engine)
    names = {
        i["name"]: i["column_names"]
        for t in ("fct_order_line", "dim_customer")
        for i in found.get_indexes(t)
    }
    assert names == {
        "ix_fct_order_line_customer_key": ["customer_key"],
        "ix_dim_customer_country": ["country"],
    }


def test_a_new_table_gets_them_at_once(recipe: str) -> None:
    exec(recipe.split("for index", maxsplit=1)[0], {})  # noqa: S102 — the page's own
    engine = sa.create_engine("sqlite://")
    sys.modules["mart"].metadata.create_all(engine)
    assert sa.inspect(engine).get_indexes("dim_customer")


def test_an_index_on_a_renamed_column_is_said(recipe: str) -> None:
    with pytest.raises(AttributeError, match="land"):
        exec(recipe.replace("c.country", "c.land"), {})  # noqa: S102
