"""The editor on a website: what is put there, and what it does without Git.

``scripts/web_check.py`` goes through it in real browsers. Here is everything
that needs none.
"""

from __future__ import annotations

import hashlib
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from typing import Any

import pytest

from varda import api
from varda.cli import main
from varda.project import browser, questions, web

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
CARRIER = "tables/transport/carrier.yaml"
SHIPMENT = "tables/transport/shipment.yaml"
MART = "https://github.com/acme/mart"


def git(folder: pathlib.Path, *args: str) -> None:
    """Run Git, leaving line ends alone."""
    who = ["-c", "core.autocrlf=false"]
    subprocess.run(  # noqa: S603 - our own arguments
        ["git", *who, *args],  # noqa: S607 - the git people have
        cwd=folder,
        check=True,
    )


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    """Copy the example."""
    copy = tmp_path / "marts" / "logistics"
    shutil.copytree(EXAMPLES / "logistics", copy)
    for path in copy.rglob("*.yaml"):  # Git on Windows gives other line ends
        write(path, path.read_text(encoding="utf-8"))
    return copy


def write(path: pathlib.Path, text: str) -> None:
    """Write a file with the line ends a repository has."""
    path.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def runtime(tmp_path: pathlib.Path) -> pathlib.Path:
    """Stand in for Pyodide."""
    folder = tmp_path / "pyodide"
    folder.mkdir()
    for name in web.NEEDED:
        (folder / name).write_bytes(name.encode())
    return folder


def bundled(root: pathlib.Path) -> dict[str, Any]:
    """Gather the files as the website holds them."""
    project = api.load(root).project
    assert project is not None
    where = browser.Origin(MART, "0123456789", "marts/logistics/")
    found: dict[str, Any] = json.loads(json.dumps(web.bundle(project, where)))
    return found


def visit(
    given: dict[str, Any], home: pathlib.Path, work: Any = None
) -> browser.Session:
    """Open the website in a browser that keeps ``work``."""
    return browser.start(str(home), json.dumps(given), json.dumps(work or {}))


def ask(
    session: browser.Session, command: str, path: str, **given: Any
) -> dict[str, Any]:
    """Ask as the page does, with text."""
    found = browser.ask(session, command, path, json.dumps(given))
    said: dict[str, Any] = json.loads(found)
    return said


def describe(session: browser.Session, file: str, text: str) -> dict[str, Any]:
    """Change what a table says about itself, and save it."""
    data = ask(session, "GET", "/api/table", file=file)["found"]
    values = {**data["data"], "description": text}
    said = ask(
        session,
        "POST",
        "/api/save",
        file=file,
        data=values,
        hash=data["hash"],
    )
    assert said["status"] == 200, said
    return said


