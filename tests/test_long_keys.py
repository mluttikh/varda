"""A key of many columns, in a module that is formatted already."""

from __future__ import annotations

import runpy
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from varda import api, gen_sqlalchemy

if TYPE_CHECKING:
    import pathlib


@pytest.mark.parametrize("width", range(3, 24))
def test_a_unique_constraint_is_broken_as_the_formatter_does(
    tmp_path: pathlib.Path, width: int
) -> None:
    """On one line, on a line of its own, and one name a line."""
    names = [f"{letter * width}_{i}" for i, letter in enumerate("abcd")]
    columns = "".join(f"  {name}: text(9)\n" for name in names)
    (tmp_path / "tables").mkdir()
    for file, text in {
        "varda.yaml": "name: mart\n",
        "tables/lot.yaml": "dimension: Lot\ndescription: A lot.\n"
        f"scd_type: 1\nnatural_key: [{', '.join(names)}]\n"
        f"attributes:\n{columns}",
    }.items():
        (tmp_path / file).write_text(text, encoding="utf-8")
    source = gen_sqlalchemy.generate(api.load(tmp_path))
    written = tmp_path / "made.py"
    written.write_text(source, encoding="utf-8")
    table = runpy.run_path(str(written))["dim_lot"]
    [found] = [
        [c.name for c in key.columns]
        for key in table.constraints
        if type(key).__name__ == "UniqueConstraint"
    ]
    assert found == names
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not on PATH")
    # S603: a resolved executable, literals, and a path of pytest's.
    run = subprocess.run(  # noqa: S603
        [ruff, "format", "--check", "--line-length", "80", str(written)],
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
