"""The copy of termloom's design kit, and how the pages use it."""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
import sys

import pytest

from varda import api
from varda.project import site

ROOT = pathlib.Path(__file__).parents[1]
OWN = [site.STATIC / "site.css", site.STATIC / "edit.css"]


def _plain(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def test_the_copy_is_as_termloom_made_it() -> None:
    """A colour is changed in termloom, and comes here with one command."""
    kit = json.loads((site.KIT / "kit.json").read_text(encoding="utf-8"))
    names = {f.name for f in site.KIT.iterdir()}
    assert names == {*kit["files"], "kit.json"}
    for name, checksum in kit["files"].items():
        text = (site.KIT / name).read_text(encoding="utf-8")
        found = hashlib.sha256(text.encode()).hexdigest()
        assert found == checksum, f"{name}: run scripts/design_kit.py"


@pytest.mark.parametrize("sheet", OWN, ids=lambda f: f.stem)
def test_no_colour_corner_or_font_size_of_our_own(sheet: pathlib.Path) -> None:
    css = _plain(sheet.read_text(encoding="utf-8"))
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b(?=[^{}]*\})", css)
    assert not re.findall(r"\b(?:rgba?|hsla?|oklch|oklab)\(", css)
    corners = re.findall(r"border-radius:\s*([^;}]+)", css)
    assert not [c for c in corners if re.search(r"\d(?:px|em|rem)", c)]
    assert not re.findall(r"font(?:-size)?:\s*[\d.]+(?:px|rem)", css)
    assert "prefers-color-scheme" not in css


@pytest.mark.parametrize("sheet", OWN, ids=lambda f: f.stem)
def test_every_token_used_is_in_the_kit(sheet: pathlib.Path) -> None:
    """A name that doesn't exist is no colour at all, and nothing says so."""
    tokens = (site.KIT / "tokens.css").read_text(encoding="utf-8")
    known = set(re.findall(r"(--[\w-]+):", tokens))
    used = re.findall(r"var\((--[\w-]+)", sheet.read_text(encoding="utf-8"))
    assert set(used) <= known


def test_a_kind_colours_its_badge_and_nothing_else() -> None:
    """The editor's form is of a kind as well, and stays as it is."""
    css = _plain(OWN[0].read_text(encoding="utf-8"))
    for kind in ("fact", "dimension", "bridge"):
        found = re.findall(rf"([^{{}}]*\.{kind}\b[^{{}}]*)\{{", css)
        assert found
        for selector in found:
            assert re.search(r"\.(badge|mark|here)\b", selector), selector


def test_a_page_has_the_kit_and_needs_nothing_from_elsewhere() -> None:
    pages = site.build(api.load(ROOT / "examples" / "logistics"))
    css = pages["assets/site.css"]
    for name in ("tokens.css", "parts.css", "frame.css"):
        assert (site.KIT / name).read_text(encoding="utf-8") in css
    assert "url(" not in css
    assert "@import" not in css
    shipment = pages["tables/shipment.html"]
    assert '<span class="badge fact">Fact</span>' in shipment
    assert '<span class="badge s-draft"><svg class="icon"' in shipment


def test_a_newer_kit_comes_with_one_command(tmp_path: pathlib.Path) -> None:
    script = ROOT / "scripts" / "design_kit.py"

    def run(folder: pathlib.Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - this very interpreter
            [sys.executable, str(script), str(folder), "--check"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    assert run(site.KIT).returncode == 0
    newer = json.loads((site.KIT / "kit.json").read_text(encoding="utf-8"))
    newer["version"] = "newer"
    (tmp_path / "kit.json").write_text(json.dumps(newer), encoding="utf-8")
    found = run(tmp_path)
    assert found.returncode == 1
    assert "run python scripts/design_kit.py" in found.stdout
