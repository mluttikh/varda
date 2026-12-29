"""Reading and writing the YAML, with a line number for every value.

Three differences from PyYAML's own reading, all on purpose. Only ``true`` and
``false`` are booleans and a key is always text, so a country code ``NO``
stays Norway. A number knows how it was written, so a version ``1.10`` is no
``1.1`` where a text is wanted. And a mistake that YAML accepts silently, such
as a key written twice, is a problem with a line number instead of a value that
is gone.
"""

from __future__ import annotations

import functools
import pathlib
import re
import textwrap
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import yaml

#: Where a value is in a file: its keys from the top, list places as text.
Path = tuple[str, ...]

_WORDS = {"true": True, "false": False, "null": None, "~": None, "": None}
_QUOTED = frozenset({"'", '"', "|", ">"})
_INTEGER = re.compile(r"[-+]?\d+")
_NUMBER = re.compile(r"[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?")

#: What PyYAML says, and what to do about it.
_HINTS = (
    (
        "mapping values are not allowed",
        "there is a colon inside a text; put the text in quotes",
    ),
    (
        "found character '@'",
        "a text can't start with @; leave it out, or put the text in quotes",
    ),
    ("found character '\\t'", "use spaces to indent, not tabs"),
    (
        "could not find expected ':'",
        "a name here has no colon and a space after it",
    ),
    (
        "expected <block end>",
        "this line is indented differently from the ones above it",
    ),
    ("expected ',' or", "a bracket or brace is not closed"),
)


class _Written:
    """A number that is, as text, what somebody wrote."""

    written: str

    def __str__(self) -> str:
        return self.written


class WrittenInt(_Written, int):
    """A whole number that Python writes another way, such as ``+49``."""


class WrittenFloat(_Written, float):
    """A number that Python writes another way, such as ``1.10``."""


@dataclass(frozen=True)
class Problem:
    """Something wrong with what is written, and where."""

    path: Path
    message: str
    line: int = 0
    #: Fatal problems are errors; the rest are advice.
    severity: str = "error"
    #: The field that is not there, for a problem that something is missing.
    missing: str = ""


@dataclass
class Source:
    """One file as written: its data, and the line of everything in it."""

    path: pathlib.Path
    text: str
    data: dict[str, Any] = field(default_factory=dict)
    lines: dict[Path, int] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)

    def line(self, path: Path) -> int:
        """Find the line of a value, or of the nearest thing around it."""
        while path and path not in self.lines:
            path = path[:-1]
        return self.lines.get(path, 1)


#: How many texts to keep. More than a project has files: with fewer, reading
#: them in turn would find none of them.
KEPT = 8192


def read(path: pathlib.Path) -> Source:
    """Read one file."""
    return parse(path, path.read_text(encoding="utf-8"))


def parse(path: pathlib.Path, text: str) -> Source:
    """Read a file's text, keeping whatever is wrong with it as problems.

    The editor reads every file for each question of its page, and nearly all
    are as they were. So what a text says is kept, by the text itself: then a
    change made elsewhere is never missed. Each caller gets values of its own,
    as some are filled in further.
    """
    kept = _parsed(text)
    return Source(
        path, text, _copy(kept.data), dict(kept.lines), list(kept.problems)
    )


def _copy(value: Any) -> Any:
    """Copy names and lists; what they hold in the end never changes."""
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy(v) for v in value]
    return value


@functools.lru_cache(maxsize=KEPT)
def _parsed(text: str) -> Source:
    """Read a text, once. Nobody may change what this gives."""
    out = Source(pathlib.Path(), text)
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark
        said = str(exc.problem or exc)
        hint = next((h for found, h in _HINTS if found in said), said)
        line = mark.line + 1 if mark else 1
        out.problems.append(Problem((), f"this is not readable: {hint}", line))
        return out
    except yaml.YAMLError as exc:
        out.problems.append(Problem((), f"this is not readable: {exc}", 1))
        return out
    if node is None:
        return out
    built = _build(node, (), out)
    if isinstance(built, dict):
        out.data = built
    else:
        out.problems.append(
            Problem((), "this holds a value where names were expected", 1)
        )
    return out


def _build(node: yaml.Node, path: Path, out: Source) -> Any:
    """Turn one YAML node into plain values, noting its line."""
    out.lines.setdefault(path, node.start_mark.line + 1)
    if isinstance(node, yaml.MappingNode):
        return _mapping(node, path, out)
    if isinstance(node, yaml.SequenceNode):
        return [
            _build(item, (*path, str(i)), out)
            for i, item in enumerate(node.value)
        ]
    if isinstance(node, yaml.ScalarNode) and node.style in _QUOTED:
        return str(node.value).strip()
    return _scalar(str(node.value))


