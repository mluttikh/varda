"""What a word means, from one source: the terminal, assistants, the site."""

from __future__ import annotations

import json
import pathlib
import re

import pytest

from varda import api, cli, mcp
from varda.project import explain, site

EXAMPLES = pathlib.Path(__file__).parents[1] / "examples"


@pytest.mark.parametrize(
    ("asked", "names"),
    [
        ("grain", ["Grain"]),
        ("Kimball: facts", ["Measures"]),
        ("measure", ["Measures"]),
        ("scd", ["SCD type"]),
        ("type 2", ["SCD type"]),
        ("semi-additive", ["Additivity"]),
        ("outrigger", ["Referenced dimensions"]),
        ("NOT NULL", ["Required"]),
        ("degenerate", ["Degenerate dimensions"]),
    ],
)
def test_a_word_is_found_by_any_of_its_names(
    asked: str, names: list[str]
) -> None:
    """Its title, its formal name, a part of either, or one of its values."""
    assert [one.name for one in explain.find(asked)[0]] == names


def test_what_is_not_there_gets_names_that_look_like_it() -> None:
    assert explain.find("grian") == ([], ["Grain"])
    assert explain.find(" ") == ([], [])


def test_the_command_explains_a_word_and_a_rule(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    """Also outside a project: whoever reads about a rule may have none."""
    monkeypatch.chdir(tmp_path)
    assert cli.main(["explain", "scd", "type"]) == 0
    said = capsys.readouterr().out
    assert said.startswith("SCD type (Kimball: slowly changing dimension)")
    assert "  Type 1: overwrite: Only the latest value is kept.\n" in said
    assert said.endswith("/varda/building-blocks/#scd-type\n")

    assert cli.main(["explain", "v204"]) == 0
    said = capsys.readouterr().out
    assert said.startswith("V204 (error)\n\nGrain columns locate a row.")
    assert said.endswith("/varda/reference/rules/#v204\n")

    assert cli.main(["explain", "grian"]) == 1
    assert "Did you mean: Grain?" in capsys.readouterr().err

    assert cli.main(["explain"]) == 0
    said = capsys.readouterr().out
    assert all(word.name in said for word in explain.words().values())


def test_an_assistant_gets_the_same_text_and_its_address() -> None:
    server = mcp.Server(EXAMPLES / "retail")
    word = explain.words()["grain"]
    assert server.call("explain", {"word": "grain"})["explanations"] == [
        {
            "name": "Grain",
            "formal_name": "Kimball: grain",
            "explanation": word.text,
            "read_more": word.page,
        }
    ]
    (rule,) = server.call("explain", {"word": "V204"})["explanations"]
    assert rule["severity"] == "error"
    listed = server.call("explain", {})["words"]
    assert len(listed) == len(explain.words())
    with pytest.raises(mcp.ToolError, match="Did you mean: Grain"):
        server.call("explain", {"word": "grian"})


def test_the_site_explains_its_words() -> None:
    """Each mark leads to the page about its word, and has its text."""
    model = api.load(EXAMPLES / "logistics")
    files = site.build(model)
    script = files["assets/words.js"]
    said = json.loads(
        script.removeprefix("window.VARDA_WORDS = ").rstrip(";\n")
    )

    def marks(page: str) -> list[str]:
        found = re.findall(
            r'<a class="explain" data-word="([^"]+)" href="([^"]+)"',
            files[page],
        )
        assert all(explain.words()[w].page == to for w, to in found)
        assert all(w in said for w, _ in found)
        return [w for w, _ in found]

    assert marks("tables/shipment.html") == [
        "fact",
        "grain",
        "fact-type",
        "meaning",
        "measures",
        "additivity",
        "dimensions",
        "degenerate-dimensions",
    ]
    assert marks("tables/carrier.html") == [
        "dimension",
        "natural-key",
        "scd-type",
        "meaning",
    ]
    # The list beside the page has the names only.
    assert '<a href="#measures">Measures</a>' in files["tables/shipment.html"]


def test_the_page_beside_the_form_has_no_marks_of_its_own() -> None:
    """The form explains the same words, a hand's breadth away."""
    model = api.load(EXAMPLES / "logistics")
    assert "data-word" not in site.preview(model, model.tables[0])
