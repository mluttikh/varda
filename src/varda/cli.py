"""The command line.

One command for each thing to do, those for table files in
:mod:`varda.project.commands`, each a call into :mod:`varda.api` (or,
for ``bind``, :mod:`varda.bind`) and the printing around it. Exit codes are
part of the contract because these run in CI: ``0`` success, ``1`` the
model or the run failed, ``2`` the invocation was wrong. A tool that returns
``0`` for "I could not tell" is one that turns a red build green.
"""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import pathlib
import sys
import textwrap
from typing import TYPE_CHECKING, Any

from . import __version__, api, bind, gen_comments, gen_sql, linkml, project
from .ext import ExtensionError, Options, RuleError
from .project import commands, compared, explain
from .project.found import ImportFailedError
from .registry import Config, Registry, installed
from .vocabulary import TARGETS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from typing import TextIO

    from .ext import Extension, Issue, Report
    from .snapshot import Model

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


def _dialects() -> str:
    """Name the dialects the core ships, for the flag's help text."""
    return ", ".join(sorted(gen_sql.DIALECTS))


def _levels() -> str:
    """Name the constraint levels, for the flag's help text."""
    return ", ".join(gen_sql.LEVELS)


def _check_levels() -> str:
    """Name the check levels, for the flag's help text."""
    return ", ".join(gen_sql.CHECK_LEVELS)


def _key_modes() -> str:
    """Name the surrogate key modes, for the flag's help text."""
    return ", ".join(gen_sql.KEY_MODES)


def _enum_modes() -> str:
    """Name the enum storage modes, for the flag's help text."""
    return ", ".join(gen_sql.ENUM_MODES)


def _comment_modes() -> str:
    """Name what a comment can say, for the flag's help text."""
    return ", ".join(gen_comments.COMMENT_MODES)


def _above(start: pathlib.Path) -> pathlib.Path | None:
    """Find the nearest project at or above a folder."""
    for folder in (start, *start.parents):
        if project.is_project(folder):
            return folder
    return None


def _settle(args: argparse.Namespace) -> None:
    """Fill in the project a command is about.

    The one it names, or the one after ``-C``, or the nearest at or above
    the working directory.
    """
    if getattr(args, "apart", False):
        if args.inside:
            msg = f"-C is not for {args.command}"
            raise api.NotAProjectError(msg)
        return
    name = next((n for n in ("model", "project") if hasattr(args, n)), None)
    if name is None:
        return
    if getattr(args, name) is not None:
        if args.inside:
            msg = "name the project once, not also with -C"
            raise api.NotAProjectError(msg)
        return
    if args.inside:
        setattr(args, name, args.inside)
        return
    here = pathlib.Path.cwd()
    folder = _above(here)
    if folder is None:
        msg = (
            f"there is no {project.reader.PROJECT} here, nor in a folder "
            "above; name the project's folder, or start one with varda init"
        )
        raise api.NotAProjectError(msg)
    setattr(args, name, str(pathlib.Path() if folder == here else folder))


def _registry(args: argparse.Namespace) -> Registry:
    """Settle the extension set for a command that reads no model.

    That of the project the working directory is in, or else varda and
    whatever is installed.
    """
    if args.inside:
        return api.load(args.inside, args.extensions).registry
    folder = _above(pathlib.Path.cwd())
    if folder is not None:
        return project.load(folder, extensions=args.extensions).registry
    checks = project.checks.EXTENSION
    return Registry.of(checks, *installed(Config()), *args.extensions)


def _load(args: argparse.Namespace) -> Model:
    """Load the project a command names, under its extension set."""
    return api.load(args.model, args.extensions)


def _extensions_line(registry: Registry) -> str:
    """Name varda and the active extensions, for the header of a run."""
    return ", ".join(f"{e.name} {e.version}" for e in _shown_of(registry))


def _shown_of(registry: Registry) -> list[Extension]:
    """List the extensions somebody chose, and varda itself.

    Not varda's checks of the files, which are an extension only inside.
    """
    checks = project.checks.EXTENSION
    return [e for e in registry.extensions if e is not checks]


