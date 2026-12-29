"""A `variant`: what JSON holds, which DuckDB stores in parts."""

from __future__ import annotations

import runpy
import types
from typing import TYPE_CHECKING, Any

import duckdb
import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from varda import api, gen_assertions, gen_sql, gen_sqlalchemy
from varda.project import from_duckdb, from_sqlalchemy

if TYPE_CHECKING:
    import pathlib

    from varda.snapshot import Model

DEVICE = """\
dimension: Device
description: What sends events.
scd_type: 1
natural_key: serial
attributes:
  serial: text(20)
  settings: {type: variant, required: true}
"""


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    """Make a mart with a variant in a dimension."""
    (tmp_path / "tables").mkdir()
    (tmp_path / "varda.yaml").write_text("name: mart\n", encoding="utf-8")
    (tmp_path / "tables/device.yaml").write_text(DEVICE, encoding="utf-8")
    return tmp_path


@pytest.fixture
def model(root: pathlib.Path) -> Model:
    """Read it, without a finding."""
    found = api.load(root)
    assert not api.check(found).issues
    return found


def built(model: Model, path: pathlib.Path) -> Any:
    """Import the SQLAlchemy module of a model."""
    path.write_text(gen_sqlalchemy.generate(model, schema=""), encoding="utf-8")
    return types.SimpleNamespace(**runpy.run_path(str(path)))


@pytest.mark.parametrize(
    ("dialect", "name"),
    [
        ("postgres", "JSONB"),
        ("duckdb", "VARIANT"),
        ("snowflake", "VARIANT"),
        ("sqlserver", "NVARCHAR(MAX)"),
    ],
)
def test_each_dialect_has_its_own_name_for_it(
    model: Model, dialect: str, name: str
) -> None:
    """PostgreSQL has no `VARIANT`, and its `JSONB` is stored in parts too."""
    ddl = gen_sql.generate(model, dialect_name=dialect)
    assert f'"settings" {name} NOT NULL' in ddl


def test_json_that_is_still_a_text_is_found(model: Model) -> None:
    """DuckDB takes it without a word, and then finds no part in it."""
    script = gen_assertions.generate(model, dialect_name="duckdb")
    [query] = [q for q in script.split("\n\n") if "variant_typeof" in q]
    with duckdb.connect() as database:
        database.execute(gen_sql.generate(model, dialect_name="duckdb"))
        database.execute(
            "INSERT INTO mart.dim_device VALUES "
            """(1, 'A', '{"a": 5}'::JSON::VARIANT), (2, 'B', 'plain'), """
            "(3, 'C', {'a': 6}), (4, 'D', 7)"
        )
        assert database.execute(query).fetchall() == []
        assert database.execute(
            "SELECT settings.a::INTEGER FROM mart.dim_device "
            "WHERE device_key = 1"
        ).fetchall() == [(5,)]
        database.execute(
            "INSERT INTO mart.dim_device VALUES "
            """(5, 'E', '{"a": 5}'), (6, 'F', ' [1]')"""
        )
        assert database.execute(query).fetchall() == [(2,)]
    other = gen_assertions.generate(model, dialect_name="postgres")
    assert "variant_typeof" not in other


def test_sqlalchemy_stores_the_parts_and_reads_them_back(
    model: Model, tmp_path: pathlib.Path
) -> None:
    """With `sa.JSON` alone the text went in, and a `dict` failed to load."""
    module = built(model, tmp_path / "made.py")
    table = module.dim_device
    engine = sa.create_engine("duckdb://", poolclass=sa.pool.StaticPool)
    with engine.begin() as database:
        module.metadata.create_all(database)
        database.execute(
            table.insert(),
            [{"device_key": 1, "serial": "A", "settings": {"a": [5, None]}}],
        )
        database.exec_driver_sql(
            "INSERT INTO dim_device (device_key, serial, settings) "
            "VALUES (9, 'B', {'a': 6})"
        )
        kinds = database.exec_driver_sql(
            "SELECT variant_typeof(settings) FROM dim_device ORDER BY serial"
        ).fetchall()
        assert [kind for (kind,) in kinds] == ["OBJECT(a)", "OBJECT(a)"]
        found = database.execute(
            sa.select(table.c.settings).order_by(table.c.serial)
        ).fetchall()
        assert [one.settings for one in found] == [{"a": [5, None]}, {"a": 6}]
    with (
        pytest.raises(sa.exc.DBAPIError, match="NOT NULL"),
        engine.begin() as database,
    ):
        database.execute(
            table.insert(), [{"device_key": 2, "serial": "C", "settings": None}]
        )


def test_both_imports_keep_it(model: Model, tmp_path: pathlib.Path) -> None:
    """A `JSONB` is one, and so is the type that varda's own module has."""
    path = tmp_path / "mart.duckdb"
    with duckdb.connect() as database:
        # Any DuckDB from 1.5 on can make this file.
        database.execute(f"ATTACH '{path}' AS m (STORAGE_VERSION 'v1.5.0')")
        database.execute("CREATE TABLE m.dim_a (a VARIANT, b JSON)")
    [found] = from_duckdb.read(str(path)).tables
    assert [one.kind for one in found.columns.values()] == ["variant", "json"]

    metadata = built(model, tmp_path / "made.py").metadata
    sa.Table(
        "dim_a",
        metadata,
        sa.Column("a", postgresql.JSONB),
        sa.Column("b", sa.JSON),
    )
    kinds = {
        (table.name, one.name): (one.kind, one.lost)
        for table in from_sqlalchemy.read(metadata).tables
        for one in table.columns.values()
    }
    assert kinds["dim_device", "settings"] == ("variant", "")
    assert kinds["dim_a", "a"] == ("variant", "")
    assert kinds["dim_a", "b"] == ("json", "")


def test_a_module_without_one_brings_no_type(root: pathlib.Path) -> None:
    """The type names engines, which the module otherwise doesn't."""
    path = root / "tables/device.yaml"
    path.write_text(DEVICE.replace("variant", "json"), encoding="utf-8")
    module = gen_sqlalchemy.generate(api.load(root))
    assert "Variant" not in module
    assert "compiles" not in module


def test_a_variant_is_no_key(root: pathlib.Path) -> None:
    """DuckDB refuses the whole script otherwise."""
    path = root / "tables/device.yaml"
    path.write_text(DEVICE.replace("text(20)", "variant"), encoding="utf-8")
    found = [i for i in api.check(api.load(root)).issues if i.code == "V808"]
    assert found
    assert "a variant and part of a key" in found[0].message
