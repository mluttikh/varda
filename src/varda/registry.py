"""Discovery and validation of the active extension set.

Three ways an extension becomes active, in increasing order of locality:

1. Varda itself, always, as an ordinary :class:`~varda.ext.Extension`.
2. An installed package advertising the ``varda.extensions`` entry point.
3. A ``varda.toml`` found by searching upward from the model's directory.

The third exists because the second requires publishing a package, and the
smallest useful extension — a handful of extra annotations with no code
behind them — should not require that. An organization can add vocabulary
with a YAML file and three lines of TOML.

A :class:`Registry` is one validated extension set, built once and never
changed. Validation is fail-closed: a malformed or colliding extension
raises rather than being skipped, because an extension silently not loading
looks exactly like an extension whose rules all pass.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import os
import pathlib
import re
import tomllib
from dataclasses import dataclass, field
from functools import cache, cached_property
from importlib import import_module
from importlib.metadata import entry_points
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from . import _linkml, bind
from .ext import (
    PREFIX_PATTERN,
    SETTING_TYPES,
    TAG_PATTERN,
    Extension,
    ExtensionError,
    Generator,
    Options,
    Rule,
    Severity,
)
from .vocabulary import TARGETS, Vocabulary

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from .ext import Setting

#: The vocabulary — annotations, enums, and the shapes of the structured
#: ones. Read straight off disk. A domain model never imports it; see TYPES.
PROFILE = pathlib.Path(__file__).parent / "profile" / "varda.yaml"

#: The schema a domain model imports, and all that `imports: - varda`
#: resolves to. One type, because a range must resolve for a file to be a
#: legal LinkML schema and LinkML has no `uuid`.
TYPES = pathlib.Path(__file__).parent / "profile" / "types.yaml"

#: Prefixes an extension may not claim. Varda's own, plus the ones LinkML and
#: the surrounding standards already use — an extension that claimed `skos`
#: would produce annotations that look like standard vocabulary and are not.
RESERVED_PREFIXES = frozenset(
    {
        "varda",
        "linkml",
        "skos",
        "dcterms",
        "dc",
        "owl",
        "rdf",
        "rdfs",
        "sh",
        "schema",
        "xsd",
    }
)

CONFIG_NAME = "varda.toml"
ENTRY_POINT_GROUP = "varda.extensions"

#: Every key ``varda.toml`` may carry. A key outside it is refused rather
#: than ignored: `exempts = [...]` written for `exempt` is a rule suppressed
#: nowhere while reading exactly like a rule suppressed here.
CONFIG_KEYS = frozenset(
    {
        "extensions",
        "extension",
        "severity",
        "exempt",
        "generator",
        "bind",
        "output",
        "importmap",
        "options",
    }
)

#: Each key ``[options]`` takes, spelled as its flag is, and the field of
#: :class:`~varda.ext.Options` it sets. The flag's spelling, because that
#: is what `--help` shows and what a command line being moved into the
#: file already says.
OPTION_KEYS = {
    "schema": "schema",
    "dialect": "dialect",
    "constraints": "constraints",
    "checks": "checks",
    "surrogate-keys": "surrogate_keys",
    "enums": "enums",
    "imported-in": "imported",
}


@cache
def varda_extension() -> Extension:
    """Varda itself, as an extension.

    The core going through the same interface is the test that the interface
    is real. If Varda needed a privilege the mechanism does not offer, a third
    party would find that out the hard way; this way it is a load error here.

    Cached because it is a constant: the same object under every extension
    set, with nothing in it that a registry could change.
    """
    # Imported here, not at the top: each imports the registry's types.
    from . import __version__, claims, generators, rules  # noqa: PLC0415

    return Extension(
        name="varda",
        prefix="varda",
        version=__version__,
        profile=PROFILE,
        types=TYPES,
        rules=rules.RULES,
        rule_tag="V",
        package="varda",
        generators=generators.BUILTIN,
        claims=claims.implied,
        origin="built in",
    )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    """A ``varda.toml``, read and checked, or the absence of one."""

    path: pathlib.Path | None = None
    data: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, path: pathlib.Path | None) -> Config:
        """Read a config file, refusing a key nothing reads."""
        if path is None or not path.is_file():
            return cls()
        with path.open("rb") as handle:
            loaded: dict[str, Any] = tomllib.load(handle)
        unknown = sorted(set(loaded) - CONFIG_KEYS)
        if unknown:
            msg = (
                f"{CONFIG_NAME} ({path}): unknown key(s) "
                f"{', '.join(repr(k) for k in unknown)}; "
                f"expected one of {', '.join(sorted(CONFIG_KEYS))}"
            )
            raise ExtensionError(msg)
        return cls(path=path, data=loaded)

    @property
    def where(self) -> str:
        """Name the file, for an error message."""
        return f"{CONFIG_NAME} ({self.path})"


@dataclass(frozen=True)
class Output:
    """``[output]`` from ``varda.toml``: where a generator's output goes.

    Keyed by generator, the name `--only` takes, and each value where that
    generator's output goes, relative to the directory ``varda.toml`` is in
    rather than to ``--out``, so `generate` and `verify` find it wherever
    they are run from::

        [output]
        sqlalchemy = "src/warehouse/tables.py"

    A path for a generator declaring one artifact, every core generator
    among them: a file for a file, a directory, ending in `/`, for a
    directory claim, which moves whole. A table for one declaring several,
    mapping each artifact it declares to where it goes,
    ``[output.<name>]``. Output not named stays under ``--out``.

    Applied when a run is written and compared, never when it is produced:
    a generator still returns the paths it declares, and an extension's
    generator is moved exactly as the core's are.
    """

    #: The directory a moved path is relative to: ``varda.toml``'s.
    base: pathlib.Path = field(default_factory=pathlib.Path)
    #: Each artifact or directory claim moved, by its declared path, and
    #: where to.
    moved: Mapping[str, str] = field(default_factory=dict)

    def place(self, rel: str, out: pathlib.Path) -> pathlib.Path:
        """Say where one artifact, or a directory claim, is written."""
        for key, target in self.moved.items():
            if rel == key or (key.endswith("/") and rel.startswith(key)):
                return self.base / (target + rel[len(key) :])
        return out / rel

    @classmethod
    def read(cls, config: Config, generators: Sequence[Generator]) -> Output:
        """Read ``[output]``, or refuse the file.

        Refused for a name no generator is registered under, and for an
        artifact the generator does not declare — either would move nothing
        while reading exactly like a move that works — for a path where a
        generator declares several artifacts, which one being unsaid, for a
        path inside a directory claim, which is moved by moving the
        directory, for a target that leaves the directory ``varda.toml`` is
        in or is spelled more than one way, for a file moved to a directory
        or the other way round, and for two moves that would overwrite one
        another.
        """
        raw = config.data.get("output", {})
        where = f"{config.where}: [output]"
        if not isinstance(raw, dict):
            msg = f"{where} names where each generator's output goes"
            raise ExtensionError(msg)
        by_name = {g.name: g for g in generators}
        moved: dict[str, tuple[str, str]] = {}
        for name, value in sorted(raw.items()):
            gen = by_name.get(name)
            if gen is None:
                known = ", ".join(sorted(by_name)) or "none"
                msg = f"{where} {name!r} is no generator; registered: {known}"
                raise ExtensionError(msg)
            for artifact, target in _moves(where, gen, value):
                for prior, (other, there) in moved.items():
                    if _overlaps(there, target):
                        msg = (
                            f"{where} moves {other}'s {prior!r} and "
                            f"{name}'s {artifact!r} onto one another; one "
                            "would silently overwrite the other"
                        )
                        raise ExtensionError(msg)
                moved[artifact] = (name, target)
        base = config.path.parent if config.path else pathlib.Path()
        return cls(
            base=base,
            moved=MappingProxyType({a: t for a, (_, t) in moved.items()}),
        )


#: What ``[importmap]`` may name a schema: what a model writes after
#: `imports: -`, one word, never a path.
IMPORT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")

#: How ``[importmap]`` names a schema inside an installed package.
PACKAGED = "pkg:"


@dataclass(frozen=True)
class Imports:
    """``[importmap]`` from ``varda.toml``: schemas a model imports by name.

    For a schema shared between models, such as conformed dimensions one
    package holds and several marts import. A relative path would do in one
    repository, and does nowhere else: an installed package lives in a
    different site-packages on every machine and in every environment. So
    the project names it once, and a model writes `imports: - core`::

        [importmap]
        core = "pkg:core_models/linkml/core"
        shared = "../shared/linkml/shared"

    `pkg:` and a package, then a path inside it, finds the schema where the
    package is installed, without importing it. Anything else is a path
    relative to ``varda.toml``'s directory. `.yaml` may be left off, as a
    LinkML import leaves it off. Each is resolved when the file is read, so
    a package that is not installed stops every command, naming it.

    The shared schema is imported, a union, as any import is: its tables are
    this model's tables, checked by every rule, reported as imported, and
    created by every run unless ``--imported-in`` says where they already
    are.
    """

    #: Each name, and the schema it resolves to: an absolute path without
    #: its suffix, as LinkML's import map takes one.
    found: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def read(cls, config: Config, extensions: Sequence[Extension]) -> Imports:
        """Read ``[importmap]``, or refuse the file.

        Refused for a name that is not one word, or is LinkML's or an
        extension's prefix, which already mean something after `imports:`;
        for an absolute path, which is wrong on every other machine; and
        for a package that is not installed or a schema that is not there.
        """
        raw = config.data.get("importmap", {})
        where = f"{config.where}: [importmap]"
        if not isinstance(raw, dict):
            msg = f"{where} names schemas a model may import"
            raise ExtensionError(msg)
        taken = {"linkml"} | {e.prefix for e in extensions}
        base = config.path.parent if config.path else pathlib.Path()
        found: dict[str, str] = {}
        for name, value in sorted(raw.items()):
            if not IMPORT_NAME.fullmatch(name):
                msg = f"{where} {name!r} is not a name a model can import"
                raise ExtensionError(msg)
            if name in taken:
                msg = (
                    f"{where} {name!r} is already an import: LinkML's or an "
                    "extension's prefix; name the schema something else"
                )
                raise ExtensionError(msg)
            if not isinstance(value, str) or not value:
                msg = f"{where} {name} is {value!r}; expected a path"
                raise ExtensionError(msg)
            found[name] = str(_imported(f"{where} {name}", value, base))
        return cls(found=MappingProxyType(found))


def _imported(where: str, value: str, base: pathlib.Path) -> pathlib.Path:
    """Resolve one ``[importmap]`` entry to a schema, without its suffix."""
    stem = value.removesuffix(".yaml")
    if stem.startswith(PACKAGED):
        package, _, inside = stem[len(PACKAGED) :].partition("/")
        roots = _package_roots(where, package)
        if not inside:
            msg = f"{where} names package {package!r} but no schema in it"
            raise ExtensionError(msg)
        candidates = [pathlib.Path(r) / inside for r in roots]
    elif _rooted(stem):
        msg = (
            f"{where} is {value!r}, an absolute path, which is wrong on "
            f"every other machine; write it relative to varda.toml, or as "
            f"{PACKAGED}<package>/<path>"
        )
        raise ExtensionError(msg)
    else:
        candidates = [base / stem]
    for candidate in candidates:
        if candidate.with_name(candidate.name + ".yaml").is_file():
            return candidate.resolve()
    shown = candidates[0].with_name(candidates[0].name + ".yaml")
    msg = f"{where} is {value!r}, and there is no {shown}"
    raise ExtensionError(msg)


def _rooted(path: str) -> bool:
    """Flag a path that does not start from ``varda.toml``'s directory.

    Rooted or with a drive by either system's reading, whichever this one
    is: `/srv/models` is not absolute to Windows, which puts it on the
    current drive, and is wrong on every other machine all the same.
    """
    return (
        bool(pathlib.PurePosixPath(path).anchor)
        or bool(pathlib.PureWindowsPath(path).anchor)
        or path.startswith("~")
    )


def _package_roots(where: str, package: str) -> list[str]:
    """Find where an installed package is, without running its code.

    A namespace package may be in several places, and each is searched.
    """
    try:
        spec = importlib.util.find_spec(package)
    except (ImportError, ValueError):
        spec = None
    roots = list(spec.submodule_search_locations or []) if spec else []
    if not roots:
        msg = (
            f"{where} names package {package!r}, which is not installed "
            "where Varda runs"
        )
        raise ExtensionError(msg)
    return roots


def _moves(where: str, gen: Generator, value: object) -> list[tuple[str, str]]:
    """Read one generator's entry as ``(artifact, target)`` pairs, checked."""
    if isinstance(value, str):
        if len(gen.artifacts) != 1:
            listed = ", ".join(repr(a) for a in gen.artifacts)
            msg = (
                f"{where} {gen.name} declares {len(gen.artifacts)} "
                f"artifacts ({listed}); name where each goes in "
                f"[output.{gen.name}]"
            )
            raise ExtensionError(msg)
        pairs = [(gen.artifacts[0], value)]
    elif isinstance(value, dict):
        pairs = sorted(value.items())
        where = f"{where[:-1]}.{gen.name}]"
    else:
        msg = f"{where} {gen.name} is {value!r}; expected a path or a table"
        raise ExtensionError(msg)
    for artifact, target in pairs:
        _check_move(where, gen, artifact, target)
    return pairs