def _stale(report: Report) -> bool:
    """Warn about every configured code no active extension registers.

    Exemptions and severity overrides together, because both name a rule
    and both go on meaning nothing the moment that rule is retired. Returns
    whether anything was reported; whether that stops the run is the
    caller's question, and the answer is yes under ``--strict`` only.
    """
    found = (
        ("exemption", report.stale_exemptions),
        ("severity override", report.stale_overrides),
    )
    for what, codes in found:
        if codes:
            print(
                f"warning: {what} names no registered rule: {'; '.join(codes)}",
                file=sys.stderr,
            )
    return report.stale


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


def _scope(model: Model, *, skipped: bool) -> str:
    """Say how many of the checked tables came from another file.

    Silent for a model in one file, which is most of them.
    """
    if model.project is not None and model.project.drafts:
        drafts = len(model.project.drafts)
        return f" ({drafts} draft{'s' * (drafts > 1)} left out)"
    imported = sum(1 for t in model.tables if t.is_imported)
    if not imported:
        return ""
    return f" ({imported} imported, not reported)" if skipped else ""


def cmd_check(args: argparse.Namespace) -> int:
    """Validate a model against every active extension's rules."""
    model = _load(args)
    report = api.check(
        model, exempt=args.exempt or (), skip_imported=args.skip_imported
    )
    if _stale(report) and args.strict:
        return EXIT_FAIL

    for issue in report.issues:
        print(issue)

    errors, warnings = len(report.errors), len(report.warnings)
    print(
        f"\n{len(model.tables)} tables checked"
        f"{_scope(model, skipped=args.skip_imported)}"
        f" against {len(model.registry.rules)} rules "
        f"({_extensions_line(model.registry)}): "
        f"{errors} errors, {warnings} warnings"
        + (f", {len(report.exempted)} exempted" if report.exempted else "")
    )
    _explain((*report.errors, *report.warnings))
    if errors or (args.strict and warnings):
        return EXIT_FAIL
    return EXIT_OK


# ---------------------------------------------------------------------------
# generate
# ---------------------------------------------------------------------------


def _explain(issues: Iterable[Issue], file: TextIO | None = None) -> None:
    """Say where each rule that found something is explained, once.

    Not those about the files as such (``P0``), whose message says it all.
    """
    found = {
        i.code: i.rule.page
        for i in issues
        if i.rule.page and not i.code.startswith("P0")
    }
    if found:
        print("\nWhat each rule means, and why:", file=file)
    for code in sorted(found):
        print(f"  {code}  {found[code]}", file=file)


def _report(issues: Sequence[Issue], *, forced: bool) -> None:
    """Print what is wrong, and what it means for this run."""
    for issue in issues:
        print(issue, file=sys.stderr)
    counts = {
        severity: sum(1 for i in issues if i.severity == severity)
        for severity in ("error", "warning")
    }
    found = ", ".join(
        f"{n} {s}" if n == 1 else f"{n} {s}s" for s, n in counts.items() if n
    )
    tail = (
        "generating anyway because --force was given"
        if forced
        else "nothing was written. Pass --force to generate anyway"
    )
    print(f"\n{found}; {tail}", file=sys.stderr)
    _explain(issues, sys.stderr)


def _options(args: argparse.Namespace, configured: Options) -> Options:
    """Settle the run's options: each flag given, else ``options:``.

    And Varda's default after both, which ``configured`` already holds for
    anything the file does not set. A flag overrides the file, so a one-off
    run needs no edit to it; ``verify`` reads the same file as ``generate``,
    so the run it compares is the one ``generate`` wrote.
    """
    given = {
        "schema": args.schema,
        "dialect": args.dialect,
        "constraints": args.constraints,
        "checks": args.checks,
        "surrogate_keys": args.surrogate_keys,
        "enums": args.enums,
        "imported": args.imported_in,
        "comments": args.comments,
    }
    return dataclasses.replace(
        configured, **{k: v for k, v in given.items() if v is not None}
    )


