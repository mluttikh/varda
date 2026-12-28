"""Finding a project inside an installed Python package.

``shared: ['package:acme_core/model']`` names the folder ``model`` of the
package ``acme_core``, wherever that is installed. Nothing of the package is
run to find it: a model is data, and reading it should not start somebody's
code. That is why ``importlib.resources`` is not used, which imports first.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import pathlib
import posixpath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

#: How a setting says that a folder is in a package.
PACKAGE = "package:"
#: What people try, from other tools and from an earlier varda.
OTHERS = ("pkg:", "pkg://", "package://", "python:")
EXAMPLE = "package:acme_core/model"


def split(said: str) -> tuple[str, str]:
    """Take ``package:acme_core/model`` apart: the package, and the folder."""
    name, _, inside = said.removeprefix(PACKAGE).partition("/")
    return name, inside.strip("/")


def folder(said: str) -> str:
    """Give where it is from the folder that packages are installed in."""
    name, inside = split(said)
    return posixpath.join(name.replace(".", "/"), inside).rstrip("/")


def beside(said: str, way: str) -> str:
    """Name a folder that a project in a package leads to, as in ``../base``."""
    name, _ = split(said)
    top = name.replace(".", "/")
    found = posixpath.normpath(posixpath.join(folder(said), way))
    if found == top or found.startswith(f"{top}/"):
        found = name + found.removeprefix(top)
    return f"{PACKAGE}{found}"


def find(said: str) -> tuple[pathlib.Path | None, str]:
    """Find the folder, or say why there is none."""
    name, inside = split(said)
    if any(p in {"..", "."} for p in inside.split("/")) or "\\" in said:
        return None, f"write a folder inside the package, as in {EXAMPLE}"
    tops = (
        list(_folders(name))
        if all(part.isidentifier() for part in name.split("."))
        else []
    )
    if not tops:
        return None, _missing(name, inside)
    for top in tops:
        if (top / inside / "varda.yaml").is_file():
            return top / inside, ""
    if not any(top.is_dir() for top in tops):
        return (
            None,
            f"{name} is installed as a zip file; varda needs a folder",
        )
    where = f"in {inside} of it" if inside else "in it"
    return None, (
        f"the package {name} is there, but {where} is no varda.yaml; does its "
        "build include the YAML files?"
    )


def _folders(name: str) -> Iterator[pathlib.Path]:
    """List where a package is, without running any of it.

    Finding ``acme.core`` the usual way runs ``acme/__init__.py``. So that is
    only done below a package that has none, and the rest is a matter of
    folders.
    """
    parts = name.split(".")
    for i in range(1, len(parts) + 1):
        try:
            spec = importlib.util.find_spec(".".join(parts[:i]))
        except (ImportError, ValueError):
            return
        if spec is None or spec.submodule_search_locations is None:
            return
        if spec.origin is not None or i == len(parts):
            for top in spec.submodule_search_locations:
                found = pathlib.Path(top, *parts[i:])
                if i == len(parts) or found.is_dir():
                    yield found
            return


def _missing(name: str, inside: str) -> str:
    """Say that there is no such package, and what was meant perhaps."""
    after = f"/{inside}" if inside else ""
    for guess in dict.fromkeys((name.replace("-", "_"), *_imported_as(name))):
        if guess != name and guess.isidentifier() and any(_folders(guess)):
            return (
                f"there is no package {name} to import; write "
                f"{PACKAGE}{guess}{after}"
            )
    return (
        f"there is no package {name or 'here'} where varda runs; install it "
        "in the same Python environment as varda"
    )


def _imported_as(name: str) -> list[str]:
    """List what a distribution is imported as, such as yaml for PyYAML."""
    try:
        files = importlib.metadata.files(name) or []
    except (importlib.metadata.PackageNotFoundError, ValueError):
        return []
    tops = {f.parts[0] for f in files if len(f.parts) > 1}
    # Its own workings, such as `_yaml`, come after what it is known by.
    return sorted(tops, key=lambda top: (top.startswith("_"), top))
