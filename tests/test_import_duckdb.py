"""``varda import duckdb``: from the catalog of a database there is."""

from __future__ import annotations

import pathlib
import re
import sys
from typing import Any

import duckdb
import pytest
import yaml

from varda import api, cli, gen_sql
from varda.project import from_duckdb, importer
from varda.project.found import ImportFailedError

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"

#: As somebody writes one by hand, with what DuckDB has and varda doesn't.
BY_HAND = """
CREATE SCHEMA dwh;
CREATE TYPE dwh.sales_channel AS ENUM ('WEB', 'it''s "SHOP"');
CREATE SEQUENCE dwh.numbers;
CREATE TABLE dwh.dim_customer (
    ID BIGINT PRIMARY KEY DEFAULT nextval('dwh.numbers'),
    number VARCHAR(20) NOT NULL,
    tags VARCHAR[],
    address STRUCT(city VARCHAR),
    doc JSON,
    seen TIMESTAMP_NS,
    segment VARCHAR DEFAULT 'none' CHECK (segment IN ('A', 'it''s')),
    score FLOAT,
    label VARCHAR GENERATED ALWAYS AS (number || '!'),
    valid_from TIMESTAMPTZ NOT NULL,
    valid_to TIMESTAMPTZ,
    UNIQUE (number, valid_from)
);
CREATE TABLE dwh.fct_order (
    order_id UBIGINT NOT NULL,
    customer_id BIGINT NOT NULL REFERENCES dwh.dim_customer (id),
    channel dwh.sales_channel NOT NULL,
    "Net Amount" DECIMAL(18, 2) CHECK ("Net Amount" >= 0),
    bytes BIGINT NOT NULL CHECK (bytes BETWEEN 0 AND 9000000000),
    total HUGEINT,
    CHECK (total > bytes)
);
CREATE UNIQUE INDEX one_order ON dwh.fct_order (order_id);
CREATE INDEX by_total ON dwh.fct_order (total);
CREATE VIEW dwh.recent AS SELECT * FROM dwh.fct_order;
CREATE TEMP TABLE scratch (a INTEGER PRIMARY KEY);
COMMENT ON TABLE dwh.fct_order IS 'What was ordered.';
COMMENT ON COLUMN dwh.fct_order.bytes IS 'Size of the order.';
"""

#: As a pipeline makes one: from queries, so without any constraint.
FROM_QUERIES = """
CREATE TABLE dim_date AS SELECT 20260101 AS date_key, DATE '2026-01-01' AS day;
CREATE TABLE dim_store AS SELECT hash('a') AS store_sk, 'a' AS store_id;
CREATE TABLE dim_item AS SELECT 1 AS id, 'x' AS name;
CREATE TABLE dim_member AS
    SELECT 1::BIGINT AS member_id, DATE '2026-01-01' AS valid_from,
        true AS is_current;
CREATE TABLE fct_sale AS
    SELECT 20260101::BIGINT AS date_key, hash('a') AS store_sk,
        sum(1::BIGINT) AS quantity;
"""


def database(path: pathlib.Path, sql: str) -> str:
    """Make a database file."""
    with duckdb.connect(str(path)) as made:
        made.execute(sql)
    return str(path)


