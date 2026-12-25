"""The editor on a website: what is put there, and what it does without Git.

``scripts/web_check.py`` goes through it in real browsers. Here is everything
that needs none.
"""

from __future__ import annotations

import base64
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
from varda.project import browser, questions, reader, web

STATIC = web.STATIC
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
    assert again.crossed == {}
    undone = ask(again, "POST", "/api/undo", file=CARRIER)
    assert undone["work"] == {}


def test_every_question_of_the_website_has_an_answer(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """The server on somebody's computer doesn't know these."""
    session = visit(bundled(root), tmp_path / "home")
    given = {"files": {}, "file": CARRIER, "mine": True}
    for path in browser.OWN:
        assert ask(session, "POST", path, **given)["status"] == 200, path
    text = (STATIC / "web.js").read_text(encoding="utf-8")
    text += (STATIC / "edit.js").read_text(encoding="utf-8")
    assert {p for p in browser.OWN if f'"{p}"' in text} == browser.OWN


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
    assert list(again.crossed) == [SHIPMENT]


def test_a_draft_goes_on_at_another_computer(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """What GitHub has is no work to keep; what it doesn't have yet, is."""
    given = bundled(root)
    one = visit(given, tmp_path / "one")
    describe(one, CARRIER, "Who drives.")
    unsent = ask(one, "POST", "/api/unsent")["found"]
    assert unsent["title"] == "Change Carrier"
    [file] = unsent["files"]
    assert file["was"] == (root / CARRIER).read_text(encoding="utf-8")
    draft = {file["path"]: file["text"]}
    assert ask(one, "POST", "/api/sent", files=draft)["work"] == {}
    assert ask(one, "POST", "/api/unsent")["found"]["files"] == []

    two = browser.start(
        str(tmp_path / "two"), json.dumps(given), "{}", json.dumps(draft)
    )
    assert two.work == {}
    [change] = ask(two, "GET", "/api/changes")["found"]["changes"]
    assert change["title"] == "Carrier"
    said = ask(two, "POST", "/api/proposal")["found"]
    assert said["title"] == "Change Carrier"
    assert "Different: description" in said["body"]
    assert "```" not in said["body"]


def test_a_draft_can_take_a_table_away(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """A file that the draft removed is not there, and is a change."""
    warehouse = {"tables/warehousing/sku.yaml": None}
    session = browser.start(
        str(tmp_path / "home"),
        json.dumps(bundled(root)),
        "{}",
        json.dumps(warehouse),
    )
    assert not (session.root / "tables/warehousing/sku.yaml").exists()
    [change] = ask(session, "GET", "/api/changes")["found"]["changes"]
    assert change["state"] == "deleted"
    assert session.work == {}


@pytest.mark.parametrize("mine", [True, False])
def test_a_change_from_elsewhere_waits_for_a_choice(
    root: pathlib.Path, tmp_path: pathlib.Path, *, mine: bool
) -> None:
    """It is not sent, is still known the next time, and then is settled."""
    given = bundled(root)
    first = visit(given, tmp_path / "one")
    work = describe(first, CARRIER, "Mine.")["work"]
    other = visit(given, tmp_path / "other")
    draft = {CARRIER: describe(other, CARRIER, "Theirs.")["work"][CARRIER][1]}

    def meet(name: str, kept: Any) -> browser.Session:
        home = str(tmp_path / name)
        kept = json.dumps(kept)
        return browser.start(home, json.dumps(given), kept, json.dumps(draft))

    both = meet("two", work)
    [crossed] = ask(both, "GET", "/api/changes")["found"]["crossed"]
    assert crossed["title"] == "Carrier"
    assert crossed["what"] == ["Different: description"]
    assert ask(both, "POST", "/api/unsent")["found"]["files"] == []
    # Work on another table goes on, and this is not forgotten by it.
    later = describe(both, SHIPMENT, "What goes.")["work"]
    unsent = ask(both, "POST", "/api/unsent")["found"]
    assert [f["path"] for f in unsent["files"]] == [SHIPMENT]
    assert list(meet("three", later).crossed) == [CARRIER]

    said = ask(both, "POST", "/api/settle", file=CARRIER, mine=mine)
    assert (CARRIER in said["work"]) is mine
    text = (both.root / CARRIER).read_text(encoding="utf-8")
    assert ("Mine." if mine else "Theirs.") in text
    assert ask(both, "GET", "/api/changes")["found"]["crossed"] == []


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
        assert "varda/standard.json" in packed.namelist()  # V912 reads it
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


def named(root: pathlib.Path, repository: str) -> None:
    """Say in the settings where the project is."""
    path = root / "varda.yaml"
    text = path.read_text(encoding="utf-8")
    said = f"generators:\n  bindings: {{repository: {repository}}}\n"
    path.write_text(text.replace("generators:\n", said), encoding="utf-8")


def test_the_page_may_only_run_and_reach_what_it_needs(
    root: pathlib.Path, runtime: pathlib.Path
) -> None:
    """Somebody's token can be in it: each script it has is named."""
    named(root, MART)
    project = api.load(root).project
    assert project is not None
    made = web.files(project, web.pyodide(runtime))
    page = made["index.html"].decode()
    policy = re.search(r'Content-Security-Policy" content="([^"]*)"', page)
    assert policy is not None
    rules = dict(r.split(" ", 1) for r in policy.group(1).split("; "))
    assert rules["default-src"] == "'none'"
    assert rules["connect-src"] == "'self' https://api.github.com"
    assert "unsafe-inline" not in rules["script-src"]
    for text in re.findall(r"<script>(.*?)</script>", page, re.DOTALL):
        known = base64.b64encode(hashlib.sha256(text.encode()).digest())
        assert f"'sha256-{known.decode()}'" in rules["script-src"]
    # Its own scripts name each other with their version too.
    for name in re.findall(r'from "\./([^"]+)"', made["draft.js"].decode()):
        assert name.partition("?")[0] in made
        assert "?" in name


@pytest.mark.parametrize(
    ("address", "answers"),
    [
        (MART, "https://api.github.com"),
        ("https://acme.ghe.com/data/mart", "https://api.acme.ghe.com"),
        ("https://git.acme.example/a/b", "https://git.acme.example/api/v3"),
    ],
)
def test_a_company_can_have_its_own_github(address: str, answers: str) -> None:
    """Where programs ask is another place for each kind."""
    where = web._api(address)
    assert where["apiUrl"] == answers
    assert f"{where['webUrl']}/{where['repo']}" == address


def test_the_vocabularys_website_has_an_editor_too(
    root: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Its digest says how to open a term there, and only there."""
    digest = root / "meaning" / "acme.digest.json"
    raw = json.loads(digest.read_text(encoding="utf-8"))
    there = raw["ontology"]["site"]

    def look(name: str, links: Any) -> list[dict[str, Any]]:
        raw["ontology"]["links"] = links
        digest.write_text(json.dumps(raw), encoding="utf-8")
        session = visit(bundled(root), tmp_path / name)
        found: list[dict[str, Any]] = ask(session, "GET", "/api/beside")[
            "found"
        ]["beside"]
        return found

    template = "edit/#iri={iri}"
    [one] = look("good", {"edit-form": template, "create-form": "edit/#new"})
    assert one["open"] == f"{there}{template}"
    assert one["new"] == f"{there}edit/#new"
    assert one["source"] == "logistics"
    assert "acmeo" in one["prefixes"]
    assert (one["terms"], one["requests"]) == ([], [])
    for number, bad in enumerate(
        ("https://evil.example/{iri}", "../{iri}", "javascript:x{iri}", 3)
    ):
        assert look(f"bad{number}", {"edit-form": bad}) == []
    assert look("none", None) == []


def test_the_manifest_says_how_to_open_a_column_on_the_site(
    root: pathlib.Path,
) -> None:
    """Relative to the site, as a page is, and only with an editor there."""

    def source() -> dict[str, Any]:
        made = api.generate(api.load(root), only=["bindings"], force=True)
        said: dict[str, Any] = json.loads(made.artifacts["bindings.json"])
        return dict(said["source"])

    assert "links" not in source()
    with (root / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write("\nweb_editor: true\n")
    assert source()["links"] == {"edit-form": "edit/#/at/{place}"}


@pytest.mark.parametrize(
    ("said", "wrong"),
    [
        ("{sign_in: https://bot.example/}", ""),
        ("{sign_in: bot.example}", "the whole address of the service"),
        ("{sign_in: 'http://bot.example'}", "the whole address of the service"),
        ("{signin: https://bot.example}", "write true or false, or sign_in"),
        ("maybe", "write true or false, or sign_in"),
    ],
)
def test_a_service_can_sign_people_in(
    root: pathlib.Path, runtime: pathlib.Path, said: str, wrong: str
) -> None:
    """The page gets its address; what isn't one is said."""
    with (root / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write(f"\nweb_editor: {said}\n")
    project = reader.load(root)
    problems = [p.message for p in project.problems.get("varda.yaml", [])]
    assert (wrong in " ".join(problems)) if wrong else not problems
    if not wrong:
        page = web.files(project, web.pyodide(runtime))["index.html"].decode()
        assert '"signIn": "https://bot.example"' in page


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
    (tmp_path / "web_only_ext.py").write_text(
        "from varda.registry import Extension\n"
        'EXTENSION = Extension(name="acme", prefix="acme")\n',
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    with (root / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write("\nextensions: [web_only_ext]\n")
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
    named(root, f"'{said}'")
    project = api.load(root).project
    assert project is not None
    assert web.origin(project).repository == found
