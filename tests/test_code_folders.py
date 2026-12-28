"""Code lists in folders, which are the folders of the tables."""

from __future__ import annotations

import json
import pathlib
import shutil
from typing import Any

import pytest

from varda import api, cli
from varda.project import browser, editor, pending, schema, site, web

LOGISTICS = pathlib.Path(__file__).parents[1] / "examples" / "logistics"
DIRECTION = "codes/shipment_direction_code.yaml"
INSIDE = "codes/transport/shipment_direction_code.yaml"
TRANSPORT = "tables/transport/_folder.yaml"


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    copy = tmp_path / "logistics"
    shutil.copytree(LOGISTICS, copy)
    return copy


@pytest.fixture
def sorted_out(root: pathlib.Path) -> pathlib.Path:
    """Put one code list in the folder of the tables that use it."""
    move(root, DIRECTION, INSIDE)
    return root


def move(root: pathlib.Path, old: str, new: str) -> None:
    (root / new).parent.mkdir(parents=True, exist_ok=True)
    (root / old).rename(root / new)


def write(root: pathlib.Path, file: str, text: str) -> None:
    (root / file).parent.mkdir(parents=True, exist_ok=True)
    (root / file).write_text(text, encoding="utf-8")


def errors(root: pathlib.Path) -> list[str]:
    issues = api.check(api.load(root)).issues
    return [f"{i.subject}: {i.message}" for i in issues if i.severity != "info"]


def test_the_folder_changes_nothing_that_is_generated(
    root: pathlib.Path,
) -> None:
    before = api.generate(api.load(root)).artifacts
    move(root, DIRECTION, "codes/transport/roads/shipment_direction_code.yaml")
    assert not errors(root)
    assert api.generate(api.load(root)).artifacts == before


def test_one_name_in_two_folders_is_said(root: pathlib.Path) -> None:
    text = (root / DIRECTION).read_text(encoding="utf-8")
    write(root, INSIDE, text)
    (found,) = errors(root)
    assert INSIDE in found
    assert f"{DIRECTION} already describes a code list" in found


@pytest.mark.parametrize(
    ("file", "expected"),
    [
        ("codes/transport/_folder.yaml", "say this in tables/transport/"),
        ("codes/_folder.yaml", "say this in varda.yaml"),
    ],
)
def test_a_folder_is_described_once(
    sorted_out: pathlib.Path, file: str, expected: str
) -> None:
    write(sorted_out, file, "title: Codes\n")
    (found,) = errors(sorted_out)
    assert expected in found


def test_a_code_list_among_the_tables_is_said(root: pathlib.Path) -> None:
    move(root, DIRECTION, "tables/transport/direction.yaml")
    assert any("a code list goes in codes/" in x for x in errors(root))


def owned(root: pathlib.Path, default: str = "") -> pathlib.Path:
    """Name owners on GitHub: one for a folder, perhaps one for the rest."""
    shutil.rmtree(root / "tables")
    write(
        root,
        "fields/ownership.yaml",
        "title: Ownership\ntable: {owner: {type: github}}\n",
    )
    write(root, TRANSPORT, "defaults: {ownership: {owner: acme/transport}}\n")
    more = f"defaults: {{ownership: {{owner: {default}}}}}\n" if default else ""
    write(
        root, "varda.yaml", f"name: mart\ncodeowners: ownership.owner\n{more}"
    )
    (root / ".git").mkdir()
    return root


def lines(root: pathlib.Path) -> list[str]:
    assert cli.main(["codeowners", str(root)]) == 0
    text = (root / ".github" / "CODEOWNERS").read_text(encoding="utf-8")
    return [x for x in text.splitlines() if x.startswith("/")]