def _check_move(
    where: str, gen: Generator, artifact: str, target: object
) -> None:
    """Refuse one move, saying why, or let it pass."""
    if artifact not in gen.artifacts:
        inside = [c for c in gen.directories if artifact.startswith(c)]
        if inside:
            msg = (
                f"{where} {artifact!r} is inside directory {inside[0]!r}, "
                f"which {gen.name} writes whole; move the directory instead"
            )
        else:
            listed = ", ".join(repr(a) for a in gen.artifacts) or "none"
            msg = (
                f"{where} {gen.name} declares no {artifact!r}; it declares "
                f"{listed}"
            )
        raise ExtensionError(msg)
    if not isinstance(target, str):
        msg = f"{where} {artifact} is {target!r}; expected a path"
        raise ExtensionError(msg)
    directory = artifact.endswith("/")
    if directory != target.endswith("/"):
        msg = (
            f"{where} moves {artifact!r} to {target!r}; a directory moves to "
            "a directory, ending in '/', and a file to a file"
        )
        raise ExtensionError(msg)
    fault = (
        "which leaves the directory varda.toml is in; a target is relative "
        "and contains no '..'"
        if _escapes(target)
        else path_fault(target, claim=directory)
    )
    if fault is not None:
        msg = f"{where} moves {artifact!r} to {target!r}, {fault}"
        raise ExtensionError(msg)


