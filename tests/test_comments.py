"""One text for the comment of a table or column, wherever it is set."""

from __future__ import annotations

import importlib.util
import pathlib
from typing import TYPE_CHECKING

import pytest

from varda import api, gen_comments, gen_sqlalchemy

if TYPE_CHECKING:
    import sqlalchemy as sa

EXAMPLES = pathlib.Path(__file__).parents[1] / "examples"


def module(path: pathlib.Path, source: str) -> sa.MetaData:
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("made", path)
    assert spec is not None
    assert spec.loader is not None
    made = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(made)
    found: sa.MetaData = made.metadata
    return found


def held(metadata: sa.MetaData) -> dict[tuple[str, str | None], str]:
    """List every comment ``create_all`` would set."""
    out: dict[tuple[str, str | None], str] = {}
    for table in metadata.tables.values():
        if table.comment:
            out[table.name, None] = table.comment
        for column in table.columns:
            if column.comment:
                out[table.name, column.name] = column.comment
    return out


@pytest.mark.parametrize("schema", ["mart", "", "core.main"])
@pytest.mark.parametrize("example", ["logistics", "retail"])
def test_the_module_and_the_script_say_the_same(
    tmp_path: pathlib.Path, example: str, schema: str
) -> None:
    model = api.load(EXAMPLES / example)
    source = gen_sqlalchemy.generate(model, schema)
    said = gen_comments.comments(model, schema=schema)
    assert held(module(tmp_path / "made.py", source)) == {
        (table, column): text for table, column, text in said
    }


def test_the_comment_says_what_it_means_and_joins(
    tmp_path: pathlib.Path,
) -> None:
    model = api.load(EXAMPLES / "logistics")
    source = gen_sqlalchemy.generate(model)
    found = held(module(tmp_path / "made.py", source))
    said = found["fct_shipment", "carrier_key"]
    assert said.startswith("Is has carrier (acmeo:hasCarrier): ")
    assert said.endswith(
        "Joins mart.dim_carrier on carrier_key, many rows to one."
    )


def test_a_comment_is_not_cut_for_one_engine(tmp_path: pathlib.Path) -> None:
    (tmp_path / "tables").mkdir()
    long = "word " * 1000
    for file, text in {
        "varda.yaml": "name: mart\noptions: {dialect: sqlserver}\n",
        "tables/buyer.yaml": f"dimension: Buyer\ndescription: {long}\n"
        "scd_type: 1\nnatural_key: number\n"
        "attributes: {number: text(20)}\n",
    }.items():
        (tmp_path / file).write_text(text, encoding="utf-8")
    source = gen_sqlalchemy.generate(api.load(tmp_path))
    found = held(module(tmp_path / "made.py", source))
    assert found["dim_buyer", None] == f"{long.strip()}."
