"""What the keys varda adds are called in the database, said once."""

from __future__ import annotations

import pathlib
import shutil
from typing import Any

import duckdb
import pytest

from varda import api
from varda.ext import Options

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
IDS = 'naming: {surrogate_key: id, reference: "dim_{role}_id"}'
CUSTOMER = """\
dimension: Customer
description: Who buys.
scd_type: 1
natural_key: number
attributes: {number: text(20)}
"""
SALE = """\
fact: Sale
description: A sale.
fact_type: factless
grain: one row per order
grain_columns: [order_number]
dimensions:
  customer: Customer
  payer: Customer
degenerate_dimensions: {order_number: text(20)}
"""


def mart(
    root: pathlib.Path,
    settings: str,
    *,
    customer: str = CUSTOMER,
    sale: str = SALE,
) -> pathlib.Path:
    """Write a project of one dimension and one fact that has it twice."""
    (root / "tables").mkdir(parents=True)
    for file, text in {
        "varda.yaml": f"name: mart\n{settings}\n",
        "tables/customer.yaml": customer,
        "tables/sale.yaml": sale,
    }.items():
        if text:
            (root / file).write_text(text, encoding="utf-8")
    return root


def called(root: pathlib.Path, table: str) -> dict[str, str]:
    """Give the name in the database of each key of a table."""
    found = api.load(root).table(table)
    assert found is not None
    return {c.name: c.physical for c in found.columns if c.is_key}


def errors(root: pathlib.Path) -> list[str]:
    report = api.check(api.load(root))
    return [
        f"{i.code} {i.message}" for i in report.issues if i.severity == "error"
    ]


def test_a_convention_names_every_key(tmp_path: pathlib.Path) -> None:
    """Roles too, and the names in the files stay what they were."""
    root = mart(tmp_path, IDS)
    assert not errors(root)
    assert called(root, "Customer") == {"customer_key": "id"}
    assert called(root, "Sale") == {
        "customer_key": "dim_customer_id",
        "payer_key": "dim_payer_id",
    }


def test_without_one_nothing_changes(tmp_path: pathlib.Path) -> None:
    root = mart(tmp_path, "naming: {fact: fact_}")
    assert called(root, "Customer") == {"customer_key": "customer_key"}
    assert called(root, "Sale") == {
        "customer_key": "customer_key",
        "payer_key": "payer_key",
    }


def test_the_table_is_its_name_in_the_database(tmp_path: pathlib.Path) -> None:
    """The one it is given, for a table that has its own."""
    root = mart(
        tmp_path,
        'naming: {surrogate_key: "{table}_sk", reference: "{role}_{table}"}',
        customer=f"{CUSTOMER}physical_name: crm_client\n",
    )
    assert called(root, "Customer") == {"customer_key": "crm_client_sk"}
    assert called(root, "Sale") == {
        "customer_key": "customer_crm_client",
        "payer_key": "payer_crm_client",
    }


def test_two_roles_with_one_name_are_refused(tmp_path: pathlib.Path) -> None:
    root = mart(tmp_path, 'naming: {reference: "{table}_id"}')
    (found,) = errors(root)
    assert found.startswith("V802 physical name 'dim_customer_id' is claimed")
    assert "customer_key (naming: reference)" in found
    assert "payer_key (naming: reference)" in found


def test_a_key_of_the_source_can_have_that_name_already(
    tmp_path: pathlib.Path,
) -> None:
    """It is said, and neither column takes the place of the other."""
    root = mart(tmp_path, IDS, customer=CUSTOMER.replace("number", "id"))
    (found,) = errors(root)
    assert found.startswith("V802 physical name 'id' is claimed")
    assert "customer_key (naming: surrogate_key)" in found


def test_what_a_table_says_itself_wins(tmp_path: pathlib.Path) -> None:
    root = mart(
        tmp_path,
        IDS,
        customer=f"{CUSTOMER}surrogate_key: client_no\n",
        sale=SALE.replace(
            "payer: Customer", "payer: {to: Customer, physical_name: paid_by}"
        ),
    )
    assert called(root, "Customer") == {"client_no": "client_no"}
    assert called(root, "Sale")["payer_key"] == "paid_by"


def test_a_described_key_keeps_the_convention(tmp_path: pathlib.Path) -> None:
    """Listing the key says something about it, and may name it too."""
    listed = CUSTOMER.replace(
        "attributes: {", "attributes: {customer_key: {description: A row}, "
    )
    root = mart(tmp_path / "a", IDS, customer=listed)
    assert called(root, "Customer") == {"customer_key": "id"}
    named = listed.replace("description: A row", "physical_name: row_id")
    root = mart(tmp_path / "b", IDS, customer=named)
    assert called(root, "Customer") == {"customer_key": "row_id"}


def test_each_project_names_its_own_keys(tmp_path: pathlib.Path) -> None:
    """A shared dimension keeps its key, and a mart names its references."""
    mart(tmp_path / "core", "naming: {surrogate_key: sk}", sale="")
    root = mart(tmp_path / "mart", f"{IDS}\nshared: [../core]", customer="")
    assert not errors(root)
    assert called(root, "Customer") == {"customer_key": "sk"}
    assert called(root, "Sale")["customer_key"] == "dim_customer_id"


@pytest.mark.parametrize("example", ["retail", "logistics", "snowflake"])
def test_everything_generated_uses_the_names(
    tmp_path: pathlib.Path, example: str
) -> None:
    """Each statement runs, with one ``id`` in every dimension it joins."""
    root = tmp_path / example
    shutil.copytree(EXAMPLES / example, root)
    with (root / "varda.yaml").open("a", encoding="utf-8") as out:
        out.write(f"\n{IDS}\n")
    assert not errors(root)
    made = api.generate(api.load(root), Options(dialect="duckdb")).artifacts
    con = duckdb.connect()
    con.execute(made["sql/mart.sql"])
    ran = 0
    for name, text in made.items():
        if name.endswith(".sql") and name != "sql/mart.sql":
            con.execute(text)
            ran += 1
    assert ran
    module: dict[str, Any] = {}
    exec(made["python/mart.py"], module)  # noqa: S102 — made just now
    tables = module["metadata"].tables.values()
    keys = {f.column.name for t in tables for f in t.foreign_keys}
    assert keys == {"id"}
