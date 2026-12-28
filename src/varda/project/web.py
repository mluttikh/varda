"""Putting the editor on a project's website (``varda site --editor``).

The website gets a folder ``edit/`` with the editor's page, varda itself, the
project's files and Pyodide. A visitor's browser needs nothing else and asks
no other server, so it also works behind a company's own door. What happens in
the browser is in :mod:`.browser`.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import importlib.metadata
import importlib.resources
import io
import json
import os
import pathlib
import posixpath
import re
import tarfile
import urllib.error
import urllib.request
import zipfile
from typing import TYPE_CHECKING

import yaml

from varda.registry import Config, installed

from . import browser, git, packages, reader, site
from .browser import Origin

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from .reader import Project

FOLDER = "edit"
STATIC = pathlib.Path(__file__).parent / "static"

#: The one Pyodide this varda was tried with. For another: change these two
#: and run ``scripts/web_check.py``, which goes through the editor in browsers.
PYODIDE = "314.0.8"
SHA256 = "9a52704e0ae5b07aaacb8e4fed9f1658e8024694a078695ea45ac79dee4cefcb"
PACKAGE = f"https://registry.npmjs.org/pyodide/-/pyodide-{PYODIDE}.tgz"
#: What of it a website needs. The licence is named in the first.
NEEDED = (
    "README.md",
    "package.json",
    "pyodide.mjs",
    "pyodide.asm.mjs",
    "pyodide.asm.wasm",
    "pyodide-lock.json",
    "python_stdlib.zip",
)
#: Any time will do for the files in a zip, as long as it is the same one.
ALWAYS = (2000, 1, 1, 0, 0, 0)


class WebError(Exception):
    """The editor can't be put on the website."""


# --- Pyodide ---------------------------------------------------------------


def _cache() -> pathlib.Path:
    home = os.environ.get("XDG_CACHE_HOME") or pathlib.Path.home() / ".cache"
    return pathlib.Path(home) / "varda" / f"pyodide-{PYODIDE}.tgz"


def pyodide(folder: pathlib.Path | None = None) -> dict[str, bytes]:
    """Read Pyodide from a folder, or download it once and keep it."""
    if folder is not None:
        missing = [n for n in NEEDED if not (folder / n).is_file()]
        if missing:
            msg = f"{folder} has no {', '.join(missing)}; it should be the "
            msg += f"contents of {PACKAGE}"
            raise WebError(msg)
        return {name: (folder / name).read_bytes() for name in NEEDED}
    kept = _cache()
    packed = kept.read_bytes() if kept.is_file() else b""
    if hashlib.sha256(packed).hexdigest() != SHA256:
        packed = _download()
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(packed)
    out = {}
    with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
        for name in NEEDED:
            member = archive.extractfile(f"package/{name}")
            if member is None:
                msg = f"there is no {name} in {PACKAGE}"
                raise WebError(msg)
            out[name] = member.read()
    return out


def _download() -> bytes:
    try:
        with urllib.request.urlopen(PACKAGE, timeout=60) as answer:
            packed: bytes = answer.read()
    except (urllib.error.URLError, TimeoutError) as exc:
        msg = f"could not download {PACKAGE}: {exc}. Where that is not "
        msg += "allowed, unpack it yourself and name its folder with --pyodide"
        raise WebError(msg) from exc
    if hashlib.sha256(packed).hexdigest() != SHA256:
        msg = f"{PACKAGE} is not the file this varda knows"
        raise WebError(msg)
    return packed


# --- varda -----------------------------------------------------------------


