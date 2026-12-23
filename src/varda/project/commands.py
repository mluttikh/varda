"""The commands for table files: convert, schema, site, codeowners, edit.

And what ``varda bind`` does when it is given table files.
"""

from __future__ import annotations

import pathlib
import sys
from typing import TYPE_CHECKING

from varda import api, linkml, pin, suggest
from varda.bind import BindError

from . import binding, codeowners, reader, schema, server, site

if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping

    from varda.snapshot import Model

    from .binding import Done
    from .reader import Project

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
    files, left = linkml.convert(args.model)
    _write(out, files)
    print(f"wrote {len(files)} files to {out}")
    for what in left:
        print(what)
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


# ---------------------------------------------------------------------------
# varda bind
# ---------------------------------------------------------------------------

#: How many of what nothing was found for is worth naming.
SHOWN = 8


def _readable(root: pathlib.Path) -> Project:
    """Read a project to change it, unless a file of it can't be read."""
    project = reader.load(root)
    docs = (project.settings, *project.tables.values(), *project.codes.values())
    for doc in docs:
        if doc.problems:
            rel = doc.path.relative_to(root)
            msg = f"{rel} can't be read; run varda check {root}"
            raise BindError(msg)
    return project


def _finish(project: Project, done: Done) -> None:
    """Say what a command left alone, and write the rest."""
    if done.left:
        print("\nleft as they are:")
        for line in done.left:
            print(f"  {line}")
    if done.texts:
        done.write(project.root)
        print(f"\nwrote {', '.join(done.texts)}")


def bind_enums(root: pathlib.Path, args: argparse.Namespace) -> int:
    """Bring the code lists up to date, or make one from a term."""
    if args.term is None and (args.name or args.system):
        print("--name and --system go with a term", file=sys.stderr)
        return EXIT_USAGE
    project = _readable(root)
    done = binding.codes(project, args.term, name=args.name, system=args.system)
    for line in done.said:
        print(line)
    _finish(project, done)
    if not done.texts and not done.left:
        print("nothing to write: the code lists have what the vocabulary has")
    for rel in done.texts if args.term else ():
        if rel not in project.codes:
            name = reader.load(root).codes[rel].data["codes"]
            print(f"use it as the type of a column: `type: {name}`")
    return EXIT_OK


def bind_pull(root: pathlib.Path, args: argparse.Namespace) -> int:
    """Pin another release of a vocabulary, and say what it changes."""
    _readable(root)
    pulled, done = binding.pull(root, args.name, args.source)
    version = pulled.new.version or "unreleased"
    if pulled.unchanged:
        print(f"{pulled.name} {version} is pinned already, unchanged")
        return EXIT_OK
    was = ""
    if pulled.old is not None:
        was = f" (was {pulled.old.version or 'unreleased'})"
    print(f"pinned {pulled.name} {version}{was}")
    if pulled.old is not None:
        print(f"  {pin.summary(pulled.old, pulled.new)}")
    now = reader.load(root)
    lines = list(binding.moved(now, pulled))
    for title, said in (
        ("what changed for these files", lines),
        ("code lists", done.said),
        ("left as they are", done.left),
    ):
        if said:
            print("\n  ".join([f"\n{title}:", *said]))
    if pulled.old is not None and not (lines or done.said or done.left):
        print("\nnone of the terms these files name has changed")
        return EXIT_OK
    follow = ""
    if binding.renamed(now, pulled.new):
        follow = f"`varda bind fix {root}` to follow the renames, and "
    print(f"\nrun {follow}`varda check {root}` to see what is left")
    return EXIT_OK


def bind_fix(root: pathlib.Path, args: argparse.Namespace) -> int:
    """Write what replaces the retired terms the files still name."""
    project = _readable(root)
    done = binding.follow(project, replaced=args.replaced)
    for line in done.said:
        print(line)
    if args.dry_run:
        wanted, done.texts = bool(done.texts), {}
        _finish(project, done)
        return EXIT_FAIL if wanted else EXIT_OK
    _finish(project, done)
    if not done.said:
        print(f"nothing in {root} names a retired term it can follow")
    else:
        print(f"run `varda check {root}` to see what is left")
    return EXIT_OK


def bind_suggest(root: pathlib.Path, args: argparse.Namespace) -> int:
    """Propose what tables and columns mean; write it only when asked."""
    project = _readable(root)
    found = suggest.plan(project.model)
    wanted = set(args.accept or ())
    unknown = sorted(wanted - {s.where for s in found.found})
    if unknown:
        print(
            f"nothing is proposed for {', '.join(unknown)}; --accept takes a "
            "table or Table.column that `varda bind suggest` lists",
            file=sys.stderr,
        )
        return EXIT_USAGE
    for one in found.found:
        print(f"{one.where}: {one.means}  {one.label}")
        print(f"    {one.why}")
    own = {str(doc.data.get("codes")) for doc in project.codes.values()}
    lists = [c for c in found.code_lists if c.enum in own]
    if lists:
        print("\ncode lists that are a term's:")
        for code_list in lists:
            print(f"  {code_list.enum}: {code_list.why}")
            print(f"    {code_list.command} --model {root}")
    if found.left:
        more = ", …" if len(found.left) > SHOWN else ""
        print(f"\nnothing found for {', '.join(found.left[:SHOWN])}{more}")
    if not found.found:
        return EXIT_OK
    chosen = [s for s in found.found if args.apply or s.where in wanted]
    if not chosen:
        print(
            "\nwrite them with --apply, or the ones you choose with "
            "--accept TABLE[.COLUMN], or take them over in `varda edit`"
        )
        return EXIT_OK
    _finish(project, binding.propose(project, chosen))
    return EXIT_OK
