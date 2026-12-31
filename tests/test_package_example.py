"""A mart as a Python package, with a module that is not in Git."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import zipfile

from varda import api
from varda.ext import Options

EXAMPLE = pathlib.Path(__file__).parents[1] / "examples" / "package"
MODULE = "src/acme_mart/tables.py"


def test_the_module_is_made_when_the_package_is_built(
    tmp_path: pathlib.Path,
) -> None:
    """As an install does it, with this version of varda.

    ``--no-isolation`` also checks what the example asks for in ``requires``.
    A new minor release of varda has to raise it there, and this fails until
    then.
    """
    mart = tmp_path / "mart"
    ignored = shutil.ignore_patterns("tables.py", "__pycache__", "dist")
    shutil.copytree(EXAMPLE, mart, ignore=ignored)
    made = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "build", "--wheel", "--no-isolation", mart],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert made.returncode == 0, made.stdout + made.stderr
    [wheel] = (mart / "dist").glob("*.whl")
    inside = tmp_path / "inside"
    with zipfile.ZipFile(wheel) as file:
        file.extractall(inside)
    code = (
        "import acme_mart as m; print(sorted(m.metadata.tables), "
        "m.fct_sale.c.amount.info['unit'], m.SalesChannel.WEB)"
    )
    said = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        cwd=inside,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert said.stdout.split("\n")[0] == (
        "['mart.dim_customer', 'mart.fct_sale'] EUR WEB"
    ), said.stderr


def test_git_does_not_have_the_module() -> None:
    ignored = (EXAMPLE / ".gitignore").read_text(encoding="utf-8")
    assert f"/{MODULE}" in ignored.splitlines()


def test_the_tutorial_has_the_files_of_the_example() -> None:
    """What somebody copies from the page is what is tested here."""
    root = pathlib.Path(__file__).parents[1]
    page = (root / "docs" / "getting-started.md").read_text(encoding="utf-8")
    for name in ("pyproject.toml", "hatch_build.py"):
        text = (EXAMPLE / name).read_text(encoding="utf-8")
        assert text.strip() in page, name


def test_a_new_table_leaves_the_other_code_lists_where_they_are(
    tmp_path: pathlib.Path,
) -> None:
    """In the order of their names, and not of the tables that use them.

    A dimension that sorts first used to bring its code list to the top, and
    a branch with another new table then had a conflict there.
    """
    mart = tmp_path / "mart"
    shutil.copytree(EXAMPLE, mart)
    for name in ("Zone", "Area"):
        (mart / "codes" / f"{name.lower()}.yaml").write_text(
            f"codes: {name}\ndescription: A part.\nvalues: {{N: North}}\n",
            encoding="utf-8",
        )
        used = "Zone" if name == "Area" else "Area"
        (mart / "tables" / f"{name.lower()}s.yaml").write_text(
            f"dimension: {name}s\ndescription: A part.\nscd_type: 1\n"
            "natural_key: code\nattributes:\n"
            f"  code: {{type: {used}, description: Its code.}}\n",
            encoding="utf-8",
        )
    options = Options(dialect="postgres", enums="native")
    made = api.generate(api.load(mart), options).artifacts
    module, sql = made["python/mart.py"], made["sql/mart.sql"]
    lists = ["Area", "SalesChannel", "Zone"]
    at = [module.index(f"class {name}(enum.StrEnum)") for name in lists]
    assert at == sorted(at)
    types = ["area", "sales_channel", "zone"]
    at = [sql.index(f'CREATE TYPE "mart"."{name}"') for name in types]
    assert at == sorted(at)
