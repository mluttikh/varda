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
import json
import pathlib
import sys
from typing import TYPE_CHECKING

from . import api, bind, fix, gen_sql, pin, project, suggest
from .ext import ExtensionError, Options, RuleError
from .project import commands
from .registry import CONFIG_NAME, Config, Registry, find_config
from .vocabulary import TARGETS

#: How `varda extensions` labels a target too long for its column.
TARGET_LABELS = {"permissible_value": "enum value"}

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .ext import Issue, Report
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


def _registry(
    args: argparse.Namespace, start: pathlib.Path | None = None
) -> Registry:
    """Settle the extension set for this run.

    The one handed to :func:`main`, if any; otherwise discovered from
    ``start`` — the model's directory, for a command that reads a model.
    """
    given: Registry | None = args.registry
    if given is not None:
        return given
    if start is not None and project.is_project(start):
        # A project's `varda.yaml` says what a `varda.toml` would.
        return project.load(start).registry
    return Registry.discover(start, config=args.config)


def _load(args: argparse.Namespace) -> Model:
    """Load the model a command names, under its extension set."""
    path = pathlib.Path(args.model)
    if project.is_project(path):
        return api.load(path)
    return api.load(path, _registry(args, path.parent))


def _extensions_line(registry: Registry) -> str:
    """Name the active extensions, for the header of a run."""
    return ", ".join(f"{e.name} {e.version}" for e in registry.extensions)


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
    )
    if errors or (args.strict and warnings):
        return EXIT_FAIL
    return EXIT_OK


# ---------------------------------------------------------------------------
# generate
# ---------------------------------------------------------------------------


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


