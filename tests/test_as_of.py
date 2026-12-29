"""A fact leads to the version of its own date, and the model says which."""

from __future__ import annotations

import pathlib
import textwrap
from typing import TYPE_CHECKING

import duckdb
import pytest
import yaml

from varda import api, claims, cli, mcp
from varda.ext import Options
from varda.project import columns, reader, site
from varda.project import source as files

if TYPE_CHECKING:
    from varda.snapshot import Model

LINKML = pathlib.Path(__file__).parent / "fixtures" / "linkml"
FILES = {
    "varda.yaml": "name: shop\n",
    "tables/customer.yaml": """
        dimension: Customer
        description: Somebody who buys.
        scd_type: 2
        natural_key: number
        durable_key: true
        attributes: {number: integer, country: text(2)}
        """,
    "tables/store.yaml": """
        dimension: Store
        description: Where it is sold.
        scd_type: 1
        natural_key: code
        attributes: {code: text(5)}
        """,
    "tables/day.yaml": """
        dimension: Day
        description: The calendar.
        scd_type: 0
        natural_key: day
        attributes: {day: date, week_end: date, week: text(8)}
        """,
    "tables/sale.yaml": """
        fact: Sale
        description: What was sold.
        fact_type: transaction
        grain: one row per receipt
        grain_columns: [receipt]
        dimensions:
          ordered: Day
          delivered: Day
          store: Store
          customer: {to: Customer, as_of: ordered}
        degenerate_dimensions: {receipt: integer, sold_at: timestamp}
        measures:
          amount: {type: "decimal(9,2)", unit: EUR, additivity: additive}
        """,
}
#: The customer moved on 10 June, at two o'clock.
ROWS = """
INSERT INTO mart.dim_day BY NAME
  SELECT i day_key, DATE '2026-06-08' + CAST(i AS INTEGER) "day",
  DATE '2026-06-14' week_end, '2026-W24' "week"
  FROM range(1, 6) t(i);
INSERT INTO mart.dim_store BY NAME SELECT 1 store_key, 'AMS' code;
INSERT INTO mart.dim_customer BY NAME
  FROM (VALUES
    (1, 1, 7, 'NL', TIMESTAMP '2020-01-01', TIMESTAMP '2026-06-10 14:00',
     false),
    (2, 1, 7, 'BE', TIMESTAMP '2026-06-10 14:00', NULL, true))
  t(customer_key, customer_durable_key, number, country, valid_from,
    valid_to, is_current);
"""
SALE = """INSERT INTO mart.fct_sale BY NAME SELECT {} receipt, {} ordered_key,
5 delivered_key, 1 store_key, {} customer_key, {} sold_at, 10 amount"""
LINK = "{to: Customer, as_of: ordered}"
LABEL = "-- fct_sale.customer_key: "


@pytest.fixture
def shop(tmp_path: pathlib.Path) -> pathlib.Path:
    """Write the project."""
    for rel, text in FILES.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
    return tmp_path


def change(root: pathlib.Path, file: str, old: str, new: str) -> None:
    path = root / "tables" / file
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")


def made(model: Model) -> dict[str, str]:
    return dict(api.generate(model, Options(dialect="duckdb")).artifacts)


def query(files: dict[str, str]) -> str:
    """Give the one query about the version, or nothing."""
    blocks = files["sql/expectations.sql"].split("\n\n")
    found = [b for b in blocks if b.startswith(LABEL) and "in force" in b]
    assert len(found) < 2
    return "".join(found)


def keys(
    shop: pathlib.Path, *sales: tuple[int, int, str]
) -> list[tuple[int, int]]:
    """Fill the tables, and give the versions found and how many rows."""
    files = made(api.load(shop))
    con = duckdb.connect()
    con.execute(files["sql/mart.sql"])
    con.execute(ROWS)
    for number, (day, version, at) in enumerate(sales):
        con.execute(SALE.format(number, day, version, at))
    found = con.execute(query(files)).fetchall()
    return sorted((row[0], row[-1]) for row in found)


NOON, LATER = "TIMESTAMP '2026-06-10 12:00'", "TIMESTAMP '2026-06-10 15:00'"


def test_a_row_with_another_version_is_found(shop: pathlib.Path) -> None:
    """Days 1 to 5 are 9 to 13 June. Each total stays right."""
    assert keys(shop, (1, 1, NOON), (3, 2, NOON)) == []
    assert keys(shop, (1, 2, NOON), (3, 1, NOON), (4, 1, NOON)) == [
        (1, 2),
        (2, 1),
    ]


def test_on_the_day_of_the_change_both_are_right(shop: pathlib.Path) -> None:
    """The fact knows only the day, and the change was at two o'clock."""
    assert keys(shop, (2, 1, NOON), (2, 2, NOON)) == []


def test_a_moment_is_compared_to_the_minute(shop: pathlib.Path) -> None:
    change(shop, "sale.yaml", LINK, "{to: Customer, as_of: sold_at}")
    assert keys(shop, (2, 1, NOON), (2, 2, LATER)) == []
    assert keys(shop, (2, 2, NOON), (2, 1, LATER)) == [(1, 1), (2, 1)]


