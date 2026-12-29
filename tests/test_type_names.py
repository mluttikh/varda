"""What a code list's own type is called in the database."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from varda import api, gen_sqlalchemy
from varda.gen_sql import GenerationError
from varda.gen_sql import generate as generate_sql
from varda.project import changes, editor, reader

if TYPE_CHECKING:
    import pathlib

CODES = """\
codes: CustomerId
description: What a customer is known by.
physical_name: customerid
values: {VAT: VAT number, KVK: Chamber of Commerce number}
"""
DERIVED = CODES.replace("physical_name: customerid\n", "")
CUSTOMER = """\
dimension: Customer
description: Who orders.
scd_type: 1
natural_key: number
attributes: {number: text(20), known_by: CustomerId}
"""
NATIVE = "name: mart\noptions: {enums: native}\n"
FILE = "codes/customer_id.yaml"


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    write(tmp_path, "varda.yaml", NATIVE)
    write(tmp_path, "tables/customer.yaml", CUSTOMER)
    write(tmp_path, FILE, CODES)
    return tmp_path


def write(root: pathlib.Path, file: str, text: str) -> None:
    (root / file).parent.mkdir(parents=True, exist_ok=True)
    (root / file).write_text(text, encoding="utf-8")


def test_the_type_has_the_name_and_nothing_else_does(
    root: pathlib.Path,
) -> None:
    model = api.load(root)
    assert not api.check(model).issues
    sql = generate_sql(model, enums="native")
    assert 'CREATE TYPE "mart"."customerid" AS ENUM (' in sql
    assert '"known_by" "mart"."customerid"' in sql
    assert "customer_id" not in sql
    module = gen_sqlalchemy.generate(model, enums="native")
    assert 'name="customerid"' in module
    assert "class CustomerId(enum.StrEnum):" in module


def test_without_a_name_it_is_derived(root: pathlib.Path) -> None:
    write(root, FILE, DERIVED)
    sql = generate_sql(api.load(root), enums="native")
    assert 'CREATE TYPE "mart"."customer_id" AS ENUM (' in sql


def test_codes_stored_as_text_know_no_type(root: pathlib.Path) -> None:
    named = api.load(root)
    said = generate_sql(named), gen_sqlalchemy.generate(named)
    write(root, FILE, DERIVED)
    plain = api.load(root)
    assert said == (generate_sql(plain), gen_sqlalchemy.generate(plain))


@pytest.mark.parametrize("table", ["customer_id", "Customer_ID"])
def test_a_name_a_table_has_can_be_changed(
    root: pathlib.Path, table: str
) -> None:
    write(root, "tables/customer.yaml", f"{CUSTOMER}physical_name: {table}\n")
    write(root, FILE, DERIVED)
    with pytest.raises(
        GenerationError, match=r"already table customer_id; .* physical_name:"
    ):
        generate_sql(api.load(root), enums="native")
    write(root, FILE, CODES)
    assert '"customerid" AS ENUM' in generate_sql(
        api.load(root), enums="native"
    )


def test_two_lists_cannot_say_one_name(root: pathlib.Path) -> None:
    other = CODES.replace("CustomerId", "Other").replace(
        "customerid", "CustomerID"
    )
    write(root, "codes/other.yaml", other)
    extra = CUSTOMER.replace("CustomerId}", "CustomerId, other: Other}")
    write(root, "tables/customer.yaml", extra)
    with pytest.raises(GenerationError, match="the type of CustomerId"):
        generate_sql(api.load(root), enums="native")


def test_a_shared_list_keeps_its_name(tmp_path: pathlib.Path) -> None:
    core, mart = tmp_path / "core", tmp_path / "mart"
    write(core, "varda.yaml", "name: core\n")
    write(core, FILE, CODES)
    write(mart, "varda.yaml", f"{NATIVE}shared: [../core]\n")
    write(mart, "tables/customer.yaml", CUSTOMER)
    sql = generate_sql(api.load(mart), enums="native")
    assert 'CREATE TYPE "mart"."customerid" AS ENUM (' in sql


@pytest.mark.parametrize(
    ("settings", "codes", "expected"),
    [
        (NATIVE, DERIVED, [("customer_id", "known_by")]),
        (NATIVE, CODES, []),
        ("name: mart\n", DERIVED, []),
    ],
)
def test_another_name_for_the_list_says_what_the_type_becomes(
    root: pathlib.Path,
    settings: str,
    codes: str,
    expected: list[tuple[str, str]],
) -> None:
    write(root, "varda.yaml", settings)
    write(root, FILE, codes)
    change = changes.rename(reader.load(root), FILE, "KnownBy", "")
    assert change.physical == expected


def test_the_form_keeps_and_writes_it(root: pathlib.Path) -> None:
    edit = editor.Editor(root)
    given = edit.table(FILE)
    assert given["data"]["physical_name"] == "customerid"
    given["data"]["physical_name"] = "customer_kind"
    edit.save(FILE, given["data"], given["hash"])
    written = (root / FILE).read_text(encoding="utf-8")
    assert written == CODES.replace("customerid", "customer_kind")
