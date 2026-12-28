"""Conformed dimensions out of an installed Python package."""

from __future__ import annotations

import json
import sys
import zipfile
from typing import TYPE_CHECKING

import pytest

from varda import api
from varda.project import browser, packages, site, web

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

CUSTOMER = """\
dimension: Customer
description: Who buys.
scd_type: 1
natural_key: number
attributes: {number: text(20), kind: CustomerKind}
"""
KIND = """\
codes: CustomerKind
description: What a customer is.
values: {PERSON: {title: Person, source_value: person}, FIRM: Company}
"""
SALE = """\
fact: Sale
description: A sale.
fact_type: transaction
grain: one row per order
grain_columns: [order_number]
dimensions: {customer: Customer}
degenerate_dimensions: {order_number: text(20), sold_to: CustomerKind}
measures: {amount: {type: money, additivity: additive}}
"""
#: What a package does when it is imported, which nothing here should.
RUNS = "raise RuntimeError('this package was run')\n"


def write(root: pathlib.Path, files: Mapping[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


@pytest.fixture
def installed(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> pathlib.Path:
    """Install a package with a project in it; give where packages are."""
    there = tmp_path / "site-packages"
    model = {
        "varda.yaml": "name: core\ntypes: {money: {type: 'decimal(9,2)', "
        "unit: EUR}}\n",
        "tables/customer.yaml": CUSTOMER,
        "codes/customer_kind.yaml": KIND,
    }
    write(there, {f"acme_core/model/{k}": v for k, v in model.items()})
    write(there, {"acme_core/__init__.py": RUNS})
    monkeypatch.setattr(sys, "path", [str(there), *sys.path])
    return there


@pytest.fixture
def mart(installed: pathlib.Path) -> pathlib.Path:
    root = installed.parent / "work" / "mart"
    write(root, {"tables/sale.yaml": SALE})
    return share(root, "package:acme_core/model")


def share(root: pathlib.Path, *said: str) -> pathlib.Path:
    settings = f"name: mart\nshared: {json.dumps(said)}\n"
    write(root, {"varda.yaml": settings})
    return root


def found(root: pathlib.Path) -> list[str]:
    return [i.message for i in api.check(api.load(root)).issues]


def test_a_mart_uses_what_a_package_has(
    mart: pathlib.Path, installed: pathlib.Path
) -> None:
    """Its tables, code lists and types, and nothing says where it is."""
    assert not found(mart)
    model = api.load(mart)
    table = model.table("Customer")
    assert table is not None
    assert table.origin == "package:acme_core/model"
    made = api.generate(model).artifacts
    assert 'CREATE TABLE "mart"."dim_customer"' in made["sql/mart.sql"]
    assert '"amount" NUMERIC(9, 2)' in made["sql/mart.sql"]
    assert "CUSTOMER_KIND_FROM_SOURCE" in made["python/mart.py"]
    pages = site.build(model)
    for text in (*made.values(), *pages.values()):
        assert str(installed) not in str(text)
        assert "site-packages" not in str(text)


def test_what_is_wrong_in_a_package_is_said_of_it(
    mart: pathlib.Path, installed: pathlib.Path
) -> None:
    write(
        installed / "acme_core/model",
        {"tables/customer.yaml": CUSTOMER.replace("number: text", "nr: text")},
    )
    subjects = [str(i.subject) for i in api.check(api.load(mart)).issues]
    assert any(
        s.startswith("package:acme_core/model/tables/customer.yaml")
        for s in subjects
    ), subjects


@pytest.mark.parametrize(
    ("said", "message"),
    [
        ("package:acme-core/model", "write package:acme_core/model"),
        ("package:nowhere/model", "there is no package nowhere where varda"),
        ("package:", "there is no package here where varda runs"),
        ("package:json.tool/model", "there is no package json.tool"),
        ("package:acme_core", "in it is no varda.yaml"),
        ("package:acme_core/models", "in models of it is no varda.yaml"),
        ("package:acme_core/../x", "write a folder inside the package"),
        ("pkg:acme_core/model", "write package:acme_core/model"),
    ],
)
def test_a_package_that_cannot_be_used_is_said(
    mart: pathlib.Path, said: str, message: str
) -> None:
    share(mart, said)
    assert any(message in x for x in found(mart)), found(mart)


def test_a_distribution_leads_to_what_it_is_imported_as() -> None:
    assert packages.find("package:PyYAML/model")[1].endswith(
        "write package:yaml/model"
    )


def test_a_package_in_a_zip_file_is_said(
    mart: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    packed = tmp_path / "packed.zip"
    with zipfile.ZipFile(packed, "w") as out:
        out.writestr("acme_zip/__init__.py", "")
        out.writestr("acme_zip/model/varda.yaml", "name: core\n")
    sys.path.insert(0, str(packed))
    share(mart, "package:acme_zip/model")
    assert any("as a zip file" in x for x in found(mart))


def test_a_package_of_a_family_is_found(
    mart: pathlib.Path, installed: pathlib.Path
) -> None:
    """``acme`` has no code of its own, and more than one folder."""
    write(installed.parent / "more", {"acme/other/__init__.py": RUNS})
    sys.path.insert(0, str(installed.parent / "more"))
    (installed / "acme").mkdir()
    (installed / "acme_core").rename(installed / "acme" / "core")
    share(mart, "package:acme.core/model")
    assert not found(mart)


def test_a_package_that_runs_code_is_not_run_for_one_inside(
    installed: pathlib.Path,
) -> None:
    where, wrong = packages.find("package:acme_core.model")
    assert (where, wrong) == (installed / "acme_core" / "model", "")


def test_a_package_shares_in_turn(
    mart: pathlib.Path, installed: pathlib.Path
) -> None:
    """From a folder beside it and by its name, and each counts once."""
    write(
        installed,
        {
            "acme_sales/__init__.py": RUNS,
            "acme_sales/model/varda.yaml": "name: sales\n"
            "shared: [../base, 'package:acme_core/model']\n",
            "acme_sales/base/varda.yaml": "name: base\n",
            "acme_sales/base/tables/region.yaml": CUSTOMER.replace(
                "Customer", "Region"
            ).replace(", kind: RegionKind", ""),
        },
    )
    share(mart, "package:acme_sales/model", "package:acme_core/model")
    assert not found(mart)
    project = api.load(mart).project
    assert project is not None
    assert list(project.shared.projects) == [
        "package:acme_sales/model",
        "package:acme_sales/base",
        "package:acme_core/model",
    ]


def test_the_editor_on_a_website_has_the_package_too(
    mart: pathlib.Path, installed: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Where nothing is installed, and with a sibling of the package's."""
    core = installed / "acme_core/model"
    write(
        core,
        {
            "varda.yaml": (core / "varda.yaml").read_text(encoding="utf-8")
            + BASE
        },
    )
    write(installed, {"acme_core/base/varda.yaml": "name: base\n"})
    project = api.load(mart).project
    assert project is not None
    given = json.loads(json.dumps(web.bundle(project, browser.Origin())))
    assert given["root"] == "."
    assert ".packages/acme_core/model/tables/customer.yaml" in given["files"]
    assert ".packages/acme_core/base/varda.yaml" in given["files"]
    assert not any("site-packages" in rel for rel in given["files"])
    sys.path.remove(str(installed))
    session = browser.start(str(tmp_path / "home"), json.dumps(given), "{}")
    said = json.loads(browser.ask(session, "GET", "/api/project", "{}"))
    assert said["status"] == 200, said
    assert [t["name"] for t in said["found"]["shared"]] == ["Customer"]
    assert not said["found"]["broken"]
    changes = json.loads(browser.ask(session, "GET", "/api/changes", "{}"))
    assert changes["found"]["changes"] == []


BASE = "shared: [../base]\n"