def read_options(config: Config) -> Options:
    """Read ``[options]``: the run's options, as `varda.toml` sets them.

    The options every generator shares, so `generate` and `verify` read one
    answer from the file committed beside the model, rather than each being
    handed the same flags and nothing checking that they were::

        [options]
        schema = ""
        constraints = "asserted"
        surrogate-keys = "sequence"

    A flag still overrides one. Each value is a string, as the flag's is,
    and is not checked against the core's names here: an extension's SQL
    generator may know a dialect the core does not, and the generator that
    reads one raises naming those it knows. Refused for a key that is no
    option, which would otherwise change nothing while reading as if it did.
    """
    raw = config.data.get("options", {})
    where = f"{config.where}: [options]"
    if not isinstance(raw, dict):
        msg = f"{where} sets the options generate and verify share"
        raise ExtensionError(msg)
    values: dict[str, str] = {}
    for key, value in sorted(raw.items()):
        field_name = OPTION_KEYS.get(key)
        if field_name is None:
            known = ", ".join(OPTION_KEYS)
            msg = f"{where} {key!r} is no option; expected one of {known}"
            raise ExtensionError(msg)
        if not isinstance(value, str):
            msg = f"{where} {key} is {value!r}; expected a string"
            raise ExtensionError(msg)
        values[field_name] = value
    return Options(**values)


