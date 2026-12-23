"""The ``varda.toml`` beside a LinkML model, as far as converting needs it.

Its settings are ``varda.yaml``'s now, so what is read here is only passed
on, but for what a model cannot be read without: the import map, and the
profiles that say what an extension's annotations are.
"""

from __future__ import annotations

import importlib.util
import pathlib
import tomllib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from varda import bind
from varda.ext import ExtensionError
from varda.registry import Config, Registry, installed

from . import read

if TYPE_CHECKING:
    from collections.abc import Mapping

    from varda.snapshot import Model

CONFIG_NAME = "varda.toml"

#: What `imports: - varda` resolves to: the one type LinkML has no name for.
TYPES = pathlib.Path(__file__).parent / "types.yaml"

#: How ``[importmap]`` names a schema inside an installed package.
PACKAGED = "pkg:"


@dataclass(frozen=True)
class Settings:
    """What a ``varda.toml`` says, or nothing where there is none."""

    path: pathlib.Path | None = None
    data: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def near(cls, model: str | pathlib.Path) -> Settings:
        """Read the nearest ``varda.toml`` above a model."""
        here = pathlib.Path(model).resolve().parent
        for folder in (here, *here.parents):
            path = folder / CONFIG_NAME
            if path.is_file():
                with path.open("rb") as handle:
                    return cls(path, tomllib.load(handle))
        return cls()

    @property
    def root(self) -> pathlib.Path:
        """The folder its paths start from."""
        return self.path.parent if self.path else pathlib.Path()

    @property
    def profiles(self) -> dict[str, pathlib.Path]:
        """Each profile ``[[extension]]`` names, by the extension's prefix."""
        return {
            str(e["prefix"]): self.root / str(e["profile"])
            for e in self.data.get("extension", [])
            if "prefix" in e and "profile" in e
        }

    @property
    def importmap(self) -> dict[str, str]:
        """Where a schema is that the model imports by name."""
        out = {"varda": str(TYPES.with_suffix(""))}
        for name, value in dict(self.data.get("importmap") or {}).items():
            out[str(name)] = str(self._schema(str(name), str(value)))
        return out

    def _schema(self, name: str, value: str) -> pathlib.Path:
        """Find one schema of ``[importmap]``, without its suffix."""
        stem = value.removesuffix(".yaml")
        folders = [self.root]
        if stem.startswith(PACKAGED):
            package, _, stem = stem[len(PACKAGED) :].partition("/")
            try:
                spec = importlib.util.find_spec(package)
            except (ImportError, ValueError):
                spec = None
            held = spec.submodule_search_locations if spec else None
            folders = [pathlib.Path(p) for p in held or ()]
        for folder in folders:
            if (folder / f"{stem}.yaml").is_file():
                return (folder / stem).resolve()
        msg = f"{self.path}: importmap names {name} = {value!r}, not found"
        raise ExtensionError(msg)

    @property
    def bind(self) -> bind.Settings | None:
        """What ``[bind]`` pins, without the parts only LinkML needed."""
        if not self.data.get("bind"):
            return None
        said = {
            k: v
            for k, v in dict(self.data.get("bind") or {}).items()
            if k in bind.BIND_KEYS
        }
        return bind.Settings.read(Config(self.path, {"bind": said}))

    def model(self, path: str | pathlib.Path) -> Model:
        """Read the model these settings are for."""
        config = Config(
            self.path,
            {k: v for k, v in self.data.items() if k == "extensions"},
        )
        return read.read(path, Registry.of(*installed(config)), self.importmap)
