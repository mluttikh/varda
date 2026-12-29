"""A DuckDB file with the name of its schema, such as ``mart.duckdb``."""

from __future__ import annotations

import pathlib

import duckdb
import pytest

from varda import api, cli, gen_sql

EXAMPLE = pathlib.Path(__file__).parent.parent / "examples" / "retail"


def ddl(schema: str = "mart", dialect: str = "duckdb") -> str:
    return gen_sql.generate(api.load(EXAMPLE), schema, dialect)


@pytest.fixture
def mart(tmp_path: pathlib.Path) -> pathlib.Path:
    """Make the tables in ``mart.duckdb``, in the way that the page gives."""
    path = tmp_path / "mart.duckdb"
    with duckdb.connect() as database:
        database.execute(f"ATTACH '{path}' AS warehouse; USE warehouse")
        database.execute(ddl())
    return path


def test_duckdb_still_refuses_one_name_for_two_things(
    tmp_path: pathlib.Path,
) -> None:
    """If this fails, the notes about it can go."""
    with (
        duckdb.connect(str(tmp_path / "mart.duckdb")) as database,
        pytest.raises(duckdb.BinderException, match="Ambiguous"),
    ):
        database.execute(ddl())


def test_the_script_says_so_for_duckdb_only() -> None:
    """The error names a line of this file, so somebody looks here."""
    note = "-- Not for a database that is called mart too"
    assert note in ddl()
    assert note not in ddl(schema="")
    assert note not in ddl(dialect="postgres")


@pytest.mark.parametrize("name", ["mart.duckdb", "MART.db", "shop.duckdb"])
def test_the_commands_that_know_the_file_say_so(
    mart: pathlib.Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    """In any case, and only then."""
    # By way of another name, as some file systems don't tell the case.
    path = mart.rename(mart.with_name("moved")).rename(mart.with_name(name))
    out = str(path.parent / "again")
    assert cli.main(["import", "duckdb", str(path), "--out", out]) == 0
    imported = capsys.readouterr().out
    assert cli.main(["compare", str(path), str(EXAMPLE)]) == 0
    compared = capsys.readouterr().out
    clash = path.stem.casefold() == "mart"
    assert ("can't tell them apart" in imported) == clash
    assert ("can't tell them apart" in compared) == clash
