"""The first page of a project with hundreds of tables, and of a small one."""

from __future__ import annotations

import pathlib
import re
import shutil

import pytest

from varda import api
from varda.project import server, site, words
from varda.project.editor import Editor

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    """Copy an example, to change it."""
    return shutil.copytree(EXAMPLES / "retail", tmp_path / "mart")


def _home(root: pathlib.Path) -> str:
    return site.build(api.load(root))["index.html"]


def _links(page: str) -> set[str]:
    """List the tables the cards lead to."""
    return set(re.findall(r'<li class="card"><a href="([^"]+)"', page))


def test_many_tables_are_in_groups_that_are_closed(
    root: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All open, 380 tables were 129 screens."""
    small = _home(root)
    assert '<details class="group"' not in small
    monkeypatch.setattr(site, "MANY", 3)
    large = _home(root)
    groups = re.findall(r'<details class="group"[^>]*>', large)
    assert groups == ['<details class="group">'] * 3
    counts = re.findall(r'<span class="count">(\d+)</span>', large)
    assert counts == ["2", "5", "1"]
    assert _links(large) == _links(small) != set()


def test_what_opens_a_group_holds_no_link(
    root: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A click on it would go somewhere and open the group as well."""
    monkeypatch.setattr(site, "MANY", 3)
    for example in (root, EXAMPLES / "logistics"):
        page = _home(example)
        heads = re.findall(
            r'<details class="group"><summary>(.*?)</summary>', page, re.DOTALL
        )
        assert heads
        assert not [head for head in heads if "<a " in head]


@pytest.mark.parametrize(
    ("text", "first"),
    [
        ("One row a day. With more.", "One row a day."),
        ("Imports at a U.S. border. More.", "Imports at a U.S. border."),
        ("Made by U.S. Steel. More.", "Made by U.S. Steel."),
        ("A code, e.g. A or B. More.", "A code, e.g. A or B."),
        ("No full\n stop", "No full stop"),
        ("", ""),
    ],
)
def test_a_list_shows_the_first_sentence(text: str, first: str) -> None:
    """Not a piece of it: a full stop also ends an abbreviation."""
    assert words.first_sentence(text) == first


def test_the_rest_of_a_description_is_on_its_own_page(
    root: pathlib.Path,
) -> None:
    """The lists are shorter, and nothing is lost."""
    path = root / "tables" / "product.yaml"
    text = path.read_text(encoding="utf-8")
    old = "description: A sellable item.\n"
    assert old in text
    new = "description: A sellable item. Bundles have a row too.\n"
    path.write_text(text.replace(old, new), encoding="utf-8")
    model = api.load(root)
    pages = site.build(model)
    product = model.table("Product")
    assert product is not None
    assert "Bundles have" not in pages["index.html"]
    assert "Bundles have" in pages[site.page_of(product)]
    [table] = [
        t for t in Editor(root).project()["tables"] if t["name"] == "Product"
    ]
    assert table["short"] == "A sellable item."
    assert table["description"].endswith("Bundles have a row too.")


def test_the_filter_comes_with_the_bus_matrix(root: pathlib.Path) -> None:
    """The site asks for its script where there is one, the editor always."""
    pages = site.build(api.load(root))
    script = "assets/matrix.js"
    assert script in pages
    for at, page in pages.items():
        if at.endswith(".html"):
            has = '<table class="matrix">' in page
            assert (script in page) == has, at
    assert "matrix.js" in site.editor()
    for name in site.EDITS:
        assert (server.STATIC / name).is_file()
