"""A code list that is stored in another way than the project's others."""

from __future__ import annotations

import runpy
from typing import TYPE_CHECKING, Any

import duckdb
import pytest
import sqlalchemy as sa
import yaml
from sqlalchemy.dialects.postgresql.base import PGDialect

from varda import api, gen_sql, gen_sqlalchemy
from varda.ext import Options
from varda.project import changes, compared, from_duckdb, importer, reader

if TYPE_CHECKING:
    import pathlib

OLD = """
CREATE SCHEMA mart;
CREATE TYPE mart.channel AS ENUM ('WEB', 'SHOP');
CREATE TYPE mart.state AS ENUM ('NEW', 'OLD');
CREATE TABLE mart.dim_item (
    item_key INTEGER PRIMARY KEY,
    code VARCHAR NOT NULL UNIQUE,
    kind VARCHAR NOT NULL CHECK (kind IN ('A', 'B')),
    channel mart.channel NOT NULL,
    state mart.state NOT NULL
);
"""
FILES = {
    "varda.yaml": "name: mart\n",
    "tables/item.yaml": """\
dimension: Item
description: What is sold.
scd_type: 1
natural_key: code
attributes:
  code: text
  kind: {type: Kind, required: true}
  channel: {type: Channel, required: true}
  state: {type: State, required: true}
""",
    "codes/kind.yaml": "codes: Kind\nvalues: {A: One, B: Two}\n",
    "codes/channel.yaml": "codes: Channel\nvalues: {WEB: Web, SHOP: Shop}\n",
    "codes/state.yaml": "codes: State\nvalues: {NEW: New, OLD: Old}\n",
}


@pytest.fixture
def old(tmp_path: pathlib.Path) -> str:
    path = str(tmp_path / "old.duckdb")
    with duckdb.connect(path) as made:
        made.execute(OLD)
    return path


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    for file, text in FILES.items():
        write(tmp_path / "m" / file, text)
    return tmp_path / "m"


def write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def store(root: pathlib.Path, **lists: str) -> None:
    """Say of some lists how they are stored."""
    for name, storage in lists.items():
        path = root / f"codes/{name}.yaml"
        write(path, f"{FILES[f'codes/{name}.yaml']}storage: {storage}\n")


BOTH: list[tuple[str, dict[str, str]]] = [
    ("native", {"kind": "text"}),
    ("check", {"channel": "enum", "state": "enum"}),
]


@pytest.mark.parametrize(("enums", "lists"), BOTH)
def test_a_database_with_both_does_not_differ(
    root: pathlib.Path, old: str, enums: str, lists: dict[str, str]
) -> None:
    options = Options(enums=enums)
    before = compared.compare(api.load(root), options, old).differs
    word = next(iter(lists.values()))
    assert len(before["dim_item"]) == len(lists)
    for line, name in zip(before["dim_item"], sorted(lists), strict=True):
        assert line.endswith(
            f"; or set storage: {word} in the code list {name.title()}"
        )
    store(root, **lists)
    model = api.load(root)
    assert not api.check(model).errors
    assert not compared.compare(model, options, old).differs


@pytest.mark.parametrize(("enums", "lists"), BOTH)
def test_every_file_goes_by_it(
    root: pathlib.Path,
    tmp_path: pathlib.Path,
    enums: str,
    lists: dict[str, str],
) -> None:
    store(root, **lists)
    model = api.load(root)
    sql = gen_sql.generate(model, enums=enums)
    assert sql.count("CREATE TYPE") == 2
    assert """CHECK ("kind" IN ( 'A', 'B'))""" in " ".join(sql.split())
    named = ", ".join(sorted(n.title() for n in lists))
    assert f"-- Enums: {enums}\n-- Stored in another way: {named}\n" in sql

    write(tmp_path / "mart.py", gen_sqlalchemy.generate(model, enums=enums))
    made: sa.MetaData = runpy.run_path(str(tmp_path / "mart.py"))["metadata"]
    table = made.tables["mart.dim_item"]
    typed = {c.name for c in table.columns if isinstance(c.type, sa.Enum)}
    assert typed == {"channel", "state"}
    # Of the three CHECKs, PostgreSQL gets the one of the text column.
    asked = sa.schema.CreateTable(table)
    ddl = str(asked.compile(dialect=PGDialect()))  # type: ignore[no-untyped-call]
    assert ddl.count("CHECK") == 1
    assert "'A', 'B'" in ddl


def test_a_database_without_such_types_stores_text(root: pathlib.Path) -> None:
    plain = gen_sql.generate(api.load(root), dialect_name="snowflake")
    store(root, channel="enum")
    sql = gen_sql.generate(api.load(root), dialect_name="snowflake")
    note = "-- snowflake has no enum type: code lists are as under check.\n"
    assert sql.replace(note, "") == plain


def test_a_list_that_says_what_the_project_says_changes_nothing(
    root: pathlib.Path,
) -> None:
    before = gen_sql.generate(api.load(root))
    store(root, kind="text", channel="text")
    assert gen_sql.generate(api.load(root)) == before


@pytest.mark.parametrize(
    ("more", "enums", "expected"),
    [
        ("", "native", {"kind": "text"}),
        (
            (
                "ALTER TABLE mart.dim_item ADD COLUMN size VARCHAR;"
                "CREATE TABLE mart.dim_other (other_key INTEGER PRIMARY KEY,"
                " a VARCHAR CHECK (a IN ('X', 'Y')),"
                " b VARCHAR CHECK (b IN ('X', 'Z')));"
            ),
            None,
            {"channel": "enum", "state": "enum"},
        ),
    ],
)
def test_an_import_says_it_where_there_are_fewest(
    old: str, more: str, enums: str | None, expected: dict[str, str]
) -> None:
    with duckdb.connect(old) as made:
        made.execute(more)
    found = importer.project(from_duckdb.read(old), "m")
    files: dict[str, Any] = {
        path: yaml.safe_load(text) for path, text in found.files.items()
    }
    assert files["varda.yaml"]["options"].get("enums") == enums
    said = {
        path.removeprefix("codes/").removesuffix(".yaml"): data["storage"]
        for path, data in files.items()
        if "storage" in data
    }
    assert said == expected
    assert not found.changed


def test_another_way_is_refused(root: pathlib.Path) -> None:
    store(root, kind="varchar")
    [issue] = api.check(api.load(root)).errors
    assert "storage" in str(issue)


def test_another_name_for_a_list_that_is_text_renames_no_type(
    root: pathlib.Path,
) -> None:
    for storage, expected in {"text": [], "enum": [("kind", "sort")]}.items():
        store(root, kind=storage)
        change = changes.rename(
            reader.load(root), "codes/kind.yaml", "Sort", ""
        )
        assert change.physical == expected
