"""A fact's grain is about a customer, and not about each version of one."""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

import duckdb
import pytest

from varda import api, claims
from varda.ext import Options

if TYPE_CHECKING:
    import pathlib

    from varda.snapshot import Model

FILES = {
    "varda.yaml": "name: power\n",
    "tables/generator.yaml": """
        dimension: Generator
        description: A machine that makes electricity.
        scd_type: 2
        natural_key: [plant, unit]
        attributes: {plant: integer, unit: text(5), fuel: text(20)}
        """,
    "tables/month.yaml": """
        dimension: Month
        description: The calendar, by month.
        scd_type: 0
        natural_key: first_day
        attributes: {first_day: date}
        """,
    "tables/generation.yaml": """
        fact: Generation
        description: What a generator produced in a month.
        fact_type: periodic_snapshot
        grain: one row per generator per month
        grain_columns: [generator, month]
        dimensions: {generator: Generator, month: Month}
        measures:
          net_mwh: {type: "decimal(9,1)", unit: MWh, additivity: additive}
        """,
}
#: Generator 7/A has versions 1 and 2, and 7/B has version 3.
ROWS = """
INSERT INTO mart.dim_month BY NAME
  SELECT 1 month_key, DATE '2026-01-01' first_day;
INSERT INTO mart.dim_generator BY NAME
  FROM (VALUES (1, 7, 'A', 'coal', DATE '2020-01-01', DATE '2026-01-15', false),
               (2, 7, 'A', 'gas', DATE '2026-01-15', NULL, true),
               (3, 7, 'B', 'gas', DATE '2020-01-01', NULL, true))
  t(generator_key, plant, unit, fuel, valid_from, valid_to, is_current);
INSERT INTO mart.fct_generation BY NAME
  FROM (VALUES (1, 1, 50), (3, 1, 80)) t(generator_key, month_key, net_mwh);
"""
AGAIN = "INSERT INTO mart.fct_generation BY NAME SELECT 2 generator_key,"
AGAIN += " 1 month_key, 50 net_mwh"
LABEL = "-- fct_generation: one row for each "


@pytest.fixture
def power(tmp_path: pathlib.Path) -> pathlib.Path:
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


def query(model: Model) -> tuple[str, str]:
    """Give the tables, and the one query about the grain, or nothing."""
    made = api.generate(model, Options(dialect="duckdb")).artifacts
    blocks = made["sql/expectations.sql"].split("\n\n")
    found = [b for b in blocks if b.startswith(LABEL)]
    assert len(found) < 2
    return made["sql/mart.sql"], "".join(found)


def test_one_generator_on_two_versions_in_a_month_is_found(
    power: pathlib.Path,
) -> None:
    """Both rows pass the unique key, and a sum has the month twice."""
    tables, asked = query(api.load(power))
    con = duckdb.connect()
    con.execute(tables)
    con.execute(ROWS)
    assert con.execute(asked).fetchall() == []
    con.execute(AGAIN)
    assert con.execute(asked).fetchall() == [(7, "A", 1, 2)]


def test_the_durable_key_says_who_it_is(power: pathlib.Path) -> None:
    """It stays when the source gives the generator another number."""
    change(
        power, "generator.yaml", "scd_type: 2", "scd_type: 2\ndurable_key: true"
    )
    _, asked = query(api.load(power))
    assert '"v1"."generator_durable_key"' in asked
    assert '"unit"' not in asked


def test_without_versions_the_unique_key_is_enough(
    power: pathlib.Path,
) -> None:
    change(power, "generator.yaml", "scd_type: 2", "scd_type: 1")
    assert query(api.load(power))[1] == ""


def test_versions_outside_the_grain_are_nobodys_business(
    power: pathlib.Path,
) -> None:
    """A receipt may have two customers on it, or two versions of one."""
    change(power, "generation.yaml", "[generator, month]", "[month]")
    assert query(api.load(power))[1] == ""


def test_a_claim_that_can_not_be_written_is_refused(
    power: pathlib.Path,
) -> None:
    """An extension may make one too, and hears what is wrong with it."""
    model = api.load(power)
    [good] = [
        c for c in claims.implied(model) if isinstance(c, claims.OnePerMember)
    ]
    assert claims.fault(good, model) is None
    generator, month = good.key
    [(_, member)] = good.versions

    def fault(
        key: tuple[object, ...], versions: tuple[object, ...]
    ) -> str | None:
        made = claims.OnePerMember(good.subject, "x", key, versions)  # type: ignore[arg-type]
        return claims.fault(made, model)

    assert "not in its key" in str(fault((month,), ((generator, member),)))
    assert "doesn't lead to" in str(
        fault((generator, month), ((month, member),))
    )
    assert "no version" in str(fault((month,), ()))