def _mapping(node: yaml.MappingNode, path: Path, out: Source) -> dict[str, Any]:
    built: dict[str, Any] = {}
    for key, value in node.value:
        name = str(key.value)
        line = key.start_mark.line + 1
        if name.endswith(")") and "(" not in name and not value.value:
            # `{type: decimal(18,2)}`: inside braces, YAML ends the value
            # at the comma, and `2)` becomes a name of its own.
            message = (
                "a type with a comma cannot be written inside { }; use a "
                "named type such as money, or give the type a line of its own"
            )
            out.problems.append(Problem(path, message, line))
            continue
        if node.flow_style and " " in name and not value.value:
            # `{help: One, two}`: the comma ends the text there too.
            message = (
                f'inside {{ }} a comma ends a text, and "{name}" was left '
                "over; put the whole text in quotes"
            )
            out.problems.append(Problem(path, message, line))
            continue
        if name in built:
            message = f"{name} is written twice; only one of them would count"
            out.problems.append(Problem((*path, name), message, line))
            continue
        out.lines[*path, name] = line
        built[name] = _build(value, (*path, name), out)
    return built


def _scalar(text: str) -> Any:
    if text in _WORDS:
        return _WORDS[text]
    if _INTEGER.fullmatch(text) and not re.match(r"[-+]?0\d", text):
        return _as_written(int(text), WrittenInt, text)
    if _NUMBER.fullmatch(text) and not re.match(r"[-+]?0\d", text):
        return _as_written(float(text), WrittenFloat, text)
    return text


def _as_written(
    value: float, kind: type[WrittenInt | WrittenFloat], text: str
) -> float:
    """Keep the text of a number, if Python would write it another way."""
    if str(value) == text:
        return value
    out = kind(value)
    out.written = text
    return out


