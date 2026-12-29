"""Starting a project, looking after it, and naming the one a command is for."""

from __future__ import annotations

import http.client
import json
import re
import shlex
import subprocess
import threading
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

from varda import __version__, api, bind, pin, project
from varda.bind import BindError
from varda.cli import main
from varda.project import doctor, making, server

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).parents[1]
FLOW = ".github/workflows/publish.yml"
TABLE = """\
dimension: Customer
description: Somebody who orders from us.
scd_type: 1
natural_key: customer_number
attributes:
  customer_number: text(20)
"""


def git(folder: Path, *args: str) -> str:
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
def mart(tmp_path: Path) -> Path:
    """Make a new project, in a repository of its own."""
    root = tmp_path / "roastery"
    root.mkdir()
    git(root, "init", "-q")
    said = ["init", str(root), "--title", "Roastery: data", "--repo", "Ac/Rm"]
    assert main(said) == 0
    git(root, "add", "-A")
    git(root, "commit", "-qm", "start")
    return root


@pytest.fixture
def newer(monkeypatch: pytest.MonkeyPatch) -> str:
    """Pretend that a minor release has come out."""
    monkeypatch.setattr(making, "__version__", "9.1.2")
    return "varda~=9.1.0"


def digest(root: Path, version: str) -> None:
    """Pin a vocabulary with nothing in it."""
    (root / "acme.json").write_text(
        json.dumps(
            {
                "format": "ontology-digest/1",
                "ontology": {"title": "Acme", "version": version},
                "entities": [],
            }
        ),
        encoding="utf-8",
    )
    with (root / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write(
            "vocabulary:\n  pinned: {acme: acme.json}\n"
            "  releases: {acme: 'github:acme/terms'}\n"
        )


# --- init ------------------------------------------------------------------


def test_a_new_project_passes_and_says_where_it_will_be(mart: Path) -> None:
    """What init writes is right as it is."""
    assert main(["check", str(mart), "--strict"]) == 0
    said = yaml.safe_load((mart / "varda.yaml").read_text(encoding="utf-8"))
    assert said["title"] == "Roastery: data"
    assert said["name"] == "roastery-data"
    assert said["site"] == "https://ac.github.io/Rm/"
    flow = yaml.safe_load((mart / FLOW).read_text(encoding="utf-8"))
    assert flow["env"] == {"VARDA": making.default_spec(), "MODEL": "."}


@pytest.mark.parametrize("title", ["2026", "no", "a # b", 'say "x"', "é: ü"])
def test_a_title_stays_the_title(tmp_path: Path, title: str) -> None:
    """YAML makes something else of some of these, unless they are quoted."""
    assert main(["init", str(tmp_path / "p"), "--title", title]) == 0
    assert project.load(tmp_path / "p").settings.data["title"] == title


def test_init_writes_down_which_database_it_is_for(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given to one command only, the next one is for PostgreSQL again."""
    said = ["init", str(tmp_path / "a"), "--title", "T"]
    assert main([*said, "--dialect", "duckdb"]) == 0
    assert "PostgreSQL" not in capsys.readouterr().out
    assert api.load(tmp_path / "a").registry.options.dialect == "duckdb"

    said[1] = str(tmp_path / "b")
    assert main(said) == 0
    assert "options: {dialect: duckdb}" in capsys.readouterr().out


def test_init_leaves_what_is_there(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A README stays, and a project isn't started twice."""
    (tmp_path / "README.md").write_text("mine", encoding="utf-8")
    assert main(["init", str(tmp_path), "--title", "T"]) == 0
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "mine"
    assert main(["init", str(tmp_path), "--title", "T"]) == 2
    assert "varda upgrade" in capsys.readouterr().err
    other = str(tmp_path / "x")
    assert main(["init", other, "--title", "T", "--repo", "x"]) == 2
    assert not (tmp_path / "x").exists()


def test_a_project_in_a_folder_of_a_repository(mart: Path) -> None:
    """Its workflow goes where GitHub looks, under a name of its own."""
    assert main(["init", str(mart / "sales"), "--title", "Sales"]) == 0
    flow = mart / ".github/workflows/sales-publish.yml"
    assert "\n  MODEL: sales\n" in flow.read_text(encoding="utf-8")
    assert not making.upgrade(project.load(mart / "sales")).missing
    assert not making.upgrade(project.load(mart)).changes


# --- upgrade ---------------------------------------------------------------


def test_upgrade_renews_what_nobody_changed(
    mart: Path, newer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project's own lines may be changed, and stay."""
    flow = mart / FLOW
    text = flow.read_text(encoding="utf-8")
    mine = "varda @ git+https://example.org/varda"
    flow.write_text(re.sub(r"varda~=.*", mine, text), encoding="utf-8")
    start = mart / "start"
    start.mkdir()
    body = (making.START / "publish.yml").read_text(encoding="utf-8")
    (start / "publish.yml").write_text(body + "# new\n", encoding="utf-8")
    monkeypatch.setattr(making, "START", start)
    (change,) = making.upgrade(project.load(mart)).changes
    assert change.why == "renewed"
    assert change.after.endswith("# new\n")
    assert mine in change.after
    assert newer not in change.after


def test_upgrade_leaves_a_changed_workflow(mart: Path, newer: str) -> None:
    """Only the version it installs moves, and what differs is said."""
    flow = mart / FLOW
    text = flow.read_text(encoding="utf-8").replace("3.12", "3.13")
    flow.write_text(text, encoding="utf-8")
    found = making.upgrade(project.load(mart))
    (change,) = found.changes
    assert "3.13" in change.after
    assert newer in change.after
    (lines,) = found.kept.values()
    assert [x.strip() for x in lines if x[0] in "+-"] == [
        '-          python-version: "3.13"',
        '+          python-version: "3.12"',
    ]


def test_upgrade_writes_only_what_git_can_undo(
    mart: Path, newer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """It asks, it refuses to lose work, and then it changes the file."""
    assert main(["upgrade", str(mart), "--dry-run"]) == 0
    assert main(["upgrade", str(mart)]) == 1  # nobody to ask
    assert not git(mart, "status", "--porcelain")
    flow = mart / FLOW
    before = flow.read_bytes()
    flow.write_bytes(before + b"\n")
    assert main(["upgrade", str(mart), "--yes"]) == 1
    assert "aren't committed" in capsys.readouterr().err
    flow.write_bytes(before)
    assert main(["upgrade", str(mart), "--yes"]) == 0
    assert newer in flow.read_text(encoding="utf-8")


def test_upgrade_adds_a_workflow_only_when_asked(mart: Path) -> None:
    """A vocabulary with releases has a workflow that watches it."""
    digest(mart, "1.0.0")
    watch = mart / ".github/workflows/vocabulary.yml"
    assert main(["upgrade", str(mart), "--yes"]) == 0
    assert not watch.exists()
    assert main(["upgrade", str(mart), "--yes", "--add"]) == 0
    assert "bind pull --check" in watch.read_text(encoding="utf-8")


# --- a newer vocabulary ----------------------------------------------------


@pytest.mark.parametrize(
    ("pinned", "out", "code"),
    [("1.9.0", "1.10.0", 1), ("1.10.0", "1.10.0", 0), ("2.0.0", "1.9.0", 0)],
)
def test_pull_says_whether_there_is_a_newer_release(
    mart: Path,
    monkeypatch: pytest.MonkeyPatch,
    pinned: str,
    out: str,
    code: int,
) -> None:
    """GitHub leads to the newest one, and versions are not words."""
    asked = []

    def lands(address: str) -> str:
        asked.append(address)
        return f"https://github.com/acme/terms/releases/tag/v{out}"

    monkeypatch.setattr(pin, "_lands", lands)
    digest(mart, pinned)
    assert main(["-C", str(mart), "bind", "pull", "--check"]) == code
    assert asked == ["https://github.com/acme/terms/releases/latest"]


def test_pull_takes_the_newest_when_no_version_is_named(
    mart: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The version is asked for, and then pulled as ever."""
    digest(mart, "1.0.0")
    text = (mart / "acme.json").read_text(encoding="utf-8")
    home = "https://github.com/acme/terms/releases"
    monkeypatch.setattr(pin, "_lands", lambda _: f"{home}/tag/v1.1.0")
    asked = []

    def fetch(where: str) -> str:
        asked.append(where)
        return text.replace("1.0.0", "1.1.0")

    monkeypatch.setattr(pin, "fetch", fetch)
    assert main(["-C", str(mart), "bind", "pull", "acme"]) == 0
    assert asked == [f"{home}/download/v1.1.0/acme-1.1.0-digest.json"]
    assert (mart / "acme-1.1.0.digest.json").is_file()


def test_another_digest_of_the_same_version_is_not_taken_silently(
    mart: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The pin would read the same, and mean something else.

    As when the vocabulary's files have moved on since the release, and
    somebody pulls what they make now. The same data in another layout is the
    same release, and one without a version is none.
    """
    digest(mart, "1.0.0")
    held = json.loads((mart / "acme.json").read_text(encoding="utf-8"))
    pull = ["-C", str(mart), "bind", "pull", "acme"]
    same = mart / "same.json"
    same.write_text(json.dumps(held, indent=4), encoding="utf-8")
    assert main([*pull, str(same)]) == 0
    before = (mart / "varda.yaml").read_text(encoding="utf-8")
    pinned = mart / "acme-1.0.0.digest.json"
    release = pinned.read_text(encoding="utf-8")

    held["entities"] = [{"iri": "https://acme.example/new", "kind": "term"}]
    mine = mart / "mine.json"
    mine.write_text(json.dumps(held), encoding="utf-8")
    capsys.readouterr()
    assert main([*pull, str(mine)]) == 1
    said = capsys.readouterr().err
    assert "acme 1.0.0 is pinned already" in said
    assert "1 added, 0 changed, 0 retired, 0 removed" in said
    assert f"varda bind pull acme {mine} --replace" in said
    assert pinned.read_text(encoding="utf-8") == release
    assert (mart / "varda.yaml").read_text(encoding="utf-8") == before
    assert main([*pull, str(mine), "--replace"]) == 0
    assert "acme.example/new" in pinned.read_text(encoding="utf-8")

    del held["ontology"]["version"]
    mine.write_text(json.dumps(held), encoding="utf-8")
    assert main([*pull, str(mine)]) == 0
    held["entities"] = []
    mine.write_text(json.dumps(held), encoding="utf-8")
    assert main([*pull, str(mine)]) == 0


def test_no_release_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    """A repository without releases leads to the empty list."""
    settings = bind.Settings("", {}, releases={"acme": "github:acme/terms"})
    home = "https://github.com/acme/terms/releases"
    monkeypatch.setattr(pin, "_lands", lambda _: home)
    with pytest.raises(BindError, match="no release yet"):
        pin.newest(settings, "acme")
    other = bind.Settings("", {}, releases={"acme": "https://x/{version}"})
    with pytest.raises(BindError, match="no way to ask"):
        pin.newest(other, "acme")


# --- doctor ----------------------------------------------------------------


def looked(mart: Path, web: dict[str, tuple[int, str]]) -> dict[str, str]:
    """Look at a project with a web of our own: each area's worst sign."""
    found = doctor.look(project.load(mart), lambda a: web.get(a, (404, "")))
    return {c.area: c.status for c in found}


def test_doctor_looks_at_what_is_around_the_tables(
    mart: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An old workflow, a newer vocabulary and a website that isn't there."""
    monkeypatch.setattr(making, "__version__", "9.1.2")
    digest(mart, "1.0.0")
    tag = "https://github.com/acme/terms/releases/tag/v1.1.0"
    monkeypatch.setattr(pin, "_lands", lambda _: tag)
    site = "https://ac.github.io/Rm/"
    checks = list(doctor.look(project.load(mart), lambda _: (404, "")))
    said = {(c.area, c.status) for c in checks}
    assert ("Workflows", "warn") in said
    assert ("Vocabulary", "warn") in said
    assert ("Website", "fail") in said
    assert "varda bind pull acme" in doctor.render(project.load(mart), checks)
    held = json.dumps({"source": {"version": "0.1.0"}})
    good = {site: (200, ""), f"{site}bindings.json": (200, held)}
    assert looked(mart, good)["Website"] == "ok"
    assert looked(mart, {site: (0, "no route")})["Website"] == "skip"
    odd = {site: (200, ""), f"{site}bindings.json": (200, "[]")}
    assert looked(mart, odd)["Website"] == "warn"


# --- serve -----------------------------------------------------------------


@pytest.fixture
def shown(mart: Path) -> Iterator[int]:
    """Show the project's site, on a free port."""
    running = server.Server(mart, 0, server.Preview)
    threading.Thread(target=running.serve_forever, daemon=True).start()
    yield running.server_address[1]
    running.shutdown()
    running.server_close()


def ask(
    port: int, path: str, method: str = "GET", host: str = ""
) -> tuple[int, str]:
    """Ask for a page."""
    talk = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    talk.request(method, path, headers={"Host": host or f"127.0.0.1:{port}"})
    answer = talk.getresponse()
    return answer.status, answer.read().decode("utf-8")


def test_serve_shows_the_files_as_they_are_now(mart: Path, shown: int) -> None:
    """A page asked again has what was written since."""
    status, before = ask(shown, "/")
    assert status == 200
    assert "Customer" not in before
    (mart / "tables").mkdir()
    (mart / "tables/customer.yaml").write_text(TABLE, encoding="utf-8")
    assert "Customer" in ask(shown, "/")[1]
    assert ask(shown, "/nothing.html")[0] == 404
    assert ask(shown, "/", host="evil.example")[0] == 403
    assert ask(shown, "/", method="POST")[0] == 403


# --- which project ---------------------------------------------------------


def test_the_project_is_named_once_or_found(
    mart: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """By its folder, with -C, or as the nearest one upwards."""
    assert main(["-C", str(mart), "check"]) == 0
    assert main(["-C", str(mart), "check", str(mart)]) == 2
    assert "once" in capsys.readouterr().err
    assert main(["-C", str(mart), "init", "--title", "T"]) == 2
    assert main(["-C", str(mart / "no"), "check"]) == 2
    inner = mart / "tables"
    inner.mkdir()
    monkeypatch.chdir(inner)
    for command in (["check"], ["codeowners"], ["upgrade"], ["rules"]):
        capsys.readouterr()
        main(command)
        assert "varda.yaml here" not in capsys.readouterr().err
    monkeypatch.chdir(mart.parent)
    assert main(["check"]) == 2
    assert "varda init" in capsys.readouterr().err


def test_the_tutorial_starts_as_termlooms_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same five commands; termloom's tests ask the same of its own."""
    page = (ROOT / "docs/getting-started.md").read_text(encoding="utf-8")
    said = re.findall(r"^\$ (.+)$", page, re.MULTILINE)
    words = [line.replace("varda", "TOOL").split()[:2] for line in said[:5]]
    assert [w[0] if w[0] == "cd" else " ".join(w) for w in words] == [
        "uv tool",
        "TOOL init",
        "cd",
        "TOOL check",
        "TOOL serve",
    ]
    monkeypatch.chdir(tmp_path)
    assert main(shlex.split(said[1])[1:]) == 0
    monkeypatch.chdir(tmp_path / words[2][1])
    assert main(["check", "--strict"]) == 0
    shown = re.search(r'title="varda.yaml"\n(.*?)```', page, re.DOTALL)
    assert shown
    assert Path("varda.yaml").read_text(encoding="utf-8") == shown[1]


def test_the_readme_of_a_project_names_real_commands(mart: Path) -> None:
    """What it tells people to type exists."""
    text = (mart / "README.md").read_text(encoding="utf-8")
    for command in re.findall(r"^varda (\w+)", text, re.MULTILINE):
        with pytest.raises(SystemExit) as stopped:
            main([command, "--help"])
        assert stopped.value.code == 0
    assert api.load(mart).version == "0.1.0"
    assert __version__


# --- the documentation -----------------------------------------------------


def test_every_page_is_in_the_menu() -> None:
    """A page left out of it is one nobody finds."""
    setup = tomllib.loads((ROOT / "zensical.toml").read_text(encoding="utf-8"))
    named = set(re.findall(r"'([\w/-]+\.md)'", str(setup["project"]["nav"])))
    docs = ROOT / "docs"
    pages = {p.relative_to(docs).as_posix() for p in docs.rglob("*.md")}
    names = ("fields", "rules", "cli")
    made = {f"reference/{name}.md" for name in names}
    assert named == pages | made


def test_nothing_installs_from_github_after_the_release() -> None:
    """The mark `until 0.7.0` says when a page goes back to PyPI."""

    def number(version: str) -> tuple[int, ...]:
        return tuple(int(n) for n in version.split(".")[:3])

    for page in (ROOT / "README.md", *(ROOT / "docs").rglob("*.md")):
        text = page.read_text(encoding="utf-8")
        for until in re.findall(r"(?:<!--|#) until (\d+\.\d+\.\d+)\b", text):
            assert number(until) > number(__version__), page.name