def _generation(args: argparse.Namespace) -> api.Generation | int:
    """Check and generate as ``generate`` and ``verify`` both do.

    Returns the run, or the exit code that ends it — having printed why.
    Shared, so the two commands cannot disagree about whether a model is fit
    to generate from or what it generates.
    """
    model = _load(args)
    if not model.registry.generators:
        print("no generators registered", file=sys.stderr)
        return EXIT_USAGE
    options = _options(args, model.registry.options)
    try:
        generation = api.generate(
            model,
            options,
            only=args.only,
            exempt=args.exempt or (),
            skip_imported=args.skip_imported,
            strict=args.strict,
            force=args.force,
        )
    except api.UnknownGeneratorError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    except api.NonconformingError as exc:
        _stale(exc.report)
        if exc.blocking:
            _report(exc.blocking, forced=False)
        return EXIT_FAIL
    except api.GeneratorFailedError as exc:
        print(f"{exc}\nnothing was written", file=sys.stderr)
        return EXIT_FAIL

    _stale(generation.report)
    if generation.forced_past:
        _report(generation.forced_past, forced=True)
    return generation


def cmd_generate(args: argparse.Namespace) -> int:
    """Run generators and write their output.

    :func:`varda.api.generate` checks the model and refuses one that does
    not conform, then runs every generator and collects every result before
    anything is written. This prints what it said, and writes.
    """
    generation = _generation(args)
    if isinstance(generation, int):
        return generation
    try:
        written = api.write(generation, args.out)
    except api.PlacementError as exc:
        print(f"{exc}\nnothing was written", file=sys.stderr)
        return EXIT_USAGE
    for target in written:
        print(f"wrote {_shown(target)}")
    if not written:
        # Asked for by name: in a full run there is always the DDL.
        print(
            "nothing to write; a generator may need a setting first, as "
            "r2rml needs generators: r2rml: rows: in varda.yaml"
        )
    print(
        f"\n{len(written)} artifacts from "
        f"{len(generation.generators)} generators"
        f"{_scope(generation.report.model, skipped=False)}"
    )
    return EXIT_OK


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------


def _diff(generation: api.Generation, out: pathlib.Path, rel: str) -> str:
    """Show how a file on disk differs from what the model produces."""
    on_disk = api.read_committed(generation.where(rel, out)) or ""
    return "".join(
        difflib.unified_diff(
            on_disk.splitlines(keepends=True),
            generation.artifacts[rel].splitlines(keepends=True),
            fromfile=f"{rel} (on disk)",
            tofile=f"{rel} (from the model)",
        )
    )


def cmd_verify(args: argparse.Namespace) -> int:
    """Say whether the files under ``--out`` are what the model produces.

    Generates exactly as ``generate`` would, writes nothing, and compares.
    Exits ``1`` on any difference, so CI fails on output somebody forgot to
    regenerate rather than deploying it.
    """
    generation = _generation(args)
    if isinstance(generation, int):
        return generation
    out = pathlib.Path(args.out)
    try:
        drift = api.compare(generation, out)
    except api.PlacementError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    for rel in drift.changed:
        print(f"{_shown(generation.where(rel, out))} differs")
        if args.diff:
            print(_diff(generation, out, rel), end="")
    for rel in drift.missing:
        print(f"{_shown(generation.where(rel, out))} is missing")
    for rel in drift.extra:
        # `generate` writes and never deletes, so it cannot fix this one.
        where = _shown(generation.where(rel, out))
        print(f"{where} is no longer generated; delete it")
    ran = f"from {len(generation.generators)} generators"
    if drift.clean:
        print(f"{len(generation.artifacts)} artifacts {ran} up to date")
        return EXIT_OK
    if drift.changed or drift.missing:
        n = len(drift.changed) + len(drift.missing)
        print(
            f"\n{n} of {len(generation.artifacts)} artifacts {ran} out of "
            "date; run `varda generate` with the same options to update them"
        )
    return EXIT_FAIL


# ---------------------------------------------------------------------------
# compare
# ---------------------------------------------------------------------------


