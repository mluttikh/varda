"""A column of JSON: in every dialect, and never a key."""

from __future__ import annotations

import runpy
from typing import TYPE_CHECKING, Any

import duckdb
import pytest
import sqlalchemy as sa

from varda import api, gen_sql, gen_sqlalchemy

if TYPE_CHECKING:
    import pathlib

DEVICE = """\
dimension: Device
description: What sends events.
scd_type: 1
natural_key: serial
attributes:
  serial: text(20)
  settings: json
"""
EVENT = """\
fact: Event
description: One message of a device.
fact_type: transaction
grain: one row per message
grain_columns: [message]
dimensions: {device: Device}
degenerate_dimensions: {message: integer, payload: json}
measures:
  size: {type: integer, unit: byte, additivity: additive}
"""


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    """Make a mart with JSON in a dimension and in a fact."""
    (tmp_path / "tables").mkdir()
    for file, text in {
        "varda.yaml": "name: mart\n",
        "tables/device.yaml": DEVICE,
        "tables/event.yaml": EVENT,
    }.items():
        (tmp_path / file).write_text(text, encoding="utf-8")
    return tmp_path


def test_json_is_a_type(root: pathlib.Path) -> None:
    """And DuckDB reads what is in it."""
    model = api.load(root)
    assert not api.check(model).issues
    with duckdb.connect() as database:
        database.execute(gen_sql.generate(model, dialect_name="duckdb"))
        database.execute(
            """INSERT INTO mart.dim_device VALUES (1, 'A', '{"a": 5}')"""
        )
        found = database.execute(
            "SELECT settings->>'$.a' FROM mart.dim_device"
        ).fetchone()
    assert found == ("5",)


@pytest.mark.parametrize(
    ("dialect", "name"),
    [
        ("postgres", "JSON"),
        ("duckdb", "JSON"),
        ("snowflake", "VARIANT"),
        ("sqlserver", "NVARCHAR(MAX)"),
    ],
)
def test_each_dialect_has_its_own_name_for_it(
    root: pathlib.Path, dialect: str, name: str
) -> None:
    """SQL Server got a type called `JSON` in 2025 only."""
    ddl = gen_sql.generate(api.load(root), dialect_name=dialect)
    assert f'"settings" {name}' in ddl


def test_none_is_no_value_and_not_the_text_null(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """SQLAlchemy writes `null` otherwise, and `NOT NULL` lets it in."""
    path = tmp_path / "mart.py"
    path.write_text(gen_sqlalchemy.generate(api.load(root)), encoding="utf-8")
    tables: Any = runpy.run_path(str(path))
    kind = tables["dim_device"].c.settings.type
    assert isinstance(kind, sa.JSON)
    assert kind.none_as_null


KEY, LEVEL, MEASURE = "part of a key", "a level of a hierarchy", "a measure"

DRILL = "hierarchies: {a: settings > serial}\n"


@pytest.mark.parametrize(
    ("file", "was", "now", "said"),
    [
        ("device", "serial: text(20)", "serial: json", KEY),
        ("device", "  serial:", "  device_key: json\n  serial:", KEY),
        ("device", "attributes:", DRILL + "attributes:", LEVEL),
        ("event", "message: integer", "message: json", KEY),
        ("event", "size: {type: integer", "size: {type: json", MEASURE),
        ("event", "measures:", "alternate_keys: {a: [payload]}\nmeasures:",
         KEY),
    ],
)  # fmt: skip
def test_json_is_no_key_level_or_measure(
    root: pathlib.Path, file: str, was: str, now: str, said: str
) -> None:
    """One value is written in many ways, so two of them can't be compared."""
    path = root / f"tables/{file}.yaml"
    text = path.read_text(encoding="utf-8")
    assert was in text
    path.write_text(text.replace(was, now, 1), encoding="utf-8")
    found = [i for i in api.check(api.load(root)).issues if i.code == "V808"]
    assert found
    assert all(said in issue.message for issue in found)


def test_duckdb_takes_one_value_as_two_keys() -> None:
    """If this fails, look at `V808` again."""
    with duckdb.connect() as database:
        database.execute("CREATE TABLE t (j JSON UNIQUE)")
        database.execute("""INSERT INTO t VALUES ('{"a": 1}'), ('{"a":1}')""")
        assert database.execute("SELECT count(*) FROM t").fetchone() == (2,)