def as_text(value: Any) -> str:
    """Give a value as the text it was written as."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

#: The width a line is kept to where there is a choice.
WIDTH = 80
#: A text longer than this is easier to read on a line of its own.
LONG = 60
#: Sections whose entries each start a line, however few there are.
SECTIONS = frozenset(
    {"dimensions", "degenerate_dimensions", "attributes", "measures"}
    | {"values", "hierarchies", "requirements"}
)
_DATE = re.compile(r"\d{4}-\d\d-\d\d")


def write(data: Mapping[str, Any], header: str = "") -> str:
    """Write a file in the one layout every file has.

    One layout, so a change made in the editor and one made by hand differ
    only in what changed. Read back and compared before it is returned,
    because this replaces what somebody wrote.
    """
    lines = [header.rstrip()] if header.strip() else []
    lines += block(data, 0)
    text = "\n".join(lines) + "\n"
    if normal(parse(pathlib.Path(), text).data) != normal(data):
        msg = "the file could not be written without changing what it says"
        raise ValueError(msg)
    return text


def normal(value: Any) -> Any:
    """Bring a value to what reading it back gives, for a comparison."""
    if isinstance(value, Mapping):
        return {str(k): normal(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [normal(v) for v in value]
    if isinstance(value, str):
        return " ".join(value.split())
    return value


def put(text: str, path: Path, value: str) -> str:
    """Put one word in place of another; leave everything around it."""
    return edit(text, {path: value})


def edit(
    text: str,
    values: Mapping[Path, str],
    keys: Mapping[Path, str] | None = None,
) -> str:
    """Put other words in many places at once; leave everything around them.

    ``values`` are what stands after a colon or in a list, and ``keys`` what
    stands before one, each by its path in the text as it is.
    """
    top: yaml.Node | None = yaml.compose(text, Loader=yaml.SafeLoader)
    # By where it starts, so a place two paths lead to is written once.
    spans: dict[int, tuple[int, str]] = {}
    for found, place in ((values, 1), (keys or {}, 0)):
        for path, value in found.items():
            node = _pair(top, path)[place]
            if not isinstance(node, yaml.ScalarNode):
                msg = f"there is no {'.'.join(path)} to change"
                raise ValueError(msg)
            spans[node.start_mark.index] = (node.end_mark.index, _inline(value))
    for start in sorted(spans, reverse=True):
        end, new = spans[start]
        text = f"{text[:start]}{new}{text[end:]}"
    return text


def _pair(
    node: yaml.Node | None, path: Path
) -> tuple[yaml.Node | None, yaml.Node | None]:
    """Find what is at a path: its key, when it has one, and its value."""
    key: yaml.Node | None = None
    for step in path:
        pairs: list[tuple[yaml.Node | None, yaml.Node]] = []
        if isinstance(node, yaml.MappingNode):
            pairs = [(k, v) for k, v in node.value if str(k.value) == step]
        elif isinstance(node, yaml.SequenceNode) and step.isdecimal():
            pairs = [(None, v) for v in node.value[int(step) :][:1]]
        key, node = pairs[0] if pairs else (None, None)
    return key, node


def titled(text: str, path: Path, title: str, short: str) -> str:
    """Give a named entry a title, in the form the entry is written in.

    ``short`` is what a short form stands for: ``order: code`` becomes
    ``order: {title: Order no., type: code}``.
    """
    top: yaml.Node | None = yaml.compose(text, Loader=yaml.SafeLoader)
    if _pair(top, (*path, "title"))[1] is not None:
        return put(text, (*path, "title"), title)
    node = _pair(top, path)[1]
    new = f"title: {_inline(title)}"
    if isinstance(node, yaml.MappingNode):
        start = node.start_mark.index
        if node.flow_style:
            new = f"{new}, " if node.value else new
            return f"{text[: start + 1]}{new}{text[start + 1 :]}"
        indent = " " * node.start_mark.column
        return f"{text[:start]}{new}\n{indent}{text[start:]}"
    if not isinstance(node, yaml.ScalarNode):
        msg = f"there is no {'.'.join(path)} to change"
        raise ValueError(msg)
    start, end = node.start_mark.index, node.end_mark.index
    said = f", {short}: {_inline(str(node.value))}" if node.value else ""
    gap = "" if text[:start].endswith((" ", "\n")) else " "
    return f"{text[:start]}{gap}{{{new}{said}}}{text[end:]}"


def header_of(text: str) -> str:
    """Read the comment a file opens with, which writing keeps."""
    lines: list[str] = []
    for line in text.splitlines():
        if not line.startswith("#") and line.strip():
            break
        lines.append(line)
    return "\n".join(lines).strip("\n")


def block(data: Mapping[str, Any], depth: int) -> list[str]:
    """Write names and values, a line or a few for each, in the one layout."""
    pad = "  " * depth
    out: list[str] = []
    for key, value in data.items():
        name = f"{pad}{_text(str(key))}:"
        flat = _flat(value)
        if depth == 0 and key in SECTIONS and value:
            flat = None
        fits = flat is not None and len(name) + len(flat) + 1 <= WIDTH
        if flat is not None and (fits or value is None):
            out.append(f"{name} {flat}".rstrip())
        elif isinstance(value, Mapping):
            out += [name, *block(value, depth + 1)]
        elif isinstance(value, (list, tuple)):
            out.append(name)
            for item in value:
                out += list_item(item, depth + 1)
        else:
            folded = textwrap.wrap(
                " ".join(str(value).split()),
                WIDTH - len(pad) - 2,
                # An address split over two lines is no address any more.
                break_long_words=False,
                break_on_hyphens=False,
            )
            out += [f"{name} >-", *(f"{pad}  {line}" for line in folded)]
    return out


def list_item(value: Any, depth: int) -> list[str]:
    """Write one item of a list, over several lines when it is long."""
    pad = "  " * depth
    flat = _flat(value, small=False) or ""
    if not isinstance(value, Mapping) or len(pad) + 2 + len(flat) <= WIDTH:
        return [f"{pad}- {flat}".rstrip()]
    first, *rest = block(value, depth + 1)
    return [f"{pad}- {first.strip()}", *rest]


def _flat(value: Any, *, small: bool = True) -> str | None:
    """Write a value on one line, or say that it needs a block.

    A mapping goes on one line only when it is small and nothing in it has
    a comma, which would end the value early.
    """
    if isinstance(value, Mapping):
        nested = any(isinstance(v, Mapping) for v in value.values())
        parts = [f"{_text(str(k))}: {_inline(v)}" for k, v in value.items()]
        long = any(isinstance(v, str) and len(v) > LONG for v in value.values())
        comma = any(re.search(r"\(\w*,", p) for p in parts)
        if small and (nested or long or comma):
            return None
        return "{" + ", ".join(parts) + "}"
    if isinstance(value, (list, tuple)):
        if any(isinstance(v, Mapping) for v in value):
            return None if value else "[]"
        return "[" + ", ".join(_inline(v) for v in value) + "]"
    if small and isinstance(value, str) and "\n" in value:
        return None
    return _text(value)


def _inline(value: Any) -> str:
    if isinstance(value, str) and re.search(r"[,\[\]{}]", value):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    found = _flat(value, small=False)
    return "" if found is None else found


def _text(value: Any) -> str:
    """Write one scalar, quoted where any YAML reader could misread it."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and not isinstance(value, _Written):
        # In full: `1e-06` is a word to some readers of YAML.
        return format(Decimal(repr(value)), "f")
    if not isinstance(value, str) or _DATE.fullmatch(value):
        return str(value)
    text = " ".join(value.split())
    if _scalar(text) != text:
        return f"'{text}'"  # a number or a flag, but for the quotes
    plain = yaml.safe_dump(text, width=10**9, allow_unicode=True).strip()
    return plain.removesuffix("\n...").removesuffix("...").strip()