def cmd_compare(args: argparse.Namespace) -> int:
    """Say where a DuckDB database differs from the tables of the model.

    Exits ``1`` on a difference, as ``verify`` does. A table that only the
    database has is named and is none: a schema may hold more than the mart.
    """
    model = _load(args)
    options = _options(args, model.registry.options)
    try:
        found = compared.compare(model, options, args.database)
    except (ImportFailedError, gen_sql.GenerationError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    broken = len(api.check(model).errors)
    if broken:
        print(
            f"Errors in the table files: {broken}, so this may not be what "
            "you mean. See varda check.\n"
        )
    for table, lines in found.differs.items():
        print(table)
        print("\n".join(f"- {line}" for line in lines))
        print()
    for heading, lines in (
        ("No difference, but good to know", found.remarks),
        ("Only in the database", found.apart),
    ):
        if lines:
            print(f"{heading}:")
            print("\n".join(f"- {line}" for line in lines))
            print()
    several = len(found.differs)
    if several:
        print(f"tables that differ from the model: {several}")
        return EXIT_FAIL
    print(f"no differences, in tables compared: {found.both}")
    return EXIT_OK


# ---------------------------------------------------------------------------
# bind
# ---------------------------------------------------------------------------


def _bound(
    run: Callable[[pathlib.Path, argparse.Namespace], int],
) -> Callable[[argparse.Namespace], int]:
    """Run a ``bind`` command on the folder of the project it is about."""

    def command(args: argparse.Namespace) -> int:
        path = pathlib.Path(args.model)
        if not project.is_project(path):
            api.load(path)  # says what is wrong with it
        is_file = path.name == project.reader.PROJECT
        return run(path.parent if is_file else path, args)

    return command


def _shown(path: pathlib.Path) -> str:
    """Name a path relative to the working directory where it is under it."""
    try:
        return path.resolve().relative_to(pathlib.Path.cwd()).as_posix()
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------
# The rules and ext commands
# ---------------------------------------------------------------------------


def cmd_rules(args: argparse.Namespace) -> int:
    """List every registered rule."""
    registry = _registry(args)
    overrides = registry.severities
    for rule in registry.rules:
        effective = overrides.get(rule.code, rule.severity)
        mark = "*" if effective != rule.severity else " "
        print(f"{rule.code}  {effective:<7}{mark} {rule.title}")
        if args.verbose and rule.doc:
            for line in rule.doc.strip().splitlines():
                print(f"          {line.strip()}")
            print()
    print(f"\n{len(registry.rules)} rules ({_extensions_line(registry)})")
    return EXIT_OK


def cmd_explain(args: argparse.Namespace) -> int:
    """Say what a word or a rule means, and where it is explained."""
    asked = " ".join(args.word)
    known = explain.words()
    rules = _registry(args).rules
    if not asked:
        print("The words of the form:\n")
        for word in known.values():
            print(f"  {word.name:<22} {word.formal}")
        print(
            "\n`varda explain grain` says what one means, and "
            "`varda explain V204` a rule. `varda rules` lists the rules."
        )
        return EXIT_OK
    found, near = explain.find(asked, rules)
    if not found:
        guess = f" Did you mean: {', '.join(near)}?" if near else ""
        print(
            f"there is no word or rule {asked!r}.{guess} "
            "`varda explain` lists the words",
            file=sys.stderr,
        )
        return EXIT_FAIL
    print("\n\n".join(_explained(one) for one in found))
    return EXIT_OK


def _explained(one: explain.Explanation) -> str:
    """Write one explanation out, as wide as a terminal is."""
    parts = [f"{one.name} ({one.formal or one.severity})"]
    # A rule says why in lines of its own, and a word in one long one.
    parts.append(one.text if one.severity else textwrap.fill(one.text, 79))
    if one.choices:
        lines = (
            textwrap.fill(
                f"{name}: {text}",
                79,
                initial_indent="  ",
                subsequent_indent="    ",
            )
            for name, text in one.choices.items()
        )
        parts.append("\n".join(lines))
    if one.page:
        parts.append(f"Read more: {one.page}")
    return "\n\n".join(parts)


def cmd_ext(args: argparse.Namespace) -> int:
    """Describe the active extensions."""
    registry = _registry(args)
    for active in _shown_of(registry):
        if args.name and active.name != args.name:
            continue
        print(f"{active.name} {active.version}  [{active.prefix}:]")
        print(f"    origin      {active.origin or 'unknown'}")
        print(f"    rule tag    {active.rule_tag}")
        n_rules = len(active.rules.rules) if active.rules else 0
        print(f"    rules       {n_rules}")
        if active.fields:
            print(f"    fields      {active.fields}")
            group = registry.vocabulary.groups[active.prefix]
            for target in TARGETS:
                names = ", ".join(sorted(getattr(group, target)))
                if names:
                    print(f"    {target:<11} {names}")
        if active.generators:
            names = ", ".join(g.name for g in active.generators)
            print(f"    generators  {names}")
        if active.claims is not None:
            print("    claims      rendered in sql/expectations.sql")
        print()
    return EXIT_OK


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------


def _run_options(
    parser: argparse.ArgumentParser, *, dialect: bool = True
) -> None:
    """Add a flag for each of ``options:`` in ``varda.yaml``."""
    # Each defaults to None, meaning not given: then `options:` in
    # varda.yaml answers, and the default after that. See `_options`.
    run = parser.add_argument_group(
        "run options",
        "each may be set under options: in varda.yaml instead, keyed as "
        "the flag is spelled, such as surrogate-keys; a flag given here "
        "overrides it",
    )
    run.add_argument(
        "--schema",
        help=(
            'SQL schema name, mart by default; "" names none, so every name '
            "is bare and lands in the connection's default schema"
        ),
    )
    # Not `choices`. The dialect reaches a generator as a plain string, and
    # an extension shipping its own SQL generator may know names the core
    # does not — argparse refusing them here would make the core's table the
    # limit of everyone's. `gen_sql.dialect` raises, naming what it knows.
    if dialect:
        run.add_argument(
            "--dialect",
            metavar="NAME",
            help=f"which database the DDL is for ({_dialects()})",
        )
    # Not `choices`, for the reason above: the levels are Varda's vocabulary
    # but the string reaches a generator, and an extension's SQL generator
    # may resolve it against engines the core does not name.
    run.add_argument(
        "--constraints",
        metavar="LEVEL",
        help=(
            f"how much the database is asked to police ({_levels()}); "
            f"weaker levels move the claims into sql/assertions.sql"
        ),
    )
    # Not `choices`, for the same reason.
    run.add_argument(
        "--checks",
        metavar="LEVEL",
        help=(
            f"whether bounds and code lists are a CHECK ({_check_levels()}), "
            "apart from --constraints; by default only under enforced"
        ),
    )
    # Not `choices`, for the same reason.
    run.add_argument(
        "--surrogate-keys",
        metavar="MODE",
        help=(
            f"who assigns a surrogate key's value ({_key_modes()}); "
            f"sequence gives each one a database sequence as its default"
        ),
    )
    # Not `choices`, for the same reason.
    run.add_argument(
        "--enums",
        metavar="MODE",
        help=(
            f"how an enum column's code list is stored ({_enum_modes()}); "
            f"native makes each one a type where the engine has one"
        ),
    )
    # Not `choices`, for the same reason.
    run.add_argument(
        "--comments",
        metavar="MODE",
        help=(
            f"what a comment in the database says ({_comment_modes()}); "
            f"description is only that text, as it is written"
        ),
    )
    run.add_argument(
        "--imported-in",
        metavar="WHERE",
        help=(
            "where the tables of other projects already are, a schema or "
            "database.schema; they are then referred to there, not created"
        ),
    )


def _generation_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the flags ``generate`` and ``verify`` share.

    One definition, so a run ``verify`` compares is the run ``generate``
    with the same flags would write.
    """
    parser.add_argument("model", nargs="?", help=commands.FOLDER)
    parser.add_argument("--out", default="out", help="output directory")
    _run_options(parser)
    parser.add_argument(
        "--only",
        action="append",
        metavar="NAME",
        help="run only this generator; repeatable",
    )
    parser.add_argument(
        "--exempt",
        action="append",
        metavar="CODE",
        help="skip a rule; repeatable",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="stop on warnings as well as errors",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="generate even though the model does not conform",
    )
    # Here as well as on `check`, so the two commands cannot disagree about
    # whether a model is fit to generate from. It stops another project's
    # findings from blocking this run; it does not stop the shared tables
    # being emitted, which they must be — a fact referencing a dimension the
    # file never creates is DDL that does not run.
    parser.add_argument(
        "--skip-imported",
        action="store_true",
        help=(
            "do not let findings against another project's tables stop the "
            "run; their tables are still emitted"
        ),
    )


def _explain_options(sub: argparse._SubParsersAction[Any]) -> None:
    """Describe ``varda rules`` and ``varda explain``."""
    p_rules = sub.add_parser("rules", help="list conformance rules")
    p_rules.add_argument("-v", "--verbose", action="store_true")
    p_rules.set_defaults(fn=cmd_rules)

    p_explain = sub.add_parser(
        "explain",
        help="say what a word (grain, semi-additive) or a rule (V204) means",
    )
    p_explain.add_argument(
        "word", nargs="*", help="the word or the rule; all words without it"
    )
    p_explain.set_defaults(fn=cmd_explain)


def _compare_options(sub: argparse._SubParsersAction[Any]) -> None:
    """Describe ``varda compare``."""
    p_compare = sub.add_parser(
        "compare",
        help="say where a DuckDB database differs from the model",
        description=(
            "Compare the tables in a DuckDB database with those that `varda "
            "generate` would make: columns, types, nulls, and the keys and "
            "checks that --constraints asks the database to hold. The "
            "database is opened to read only, and no row of it is read."
        ),
    )
    p_compare.add_argument(
        "database",
        metavar="FILE",
        help="the database, such as warehouse.duckdb",
    )
    p_compare.add_argument("model", nargs="?", help=commands.FOLDER)
    _run_options(p_compare, dialect=False)
    p_compare.set_defaults(fn=cmd_compare, dialect=None)


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="varda",
        description="Dimensional models, one short file per table.",
    )
    parser.add_argument(
        "--version", action="version", version=f"varda {__version__}"
    )
    parser.add_argument(
        "-C",
        "--project",
        dest="inside",
        metavar="PROJECT",
        help=commands.FOLDER,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="validate a model")
    p_check.add_argument("model", nargs="?", help=commands.FOLDER)
    p_check.add_argument(
        "--exempt",
        action="append",
        metavar="CODE",
        help="skip a rule; repeatable",
    )
    p_check.add_argument(
        "--strict",
        action="store_true",
        help="fail on warnings and on exemptions that name no rule",
    )
    p_check.add_argument(
        "--skip-imported",
        action="store_true",
        help=(
            "do not report findings against tables another project shares; "
            "every rule still sees them"
        ),
    )
    p_check.set_defaults(fn=cmd_check)

    p_gen = sub.add_parser("generate", help="write artifacts from a model")
    _generation_arguments(p_gen)
    p_gen.set_defaults(fn=cmd_generate)

    p_verify = sub.add_parser(
        "verify",
        help="check the files under --out are what the model produces",
    )
    _generation_arguments(p_verify)
    p_verify.add_argument(
        "--diff",
        action="store_true",
        help="show how each file that differs would change",
    )
    p_verify.set_defaults(fn=cmd_verify)

    _compare_options(sub)

    p_bind = sub.add_parser(
        "bind", help="say what the model means, in a pinned vocabulary"
    )
    bind_sub = p_bind.add_subparsers(dest="action", required=True)
    p_enums = bind_sub.add_parser(
        "enums",
        help="bring the code lists up to date, or make one from a term",
        description=(
            "Bring every code list that means a term up to date with the "
            "pinned vocabulary: a code for each term below it, or in it "
            "when it is a group. Given a term, write its code list."
        ),
    )
    p_enums.add_argument(
        "term",
        nargs="?",
        help="add the codes of the terms below this term (acme:transport-mode)",
    )
    p_enums.add_argument(
        "--name",
        help="the code list's name; by default the term's name and Code",
    )
    p_enums.add_argument(
        "--system",
        help="take codes from this code system, when there is more than one",
    )
    p_enums.add_argument(
        "--model",
        metavar="PROJECT",
        help="the folder of the table files, when it isn't this one",
    )
    p_enums.set_defaults(fn=_bound(commands.bind_enums))
    p_pull = bind_sub.add_parser(
        "pull",
        help="pin a release of a vocabulary, and say what changed",
        description=(
            "Fetch a vocabulary's digest from a file, a URL, or by version "
            "through vocabulary: releases:; write it beside the one it "
            "replaces and pin it in varda.yaml; bring the code lists up to "
            "date; and say what the release changes for these files."
        ),
    )
    p_pull.add_argument(
        "name", nargs="?", help="the name it is pinned under (acme)"
    )
    p_pull.add_argument(
        "source",
        nargs="?",
        help=(
            "a version (1.5.0), a digest file, or a URL (default: the newest "
            "release on GitHub)"
        ),
    )
    p_pull.add_argument(
        "--check",
        action="store_true",
        help="only say whether there is a newer release; exit 1 if there is",
    )
    p_pull.add_argument(
        "--model",
        metavar="PATH",
        help="the project's folder, when it isn't this one",
    )
    p_pull.add_argument(
        "--replace",
        action="store_true",
        help="take a digest with other content for the version pinned now",
    )
    p_pull.set_defaults(fn=_bound(commands.bind_pull))
    p_fix = bind_sub.add_parser(
        "fix",
        help="write the terms that replace retired ones",
        description=(
            "Write the term the pinned vocabulary gives for each renamed "
            "one the files still name. A deprecated term with one "
            "replacement is followed "
            "with --replaced; one with several, or none, is listed. "
            "Comments and layout stay as they are."
        ),
    )
    p_fix.add_argument("model", nargs="?", help=commands.FOLDER)
    p_fix.add_argument(
        "--replaced",
        action="store_true",
        help="also follow a deprecated term to the one term replacing it",
    )
    p_fix.add_argument(
        "--dry-run",
        action="store_true",
        help="write nothing; exit 1 when there is something to write",
    )
    p_fix.set_defaults(fn=_bound(commands.bind_fix))
    p_suggest = bind_sub.add_parser(
        "suggest",
        help="propose bindings for what the model leaves unbound",
        description=(
            "Propose, for each table and column that binds nothing and "
            "gives no reason not to, what it means in the pinned "
            "digests: by the relationship a foreign key's join follows, by "
            "name and synonym, and the identifier, label and description "
            "every table has; and which enums are a term's code list. Each "
            "with its reason. Nothing is written without --apply or "
            "--accept; comments and layout stay as they are."
        ),
    )
    p_suggest.add_argument("model", nargs="?", help=commands.FOLDER)
    p_suggest.add_argument(
        "--apply",
        action="store_true",
        help="write every proposal into the files",
    )
    p_suggest.add_argument(
        "--accept",
        action="append",
        metavar="TABLE[.COLUMN]",
        help="write this proposal; give it once for each",
    )
    p_suggest.set_defaults(fn=_bound(commands.bind_suggest))

    _explain_options(sub)

    p_ext = sub.add_parser("ext", help="describe active extensions")
    p_ext.add_argument("name", nargs="?")
    p_ext.set_defaults(fn=cmd_ext)

    commands.add(sub)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    extensions: Sequence[Extension] = (),
) -> int:
    """Entry point.

    ``extensions`` are active besides those a project names, for a test or
    a tool embedding this one.
    """
    args = build_parser().parse_args(argv)
    args.extensions = tuple(extensions)
    try:
        _settle(args)
        result: int = args.fn(args)
    except ExtensionError as exc:
        print(f"extension error: {exc}", file=sys.stderr)
        return EXIT_FAIL
    except RuleError as exc:
        # Caught here rather than in `cmd_check`, so that `generate` gets it
        # too: it validates before it writes, so a rule that raises stops it
        # at the same point an error in the model would, with nothing
        # written.
        print(f"rule error: {exc}\nnothing was checked", file=sys.stderr)
        return EXIT_FAIL
    except bind.BindError as exc:
        print(f"bind: {exc}", file=sys.stderr)
        return EXIT_FAIL
    except (api.NotAProjectError, linkml.LinkmlMissingError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    except FileNotFoundError as exc:
        print(f"no such file: {exc.filename}", file=sys.stderr)
        return EXIT_USAGE
    return result


if __name__ == "__main__":
    raise SystemExit(main())
