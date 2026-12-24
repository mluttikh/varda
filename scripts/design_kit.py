"""Bring termloom's design kit into the package, or say that it is behind.

    python scripts/design_kit.py            # the published kit
    python scripts/design_kit.py FOLDER     # or one on this computer
    python scripts/design_kit.py --check    # only compare, and fail if behind

The kit is termloom's colours, shared parts and icons, as a folder it
publishes with its documentation. Varda's site and editor use a copy, in
``src/varda/project/static/kit``, so both tools look the same and neither
needs the other. Change a colour in termloom, never in the copy: a test
compares each file with the checksum the kit came with.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
import urllib.request

PUBLISHED = "https://mluttikh.github.io/termloom/design-kit/"
KIT = pathlib.Path(__file__).parents[1] / "src/varda/project/static/kit"


def read(source: str, name: str) -> str:
    """Read one file of a kit, from a web address or a folder."""
    if source.startswith("https://"):
        with urllib.request.urlopen(source + name, timeout=30) as answer:  # noqa: S310 - https only
            text: str = answer.read().decode("utf-8")
            return text
    return (pathlib.Path(source) / name).read_text(encoding="utf-8")


def main() -> int:
    """Compare the copy with its source, and bring what is newer."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("source", nargs="?", default=PUBLISHED)
    parser.add_argument("--check", action="store_true")
    given = parser.parse_args()
    said = read(given.source, "kit.json")
    kit = json.loads(said)
    here = KIT / "kit.json"
    have = here.read_text(encoding="utf-8") if here.is_file() else "{}"
    if json.loads(have) == kit:
        print(f"the design kit is up to date ({kit['version']})")
        return 0
    if given.check:
        print(
            f"termloom's design kit is now {kit['version']}: "
            "run python scripts/design_kit.py"
        )
        return 1
    files = {name: read(given.source, name) for name in kit["files"]}
    for name, text in files.items():
        if hashlib.sha256(text.encode()).hexdigest() != kit["files"][name]:
            print(f"{name} is not the file kit.json describes; try again")
            return 1
    KIT.mkdir(parents=True, exist_ok=True)
    for name, text in {**files, "kit.json": said}.items():
        (KIT / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"brought design kit {kit['version']}; now look at the pages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
