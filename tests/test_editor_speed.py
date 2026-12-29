"""The editor in a large project: a file that didn't change is read once."""

from __future__ import annotations

import pathlib
import shutil
from typing import Any

import pytest
import yaml

from varda.project import source
from varda.project.editor import Editor

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
TABLE = "tables/product.yaml"


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    """Copy an example, to change it."""
    return shutil.copytree(EXAMPLES / "retail", tmp_path / "mart")


@pytest.fixture
def composed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """List each text that is read as YAML from here on."""
    source._parsed.cache_clear()
    read: list[str] = []
    compose = yaml.compose

    def noted(text: str, **options: Any) -> object:
        read.append(text)
        return compose(text, **options)

    monkeypatch.setattr(yaml, "compose", noted)
    return read


def test_only_what_changed_is_read_again(
    root: pathlib.Path, composed: list[str]
) -> None:
    """With 380 tables, opening one took 4 seconds, nearly all of it this."""
    editor = Editor(root)
    editor.project()
    assert len(composed) > 1
    data = editor.table(TABLE)["data"]
    composed.clear()

    editor.project()
    assert composed == []

    data["description"] = "Something else."
    text = editor.preview(TABLE, data, TABLE)["text"]
    assert text in composed
    # The rest is how it gets there from the file, comments included.
    assert all(one.startswith("dimension: Product\n") for one in composed)


def test_a_change_made_elsewhere_is_seen(root: pathlib.Path) -> None:
    """At once, and also when it is undone to what was there before."""
    editor = Editor(root)
    path = root / TABLE
    before = path.read_text(encoding="utf-8")

    def said() -> str:
        found = editor.project()["tables"]
        [one] = [t for t in found if t["file"] == TABLE]
        return str(one["description"])

    was = said()
    data = yaml.safe_load(before)
    data["description"] = "By hand."
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    assert said() == "By hand."
    path.write_text(before, encoding="utf-8")
    assert said() == was


def test_nobody_changes_what_is_kept() -> None:
    """Defaults are filled in after reading, which must not stay."""
    text = "a: {b: [1, {c: 1.10}]}\na: 2\n"
    first = source.parse(pathlib.Path("one.yaml"), text)
    first.data["a"]["b"][1]["c"] = "changed"
    first.data["a"]["b"].append("more")
    first.data["new"] = True
    first.lines.clear()
    first.problems.clear()
    again = source.parse(pathlib.Path("two.yaml"), text)
    assert again.path == pathlib.Path("two.yaml")
    assert again.data == {"a": {"b": [1, {"c": 1.1}]}}
    assert source.as_text(again.data["a"]["b"][1]["c"]) == "1.10"
    assert again.lines
    assert [p.line for p in again.problems] == [2]
