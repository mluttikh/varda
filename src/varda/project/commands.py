"""The commands for a project: init, serve, edit, doctor, upgrade and more.

And what ``varda bind`` does when it is given table files.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from typing import TYPE_CHECKING

from varda import api, gen_bindings, gen_sql, linkml, mcp, pin, suggest
from varda.bind import BindError

from . import (
    binding,
    codeowners,
    doctor,
    from_duckdb,
    from_sqlalchemy,
    importer,
    making,
    reader,
    schema,
    server,
    site,
    web,
)
from .found import ImportFailedError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from varda.snapshot import Model

    from .binding import Done
    from .reader import Project

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


def add(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the commands."""
    _add_project(sub)
    _add_files(sub)


#: What each command says of the folder it works on.
FOLDER = "the project's folder (default: this one, or the nearest above it)"


def _add_project(
    sub: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register what a project is started, seen and looked after with."""
    p_init = sub.add_parser(
        "init",
        help="start a project",
        description=(
            "Write a varda.yaml, a README and the workflow that checks each "
            "pull request and publishes the website. A file that is there "
            "already stays as it is."
        ),
    )
    p_init.add_argument(
        "directory",
        nargs="?",
        default=".",
        help="folder to create it in (default: the current folder)",
    )
    p_init.add_argument("--title", required=True, help="the model's title")
    p_init.add_argument(
        "--name", default="", help="its short name (default: from the title)"
    )
    p_init.add_argument(
        "--description", default="", help="a sentence about the model"
    )
    p_init.add_argument(
        "--iri", default="", help="the web address that identifies the model"
    )
    p_init.add_argument(
        "--repo", default="", help="its GitHub repository, as owner/name"
    )
    p_init.add_argument(
        "--dialect",
        default="",
        choices=sorted(gen_sql.DIALECTS),
        help="the database the tables are for",
    )
    p_init.add_argument(
        "--tool-spec",
        default="",
        help=(
            "what the workflows install (default: this minor release, as in "
            "varda~=0.6.0)"
        ),
    )
    p_init.set_defaults(fn=cmd_init, apart=True)

    for name, fn, port, text in (
        ("serve", cmd_serve, 8766, "show the website in the browser"),
        ("edit", cmd_edit, 8765, "edit a project in the browser"),
    ):
        p_open = sub.add_parser(name, help=text)
        p_open.add_argument("project", nargs="?", help=FOLDER)
        p_open.add_argument(
            "--port", type=int, default=port, help=f"by default {port}"
        )
        p_open.add_argument(
            "--no-open",
            "--no-browser",
            action="store_true",
            help="print the address and leave the browser alone",
        )
        p_open.set_defaults(fn=fn)

    p_mcp = sub.add_parser(
        "mcp",
        help="let an AI assistant ask what the tables mean",
        description=(
            "Serve the tables to an AI assistant, over the Model Context "
            "Protocol. The assistant starts this command itself; it reads "
            "the project's files, and no database."
        ),
    )
    p_mcp.add_argument("project", nargs="?", help=FOLDER)
    p_mcp.set_defaults(fn=cmd_mcp)

    p_doctor = sub.add_parser(
        "doctor",
        help="look at the workflows, the vocabulary and the website",
        description=(
            "Say what to do about a project besides its tables: whether its "
            "workflows are of this version, whether a vocabulary has a newer "
            "release, and whether the website is where varda.yaml says. It "
            "reads the web, and changes nothing."
        ),
    )
    p_doctor.add_argument("project", nargs="?", help=FOLDER)
    p_doctor.set_defaults(fn=cmd_doctor)

    p_upgrade = sub.add_parser(
        "upgrade",
        help="bring the workflows varda made to this version",
        description=(
            "Show what is new in the workflows varda made, and ask before "
            "changing them. One that you changed stays as it is, except for "
            "the version of varda it installs. Nothing is committed."
        ),
    )
    p_upgrade.add_argument("project", nargs="?", help=FOLDER)
    p_upgrade.add_argument(
        "--add",
        action="store_true",
        help="also add the workflows the project doesn't have",
    )
    p_upgrade.add_argument(
        "--dry-run", action="store_true", help="only show what would change"
    )
    p_upgrade.add_argument(
        "--yes", action="store_true", help="don't ask before changing files"
    )
    p_upgrade.set_defaults(fn=cmd_upgrade)


def _add_files(
    sub: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register what writes files from a project, or a project itself."""
    p_convert = sub.add_parser(
        "convert", help="turn a LinkML model into a folder of table files"
    )
    p_convert.add_argument("model", help="the LinkML file")
    p_convert.add_argument("--out", required=True, help="a new folder")
    p_convert.set_defaults(fn=cmd_convert, apart=True)

    p_import = sub.add_parser(
        "import", help="start a project from tables you have already"
    )
    import_sub = p_import.add_subparsers(dest="import_command", required=True)
    p_tables = import_sub.add_parser(
        "sqlalchemy",
        help="start a project from tables in SQLAlchemy",
        description=(
            "Write a table file for each table in a SQLAlchemy MetaData, "
            "once. It copies what the tables say. What they don't say, such "
            "as whether a measure can be summed, it leaves out, and `varda "
            "check` asks for it. Your own files stay as they are."
        ),
    )
    p_tables.add_argument(
        "tables",
        metavar="MODULE:NAME",
        help=(
            "where the MetaData is, such as legacy:metadata, or a declarative "
            "base, such as legacy:Base; the module is imported, so it runs"
        ),
    )
    p_tables.add_argument("--out", required=True, help="a new folder")
    p_tables.add_argument(
        "--schema",
        help='only the tables in this schema; "" is for those without one',
    )
    p_tables.set_defaults(fn=cmd_import, apart=True)

    p_duckdb = import_sub.add_parser(
        "duckdb",
        help="start a project from the tables in a DuckDB database",
        description=(
            "Write a table file for each table in a DuckDB database, once. "
            "It copies what the tables say. What they don't say, such as "
            "whether a measure can be summed, it leaves out, and `varda "
            "check` asks for it. The database is opened to read only, and "
            "stays as it is."
        ),
    )
    p_duckdb.add_argument(
        "database",
        metavar="FILE",
        help="the database, such as warehouse.duckdb",
    )
    p_duckdb.add_argument("--out", required=True, help="a new folder")
    p_duckdb.add_argument("--schema", help="only the tables in this schema")
    p_duckdb.set_defaults(fn=cmd_import, apart=True)

    p_schema = sub.add_parser(
        "schema",
        help="make an editor complete and explain a project's files",
    )
    p_schema.add_argument("project", nargs="?", help=FOLDER)
    p_schema.set_defaults(fn=cmd_schema)

    p_site = sub.add_parser("site", help="write a project's documentation site")
    p_site.add_argument("project", nargs="?", help=FOLDER)
    p_site.add_argument("--out", default="site", help="output directory")
    p_site.add_argument(
        "--editor",
        action=argparse.BooleanOptionalAction,
        help="put the editor on the website too, or not, whatever web_editor "
        "in varda.yaml says",
    )
    p_site.add_argument(
        "--pyodide",
        metavar="FOLDER",
        type=pathlib.Path,
        help="where Pyodide is for the editor, instead of downloading it",
    )
    p_site.set_defaults(fn=cmd_site)

    p_owners = sub.add_parser(
        "codeowners",
        help="have GitHub ask a table's owner to review its changes",
    )
    p_owners.add_argument("project", nargs="?", help=FOLDER)
    p_owners.add_argument(
        "--check",
        action="store_true",
        help="write nothing, and fail if CODEOWNERS is out of date",
    )
    p_owners.set_defaults(fn=cmd_codeowners)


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


def cmd_init(args: argparse.Namespace) -> int:
    """Start a project."""
    root = pathlib.Path(args.directory)
    try:
        written = making.start(
            root,
            title=args.title,
            name=args.name,
            description=args.description,
            iri=args.iri,
            repo=args.repo,
            spec=args.tool_spec,
            dialect=args.dialect,
        )
    except making.MakingError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    for path in written:
        print(f"wrote {_near(path)}")
    into = "" if root.resolve() == pathlib.Path.cwd() else f"cd {root}, then "
    print(f"\nNext: {into}varda check, and varda serve to see the website.")
    print("Then: varda edit, to write the first table in the browser.")
    if not args.dialect:
        print(
            "The SQL is for PostgreSQL. For another database, add this to "
            "varda.yaml:\n  options: {dialect: duckdb}"
        )
    print(
        "On GitHub: push the folder, and choose GitHub Actions under "
        "Settings, Pages."
    )
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    """Look at what is around the tables."""
    model = _project(args)
    if model is None or model.project is None:
        return EXIT_USAGE
    checks = list(doctor.look(model.project))
    print(doctor.render(model.project, checks))
    failed = any(c.status == doctor.FAIL for c in checks)
    return EXIT_FAIL if failed else EXIT_OK


def cmd_upgrade(args: argparse.Namespace) -> int:
    """Bring the workflows to this version, once somebody agrees."""
    model = _project(args)
    if model is None or model.project is None:
        return EXIT_USAGE
    found = making.upgrade(model.project)
    if args.add:
        found = making.adding(found)
    _tell(found)
    if not found.changes:
        print("nothing to change")
        return EXIT_OK
    if args.dry_run:
        print("nothing was changed (--dry-run)")
        return EXIT_OK
    if not args.yes and not _agreed(len(found.changes)):
        print("nothing was changed")
        return EXIT_FAIL
    return _change(model.project.root, found)


def _change(root: pathlib.Path, found: making.Upgrade) -> int:
    try:
        making.write(root, found.changes)
    except making.MakingError as exc:
        print(f"nothing was changed. {exc}", file=sys.stderr)
        return EXIT_FAIL
    print("changed; look at it with git diff, and commit it")
    return EXIT_OK


def _near(path: pathlib.Path) -> str:
    """Name a path from the working directory, where it is under it."""
    here = pathlib.Path.cwd()
    full = path.resolve()
    return str(full.relative_to(here) if full.is_relative_to(here) else path)


def _tell(found: making.Upgrade) -> None:
    """Show what an upgrade would do, and what it leaves alone."""
    for change in found.changes:
        print(f"{_near(change.path)}: {change.why}")
        for line in change.diff():
            print(f"  {line}")
    for path, lines in found.kept.items():
        print(f"{_near(path)}: you changed it, so it stays yours")
        if lines:
            print("  what differs from varda's:")
        for line in lines:
            print(f"  {line}")
    for path in found.missing:
        print(f"{_near(path)}: you don't have it; --add writes it")


def _agreed(count: int) -> bool:
    """Ask, where there is somebody to ask."""
    if not sys.stdin.isatty():
        print("run it with --yes to make these changes")
        return False
    many = f"{count} file{'s' * (count > 1)}"
    return input(f"Change {many}? [y/N] ").strip().lower() in {"y", "yes"}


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


def cmd_import(args: argparse.Namespace) -> int:
    """Write a project from tables there are, in a folder that is empty."""
    out = pathlib.Path(args.out)
    if out.exists() and any(out.iterdir()):
        print(f"{out} is not empty; nothing was written", file=sys.stderr)
        return EXIT_USAGE
    try:
        if args.import_command == "duckdb":
            found = from_duckdb.read(args.database)
        else:
            found = from_sqlalchemy.read(from_sqlalchemy.load(args.tables))
        name = making.slug(out.resolve().name)
        made = importer.project(found, name, args.schema)
    except ImportFailedError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    _write(out, made.files)
    print(f"wrote {len(made.files)} files to {out}")
    for heading, lines in (
        ("Inferred, so look at each", made.inferred),
        ("Changed", made.changed),
        ("Left behind", made.left),
    ):
        if lines:
            print(f"\n{heading}:")
            print("\n".join(f"- {line}" for line in lines))
    if made.clash:
        print(f"\nLook out: {made.clash}")
    print(
        f"\nNow run  varda check {out}  for what the tables don't say. It "
        "doesn't ask for\nhierarchies, so add those yourself."
        + (
            ""
            if "dialect" in found.options
            else " The options in varda.yaml are for PostgreSQL\nunless you "
            "add a dialect."
        )
    )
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
    project = model.project
    wanted = project is not None and project.web_editor
    editor = bool(wanted if args.editor is None else args.editor)
    files = site.build(model, editor=editor)
    out = pathlib.Path(args.out)
    if editor and project is not None:
        try:
            more = web.files(project, web.pyodide(args.pyodide))
        except web.WebError as exc:
            print(str(exc), file=sys.stderr)
            return EXIT_FAIL
        for rel, content in more.items():
            target = out / web.FOLDER / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        print(f"wrote the editor, {_size(more.values())}, in {web.FOLDER}/")
    _write(out, files)
    print(f"wrote {len(files)} files; open {out / 'index.html'}")
    moved = model.registry.output.moved.get(gen_bindings.ARTIFACT)
    if moved is not None:
        # A vocabulary reads it beside the site, wherever else it goes too.
        made = api.generate(model, only=["bindings"], force=True)
        _write(out, made.artifacts)
        print(
            f"wrote a copy of {gen_bindings.ARTIFACT} there too; output: in "
            f"varda.yaml puts it in {moved}"
        )
    return EXIT_OK


def _size(contents: Iterable[bytes]) -> str:
    return f"{sum(map(len, contents)) / 1e6:.0f} MB"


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
    return _open(args, server.serve)


def cmd_serve(args: argparse.Namespace) -> int:
    """Show the website until it is stopped."""
    return _open(args, server.preview)


def cmd_mcp(args: argparse.Namespace) -> int:
    """Answer an assistant until it is done."""
    if not reader.is_project(args.project):
        print(
            f"{args.project} is not a project: it has no {reader.PROJECT}",
            file=sys.stderr,
        )
        return EXIT_USAGE
    root = pathlib.Path(args.project)
    root = root.parent if root.name == reader.PROJECT else root
    mcp.main(root, args.extensions)
    return EXIT_OK


def _open(args: argparse.Namespace, run: Callable[..., None]) -> int:
    if _project(args) is None:
        return EXIT_USAGE
    root = pathlib.Path(args.project)
    root = root.parent if root.name == reader.PROJECT else root
    try:
        run(root, port=args.port, browser=not args.no_open)
    except OSError as exc:
        print(
            f"could not use port {args.port}: {exc}; choose another with "
            "--port",
            file=sys.stderr,
        )
        return EXIT_FAIL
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


def _loaded(done: Done) -> None:
    """Say that a code can go from a list before it goes from the data."""
    if done.gone:
        print(
            f"\nrows loaded before can still hold {', '.join(done.gone)}: the "
            "binding assertions find them"
        )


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
    if done.named:
        title = "other names than in the vocabulary, which you can keep"
        print("\n  ".join([f"\n{title}:", *done.named]))
    _loaded(done)
    if not done.texts and not done.left:
        print("nothing to write: the code lists have the vocabulary's codes")
    for rel in done.texts if args.term else ():
        if rel not in project.codes:
            name = reader.load(root).codes[rel].data["codes"]
            print(f"use it as the type of a column: `type: {name}`")
    return EXIT_OK


def bind_pull(root: pathlib.Path, args: argparse.Namespace) -> int:
    """Pin another release of a vocabulary, and say what it changes."""
    project = _readable(root)
    if args.check:
        return _newer(project, args.name)
    if args.name is None:
        print(
            "name the vocabulary to pull, or see with --check whether there "
            "is a newer one",
            file=sys.stderr,
        )
        return EXIT_USAGE
    settings = project.registry.bind
    source = args.source or pin.newest(settings, args.name)
    pulled, done = binding.pull(root, args.name, source, replace=args.replace)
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
    return _pulled(root, pulled, done)


def _pulled(root: pathlib.Path, pulled: pin.Pulled, done: binding.Done) -> int:
    """Say what a release means for these files, and what to do next."""
    now = reader.load(root)
    lines = list(binding.moved(now, pulled))
    answered = list(binding.answered(now, pulled.name))
    for title, said in (
        ("what changed for these files", lines),
        ("answers to what these files ask for", answered),
        ("code lists", done.said),
        ("left as they are", done.left),
    ):
        if said:
            print("\n  ".join([f"\n{title}:", *said]))
    _loaded(done)
    if pulled.old is not None and not (
        lines or answered or done.said or done.left
    ):
        print("\nnone of the terms these files name has changed")
        return EXIT_OK
    follow = ""
    if binding.renamed(now, pulled.new):
        follow = f"`varda bind fix {root}` to follow the renames, "
    if any(one.answer for one in suggest.plan(now.model).found):
        follow += f"`varda bind suggest {root}` to take over the terms, "
    follow += "and " if follow else ""
    print(f"\nrun {follow}`varda check {root}` to see what is left")
    return EXIT_OK


def _newer(project: Project, name: str | None) -> int:
    """Say which vocabularies have a newer release, and fail if one has."""
    vocabulary = project.settings.data.get("vocabulary") or {}
    names = [name] if name else sorted(vocabulary.get("pinned") or {})
    behind = False
    for one in names:
        found = pin.state(project.registry.config, one)
        print(found)
        if found.behind:
            behind = True
            print(f"  run varda bind pull {one}")
    if not names:
        print("this project pins no vocabulary")
    return EXIT_FAIL if behind else EXIT_OK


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
    if not done.said and not done.left:
        print(f"nothing in {root} names a retired term")
    if done.said:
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
    if found.declined:
        print("\nasked for, and the vocabulary said no:")
        for where, why in found.declined:
            print(f"  {where}: {why}")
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