def _options(args: argparse.Namespace, configured: Options) -> Options:
    """Settle the run's options: each flag given, else ``[options]``.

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
    codes = _stale_codes(generation.report.model.registry.config)
    if codes is not None:
        print(codes)
    if drift.clean and codes is None:
        print(f"{len(generation.artifacts)} artifacts {ran} up to date")
        return EXIT_OK
    if drift.changed or drift.missing:
        n = len(drift.changed) + len(drift.missing)
        print(
            f"\n{n} of {len(generation.artifacts)} artifacts {ran} out of "
            "date; run `varda generate` with the same options to update them"
        )
    return EXIT_FAIL


def _stale_codes(config: Config) -> str | None:
    """Say whether the code lists file is behind the pinned digests.

    Checked by ``verify`` because the file is generated: a digest updated
    and committed without ``varda bind enums`` being run again is the same
    mistake as a model changed without ``varda generate``.
    """
    settings = bind.Settings.read(config)
    if settings is None or not bind.stale(settings):
        return None
    return (
        f"{settings.codes} is not what the pinned digests give; "
        "run `varda bind enums` to update it"
    )


# ---------------------------------------------------------------------------
# bind
# ---------------------------------------------------------------------------


def _project_of(args: argparse.Namespace) -> pathlib.Path | None:
    """Find the table files a ``bind`` command is about, if it is.

    ``pull`` and ``enums`` need no model: they look upward for the nearest
    ``varda.yaml`` or ``varda.toml``, whichever comes first.
    """
    if args.model:
        path = pathlib.Path(args.model)
        found = path.parent if path.name == project.reader.PROJECT else path
        return found if project.is_project(path) else None
    if args.config is not None:
        return None
    here = pathlib.Path.cwd()
    for folder in (here, *here.parents):
        if (folder / CONFIG_NAME).is_file():
            return None
        if project.is_project(folder):
            return pathlib.Path() if folder == here else folder
    return None


def cmd_bind_enums(args: argparse.Namespace) -> int:
    """Write the code lists ``[bind.enums]`` names, adding one if asked.

    Reads ``varda.toml`` from ``--config`` or upward from the working
    directory: there is no model to start from, and the file is the
    package's, not the model's.
    """
    folder = _project_of(args)
    if folder is not None:
        return commands.bind_enums(folder, args)
    config = Config.load(args.config or find_config())
    settings = bind.Settings.read(config)
    if settings is None:
        print(
            "no [bind] table in varda.toml; pin a digest first, as in\n\n"
            "    [bind]\n"
            '    ontologies = { acme = "meaning/acme-1.4.0.digest.json" }',
            file=sys.stderr,
        )
        return EXIT_USAGE
    if args.term:
        added = bind.add(
            settings, args.term, name=args.name, system=args.system
        )
        print(f"added {added.name} to [bind.enums] in {settings.path}")
        settings = dataclasses.replace(settings, enums=(*settings.enums, added))
    elif args.name or args.system:
        print("--name and --system go with a term", file=sys.stderr)
        return EXIT_USAGE
    if not settings.enums:
        print(
            "[bind.enums] names no code list; name a term, as in "
            "`varda bind enums acme:transport-mode`",
            file=sys.stderr,
        )
        return EXIT_USAGE
    resolved = bind.resolve_all(settings)
    for found in resolved:
        for line in bind.describe(found):
            print(line)
    text = bind.render(resolved)
    new = not settings.codes.exists()
    if not new and settings.codes.read_text(encoding="utf-8") == text:
        print(f"\n{settings.codes} is up to date")
        return EXIT_OK
    settings.codes.parent.mkdir(parents=True, exist_ok=True)
    settings.codes.write_text(text, encoding="utf-8")
    n = len(resolved)
    print(f"\nwrote {settings.codes} ({n} code list{'s' if n != 1 else ''})")
    if new:
        print(
            "import it from the model, as in "
            f"`imports: [{settings.codes.stem}]`, and use each list as a "
            "column's range"
        )
    return EXIT_OK


def _shown(path: pathlib.Path) -> str:
    """Name a path relative to the working directory where it is under it."""
    try:
        return path.resolve().relative_to(pathlib.Path.cwd()).as_posix()
    except ValueError:
        return str(path)


def _code_lists_before(
    settings: bind.Settings | None,
) -> tuple[bind.Resolved, ...]:
    """Resolve the code lists against the digests pinned now, if they can be."""
    if settings is None or not settings.enums:
        return ()
    try:
        return bind.resolve_all(settings)
    except bind.BindError:
        return ()


def cmd_bind_pull(args: argparse.Namespace) -> int:
    """Pin a digest, write the code lists again, and say what changed.

    The digest, ``varda.toml`` and the code lists change together, so the
    pull is one diff; the model does not change. Given ``--model``, it says
    which of that model's bindings the release touches, and the binding
    rules say what to do about them on the next ``varda check``.
    """
    folder = _project_of(args)
    if folder is not None:
        return commands.bind_pull(folder, args)
    config = Config.load(args.config or find_config())
    if config.path is None:
        print(
            "no varda.toml; make one beside the model, then pull again",
            file=sys.stderr,
        )
        return EXIT_USAGE
    before = _code_lists_before(bind.Settings.read(config))
    pulled = pin.pull(config, args.name, args.source)
    _say_pulled(pulled)
    status = _rewrite_codes(config.path, before)
    if args.model:
        _say_for_model(args, config.path, pulled)
    return status


def _say_pulled(pulled: pin.Pulled) -> None:
    """Say what was pinned, what it replaced, and how the two differ."""
    version = pulled.new.version or "unreleased"
    if pulled.unchanged:
        print(f"{pulled.name} {version} is pinned already, unchanged")
        return
    was = ""
    if pulled.old is not None:
        was = f" (was {pulled.old.version or 'unreleased'})"
    print(f"pinned {pulled.name} {version} as {_shown(pulled.path)}{was}")
    if pulled.removed is not None:
        print(f"removed {_shown(pulled.removed)}")
    if pulled.old is not None:
        print(f"  {pin.summary(pulled.old, pulled.new)}")


def _rewrite_codes(
    config: pathlib.Path, before: Sequence[bind.Resolved]
) -> int:
    """Write the code lists from the new digest, saying what moved.

    ``1`` when a list no longer resolves — its term retired, say — which
    the pull cannot fix: the digest stays pinned, and the person decides.
    """
    settings = bind.Settings.read(Config.load(config))
    if settings is None or not settings.enums:
        return EXIT_OK
    try:
        after = bind.resolve_all(settings)
    except bind.BindError as exc:
        print(
            f"\ncode lists: {exc}\n{_shown(settings.codes)} was not "
            "written; fix [bind.enums], then run `varda bind enums`",
            file=sys.stderr,
        )
        return EXIT_FAIL
    changes = list(pin.code_changes(before, after))
    if changes:
        print("\ncode lists:")
        for line in changes:
            print(f"  {line}")
    text = bind.render(after)
    if not settings.codes.exists() or (
        settings.codes.read_text(encoding="utf-8") != text
    ):
        settings.codes.write_text(text, encoding="utf-8")
        print(f"wrote {_shown(settings.codes)}")
    return EXIT_OK


def cmd_bind_fix(args: argparse.Namespace) -> int:
    """Write the IRIs that replace retired ones the model still binds.

    Renames always; a single replacement of a deprecated term with
    ``--replaced``. The model file and ``[bind.enums]`` are edited as text,
    so their comments and layout stay. ``--dry-run`` writes nothing, and
    exits ``1`` when there is something to write, for a CI step.
    """
    folder = _project_of(args)
    if folder is not None:
        return commands.bind_fix(folder, args)
    path = pathlib.Path(args.model)
    registry = _registry(args, path.parent)
    model = api.load(path, registry)
    if registry.pinned is None:
        print(
            "no ontology digest is pinned; nothing can have been renamed",
            file=sys.stderr,
        )
        return EXIT_USAGE
    source = path.read_text(encoding="utf-8")
    found = fix.plan(model, source, registry.bind, replaced=args.replaced)
    for change in (*found.model, *found.enums):
        print(f"{change.where}: {change.said} -> {change.new} ({change.how})")
    if found.left:
        print("\nleft as they are:")
        for left in found.left:
            print(f"  {left.where}: {left.said} {left.why}")
    if not found.model and not found.enums:
        print(f"nothing in {args.model} binds a retired IRI it can follow")
        return EXIT_OK
    if args.dry_run:
        return EXIT_FAIL
    status = EXIT_OK
    if found.model:
        path.write_text(fix.apply(source, found.model), encoding="utf-8")
        n = len(found.model)
        print(f"\nwrote {_shown(path)} ({n} IRI{'s' if n != 1 else ''})")
    if found.enums:
        status = _fix_enums(registry.bind, found.enums)
    print(f"\nrun `varda check {args.model}` to see what is left")
    return status


def _fix_enums(
    settings: bind.Settings | None, changed: tuple[fix.Change, ...]
) -> int:
    """Write the terms ``[bind.enums]`` names, and the code lists after them."""
    if settings is None:
        return EXIT_OK
    before = _code_lists_before(settings)
    if not fix.apply_enums(settings.path, changed):
        return EXIT_OK
    print(f"wrote {_shown(settings.path)} ([bind.enums])")
    return _rewrite_codes(settings.path, before)


#: How many of what nothing was found for ``bind suggest`` names.
SHOWN_LEFT = 8


def _say_proposals(found: suggest.Plan) -> None:
    """Print each proposal with its reason, then the code lists and the rest."""
    for proposal in found.found:
        print(f"{proposal.where}: {proposal.said}  {proposal.label}")
        print(f"    {proposal.why}")
    if found.code_lists:
        print("\ncode lists, to write from the ontology:")
        for code_list in found.code_lists:
            print(f"  {code_list.enum} ({code_list.where}): {code_list.why}")
            print(f"    {code_list.command}")
    if found.left:
        n = len(found.left)
        print(
            f"\nnothing found for {n} table{'s' if n != 1 else ''} or "
            f"column{'s' if n != 1 else ''}: "
            + ", ".join(found.left[:SHOWN_LEFT])
            + (", …" if n > SHOWN_LEFT else "")
        )


def cmd_bind_suggest(args: argparse.Namespace) -> int:
    """Propose bindings for the tables and columns the model leaves unbound.

    Each with its reason; nothing is written unless asked: ``--apply``
    writes them all, ``--accept`` the ones it names. The model file is
    edited as text, a line per binding, so its comments and layout stay.
    """
    folder = _project_of(args)
    if folder is not None:
        return commands.bind_suggest(folder, args)
    path = pathlib.Path(args.model)
    registry = _registry(args, path.parent)
    model = api.load(path, registry)
    if registry.pinned is None:
        print(
            "no ontology digest is pinned; there is nothing to propose from",
            file=sys.stderr,
        )
        return EXIT_USAGE
    found = suggest.plan(model, registry.bind)
    wanted = set(args.accept or ())
    unknown = wanted - {s.where for s in found.found}
    if unknown:
        print(
            "nothing is proposed for "
            + ", ".join(sorted(unknown))
            + "; --accept takes a table or Table.column listed above",
            file=sys.stderr,
        )
        return EXIT_USAGE
    _say_proposals(found)
    if not found.found:
        if not found.code_lists:
            print(f"nothing to propose for {args.model}")
        return EXIT_OK
    chosen = [s for s in found.found if args.apply or s.where in wanted]
    if not chosen:
        how = "write them with --apply, or the ones you choose with "
        how += "--accept TABLE[.COLUMN]"
        print(f"\n{how}")
        return EXIT_OK
    source = path.read_text(encoding="utf-8")
    text, written, left = suggest.apply(source, chosen)
    if left:
        print("\nnot written, add them by hand:")
        for proposal in left:
            print(f"  {proposal.where}: {proposal.said}")
    if written:
        path.write_text(text, encoding="utf-8")
        n = len(written)
        print(f"\nwrote {_shown(path)} ({n} binding{'s' if n != 1 else ''})")
        print(f"run `varda check {args.model}` to see what is left")
    return EXIT_OK


def _say_for_model(
    args: argparse.Namespace, config: pathlib.Path, pulled: pin.Pulled
) -> None:
    """Say which of a model's bindings the release changed."""
    path = pathlib.Path(args.model)
    registry = args.registry or Registry.discover(path.parent, config=config)
    model = api.load(path, registry)
    lines = list(pin.for_model(model, pulled))
    if lines:
        print(f"\nwhat changed for {args.model}:")
        for element, line in lines:
            print(f"  {element}: {line}")
    elif pulled.old is not None:
        print(f"\nnothing {args.model} binds changed")
    print(
        f"\nrun `varda check {args.model}` to see what the model has to change"
    )


