"""Whole numbers above 2,147,483,647, and times with a time zone."""

from __future__ import annotations

import runpy
from typing import TYPE_CHECKING, Any

import duckdb
import pytest
import sqlalchemy as sa

from varda import analysis, api, gen_bindings, gen_sql, gen_sqlalchemy

if TYPE_CHECKING:
    import pathlib

FILES = {
    "varda.yaml": "name: mart\n",
    "tables/device.yaml": """\
dimension: Device
description: What sends events.
scd_type: 2
natural_key: serial
attributes:
  serial: text(20)
  device_key: {type: bigint}
  valid_from: {type: timestamptz}
  valid_to: {type: timestamptz}
""",
    "tables/event.yaml": """\
fact: Event
description: One message of a device.
fact_type: transaction
grain: one row per message
grain_columns: [message]
dimensions: {device: Device}
degenerate_dimensions:
  message: bigint
  sent_at: timestamptz
measures:
  bytes_sent:
    {type: bigint, unit: byte, additivity: additive, minimum: 0}
examples:
  - {message: 5000000001, device: A1, bytes_sent: 6000000000}
""",
}
#: Above what an `INTEGER` holds.
BIG = 5_000_000_000


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    """Make a mart with both types as key, version, column and measure."""
    for file, text in FILES.items():
        (tmp_path / file).parent.mkdir(exist_ok=True)
        (tmp_path / file).write_text(text, encoding="utf-8")
    return tmp_path


def test_both_are_types_of_a_column(root: pathlib.Path) -> None:
    """As a key, a version column, a plain column and a measure."""
    assert [i.message for i in api.check(api.load(root)).issues] == []


@pytest.mark.parametrize("keys", ["loader", "sequence"])
def test_a_number_above_the_integers_is_stored(
    root: pathlib.Path, keys: str
) -> None:
    """An `INTEGER` refuses it, in the key as well as in the measure."""
    ddl = gen_sql.generate(api.load(root), dialect_name="duckdb", keys=keys)
    assert ('CREATE SEQUENCE "mart"."dim_device' in ddl) == (keys == "sequence")
    with duckdb.connect() as database:
        database.execute(ddl)
        database.execute(
            "INSERT INTO mart.dim_device VALUES "
            "(?, 'A1', '2026-01-01 00:00+02', NULL, true)",
            [BIG],
        )
        database.execute(
            "INSERT INTO mart.fct_event VALUES "
            "(?, ?, '2026-03-01 12:00+01', ?)",
            [BIG, BIG + 1, BIG + 2],
        )
        found = database.execute(
            "SELECT device_key, bytes_sent, epoch(sent_at), epoch(valid_from) "
            "FROM mart.fct_event JOIN mart.dim_device USING (device_key)"
        ).fetchone()
    # 11:00 and 22:00 the day before, in UTC.
    assert found == (BIG, BIG + 2, 1772362800, 1767218400)


def test_a_reference_has_the_type_of_a_wide_key(root: pathlib.Path) -> None:
    """Nobody writes it twice, and DuckDB refuses two different ones."""
    event = api.load(root).table("Event")
    assert event is not None
    (key,) = event.foreign_keys
    assert (key.range, analysis.storage(key)) == ("bigint", "bigint")


@pytest.mark.parametrize("key", ["decimal(20,0)", "text(32)"])
def test_a_reference_has_the_size_of_its_key_too(
    root: pathlib.Path, key: str
) -> None:
    """DuckDB refuses a `DECIMAL(18,3)` that refers to a `DECIMAL(20,0)`."""
    file = root / "tables/device.yaml"
    text = file.read_text(encoding="utf-8")
    file.write_text(text.replace("bigint", f'"{key}"'), encoding="utf-8")
    model = api.load(root)
    with duckdb.connect() as database:
        database.execute(gen_sql.generate(model, dialect_name="duckdb"))
    device, event = model.table("Device"), model.table("Event")
    assert device is not None
    assert event is not None
    (one,), (other,) = device.surrogate_keys, event.foreign_keys
    assert analysis.type_params(one) == analysis.type_params(other) != ()


def test_the_module_has_both(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """With the argument that makes a time one with a zone."""
    path = tmp_path / "wide.py"
    path.write_text(gen_sqlalchemy.generate(api.load(root)), encoding="utf-8")
    tables: Any = runpy.run_path(str(path))
    event = tables["fct_event"]
    assert isinstance(event.c.device_key.type, sa.BigInteger)
    assert isinstance(event.c.bytes_sent.type, sa.BigInteger)
    assert event.c.sent_at.type.timezone is True
    assert tables["dim_device"].c.valid_from.type.timezone is True


def test_a_program_that_knows_neither_reads_what_they_are_kinds_of(
    root: pathlib.Path,
) -> None:
    """`bindings.json` keeps the few types that its readers know."""
    text = gen_bindings.generate(api.load(root))
    assert "bigint" not in text
    assert "timestamptz" not in text


@pytest.mark.parametrize(
    ("was", "now", "said"),
    [
        ("bytes_sent: 6000000000", "bytes_sent: 1.5", "is not a whole number"),
        ("message: bigint", "message: bigint(20)", "bigint takes no length"),
        ("minimum: 0", "minimum: few", "is not a number"),
        ("message: bigint", "message: bigints", "did you mean bigint?"),
    ],
)
def test_what_does_not_fit_is_said(
    root: pathlib.Path, was: str, now: str, said: str
) -> None:
    """The checks of a whole number hold for a wide one too."""
    file = root / "tables/event.yaml"
    text = file.read_text(encoding="utf-8")
    assert was in text
    file.write_text(text.replace(was, now), encoding="utf-8")
    found = [i.message for i in api.check(api.load(root)).issues]
    assert any(said in message for message in found), found
