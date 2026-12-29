"""``varda import sqlalchemy``: what comes over, and what is asked for."""

from __future__ import annotations

import pathlib
import re
import runpy
import sys
from typing import TYPE_CHECKING, Any

import pytest
import sqlalchemy as sa
import yaml

from varda import api, cli, gen_sqlalchemy
from varda.project import from_sqlalchemy, importer
from varda.project.found import ImportFailedError

if TYPE_CHECKING:
    from collections.abc import Callable

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"

LEGACY = '''
import enum

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = sa.MetaData(schema="dwh")


class ContractKind(enum.Enum):
    """What a contract is for."""

    PUBLIC_WORKS = "public-works"
    SUPPLIES = "supplies"


class Trimmed(sa.types.TypeDecorator):
    impl = sa.String(40)
    cache_ok = True


class Supplier(Base):
    """A company we buy from."""

    __tablename__ = "dim_supplier"
    id = mapped_column(sa.BigInteger, primary_key=True)
    number = mapped_column(sa.String(20), unique=True, nullable=False)
    vat = mapped_column(sa.String(20), unique=True)
    name = mapped_column(Trimmed, comment="As registered.")
    extra = mapped_column(sa.ARRAY(sa.Text))
    sent = mapped_column(sa.JSON(none_as_null=True))
    country = mapped_column(sa.CHAR(2), info={"owner": "x"})
    rank = mapped_column(sa.SmallInteger)
    since = mapped_column(sa.DateTime(timezone=True))


class Lot(Base):
    __tablename__ = "dim_lot"
    id = mapped_column(sa.Integer, primary_key=True)
    lot_code = mapped_column(sa.String(20), nullable=False)
    effective_from = mapped_column(sa.DateTime, nullable=False)
    effective_to = mapped_column(sa.DateTime)
    __table_args__ = (
        sa.UniqueConstraint("lot_code", "effective_from"),
        sa.Index("ix_lot", "lot_code"),
    )


class Calendar(Base):
    __tablename__ = "calendar"
    date_key = mapped_column(sa.Integer, primary_key=True, autoincrement=False)
    day = mapped_column(sa.Date, unique=True, nullable=False)


class Award(Base):
    __tablename__ = "fact_award"
    award_id = mapped_column(sa.Integer, primary_key=True)
    award_number = mapped_column(sa.String(20), nullable=False)
    dim_lot_id = mapped_column(sa.ForeignKey(Lot.id), nullable=False)
    dim_supplier_id = mapped_column(
        sa.ForeignKey(Supplier.id, ondelete="SET NULL")
    )
    awarded_date_key = mapped_column(sa.Integer, nullable=False)
    kind = mapped_column(sa.Enum(ContractKind), nullable=False)
    amount = mapped_column(sa.Numeric(18, 2), nullable=False)
    paid = mapped_column(sa.Numeric(18, 2), server_default="0")
    share = mapped_column(sa.Double, nullable=False)
    lot_number = mapped_column(sa.Integer, nullable=False)
    odd = mapped_column("Odd Name", sa.Text)
    __table_args__ = (
        sa.UniqueConstraint("award_number", "dim_lot_id", name="uq_award"),
        sa.CheckConstraint("amount >= 0"),
        sa.CheckConstraint("share BETWEEN 0 AND 1"),
        sa.CheckConstraint("amount > paid"),
        {"info": {"steward": "somebody"}},
    )


class LotSupplier(Base):
    __tablename__ = "lot_supplier"
    dim_lot_id = mapped_column(sa.ForeignKey(Lot.id), primary_key=True)
    dim_supplier_id = mapped_column(
        sa.Integer, sa.ForeignKey(Supplier.id), primary_key=True
    )
'''