# ---------------------------------------------------------------------------
# The rules, ext and importmap commands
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


def cmd_ext(args: argparse.Namespace) -> int:
    """Describe the active extensions."""
    registry = _registry(args)
    for active in registry.extensions:
        if args.name and active.name != args.name:
            continue
        print(f"{active.name} {active.version}  [{active.prefix}:]")
        print(f"    origin      {active.origin or 'unknown'}")
        print(f"    rule tag    {active.rule_tag}")
        n_rules = len(active.rules.rules) if active.rules else 0
        print(f"    rules       {n_rules}")
        if active.profile:
            print(f"    profile     {active.profile}")
            for target in TARGETS:
                tags = sorted(
                    t
                    for t in registry.vocabulary.declared(target)
                    if t.startswith(f"{active.prefix}:")
                )
                if tags:
                    label = TARGET_LABELS.get(target, target)
                    print(f"    {label:<11} {', '.join(tags)}")
        if active.generators:
            names = ", ".join(g.name for g in active.generators)
            print(f"    generators  {names}")
        if active.claims is not None:
            print("    claims      rendered in sql/expectations.sql")
        print()
    return EXIT_OK


def cmd_importmap(args: argparse.Namespace) -> int:
    """Print the map that resolves symbolic imports.

    ``--json`` prints it in the shape LinkML's own generators read, which is
    the whole reason a model may write `imports: - varda` and still be a
    schema other tools can build from::

        varda importmap --json > im.json
        gen-erdiagram --importmap im.json mart.yaml

    The default stays one line per prefix, for reading.
    """
    found = _registry(args).importmap
    if args.json:
        print(json.dumps(found, indent=2, sort_keys=True))
        return EXIT_OK
    for prefix, path in sorted(found.items()):
        print(f"{prefix}={path}")
    return EXIT_OK


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------


