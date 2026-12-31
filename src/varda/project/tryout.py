"""What a choice does, said with a table's own words and example rows.

Three choices go wrong without anybody noticing: the grain, the SCD type and
the additivity of a measure. The form shows what each does, under its help.
Nothing here judges. Whether a sum means something is known to whoever knows
the data, so the form shows one and asks.

This reads one table file and the code lists, never a database.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from decimal import Decimal, InvalidOperation
from itertools import combinations
from typing import TYPE_CHECKING, Any

from . import fields, words

if TYPE_CHECKING:
    from varda.snapshot import Enumeration, Model

#: What a measure says when no example row gives it a number.
USUAL = Decimal(100)
#: How many columns a sentence can name and still be read.
MOST = 3
#: The day the change happens on, and when the first version began.
BEGAN, CHANGED = "2026-01-01", "2026-06-01"


def tried(model: Model, data: Mapping[str, Any]) -> dict[str, Any]:
    """Say what the choices in a table file do, by the path of their field."""
    kind = fields.kind_of(data)
    if kind is None:
        return {}
    if kind == "dimension":
        return {"scd_type": _change(model, data)}
    found = dict(_sums(data))
    grain = _grain(data)
    return {"grain_columns": grain, **found} if grain else found


def _entries(data: Mapping[str, Any], section: str) -> dict[str, Any]:
    """List what a section holds, each with its details in the long form."""
    found = data.get(section)
    if not isinstance(found, Mapping):
        return {}
    # A target or a type alone is the short form.
    short = "to" if section == "dimensions" else "type"
    return {
        str(name): details if isinstance(details, Mapping) else {short: details}
        for name, details in found.items()
        if name
    }


def _examples(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    found = data.get("examples")
    rows = found if isinstance(found, list) else []
    return [row for row in rows if isinstance(row, Mapping)]


def _listed(value: Any) -> list[str]:
    if value in (None, ""):
        return []
    return list(map(str, value if isinstance(value, list) else [value]))


def _called(name: str, details: Mapping[str, Any]) -> str:
    return str(details.get("title") or words.spoken(name))


def _inside(text: str) -> str:
    """Write a title as it is in the middle of a sentence."""
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


# --- the grain -------------------------------------------------------------


def _grain(data: Mapping[str, Any]) -> dict[str, str]:
    """Say which rows can't both exist, with the grain columns chosen now."""
    known = {
        **_entries(data, "dimensions"),
        **_entries(data, "degenerate_dimensions"),
        **_entries(data, "attributes"),
    }
    chosen = [n for n in _listed(data.get("grain_columns")) if n in known]
    if not chosen:
        return {}
    called = {name: _called(name, known[name]) for name in known}
    same = words.listed([called[n] for n in chosen])
    rest = [called[n] for n in known if n not in chosen]
    out = {"say": f"Two rows with the same {same} can't both exist."}
    if rest:
        few = words.listed(rest[:MOST], "or")
        others = "other columns, such as " if len(rest) > MOST else ""
        out["so"] = (
            f"So there can't be two rows that differ only in {others}{few}."
        )
    rows = [
        (i, [str(row[n]) for n in chosen])
        for i, row in enumerate(_examples(data), 1)
        if all(row.get(n) is not None for n in chosen)
    ]
    for (i, one), (j, other) in combinations(rows, 2):
        if one == other:
            out["rows"] = (
                f"Your example rows {i} and {j} are then the same row."
            )
            break
    return out


# --- the additivity of a measure -------------------------------------------


