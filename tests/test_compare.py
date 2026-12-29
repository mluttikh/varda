"""``varda compare``: where a DuckDB database differs from the model."""

from __future__ import annotations

import pathlib
from typing import Any

import duckdb
import pytest

from varda import api, cli, gen_sql
from varda.ext import Options
from varda.project import compared, from_duckdb, importer
from varda.project.found import ImportFailedError

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"

FILES = {
    "varda.yaml": "name: mart\n",
    "tables/store.yaml": """\
dimension: Store
description: Where we sell.
scd_type: 1
natural_key: number
attributes:
  number: text(20)
  size: {type: integer, minimum: 1, maximum: 9}
  kind: Kind
  notes: {type: text, required: false}
""",
    "tables/sale.yaml": """\
fact: Sale
description: A sale.
fact_type: transaction
grain: one row per receipt
grain_columns: [receipt]
dimensions: {store: Store}
degenerate_dimensions: {receipt: bigint}
measures:
  amount: {type: "decimal(18,2)", unit: EUR, additivity: additive}
""",
    "codes/kind.yaml": "codes: Kind\nvalues: {SHOP: , KIOSK: }\n",
}

#: What the model makes, written by hand and in another order.
SAME = """
CREATE SCHEMA mart;
CREATE TABLE mart.DIM_STORE (
    kind VARCHAR CHECK (kind IN ('KIOSK', 'SHOP')),
    notes VARCHAR,
    size INTEGER CHECK (size >= 1) CHECK (size <= 9),
    number VARCHAR NOT NULL UNIQUE,
    store_key INTEGER PRIMARY KEY
);
CREATE TABLE mart.fct_sale (
    receipt BIGINT PRIMARY KEY,
    store_key INTEGER NOT NULL REFERENCES mart.dim_store (STORE_KEY),
    amount DECIMAL(18, 2) NOT NULL
);
"""


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    """Make a mart with a constraint of each kind."""
    root = tmp_path / "project"
    for file, text in FILES.items():
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text(text, encoding="utf-8")
    assert not api.check(api.load(root)).errors
    return root


def differences(
    root: pathlib.Path, sql: str, **options: Any
) -> compared.Comparison:
    """Compare a project with the database that a script makes."""
    path = root.parent / "there.duckdb"
    path.unlink(missing_ok=True)
    with duckdb.connect(str(path)) as made:
        made.execute(sql)
    return compared.compare(api.load(root), Options(**options), str(path))


@pytest.mark.parametrize("level", gen_sql.LEVELS)
@pytest.mark.parametrize("enums", gen_sql.ENUM_MODES)
@pytest.mark.parametrize("keys", ["loader", "sequence"])
@pytest.mark.parametrize("example", ["retail", "logistics", "snowflake"])
def test_what_varda_makes_does_not_differ(
    tmp_path: pathlib.Path, example: str, keys: str, enums: str, level: str
) -> None:
    """Under every option, or each run would report the same false alarm."""
    root = EXAMPLES / example
    path = tmp_path / "made.duckdb"
    with duckdb.connect(str(path)) as made:
        made.execute(
            gen_sql.generate(
                api.load(root), "mart", "duckdb", level, keys=keys, enums=enums
            )
        )
    options = Options(constraints=level, enums=enums, surrogate_keys=keys)
    found = compared.compare(api.load(root), options, str(path))
    assert (found.differs, found.remarks, found.apart) == ({}, [], [])
    assert found.both


def test_the_same_tables_written_another_way_do_not_differ(
    root: pathlib.Path,
) -> None:
    """Case, order, two bounds for one, and a fact's key as primary key."""
    found = differences(root, SAME)
    assert (found.differs, found.remarks, found.apart) == ({}, [], [])