def find_config(start: pathlib.Path | None = None) -> pathlib.Path | None:
    """Locate ``varda.toml`` by searching upward from ``start``.

    ``start`` is the model's directory when there is a model, so the answer
    depends on where the model is and not on where the command was run —
    the single most common way a tool behaves differently for two people on
    the same repository. ``VARDA_CONFIG`` overrides the search.
    """
    override = os.environ.get("VARDA_CONFIG")
    if override:
        return pathlib.Path(override)
    here = (start or pathlib.Path.cwd()).resolve()
    for directory in (here, *here.parents):
        candidate = directory / CONFIG_NAME
        if candidate.is_file():
            return candidate
    return None


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------


class Registry:
    """One validated extension set, and everything derived from it.

    Immutable once built. Two registries never share state, so a test, a
    notebook and a long-running service can each hold their own without
    anything to reset between them.
    """

    def __init__(
        self,
        extensions: Sequence[Extension],
        config: Config | None = None,
    ) -> None:
        """Validate an extension set, Varda first, and hold it."""
        found = list(extensions)
        _validate(found)
        self.extensions: tuple[Extension, ...] = tuple(found)
        self.config = config or Config()
        self.vocabulary = Vocabulary(self.extensions)
        self._settings = _check_settings(self.generators, self.config)
        #: ``[output]`` from ``varda.toml``: where an artifact is written
        #: instead of under ``--out``, checked now like the settings.
        self.output = Output.read(self.config, self.generators)
        #: ``[importmap]`` from ``varda.toml``: the schemas a model imports
        #: by name, resolved now so a package not installed stops every
        #: command rather than the load that happens to need it.
        self.imports = Imports.read(self.config, self.extensions)
        #: ``[options]`` from ``varda.toml``: the run's options where no
        #: flag gives one, checked now like the rest of the file.
        self.options = read_options(self.config)
        #: ``[bind]`` from ``varda.toml``, checked now so a mistake in it
        #: stops every command rather than the one that happens to read it;
        #: ``None`` when the file has no such table.
        self.bind = bind.Settings.read(self.config)
        #: The digests ``[bind]`` pins, read now for the same reason, or
        #: ``None`` when it pins none. The binding rules read them.
        self.pinned = bind.Pinned.load(self.bind) if self.bind else None

    @classmethod
    def discover(
        cls,
        start: pathlib.Path | None = None,
        *,
        config: pathlib.Path | None = None,
    ) -> Registry:
        """Varda, every installed extension, and the nearest ``varda.toml``.

        ``config`` names the file outright; otherwise it is searched for
        upward from ``start``.
        """
        loaded = Config.load(config or find_config(start))
        return cls(
            [varda_extension(), *_from_entry_points(), *_from_config(loaded)],
            loaded,
        )

    @classmethod
    def of(
        cls,
        *extensions: Extension,
        config: Config | None = None,
    ) -> Registry:
        """Varda plus exactly these, and nothing installed or configured.

        For tests and for programmatic use, where what is active should be
        what the caller said and not what happens to be on the machine.
        """
        loaded = config or Config()
        return cls(
            [varda_extension(), *extensions, *_from_config(loaded)], loaded
        )

    @cached_property
    def rules(self) -> tuple[Rule, ...]:
        """Every registered rule, from every extension, sorted by code.

        Sorted by code alone rather than by extension, because a reader
        looking for V703 wants it where V702 was, and an operator reading a
        run wants the same ordering every time regardless of what is
        installed.
        """
        out = [
            rule
            for ext in self.extensions
            if ext.rules is not None
            for rule in ext.rules.rules
        ]
        return tuple(sorted(out, key=lambda r: r.code))

    @cached_property
    def generators(self) -> tuple[Generator, ...]:
        """Every registered generator, sorted by name."""
        out = [g for ext in self.extensions for g in ext.generators]
        return tuple(sorted(out, key=lambda g: g.name))

    def settings(self, generator: str) -> Mapping[str, Setting]:
        """One generator's table from ``varda.toml``, read-only.

        Empty where the file gives none. Checked against what the generator
        declares when this registry was built, so a generator reading it
        meets only keys it asked for, holding the types it asked for.
        """
        return self._settings.get(generator, MappingProxyType({}))

    @cached_property
    def severities(self) -> dict[str, Severity]:
        """Resolve severity overrides: extension defaults, then the config.

        The repository's word is final, and deliberately so. An extension's
        ``severity_defaults`` is an opinion shipped by a party who cannot see
        this codebase; the config file is written by people who can.
        """
        out: dict[str, Severity] = {}
        for ext in self.extensions:
            for code, severity in ext.severity_defaults.items():
                out[code] = Severity.parse(severity, ext.name, code)
        wanted = _str_map(self.config.data.get("severity", {}))
        for code, severity in sorted(wanted.items()):
            out[code] = Severity.parse(severity, CONFIG_NAME, code)
        return out

    @property
    def exemptions(self) -> tuple[str, ...]:
        """Rules ``varda.toml`` asks to skip."""
        return tuple(str(c) for c in self.config.data.get("exempt", []))

    @cached_property
    def importmap(self) -> dict[str, str]:
        """Map symbolic imports to paths on this machine.

        Lets a domain model write ``imports: - varda`` instead of a relative
        path into site-packages. Never written to disk: the values are
        absolute paths, so a committed map is wrong on every other machine.

        Built from ``Extension.types``, never from ``Extension.profile``. A
        LinkML import is a union, so exposing a profile here would put its
        annotation classes into the importing schema, where every stock
        generator that walks the class list emits them. Then the schemas
        ``[importmap]`` names, which may hold tables: a model asks for those
        by name, and gets them because it asked.
        """
        types = {
            ext.prefix: str(ext.types.with_suffix(""))
            for ext in self.extensions
            if ext.types is not None
        }
        return types | dict(self.imports.found)

    def rule(self, code: str) -> Rule | None:
        """Look one rule up by code."""
        return next((r for r in self.rules if r.code == code), None)

    def owner(self, code: str) -> str:
        """Name the extension that registered a rule code."""
        for ext in self.extensions:
            if ext.rules is not None and any(
                r.code == code for r in ext.rules.rules
            ):
                return ext.name
        return "no active extension"

    def unknown_codes(self, names: Iterable[str]) -> tuple[str, ...]:
        """Name the given codes that no active extension registers.

        Used to catch an exemption that has outlived the rule it suppressed
        — a suppression nobody notices has stopped applying.
        """
        known = {r.code for r in self.rules}
        return tuple(sorted(set(names) - known))


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def installed(config: Config) -> list[Extension]:
    """Load what is installed and what a config names, for a project."""
    return [*_from_entry_points(), *_from_config(config)]


