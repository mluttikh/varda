"""Starting a project, and keeping what varda put in it up to date.

``varda init`` writes a ``varda.yaml``, a README and the workflows. The first
two are the project's own from then on. The workflows stay varda's until
somebody changes one: their first line has a checksum of the rest, so ``varda
upgrade`` can tell, and never overwrites what a person wrote. The version they
install and the folder they work in may be changed freely.
"""

from __future__ import annotations

import dataclasses
import difflib
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import yaml

from varda import __version__

from . import reader

if TYPE_CHECKING:
    from collections.abc import Iterable

START = pathlib.Path(__file__).parent / "start"
WORKFLOWS = ".github/workflows"
#: The first line of a workflow varda made: its version, and the checksum.
MADE = re.compile(r"# Made by varda (\d[\w.]*) \(([0-9a-f]{12})\)[^\n]*\n")
#: The lines of a workflow that are the project's to change.
OWN = re.compile(r"^( +(VARDA|MODEL): )(.*)$", re.MULTILINE)
#: What a workflow installs, when that is one minor release of varda.
PIN = re.compile(r"\bvarda(~=|==)(\d+)\.(\d+)\.(\d+|\*)(?![\w.*])")
IGNORED = (
    "# What varda serve and varda site write\n/site/\n/public/\n"
    "# Where the vocabulary's editor is on this computer (varda edit)\n"
    "/varda.local.yaml\n"
)


class MakingError(Exception):
    """Why nothing was written, in words for people."""


def _minor(version: str) -> tuple[int, int]:
    major, minor = version.split(".")[:2]
    return int(major), int(minor)


def default_spec() -> str:
    """Name what a workflow installs: this minor release."""
    major, minor = _minor(__version__)
    return f"varda~={major}.{minor}.0"


# --- one workflow ----------------------------------------------------------


def _sum(body: str) -> str:
    """Take the checksum, whatever the project's own lines say."""
    same = OWN.sub(r"\1", body)
    return hashlib.sha256(same.encode()).hexdigest()[:12]


def _yaml(value: str) -> str:
    """Write a text on one line of YAML, quoted when it has to be."""
    try:
        same = "\n" not in value and yaml.safe_load(f"a: {value}") == {
            "a": value
        }
    except yaml.YAMLError:
        same = False
    return value if same else json.dumps(value, ensure_ascii=False)


def workflow(name: str, spec: str, model: str) -> str:
    """Write a workflow of this version of varda."""
    body = (START / name).read_text(encoding="utf-8")
    body = body.replace("__VARDA__", _yaml(spec))
    body = body.replace("__MODEL__", _yaml(model))
    head = (
        f"# Made by varda {__version__} ({_sum(body)}). `varda upgrade` renews "
        "it, unless\n# you change more than VARDA and MODEL below.\n"
    )
    return head + body


def _body(text: str) -> str | None:
    """Give a workflow without its first lines, when varda made it."""
    if MADE.match(text) is None:
        return None
    _, _, rest = text.partition("\n")
    return rest.partition("\n")[2]


def _is_untouched(text: str) -> bool:
    made, body = MADE.match(text), _body(text)
    return made is not None and body is not None and _sum(body) == made[2]


def _own(text: str) -> dict[str, str]:
    """Read the lines that are the project's: VARDA and MODEL."""
    return {name: value.strip() for _, name, value in OWN.findall(text)}


def _repin(text: str) -> str:
    """Move what is installed to this version, when it is an older one."""
    now = __version__

    def move(found: re.Match[str]) -> str:
        if (int(found[2]), int(found[3])) >= _minor(now):
            return found[0]
        if found[1] == "~=":
            return default_spec()
        major, minor = _minor(now)
        return (
            f"varda=={major}.{minor}.*" if found[4] == "*" else f"varda=={now}"
        )

    return "".join(
        line if line.lstrip().startswith("#") else PIN.sub(move, line)
        for line in text.splitlines(keepends=True)
    )


