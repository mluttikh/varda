"""``varda doctor``: what to look at in a project, besides its tables.

Whether the workflows are of this version, whether a vocabulary has a newer
release, and whether the website and the manifest are where the project says.
It asks the web for the last two, which is why it is not part of ``varda
check``: a check gives the same answer offline, and tomorrow.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

from varda import __version__, api, github, pin
from varda.bind import BindError

from . import codeowners, making

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from .reader import Project

OK, INFO, WARN, FAIL, SKIP = "ok", "info", "warn", "fail", "skip"
#: The signs termloom's doctor has too.
SIGNS = {OK: "✓", INFO: "i", WARN: "!", FAIL: "✗", SKIP: "-"}


@dataclass(frozen=True)
class Check:
    """One thing looked at, and what to do about it."""

    area: str
    status: str
    said: str
    fix: str = ""


def read(address: str) -> tuple[int, str]:
    """Read an address: its status, and what it says; 0 for no answer."""
    request = urllib.request.Request(  # noqa: S310 - reader wants http(s)
        address, headers={"User-Agent": "varda-doctor"}
    )
    try:
        with urllib.request.urlopen(request, timeout=github.TIMEOUT) as answer:  # noqa: S310
            return answer.status, answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except OSError as exc:
        return 0, str(getattr(exc, "reason", exc))


def look(
    project: Project,
    web: Callable[[str], tuple[int, str]] = read,
) -> Iterator[Check]:
    """Look at everything, in the order a person would."""
    yield _tables(project)
    yield from _workflows(project)
    yield from _owners(project)
    yield from _vocabularies(project)
    yield from _website(project, web)


def _tables(project: Project) -> Check:
    report = api.check(project.model)
    errors = len(report.errors)
    if errors:
        return Check(
            "Files",
            FAIL,
            f"The tables have {errors} error{'s' * (errors > 1)}.",
            "Run varda check: it says where.",
        )
    count = len(project.model.tables)
    return Check("Files", OK, f"{count} table{'s' * (count != 1)}, no errors.")


def _workflows(project: Project) -> Iterator[Check]:
    area = "Workflows"
    found = making.upgrade(project)
    if found.behind:
        yield Check(
            area,
            WARN,
            f"You use varda {__version__} here, and the workflows on GitHub "
            f"install {', '.join(found.behind)}.",
            "Run varda upgrade: it shows what it would change, and asks first.",
        )
    elif found.changes:
        names = ", ".join(c.path.name for c in found.changes)
        yield Check(
            area,
            INFO,
            f"There is a newer version of {names}.",
            "Run varda upgrade: it shows what it would change, and asks first.",
        )
    if found.missing:
        names = ", ".join(p.name for p in found.missing)
        yield Check(
            area,
            INFO,
            f"varda has a workflow you don't use: {names}.",
            "Run varda upgrade --add to add it, if you have none that does it.",
        )
    if not (found.behind or found.changes or found.missing):
        yield Check(area, OK, f"As varda {__version__} makes them.")


def _owners(project: Project) -> Iterator[Check]:
    if not project.settings.data.get(codeowners.SETTING):
        return
    try:
        found = codeowners.plan(project)
    except codeowners.OwnersError as exc:
        yield Check("Owners", FAIL, str(exc))
        return
    if found.changed:
        yield Check(
            "Owners",
            WARN,
            f"{found.path.name} doesn't name who owns each table now.",
            "Run varda codeowners.",
        )
    else:
        yield Check("Owners", OK, f"{found.path.name} is up to date.")


def _vocabularies(project: Project) -> Iterator[Check]:
    area = "Vocabulary"
    # One that another project shares is that project's to pull.
    own = project.settings.data.get("vocabulary") or {}
    for name in own.get("pinned") or {}:
        try:
            state = pin.state(project.registry.config, name)
        except BindError as exc:
            yield Check(area, SKIP, f"{name}: {exc}.")
            continue
        if state.behind:
            yield Check(
                area,
                WARN,
                f"{state}.",
                f"Run varda bind pull {name}: it says what changes for your "
                "tables.",
            )
        else:
            yield Check(area, OK, f"{state}.")


def _website(
    project: Project, web: Callable[[str], tuple[int, str]]
) -> Iterator[Check]:
    area = "Website"
    site = project.site
    if not site:
        yield Check(
            area,
            INFO,
            "varda.yaml doesn't say where the website is.",
            "Add site: with its address, so that a vocabulary can link to "
            "your tables.",
        )
        return
    status, said = web(site)
    if status != HTTPStatus.OK:
        yield _absent(area, site, status, said)
        return
    status, said = web(f"{site}bindings.json")
    if status != HTTPStatus.OK:
        yield _absent(area, f"{site}bindings.json", status, said)
        return
    try:
        held = json.loads(said)["source"].get("version")
    except (ValueError, KeyError, TypeError, AttributeError):
        yield Check(
            area,
            WARN,
            f"{site}bindings.json is not a binding manifest.",
            "Publish what varda generate --only bindings writes there.",
        )
        return
    mine = project.model.version
    yield Check(area, OK, f"{site} is there, with bindings.json.")
    if held != mine:
        yield Check(
            area,
            INFO,
            f"It has version {held or 'none'}, and your files are version "
            f"{mine or 'none'}.",
        )


def _absent(area: str, address: str, status: int, said: str) -> Check:
    if status == HTTPStatus.NOT_FOUND:
        return Check(
            area,
            FAIL,
            f"There is nothing at {address}.",
            "On GitHub, choose GitHub Actions under Settings, Pages, and run "
            "the publish workflow on main. Is the address in varda.yaml "
            "right?",
        )
    why = f"it answered {status}" if status else said
    return Check(area, SKIP, f"Could not read {address}: {why}.")


def render(project: Project, checks: list[Check]) -> str:
    """Write it down, an area at a time."""
    out = [f"varda doctor: {project.title}", ""]
    area = ""
    for check in checks:
        if check.area != area:
            area = check.area
            out.append(area)
        out.append(f"  {SIGNS[check.status]} {check.said}")
        if check.fix:
            out.append(f"      Fix: {check.fix}")
    fails = sum(c.status == FAIL for c in checks)
    warns = sum(c.status == WARN for c in checks)
    good = "All good."
    many = f"{fails} problem(s), {warns} warning(s)."
    return "\n".join([*out, "", many if fails or warns else good])
