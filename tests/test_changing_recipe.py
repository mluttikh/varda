"""Changing a table that has rows, as the page says how."""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

import duckdb
import pytest

from varda import api, cli
from varda.ext import Options

PAGE = pathlib.Path(__file__).parents[1] / "docs" / "getting-started.md"
TEXT = PAGE.read_text(encoding="utf-8")
SCRIPT = re.findall(r'title="rebuild.py"\n(.*?)```', TEXT, re.DOTALL)[0]
FILES = {
    "varda.yaml": "name: shop\noptions: {dialect: duckdb}\n",
    "tables/customer.yaml": """\
dimension: Customer
description: Who orders, and who brought them in.
scd_type: 1
natural_key: number
dimensions: {brought_in_by: {to: Customer, required: false}}
attributes:
  number: integer
  customer_group: text(20)
  fax: text(20)
  credit: decimal(9,2)
""",
    "tables/order.yaml": """\
fact: Order
description: An order.
fact_type: transaction
grain: one row per order
grain_columns: [order_number]
dimensions: {customer: Customer}
degenerate_dimensions: {order_number: text(20)}
measures:
  pieces: {type: integer, unit: count, additivity: additive, required: false}
""",
}
#: The one who brought the others in has the highest key.
ROWS = """
INSERT INTO mart.dim_customer BY NAME
  SELECT 3 customer_key, 30 number, 'big' customer_group, 1.25 credit;
INSERT INTO mart.dim_customer BY NAME
  SELECT 1 customer_key, 3 brought_in_by_key, 10 number,
    'small' customer_group, '020' fax, 2 credit;
INSERT INTO mart.dim_customer BY NAME
  SELECT 2 customer_key, 1 brought_in_by_key, 20 number, 7 credit;
INSERT INTO mart.fct_order BY NAME
  FROM (VALUES (1, 'A'), (2, 'B')) t(customer_key, order_number);
CREATE TABLE mart.load_log (loaded TIMESTAMP);
"""
LINK = "fct_order ADD FOREIGN KEY (customer_key)"
LINK += " REFERENCES mart.dim_customer (customer_key)"
CUSTOMER = "tables/customer.yaml"
NEW = "  segment: text(20)\n  channel: {type: text(9), required: true}\n"


def tables(root: pathlib.Path, keys: str = "loader") -> str:
    options = Options(dialect="duckdb", surrogate_keys=keys)
    model = api.load(root)
    api.write(api.generate(model, options), root / "out")
    return (root / "out/sql/mart.sql").read_text(encoding="utf-8")


@pytest.fixture
def shop(tmp_path: pathlib.Path) -> pathlib.Path:
    """Write the project, and fill its database."""
    (tmp_path / "tables").mkdir()
    for file, text in FILES.items():
        (tmp_path / file).write_text(text, encoding="utf-8")
    con = duckdb.connect(str(tmp_path / "before.duckdb"))
    con.execute(tables(tmp_path))
    con.execute(ROWS)
    con.close()
    return tmp_path


def change(root: pathlib.Path, *changes: tuple[str, str]) -> None:
    path = root / CUSTOMER
    text = path.read_text(encoding="utf-8")
    for old, new in changes:
        assert text.count(old) == 1
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")


def run(
    root: pathlib.Path, script: str = SCRIPT
) -> subprocess.CompletedProcess[str]:
    (root / "rebuild.py").write_text(script, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "rebuild.py"],
        cwd=root,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


def rows(root: pathlib.Path, sql: str) -> list[tuple[object, ...]]:
    with duckdb.connect(str(root / "after.duckdb"), read_only=True) as con:
        return con.execute(sql).fetchall()