@pytest.mark.parametrize(
    ("was", "now", "table", "said"),
    [
        ("amount DECIMAL(18, 2)", "amount DOUBLE", "fct_sale",
         "amount is DOUBLE, and DECIMAL(18,2) in the model"),
        ("receipt BIGINT", "receipt INTEGER", "fct_sale",
         "receipt is INTEGER, and BIGINT in the model"),
        ("notes VARCHAR,", "remarks VARCHAR,", "dim_store",
         "has no column: notes"),
        ("notes VARCHAR,", "remarks VARCHAR,", "dim_store",
         "has a column that the model doesn't: remarks"),
        ("amount DECIMAL(18, 2) NOT NULL", "amount DECIMAL(18, 2)",
         "fct_sale", "allows null, and the model doesn't, in: amount"),
        ("notes VARCHAR,", "notes VARCHAR NOT NULL,", "dim_store",
         "refuses null, and the model doesn't, in: notes"),
        ("NOT NULL UNIQUE", "NOT NULL", "dim_store",
         "doesn't keep unique: (number)"),
        ("notes VARCHAR,", "notes VARCHAR UNIQUE,", "dim_store",
         "keeps unique what the model doesn't: (notes)"),
        (" REFERENCES mart.dim_store (STORE_KEY)", "", "fct_sale",
         "has no foreign key: store_key to dim_store.store_key"),
        ("'KIOSK', 'SHOP'", "'SHOP', 'WEB'", "dim_store",
         "kind: its CHECK doesn't allow: KIOSK"),
        ("'KIOSK', 'SHOP'", "'SHOP', 'KIOSK', 'WEB'", "dim_store",
         "kind: its CHECK allows what the model doesn't: WEB"),
        (" CHECK (kind IN ('KIOSK', 'SHOP'))", "", "dim_store",
         "kind: no CHECK holds its codes"),
        ("size <= 9", "size <= 8", "dim_store",
         "size: the maximum is 8, and 9 in the model"),
        (" CHECK (size >= 1)", "", "dim_store",
         "size: the minimum is not there, and 1 in the model"),
    ],
)  # fmt: skip
def test_each_difference_is_named(
    root: pathlib.Path, was: str, now: str, table: str, said: str
) -> None:
    """One at a time, on a database that has no other."""
    assert was in SAME
    found = differences(root, SAME.replace(was, now)).differs
    assert said in found[table]
    assert set(found) == {table}


def test_a_column_that_is_not_there_is_said_once(root: pathlib.Path) -> None:
    """And not once more for its key and for its reference."""
    other = "\n".join(
        line
        for line in SAME.replace("number VARCHAR", "code VARCHAR").split("\n")
        if "REFERENCES" not in line
    )
    found = differences(root, other).differs
    assert found["fct_sale"] == ["has no column: store_key"]
    assert "doesn't keep unique: (number)" not in found["dim_store"]


def test_a_weaker_level_compares_what_the_database_holds(
    root: pathlib.Path,
) -> None:
    """Under `none` the load holds the keys, and `assertions.sql` asks."""
    bare = (
        "CREATE SCHEMA mart; CREATE TABLE mart.dim_store (store_key INTEGER "
        "NOT NULL, number VARCHAR NOT NULL, size INTEGER, kind VARCHAR, notes "
        "VARCHAR); CREATE TABLE mart.fct_sale (store_key INTEGER NOT NULL, "
        "receipt BIGINT NOT NULL, amount DECIMAL(18, 2) NOT NULL)"
    )
    assert "fct_sale" not in differences(root, bare, constraints="none").differs
    asserted = differences(root, bare, constraints="asserted").differs
    assert "doesn't keep unique: (store_key)" in asserted["dim_store"]
    assert "fct_sale" not in asserted
    assert "fct_sale" in differences(root, bare).differs


def test_who_numbers_a_key_is_compared(root: pathlib.Path) -> None:
    """A load that gives no key needs a database that does."""
    numbered = SAME.replace(
        "CREATE SCHEMA mart;", "CREATE SCHEMA mart; CREATE SEQUENCE mart.s;"
    ).replace("PRIMARY KEY\n", "PRIMARY KEY DEFAULT nextval('mart.s')\n", 1)
    assert "nextval" in numbered
    (line,) = differences(root, numbered).differs["dim_store"]
    assert "surrogate-keys: sequence" in line
    sequence = differences(root, SAME, surrogate_keys="sequence").differs
    assert (
        "doesn't number store_key, and the model does"
        in (sequence["dim_store"])
    )


