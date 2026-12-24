"""What changed since the last commit, undoing it, and finding a place."""

from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import threading
import urllib.request
from typing import Any

import pytest

from varda import api
from varda.project import browser, editor, questions, reader, server

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
SHIPMENT = "tables/transport/shipment.yaml"
CARRIER = "tables/transport/carrier.yaml"
WAREHOUSE = "tables/warehousing/warehouse.yaml"
SKU = "tables/warehousing/sku.yaml"
DIRECTION = "codes/shipment_direction_code.yaml"


def git(folder: pathlib.Path, *args: str) -> str:
    """Run Git as somebody."""
    who = ["-c", "user.name=a", "-c", "user.email=a@example.com"]
    return subprocess.run(  # noqa: S603 - our own arguments
        ["git", *who, *args],  # noqa: S607 - the git people have
        cwd=folder,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    """Commit the example, in a folder of a repository."""
    root = tmp_path / "marts" / "logistics"
    shutil.copytree(EXAMPLES / "logistics", root)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "The example")
    return root


def change(root: pathlib.Path, file: str, old: str, new: str) -> None:
    path = root / file
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def add(root: pathlib.Path, file: str, text: str) -> None:
    path = root / file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def changed(root: pathlib.Path) -> dict[str, dict[str, Any]]:
    """List the changes, by what each table is called."""
    found = editor.Editor(root).changes()
    assert found["committed"]
    return {c["title"]: c for c in found["changes"]}


def rename(root: pathlib.Path, file: str, name: str, title: str) -> str:
    edit = editor.Editor(root)
    found = edit.rename(file, name, title, edit.table(file)["hash"])
    return str(found["file"])


def everything(root: pathlib.Path) -> dict[str, str]:
    settings = (root / reader.PROJECT).read_text(encoding="utf-8")
    return {**reader.texts(root), reader.PROJECT: settings}


def test_nothing_changed_yet(project: pathlib.Path) -> None:
    assert changed(project) == {}
    # Another file of the repository is no change to the model.
    add(project, "README.md", "Something else\n")
    add(project.parent, "tables/other.yaml", "fact: Other\n")
    assert changed(project) == {}