def test_the_rows_are_in_the_new_tables(shop: pathlib.Path) -> None:
    """One name changes, a column goes, a required one comes."""
    group, fax = "  customer_group: text(20)\n", "  fax: text(20)\n"
    change(shop, (group, NEW), (fax, ""))
    tables(shop)
    done = run(shop)
    assert done.returncode == 0, done.stderr
    assert done.stdout.count(": 0 rows are missing") == 2
    assert "not copied: load_log" in done.stdout
    found = rows(
        shop,
        "SELECT customer_key, brought_in_by_key, segment, channel, credit::text"
        " FROM mart.dim_customer ORDER BY 1",
    )
    assert found == [
        (1, 3, "small", "unknown", "2.00"),
        (2, 1, None, "unknown", "7.00"),
        (3, None, "big", "unknown", "1.25"),
    ]
    assert rows(shop, "SELECT count(*) FROM mart.fct_order") == [(2,)]
    project = [str(shop / "after.duckdb"), str(shop)]
    assert cli.main(["compare", *project]) == 0


def test_a_column_does_not_go_unnoticed(shop: pathlib.Path) -> None:
    """Another name is a column less, and the new one would be empty."""
    change(shop, ("customer_group", "class"), ("  fax: text(20)\n", ""))
    tables(shop)
    done = run(shop, re.sub(r"(?s)FROM = \{.*?\n\}", "FROM = {}", SCRIPT))
    assert done.returncode == 1
    assert "what happens to: dim_customer.customer_group\n" in done.stderr
    assert not (shop / "after.duckdb").exists()


def test_a_rounded_number_is_counted(shop: pathlib.Path) -> None:
    change(shop, ("decimal(9,2)", "decimal(9,0)"))
    tables(shop)
    done = run(shop, re.sub(r"(?s)FROM = \{.*?\n\}", "FROM = {}", SCRIPT))
    assert "dim_customer: 1 rows are missing or have" in done.stdout


def test_new_keys_come_after_the_old_ones(shop: pathlib.Path) -> None:
    tables(shop, "sequence")
    run(shop, re.sub(r"(?s)FROM = \{.*?\n\}", "FROM = {}", SCRIPT))
    con = duckdb.connect(str(shop / "after.duckdb"))
    con.execute("INSERT INTO mart.dim_customer (number) VALUES (40)")
    found = con.execute("SELECT max(customer_key) FROM mart.dim_customer")
    assert found.fetchall() == [(4,)]


def test_type_1_becomes_type_2(shop: pathlib.Path) -> None:
    [first] = re.findall(r"```python\n(FROM = \{.*?\n\})\n", TEXT, re.DOTALL)
    change(
        shop,
        ("scd_type: 1", "scd_type: 2"),
        ("dimensions: {brought_in_by: {to: Customer, required: false}}\n", ""),
    )
    tables(shop)
    script = re.sub(r"(?s)FROM = \{.*?\n\}", lambda _: first, SCRIPT)
    gone = 'GONE = {"dim_customer.brought_in_by_key"}'
    done = run(shop, script.replace('GONE = {"dim_customer.fax"}', gone))
    assert done.returncode == 0, done.stderr
    current = "SELECT count(*) FROM mart.dim_customer WHERE is_current"
    found = rows(shop, current)
    assert found == [(3,)]


@pytest.mark.parametrize(
    ("statement", "works"),
    [
        ("dim_customer ADD COLUMN note VARCHAR", True),
        ("fct_order ADD COLUMN customer2_key INTEGER", True),
        ("fct_order ALTER pieces TYPE BIGINT", True),
        ("dim_customer ALTER credit TYPE DECIMAL(12, 2)", False),
        ("dim_customer RENAME fax TO telefax", False),
        ("dim_customer DROP COLUMN fax", False),
        ("dim_customer ALTER credit SET NOT NULL", False),
        (LINK, False),
    ],
)
def test_the_database_refuses_what_the_page_says(
    shop: pathlib.Path, statement: str, works: bool
) -> None:
    """If DuckDB learns to do one of these, the page is behind."""
    con = duckdb.connect(str(shop / "before.duckdb"))
    try:
        con.execute(f"ALTER TABLE mart.{statement}")
    except duckdb.Error:
        done = False
    else:
        done = True
    assert done is works