def _generation_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the flags ``generate`` and ``verify`` share.

    One definition, so a run ``verify`` compares is the run ``generate``
    with the same flags would write.
    """
    parser.add_argument("model")
    parser.add_argument("--out", default="out", help="output directory")
    # Each defaults to None, meaning not given: then `[options]` in
    # varda.toml answers, and the default after that. See `_options`.
    run = parser.add_argument_group(
        "run options",
        "each may be set in [options] in varda.toml instead, keyed as "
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
    run.add_argument(
        "--imported-in",
        metavar="WHERE",
        help=(
            "where the tables the model imports already are, a schema or "
            "database.schema; they are then referred to there, not created"
        ),
    )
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
    # whether a model is fit to generate from. It stops another schema's
    # findings from blocking this run; it does not stop the imported tables
    # being emitted, which they must be — a fact referencing a dimension the
    # file never creates is DDL that does not run.
    parser.add_argument(
        "--skip-imported",
        action="store_true",
        help=(
            "do not let findings against another schema's classes stop the "
            "run; their tables are still emitted"
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="varda",
        description="Dimensional modeling for LinkML.",
    )
    parser.add_argument(
        "--config",
        type=pathlib.Path,
        metavar="PATH",
        help=(
            "read this varda.toml instead of searching upward from the "
            "model's directory"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="validate a model")
    p_check.add_argument("model")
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
            "do not report findings against classes another schema declares; "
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

    p_bind = sub.add_parser(
        "bind", help="bind the model to an ontology's pinned digest"
    )
    bind_sub = p_bind.add_subparsers(dest="action", required=True)
    p_enums = bind_sub.add_parser(
        "enums",
        help="write the code lists [bind.enums] names, from the digest",
        description=(
            "Write each code list [bind.enums] in varda.toml names as a "
            "LinkML enum: one value per code of the terms below its term, "
            "its meaning the term, retired terms left out. Given a term, "
            "add it to [bind.enums] first."
        ),
    )
    p_enums.add_argument(
        "term",
        nargs="?",
        help="add the codes of the terms below this term (acme:transport-mode)",
    )
    p_enums.add_argument(
        "--name",
        help="the enum's name; by default the term's name and Code",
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
    p_enums.set_defaults(fn=cmd_bind_enums)
    p_pull = bind_sub.add_parser(
        "pull",
        help="pin a release of an ontology's digest, and say what changed",
        description=(
            "Fetch an ontology's digest from a file, a URL, or by version "
            "through [bind] releases; write it beside the one it replaces "
            "and pin it in varda.toml; write the code lists again; and say "
            "what the release changes. The model is not changed."
        ),
    )
    p_pull.add_argument(
        "name", help="the name [bind] ontologies gives it (acme)"
    )
    p_pull.add_argument(
        "source", help="a version (1.5.0), a digest file, or a URL"
    )
    p_pull.add_argument(
        "--model",
        metavar="PATH",
        help="say which of this model's bindings the release changes",
    )
    p_pull.set_defaults(fn=cmd_bind_pull)
    p_fix = bind_sub.add_parser(
        "fix",
        help="write the IRIs that replace retired ones the model binds",
        description=(
            "Write, in the model file and in [bind.enums], the IRI the "
            "pinned digest gives for each renamed one the model still "
            "binds. A deprecated term with one replacement is followed "
            "with --replaced; one with several, or none, is listed. "
            "Comments and layout stay as they are."
        ),
    )
    p_fix.add_argument("model", help="the model file to change")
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
    p_fix.set_defaults(fn=cmd_bind_fix)
    p_suggest = bind_sub.add_parser(
        "suggest",
        help="propose bindings for what the model leaves unbound",
        description=(
            "Propose, for each table and column that binds nothing and "
            "gives no reason (varda:unbound), what it means in the pinned "
            "digests: by the relationship a foreign key's join follows, by "
            "name and synonym, and the identifier, label and description "
            "every table has; and which enums are a term's code list. Each "
            "with its reason. Nothing is written without --apply or "
            "--accept; comments and layout stay as they are."
        ),
    )
    p_suggest.add_argument("model", help="the model file")
    p_suggest.add_argument(
        "--apply",
        action="store_true",
        help="write every proposal into the model file",
    )
    p_suggest.add_argument(
        "--accept",
        action="append",
        metavar="TABLE[.COLUMN]",
        help="write this proposal; give it once for each",
    )
    p_suggest.set_defaults(fn=cmd_bind_suggest)

    p_rules = sub.add_parser("rules", help="list conformance rules")
    p_rules.add_argument("-v", "--verbose", action="store_true")
    p_rules.set_defaults(fn=cmd_rules)

    p_ext = sub.add_parser("ext", help="describe active extensions")
    p_ext.add_argument("name", nargs="?")
    p_ext.set_defaults(fn=cmd_ext)

    p_map = sub.add_parser("importmap", help="print the LinkML import map")
    p_map.add_argument(
        "--json",
        action="store_true",
        help="print it as JSON, for a generator's --importmap",
    )
    p_map.set_defaults(fn=cmd_importmap)

    commands.add(sub)
    return parser


def main(
    argv: Sequence[str] | None = None, *, registry: Registry | None = None
) -> int:
    """Entry point.

    ``registry`` replaces discovery outright, for a caller that has already
    decided what is active — a test, or a tool embedding this one.
    """
    args = build_parser().parse_args(argv)
    args.registry = registry
    if args.config is not None and not args.config.is_file():
        print(f"no such file: {args.config}", file=sys.stderr)
        return EXIT_USAGE
    try:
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
    except FileNotFoundError as exc:
        print(f"no such file: {exc.filename}", file=sys.stderr)
        return EXIT_USAGE
    return result


if __name__ == "__main__":
    raise SystemExit(main())
