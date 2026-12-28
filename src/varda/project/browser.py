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
import importlib
import json
import pathlib
import sys
from typing import TYPE_CHECKING, Any

from . import beside, pending, questions, reader
from .editor import Editor

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: Questions that only ask, though they send something along.
ASKING = {
    "/api/preview",
    "/api/requirements",
    "/api/request",
    "/api/proposal",
    "/api/unsent",
}
#: What only the page on a website asks.
OWN = {
    "/api/request",
    "/api/proposal",
    "/api/unsent",
    "/api/sent",
    "/api/settle",
}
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
    #: The same for the folder that all the files are in; ``None`` if some
    #: are from outside the repository.
    top: str | None = None


#: The folder with what is in an installed package elsewhere.
PACKAGES = ".packages"


class Session:
    """One visitor's project: the website's files, and their own changes."""

    def __init__(
        self,
        home: pathlib.Path,
        given: Mapping[str, Any],
        *,
        draft: Mapping[str, str | None] | None = None,
        work: Mapping[str, Sequence[str | None]] | None = None,
    ) -> None:
        """Put the files in ``home``, and what was changed before on top.

        ``given`` is the website's ``project.json``: its ``files``, and which
        folder of them is the project (``root``); beside it may be those it
        shares dimensions of. ``draft`` are the files that the
        visitor's own branch on GitHub has otherwise, and ``work`` is what
        only their browser has yet.
        """
        files, root = given["files"], given["root"]
        for rel, text in files.items():
            _write(home / rel, text)
        if any(rel.startswith(f"{PACKAGES}/") for rel in files):
            sys.path.insert(0, str(home / PACKAGES))
            importlib.invalidate_caches()
        self.root = home / root
        self.origin = Origin(**given["origin"])
        before = pending.ours(
            {
                pathlib.PurePosixPath(rel).relative_to(root).as_posix(): text
                for rel, text in files.items()
                if pathlib.PurePosixPath(rel).is_relative_to(root)
            }
        )
        self.editor = Editor(self.root, before)
        #: What is kept elsewhere: on the website, or in the draft on GitHub.
        self.saved = dict(before)
        self.sent(draft or {})
        for rel in dict.fromkeys(draft or {}, "") | before:
            _write(self.root / rel, self.saved.get(rel))
        #: What somebody else changed too, and how it was before that.
        self.crossed: dict[str, str | None] = {}
        for rel, (was, now) in (work or {}).items():
            there = self.saved.get(rel)
            if there == now or not pending.ours({rel: ""}):
                continue  # it has arrived by now
            if there != was:
                self.crossed[rel] = was
            _write(self.root / rel, now)

    @property
    def work(self) -> Work:
        """What only this browser has, for the page to keep."""
        now = reader.texts(self.root)
        settings = self.root / reader.PROJECT
        now[reader.PROJECT] = settings.read_text(encoding="utf-8")
        differs = sorted(
            rel
            for rel in {**self.saved, **now}
            if self.saved.get(rel) != now.get(rel)
        )
        return {
            rel: (self.crossed.get(rel, self.saved.get(rel)), now.get(rel))
            for rel in differs
        }

    def unsent(self) -> dict[str, Any]:
        """Give what the draft on GitHub doesn't have yet, and its name.

        Not what somebody else changed too: that waits for a choice.
        """
        work = {r: w for r, w in self.work.items() if r not in self.crossed}
        found = pending.since(self.root, self.saved)
        mine = [p for p in found if p.file in work or p.was in work]
        return {
            "title": _title(mine),
            "files": [
                {"path": rel, "was": was, "text": now}
                for rel, (was, now) in work.items()
            ],
        }

    def sent(self, files: Mapping[str, str | None]) -> None:
        """Take in what the draft on GitHub has now."""
        for rel, text in files.items():
            if text is None:
                self.saved.pop(rel, None)
            elif pending.ours({rel: text}):
                self.saved[rel] = text

    def settle(self, file: str, *, mine: bool) -> None:
        """Choose between two changes to one file: this one, or the other."""
        if file in self.crossed:
            if not mine:
                _write(self.root / file, self.saved.get(file))
            del self.crossed[file]

    def _changes(self, found: dict[str, Any]) -> dict[str, Any]:
        """Add what somebody else changed too."""
        now = self.work
        crossed = [
            pending.Pending(rel, rel, self.saved.get(rel), now[rel][1])
            for rel in self.crossed
            if rel in now
        ]
        return found | {
            "crossed": [
                {
                    "file": p.file,
                    "title": p.title,
                    "what": pending.differences(p),
                    "gone": p.before is None,
                }
                for p in crossed
            ]
        }

    def ask(
        self, command: str, path: str, given: dict[str, Any]
    ) -> dict[str, Any]:
        """Answer the page: a status, what it asked, and the work to keep."""
        own = self._own(path, given)
        if own is not None:
            status, said = 200, own
        else:
            found = questions.answer(self.editor, command, path, given)
            status, said = int(found[0]), found[1]
        if path == "/api/changes" and status == 200:  # noqa: PLR2004
            said = self._changes(said)
        out: dict[str, Any] = {"status": status, "found": said}
        wrote = command == "POST" and path not in ASKING
        if wrote and status < 400 and not given.get("only_say"):  # noqa: PLR2004
            out["work"] = self.work
        return out

    def _own(self, path: str, given: dict[str, Any]) -> dict[str, Any] | None:
        """Answer what only a website's page asks."""
        if path in {"/api/sent", "/api/settle"}:
            if path == "/api/sent":
                self.sent(given["files"])
            else:
                self.settle(str(given["file"]), mine=given.get("mine") is True)
            return {}
        if path == "/api/unsent":
            return self.unsent()
        if path == "/api/beside":  # only a server can look on its computer
            return {"beside": beside.online(reader.load(self.root))}
        if path not in {"/api/request", "/api/proposal"}:
            return None
        found = self.editor.differing() or []
        if path == "/api/proposal":
            return proposal(found)
        return request(found, self.origin)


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
        _all_in_words(found),
        "<details><summary>The lines</summary>",
        f"{fence}diff\n{patch}{fence}",
        "</details>",
        how,
    ]
    body = "\n\n".join(parts)
    return {"title": _title(found), "body": f"{body}\n"}


def proposal(found: Sequence[pending.Pending]) -> dict[str, str]:
    """Write a pull request for these changes; it shows the lines itself."""
    body = f"{_all_in_words(found)}\n\nFrom varda's editor on the website."
    return {"title": _title(found), "body": f"{body}\n"}


def _all_in_words(found: Sequence[pending.Pending]) -> str:
    lines = [line for one in found for line in _in_words(one)]
    return "\n".join(["**What changes**", "", *lines])


def _title(found: Sequence[pending.Pending]) -> str:
    if not found:
        return ""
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


def start(home: str, project: str, work: str, draft: str = "{}") -> Session:
    """Start with the project's files and what the page kept, in JSON.

    ``home`` is a folder that isn't there yet: another start has another.
    """
    return Session(
        pathlib.Path(home),
        json.loads(project),
        draft=json.loads(draft),
        work=json.loads(work),
    )


def ask(session: Session, command: str, path: str, given: str) -> str:
    """Answer a question that came as text, with text."""
    try:
        said = session.ask(command, path, json.loads(given))
    except Exception as exc:  # noqa: BLE001 - said on the page instead
        said = {"status": 500, "found": {"error": f"varda stopped: {exc!r}"}}
    return json.dumps(said, ensure_ascii=False)