def _from_entry_points() -> list[Extension]:
    """Load extensions advertised by installed packages."""
    out: list[Extension] = []
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            obj = ep.load()
        except Exception as exc:
            msg = f"entry point {ep.name!r} could not be loaded: {exc}"
            raise ExtensionError(msg) from exc
        if not isinstance(obj, Extension):
            msg = (
                f"entry point {ep.name!r} resolved to {type(obj).__name__}, "
                f"not an Extension"
            )
            raise ExtensionError(msg)
        where = f"entry point {ep.name}"
        out.append(obj if obj.origin else _stamped(obj, where))
    return out


def _stamped(ext: Extension, origin: str) -> Extension:
    """Copy an extension, recording where it was found."""
    return dataclasses.replace(ext, origin=origin)


def _from_config(config: Config) -> list[Extension]:
    """Build the extensions a ``varda.toml`` declares.

    Two forms. ``extensions = ["acme_ext"]`` imports a module and takes its
    ``EXTENSION`` attribute — the form for an extension with code behind it.
    ``[[extension]]`` tables declare one inline from a name, a prefix and a
    profile path — the form for an organization that only wants vocabulary.
    """
    if config.path is None:
        return []
    out: list[Extension] = []
    for spec in config.data.get("extensions", []):
        module, _, attr = str(spec).partition(":")
        try:
            loaded = import_module(module)
        except ImportError as exc:
            msg = f"{config.where}: cannot import {module!r}: {exc}"
            raise ExtensionError(msg) from exc
        obj = getattr(loaded, attr or "EXTENSION", None)
        if not isinstance(obj, Extension):
            msg = (
                f"{config.where}: {spec!r} does not name an Extension "
                f"(got {type(obj).__name__})"
            )
            raise ExtensionError(msg)
        out.append(obj if obj.origin else _stamped(obj, config.where))
    out.extend(_inline(e, config) for e in config.data.get("extension", []))
    return out


