"""Writing a change into a file somebody wrote, and nothing else.

The form and ``varda bind`` know what a file should say, not how it was laid
out. Whatever says the same as before keeps its own lines here, with the
comments above and beside it, so a change in one column is one line in a diff.
Only what is new or different is written in the layout of :mod:`.source`.
"""

from __future__ import annotations

import pathlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

import yaml

from . import source

#: Where the order of the names is the order of the columns, or of the codes.
#: Elsewhere it says nothing, so the one the file has is kept.
ORDERED = frozenset(
    {"dimensions", "degenerate_dimensions", "attributes", "measures"}
    | {"values", "hierarchies"}
)
_EMPTY = re.compile(r"\s*(#|$)")
_QUOTED = re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:''|[^'])*'")
_COMMENT = re.compile(r"(?:^|\s)(#.*)$")


def update(text: str, data: Mapping[str, Any]) -> str:
    """Make a file say ``data``, and leave the lines alone that already do.

    Read back before it is returned. A file laid out in a way that cannot be
    changed line by line is written anew, with the comment it opens with.
    """
    before = source.parse(pathlib.Path(), text)
    if not before.problems and before.data:
        lines = text.splitlines()
        top = yaml.compose(text, Loader=yaml.SafeLoader)
        if isinstance(top, yaml.MappingNode) and not top.flow_style:
            merged = _Merge(lines).mapping(
                top, before.data, data, (), (0, len(lines))
            )
            new = "\n".join(merged).rstrip() + "\n"
            after = source.parse(pathlib.Path(), new)
            if not after.problems and _same(after.data, data, ()):
                return new
    return source.write(data, source.header_of(text))


def replace(text: str, key: str, value: Any, after: str | None = None) -> str:
    """Give a file another value for one name, or take the name away.

    A name that was not there comes last with an empty line above it, or
    right after the one called ``after``; ``""`` is before all of them.
    """
    before = source.parse(pathlib.Path(), text)
    if key in before.data or not value or after is not None:
        data = dict(before.data)
        data.pop(key, None)
        names = list(data)
        at = names.index(after) + 1 if after in data else 0
        if key in before.data:
            at = list(before.data).index(key)
        if value:
            names.insert(at, key)
        return update(text, {n: value if n == key else data[n] for n in names})
    lines = [text.rstrip(), "", *source.block({key: value}, 0)]
    new = "\n".join(lines).lstrip("\n") + "\n"
    wanted = {**before.data, key: value}
    if source.normal(source.parse(pathlib.Path(), new).data) != source.normal(
        wanted
    ):
        msg = f"{key} could not be written without changing the rest"
        raise ValueError(msg)
    return new


def _same(one: Any, other: Any, path: source.Path) -> bool:
    """Say whether two values are the same, in order where that counts."""
    if source.normal(one) != source.normal(other):
        return False
    if not isinstance(one, Mapping):
        return True
    if path and path[-1] in ORDERED and len(path) == 1:
        return [str(k) for k in one] == [str(k) for k in other]
    return bool(path) or all(
        _same(value, other[key], (key,)) for key, value in one.items()
    )


def _as_it_was(old: Any, new: Any) -> Any:
    """Take the numbers that did not change from the file.

    The form knows ``1.10`` as 1.1, and what is beside it may have changed.
    """
    if isinstance(old, Mapping) and isinstance(new, Mapping):
        return {k: _as_it_was(old.get(str(k)), v) for k, v in new.items()}
    if isinstance(old, list) and isinstance(new, list):
        return [
            next((o for o in old if _number(o) and _number(v) and o == v), v)
            for v in new
        ]
    return old if _number(old) and _number(new) and old == new else new


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass
class _Entry:
    """One name or list item in the file, with the lines that are its own."""

    #: The comments and empty lines above it.
    lead: list[str]
    #: Its own lines, from its name to the last line of its value.
    body: list[str]
    node: yaml.Node
    start: int
    end: int


class _Merge:
    def __init__(self, lines: list[str]) -> None:
        self.lines = lines

    def mapping(
        self,
        node: yaml.MappingNode,
        old: Mapping[str, Any],
        new: Mapping[str, Any],
        path: source.Path,
        span: tuple[int, int],
    ) -> list[str]:
        """Write a block of names, in place of the lines of a span."""
        starts = [k.start_mark.line for k, _ in node.value]
        found, head, tail = self._entries(
            starts, [v for _, v in node.value], span, top=not path
        )
        entries = dict(
            zip((str(k.value) for k, _ in node.value), found, strict=True)
        )
        new = {str(k): v for k, v in new.items()}
        column = node.start_mark.column
        out = head
        for name in _order(list(entries), list(new), path):
            entry = entries.get(name)
            if name not in new:
                out += _above(entry.lead) if entry else []
            elif entry is None:
                out += _padded(
                    source.block({name: new[name]}, column // 2), column
                )
            else:
                at = (*path, name)
                out += entry.lead
                out += self._changed(
                    entry, old[name], {name: new[name]}, at, column
                )
        return out + tail

    def _changed(
        self,
        entry: _Entry,
        old: Any,
        named: Mapping[str, Any],
        path: source.Path,
        column: int,
    ) -> list[str]:
        """Write one name and its value, in place of the lines it has."""
        ((_, new),) = named.items()
        if _same(old, new, path):
            return entry.body
        new = _as_it_was(old, new)
        named = dict.fromkeys(named, new)
        node = entry.node
        inside = node.start_mark.line
        own_lines = (
            isinstance(node, yaml.CollectionNode)
            and not node.flow_style
            and inside > entry.start
            and new
        )
        if own_lines:
            span = (entry.start + 1, entry.end)
            first = entry.body[:1]
            if isinstance(node, yaml.MappingNode) and isinstance(new, Mapping):
                return first + self.mapping(node, old, new, path, span)
            if isinstance(node, yaml.SequenceNode) and isinstance(new, list):
                return first + self._sequence(node, old, new, span)
        return _rewritten(
            entry, _padded(source.block(named, column // 2), column), column
        )

    def _sequence(
        self,
        node: yaml.SequenceNode,
        old: Sequence[Any],
        new: Sequence[Any],
        span: tuple[int, int],
    ) -> list[str]:
        """Write a list with an item to a line; an item is known by itself."""
        column = node.start_mark.column
        starts = [item.start_mark.line for item in node.value]
        entries, head, tail = self._entries(starts, node.value, span)
        was = [repr(source.normal(v)) for v in old]
        now = [repr(source.normal(v)) for v in new]
        out = head
        match = SequenceMatcher(None, was, now, autojunk=False)
        for how, i, j, a, b in match.get_opcodes():
            if how == "equal":
                for entry in entries[i:j]:
                    out += entry.lead + entry.body
                continue
            for n, value in enumerate(new[a:b]):
                lines = _padded(source.list_item(value, column // 2), column)
                if i + n < j:
                    entry = entries[i + n]
                    out += entry.lead + _rewritten(entry, lines, column)
                else:
                    out += lines
            for entry in entries[i + (b - a) : j]:
                out += _above(entry.lead)
        return out + tail

    def _entries(
        self,
        starts: list[int],
        nodes: list[yaml.Node],
        span: tuple[int, int],
        *,
        top: bool = False,
    ) -> tuple[list[_Entry], list[str], list[str]]:
        """Share out the lines: to each entry its own, and what is left.

        What stands before the first name of a file is about the file, and
        what stands after the last one belongs to no name.
        """
        found: list[_Entry] = []
        above, high = span
        for i, (start, node) in enumerate(zip(starts, nodes, strict=True)):
            stop = starts[i + 1] if i + 1 < len(starts) else high
            end = self._end(start, stop, node)
            found.append(
                _Entry(
                    self.lines[above:start],
                    self.lines[start:end],
                    node,
                    start,
                    end,
                )
            )
            above = end
        head: list[str] = []
        if top and found:
            head, found[0].lead = found[0].lead, []
        return found, head, self.lines[above:high]

    def _end(self, start: int, stop: int, node: yaml.Node) -> int:
        """Find the line after an entry's last, before what is said of the next.

        A comment that is indented further than the name is inside the entry,
        unless there is no inside.
        """
        column = _indent(self.lines[start])
        inside = isinstance(node, yaml.CollectionNode) and not node.flow_style
        end = stop
        while end > start + 1 and _EMPTY.match(self.lines[end - 1]):
            line = self.lines[end - 1]
            literal = isinstance(node, yaml.ScalarNode) and node.style in {
                "|",
                ">",
            }
            if line.strip() and _indent(line) > column and (inside or literal):
                break
            end -= 1
        return end


def _order(old: list[str], new: list[str], path: source.Path) -> list[str]:
    """Put the names in order, those that go still among them.

    A new name comes after the one it follows in what is wanted.
    """
    if len(path) == 1 and path[0] in ORDERED:
        base, others = list(new), old
    else:
        base, others = list(old), new
    for i, name in enumerate(others):
        if name not in base:
            before = [n for n in others[:i] if n in base]
            base.insert(base.index(before[-1]) + 1 if before else 0, name)
    return base


def _above(lead: list[str]) -> list[str]:
    """Keep what stood above an entry that goes, if it wasn't about it.

    A comment right above a name is about that name. One with an empty line
    after it is about what follows as a whole.
    """
    gaps = [i for i, line in enumerate(lead) if not line.strip()]
    kept = lead[: gaps[-1]] if gaps else []
    return kept if any(line.strip() for line in kept) else []


def _rewritten(entry: _Entry, lines: list[str], column: int) -> list[str]:
    """Put new lines in place of an entry's own, and keep its comments."""
    beside = ""
    above: list[str] = []
    literal = isinstance(entry.node, yaml.ScalarNode) and entry.node.style in {
        "|",
        ">",
    }
    for i, line in enumerate(entry.body[:1] if literal else entry.body):
        found = _COMMENT.search(_QUOTED.sub(lambda m: "_" * len(m[0]), line))
        if found is None:
            continue
        said = line[found.start(1) :]
        if i == 0:
            beside = f"  {said}"
        else:
            above.append(f"{' ' * column}{said}")
    return [*above, f"{lines[0]}{beside}", *lines[1:]]


def _padded(lines: list[str], column: int) -> list[str]:
    """Indent lines written for an even column to the one there is."""
    return [f"{' ' * (column % 2)}{line}" for line in lines]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())