@pytest.fixture
def legacy(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Write somebody's module, and stand beside it."""
    (tmp_path / "legacy.py").write_text(LEGACY, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "legacy", raising=False)
    yield tmp_path
    sys.modules.pop("legacy", None)


def built(*columns: Any, name: str = "dim_store", **more: Any) -> sa.MetaData:
    """Give a ``MetaData`` with one table in it."""
    metadata = sa.MetaData()
    sa.Table(name, metadata, *columns, **more)
    return metadata


def imported(
    source: Any, name: str, schema: str | None = None
) -> importer.Imported:
    return importer.project(from_sqlalchemy.read(source), name, schema)


def read(made: importer.Imported, path: str) -> Any:
    return yaml.safe_load(made.files[path])


def write(made: importer.Imported, root: pathlib.Path) -> pathlib.Path:
    for path, text in made.files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


def answered(root: pathlib.Path, scd: dict[str, int]) -> pathlib.Path:
    """Answer what ``varda check`` asks, in any way: it changes no table."""
    for path in (root / "tables").glob("*.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data.setdefault("description", "Something.")
        if "dimension" in data:
            data.setdefault("scd_type", scd.get(data["dimension"], 1))
        else:
            data["grain"] = "one row each"
        if "fact" in data:
            data["fact_type"] = "transaction"
        for name, said in data.get("measures", {}).items():
            details = {"type": said} if isinstance(said, str) else said
            data["measures"][name] = {**details, "additivity": "additive"}
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return root


def generated(
    root: pathlib.Path, out: pathlib.Path, **options: Any
) -> sa.MetaData:
    source = gen_sqlalchemy.generate(api.load(root), **options)
    out.write_text(source, encoding="utf-8")
    found: sa.MetaData = runpy.run_path(str(out))["metadata"]
    return found


def columns(metadata: sa.MetaData) -> dict[str, tuple[Any, ...]]:
    return {
        str(c): (
            repr(c.type),
            c.nullable,
            c.primary_key,
            sorted(str(k.column) for k in c.foreign_keys),
        )
        for t in metadata.tables.values()
        for c in t.columns
    }


def constraints(metadata: sa.MetaData) -> set[tuple[str, str]]:
    """List what each table claims, a list of codes in any order."""
    out = set()
    for table in metadata.tables.values():
        for one in table.constraints:
            if isinstance(one, sa.CheckConstraint):
                said = str(
                    one.sqltext.compile(compile_kwargs={"literal_binds": True})
                )
                said = " ".join(sorted(re.split(r"[ ,()]+", said)))
            else:
                kind = type(one).__name__
                named = [c.name for c in getattr(one, "columns", ())]
                said = f"{kind} {sorted(named)}"
            out.add((table.name, said))
    return out


def bare(metadata: sa.MetaData) -> sa.MetaData:
    """Take away everything varda wrote into a module for itself."""
    for table in metadata.tables.values():
        table.info.clear()
        table.comment = None
        for column in table.columns:
            column.info.clear()
            column.comment = None
    return metadata


@pytest.mark.parametrize("enums", ["check", "native"])
@pytest.mark.parametrize("example", ["retail", "logistics", "snowflake"])
def test_the_tables_are_the_same_again(
    tmp_path: pathlib.Path, example: str, enums: str
) -> None:
    """Import, answer what is asked, generate: the same columns and keys."""
    was = bare(generated(EXAMPLES / example, tmp_path / "was.py", enums=enums))
    root = write(imported(was, "again"), tmp_path / "again")
    stored = root / "varda.yaml"
    options = yaml.safe_load(stored.read_text(encoding="utf-8"))["options"]
    lists = (root / "codes").exists()
    assert options.get("enums", "check") == (enums if lists else "check")
    now = generated(answered(root, {}), tmp_path / "now.py", enums=enums)
    assert columns(now) == columns(was)
    assert constraints(now) == constraints(was)


def test_nothing_that_the_tables_do_not_say_is_filled_in(
    tmp_path: pathlib.Path,
) -> None:
    """A guess would pass every check, and nobody would look at it again."""
    was = bare(generated(EXAMPLES / "logistics", tmp_path / "was.py"))
    root = write(imported(was, "again"), tmp_path / "again")
    asked = {
        (f.message.split(" is missing")[0])
        for f in api.check(api.load(root)).issues
        if f.code == "P001"
    }
    assert asked == {
        *("description", "fact_type", "grain", "scd_type"),
        *("additivity",),
    }


def test_tables_as_people_write_them(
    legacy: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Names of another convention, an ORM, and what varda doesn't have."""
    assert cli.main(["import", "sqlalchemy", "legacy:Base", "--out", "m"]) == 0
    said = capsys.readouterr().out
    root = legacy / "m"

    def file(path: str) -> Any:
        return yaml.safe_load((root / path).read_text(encoding="utf-8"))

    assert file("varda.yaml") == {
        "name": "m",
        "naming": {
            "fact": "fact_",
            "bridge": "",
            "reference": "dim_{role}_id",
        },
        "options": {"schema": "dwh", "enums": "native"},
    }
    award = file("tables/award.yaml")
    assert award["grain_columns"] == ["award_number", "lot"]
    assert award["alternate_keys"] == {"row": ["award_id"]}
    assert award["dimensions"] == {
        "lot": "Lot",
        "supplier": {"to": "Supplier", "required": False},
        "awarded_date": {
            "to": "Calendar",
            "physical_name": "awarded_date_key",
        },
    }
    assert list(award["measures"]) == ["amount", "paid", "share"]
    assert award["measures"]["share"]["maximum"] == 1
    lot = file("tables/lot.yaml")
    assert (lot["scd_type"], lot["natural_key"]) == (2, "lot_code")
    assert lot["version_columns"] == ["valid_from", "valid_to"]
    supplier = file("tables/supplier.yaml")
    assert supplier["description"] == "A company we buy from."
    assert list(supplier["alternate_keys"]) == ["number", "vat"]
    assert supplier["attributes"]["extra"] == {}
    kinds = file("codes/contract_kind.yaml")
    assert kinds["physical_name"] == "contractkind"
    assert kinds["values"]["PUBLIC_WORKS"] == {"source_value": "public-works"}
    for line in (
        "- calendar is a dimension, because it references no table",
        "- lot_supplier is a bridge, because",
        "- fact_award.awarded_date_key leads to calendar, by its name",
        "- the measures of fact_award are amount, paid, share",
        "- SMALLINT, now integer: dim_supplier.rank",
        "lead to, now of its type: lot_supplier.dim_supplier_id",
        "- TEXT, now VARCHAR without a limit: fact_award.Odd Name",
        "- types that varda doesn't have, so choose one: dim_supplier.extra",
        "- info of columns: dim_supplier.country (owner)",
        "- info of tables: fact_award (steward)",
        "- indexes: ix_lot",
        "- defaults: fact_award.paid",
        "no list of codes: fact_award (amount > paid)",
        "DEFERRABLE): fact_award.dim_supplier_id",
    ):
        assert line in said

    supplier["attributes"]["extra"] = {"type": "text"}
    (root / "tables/supplier.yaml").write_text(
        yaml.safe_dump(supplier), encoding="utf-8"
    )
    now = generated(
        answered(root, {}), legacy / "now.py", schema="dwh", enums="native"
    )
    was = columns(sys.modules["legacy"].Base.metadata)
    assert {name for name, one in columns(now).items() if one != was[name]} == {
        # Only what the report names: a size, a fixed length, a type of
        # somebody's own, one varda doesn't have, a fact's primary key, and
        # a foreign key that was not declared.
        "dim_supplier.rank",
        "dim_supplier.country",
        "dim_supplier.name",
        "dim_supplier.extra",
        "fact_award.award_id",
        "fact_award.awarded_date_key",
        "fact_award.Odd Name",
        "lot_supplier.dim_lot_id",
        "lot_supplier.dim_supplier_id",
    }


KEY = ("store_key", sa.Integer)


@pytest.mark.parametrize(
    ("metadata", "path", "expected"),
    [
        pytest.param(
            lambda: built(
                sa.Column("sale_id", sa.Integer, primary_key=True),
                sa.Column("amount", sa.Integer),
                name="fct_sale",
            ),
            "tables/sale.yaml",
            {
                "fact": "Sale",
                "alternate_keys": {"row": ["sale_id"]},
                "degenerate_dimensions": {
                    "sale_id": {"type": "integer", "required": True}
                },
                "measures": {"amount": {"type": "integer", "required": False}},
            },
            id="a number of its own is no grain",
        ),
        pytest.param(
            lambda: built(
                sa.Column("region", sa.String(3), primary_key=True),
                sa.Column("code", sa.String(9), primary_key=True),
            ),
            "tables/store.yaml",
            {
                "dimension": "Store",
                "natural_key": ["region", "code"],
                "attributes": {"region": "text(3)", "code": "text(9)"},
            },
            id="a key of two columns is the natural key",
        ),
        pytest.param(
            lambda: built(
                sa.Column("StoreKey", sa.Integer, primary_key=True),
                sa.Column("StoreName", sa.String(9)),
                name="DimStore",
            ),
            "tables/store.yaml",
            {
                "dimension": "Store",
                "physical_name": "DimStore",
                "attributes": {
                    "store_key": {"physical_name": "StoreKey"},
                    "store_name": {
                        "type": "text(9)",
                        "physical_name": "StoreName",
                    },
                },
            },
            id="names in another case",
        ),
        pytest.param(
            lambda: built(
                sa.Column(*KEY, primary_key=True),
                sa.Column("code", sa.String(9)),
                sa.Index("u", "code", unique=True, postgresql_where="x"),
            ),
            "tables/store.yaml",
            {"dimension": "Store", "attributes": {"code": "text(9)"}},
            id="a partial unique index is no key",
        ),
        pytest.param(
            lambda: built(
                sa.Column(*KEY, primary_key=True),
                sa.Column("kind", sa.String(1)),
                sa.Column("size", sa.Integer),
                sa.CheckConstraint("kind IN ('A', 'it''s')"),
                sa.CheckConstraint("size >= 1 AND size <= 9"),
            ),
            "tables/store.yaml",
            {
                "dimension": "Store",
                "attributes": {
                    "kind": "Kind(1)",
                    "size": {"type": "integer", "minimum": 1, "maximum": 9},
                },
            },
            id="codes and bounds from constraints",
        ),
        pytest.param(
            lambda: built(
                sa.Column(*KEY, primary_key=True),
                sa.Column("valid_from", sa.Date, nullable=False),
                sa.Column("opened", sa.Date),
            ),
            "tables/store.yaml",
            {
                "dimension": "Store",
                "attributes": {
                    "valid_from": {"type": "date", "required": True},
                    "opened": "date",
                },
            },
            id="a start alone makes no versions",
        ),
    ],
)
def test_one_table(
    metadata: Callable[[], sa.MetaData], path: str, expected: dict[str, Any]
) -> None:
    """Each rule of reading a table, by itself."""
    assert read(imported(metadata(), "m"), path) == expected


def test_names_that_would_be_one_file_stay_apart() -> None:
    """A file system may not tell `Store` from `store`."""
    metadata = built(sa.Column(*KEY, primary_key=True))
    sa.Table("store", metadata, sa.Column("id", sa.Integer, primary_key=True))
    made = imported(metadata, "m")
    assert {"tables/store.yaml", "tables/store2.yaml"} <= set(made.files)


def test_a_reference_to_what_is_not_there_is_named() -> None:
    """A key into another schema, or to no dimension's key, is no link."""
    metadata = built(
        sa.Column("other", sa.ForeignKey("elsewhere.thing.id")),
        sa.Column("amount", sa.Integer),
        name="fct_sale",
    )
    made = imported(metadata, "m")
    assert "dimensions" not in read(made, "tables/sale.yaml")
    assert any("fct_sale.other to elsewhere.thing.id" in s for s in made.left)


@pytest.mark.parametrize(
    ("target", "said"),
    [
        ("legacy", "does not say which tables"),
        ("nowhere:metadata", "nowhere cannot be imported"),
        ("legacy:other", "there is no other in legacy"),
        ("legacy:enum", "is no MetaData"),
    ],
)
def test_what_cannot_be_read_is_said(
    legacy: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    target: str,
    said: str,
) -> None:
    """And nothing is written."""
    found = cli.main(["import", "sqlalchemy", target, "--out", "m"])
    assert found == cli.EXIT_USAGE
    assert said in capsys.readouterr().err
    assert not (legacy / "m").exists()


def test_a_folder_with_something_in_it_stays_as_it_is(
    legacy: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The files are somebody's from the first run on."""
    (legacy / "m").mkdir()
    (legacy / "m" / "mine.txt").write_text("mine", encoding="utf-8")
    command = ["import", "sqlalchemy", "legacy:Base", "--out", "m"]
    assert cli.main(command) == cli.EXIT_USAGE
    assert "nothing was written" in capsys.readouterr().err


def test_one_schema_at_a_time() -> None:
    """A project has one, so somebody has to choose."""
    metadata = built(sa.Column(*KEY, primary_key=True))
    sa.Table("raw", metadata, sa.Column("a", sa.Text), schema="staging")
    with pytest.raises(ImportFailedError, match="--schema"):
        imported(metadata, "m")
    made = imported(metadata, "m", "")
    assert set(made.files) == {"varda.yaml", "tables/store.yaml"}
    with pytest.raises(ImportFailedError, match="no tables"):
        imported(metadata, "m", "mart")


def test_without_sqlalchemy_it_says_where_to_install_varda(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not a dependency: the tables are in an environment that has it."""
    monkeypatch.setitem(sys.modules, "sqlalchemy", None)
    with pytest.raises(ImportFailedError, match="environment"):
        from_sqlalchemy.load("legacy:metadata")