def _inline(entry: dict[str, Any], config: Config) -> Extension:
    """Build an extension from a ``[[extension]]`` table."""
    missing = [k for k in ("name", "prefix") if k not in entry]
    if missing:
        msg = f"{config.where}: [[extension]] is missing {', '.join(missing)}"
        raise ExtensionError(msg)
    profile = entry.get("profile")
    resolved = None
    if profile is not None and config.path is not None:
        resolved = (config.path.parent / str(profile)).resolve()
        if not resolved.is_file():
            msg = f"{config.where}: profile {profile!r} does not exist"
            raise ExtensionError(msg)
    return Extension(
        name=str(entry["name"]),
        prefix=str(entry["prefix"]),
        version=str(entry.get("version", "0")),
        profile=resolved,
        severity_defaults=_str_map(entry.get("severity", {})),
        origin=config.where,
    )


def _str_map(value: Any) -> dict[str, str]:
    """Coerce a TOML table to ``dict[str, str]``."""
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items()}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _validate(found: list[Extension]) -> None:
    """Refuse a set of extensions that cannot coexist."""
    _check_prefixes(found)
    _check_rule_tags(found)
    _check_rule_codes(found)
    _check_artifacts(found)
    _check_profiles(found)
    _check_types(found)
    _check_vocabulary_collisions(found)
    _check_severity_defaults(found)


def _check_prefixes(found: list[Extension]) -> None:
    seen: dict[str, Extension] = {}
    for ext in found:
        if not PREFIX_PATTERN.fullmatch(ext.prefix):
            msg = (
                f"{ext.name}: prefix {ext.prefix!r} must be lowercase, start "
                f"with a letter, and contain only letters, digits and "
                f"underscores"
            )
            raise ExtensionError(msg)
        if ext.prefix in RESERVED_PREFIXES and ext.name != "varda":
            msg = f"{ext.name}: prefix {ext.prefix!r} is reserved"
            raise ExtensionError(msg)
        if ext.prefix in seen:
            msg = (
                f"prefix {ext.prefix!r} is claimed by both "
                f"{seen[ext.prefix].name} ({seen[ext.prefix].origin}) and "
                f"{ext.name} ({ext.origin})"
            )
            raise ExtensionError(msg)
        seen[ext.prefix] = ext


def _check_rule_tags(found: list[Extension]) -> None:
    seen: dict[str, Extension] = {}
    for ext in found:
        tag = ext.rule_tag
        if not TAG_PATTERN.fullmatch(tag):
            msg = f"{ext.name}: rule tag {tag!r} must be uppercase letters"
            raise ExtensionError(msg)
        if ext.rules is not None and ext.rules.tag != tag:
            msg = (
                f"{ext.name}: declares rule tag {tag!r} but its RuleSet says "
                f"{ext.rules.tag!r}"
            )
            raise ExtensionError(msg)
        if tag in seen:
            msg = (
                f"rule tag {tag!r} is claimed by both {seen[tag].name} and "
                f"{ext.name}; codes would be ambiguous"
            )
            raise ExtensionError(msg)
        seen[tag] = ext


def _check_rule_codes(found: list[Extension]) -> None:
    seen: dict[str, str] = {}
    for ext in found:
        if ext.rules is None:
            continue
        for rule in ext.rules.rules:
            if rule.code in seen:
                msg = (
                    f"rule {rule.code} is registered by both "
                    f"{seen[rule.code]} and {ext.name}"
                )
                raise ExtensionError(msg)
            seen[rule.code] = ext.name


def _escapes(path: str) -> bool:
    r"""Flag an artifact path that would not stay inside ``--out``.

    Checked under both path flavors rather than this machine's. A generator
    declaring ``C:\out\x`` is absolute on Windows and an ordinary relative
    name on POSIX, and the same package is installed on both — so a path is
    refused if either flavor would let it out.

    ``..`` is refused rather than resolved. `sql/../mart.sql` stays inside
    and is still a declaration nobody meant to write, and normalizing it
    would accept `sql/../../mart.sql` for the length of one more segment.
    """
    flavors = (pathlib.PurePosixPath(path), pathlib.PureWindowsPath(path))
    return not path or any(
        p.is_absolute() or p.anchor or ".." in p.parts for p in flavors
    )


def _spelled_once(path: str) -> bool:
    r"""Flag whether a path has the one spelling every comparison expects.

    Forward slashes, no empty segment and no `.` segment. Each of the others
    names the same file as some canonical path while comparing unequal to
    it: `okf//a.md` is `okf/a.md` to the filesystem and a second artifact to
    `verify`, and `okf\a.md` is a subdirectory on Windows and a strange file
    name on POSIX. A directory claim's trailing slash is its mark, not an
    empty segment.
    """
    if "\\" in path:
        return False
    body = path.removesuffix("/")
    return all(part not in {"", "."} for part in body.split("/"))


