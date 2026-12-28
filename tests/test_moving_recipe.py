"""Moving from hand-written tables one by one, as the page says how."""

from __future__ import annotations

import pathlib
import re
import sys
from typing import TYPE_CHECKING, Any

import pytest
import sqlalchemy as sa
from sqlalchemy.pool import StaticPool

from varda import api

if TYPE_CHECKING:
    from collections.abc import Iterator

PAGE = pathlib.Path(__file__).parents[1] / "docs" / "getting-started.md"
CUSTOMER = """\
dimension: Customer
description: Who orders.
scd_type: 1
natural_key: customer_number
attributes: {customer_number: text(20)}
"""
ORDER = """\
fact: Order
description: An order.
fact_type: factless
grain: one row per order
grain_columns: [order_number]
dimensions: {customer: Customer}
degenerate_dimensions: {order_number: text(20)}
"""
#: What somebody wrote by hand: a longer number, and a table of their own.
LEGACY = """\
import sqlalchemy as sa

metadata = sa.MetaData(schema="mart")
dim_customer = sa.Table(
    "dim_customer",
    metadata,
    sa.Column("customer_key", sa.Integer, primary_key=True),
    sa.Column("customer_number", sa.String(30), nullable=False, unique=True),
)
fct_order = sa.Table(
    "fct_order",
    metadata,
    sa.Column(
        "customer_key",
        sa.ForeignKey(dim_customer.c.customer_key),
        nullable=False,
    ),
    sa.Column("order_number", sa.String(20), nullable=False, unique=True),
)
load_log = sa.Table("load_log", metadata, sa.Column("at", sa.DateTime))
"""
ALL = {"mart.dim_customer", "mart.fct_order", "mart.load_log"}


@pytest.fixture
def pieces(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[dict[str, str]]:
    """Write both modules; give the page's code by the name of its file."""
    (tmp_path / "tables").mkdir()
    for file, text in {
        "varda.yaml": "name: mart\n",
        "tables/customer.yaml": CUSTOMER,
        "tables/order.yaml": ORDER,
        "legacy.py": LEGACY,
    }.items():
        (tmp_path / file).write_text(text, encoding="utf-8")
    made = api.generate(api.load(tmp_path)).artifacts
    (tmp_path / "mart.py").write_text(made["python/mart.py"], encoding="utf-8")
    monkeypatch.syspath_prepend(tmp_path)
    for name in ("mart", "legacy"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    page = PAGE.read_text(encoding="utf-8")
    section = page.split("## Move from hand-written tables\n")[1]
    section = section.split("\n## ")[0]
    yield dict(re.findall(r'```python title="(.*)"\n([\s\S]*?)```', section))
    for name in ("mart", "legacy"):
        sys.modules.pop(name, None)


@pytest.fixture
def engine() -> sa.Engine:
    """Give a database with a schema ``mart``, which holds to its keys."""
    made = sa.create_engine("sqlite://", poolclass=StaticPool)

    @sa.event.listens_for(made, "connect")
    def _(connection: Any, _record: object) -> None:
        connection.execute("ATTACH ':memory:' AS mart")
        connection.execute("PRAGMA foreign_keys = ON")

    return made


def run(code: str, **given: Any) -> dict[str, Any]:
    exec(code, given)  # noqa: S102 — the page's own
    return given


def moved(pieces: dict[str, str], *names: str) -> sa.MetaData:
    listed = "".join(f"    mart.{name},\n" for name in names)
    code = pieces["tables.py"].replace("    mart.dim_customer,\n", listed)
    found: sa.MetaData = run(code)["metadata"]
    return found


def test_the_comparison_finds_what_differs(
    pieces: dict[str, str],
    engine: sa.Engine,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A type, and a table nobody described."""
    before = moved(pieces)
    before.create_all(engine)
    run(pieces["compare.py"], engine=engine)
    said = capsys.readouterr().out
    assert "modify_type" in said
    assert "VARCHAR(length=30)" in said
    assert "remove_table" in said
    assert "load_log" in said
    assert "add_table" not in said


@pytest.mark.parametrize(
    "names",
    [(), ("dim_customer",), ("fct_order",), ("dim_customer", "fct_order")],
)
def test_any_table_can_move_first(
    pieces: dict[str, str], engine: sa.Engine, names: tuple[str, ...]
) -> None:
    """Each is there once, and its foreign key works."""
    metadata = moved(pieces, *names)
    assert set(metadata.tables) == ALL
    for name in ("dim_customer", "fct_order"):
        # Only a generated table says what it is.
        assert ("role" in metadata.tables[f"mart.{name}"].info) == (
            name in names
        )
    metadata.create_all(engine)
    customer = metadata.tables["mart.dim_customer"]
    order = metadata.tables["mart.fct_order"]
    with engine.begin() as connection:
        connection.execute(
            customer.insert(), {"customer_key": 1, "customer_number": "A"}
        )
        connection.execute(
            order.insert(), {"customer_key": 1, "order_number": "1"}
        )
        joined = sa.select(customer.c.customer_number).join_from(
            order, customer
        )
        assert connection.scalar(joined) == "A"
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(
                order.insert(), {"customer_key": 9, "order_number": "2"}
            )


def test_a_table_that_is_not_there_is_said(pieces: dict[str, str]) -> None:
    with pytest.raises(AttributeError, match="dim_costumer"):
        moved(pieces, "dim_costumer")
