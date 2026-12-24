"""What the editor's page asks, and which part of the editor answers.

The page is the same everywhere. On somebody's computer a small server hears
its questions (:mod:`.server`), and on a website varda itself does, in the
browser (:mod:`.browser`).
"""

from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus
from typing import Any

from .editor import EditError, Editor, StaleError

Question = Callable[[Editor, dict[str, Any]], dict[str, Any]]

#: What the page can ask, and which part of the editor answers.
QUESTIONS: dict[tuple[str, str], Question] = {
    ("GET", "/api/project"): lambda e, _: e.project(),
    ("GET", "/api/beside"): lambda e, _: e.beside(),
    ("GET", "/api/place"): lambda e, g: e.place(str(g.get("name"))),
    ("GET", "/api/places"): lambda e, _: e.places(),
    ("GET", "/api/changes"): lambda e, _: e.changes(),
    ("GET", "/api/table"): lambda e, g: e.table(str(g.get("file"))),
    ("POST", "/api/preview"): lambda e, g: e.preview(
        str(g.get("file")), g["data"], g.get("was")
    ),
    ("POST", "/api/save"): lambda e, g: e.save(
        str(g.get("file")), g["data"], g.get("hash"), g.get("was")
    ),
    ("POST", "/api/rename"): lambda e, g: e.rename(
        str(g.get("file")),
        str(g.get("name") or ""),
        str(g.get("title") or ""),
        g.get("hash"),
        only_say=g.get("only_say") is True,
    ),
    ("POST", "/api/rename-column"): lambda e, g: e.rename_column(
        str(g.get("file")), g, g.get("hash")
    ),
    ("POST", "/api/delete"): lambda e, g: e.delete(
        str(g.get("file")), g.get("hash")
    ),
    ("POST", "/api/restore"): lambda e, g: e.restore(str(g.get("file"))),
    ("POST", "/api/undo"): lambda e, g: e.undo(
        str(g.get("file")), only_say=g.get("only_say") is True
    ),
    ("POST", "/api/requirements"): lambda e, g: e.requirements(g["said"]),
    ("POST", "/api/requirements/save"): lambda e, g: e.save_requirements(
        g["said"], str(g.get("hash"))
    ),
}


def answer(
    editor: Editor, command: str, path: str, given: dict[str, Any]
) -> tuple[HTTPStatus, dict[str, Any]]:
    """Answer one question of the page's, or say why not."""
    ask = QUESTIONS.get((command, path))
    if ask is None:
        return HTTPStatus.NOT_FOUND, {"error": "there is nothing here"}
    try:
        return HTTPStatus.OK, ask(editor, given)
    except StaleError as exc:
        return HTTPStatus.CONFLICT, {"error": str(exc)}
    except (EditError, ValueError, OSError) as exc:
        return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