def path_fault(path: str, *, claim: bool = False) -> str | None:
    """Say what is wrong with an artifact path, or ``None`` if nothing is.

    Asked of every declaration at load, and of every path a generator
    produces when it runs. The second matters once a claim is a directory:
    the paths under it are built from the model's names rather than written
    by a person, and a table named `../x` would otherwise become a file
    outside the tree under a claim that passed every check at load.

    ``claim`` admits the trailing slash a directory declaration ends in. A
    produced path is a file, and never ends in one.
    """
    if _escapes(path):
        return (
            "which does not stay inside the output directory; an artifact "
            "path is relative and contains no '..'"
        )
    if not _spelled_once(path) or (path.endswith("/") and not claim):
        return (
            "which is not spelled one way only; write it with forward "
            "slashes, no empty or '.' segments, and no trailing slash"
        )
    return None


def _overlaps(one: str, other: str) -> bool:
    """Flag whether two claims could ever name the same file.

    Compared case-folded. macOS and Windows fold case by default, so
    `OKF/a.md` and `okf/a.md` are one file there and one would overwrite the
    other on exactly the machines CI runs the suite on to catch this.
    """
    a, b = one.casefold(), other.casefold()
    return (
        a == b
        or (a.endswith("/") and b.startswith(a))
        or (b.endswith("/") and a.startswith(b))
    )


def _check_artifacts(found: list[Extension]) -> None:
    """Refuse two generators claiming one name or one output path.

    A directory claim collides with anything inside it, another directory
    included, because the generator owning it may write any name there.
    Two claims of one generator never collide: it cannot overwrite itself
    by being declared twice.

    Also refuses a path that would be written outside ``--out`` or that is
    spelled more than one way, at load, before anything runs.
    """
    names: dict[str, str] = {}
    claims: list[tuple[str, str]] = []
    for ext in found:
        for gen in ext.generators:
            if gen.name in names:
                msg = (
                    f"generator {gen.name!r} is registered by both "
                    f"{names[gen.name]} and {ext.name}"
                )
                raise ExtensionError(msg)
            names[gen.name] = ext.name
            _check_setting_types(gen)
            for path in gen.artifacts:
                fault = path_fault(path, claim=True)
                if fault is not None:
                    msg = f"{gen.name} declares artifact {path!r}, {fault}"
                    raise ExtensionError(msg)
                for prior, owner in claims:
                    if owner == gen.name or not _overlaps(prior, path):
                        continue
                    both = (
                        f"{_claimed(path)} is written by both {owner} and "
                        f"{gen.name}"
                        if prior.casefold() == path.casefold()
                        else f"{_claimed(prior)} ({owner}) and "
                        f"{_claimed(path)} ({gen.name}) overlap"
                    )
                    msg = f"{both}; one would silently overwrite the other"
                    raise ExtensionError(msg)
                claims.append((path, gen.name))


def _claimed(path: str) -> str:
    """Quote a claim the way an error names it."""
    return f"directory {path!r}" if path.endswith("/") else repr(path)


def _check_setting_types(gen: Generator) -> None:
    """Refuse a generator declaring a setting of a type TOML cannot give."""
    for key, kind in gen.settings.items():
        if kind not in SETTING_TYPES:
            allowed = ", ".join(t.__name__ for t in SETTING_TYPES)
            msg = (
                f"{gen.name} declares setting {key!r} as "
                f"{getattr(kind, '__name__', kind)!r}; a setting is one of "
                f"{allowed}"
            )
            raise ExtensionError(msg)


def _check_settings(
    generators: Sequence[Generator], config: Config
) -> dict[str, Mapping[str, Setting]]:
    """Read every ``[generator.<name>]`` table, or refuse the file.

    Refused rather than ignored, three ways: a table naming no registered
    generator, a key the generator does not declare, and a value of the
    wrong type. Each is a setting that silently does nothing while reading
    exactly like one that does — the argument that already refuses an
    unknown top-level key, one table down.

    A whole number is accepted where a float is declared, because TOML
    writes `2` and `2.0` differently and a person means the same by both.
    A boolean is never accepted where a number is, although Python counts
    one as an int.
    """
    raw = config.data.get("generator", {})
    if not isinstance(raw, dict):
        msg = f"{config.where}: [generator] holds one table per generator"
        raise ExtensionError(msg)
    by_name = {g.name: g for g in generators}
    out: dict[str, Mapping[str, Setting]] = {}
    for name, table in sorted(raw.items()):
        gen = by_name.get(name)
        if gen is None:
            known = ", ".join(sorted(by_name)) or "none"
            msg = (
                f"{config.where}: [generator.{name}] names no registered "
                f"generator; registered: {known}"
            )
            raise ExtensionError(msg)
        if not isinstance(table, dict):
            msg = f"{config.where}: [generator.{name}] must be a table"
            raise ExtensionError(msg)
        values: dict[str, Setting] = {}
        for key, value in sorted(table.items()):
            kind = gen.settings.get(key)
            if kind is None:
                declared = ", ".join(sorted(gen.settings)) or "none"
                msg = (
                    f"{config.where}: [generator.{name}] has unknown key "
                    f"{key!r}; {name} declares: {declared}"
                )
                raise ExtensionError(msg)
            if not _is_a(value, kind):
                msg = (
                    f"{config.where}: [generator.{name}] {key} is "
                    f"{value!r}; expected a {kind.__name__}"
                )
                raise ExtensionError(msg)
            values[key] = float(value) if kind is float else value
        out[name] = MappingProxyType(values)
    return out