def _sums(data: Mapping[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Take two equal rows for each measure, and what they may differ in."""
    links = _entries(data, "dimensions")
    usual = {str(d.get("to")) for d in links.values() if "joins_on" not in d}
    over = {
        role: _called(role, details)
        for role, details in links.items()
        # The same member again, by the key all its versions share.
        if "joins_on" not in details or str(details.get("to")) not in usual
    }
    if not over:
        return
    every = over
    own = _entries(data, fields.columns_in(data))
    for name, details in _entries(data, "measures").items():
        number = _number(data, name)
        unit = _unit(details.get("unit"))
        # Two rows in different currencies never have a right total, so the
        # question is about two in the same one.
        # And neither do two rows that hold different things.
        same = [
            *fields.means_from(details.get("means")),
            fields.unit_from(details.get("unit")),
        ]
        same = [name for name in dict.fromkeys(same) if name]
        over = {role: t for role, t in every.items() if role not in same}
        if not over:
            continue
        alike = ""
        if same:
            called = [
                _inside(_called(n, links.get(n) or own.get(n) or {}))
                for n in same
            ]
            alike = f" with the same {words.listed(called)}"
        said = str(
            details.get("additivity") or data.get("default_additivity") or ""
        )
        yield (
            f"measures.{name}.additivity",
            {
                "say": f"Take two rows{alike} that both say {number:f}{unit}.",
                "ask": (
                    f"Is {number * 2:f}{unit} the right total when they "
                    "differ only in their:"
                ),
                "over": [[role, title] for role, title in over.items()],
                "now": _answers(said, over, details.get("not_additive_over")),
            },
        )


def _answers(said: str, over: Mapping[str, str], never: Any) -> dict[str, bool]:
    """Read the additivity there is as an answer for each dimension."""
    if said == "semi_additive":
        apart = [role for role in _listed(never) if role in over]
        return {role: role not in apart for role in over} if apart else {}
    if said in {"additive", "non_additive"}:
        return dict.fromkeys(over, said == "additive")
    return {}


def _number(data: Mapping[str, Any], name: str) -> Decimal:
    """Take the number of the first example row that has one."""
    for row in _examples(data):
        value = row.get(name)
        if value is None or isinstance(value, bool):
            continue
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            continue
        if number and number.is_finite():
            return number
    return USUAL


def _unit(unit: Any) -> str:
    if isinstance(unit, Mapping):
        unit = unit.get("symbol") or unit.get("ucum_code")
    return f" {unit}" if unit else ""


# --- the SCD type ----------------------------------------------------------


def _change(model: Model, data: Mapping[str, Any]) -> dict[str, Any]:
    """Follow one change, under each SCD type."""
    own = _coded(model, data)
    if own is None:
        say = "Say that a customer moves from Utrecht to Delft on 1 June."
        columns, key = ["Customer", "City"], ["1001"]
        old, new = "Utrecht", "Delft"
    else:
        name, listed, old = own
        new = next(v.text for v in listed.values if v.text != old)
        title = _called(name, _entries(data, "attributes")[name])
        keys = _key(data)
        key = list(keys.values())
        columns = [*keys, title]
        whose = words.listed(key) or (
            f"one {_inside(_called(str(data['dimension']), data))}"
        )
        say = (
            f"Say that the {_inside(title)} of {whose} changes from "
            f"{_code(listed, old)} to {_code(listed, new)} on 1 June."
        )
    versions = _versions(data)
    return {
        "say": say,
        "columns": columns,
        "cases": {
            "0": {
                "rows": [[*key, old]],
                "so": f"A fact from May shows {old}, and so does one from "
                "July. The change is ignored.",
            },
            "1": {
                "rows": [[*key, new]],
                "so": f"A fact from July shows {new}, and now one from May "
                "does too.",
            },
            "2": {
                "columns": list(versions),
                "rows": [
                    [*key, value, *(pair[i] for pair in versions.values())]
                    for i, value in enumerate((old, new))
                ],
                "so": f"A fact from May still shows {old}, and one from July "
                f"shows {new}.",
            },
        },
    }


def _coded(
    model: Model, data: Mapping[str, Any]
) -> tuple[str, Enumeration, str] | None:
    """Find an attribute with a code list, which can change believably.

    A key should not change, and two values of any other attribute belong to
    two members: one carrier does not take the name of another.
    """
    keys = set(_listed(data.get("natural_key")))
    for key in _entries(data, "alternate_keys").values():
        keys |= set(_listed(key.get("columns")))
    first = next(iter(_examples(data)), {})
    for name, details in _entries(data, "attributes").items():
        listed = model.enum(str(details.get("type")))
        if name in keys or "previous_of" in details or listed is None:
            continue
        codes = [v.text for v in listed.values]
        if len(codes) > 1:
            now = str(first.get(name))
            return name, listed, now if now in codes else codes[0]
    return None


def _key(data: Mapping[str, Any]) -> dict[str, str]:
    """Read the natural key of the first example row, if it has all of it."""
    known = _entries(data, "attributes")
    names = _listed(data.get("natural_key"))
    first = next(iter(_examples(data)), {})
    if any(first.get(name) is None for name in names):
        return {}
    return {_called(n, known.get(n, {})): str(first[n]) for n in names}


def _code(listed: Enumeration, code: str) -> str:
    """Write a code with what it stands for."""
    title = next(v.title for v in listed.values if v.text == code)
    return f"{code} ({title})" if title and title != code else code


def _versions(data: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """Fill the version columns of the old row and of the new one."""
    held = {
        "valid_from": (BEGAN, CHANGED),
        "valid_to": (CHANGED, ""),
        "is_current": ("no", "yes"),
        "version_number": ("1", "2"),
    }
    chosen = _listed(data.get("version_columns"))
    return {
        words.spoken(name): held[name]
        for name in chosen or fields.VERSION_COLUMNS[:3]
        if name in held
    }
