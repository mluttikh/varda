"""What the metadata around a table and a column may be.

Varda's own fields are part of the format, in ``project/core.yaml``. This is
what the others add: the groups an extension declares, and those in a
project's own ``fields/`` folder. Built once, from one extension set, and
never changed.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, get_args

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from .ext import Extension
    from .project.fields import Field, Group

#: What a group of fields may be on.
Target = Literal["table", "column"]
TARGETS: tuple[Target, ...] = get_args(Target)


class Vocabulary:
    """Every group of fields there is, and every field in each.

    A field's tag is its group's name and its own, as in
    ``acme:cost_center``, which is how an element's annotations name it.
    """

    def __init__(
        self, extensions: Iterable[Extension], groups: Iterable[Group] = ()
    ) -> None:
        """Read every extension's field file, once."""
        # Imported here: reading table files needs the extension interface.
        from .project import fields  # noqa: PLC0415

        found = {g.name: g for g in groups}
        found |= {
            ext.prefix: fields.given(ext)
            for ext in extensions
            if ext.fields is not None
        }
        #: Each group by its name, a project's own first.
        self.groups: Mapping[str, Group] = MappingProxyType(found)

    def declared(self, target: Target) -> frozenset[str]:
        """Every tag a ``target`` may have."""
        return frozenset(
            f"{name}:{field}"
            for name, group in self.groups.items()
            for field in getattr(group, target)
        )

    def field(self, target: Target, tag: str) -> Field | None:
        """Look up what is declared about one tag."""
        name, _, field = tag.partition(":")
        group = self.groups.get(name)
        if group is None:
            return None
        found: Field | None = getattr(group, target).get(field)
        return found
