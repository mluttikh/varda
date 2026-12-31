"""The hints about what is empty and which codes came or went.

An order is placed, and later it is shipped. Until 2025 the shop sent orders by
fax too, and from 2025 on by drone.
"""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

import duckdb
import pytest
import sqlglot

from varda import api
from varda.ext import Options

if TYPE_CHECKING:
    import pathlib

FILES = {
    "varda.yaml": "name: shop\n",
    "codes/channel.yaml": """
        codes: Channel
        values: {FAX: Fax, WEB: Web, APP: App, SHOP: Shop}
        """,
    "codes/size.yaml": """
        codes: Size
        values: {S: Small, L: Large}
        """,
    "tables/date.yaml": """
        dimension: Date
        description: The calendar.
        scd_type: 0
        natural_key: day
        attributes: {day: date}
        """,
    "tables/customer.yaml": """
        dimension: Customer
        description: Who orders.
        scd_type: 1
        natural_key: email
        attributes: {email: text(60), size: Size}
        """,
    "tables/order.yaml": """
        fact: OrderProgress
        description: How far an order got.
        fact_type: accumulating_snapshot
        grain: one row per order
        grain_columns: [order_number]
        dimensions:
          shipped_on: {to: Date, required: false}
          customer: Customer
          ordered_on: Date
        degenerate_dimensions:
          order_number: integer
          channel: Channel
        measures:
          weight: {type: "decimal(9,1)", additivity: additive, required: false}
        """,
}
ORDER = "tables/order.yaml"
ROWS = """
INSERT INTO mart.dim_date BY NAME
  FROM (VALUES (1, DATE '2024-02-01'), (2, DATE '2025-03-01'),
               (3, DATE '2026-04-01')) t(date_key, "day");
INSERT INTO mart.dim_customer BY NAME
  FROM (VALUES (1, 'a@example.org', 'S'), (2, 'b@example.org', 'L'))
  t(customer_key, email, size);
INSERT INTO mart.fct_order_progress BY NAME
  FROM (VALUES (1, 1, 1, 1, 'FAX', 1.0), (2, 1, 1, 1, 'WEB', 1.0),
               (3, 2, NULL, 1, 'WEB', NULL), (4, 2, 3, 1, 'APP', NULL),
               (5, 2, 3, 2, NULL, NULL), (6, 3, NULL, 1, 'WEB', 1.0),
               (7, 3, NULL, 1, 'APP', 1.0))
  t(order_number, ordered_on_key, shipped_on_key, customer_key, channel,
    weight);
"""


@pytest.fixture
def shop(tmp_path: pathlib.Path) -> pathlib.Path:
    """Write the project."""
    for rel, text in FILES.items():
        path = tmp_path / "shop" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
    return tmp_path / "shop"


def hints(root: pathlib.Path, dialect: str = "duckdb") -> str:
    made = api.generate(api.load(root), Options(dialect=dialect), force=True)
    return made.artifacts["sql/hints.sql"]


def filled(root: pathlib.Path, rows: str = ROWS) -> duckdb.DuckDBPyConnection:
    """Make the tables, with rows in them."""
    con = duckdb.connect()
    made = api.generate(api.load(root), Options(dialect="duckdb"))
    con.execute(made.artifacts["sql/mart.sql"])
    con.execute(rows)
    return con


def ask(
    con: duckdb.DuckDBPyConnection, sql: str, about: str
) -> tuple[list[str], list[tuple[object, ...]]]:
    """Run the one hint whose question holds some words."""
    [block] = [
        b for b in sql.split("\n\n") if "SELECT" in b and about in b[:200]
    ]
    done = con.execute(block)
    return [c[0] for c in done.description], done.fetchall()


def text(rows: list[tuple[object, ...]]) -> list[str]:
    return [" ".join(str(cell) for cell in row) for row in rows]


def test_it_says_how_much_is_empty_in_each_year(shop: pathlib.Path) -> None:
    con = filled(shop)
    names, rows = ask(con, hints(shop), "each column is empty")
    # The steps come before the rest, and the date it always has is the year.
    assert names == [
        *("in_year", "row_count", "shipped_on_key", "channel", "weight"),
    ]
    assert text(rows) == [
        "2024 2 0.0 0.0 0.0",
        "2025 3 33.3 33.3 100.0",
        "2026 2 100.0 0.0 0.0",
    ]


def test_it_says_nothing_when_nothing_is_empty(shop: pathlib.Path) -> None:
    con = filled(shop)
    con.execute("DELETE FROM mart.fct_order_progress WHERE order_number > 2")
    assert not ask(con, hints(shop), "each column is empty")[1]
    con.execute("DELETE FROM mart.fct_order_progress")
    assert not ask(con, hints(shop), "each column is empty")[1]


