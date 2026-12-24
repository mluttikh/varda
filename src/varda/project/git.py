"""Asking Git about a project, where there is a Git and the project is in it.

Only questions: varda never commits, and never changes what Git keeps.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable


def ask(folder: pathlib.Path, *args: str, given: str = "") -> bytes | None:
    """Ask Git; ``None`` when it isn't there or doesn't know the folder."""
    if shutil.which("git") is None:
        return None
    # Asking for the status may refresh the index. Not while somebody commits.
    found = subprocess.run(  # noqa: S603 - our own arguments
        ["git", "--no-optional-locks", *args],  # noqa: S607 - people's own git
        cwd=folder,
        input=given.encode(),
        capture_output=True,
        check=False,
    )
    return None if found.returncode else found.stdout


def text(folder: pathlib.Path, *args: str) -> str | None:
    """Ask Git for something to read."""
    found = ask(folder, *args)
    return None if found is None else _read(found)


def _read(found: bytes) -> str:
    return found.decode("utf-8", errors="replace").replace("\r\n", "\n")


def committed(folder: pathlib.Path) -> bool:
    """Say whether there is a commit to compare the folder with."""
    return ask(folder, "rev-parse", "--verify", "HEAD") is not None


def touched(folder: pathlib.Path, *inside: str) -> list[str]:
    """List the files that differ from the last commit, new ones too."""
    # Git names files from the top of the repository, wherever it is asked.
    prefix = (text(folder, "rev-parse", "--show-prefix") or "").strip()
    found = text(
        folder,
        *("status", "--porcelain", "-z", "--no-renames"),
        *("--untracked-files=all", "--", *inside),
    )
    names = {line[3:] for line in (found or "").split("\0") if line}
    return sorted(n.removeprefix(prefix) for n in names if n.startswith(prefix))


def last(folder: pathlib.Path, files: Iterable[str]) -> dict[str, str]:
    """Read files as the last commit has them, without those it hasn't."""
    files = list(files)
    asked = "".join(f"HEAD:./{file}\n" for file in files)
    rest = ask(folder, "cat-file", "--batch", given=asked) or b""
    out: dict[str, str] = {}
    for file in files:
        # "<object> blob <size>", and then as many bytes; or "… missing".
        said, _, rest = rest.partition(b"\n")
        if said.endswith(b"missing") or b" blob " not in said:
            continue
        size = int(said.rsplit(b" ", 1)[1])
        out[file] = _read(rest[:size])
        rest = rest[size + 1 :]
    return out
