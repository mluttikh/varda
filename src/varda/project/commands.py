"""The commands for table files: convert, schema, site, codeowners, edit."""

from __future__ import annotations

import pathlib
import sys
from typing import TYPE_CHECKING

from varda import api

from . import codeowners, convert, reader, schema, server, site

if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping

    from varda.snapshot import Model

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


def add(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the commands."""
    p_convert = sub.add_parser(
        "convert", help="turn a LinkML model into a folder of table files"
    )
    p_convert.add_argument("model", help="the LinkML file")
    p_convert.add_argument("--out", required=True, help="a new folder")
    p_convert.set_defaults(fn=cmd_convert)

    p_schema = sub.add_parser(
        "schema",
        help="make an editor complete and explain a project's files",
    )
    p_schema.add_argument("project", help="the project's folder")
    p_schema.set_defaults(fn=cmd_schema)

    p_site = sub.add_parser("site", help="write a project's documentation site")
    p_site.add_argument("project", help="the project's folder")
    p_site.add_argument("--out", default="site", help="output directory")
    p_site.set_defaults(fn=cmd_site)

    p_owners = sub.add_parser(
        "codeowners",
        help="have GitHub ask a table's owner to review its changes",
    )
    p_owners.add_argument("project", help="the project's folder")
    p_owners.add_argument(
        "--check",
        action="store_true",
        help="write nothing, and fail if CODEOWNERS is out of date",
    )
    p_owners.set_defaults(fn=cmd_codeowners)

    p_edit = sub.add_parser("edit", help="edit a project in the browser")
    p_edit.add_argument("project", help="the project's folder")
    p_edit.add_argument("--port", type=int, default=8765)
    p_edit.add_argument(
        "--no-open",
        action="store_true",
        help="print the address and leave the browser alone",
    )
    p_edit.set_defaults(fn=cmd_edit)


def _project(args: argparse.Namespace) -> Model | None:
    """Load the project a command names, or say that it is none."""
    if not reader.is_project(args.project):
        print(
            f"{args.project} is not a project: it has no {reader.PROJECT}",
            file=sys.stderr,
        )
        return None
    return api.load(args.project)


def _write(root: pathlib.Path, files: Mapping[str, str]) -> None:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def cmd_convert(args: argparse.Namespace) -> int:
    """Write a LinkML model as table files, in a folder that is empty."""
    out = pathlib.Path(args.out)
    if out.exists() and any(out.iterdir()):
        print(f"{out} is not empty; nothing was written", file=sys.stderr)
        return EXIT_USAGE
    files, left = convert.convert(api.load(args.model))
    _write(out, files)
    print(f"wrote {len(files)} files to {out}")
    for what in left:
        print(f"left behind  {what}")
    return EXIT_OK


def cmd_schema(args: argparse.Namespace) -> int:
    """Write the JSON Schemas, and VS Code's settings where it has none."""
    model = _project(args)
    if model is None or model.project is None:
        return EXIT_USAGE
    root = model.project.root
    files = schema.files(model.project)
    settings = ".vscode/settings.json"
    if (root / settings).exists() and (
        (root / settings).read_text(encoding="utf-8") != files[settings]
    ):
        print(f"{root / settings} is yours and stays as it is; it needs:")
        print(files.pop(settings))
    _write(root, files)
    print(f"wrote {', '.join(files)}")
    return EXIT_OK


def cmd_site(args: argparse.Namespace) -> int:
    """Write the site."""
    model = _project(args)
    if model is None:
        return EXIT_USAGE
    files = site.build(model)
    out = pathlib.Path(args.out)
    _write(out, files)
    print(f"wrote {len(files)} files; open {out / 'index.html'}")
    return EXIT_OK


def cmd_codeowners(args: argparse.Namespace) -> int:
    """Write who owns each table to the CODEOWNERS file, or compare."""
    model = _project(args)
    if model is None or model.project is None:
        return EXIT_USAGE
    try:
        found = codeowners.plan(model.project)
    except codeowners.OwnersError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_FAIL
    if found.unowned:
        print(f"no owner for {', '.join(found.unowned)}")
    if not found.changed:
        print(f"{found.path} is up to date")
        return EXIT_OK
    if args.check:
        print(
            f"{found.path} is out of date; run varda codeowners {args.project}"
        )
        return EXIT_FAIL
    found.write()
    print(f"wrote {found.path}")
    return EXIT_OK


def cmd_edit(args: argparse.Namespace) -> int:
    """Serve the editor until it is stopped."""
    if _project(args) is None:
        return EXIT_USAGE
    root = pathlib.Path(args.project)
    root = root.parent if root.name == reader.PROJECT else root
    server.serve(root, port=args.port, browser=not args.no_open)
    return EXIT_OK
