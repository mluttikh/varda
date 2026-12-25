"""The drawings in the documentation.

A page takes the SVG file in, so it has to be safe to put into a page, to say
what it shows to who can't see it, and to have the colours of the design kit.
"""

from __future__ import annotations

import pathlib
import re
from xml.etree import ElementTree as ET

import pytest

ROOT = pathlib.Path(__file__).parents[1]
PAGE = (ROOT / "docs" / "building-blocks.md").read_text(encoding="utf-8")
CSS = (ROOT / "docs" / "stylesheets" / "pictures.css").read_text(
    encoding="utf-8"
)
KIT = ROOT / "src" / "varda" / "project" / "static" / "kit" / "tokens.css"
PICTURES = sorted((ROOT / "docs" / "pictures").glob("*.svg"))


@pytest.mark.parametrize("file", PICTURES, ids=lambda file: file.stem)
def test_a_picture_says_what_it_shows(file: pathlib.Path) -> None:
    said = file.read_text(encoding="utf-8")
    assert (
        f'<div class="picture">\n--8<-- "docs/pictures/{file.name}"\n</div>'
        in PAGE
    )
    # An empty line would end the drawing in Markdown.
    assert "\n\n" not in said
    svg = ET.fromstring(said)  # noqa: S314 - a file of our own
    tags = {e.tag.rpartition("}")[2] for e in svg.iter()}
    assert not tags & {"script", "style", "foreignObject", "image"}
    assert svg.get("role") == "img"
    assert len(svg.get("aria-label", "")) > 60
    # As wide as a phone, so that its text stays readable there.
    assert svg.get("viewBox", "").startswith("0 0 360 ")
    for classes in re.findall(r'class="([^"]+)"', said):
        assert all(f".{one}" in CSS for one in classes.split()), classes


def test_the_pictures_have_the_colours_of_the_kit() -> None:
    kit = KIT.read_text(encoding="utf-8")
    assert set(re.findall(r"#[0-9a-f]{6}", CSS)) <= set(
        re.findall(r"#[0-9a-f]{6}", kit)
    )