def test_what_was_changed_is_there_again(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """The page keeps the work, and gives it back the next time."""
    given = bundled(root)
    first = visit(given, tmp_path / "one")
    assert ask(first, "GET", "/api/changes")["found"]["changes"] == []
    said = describe(first, CARRIER, "Who drives.")
    assert list(said["work"]) == [CARRIER]
    again = visit(given, tmp_path / "two", said["work"])
    [one] = ask(again, "GET", "/api/changes")["found"]["changes"]
    assert one["title"] == "Carrier"
    assert again.crossed == []
    undone = ask(again, "POST", "/api/undo", file=CARRIER)
    assert undone["work"] == {}


def test_only_a_change_is_kept(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Looking at something, or being refused, says nothing about the work."""
    session = visit(bundled(root), tmp_path / "home")
    for path in questions.QUESTIONS:
        if path[0] == "GET" and path[1] not in {"/api/table", "/api/place"}:
            assert "work" not in ask(session, *path)
    assert "work" not in ask(session, "POST", "/api/request")
    refused = ask(session, "POST", "/api/delete", file="varda.yaml")
    assert refused["status"] == 400
    assert "work" not in refused


def test_a_newer_website_goes_on_with_the_work(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """What was taken over is done; what somebody else changed is said."""
    first = visit(bundled(root), tmp_path / "one")
    describe(first, CARRIER, "Who drives.")
    work = describe(first, SHIPMENT, "What goes.")["work"]
    (root / CARRIER).write_text(work[CARRIER][1], encoding="utf-8")
    with (root / SHIPMENT).open("a", encoding="utf-8") as file:
        file.write("\n# Somebody else was here.\n")
    again = visit(bundled(root), tmp_path / "two", work)
    assert list(again.work) == [SHIPMENT]
    assert again.crossed == [SHIPMENT]


def test_kept_work_stays_inside_the_project(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """A name that leads elsewhere is not written."""
    work = {
        "tables/../../../out.yaml": [None, "x: 1"],
        "/tmp/out.yaml": [None, "x: 1"],  # noqa: S108 - never written
        "notes.txt": [None, "x"],
    }
    session = visit(bundled(root), tmp_path / "home", work)
    assert session.work == {}
    assert not list(tmp_path.rglob("out.yaml"))


def test_git_applies_a_request(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """The lines give exactly what the visitor had, a new name included."""
    repository = root.parent.parent
    session = visit(bundled(root), tmp_path / "home")
    describe(session, SHIPMENT, "What goes.\n\n```\nnot the end\n```\n")
    renamed = ask(session, "POST", "/api/rename", file=CARRIER, name="Haulier")
    assert renamed["status"] == 200, renamed
    said = ask(session, "POST", "/api/request")["found"]
    assert "**Haulier**, renamed from Carrier" in said["body"]
    assert "made from 0123456" in said["body"]
    found = re.search(
        r"^(`{3,})diff\n(.*?)^\1$", said["body"], re.DOTALL | re.MULTILINE
    )
    assert found is not None
    git(repository, "init", "-q")
    write(repository / "change.diff", found.group(2))
    git(repository, "apply", "change.diff")
    for file, (_, now) in session.work.items():
        there = root / file
        assert (
            there.read_text(encoding="utf-8") if there.exists() else None
        ) == now


def test_a_file_without_a_last_line_end_can_be_applied(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Git wants to be told that the last line has no end."""
    file = root / CARRIER
    write(file, file.read_text(encoding="utf-8").rstrip())
    session = visit(bundled(root), tmp_path / "home")
    describe(session, CARRIER, "Who drives.")
    body = ask(session, "POST", "/api/request")["found"]["body"]
    patch = body.split("```diff\n")[1].split("```")[0]
    git(root.parent.parent, "init", "-q")
    write(root.parent.parent / "change.diff", patch)
    git(root.parent.parent, "apply", "change.diff")
    assert file.read_text(encoding="utf-8") == session.work[CARRIER][1]


def test_a_shared_project_comes_along(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """The dimensions of another project are there, and are not changed."""
    other = root.parent / "sales"
    (other / "tables").mkdir(parents=True)
    (other / "varda.yaml").write_text(
        "name: sales\nshared: [../logistics]\n", encoding="utf-8"
    )
    given = bundled(other)
    assert given["root"] == "sales"
    assert f"logistics/{CARRIER}" in given["files"]
    session = visit(given, tmp_path / "home")
    found = ask(session, "GET", "/api/project")
    assert found["status"] == 200, found
    assert ask(session, "GET", "/api/changes")["found"]["changes"] == []


def test_the_website_has_all_the_editor_needs(
    root: pathlib.Path, runtime: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Every file the page names is there, and varda in it runs by itself."""
    out = tmp_path / "www"
    more = ["--editor", "--pyodide", str(runtime), "--out", str(out)]
    assert main(["site", str(root), *more]) == 0
    page = (out / "edit" / "index.html").read_text(encoding="utf-8")
    assert "{{" not in page
    named = re.findall(r'(?:src|href)="([^"#]+)"', page)
    assert "web.js" in {name.partition("?")[0] for name in named}
    for name in named:
        assert (out / "edit" / name.partition("?")[0]).is_file(), name
    match = re.search(r"window\.VARDA_WEB = (\{.*\})</script>", page)
    assert match is not None
    needs = json.loads(match.group(1))
    folder = out / "edit" / needs["python"]
    for name, size in needs["sizes"].items():
        [there] = [
            p for p in (folder / name, out / "edit" / name) if p.exists()
        ]
        assert there.stat().st_size == size
    table = (out / "tables" / "carrier.html").read_text(encoding="utf-8")
    assert f'href="../edit/index.html#/{CARRIER}"' in table

    # Only what is in the zip, in a Python that knows of nothing else.
    with zipfile.ZipFile(out / "edit" / needs["varda"]) as packed:
        packed.extractall(tmp_path / "alone")  # noqa: S202 - our own
    code = (
        "import sys, pathlib; sys.path.insert(0, sys.argv[1]);"
        "from varda.project import browser;"
        "given = pathlib.Path(sys.argv[2]).read_text(encoding='utf-8');"
        "s = browser.start(sys.argv[3], given, '{}');"
        "print(browser.ask(s, 'GET', '/api/project', '{}')[:14])"
    )
    project = out / "edit" / needs["project"]
    args = [tmp_path / "alone", project, tmp_path / "there"]
    said = subprocess.run(  # noqa: S603 - our own arguments
        [sys.executable, "-S", "-I", "-c", code, *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert said.stdout.strip() == '{"status": 200', said.stderr


def test_a_website_without_the_editor_does_not_lead_to_it(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """It is there only for who asks for it."""
    assert main(["site", str(root), "--out", str(tmp_path / "www")]) == 0
    assert not (tmp_path / "www" / "edit").exists()
    pages = (tmp_path / "www").rglob("*.html")
    assert not [p for p in pages if "edit/" in p.read_text(encoding="utf-8")]


def test_a_project_can_ask_for_the_editor(
    root: pathlib.Path, runtime: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """``web_editor`` does it for every build, and the option for one."""
    with (root / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write("\nweb_editor: true\n")
    more = ["--pyodide", str(runtime), "--out"]
    assert main(["site", str(root), *more, str(tmp_path / "with")]) == 0
    assert (tmp_path / "with" / "edit" / "index.html").is_file()
    without = str(tmp_path / "without")
    assert main(["site", str(root), "--no-editor", *more, without]) == 0
    assert not (tmp_path / "without" / "edit").exists()


def test_only_the_known_pyodide_is_used(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is downloaded once, and refused if it is another file."""
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as archive:
        for name in web.NEEDED:
            member = tarfile.TarInfo(f"package/{name}")
            member.size = len(name)
            archive.addfile(member, io.BytesIO(name.encode()))
    content = packed.getvalue()
    asked = []

    def answer(address: str, **_: Any) -> io.BytesIO:
        asked.append(address)
        return io.BytesIO(content)

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr("urllib.request.urlopen", answer)
    with pytest.raises(web.WebError, match="not the file"):
        web.pyodide()
    assert not list(tmp_path.rglob("*.tgz"))
    monkeypatch.setattr(web, "SHA256", hashlib.sha256(content).hexdigest())
    assert web.pyodide() == web.pyodide()
    assert asked == [web.PACKAGE] * 2


def test_a_folder_that_is_not_pyodide_is_said(tmp_path: pathlib.Path) -> None:
    """The message says what is missing, and what it should be."""
    with pytest.raises(web.WebError, match=r"pyodide\.asm\.wasm"):
        web.pyodide(tmp_path)


def test_an_extension_is_not_left_out_in_silence(
    root: pathlib.Path,
    runtime: pathlib.Path,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without it the editor would say other things than ``varda check``."""
    (tmp_path / "acme_ext.py").write_text(
        "from varda.registry import Extension\n"
        'EXTENSION = Extension(name="acme", prefix="acme")\n',
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    with (root / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write("\nextensions: [acme_ext]\n")
    more = ["--editor", "--pyodide", str(runtime), "--out", str(tmp_path / "w")]
    assert main(["site", str(root), *more]) == 1
    assert "acme" in capsys.readouterr().err
    assert not (tmp_path / "w").exists()


@pytest.mark.parametrize(
    ("said", "found"),
    [
        (MART, MART),
        (f"{MART}.git", MART),
        (f"{MART}/", MART),
        ("acme/mart", ""),
        ('https://example.com/a/b"><script>', ""),
    ],
)
def test_a_request_goes_to_the_repository(
    root: pathlib.Path, said: str, found: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is what the bindings already name, if it is an address."""
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    with (root / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write(f"\ngenerators:\n  bindings:\n    repository: '{said}'\n")
    project = api.load(root).project
    assert project is not None
    assert web.origin(project).repository == found