# --- starting --------------------------------------------------------------


def _git(folder: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Ask Git; one that isn't installed knows nothing of the folder."""
    if shutil.which("git") is None:
        return subprocess.CompletedProcess(args, 1, "", "")
    return subprocess.run(  # noqa: S603 - our own arguments
        ["git", *args],  # noqa: S607 - the git people have
        cwd=folder,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _top(root: pathlib.Path) -> pathlib.Path:
    """Find where GitHub reads ``.github``: the top of the repository."""
    found = _git(root, "rev-parse", "--show-toplevel")
    return pathlib.Path(found.stdout.strip()) if not found.returncode else root


def _places(root: pathlib.Path, name: str) -> tuple[pathlib.Path, str, str]:
    """Say where the workflows go, the project's folder there, and a prefix.

    A repository may hold more than one project, so the files of one that
    isn't at the top have its name.
    """
    top = _top(root).resolve()
    inside = root.resolve().relative_to(top).as_posix()
    return top / WORKFLOWS, inside, "" if inside == "." else f"{name}-"


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "model"


def _settings(  # noqa: PLR0913 - what varda.yaml says
    name: str,
    *,
    title: str,
    description: str,
    iri: str,
    site: str,
    repository: str,
) -> str:
    said = [f"name: {_yaml(name)}", f"title: {_yaml(title)}"]
    if description:
        said.append(f"description: {_yaml(description)}")
    said.append("version: 0.1.0")
    if iri:
        said.append(f"iri: {_yaml(iri)}")
    if site:
        said += [
            "# Where the workflow in .github publishes the website.",
            f"site: {site}",
        ]
    if repository:
        said += ["generators:", "  bindings:", f"    repository: {repository}"]
    return "\n".join(said) + "\n"


def start(  # noqa: PLR0913 - what varda init asks
    root: pathlib.Path,
    *,
    title: str,
    name: str = "",
    description: str = "",
    iri: str = "",
    repo: str = "",
    spec: str = "",
) -> list[pathlib.Path]:
    """Write a new project; a file that is there already stays as it is."""
    if (root / reader.PROJECT).exists():
        msg = (
            f"{root / reader.PROJECT} is there already. For newer workflows, "
            "run varda upgrade"
        )
        raise MakingError(msg)
    if repo and not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        msg = f"write the repository as owner/name, not {repo}"
        raise MakingError(msg)
    name = name or _slug(title)
    owner, _, short = repo.lower().partition("/")
    site = f"https://{owner}.github.io/"
    if short != f"{owner}.github.io":  # the repository of the owner's own site
        site += f"{repo.partition('/')[2]}/"
    root.mkdir(parents=True, exist_ok=True)
    folder, inside, prefix = _places(root, name)
    readme = (START / "README.md").read_text(encoding="utf-8")
    files = {
        root / reader.PROJECT: _settings(
            name,
            title=title,
            description=description,
            iri=iri,
            site=site if repo else "",
            repository=f"https://github.com/{repo}" if repo else "",
        ),
        root / "README.md": readme.replace("__TITLE__", title),
        root / ".gitignore": IGNORED,
        folder / f"{prefix}publish.yml": workflow(
            "publish.yml", spec or default_spec(), inside
        ),
    }
    written = []
    for path, text in files.items():
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    return written


# --- upgrading -------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    """A workflow to write, and why."""

    path: pathlib.Path
    before: str
    after: str
    why: str

    def diff(self) -> list[str]:
        """Show what changes in it."""
        lines = difflib.unified_diff(
            self.before.splitlines(), self.after.splitlines(), lineterm="", n=1
        )
        return [x for x in lines if not x.startswith(("---", "+++"))]


@dataclass
class Upgrade:
    """What ``varda upgrade`` would do."""

    changes: list[Change] = field(default_factory=list)
    #: Made by varda and changed since: what this version's has instead.
    kept: dict[pathlib.Path, list[str]] = field(default_factory=dict)
    #: The workflows varda could add, by path.
    missing: dict[pathlib.Path, str] = field(default_factory=dict)
    #: The older versions of varda the workflows install, such as ``0.5``.
    behind: list[str] = field(default_factory=list)


def _read(path: pathlib.Path) -> str:
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _older(texts: Iterable[str]) -> list[str]:
    found = {
        (int(m[2]), int(m[3]))
        for text in texts
        for line in text.splitlines()
        if not line.lstrip().startswith("#")
        for m in PIN.finditer(line)
    }
    now = _minor(__version__)
    return [f"{a}.{b}" for a, b in sorted(found) if (a, b) < now]


def upgrade(project: reader.Project) -> Upgrade:
    """Work out what is new for the workflows of a project."""
    data = project.settings.data
    named = str(data.get("name") or project.root.name)
    folder, inside, prefix = _places(project.root, named)
    texts = {
        path: _read(path)
        for path in (sorted(folder.iterdir()) if folder.is_dir() else ())
        if path.suffix in {".yml", ".yaml"}
    }
    # A workflow of another project in the repository is not this one's.
    texts = {
        path: text
        for path, text in texts.items()
        if _own(text).get("MODEL", inside).strip("\"'") == inside
    }
    out = Upgrade(behind=_older(texts.values()))
    said = (_own(text).get("VARDA") for text in texts.values())
    spec = next((s.strip("\"'") for s in said if s), default_spec())
    wanted = ["publish.yml"]
    if (data.get("vocabulary") or {}).get("releases"):
        wanted.append("vocabulary.yml")
    for name in wanted:
        path = folder / f"{prefix}{name}"
        text = texts.get(path)
        if text is not None:
            now = _repin(_as_theirs(workflow(name, spec, inside), text))
            if _is_untouched(text):
                texts.pop(path)
                if _body(text) != _body(now):
                    out.changes.append(Change(path, text, now, "renewed"))
            elif (body := _body(text)) is not None:
                theirs = Change(path, _repin(body), _body(now) or "", "")
                out.kept[path] = theirs.diff()
        elif not path.exists():
            out.missing[path] = _repin(workflow(name, spec, inside))
    for path, text in texts.items():
        if text != _repin(text):
            why = "only the version it installs"
            out.changes.append(Change(path, text, _repin(text), why))
    return out


def _as_theirs(now: str, text: str) -> str:
    """Give a workflow the lines that are the project's own."""
    own = _own(text)
    return OWN.sub(lambda m: m[1] + own.get(m[2], m[3]), now)


def adding(found: Upgrade) -> Upgrade:
    """Give the same upgrade, with the workflows that are missing."""
    more = [Change(p, "", t, "added") for p, t in found.missing.items()]
    return dataclasses.replace(
        found, changes=[*found.changes, *more], missing={}
    )


def write(root: pathlib.Path, changes: Iterable[Change]) -> None:
    """Write the changes, once Git can undo them."""
    changes = list(changes)
    paths = [str(c.path) for c in changes if c.before]
    if paths:
        status = _git(root, "status", "--porcelain", "--ignored", "--", *paths)
        if status.returncode:
            msg = (
                "The project isn't in Git, so this couldn't be undone. Run "
                "git init and commit everything first."
            )
            raise MakingError(msg)
        if status.stdout.strip():
            names = ", ".join(x[3:] for x in status.stdout.splitlines())
            msg = f"These files have changes that aren't committed: {names}."
            raise MakingError(msg)
    for change in changes:
        crlf = change.path.is_file() and b"\r\n" in change.path.read_bytes()
        text = change.after.replace("\n", "\r\n") if crlf else change.after
        change.path.parent.mkdir(parents=True, exist_ok=True)
        change.path.write_bytes(text.encode("utf-8"))