def _is_a(value: object, kind: type) -> bool:
    """Flag whether a TOML value is a setting of ``kind``."""
    if isinstance(value, bool):
        return kind is bool
    if kind is float:
        return isinstance(value, (int, float))
    return isinstance(value, kind)


def _check_types(found: list[Extension]) -> None:
    """Refuse a types schema that declares anything a model must not import.

    A LinkML import is a union. Whatever this schema declares becomes part of
    every model importing it and is emitted by every stock generator that
    walks the class list — so a class or an enum here is not vocabulary a
    model gains, it is output a model did not ask for.
    """
    for ext in found:
        if ext.types is None:
            continue
        view = _linkml.schema(ext.types)
        declared = sorted(view.schema.classes) + sorted(view.schema.enums)
        if declared:
            msg = (
                f"{ext.name}: {ext.types.name} is imported by domain models "
                f"and may declare types only, but declares "
                f"{', '.join(repr(n) for n in declared)}. Move them to the "
                f"profile, which Varda reads without a model importing it."
            )
            raise ExtensionError(msg)


def _check_profiles(found: list[Extension]) -> None:
    """Refuse a profile whose namespace does not match its extension.

    A profile declaring annotations under a prefix nobody reads is a
    vocabulary that silently never applies — every annotation it permits
    still fails V001.
    """
    for ext in found:
        if ext.profile is None:
            continue
        view = _linkml.schema(ext.profile)
        declared = str(view.schema.default_prefix or "")
        if declared != ext.prefix:
            msg = (
                f"{ext.name}: profile declares default_prefix {declared!r} "
                f"but the extension's prefix is {ext.prefix!r}"
            )
            raise ExtensionError(msg)
        for name, cls in view.schema.classes.items():
            # A shorthand naming no field would make every bare value of
            # this range a mapping of something the class does not have,
            # reported by V004 at every use rather than once, here.
            short = _linkml.text(cls, f"{ext.prefix}:shorthand")
            if short is not None and short not in (cls.attributes or {}):
                msg = (
                    f"{ext.name}: class {name} declares shorthand "
                    f"{short!r}, which is not one of its fields"
                )
                raise ExtensionError(msg)
            target = _linkml.text(cls, f"{ext.prefix}:applies_to")
            if target is None:
                continue
            if target not in TARGETS:
                msg = (
                    f"{ext.name}: class {name} declares applies_to "
                    f"{target!r}; expected one of {', '.join(TARGETS)}"
                )
                raise ExtensionError(msg)


def _check_vocabulary_collisions(found: list[Extension]) -> None:
    """Refuse an extension that redeclares something another one owns.

    The mechanical form of the design's central prohibition: extensions
    add, they never redefine. An extension redeclaring ``Additivity`` is not
    extending the vocabulary, it is forking it — and the fork would be
    invisible, because both schemas parse.
    """
    owners: dict[str, str] = {}
    for ext in found:
        if ext.profile is None:
            continue
        view = _linkml.schema(ext.profile)
        for kind, names in (
            ("enum", view.schema.enums),
            ("class", view.schema.classes),
        ):
            for name in names:
                key = f"{kind} {name}"
                if key in owners and owners[key] != ext.name:
                    msg = (
                        f"{ext.name} redeclares {key}, which belongs to "
                        f"{owners[key]}; extensions add, they never redefine"
                    )
                    raise ExtensionError(msg)
                owners[key] = ext.name


def _check_severity_defaults(found: list[Extension]) -> None:
    """Refuse two extensions stating different severities for one rule.

    Resolving this by load order would make the answer depend on which
    package happened to be discovered first — a difference between two
    machines that nothing in either repository explains.
    """
    claims: dict[str, tuple[str, Severity]] = {}
    for ext in found:
        for code, written in ext.severity_defaults.items():
            severity = Severity.parse(written, ext.name, code)
            prior = claims.get(code)
            if prior is not None and prior[1] != severity:
                msg = (
                    f"{prior[0]} wants {code} at {prior[1].value!r} and "
                    f"{ext.name} wants {severity.value!r}. Nothing here can "
                    f"adjudicate that — set it in {CONFIG_NAME}, which "
                    f"overrides both"
                )
                raise ExtensionError(msg)
            claims[code] = (ext.name, severity)
