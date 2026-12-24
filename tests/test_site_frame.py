"""What is around each page of the site: the frame termloom's website has."""

from __future__ import annotations

import dataclasses
import pathlib
import re
import shutil
from typing import TYPE_CHECKING

import pytest

from varda import __version__, api
from varda.project import site

if TYPE_CHECKING:
    from varda.snapshot import Model

EXAMPLES = pathlib.Path(__file__).parents[1] / "examples"


@pytest.fixture(scope="module")
def model() -> Model:
    return api.load(EXAMPLES / "logistics")


@pytest.fixture(scope="module")
def pages(model: Model) -> dict[str, str]:
    return {k: v for k, v in site.build(model).items() if k.endswith(".html")}


def _switch(page: str) -> list[tuple[str, str, bool]]:
    """Read the switch: each side's name, where it goes, and which is on."""
    found = re.search(r'<nav class="site-switch".*?</nav>', page)
    sides = re.findall(
        r'<a href="([^"]*)"([^>]*)>(\w+)</a>', found[0] if found else ""
    )
    return [(name, at, "aria-current" in rest) for at, rest, name in sides]


def test_every_page_has_the_frame(pages: dict[str, str]) -> None:
    for at, page in pages.items():
        for part in (
            '<header class="top">',
            'class="theme-toggle',
            'class="theme-switch',
            '<footer class="wrap foot">',
            "assets/theme.js",
        ):
            assert page.count(part) == 1, (at, part)
        assert page.count('<nav class="crumbs"') == (at != "index.html"), at
        assert f"made with varda {__version__}" in page
        assert page.count("<h1>") == 1, at


def test_the_switch_goes_to_the_vocabularys_website(
    model: Model, pages: dict[str, str]
) -> None:
    pinned = model.registry.pinned
    assert pinned is not None
    [digest] = pinned.digests
    assert digest.site
    assert _switch(pages["tables/shipment.html"]) == [
        ("Vocabulary", digest.site, False),
        ("Data", "../index.html", True),
    ]
    assert f"meaning from {digest.title}" in pages["index.html"]


@pytest.mark.parametrize("case", ["several", "no site"])
def test_the_switch_goes_to_the_terms_used(
    monkeypatch: pytest.MonkeyPatch, model: Model, case: str
) -> None:
    """With several vocabularies, or one without a website."""
    pinned = model.registry.pinned
    assert pinned is not None
    [digest] = pinned.digests
    digests = [digest, digest]
    if case == "no site":
        digests = [dataclasses.replace(digest, site=None)]
    changed = dataclasses.replace(pinned, digests=tuple(digests))
    monkeypatch.setattr(model.registry, "pinned", changed)
    made = site.Site(model)
    assert _switch(made._switch("../", "Shipment")) == [
        ("Vocabulary", "../vocabulary.html", False),
        ("Data", "../index.html", True),
    ]
    assert _switch(made._switch("", "vocabulary")) == [
        ("Vocabulary", "vocabulary.html", True),
        ("Data", "index.html", False),
    ]


def test_without_a_vocabulary_there_is_no_switch() -> None:
    home = site.build(api.load(EXAMPLES / "retail"))["index.html"]
    assert "site-switch" not in home
    assert 'placeholder="Search tables"' in home


def test_what_a_reader_looks_up_is_beside_the_table(
    pages: dict[str, str],
) -> None:
    page = pages["tables/shipment.html"]
    box = page[page.index('<aside class="facts-box"') : page.index("</aside>")]
    assert re.findall(r"<dt>(.*?)</dt>", box) == [
        "Folder",
        "Owner",
        "Source system",
        "In the database",
    ]
    assert '<a href="../fields/ownership-owner.html#' in box
    assert "<code>fct_shipment</code>" in box


def test_on_this_page_leads_to_each_part(pages: dict[str, str]) -> None:
    for at, page in pages.items():
        ids = re.findall(r'\bid="([^"]+)"', page)
        assert len(ids) == len(set(ids)), at
        if at.startswith("tables/"):
            rail = page[page.index('<nav class="rail"') :].split("</nav>")[0]
            to = re.findall(r'href="#([^"]+)"', rail)
            assert len(to) >= 3, at
            assert set(to) <= set(ids), at


def test_a_part_and_a_column_of_one_name_have_their_own_address(
    tmp_path: pathlib.Path,
) -> None:
    root = tmp_path / "logistics"
    shutil.copytree(EXAMPLES / "logistics", root)
    table = root / "tables" / "transport" / "shipment.yaml"
    if not table.is_file():
        [table] = root.rglob("shipment.yaml")
    text = table.read_text(encoding="utf-8")
    assert "measures:\n" in text
    more = (
        "measures:\n  measures: {type: integer, additivity: additive, "
        "unit: '1', description: How many were taken.}\n"
    )
    text = text.replace("measures:\n", more, 1)
    table.write_text(text, encoding="utf-8")
    page = site.build(api.load(root))["tables/shipment.html"]
    assert 'href="#measures-part">Measures</a>' in page
    assert '<li id="measures">' in page
