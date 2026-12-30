"""Varda — star schemas as short YAML files.

A file per table, in the words of dimensional modeling: facts, dimensions,
grain, additivity, slowly changing dimensions. Rules check what the files say,
and generators make the DDL, the documentation and the rest from them.

Two public surfaces, for two audiences:

- :mod:`varda.api` is Varda as a library — load a model, check it, generate
  from it, write what was generated. The command line is a thin layer over
  it.
- :mod:`varda.ext` is what an extension is written against — the model a
  rule walks, the analysis Varda reads into it, and the types a rule and a
  generator are made of. An extension imports that module and nothing else.

Everything reachable from either is public and versioned.
"""

from __future__ import annotations

__version__ = "0.11.0"

from . import api
from .api import check, generate, load, write
from .ext import (
    Context,
    Extension,
    ExtensionError,
    Finding,
    Generator,
    Issue,
    Model,
    Options,
    Report,
    RuleError,
    RuleSet,
    Severity,
)
from .registry import Registry

__all__ = [
    "Context",
    "Extension",
    "ExtensionError",
    "Finding",
    "Generator",
    "Issue",
    "Model",
    "Options",
    "Registry",
    "Report",
    "RuleError",
    "RuleSet",
    "Severity",
    "__version__",
    "api",
    "check",
    "generate",
    "load",
    "write",
]
