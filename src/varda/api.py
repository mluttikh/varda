"""Varda as a library: load, check, generate, write, compare.

The command line is a thin layer over this module, so a pre-commit hook, a
dbt integration or a notebook gets the same behaviour it does — the same
rules, the same exemptions, the same refusal to generate from a model that
does not conform — without importing anything private.

Nothing here prints and nothing here exits. A run that should stop raises a
typed error carrying what the caller needs to explain why.
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from . import project
from .ext import (
    Context,
    Issue,
    Options,
    Report,
    RuleError,
    Severity,
)
from .registry import Output, path_fault
from .snapshot import origin_of

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from .ext import Extension, Finding, Generator, Rule
    from .registry import Registry
    from .snapshot import Model

__all__ = [
    "Drift",
    "Generation",
    "GeneratorFailedError",
    "NonconformingError",
    "NotAProjectError",
    "UnknownGeneratorError",
    "check",
    "compare",
    "generate",
    "load",
    "write",
]


class NotAProjectError(Exception):
    """What was named is not a folder of table files."""


def load(
    path: str | pathlib.Path, extensions: Iterable[Extension] = ()
) -> Model:
    """Read a project: its folder, or the ``varda.yaml`` in it.

    Under the extensions its ``varda.yaml`` names and those installed, and
    ``extensions`` besides. The drafts are left out.
    """
    source = pathlib.Path(path)
    if project.is_project(source):
        return project.load(source, extensions=tuple(extensions)).final
    if source.is_file() and source.suffix in {".yaml", ".yml"}:
        msg = (
            f"{source} is not a project; if it is a LinkML model, `varda "
            f"convert {source} --out FOLDER` turns it into one"
        )
    else:
        msg = f"{source} is not a project: it has no {project.reader.PROJECT}"
    raise NotAProjectError(msg)


# ---------------------------------------------------------------------------
# Checking
# ---------------------------------------------------------------------------


def check(
    model: Model,
    *,
    exempt: Iterable[str] = (),
    skip_imported: bool = False,
) -> Report:
    """Run every rule of the model's extension set and report the findings.

    ``exempt`` names rules to skip, in addition to the ones ``varda.yaml``
    exempts. Severity overrides come from the registry, which has already
    refused any two extensions disagree about.

    ``skip_imported`` drops the findings whose subject was declared in
    another file — not the tables, the findings. Every rule still sees every
    table, which is the point: a physical name that collides with an
    imported one is a fault of *this* model that only a rule seeing both can
    find. What the flag removes is the report of a fault somebody else has
    to fix.

    A rule that raises stops the run with a :class:`~varda.ext.RuleError`
    naming it and the extension that shipped it. Reporting the surviving
    rules and passing would be the tool saying a model conforms when part of
    the question was never asked.
    """
    registry = model.registry
    skip = {*registry.exemptions, *exempt}
    overrides = registry.severities
    issues: list[Issue] = []
    exempted: list[Issue] = []
    ran = 0
    for rule in registry.rules:
        if rule.code in skip:
            continue
        ran += 1
        for finding in _run(registry, rule, model):
            if skip_imported and origin_of(finding.subject) is not None:
                continue
            issues.append(
                _issue(rule, finding, overrides.get(rule.code, rule.severity))
            )
    if model.project is not None:
        issues = project.placed(model, issues)
        issues, exempted = project.exempted(
            model, issues, {r.code for r in registry.rules} - skip
        )
    return Report(
        model=model,
        issues=tuple(issues),
        rules_run=ran,
        stale_exemptions=registry.unknown_codes(skip),
        stale_overrides=registry.unknown_codes(overrides),
        exempted=tuple(exempted),
    )


def _run(registry: Registry, rule: Rule, model: Model) -> list[Finding]:
    """Run one rule to completion, or raise naming it.

    Drained here rather than streamed to the caller. A rule is usually a
    generator, so its body does not run until something iterates it, and
    iterating inside the ``try`` is the only place its raise can be caught.
    """
    try:
        return list(rule.check(model))
    except Exception as exc:
        owner = registry.owner(rule.code)
        msg = f"{rule.code} ({owner}) failed: {type(exc).__name__}: {exc}"
        raise RuleError(msg) from exc


def _issue(rule: Rule, finding: Finding, severity: Severity) -> Issue:
    """Report one finding, with what only the engine can say about it."""
    return Issue(
        rule=rule,
        severity=severity,
        subject=finding.subject,
        message=finding.message,
        origin=origin_of(finding.subject) or "",
    )


def blocking(report: Report, *, strict: bool = False) -> tuple[Issue, ...]:
    """Select the issues that stop a run: errors, and warnings if strict."""
    stop = {Severity.ERROR, Severity.WARNING} if strict else {Severity.ERROR}
    return tuple(i for i in report.issues if i.severity in stop)


# ---------------------------------------------------------------------------
# Generating
# ---------------------------------------------------------------------------


class UnknownGeneratorError(KeyError):
    """A run asked for a generator nobody registers."""

    def __str__(self) -> str:
        """Render the message rather than its quoted repr."""
        return str(self.args[0])


class NonconformingError(Exception):
    """The model is not fit to generate from, and nothing was run.

    ``blocking`` holds the issues that stopped it, and is empty when what
    stopped it was a configured code naming no rule under ``strict``.
    """

    def __init__(self, report: Report, blocking: tuple[Issue, ...]) -> None:
        """Hold what stopped the run."""
        super().__init__("the model does not conform")
        self.report = report
        self.blocking = blocking


class GeneratorFailedError(Exception):
    """A generator raised, or produced a path it never declared."""


class PlacementError(Exception):
    """Two artifacts would be written to one file, once ``[output]`` moved one.

    Found when a run is written or compared rather than at load, because an
    artifact left under ``--out`` is only placed once ``--out`` is known.
    """


@dataclass(frozen=True)
class Generation:
    """What one run produced, before anything is written."""

    report: Report
    #: The issues that would have stopped the run, generated past because
    #: ``force`` was given. Empty for a model that conforms.
    forced_past: tuple[Issue, ...]
    #: ``{relative path: content}``, every generator's output together.
    artifacts: dict[str, str] = field(default_factory=dict)
    generators: tuple[str, ...] = ()
    #: Every path the generators that ran declare, produced or not. A
    #: directory claim appears as declared, ending in ``/``.
    declared: tuple[str, ...] = ()
    #: Where ``varda.yaml`` moves an artifact to, from ``output:``.
    output: Output = field(default_factory=Output)

    def where(self, rel: str, out: str | pathlib.Path) -> pathlib.Path:
        """Say where one artifact is written: under ``out``, or moved."""
        return self.output.place(rel, pathlib.Path(out))


def generate(  # noqa: PLR0913 — one keyword per CLI flag, all optional
    model: Model,
    options: Options | None = None,
    *,
    only: Sequence[str] | None = None,
    exempt: Iterable[str] = (),
    skip_imported: bool = False,
    strict: bool = False,
    force: bool = False,
) -> Generation:
    """Check a model, then run its generators, writing nothing.

    Errors refuse the run before a generator is reached — under ``strict``,
    warnings and configured codes naming no rule do too — because artifacts
    built from a model that does not conform look finished and are not.
    ``force`` generates regardless, for somebody mid-refactor who wants to
    see the output.

    Then every generator runs and every result is collected before anything
    is returned, so :func:`write` is never handed half a tree. Without
    ``options``, the run takes ``options:`` from its ``varda.yaml``,
    as the CLI does where no flag is given.
    """
    chosen = _selected(model.registry, only)
    report = check(model, exempt=exempt, skip_imported=skip_imported)
    if strict and report.stale:
        raise NonconformingError(report, ())
    stopping = blocking(report, strict=strict)
    if stopping and not force:
        raise NonconformingError(report, stopping)
    return Generation(
        report=report,
        forced_past=stopping,
        artifacts=_collect(chosen, model, options or model.registry.options),
        generators=tuple(g.name for g in chosen),
        declared=tuple(p for g in chosen for p in g.artifacts),
        output=model.registry.output,
    )


def _selected(
    registry: Registry, only: Sequence[str] | None
) -> list[Generator]:
    """Pick the generators to run, or raise on a name nobody registers."""
    available = registry.generators
    if not only:
        return list(available)
    by_name = {g.name: g for g in available}
    missing = [n for n in only if n not in by_name]
    if missing:
        known = ", ".join(sorted(by_name)) or "none"
        msg = f"unknown generator(s): {', '.join(missing)}. Known: {known}"
        raise UnknownGeneratorError(msg)
    return [by_name[n] for n in only]


def _collect(
    chosen: list[Generator], model: Model, options: Options
) -> dict[str, str]:
    """Run every generator and gather what it produced.

    Each generator is handed its own context, because each has its own
    settings and must not see another's.
    """
    collected: dict[str, str] = {}
    folded: dict[str, str] = {}
    for gen in chosen:
        ctx = Context(
            model=model,
            options=options,
            settings=model.registry.settings(gen.name),
        )
        try:
            produced = gen.run(ctx)
        except Exception as exc:
            # Deliberately broad. A third-party generator may raise anything,
            # and the job here is to fail closed with a message naming the
            # culprit rather than a traceback through somebody else's code.
            msg = f"{gen.name} failed: {type(exc).__name__}: {exc}"
            raise GeneratorFailedError(msg) from exc
        for path in sorted(produced):
            _check_produced(gen, path, folded)
        collected.update(produced)
    return collected


def _check_produced(gen: Generator, path: str, folded: dict[str, str]) -> None:
    """Refuse a produced path that is undeclared, unsafe or a duplicate.

    Checked here and not only at load, because a path under a directory
    claim is built from the model's names. A table named `../x` passes
    every check a declaration can be given and still becomes a path out of
    the tree, and two tables differing only in case become two paths that
    are one file on macOS and Windows.

    ``folded`` maps each case-folded path already produced, by any
    generator in the run, to its spelling.
    """
    fault = path_fault(path)
    if fault is not None:
        msg = f"{gen.name} produced {path!r}, {fault}"
        raise GeneratorFailedError(msg)
    if not gen.declares(path):
        msg = f"{gen.name} wrote undeclared path {path!r}"
        raise GeneratorFailedError(msg)
    prior = folded.setdefault(path.casefold(), path)
    if prior != path:
        msg = (
            f"{gen.name} produced {path!r} and {prior!r}, which differ only "
            f"in case and are one file wherever the filesystem folds it"
        )
        raise GeneratorFailedError(msg)


def write(
    generation: Generation, out: str | pathlib.Path
) -> list[pathlib.Path]:
    """Write a run's artifacts under ``out``, or where ``output:`` moves them.

    In artifact path order. Nothing is written when two would land on one
    file: :func:`placed` refuses first.
    """
    places = placed(generation, out)
    written: list[pathlib.Path] = []
    for rel, content in sorted(generation.artifacts.items()):
        target = places[rel]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(target)
    return written


# ---------------------------------------------------------------------------
# Comparing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Drift:
    """Where a run's artifacts and the files under a directory disagree.

    Each field holds relative paths, sorted. ``extra`` is a file a generator
    that ran declares, did not produce this time, and that is on disk
    anyway — left by an earlier run. Under a directory a generator claims,
    that is any file the run did not produce, because the whole directory
    is the generator's. A file no generator that ran declares is not
    Varda's to judge, so it is never reported.
    """

    changed: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()

    @property
    def clean(self) -> bool:
        """Whether the directory holds exactly what the run produced."""
        return not (self.changed or self.missing or self.extra)


def placed(
    generation: Generation, out: str | pathlib.Path
) -> dict[str, pathlib.Path]:
    """Say where each artifact of a run goes, or refuse a run that collides.

    ``[output]`` was checked at load against itself, but an artifact it
    leaves under ``--out`` is placed only now. So a moved file may land on
    one that stayed, or inside a directory another generator claims, where
    `verify` would call it left over. Paths are compared resolved and
    case-folded, because macOS and Windows fold case.
    """
    places = {rel: generation.where(rel, out) for rel in generation.artifacts}
    seen: dict[str, str] = {}
    for rel, path in sorted(places.items()):
        prior = seen.setdefault(_key(path), rel)
        if prior != rel:
            msg = (
                f"{prior!r} and {rel!r} would both be written to {path}; "
                "change output: in varda.yaml"
            )
            raise PlacementError(msg)
    for claim in generation.declared:
        if not claim.endswith("/"):
            continue
        inside = _key(generation.where(claim, out)) + "/"
        for rel, path in sorted(places.items()):
            if not rel.startswith(claim) and _key(path).startswith(inside):
                msg = (
                    f"{rel!r} would be written to {path}, inside directory "
                    f"{claim!r}, which another generator claims whole; "
                    "change output: in varda.yaml"
                )
                raise PlacementError(msg)
    return places


def _key(path: pathlib.Path) -> str:
    """Spell a path so two spellings of one file compare equal."""
    return path.resolve().as_posix().casefold()


def compare(generation: Generation, out: str | pathlib.Path) -> Drift:
    """Compare a run's artifacts with what is already under ``out``.

    What :func:`write` would change, without changing it. Output is
    deterministic, so any difference is the model and the files disagreeing
    and never noise — with one exception made on purpose: line endings are
    not compared, because git may check a file out with CRLF on Windows and
    a file that differs only in that says the same thing.
    """
    places = placed(generation, out)
    changed: list[str] = []
    missing: list[str] = []
    for rel, content in sorted(generation.artifacts.items()):
        on_disk = read_committed(places[rel])
        if on_disk is None:
            missing.append(rel)
        elif on_disk != content:
            changed.append(rel)
    declared = set(generation.declared)
    left = {
        rel
        for rel in declared - set(generation.artifacts)
        if not rel.endswith("/") and generation.where(rel, out).is_file()
    }
    left |= {
        rel
        for claim in declared
        if claim.endswith("/")
        for rel in _files_under(generation.where(claim, out), claim)
        if rel not in generation.artifacts
    }
    return Drift(tuple(changed), tuple(missing), tuple(sorted(left)))


def _files_under(base: pathlib.Path, claim: str) -> set[str]:
    """List the files on disk under a claimed directory, as artifact paths.

    Every one of them is the claiming generator's, so one the run did not
    produce was left by an earlier run — a table since removed from the
    model — and is drift that rerunning `generate` does not fix. ``base``
    is where the claim is on disk, under ``--out`` or moved.
    """
    if not base.is_dir():
        return set()
    return {
        claim + found.relative_to(base).as_posix()
        for found in base.rglob("*")
        if found.is_file()
    }


def read_committed(path: pathlib.Path) -> str | None:
    """Read a file as :func:`compare` sees it, or ``None`` if there is none.

    Universal newlines, so CRLF reads as LF. A file that is not UTF-8 is
    read with replacement characters, which no generator produces, so it
    compares as changed rather than stopping the run.
    """
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace")
