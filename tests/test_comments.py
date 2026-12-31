"""One text for the comment of a table or column, wherever it is set."""

from __future__ import annotations

import importlib.util
import pathlib
from typing import TYPE_CHECKING

import pytest

from varda import api, gen_comments, gen_sql, gen_sqlalchemy
from varda.ext import Options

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


def test_a_comment_can_be_the_description_to_the_letter(
    tmp_path: pathlib.Path,
) -> None:
    """Of a database that has them already, no comment differs."""
    (tmp_path / "tables").mkdir()
    for file, text in {
        "varda.yaml": "name: mart\noptions: {comments: description}\n",
        "tables/date.yaml": "dimension: Date\ndescription: The days\n"
        "scd_type: 0\nnatural_key: day\nattributes: {day: date}\n",
        "tables/reading.yaml": "fact: Reading\ndescription: What it's read\n"
        "fact_type: transaction\ngrain: one row per day\n"
        "grain_columns: [date]\ndimensions: {date: Date}\n"
        "measures:\n  heat: {type: double, unit: K, "
        "additivity: non_additive, description: How hot}\n",
    }.items():
        (tmp_path / file).write_text(text, encoding="utf-8")
    model = api.load(tmp_path)
    assert model.registry.options.comments == "description"
    made = api.generate(model, model.registry.options).artifacts
    said = {
        ("dim_date", None): "The days",
        ("fct_reading", None): "What it's read",
        ("fct_reading", "heat"): "How hot",
    }
    assert held(module(tmp_path / "made.py", made["python/mart.py"])) == said
    script = made["sql/comments.sql"]
    assert script.count("COMMENT ON") == len(said)
    compared = made["sql/binding_assertions.sql"]
    for text in said.values():
        assert gen_sql.literal(text) in script
        assert gen_sql.literal(text) in compared
    for other in ("Do not sum", "Unit: K", "Joins mart"):
        assert other not in script + compared
    # Who reads the module still finds what the comment no longer says.
    assert "NON_ADDITIVE" in made["python/mart.py"]
    full = api.generate(model, Options()).artifacts["sql/comments.sql"]
    assert "'How hot. Unit: K. Do not sum.'" in full


@pytest.mark.parametrize(
    "name", ["comments", "sqlalchemy", "binding_assertions"]
)
def test_an_unknown_mode_is_refused(name: str) -> None:
    model = api.load(EXAMPLES / "retail")
    with pytest.raises(api.GeneratorFailedError, match="full, description"):
        api.generate(model, Options(comments="none"), only=[name])