def test_a_folder_without_a_commit_says_so(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "logistics"
    shutil.copytree(EXAMPLES / "logistics", root)
    said = {"committed": False, "changes": []}
    assert editor.Editor(root).changes() == said
    git(root, "init", "-q")
    assert editor.Editor(root).changes() == said


def test_what_changed_is_said_in_words(project: pathlib.Path) -> None:
    before = "  total_gross_weight_kg:\n    type: weight\n"
    change(project, SHIPMENT, before, "  volume:\n    type: weight\n")
    change(
        project, SHIPMENT, "description: A shipment handed", "description: One"
    )
    change(project, SHIPMENT, "refreshed: hourly", "refreshed: daily")
    change(project, SHIPMENT, "type: text(30)", "type: text(40)")
    change(
        project, SHIPMENT, "  consignee: {to: Party, means", "  buyer: {means"
    )
    change(project, SHIPMENT, "means: acmeo:hasConsignee", "to: Party")
    found = changed(project)
    assert list(found) == ["Shipment"]
    assert found["Shipment"]["state"] == "changed"
    assert found["Shipment"]["what"] == [
        "New: Buyer",
        "Gone: Consignee",
        "Tracking number: type",
        # The rest of what it says is the same, so it is the same column.
        "Total gross weight kg is now Volume",
        "Also: description and refreshed",
    ]


def test_a_new_order_and_new_comments_are_changes(
    project: pathlib.Path,
) -> None:
    edit = editor.Editor(project)
    given = edit.table(SHIPMENT)
    given["data"]["measures"].reverse()
    edit.save(SHIPMENT, given["data"], given["hash"])
    change(project, CARRIER, "dimension:", "# Who carries it\ndimension:")
    found = changed(project)
    assert found["Shipment"]["what"] == ["The order of the measures"]
    assert found["Carrier"]["what"] == ["Only comments, or how it is written"]


def test_a_file_nobody_can_read_is_still_that_table(
    project: pathlib.Path,
) -> None:
    committed = everything(project)
    add(project, SHIPMENT, "fact: [\n")
    found = changed(project)["Shipment"]
    assert (found["state"], found["what"]) == (
        "changed",
        ["It cannot be read as it is now"],
    )
    editor.Editor(project).undo(SHIPMENT)
    assert everything(project) == committed


def test_what_was_changed_back_is_no_change(project: pathlib.Path) -> None:
    change(project, SHIPMENT, "hourly", "daily")
    git(project, "add", ".")
    change(project, SHIPMENT, "daily", "hourly")
    assert changed(project) == {}


def test_a_new_name_is_not_a_table_less_and_one_more(
    project: pathlib.Path,
) -> None:
    rename(project, CARRIER, "Haulier", "Haulier")
    found = changed(project)
    assert set(found) == {"Haulier", "Shipment"}
    haulier = found["Haulier"]
    assert (haulier["state"], haulier["once"]) == ("renamed", "Carrier")
    assert found["Shipment"]["what"] == ["Carrier: dimension"]


def test_another_folder_is_a_move(project: pathlib.Path) -> None:
    edit = editor.Editor(project)
    given = edit.table(CARRIER)
    edit.save(
        "tables/shared/carrier.yaml", given["data"], given["hash"], CARRIER
    )
    found = changed(project)["Carrier"]
    assert (found["state"], found["once"]) == ("moved", "transport")
    edit.undo("tables/shared/carrier.yaml")
    assert changed(project) == {}
    assert (project / CARRIER).is_file()


def test_undoing_is_undone(project: pathlib.Path) -> None:
    committed = everything(project)
    change(project, SHIPMENT, "hourly", "daily")
    add(project, "codes/colour.yaml", "codes: Colour\nvalues: {R: Red}\n")
    now = everything(project)
    edit = editor.Editor(project)
    assert edit.undo(SHIPMENT, only_say=True)["with"] == []
    assert everything(project) == now
    edit.undo(SHIPMENT)
    edit.undo("codes/colour.yaml")
    assert everything(project) == committed
    edit.restore("codes/colour.yaml")
    edit.restore(SHIPMENT)
    assert everything(project) == now
    with pytest.raises(editor.EditError, match="cannot be put back"):
        edit.restore(SHIPMENT)


def test_what_changed_after_an_undo_is_kept(project: pathlib.Path) -> None:
    change(project, SHIPMENT, "hourly", "daily")
    edit = editor.Editor(project)
    edit.undo(SHIPMENT)
    change(project, SHIPMENT, "hourly", "weekly")
    with pytest.raises(editor.EditError, match="cannot be put back"):
        edit.restore(SHIPMENT)


def test_undoing_takes_along_what_depends_on_it(
    project: pathlib.Path,
) -> None:
    """A fact can't keep a dimension that isn't there any more."""
    committed = everything(project)
    add(
        project,
        "tables/transport/vessel.yaml",
        "dimension: Vessel\ndescription: A ship.\ngrain: one row per vessel\n"
        "natural_key: imo\nattributes:\n  imo: text(7)\n",
    )
    change(
        project, SHIPMENT, "dimensions:\n", "dimensions:\n  vessel: Vessel\n"
    )
    change(project, WAREHOUSE, "dimension:", "# Ours\ndimension:")
    edit = editor.Editor(project)
    assert edit.undo("tables/transport/vessel.yaml")["with"] == ["Shipment"]
    assert list(changed(project)) == ["Warehouse"]
    edit.undo(WAREHOUSE)
    assert everything(project) == committed


@pytest.mark.parametrize("first", ["shipment", "haulier"])
def test_a_rename_is_undone_everywhere(
    project: pathlib.Path, first: str
) -> None:
    """Whichever of the two is undone, the other can't stay as it is."""
    committed = everything(project)
    rename(project, CARRIER, "Haulier", "Haulier")
    file = f"tables/transport/{first}.yaml"
    found = editor.Editor(project).undo(file)
    assert everything(project) == committed
    assert len(found["with"]) == 1


def test_two_names_that_were_swapped_go_back_together(
    project: pathlib.Path,
) -> None:
    committed = everything(project)
    transport = "tables/transport/transport_mode.yaml"
    change(project, WAREHOUSE, "dimension: Warehouse", "dimension: Sku")
    change(project, SKU, "dimension: Sku", "dimension: Warehouse")
    change(project, transport, "dimension:", "# Ours\ndimension:")
    found = editor.Editor(project).undo(SKU)
    assert found["with"] == ["Sku"]
    assert list(changed(project)) == ["Transport mode"]
    change(project, transport, "# Ours\n", "")
    assert everything(project) == committed


def test_undoing_a_deleted_code_list(project: pathlib.Path) -> None:
    committed = everything(project)
    change(project, SHIPMENT, "type: ShipmentDirectionCode", "type: text(3)")
    edit = editor.Editor(project)
    edit.delete(DIRECTION, edit.table(DIRECTION)["hash"])
    assert changed(project)["Shipment direction code"]["state"] == "deleted"
    # The table as it was needs the list, and the list doesn't need the table.
    assert edit.undo(SHIPMENT, only_say=True)["with"] == [
        "Shipment direction code"
    ]
    assert edit.undo(DIRECTION)["with"] == []
    edit.undo(SHIPMENT)
    assert everything(project) == committed


def test_the_settings_go_back_too(project: pathlib.Path) -> None:
    committed = everything(project)
    edit = editor.Editor(project)
    asked = edit.project()["asked"]
    edit.save_requirements({"table": {"examples": "required"}}, asked["hash"])
    found = changed(project)["Project settings"]
    assert found["kind"] == "project"
    assert found["what"] == ["Different: requirements"]
    edit.undo(reader.PROJECT)
    assert everything(project) == committed


def test_only_what_changed_can_be_undone(project: pathlib.Path) -> None:
    edit = editor.Editor(project)
    change(project, SHIPMENT, "hourly", "daily")
    for file in (CARRIER, "README.md", "../../secret.yaml"):
        with pytest.raises(editor.EditError, match="as it was in the last"):
            edit.undo(file)


def test_lines_that_end_as_on_windows_are_no_change(
    project: pathlib.Path,
) -> None:
    path = project / SHIPMENT
    unix = path.read_bytes().replace(b"\r\n", b"\n")
    for text in (unix, unix.replace(b"\n", b"\r\n")):
        path.write_bytes(text)
        assert changed(project) == {}


def test_every_column_can_be_found_and_gone_to(project: pathlib.Path) -> None:
    edit = editor.Editor(project)
    places = edit.places()
    shipped = next(c for c in places["columns"] if c["title"] == "Shipped date")
    assert shipped["in"] == "Shipment"
    assert (shipped["file"], shipped["path"][:2]) == (
        SHIPMENT,
        ["dimensions", "shipped_date"],
    )
    assert "consignment" in places["also"][SHIPMENT]
    assert "Inbound" in places["also"][DIRECTION]
    known = {t.name for t in api.load(project).tables}
    assert len(places["also"]) >= len(known)


def test_the_page_can_ask_for_all_of_it(project: pathlib.Path) -> None:
    """What ``edit.js`` calls, the server answers."""
    script = (server.STATIC / "edit.js").read_text(encoding="utf-8")
    asked = set(re.findall(r'"(/api/[a-z/-]+)"', script))
    assert {"/api/changes", "/api/undo", "/api/places"} <= asked
    known = {path for _, path in questions.QUESTIONS}
    assert asked <= known | browser.OWN
    change(project, SHIPMENT, "hourly", "daily")
    edit = editor.Editor(project)
    say = {"file": SHIPMENT, "only_say": True}
    questions.QUESTIONS["POST", "/api/undo"](edit, say)
    assert list(changed(project)) == ["Shipment"]
    found = questions.QUESTIONS["POST", "/api/undo"](edit, {"file": SHIPMENT})
    assert found == {"file": SHIPMENT, "now": SHIPMENT, "with": []}


def test_the_page_is_whole(project: pathlib.Path) -> None:
    """Every script and style it names is there, and every blank is filled."""
    made = server.Server(project, 0)
    threading.Thread(target=made.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(made.address, timeout=5) as answer:  # noqa: S310
            page = answer.read().decode()
        assert "{{" not in page
        named = re.findall(r'(?:src|href)="([a-z]+\.(?:js|css))"', page)
        assert {"theme.js", "palette.js", "edit.js"} <= set(named)
        for name in named:
            with urllib.request.urlopen(made.address + name, timeout=5) as got:  # noqa: S310
                assert got.status == 200
    finally:
        made.shutdown()
        made.server_close()
