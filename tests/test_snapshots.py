"""An accumulating snapshot can be about nothing but its dates."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from varda import api

if TYPE_CHECKING:
    import pathlib

DATE = """\
dimension: Date
description: A day.
scd_type: 0
natural_key: day
attributes: {day: date}
"""
BUYER = """\
dimension: Buyer
description: Who buys.
scd_type: 1
natural_key: number
attributes: {number: text(20)}
"""
TENDER = """\
fact: Tender
description: A tender, from publication to award.
fact_type: %s
grain: one row per tender
grain_columns: [number]
dimensions: %s
degenerate_dimensions: {number: text(20)}
"""
DATES = "{published: Date, awarded: {to: Date, required: false}, buyer: Buyer}"


def found(root: pathlib.Path, fact_type: str, dimensions: str) -> list[str]:
    (root / "tables").mkdir()
    for file, text in {
        "varda.yaml": "name: mart\n",
        "tables/date.yaml": DATE,
        "tables/buyer.yaml": BUYER,
        "tables/tender.yaml": TENDER % (fact_type, dimensions),
    }.items():
        (root / file).write_text(text, encoding="utf-8")
    return [i.code for i in api.check(api.load(root)).issues]


@pytest.mark.parametrize(
    ("fact_type", "dimensions", "expected"),
    [
        ("accumulating_snapshot", DATES, []),
        # Without a date there is no step, so perhaps something is forgotten.
        ("accumulating_snapshot", "{buyer: Buyer}", ["V706"]),
        ("transaction", "{published: Date}", ["V706"]),
        ("periodic_snapshot", "{published: Date}", ["V706"]),
        ("factless", "{published: Date}", []),
    ],
)
def test_who_has_to_say_there_are_no_measures(
    tmp_path: pathlib.Path,
    fact_type: str,
    dimensions: str,
    expected: list[str],
) -> None:
    assert found(tmp_path, fact_type, dimensions) == expected
