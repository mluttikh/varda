"""Table files: varda's own format, one short YAML file per table.

A prototype beside the LinkML path, which it does not change. A project is a
folder with a ``varda.yaml``; everything after reading it is the engine that
LinkML models already use::

    varda.yaml      name, named types, defaults, pinned vocabulary
    tables/         one file per table
    fields/         metadata of your own, declared once
    codes/          code lists

:mod:`~varda.project.source` reads YAML and remembers where each value was
written, :mod:`~varda.project.fields` knows which fields there are and checks
them, :mod:`~varda.project.reader` builds the :class:`~varda.snapshot.Model`,
and the rest are surfaces over it: a JSON Schema, a site, an editor, and the
owners GitHub asks for a review (:mod:`~varda.project.codeowners`).
"""

from __future__ import annotations

from .checks import reword
from .reader import Project, is_project, load

__all__ = ["Project", "is_project", "load", "reword"]