def _own() -> Iterator[tuple[str, bytes]]:
    """Give the files of varda, and of PyYAML, which it needs."""
    top = pathlib.Path(__file__).parent.parent
    for path in sorted(top.rglob("*")):
        rel = path.relative_to(top)
        code = path.suffix == ".py" and rel.parts[0] != "linkml"
        given = len(rel.parts) > 1 and rel.parts[0] == "project"
        data = given and path.suffix in {
            ".yaml",
            ".css",
            ".js",
            ".json",
            ".html",
        }
        names = rel.name == "standard.json"  # what V912 reads
        if path.is_file() and (code or data or names):
            yield f"varda/{rel.as_posix()}", path.read_bytes()
    for path in sorted(pathlib.Path(yaml.__file__).parent.glob("*.py")):
        yield f"yaml/{path.name}", path.read_bytes()
    for entry in importlib.metadata.files("pyyaml") or ():
        if entry.name == "LICENSE":
            yield "yaml/LICENSE", entry.read_binary()


def _zip(files: Iterable[tuple[str, bytes]]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files:
            archive.writestr(
                zipfile.ZipInfo(name, ALWAYS), content, zipfile.ZIP_DEFLATED
            )
    return out.getvalue()


# --- the project -----------------------------------------------------------


def _read(*projects: Project) -> Iterator[pathlib.Path]:
    """Name every file that projects are read from, in full."""
    for one in projects:
        root = _absolute(one.root)
        yield _absolute(one.settings.path)
        yield from (root / rel for rel in reader.texts(one.root))
        yield from sorted((root / "fields").glob("*.yaml"))
        pinned = one.registry.pinned
        yield from (
            _absolute(d.path) for d in (pinned.digests if pinned else ())
        )


def _absolute(path: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(os.path.abspath(path))  # noqa: PTH100 - links stay


def _packaged(
    shared: Mapping[str, Project],
) -> tuple[dict[pathlib.Path, str], list[Project]]:
    """Give the files that are in a Python package a place, and the rest.

    A browser has no packages installed, and where they are here is nobody's
    business. So they get a folder of their own, where varda finds them.
    """
    out: dict[pathlib.Path, str] = {}
    rest = []
    for origin, one in shared.items():
        if not origin.startswith(packages.PACKAGE):
            rest.append(one)
            continue
        at = posixpath.join(browser.PACKAGES, packages.folder(origin))
        for path in _read(one):
            way = os.path.relpath(path, _absolute(one.root))
            rel = pathlib.Path(way).as_posix()
            out.setdefault(path, posixpath.normpath(posixpath.join(at, rel)))
    return out, rest


def bundle(project: Project, origin: Origin) -> dict[str, object]:
    """Gather a project's files for the browser, with their place."""
    installed_as, others = _packaged(project.shared.projects)
    paths = set(_read(project, *others)) - set(installed_as)
    root = _absolute(project.root)
    top = pathlib.Path(os.path.commonpath([root, *(p.parent for p in paths)]))
    rel = root.relative_to(top).as_posix()
    inside = "" if rel == "." else f"{rel}/"
    if origin.inside.endswith(inside):
        above = origin.inside.removesuffix(inside)
        origin = dataclasses.replace(origin, top=above)
    return {
        "title": project.title,
        "name": str(project.settings.data.get("name") or ""),
        "root": rel,
        "files": {
            p.relative_to(top).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(paths)
        }
        | {
            rel: p.read_text(encoding="utf-8")
            for p, rel in sorted(installed_as.items(), key=lambda x: x[1])
        },
        "origin": vars(origin),
    }


def origin(project: Project) -> Origin:
    """Find where the files are from: the repository, and which commit."""
    generators = project.settings.data.get("generators") or {}
    said = (generators.get("bindings") or {}).get("repository")
    server, name = (
        os.environ.get(key, "")
        for key in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY")
    )
    address = str(said or (f"{server}/{name}" if server and name else ""))
    known = re.match(r"https://[^/\s]+/[\w.-]+/[\w.-]+?(?=\.git$|/?$)", address)
    return Origin(
        repository=known.group(0) if known else "",
        commit=(git.text(project.root, "rev-parse", "HEAD") or "").strip(),
        inside=(
            git.text(project.root, "rev-parse", "--show-prefix") or ""
        ).strip(),
    )


def _api(address: str) -> dict[str, str]:
    """Say where GitHub answers programs, for a repository's address."""
    server, owner, name = address.rsplit("/", 2)
    host = server.removeprefix("https://")
    api = f"{server}/api/v3"
    if host == "github.com" or host.endswith(".ghe.com"):
        api = f"https://api.{host}"
    return {"repo": f"{owner}/{name}", "webUrl": server, "apiUrl": api}


def _policy(page: str, api: str) -> str:
    """Let the page run only its own scripts, and send nothing elsewhere.

    Somebody's key to GitHub may be in it, so nothing a file says may ever
    run, or take that key along.
    """
    inline = [
        site.theme(),
        *re.findall(r"<script>(.*?)</script>", page, re.DOTALL),
    ]
    sums = " ".join(
        f"'sha256-{base64.b64encode(hashlib.sha256(t.encode()).digest()).decode()}'"
        for t in inline
    )
    return "; ".join(
        (
            "default-src 'none'",
            f"script-src 'self' 'wasm-unsafe-eval' {sums}",
            "worker-src 'self'",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data:",
            f"connect-src 'self' {api}".rstrip(),
            "frame-src 'self'",
            "base-uri 'none'",
            "form-action 'none'",
        )
    )


def files(project: Project, runtime: dict[str, bytes]) -> dict[str, bytes]:
    """Write everything for ``edit/``: each file's path, and what is in it."""
    more = [
        extension.name
        for one in (project, *project.shared.projects.values())
        for extension in installed(Config(one.settings.path, one.settings.data))
    ]
    if more:
        msg = (
            "the editor on a website can't run an extension yet, and without "
            f"{', '.join(more)} it would say other things than varda check"
        )
        raise WebError(msg)
    where = origin(project)
    own = _zip(_own())
    given = json.dumps(bundle(project, where), ensure_ascii=False)
    # Named after what is in it, so that a browser never mixes old and new.
    named = {
        f"varda-{_mark(own)}.zip": own,
        f"project-{_mark(given.encode())}.json": given.encode(),
    }
    python = f"pyodide-{PYODIDE}"
    scripts = {
        name: (STATIC / name).read_bytes()
        for name in (
            "edit.js",
            "edit.css",
            "palette.js",
            "tryout.js",
            "web.js",
            "worker.js",
        )
    }
    scripts["github.js"] = (STATIC / "kit" / "github.js").read_bytes()
    # The scripts have no name of their own for each version, so say one.
    marks = {n: f"{n}?{_mark(content)}" for n, content in scripts.items()}
    draft = (STATIC / "draft.js").read_text(encoding="utf-8")
    draft = draft.replace('"./github.js"', f'"./{marks["github.js"]}"')
    scripts["draft.js"] = draft.encode()
    marks["draft.js"] = f"draft.js?{_mark(draft.encode())}"
    [varda, mine] = named
    github = _api(where.repository) if where.repository else None
    needs = {
        "repository": where.repository,
        "github": github,
        "signIn": project.sign_in,
        "python": f"./{python}/",
        "varda": varda,
        "project": mine,
        "worker": marks["worker.js"],
        "draft": f"./{marks['draft.js']}",
        # What the page can count while it comes, and so knows to be whole.
        "sizes": {
            **{name: len(content) for name, content in named.items()},
            **{
                name: len(content)
                for name, content in runtime.items()
                if name.endswith((".wasm", ".zip"))
            },
        },
    }
    page = site.editor(
        assets="../assets/",
        scripts=f"<script>window.VARDA_WEB = {json.dumps(needs)}</script>\n"
        '<script src="web.js"></script>\n',
    )
    for name, marked in marks.items():
        page = page.replace(f'"{name}"', f'"{marked}"')
    policy = _policy(page, github["apiUrl"] if github else "")
    page = page.replace(
        "<head>",
        '<head>\n<meta http-equiv="Content-Security-Policy" '
        f'content="{policy}">',
        1,
    )
    return {
        "index.html": page.encode(),
        **scripts,
        **named,
        **{f"{python}/{name}": content for name, content in runtime.items()},
    }


def _mark(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()[:10]
