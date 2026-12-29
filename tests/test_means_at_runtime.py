"""What a table, a column and a code mean, in the SQLAlchemy module."""

from __future__ import annotations

import json
import pathlib
import runpy
import shutil
import subprocess
from typing import Any

import pytest

from varda import api, gen_bindings, gen_sqlalchemy
from varda.ext import Options

LOGISTICS = pathlib.Path(__file__).parents[1] / "examples" / "logistics"
CODES = """\
codes: Mode
description: How it goes.
values:
  SEA: {title: Sea, means: acme:sea}
  9: {title: Something else, means: acme:%s}
  NONE: Not known
""" % ("a-very-long-name-of-a-term-" * 4 + "end")
SHIP = """\
dimension: Ship
description: A ship.
scd_type: 1
natural_key: number
attributes: {number: text(20), mode: Mode, old_mode: Mode}
"""


def made(tmp_path: pathlib.Path, source: str) -> dict[str, Any]:
    path = tmp_path / "made.py"
    path.write_text(source, encoding="utf-8")
    return runpy.run_path(str(path))


def test_the_module_means_what_the_manifest_says(
    tmp_path: pathlib.Path,
) -> None:
    """Every table, column and code, so one can stand in for the other."""
    model = api.load(LOGISTICS)
    module = made(tmp_path, gen_sqlalchemy.generate(model))
    said = json.loads(
        api.generate(model, Options(), only=["bindings"]).artifacts[
            gen_bindings.ARTIFACT
        ]
    )

    def expected(element: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "is" in element:
            out["is"] = element["is"]
        for about in element.get("about", []):
            out.setdefault(about["match"], []).append(about["iri"])
        return out

    lists = {c["name"]: c for c in said["code_lists"]}
    checked = 0
    for described in said["tables"]:
        table = module["metadata"].tables[described["name"]]
        assert table.info.get("means", {}) == expected(described)
        for one in described["columns"]:
            info = table.c[one["name"]].info
            assert info.get("means", {}) == expected(one), one
            found = lists.get(one.get("codes", ""), {})
            assert info.get("codes_mean") == found.get("kinds_of"), one
            checked += "means" in info
    assert checked > 10
    means = module["TRANSPORT_MODE_CODE_MEANS"]
    assert means == {
        c["code"]: c["means"] for c in lists["TransportModeCode"]["codes"]
    }
    assert means["SEA"] == means[module["TransportModeCode"].SEA]


@pytest.fixture
def root(tmp_path: pathlib.Path) -> pathlib.Path:
    prefix = "prefixes: {acme: https://acme.example/}\n"
    for file, text in {
        "varda.yaml": f"name: mart\n{prefix}",
        "codes/mode.yaml": CODES,
        "tables/ship.yaml": SHIP,
    }.items():
        (tmp_path / file).parent.mkdir(exist_ok=True)
        (tmp_path / file).write_text(text, encoding="utf-8")
    return tmp_path


def test_only_what_has_a_meaning_is_there(root: pathlib.Path) -> None:
    module = made(root, gen_sqlalchemy.generate(api.load(root)))
    means = module["MODE_MEANS"]
    assert set(means) == {"SEA", "9"}
    assert means["SEA"] == "https://acme.example/sea"
    assert means["9"].endswith("-end")
    table = module["metadata"].tables["mart.dim_ship"]
    assert "means" not in table.info
    assert not {"means", "codes_mean"} & set(table.c["mode"].info)


def test_a_mart_without_meanings_has_no_dictionary(
    root: pathlib.Path,
) -> None:
    (root / "codes" / "mode.yaml").write_text(
        "codes: Mode\ndescription: How.\nvalues: {SEA: Sea}\n",
        encoding="utf-8",
    )
    source = gen_sqlalchemy.generate(api.load(root))
    assert "MEANS" not in source
    assert '"means"' not in source


def test_a_reason_for_no_meaning_is_not_one(root: pathlib.Path) -> None:
    ship = SHIP + "means: {nothing: external}\n"
    (root / "tables" / "ship.yaml").write_text(ship, encoding="utf-8")
    module = made(root, gen_sqlalchemy.generate(api.load(root)))
    assert "means" not in module["metadata"].tables["mart.dim_ship"].info


def test_it_is_formatted_already(root: pathlib.Path) -> None:
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not on PATH")
    written = root / "made.py"
    text = gen_sqlalchemy.generate(api.load(root))
    written.write_text(text, encoding="utf-8")
    assert max(map(len, text.splitlines())) <= 80
    # S603: a resolved executable, literals, and a path of pytest's.
    run = subprocess.run(  # noqa: S603
        [ruff, "format", "--check", "--line-length", "80", str(written)],
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