def test_a_folder_has_one_owner_for_both(
    sorted_out: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """And who nobody is named for is said."""
    assert lines(owned(sorted_out)) == [
        "/tables/transport/ @acme/transport",
        "/codes/transport/ @acme/transport",
    ]
    said = capsys.readouterr().out
    assert "no owner for" in said
    assert "TransportModeCode" in said
    assert "ShipmentDirectionCode" not in said


def test_the_folder_comes_after_what_is_around_it(
    sorted_out: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GitHub goes by the last line that matches."""
    assert lines(owned(sorted_out, "acme/data")) == [
        "/tables/ @acme/data",
        "/codes/ @acme/data",
        "/tables/transport/ @acme/transport",
        "/codes/transport/ @acme/transport",
    ]
    assert "no owner" not in capsys.readouterr().out


def test_a_folder_without_code_lists_has_no_line_for_them(
    root: pathlib.Path,
) -> None:
    assert lines(owned(root)) == ["/tables/transport/ @acme/transport"]


def test_the_form_opens_and_moves_a_code_list(root: pathlib.Path) -> None:
    edit = editor.Editor(root)
    given = edit.table(DIRECTION)
    text = (root / DIRECTION).read_text(encoding="utf-8")
    found = edit.preview(INSIDE, given["data"], DIRECTION)
    assert found["text"] == text
    edit.save(INSIDE, given["data"], given["hash"], DIRECTION)
    assert not (root / DIRECTION).exists()
    assert (root / INSIDE).read_text(encoding="utf-8") == text
    folders = {c["file"]: c["folder"] for c in edit.project()["codes"]}
    assert folders[INSIDE] == "transport"
    assert set(folders.values()) == {"", "transport"}


@pytest.mark.parametrize(
    "file", ["codes/../varda.yaml", "codes/transport/_folder.yaml", "codes//a"]
)
def test_the_form_writes_nothing_else(root: pathlib.Path, file: str) -> None:
    with pytest.raises(editor.EditError):
        editor.Editor(root).save(file, {"codes": "A"}, None)


def test_a_folder_takes_its_code_lists_along(
    sorted_out: pathlib.Path,
) -> None:
    before = api.generate(api.load(sorted_out)).artifacts
    edit = editor.Editor(sorted_out)
    given = edit.table(TRANSPORT)["hash"]
    write(sorted_out, "codes/taken/other.yaml", "codes: Other\nvalues: {A: B}")
    with pytest.raises(editor.EditError, match="already is a folder"):
        edit.rename(TRANSPORT, "taken", "Taken", given)
    shutil.rmtree(sorted_out / "codes" / "taken")
    edit.rename(TRANSPORT, "moving", "Moving", given)
    assert (sorted_out / INSIDE.replace("transport", "moving", 1)).is_file()
    assert not (sorted_out / "codes" / "transport").exists()
    assert not errors(sorted_out)
    assert api.generate(api.load(sorted_out)).artifacts == before


def test_a_folder_with_only_code_lists(root: pathlib.Path) -> None:
    """It can have another name, and can't go while they are in it."""
    move(root, DIRECTION, "codes/reference/shipment_direction_code.yaml")
    edit = editor.Editor(root)
    at = {f["path"]: f["described"] for f in edit.project()["folders"]}
    assert at["reference"] is False
    file = "tables/reference/_folder.yaml"
    given = edit.save(file, {"title": "Reference"}, None)
    with pytest.raises(editor.EditError, match="Shipment direction code is in"):
        edit.delete(file, given["hash"])
    edit.rename(file, "lists", "Lists", given["hash"])
    assert (root / "codes/lists/shipment_direction_code.yaml").is_file()


def test_a_code_list_keeps_its_folder_with_another_name(
    sorted_out: pathlib.Path,
) -> None:
    edit = editor.Editor(sorted_out)
    given = edit.table(INSIDE)["hash"]
    found = edit.rename(INSIDE, "WayCode", "Way code", given)
    assert found["file"] == "codes/transport/way_code.yaml"
    assert not errors(sorted_out)


def test_a_moved_code_list_is_a_change(sorted_out: pathlib.Path) -> None:
    text = (sorted_out / INSIDE).read_text(encoding="utf-8")
    before = {
        rel: (sorted_out / rel).read_text(encoding="utf-8")
        for rel in [
            p.relative_to(sorted_out).as_posix()
            for top in ("tables", "codes")
            for p in (sorted_out / top).rglob("*.yaml")
        ]
        if rel != INSIDE
    } | {
        DIRECTION: text,
        "varda.yaml": (sorted_out / "varda.yaml").read_text(encoding="utf-8"),
    }
    (found,) = pending.since(sorted_out, before)
    assert (found.file, found.was, found.state) == (INSIDE, DIRECTION, "moved")


def test_the_editor_on_a_website_has_it_too(
    sorted_out: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    project = api.load(sorted_out).project
    assert project is not None
    given = json.dumps(web.bundle(project, browser.Origin()))
    session = browser.start(str(tmp_path / "home"), given, "{}")

    def ask(command: str, path: str, **more: Any) -> dict[str, Any]:
        said: dict[str, Any] = json.loads(
            browser.ask(session, command, path, json.dumps(more))
        )
        assert said["status"] == 200, said
        return said

    data = ask("GET", "/api/table", file=INSIDE)["found"]
    data["data"]["description"] = "Which way it goes."
    said = ask(
        "POST",
        "/api/save",
        file=INSIDE,
        data=data["data"],
        hash=data["hash"],
    )
    assert list(said["work"]) == [INSIDE]


def test_the_site_and_the_schema_know_the_folder(
    sorted_out: pathlib.Path,
) -> None:
    model = api.load(sorted_out)
    page = str(site.build(model)["folders/transport.html"])
    lists = page.split("<main")[1].split("<h2>Code lists</h2>")[1]
    assert "../codes/shipment-direction-code.html" in lists
    assert "transport-mode-code.html" not in lists
    assert schema.FILES["codes"] == "codes/**/*.yaml"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (DIRECTION, INSIDE),
        ("tables/shared/party.yaml", "tables/transport/party.yaml"),
    ],
)
def test_what_moves_is_not_in_its_own_way(
    root: pathlib.Path, old: str, new: str
) -> None:
    """The form shows the file in its new place, and not in both."""
    edit = editor.Editor(root)
    found = edit.preview(new, edit.table(old)["data"], old)["findings"]
    assert not [f for f in found if "already describes" in f["message"]]