def answered(root: pathlib.Path) -> pathlib.Path:
    """Answer what ``varda check`` asks, in any way: it changes no table."""
    for path in (root / "tables").glob("*.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data.setdefault("description", "Something.")
        if "dimension" in data:
            data.setdefault("scd_type", 1)
        else:
            data["grain"] = "one row each"
        if "fact" in data:
            data["fact_type"] = "transaction"
        for name, said in data.get("measures", {}).items():
            details = {"type": said} if isinstance(said, str) else said
            data["measures"][name] = {**details, "additivity": "additive"}
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return root


def written(made: importer.Imported, root: pathlib.Path) -> pathlib.Path:
    for path, text in made.files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


def catalog(path: str) -> dict[str, list[Any]]:
    """List what a database says of its columns and its constraints."""
    with duckdb.connect(path, read_only=True) as made:
        return {
            "columns": made.execute(
                "SELECT table_name, column_name, data_type, is_nullable, "
                "column_default FROM duckdb_columns() WHERE NOT internal "
                "ORDER BY ALL"
            ).fetchall(),
            "constraints": made.execute(
                "SELECT table_name, constraint_type, "
                "list_sort(constraint_column_names), referenced_table, "
                "list_sort(regexp_split_to_array(expression, '[ ,()]+')) "
                "FROM duckdb_constraints() ORDER BY ALL"
            ).fetchall(),
        }


def files(made: importer.Imported) -> dict[str, Any]:
    return {path: yaml.safe_load(text) for path, text in made.files.items()}


@pytest.mark.parametrize("enums", ["check", "native"])
@pytest.mark.parametrize("keys", ["loader", "sequence"])
@pytest.mark.parametrize("example", ["retail", "logistics", "snowflake"])
def test_the_database_is_the_same_again(
    tmp_path: pathlib.Path, example: str, keys: str, enums: str
) -> None:
    """Import, answer what is asked, generate: the same columns and keys."""

    def made(root: pathlib.Path, name: str) -> str:
        sql = gen_sql.generate(
            api.load(root), dialect_name="duckdb", keys=keys, enums=enums
        )
        return database(tmp_path / name, sql)

    was = made(EXAMPLES / example, "was.duckdb")
    found = importer.project(from_duckdb.read(was), "again")
    now = made(answered(written(found, tmp_path / "again")), "now.duckdb")
    assert catalog(now) == catalog(was)


def test_a_database_as_people_make_one(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Its own names and types, and a list of what varda doesn't have."""
    path = database(tmp_path / "shop.duckdb", BY_HAND)
    before = pathlib.Path(path).read_bytes()
    root = tmp_path / "m"
    assert cli.main(["import", "duckdb", path, "--out", str(root)]) == 0
    said = capsys.readouterr().out
    assert pathlib.Path(path).read_bytes() == before

    def file(name: str) -> Any:
        return yaml.safe_load((root / name).read_text(encoding="utf-8"))

    assert file("varda.yaml") == {
        "name": "m",
        "naming": {"reference": "{role}_id"},
        "options": {"dialect": "duckdb", "schema": "dwh", "enums": "native"},
    }
    customer = file("tables/customer.yaml")
    assert (customer["scd_type"], customer["natural_key"]) == (2, "number")
    assert customer["attributes"] == {
        "customer_key": {"type": "bigint", "physical_name": "ID"},
        "number": "text",
        "tags": {},
        "address": {},
        "doc": "json",
        "seen": "timestamp",
        "segment": "Segment",
        "score": "float",
        "label": "text",
        "valid_from": {"type": "timestamptz"},
        "valid_to": {"type": "timestamptz"},
    }
    order = file("tables/order.yaml")
    assert order["description"] == "What was ordered."
    assert order["grain_columns"] == ["order_id"]
    assert order["dimensions"] == {"customer": "Customer"}
    assert order["degenerate_dimensions"] == {
        "order_id": "decimal(20,0)",
        "channel": {"type": "SalesChannel", "required": True},
    }
    assert order["measures"] == {
        "net_amount": {
            "type": "decimal(18,2)",
            "required": False,
            "minimum": 0,
            "physical_name": "Net Amount",
        },
        "bytes": {
            "type": "bigint",
            "description": "Size of the order.",
            "minimum": 0,
            "maximum": 9_000_000_000,
        },
        "total": {"type": "decimal(38,0)", "required": False},
    }
    assert list(file("codes/sales_channel.yaml")["values"]) == [
        "WEB",
        'it\'s "SHOP"',
    ]
    assert list(file("codes/segment.yaml")["values"]) == ["A", "it's"]
    for line in (
        "- UBIGINT, now decimal(20,0): fct_order.order_id",
        "- HUGEINT, now decimal(38,0): fct_order.total",
        "- nanoseconds, now microseconds: dim_customer.seen",
        "- numbers of single precision, now double: dim_customer.score",
        "surrogate-keys: sequence: dim_customer.ID",
        "dim_customer.tags (VARCHAR[])",
        "dim_customer.address (STRUCT(city VARCHAR))",
        "- defaults: dim_customer.segment",
        "- how a column is computed: dim_customer.label",
        "- indexes: by_total",
        "- views: recent",
        "no list of codes: fct_order ((total > bytes))",
    ):
        assert line in said
    assert "scratch" not in said
    assert "PostgreSQL" not in said


def test_tables_from_queries_have_keys_by_name_only(
    tmp_path: pathlib.Path,
) -> None:
    """`CREATE TABLE … AS` declares nothing, and most pipelines use it."""
    path = database(tmp_path / "m.duckdb", FROM_QUERIES)
    made = importer.project(from_duckdb.read(path), "m")
    found = files(made)
    assert found["tables/date.yaml"]["attributes"] == {"day": "date"}
    assert found["tables/store.yaml"]["attributes"] == {
        "store_sk": {"type": "decimal(20,0)"},
        "store_id": "text",
    }
    assert found["tables/item.yaml"]["surrogate_key"] == "id"
    # In each version of a member, so it is not the key of a row.
    member = found["tables/member.yaml"]["attributes"]
    assert member["member_id"] == "bigint"
    sale = found["tables/sale.yaml"]
    assert {name: one["to"] for name, one in sale["dimensions"].items()} == {
        "date": "Date",
        "store": "Store",
    }
    assert list(sale["measures"]) == ["quantity"]
    said = "\n".join(made.inferred)
    for column in ("dim_date.date_key", "dim_store.store_sk", "dim_item.id"):
        assert f"{column} is the surrogate key, by its name" in said
    assert "dim_member.member_id is" not in said
    assert any(
        "another type than the key" in line and "fct_sale.date_key" in line
        for line in made.changed
    )
    assert any(
        "dim_member has no key of one column" in line for line in made.changed
    )


#: The same without `dim_` and `fct_`, as many databases are.
NO_NAMES = """
CREATE TABLE customers (customer_id VARCHAR, city_id INTEGER, name VARCHAR);
CREATE TABLE cities (id INTEGER, name VARCHAR);
CREATE TABLE products (id INTEGER PRIMARY KEY, name VARCHAR);
CREATE TABLE orders (
    order_no VARCHAR, buyer_customer_id VARCHAR, product_id BIGINT,
    amount DECIMAL(18, 2)
);
CREATE TABLE product_tags (product_id INTEGER, tag_id INTEGER);
CREATE TABLE tags (tag_id INTEGER, name VARCHAR);
CREATE TABLE demand (
    region VARCHAR, report_date DATE, mwh DOUBLE,
    PRIMARY KEY (region, report_date)
);
CREATE TABLE budget (
    region VARCHAR, budget_year INTEGER, planned DOUBLE,
    PRIMARY KEY (region, budget_year)
);
CREATE TABLE prices (
    sku VARCHAR, valid_from DATE, valid_to DATE, price DOUBLE,
    PRIMARY KEY (sku, valid_from)
);
CREATE TABLE calendar (day DATE PRIMARY KEY, holiday BOOLEAN);
"""


def test_facts_are_found_without_foreign_keys(tmp_path: pathlib.Path) -> None:
    """Every table was a dimension, in a database of 362 tables too.

    A price list is no snapshot: its date is the start of a version.
    """
    found = from_duckdb.read(database(tmp_path / "a.duckdb", NO_NAMES))
    made = importer.project(found, "mart")
    kinds = {
        path.removeprefix("tables/").removesuffix(".yaml"): next(iter(data))
        for path, data in files(made).items()
        if path.startswith("tables/")
    }
    assert kinds == {
        "customers": "dimension",
        "cities": "dimension",
        "products": "dimension",
        "tags": "dimension",
        "prices": "dimension",
        "calendar": "dimension",
        "product_tags": "bridge",
        "orders": "fact",
        "demand": "fact",
        "budget": "fact",
    }
    said = "\n".join(made.inferred)
    for line in (
        (
            "customers is a dimension, because orders.buyer_customer_id leads "
            "to it, by its name"
        ),
        (
            "orders is a fact, because its buyer_customer_id leads to "
            "customers, by its name, and nothing leads to it"
        ),
        (
            "demand is a fact, because it has report_date in its key, and "
            "amounts such as mwh"
        ),
        "orders.product_id leads to products, by its name",
        "customers.city_id leads to cities, by its name",
    ):
        assert line in said
    orders = files(made)["tables/orders.yaml"]
    assert orders["dimensions"]["product"]["to"] == "Products"


WORDS = """
CREATE TABLE dim_product (
    product_key INTEGER PRIMARY KEY, product_code VARCHAR NOT NULL,
    start_date DATE NOT NULL, end_date DATE
);
CREATE TABLE dim_date (date_key INTEGER PRIMARY KEY, full_date DATE);
CREATE TABLE fact_finance (
    finance_key INTEGER, date_key INTEGER REFERENCES dim_date (date_key),
    calendar_year INTEGER, amount DOUBLE
);
CREATE TABLE fact_text (product_key INTEGER, culture VARCHAR);
"""


def test_names_in_capitals_are_read_as_words(tmp_path: pathlib.Path) -> None:
    """`FinanceKey` and `CalendarYear` were measures in a SQL Server mart.

    Nothing found its versions, or a reference without a foreign key either.
    """

    def titled(found: re.Match[str]) -> str:
        return found[0].title().replace("_", "")

    in_capitals = re.sub(r"\b[a-z]+(?:_[a-z]+)+\b", titled, WORDS)
    assert "CalendarYear" in in_capitals
    made = []
    for name, sql in (("words", WORDS), ("capitals", in_capitals)):
        path = database(tmp_path / f"{name}.duckdb", sql)
        made.append(files(importer.project(from_duckdb.read(path), "m")))
    words, capitals = made
    for path in ("product", "finance", "text"):
        one, other = (m[f"tables/{path}.yaml"] for m in (words, capitals))
        for part in ("dimensions", "degenerate_dimensions", "measures"):
            assert list(one.get(part, {})) == list(other.get(part, {}))
        assert one.get("scd_type") == other.get("scd_type")
    assert capitals["tables/product.yaml"]["scd_type"] == 2
    assert list(capitals["tables/finance.yaml"]["measures"]) == ["amount"]
    assert capitals["tables/text.yaml"]["dimensions"] == {
        "product": {
            "to": "Product",
            "required": False,
            "physical_name": "ProductKey",
        }
    }


#: Letters before each column, as in TPC-DS, and no key declared.
LETTERS = """
CREATE TABLE item (
    i_item_sk BIGINT, i_item_id VARCHAR, i_rec_start_date DATE,
    i_rec_end_date DATE
);
CREATE TABLE promotion (p_promo_sk BIGINT, p_item_sk BIGINT, p_name VARCHAR);
CREATE TABLE customer_demographics (cd_demo_sk BIGINT, cd_gender VARCHAR);
CREATE TABLE household_demographics (hd_demo_sk BIGINT, hd_cars INTEGER);
CREATE TABLE store_sales (
    ss_item_sk BIGINT, ss_promo_sk BIGINT, ss_ticket_number BIGINT,
    ss_quantity INTEGER, ss_net_paid DECIMAL(7, 2), loaded TIMESTAMP
);
"""


def test_the_letters_before_each_column_are_seen(
    tmp_path: pathlib.Path,
) -> None:
    """Else `ss_item_sk` and `i_item_sk` have nothing in common.

    All but one of the 24 tables of TPC-DS were dimensions, also its sales.
    """
    path = database(tmp_path / "a.duckdb", LETTERS)
    found = files(importer.project(from_duckdb.read(path), "mart"))
    sales = found["tables/store_sales.yaml"]
    assert sales["fact"] == "StoreSales"
    assert {n: one["to"] for n, one in sales["dimensions"].items()} == {
        "ss_item": "Item",
        "ss_promo": "Promotion",
    }
    assert list(sales["measures"]) == ["ss_quantity", "ss_net_paid"]
    item = found["tables/item.yaml"]
    assert (item["surrogate_key"], item["scd_type"]) == ("i_item_sk", 2)
    # Two tables with a key of one name: neither leads to the other.
    for name in ("customer", "household"):
        table = found[f"tables/{name}_demographics.yaml"]
        assert table["dimension"]
        assert "dimensions" not in table


def test_a_word_before_each_column_is_no_such_letters(
    tmp_path: pathlib.Path,
) -> None:
    """Without `plant_`, a `unit_id_pudl` led to the plants."""
    path = database(
        tmp_path / "a.duckdb",
        """
        CREATE TABLE plants_pudl (
            plant_id_pudl INTEGER PRIMARY KEY, plant_name VARCHAR
        );
        CREATE TABLE boilers (boiler_name VARCHAR, unit_id_pudl INTEGER);
        CREATE TABLE lines (
            order_id INTEGER, order_date DATE, order_total DOUBLE
        );
        CREATE TABLE orders (order_id INTEGER, name VARCHAR);
        """,
    )
    found = files(importer.project(from_duckdb.read(path), "mart"))
    assert "dimensions" not in found["tables/boilers.yaml"]
    assert list(found["tables/lines.yaml"]["dimensions"]) == ["order"]


def test_foreign_keys_count_for_more_than_names(tmp_path: pathlib.Path) -> None:
    """What the database declares is no guess, so a name doesn't change it."""
    path = database(
        tmp_path / "a.duckdb",
        """
        CREATE TABLE shops (shop_id INTEGER PRIMARY KEY);
        CREATE TABLE visits (
            visit_id INTEGER PRIMARY KEY,
            shop_id INTEGER REFERENCES shops (shop_id)
        );
        CREATE TABLE notes (visit_id INTEGER, note VARCHAR);
        """,
    )
    made = importer.project(from_duckdb.read(path), "mart")
    assert "visits is a fact, because it references others" in "\n".join(
        made.inferred
    )


def test_a_long_code_without_a_meaning_is_imported(
    tmp_path: pathlib.Path,
) -> None:
    """Its missing meaning was written as the text `None`, and that failed."""
    code = "disposition_of_investments_in_associated_companies_" * 2
    sql = f"CREATE TABLE dim_a (id INTEGER PRIMARY KEY, c ENUM ('{code}', 'b'))"
    made = importer.project(
        from_duckdb.read(database(tmp_path / "a.duckdb", sql)), "mart"
    )
    [codes] = [d for p, d in files(made).items() if p.startswith("codes/")]
    assert codes["values"] in ([code, "b"], {code: None, "b": None})


def test_two_types_with_the_same_codes_are_not_told_apart(
    tmp_path: pathlib.Path,
) -> None:
    """The catalog has no name for a column's type, so none is made up."""
    path = database(
        tmp_path / "m.duckdb",
        "CREATE TYPE size AS ENUM ('S', 'L'); CREATE TYPE cut AS ENUM ('S', "
        "'L'); CREATE TABLE dim_shirt (shirt_key INTEGER PRIMARY KEY, a size)",
    )
    found = files(importer.project(from_duckdb.read(path), "m"))
    assert found["codes/a.yaml"] == {
        "codes": "A",
        "values": {"S": None, "L": None},
    }


def test_a_unique_index_of_an_expression_is_no_key(
    tmp_path: pathlib.Path,
) -> None:
    """One of columns is, also of a name that needs quotes."""
    path = database(
        tmp_path / "m.duckdb",
        "CREATE TABLE dim_a (a_key INTEGER PRIMARY KEY, code VARCHAR, "
        '"the ""x""" INTEGER); CREATE UNIQUE INDEX i ON dim_a (lower(code)); '
        'CREATE UNIQUE INDEX j ON dim_a (code, "the ""x""")',
    )
    (table,) = from_duckdb.read(path).tables
    assert table.indexes == ["i"]
    assert table.unique == [("j", ["code", 'the "x"'])]


def test_names_in_another_case_are_the_same_names(
    tmp_path: pathlib.Path,
) -> None:
    """The catalog has each name in a constraint as somebody wrote it there."""
    path = database(
        tmp_path / "m.duckdb",
        "CREATE TABLE Dim_Store (Id INTEGER, Code VARCHAR, Size INTEGER, "
        "PRIMARY KEY (ID), UNIQUE (CODE), CHECK (SIZE >= 1 AND size <= 9)); "
        "CREATE TABLE fct_sale (store INTEGER, Number INTEGER, "
        "FOREIGN KEY (STORE) REFERENCES dim_store (id)); "
        "CREATE UNIQUE INDEX u ON FCT_SALE (NUMBER)",
    )
    found = files(importer.project(from_duckdb.read(path), "m"))
    store = found["tables/store.yaml"]
    assert store["natural_key"] == "code"
    assert store["attributes"]["size"] == {
        "type": "integer",
        "minimum": 1,
        "maximum": 9,
        "physical_name": "Size",
    }
    sale = found["tables/sale.yaml"]
    assert list(sale["dimensions"]) == ["store"]
    assert sale["grain_columns"] == ["number"]


@pytest.mark.parametrize(
    ("sql", "schema", "said"),
    [
        (
            "CREATE SCHEMA a; CREATE TABLE a.x (i INT); CREATE TABLE y (i INT)",
            None,
            r"\(a, main\).*--schema",
        ),
        ("CREATE TABLE y (i INTEGER)", "mart", "mart, only in main"),
        ("CREATE VIEW v AS SELECT 1", None, "no tables, only 1 view"),
        ("SELECT 1", None, "there are no tables"),
    ],
)
def test_what_there_is_no_answer_to_is_said(
    tmp_path: pathlib.Path, sql: str, schema: str | None, said: str
) -> None:
    """Which schema, or where the tables are."""
    path = database(tmp_path / "m.duckdb", sql)
    with pytest.raises(ImportFailedError, match=said):
        importer.project(from_duckdb.read(path), "m", schema)


def test_a_file_that_is_no_database_is_named(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """And one that isn't there is not made."""
    other = tmp_path / "notes.txt"
    other.write_text("notes " * 1000, encoding="utf-8")
    nowhere = tmp_path / "nowhere.duckdb"
    for path in (other, nowhere):
        command = ["import", "duckdb", str(path), "--out", str(tmp_path / "m")]
        assert cli.main(command) == cli.EXIT_USAGE
        assert f"{path} cannot be read" in capsys.readouterr().err
    assert not nowhere.exists()
    assert not (tmp_path / "m").exists()


def test_without_duckdb_it_says_where_to_install_varda(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not a dependency: whoever has the file has it."""
    monkeypatch.setitem(sys.modules, "duckdb", None)
    with pytest.raises(ImportFailedError, match="environment"):
        from_duckdb.read("mart.duckdb")


def test_a_duckdb_that_does_not_say_enough_is_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In 1.0 the catalog has a foreign key without the table it leads to."""
    path = database(tmp_path / "m.duckdb", FROM_QUERIES)
    monkeypatch.setattr(duckdb, "__version__", "1.0.0")
    with pytest.raises(ImportFailedError, match=r"DuckDB 1\.1 or later"):
        from_duckdb.read(path)


def test_sqlalchemy_is_not_needed(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody with a DuckDB file may have neither it nor a use for it."""
    path = database(tmp_path / "m.duckdb", BY_HAND)
    monkeypatch.setitem(sys.modules, "sqlalchemy", None)
    made = importer.project(from_duckdb.read(path), "m")
    assert "tables/order.yaml" in made.files