def test_a_fact_without_a_date_has_one_row(shop: pathlib.Path) -> None:
    path = shop / ORDER
    kept = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if "Date" not in line
    ]
    path.write_text("\n".join(kept), encoding="utf-8")
    con = filled(
        shop,
        """INSERT INTO mart.dim_customer BY NAME
        SELECT 1 customer_key, 'a' email;
        INSERT INTO mart.fct_order_progress BY NAME
        FROM (VALUES (1, 1, 'WEB'), (2, 1, NULL))
          t(order_number, customer_key, channel)""",
    )
    sql = hints(shop)
    names, rows = ask(con, sql, "each column is empty")
    assert names == ["row_count", "channel", "weight"]
    assert text(rows) == ["2 50.0 100.0"]
    # Without a date no code came or went.
    assert "came or went, " not in sql
    con.execute("DELETE FROM mart.fct_order_progress")
    assert not ask(con, sql, "each column is empty")[1]


def test_a_date_in_the_fact_itself_will_do(shop: pathlib.Path) -> None:
    path = shop / ORDER
    given = path.read_text(encoding="utf-8")
    given = given.replace("accumulating_snapshot", "transaction")
    given = given.replace("  ordered_on: Date\n", "").replace(
        "  channel: Channel",
        "  channel: Channel\n  ordered_on: {type: timestamp, required: true}",
    )
    path.write_text(given, encoding="utf-8")
    con = filled(
        shop,
        """INSERT INTO mart.dim_customer BY NAME
        SELECT 1 customer_key, 'a' email;
        INSERT INTO mart.fct_order_progress BY NAME
        SELECT 1 order_number, 1 customer_key,
          TIMESTAMP '2025-12-31 23:59:00' ordered_on""",
    )
    assert text(ask(con, hints(shop), "each column is empty")[1]) == [
        "2025 1 100.0 100.0 100.0"
    ]


def test_it_says_which_codes_came_or_went(shop: pathlib.Path) -> None:
    con = filled(shop)
    sql = hints(shop)
    names, rows = ask(con, sql, "fct_order_progress.channel: which codes")
    assert names == ["code", "row_count", "first_day", "last_day"]
    # Web was used from the first year to the last, and Shop never was.
    assert text(rows) == [
        "FAX 1 2024-02-01 2024-02-01",
        "APP 2 2025-03-01 2026-04-01",
    ]


def test_a_code_that_began_long_ago_is_no_news(shop: pathlib.Path) -> None:
    con = filled(shop)
    con.execute("""
        INSERT INTO mart.dim_date BY NAME
          FROM (VALUES (4, DATE '1970-01-01'), (5, DATE '2021-12-31'),
                       (6, DATE '2022-01-01')) t(date_key, "day");
        INSERT INTO mart.fct_order_progress BY NAME
          FROM (VALUES (8, 4, 1, 'WEB'), (9, 5, 1, 'SHOP'),
                       (10, 3, 1, 'SHOP'), (11, 6, 1, 'APP'))
          t(order_number, ordered_on_key, customer_key, channel);
    """)
    rows = ask(con, hints(shop), "fct_order_progress.channel: which codes")[1]
    # Shop began one day too early to be news, and is still used.
    assert text(rows) == [
        "FAX 1 2024-02-01 2024-02-01",
        "APP 3 2022-01-01 2026-04-01",
    ]


def test_a_code_of_a_dimension_has_the_dates_of_its_fact(
    shop: pathlib.Path,
) -> None:
    con = filled(shop)
    sql = hints(shop)
    assert text(ask(con, sql, "dim_customer.size: which codes")[1]) == [
        "L 1 2025-03-01 2025-03-01"
    ]
    assert 'of fct_order_progress, through its "customer_key"?' in sql


def test_the_fact_with_one_row_for_each_member_is_asked(
    shop: pathlib.Path,
) -> None:
    """Else a customer with many orders would count many times."""
    (shop / "tables/signup.yaml").write_text(
        textwrap.dedent("""
        fact: SignUp
        description: When a customer signed up.
        fact_type: factless
        grain: one row per customer
        grain_columns: [customer]
        dimensions: {customer: Customer, signed_up_on: Date}
        """).lstrip(),
        encoding="utf-8",
    )
    sql = hints(shop)
    assert sql.count("dim_customer.size: which codes") == 1
    assert '"signed_up_on_key" of fct_sign_up' in sql


@pytest.mark.parametrize(
    ("dialect", "read"),
    [
        ("postgres", "postgres"),
        ("duckdb", "duckdb"),
        ("snowflake", "snowflake"),
        ("sqlserver", "tsql"),
    ],
)
def test_every_engine_can_read_it(
    shop: pathlib.Path, dialect: str, read: str
) -> None:
    sql = hints(shop, dialect)
    assert len([one for one in sqlglot.parse(sql, read=read) if one]) == 3