def test_a_period_goes_by_the_date_that_is_named(shop: pathlib.Path) -> None:
    """Its last day. By its first, a load at the end is wrong each change."""
    link = "{to: Customer, as_of: ordered.week_end}"
    change(shop, "sale.yaml", LINK, link)
    assert not api.check(api.load(shop)).errors
    assert keys(shop, (1, 2, NOON), (3, 2, NOON)) == []
    assert keys(shop, (1, 1, NOON), (3, 2, NOON)) == [(1, 1)]


def test_nobody_guesses_the_date(shop: pathlib.Path) -> None:
    """The order and the delivery can be on both sides of a change."""
    change(shop, "sale.yaml", LINK, "Customer")
    model = api.load(shop)
    assert query(made(model)) == ""
    assert not [c for c in claims.implied(model) if type(c) is claims.InForce]


@pytest.mark.parametrize(
    ("link", "said"),
    [
        ("customer: {to: Customer, as_of: store}", "'store_key', which has no"),
        ("customer: {to: Customer, as_of: receipt}", "'receipt', which has no"),
        ("customer: {to: Store, as_of: ordered}", "Store keeps no versions"),
        ("customer: {to: Customer, as_of: ordered.week}", "is not a date"),
        ("customer: {to: Customer, as_of: ordered.year}", "has no column"),
        (
            "customer: {to: Customer, as_of: ordered, joins_on: durable_key}",
            "leads to the member and not to a version",
        ),
    ],
)
def test_what_cannot_be_looked_up_is_refused(
    shop: pathlib.Path, link: str, said: str
) -> None:
    change(shop, "sale.yaml", f"customer: {LINK}", link)
    found = [i for i in api.check(api.load(shop)).issues if i.code == "V411"]
    assert [said in i.message for i in found] == [True]


def test_versions_without_a_period_cannot_be_looked_up(
    shop: pathlib.Path,
) -> None:
    change(
        shop,
        "customer.yaml",
        "scd_type: 2",
        "scd_type: 2\nversion_columns: [version_number]",
    )
    found = [i for i in api.check(api.load(shop)).issues if i.code == "V411"]
    assert ["no start and end" in i.message for i in found] == [True]


@pytest.mark.parametrize(
    "name", ["customer", "amount", "nothing", "sold_at.day", "customer.number"]
)
def test_a_name_that_cannot_be_the_date_is_a_problem_in_the_file(
    shop: pathlib.Path, name: str
) -> None:
    change(shop, "sale.yaml", LINK, f"{{to: Customer, as_of: {name}}}")
    assert [
        i for i in api.check(api.load(shop)).issues if i.severity == "error"
    ]


def test_everything_says_which_date_it_is(shop: pathlib.Path) -> None:
    model = api.load(shop)
    assert not api.check(model).errors
    files = made(model)
    said = "The version in force on dim_day.day, by ordered_key."
    assert said in files["sql/comments.sql"]
    said = "the version in force on dim_day.day, by ordered_key"
    assert said in files["docs/model.md"]
    assert '"as_of": "ordered_key"' in files["python/mart.py"]
    assert '"as_of_date": "dim_day.day"' in files["python/mart.py"]
    page = site.build(model)["tables/sale.html"]
    assert "Customer as it was on the date of Ordered (Day)." in page
    table = mcp.Answers(model).get_table("Sale")
    found = {c["name"]: c.get("version_as_of") for c in table["columns"]}
    assert found["customer_key"] == "dim_day.day, by ordered_key"
    assert found["store_key"] is None


def test_a_new_name_is_followed(shop: pathlib.Path) -> None:
    """Else the link names a date that is gone, and the check with it."""
    link = "{to: Customer, as_of: ordered.week_end}"
    change(shop, "sale.yaml", LINK, link)
    sale, day = "tables/sale.yaml", "tables/day.yaml"
    project = reader.load(shop)
    role = columns.rename(project, sale, "dimensions", "ordered", "bought", "")
    assert "as_of: bought.week_end" in role.texts[sale]
    date = columns.rename(project, day, "attributes", "week_end", "sunday", "")
    assert "as_of: ordered.sunday" in date.texts[sale]


@pytest.mark.parametrize(
    ("written", "kept"),
    [("date_key", "date"), ("date_key.calendar_date", "date.calendar_date")],
)
def test_it_is_kept_from_linkml(
    tmp_path: pathlib.Path, written: str, kept: str
) -> None:
    text = (LINKML / "retail.yaml").read_text(encoding="utf-8")
    schema = yaml.safe_load(text)
    slots = schema["classes"]["FctSale"]["attributes"]
    slots["customer_key"]["annotations"]["varda:as_of"] = written
    path = tmp_path / "retail.yaml"
    path.write_text(yaml.safe_dump(schema), encoding="utf-8")
    out = tmp_path / "mart"
    assert cli.main(["convert", str(path), "--out", str(out)]) == 0
    sale = files.read(out / "tables" / "sale.yaml").data
    assert sale["dimensions"]["customer"]["as_of"] == kept
