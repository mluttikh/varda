"""The editor on a website: varda running in the visitor's own browser.

There is no server and no Git. The website holds the project's files as they
were when it was made (:mod:`.web`), and Pyodide, which is Python for the
browser, puts them in a folder that exists only in memory. What somebody
changes there stays with them: the page keeps it, and gives it back the next
time. It leaves the browser as a request, a GitHub issue that says what should
change, once they ask for that.

Nothing here needs a browser, so the tests run it as any other module.
"""

from __future__ import annotations

import dataclasses
import difflib
import json
import pathlib
from typing import TYPE_CHECKING, Any

from . import pending, questions
from .editor import Editor

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: Questions that only ask, though they send something along.
ASKING = {"/api/preview", "/api/requirements", "/api/request"}
#: As many titles as fit in one line above a request.
FEW = 3

#: What was there before, and what is there now; ``None`` is no file.
Work = dict[str, tuple[str | None, str | None]]


@dataclasses.dataclass(frozen=True)
class Origin:
    """Where a website's copy of the files is from."""

    #: The repository's address, such as ``https://github.com/acme/mart``.
    repository: str = ""
    commit: str = ""
    #: The project's own folder in the repository, ending in ``/``, or ``""``.
    inside: str = ""


class Session:
    """One visitor's project: the website's files, and their own changes."""

    def __init__(
        self,
        home: pathlib.Path,
        *,
        root: str,
        files: Mapping[str, str],
        origin: Origin,
        work: Mapping[str, Sequence[str | None]] | None = None,
    ) -> None:
        """Put the files in ``home``, and what was changed before on top.

        ``root`` is the project's folder in ``home``; beside it may be the
        projects it shares dimensions of.
        """
        for rel, text in files.items():
            _write(home / rel, text)
        self.root = home / root
        self.origin = origin
        before = {
            pathlib.PurePosixPath(rel).relative_to(root).as_posix(): text
            for rel, text in files.items()
            if pathlib.PurePosixPath(rel).is_relative_to(root)
        }
        self.editor = Editor(self.root, pending.ours(before))
        #: Files that somebody else changed too since they were changed here.
        self.crossed: list[str] = []
        for rel, (was, now) in (work or {}).items():
            there = before.get(rel)
            if there == now or rel not in pending.ours({rel: ""}):
                continue  # the website has it by now
            if there != was:
                self.crossed.append(rel)
            _write(self.root / rel, now)

    @property
    def work(self) -> Work:
        """What differs from the website, for the page to keep."""
        found = self.editor.differing() or []
        out: Work = {}
        for one in found:
            if one.was and one.was != one.file:
                out[one.was] = (one.before, None)
                out[one.file] = (None, one.now)
            else:
                out[one.file] = (one.before, one.now)
        return out

    def ask(
        self, command: str, path: str, given: dict[str, Any]
    ) -> dict[str, Any]:
        """Answer the page: a status, what it asked, and the work to keep."""
        if path == "/api/beside":  # looking for other editors is for a server
            return {"status": 200, "found": {"beside": []}}
        if path == "/api/request":
            said = request(self.editor.differing() or [], self.origin)
            return {"status": 200, "found": said}
        status, said = questions.answer(self.editor, command, path, given)
        out: dict[str, Any] = {"status": int(status), "found": said}
        wrote = command == "POST" and path not in ASKING
        if wrote and status < 400 and not given.get("only_say"):  # noqa: PLR2004
            out["work"] = self.work
        return out


def _write(path: pathlib.Path, text: str | None) -> None:
    if text is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# --- a request -------------------------------------------------------------


def request(found: Sequence[pending.Pending], origin: Origin) -> dict[str, str]:
    """Write a request for these changes: a title, and what goes below it.

    It says in words what should change, and has the lines themselves, so who
    takes it over can apply them with Git instead of doing it all again.
    """
    lines = [line for one in found for line in _in_words(one)]
    patch = "".join(_patch(one, origin.inside) for one in found)
    fence = "```"
    while fence in patch:
        fence += "`"
    made = f", made from {origin.commit[:7]}" if origin.commit else ""
    how = (
        f"From varda's editor on the website{made}. To take it over, save "
        "the lines as `change.diff` and run `git apply change.diff`, or make "
        "the change in the editor."
    )
    parts = [
        "\n".join(["**What changes**", "", *lines]),
        "<details><summary>The lines</summary>",
        f"{fence}diff\n{patch}{fence}",
        "</details>",
        how,
    ]
    body = "\n\n".join(parts)
    return {"title": _title(found), "body": f"{body}\n"}


def _title(found: Sequence[pending.Pending]) -> str:
    if len(found) == 1 and found[0].state == "new":
        return f"New: {found[0].title}"
    titles = [one.title for one in found]
    if len(titles) > FEW:
        return f"Change {len(titles)} tables and lists"
    *rest, last = titles
    return f"Change {', '.join(rest)} and {last}" if rest else f"Change {last}"


def _in_words(one: pending.Pending) -> list[str]:
    before = {"renamed": " from ", "moved": " from "}.get(one.state, "")
    state = one.state + (f"{before}{one.once or 'no folder'}" if before else "")
    return [
        f"- **{one.title}**, {state}",
        *(f"  - {what}" for what in pending.differences(one)),
    ]


def _patch(one: pending.Pending, inside: str) -> str:
    """Write what differs in one file, as Git applies it.

    A table with another name is one file that went and one that came.
    """
    if one.was and one.was != one.file:
        gone = dataclasses.replace(one, file=one.was, now=None)
        came = dataclasses.replace(one, was="", before=None)
        return _patch(gone, inside) + _patch(came, inside)
    name = f"{inside}{one.file}"
    lines = difflib.unified_diff(
        _lines(one.before),
        _lines(one.now),
        "/dev/null" if one.before is None else f"a/{name}",
        "/dev/null" if one.now is None else f"b/{name}",
    )
    return "".join(
        line
        if line.endswith("\n")
        else f"{line}\n\\ No newline at end of file\n"
        for line in lines
    )


def _lines(text: str | None) -> list[str]:
    """Split at line ends only: a value may hold what Python calls one too."""
    parts = (text or "").split("\n")
    return [f"{p}\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


# --- what the browser calls ------------------------------------------------


def start(home: str, project: str, work: str) -> Session:
    """Start with the website's ``project.json`` and what the page kept."""
    given = json.loads(project)
    return Session(
        pathlib.Path(home),
        root=given["root"],
        files=given["files"],
        origin=Origin(**given["origin"]),
        work=json.loads(work),
    )


def ask(session: Session, command: str, path: str, given: str) -> str:
    """Answer a question that came as text, with text."""
    try:
        said = session.ask(command, path, json.loads(given))
    except Exception as exc:  # noqa: BLE001 - said on the page instead
        said = {"status": 500, "found": {"error": f"varda stopped: {exc!r}"}}
    return json.dumps(said, ensure_ascii=False)