def test_what_a_table_file_cannot_say_is_no_difference(
    root: pathlib.Path,
) -> None:
    """Nobody could take it away, so it would hide what is new."""
    odd = (
        SAME.replace("notes VARCHAR", "notes VARCHAR[]")
        .replace("size INTEGER", "size USMALLINT")
        .replace("amount DECIMAL(18, 2) NOT NULL", "amount DECIMAL(18, 2) "
                 "NOT NULL, CHECK (amount > receipt)")
    )  # fmt: skip
    found = differences(root, odd)
    assert found.differs == {}
    said = "\n".join(found.remarks)
    assert (
        "notes is VARCHAR[], which a table file can't say; the model has"
        in said
    )
    assert "size is USMALLINT" in said
    assert "fct_sale has a CHECK that a table file can't say" in said


def test_a_view_can_be_a_table_of_the_model(root: pathlib.Path) -> None:
    """Such as over Parquet files. It has types, and no constraints."""
    view = SAME.replace("mart.fct_sale (", "mart.stored (")
    view += """
        CREATE VIEW mart.fct_sale AS SELECT receipt, store_key,
            amount::DOUBLE AS amount FROM mart.stored;
    """
    found = differences(root, view)
    assert found.differs["fct_sale"] == [
        "amount is DOUBLE, and DECIMAL(18,2) in the model"
    ]
    assert "fct_sale is a view, so only its columns are compared" in (
        found.remarks
    )
    assert found.apart == ["stored"]


def test_an_imported_project_does_not_differ(tmp_path: pathlib.Path) -> None:
    """The import leaves nothing to repair, but for what it says it changes."""
    path = tmp_path / "shop.duckdb"
    with duckdb.connect(str(path)) as made:
        made.execute(SAME)
    root = tmp_path / "again"
    imported = importer.project(from_duckdb.read(str(path)), "again")
    for file, text in imported.files.items():
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text(text, encoding="utf-8")
    store = root / "tables/store.yaml"
    text = store.read_text(encoding="utf-8")
    store.write_text(f"{text}scd_type: 1\n", encoding="utf-8")
    model = api.load(root)
    found = compared.compare(model, model.registry.options, str(path))
    assert found.differs == {}


def test_the_command_fails_on_a_difference_only(
    root: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """So CI can run it. A staging table beside the mart is no difference."""
    path = root.parent / "made.duckdb"
    ddl = gen_sql.generate(api.load(root), dialect_name="duckdb")
    with duckdb.connect(str(path)) as made:
        made.execute(f"{ddl}; CREATE TABLE mart.staging (a INTEGER)")
    before = path.read_bytes()
    command = ["compare", str(path), str(root)]
    assert cli.main(command) == cli.EXIT_OK
    said = capsys.readouterr().out
    assert "Only in the database:\n- staging" in said
    assert "no differences, in tables compared: 2" in said
    assert path.read_bytes() == before

    with duckdb.connect(str(path)) as made:
        made.execute("DROP TABLE mart.fct_sale")
    assert cli.main(command) == cli.EXIT_FAIL
    assert "fct_sale\n- is not in the database" in capsys.readouterr().out


def test_another_schema_is_named_and_not_reported_as_missing_tables(
    root: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every table would be missing, and the reason is one option."""
    path = root.parent / "made.duckdb"
    ddl = gen_sql.generate(api.load(root), "dwh", "duckdb")
    with duckdb.connect(str(path)) as made:
        made.execute(ddl)
    command = ["compare", str(path), str(root)]
    assert cli.main(command) == cli.EXIT_USAGE
    assert "no tables in the schema mart; its tables are in dwh" in (
        capsys.readouterr().err
    )
    assert cli.main([*command, "--schema", "dwh"]) == cli.EXIT_OK
    assert cli.main([*command, "--constraints", "some"]) == cli.EXIT_USAGE
    with pytest.raises(ImportFailedError, match="cannot be read"):
        compared.compare(api.load(root), Options(), str(root / "varda.yaml"))
