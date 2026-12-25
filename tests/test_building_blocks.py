"""The page that explains each word, and the examples beside the rules.

A page that is wrong about the tool is worse than none, so what these say is
tried: each piece of YAML goes into the example project it is about, and the
SQL has to be what comes out.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import pathlib
import re
import shutil
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import duckdb
import pytest
import yaml

from varda import api, cli
from varda.ext import DOCS, Rule, Severity
from varda.project import fields, reader
from varda.project.editor import Editor

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from varda.ext import Issue

ROOT = pathlib.Path(__file__).parents[1]
PAGE = (ROOT / "docs" / "building-blocks.md").read_text(encoding="utf-8")
SECTIONS = dict(
    re.findall(r"^### (.+)\n([\s\S]*?)(?=^##|\Z)", PAGE, re.MULTILINE)
)
EXAMPLES = ("retail", "logistics", "snowflake")
RULES = yaml.safe_load(
    (ROOT / "scripts" / "rule_examples.yaml").read_text(encoding="utf-8")
)


def words() -> Iterator[Mapping[str, Any]]:
    """List each word the page explains, as the form has it."""
    for declared in (fields.kinds(), *fields.core().values()):
        for one in declared.values():
            told = dataclasses.asdict(one)
            for said in (told, *({**told, **o} for o in one.on.values())):
                if said["formal"] and (
                    said is told or said["formal"] != one.formal
                ):
                    yield said


def slug(name: str) -> str:
    """Make the anchor the documentation gives a heading."""
    return re.sub(r"[\s-]+", "-", re.sub(r"[^\w\s-]", "", name.lower()))


def blocks(language: str) -> list[str]:
    """Find the pieces of code of one language, without their indent."""
    found = re.findall(
        rf"^( *)```{language}\n([\s\S]*?)^ *```$", PAGE, re.MULTILINE
    )
    return [
        re.sub(rf"^{indent}", "", text, flags=re.MULTILINE)
        for indent, text in found
    ]


def over(old: Any, new: Any) -> Any:
    """Lay one piece of a table over the whole of it."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return new
    return {**old, **{k: over(old.get(k), v) for k, v in new.items()}}


def put(root: pathlib.Path, text: str) -> bool:
    """Lay a piece over its table, and say whether the project has it."""
    said = yaml.safe_load(text)
    kind = next(iter(said))
    for path in (root / "tables").rglob("*.yaml"):
        table = yaml.safe_load(path.read_text(encoding="utf-8"))
        if table.get(kind) == said[kind]:
            laid = yaml.safe_dump(over(table, said), sort_keys=False)
            path.write_text(laid, encoding="utf-8")
            return True
    return False


def found(root: pathlib.Path) -> tuple[Issue, ...]:
    """Check a project."""
    return api.check(reader.load(root).model).issues


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Put every piece of the page in its example, and generate."""
    out: list[str] = []
    left = blocks("yaml")
    assert len(left) > 5
    for name in EXAMPLES:
        root = tmp_path_factory.mktemp("page") / name
        shutil.copytree(ROOT / "examples" / name, root)
        left = [text for text in left if not put(root, text)]
        model = reader.load(root).model
        assert not api.check(model).errors, name
        out += api.generate(model).artifacts.values()
    assert not left, "about a table that no example has"
    return "\n".join(out)


def test_each_word_is_explained_in_full() -> None:
    """Whoever clicks *Read more* begins with the sentences they had."""
    found = list(words())
    assert sorted(w["title"] for w in found) == sorted(SECTIONS)
    for word in found:
        title, text = word["title"], SECTIONS[word["title"]]
        assert word["read"] == f"building-blocks.md#{slug(title)}"
        assert len(word["help"]) <= 160, title
        assert text.startswith(f"\n{word['help']}\n"), title
        for part in (
            "**The mistake to watch for**",
            "**How to do it:**",
            f'!!! abstract "Formal definition ({word["formal"]})"',
            "    Source: ",
            '??? note "Compared with a database"',
        ):
            assert part in text, f"{title}: {part}"
        issue = f"title={quote(f'Not clear: {title}')}&"
        assert issue in text.strip().splitlines()[-1], title


def test_the_sql_of_the_page_is_what_varda_makes(made: str) -> None:
    """Every line of it, and a query of our own runs on the tables."""
    lines = {line.strip().rstrip(",;") for line in made.splitlines()}
    own = [b for b in blocks("sql") if not _generated(b, lines)]
    assert [b.split()[1] for b in own] == ['"customer_key",', 'c."country",']
    con = duckdb.connect()
    root = ROOT / "examples" / "retail"
    con.execute(api.generate(reader.load(root).model).artifacts["sql/mart.sql"])
    for query in own:
        con.execute(query)
    for block in blocks("turtle"):
        assert _generated(block, lines), block


def _generated(block: str, lines: set[str]) -> bool:
    said = {x.strip().rstrip(",;") for x in block.splitlines() if x.strip()}
    return said <= lines


@pytest.mark.parametrize("code", RULES)
def test_a_rule_s_example_is_right_and_wrong(
    code: str, tmp_path: pathlib.Path
) -> None:
    """The mistake gets the finding, and the repair none of its own."""
    one = RULES[code]
    codes = {}
    for which in ("wrong", "right"):
        root = tmp_path / which
        shutil.copytree(ROOT / "examples" / one["in"], root)
        if not put(root, one[which]):
            path = root / "tables" / "new.yaml"
            path.write_text(one[which], encoding="utf-8")
        issues = found(root)
        codes[which] = {i.code for i in issues if i.severity != "info"}
    assert code in codes["wrong"]
    assert codes["right"] <= codes["wrong"] - {code}


def test_every_rule_leads_to_its_page() -> None:
    """The generated page has a heading for each address a finding gives."""
    at = ROOT / "scripts" / "gen_reference.py"
    spec = importlib.util.spec_from_file_location("gen_reference", at)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    page = module.rules_page()
    root = ROOT / "examples" / "retail"
    for rule in reader.load(root).model.registry.rules:
        assert f"{{ #{rule.page.partition('#')[2]} }}" in page, rule.code
    assert page.count("**Wrong**") == len(RULES)


def test_a_finding_leads_to_its_rule(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Once for each rule on the command line, and beside it in the form."""
    root = tmp_path / "retail"
    shutil.copytree(ROOT / "examples" / "retail", root)
    assert cli.main(["check", str(root)]) == 0
    assert "What each rule means" not in capsys.readouterr().out
    put(root, RULES["V204"]["wrong"])
    assert cli.main(["check", str(root)]) == 1
    page = f"{DOCS}reference/rules/#v204"
    assert capsys.readouterr().out.endswith(f"\n  V204  {page}\n")
    edit = Editor(root)
    sale = edit.table("tables/sale.yaml")["data"]
    found = edit.preview("tables/sale.yaml", sale)["findings"]
    assert [f["page"] for f in found] == [page]


def test_a_rule_of_an_extension_has_no_page_of_ours() -> None:
    """Its author explains it."""
    assert Rule("ACME001", Severity.ERROR, "Theirs", lambda _: ()).page == ""
