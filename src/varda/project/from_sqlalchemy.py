"""Read the tables of a SQLAlchemy ``MetaData``, for :mod:`.importer`.

SQLAlchemy is not a dependency: whoever has such tables has it already.
"""

from __future__ import annotations

import importlib
import inspect
import sys
from typing import TYPE_CHECKING, Any

from .found import Codes, Column, Found, ImportFailedError, Reference, Table

if TYPE_CHECKING:
    import sqlalchemy as sa


def load(target: str) -> Any:
    """Find the tables: ``legacy:metadata``, or ``legacy:Base``.

    Imports the module, from the folder it is run in as well.
    """
    name, _, attribute = target.partition(":")
    if not name or not attribute:
        msg = (
            f"{target} does not say which tables; name the module and the "
            "MetaData in it, such as legacy:metadata"
        )
        raise ImportFailedError(msg)
    try:
        import sqlalchemy  # noqa: PLC0415 - whoever has tables in it has it
    except ImportError as exc:
        msg = (
            "SQLAlchemy is not installed here; install varda in the "
            "environment your tables are used in"
        )
        raise ImportFailedError(msg) from exc
    if sqlalchemy.__version__.startswith("1."):
        msg = f"this needs SQLAlchemy 2, not {sqlalchemy.__version__}"
        raise ImportFailedError(msg)
    if "" not in sys.path:
        sys.path.insert(0, "")
    try:
        found: Any = importlib.import_module(name)
    except ImportError as exc:
        msg = f"{name} cannot be imported: {exc}"
        raise ImportFailedError(msg) from exc
    for part in attribute.split("."):
        if not hasattr(found, part):
            msg = f"there is no {part} in {name}"
            raise ImportFailedError(msg)
        found = getattr(found, part)
    metadata = getattr(found, "metadata", found)
    if not isinstance(metadata, sqlalchemy.MetaData):
        msg = f"{target} is no MetaData, and has none"
        raise ImportFailedError(msg)
    return found


def read(source: Any) -> Found:
    """Read the tables of a ``MetaData``, or of a declarative base."""
    metadata = getattr(source, "metadata", source)
    if not metadata.tables:
        msg = "there are no tables; is the module with them imported?"
        raise ImportFailedError(msg)
    said = _documented(source)
    made: dict[Any, Column] = {}
    tables = [
        _table(one, said.get(one, ""), made) for one in metadata.tables.values()
    ]
    for theirs, mine in made.items():
        mine.references = [
            Reference(
                said=key.target_fullname,
                target=made.get(key.column) if _resolves(key) else None,
                alone=(
                    key.constraint is None or len(key.constraint.columns) == 1
                ),
                acts=bool(key.ondelete or key.onupdate or key.deferrable),
            )
            for key in sorted(
                theirs.foreign_keys, key=lambda k: k.target_fullname
            )
        ]
    return Found(tables)


def _documented(source: Any) -> dict[Any, str]:
    """Give what the classes of a declarative base say of their tables."""
    registry = getattr(source, "registry", None)
    out: dict[Any, str] = {}
    for mapper in getattr(registry, "mappers", ()):
        said = mapper.class_.__dict__.get("__doc__")
        if said:
            out.setdefault(mapper.local_table, inspect.cleandoc(said))
    return out


def _table(one: sa.Table, said: str, made: dict[Any, Column]) -> Table:
    table = Table(
        name=str(one.name),
        schema=str(one.schema or ""),
        description=one.comment or said,
        unique=_unique(one),
        checks=sorted(
            _sql(c.sqltext)
            for c in one.constraints
            # Not what an sa.Enum or an sa.Boolean makes by itself.
            if hasattr(c, "sqltext") and not getattr(c, "_type_bound", False)
        ),
        indexes=sorted(
            str(i.name or one.name)
            for i in one.indexes
            if not (i.unique and _whole(i))
        ),
        info=[str(key) for key in one.info],
    )
    for column in one.columns:
        made[column] = table.columns[str(column.name)] = _column(column, table)
    table.key = [made[column] for column in one.primary_key.columns]
    if one.autoincrement_column is not None:
        table.numbered = made[one.autoincrement_column]
    return table


def _column(one: sa.Column[Any], table: Table) -> Column:
    kind = _plain(one.type)
    word = _kind(kind)
    return Column(
        name=str(one.name),
        table=table,
        kind=word,
        length=kind.length if word == "text" else None,
        precision=kind.precision if word == "decimal" else None,
        scale=kind.scale if word == "decimal" else None,
        lost=_lost(kind, word),
        codes=_codes(kind) if word == "code" else None,
        nullable=bool(one.nullable),
        description=one.comment or one.doc or "",
        computed=one.computed is not None,
        default=one.default is not None
        or (one.server_default is not None and one.identity is None),
        info=[str(key) for key in one.info],
    )


def _plain(kind: Any) -> Any:
    """Look through a type of somebody's own at what the database has.

    But not through the `Variant` that varda writes: it is a `sa.JSON` to
    SQLAlchemy only.
    """
    while hasattr(kind, "impl") and _is(kind, "TypeDecorator"):
        if _is(kind, "Variant") and _is(kind.impl, "JSON"):
            break
        kind = kind.impl
    return kind


def _is(kind: Any, *names: str) -> bool:
    """Say whether a type is one of SQLAlchemy's, by its name."""
    return any(base.__name__ in names for base in type(kind).__mro__)


def _kind(kind: Any) -> str:
    """Name what a type holds, without its size; ``""`` for no such type."""
    if _is(kind, "DateTime") and kind.timezone:
        return "timestamptz"
    for names, word in (
        (("Uuid",), "uuid"),
        (("JSONB", "VARIANT", "Variant"), "variant"),
        (("JSON",), "json"),
        (("Boolean",), "boolean"),
        (("DateTime",), "timestamp"),
        (("Date",), "date"),
        (("Time",), "time"),
        (("BigInteger",), "bigint"),
        (("Integer",), "integer"),
        (("Double",), "double"),
        (("Float",), "float"),
        (("Numeric",), "decimal"),
        (("Enum",), "code"),
        (("String",), "text"),
    ):
        if _is(kind, *names):
            return word
    return ""


def _lost(kind: Any, word: str) -> str:
    """Say what of a type a table file has no word for."""
    if word == "time" and kind.timezone:
        return "times with a time zone, now without"
    for names, said in (
        (("SmallInteger",), "SMALLINT, now integer"),
        (
            ("CHAR", "NCHAR"),
            "text of a fixed length, now of at most that length",
        ),
        (("Text",), "TEXT, now VARCHAR without a limit"),
        (("REAL",), "numbers of single precision, now double"),
    ):
        if word and _is(kind, *names):
            return said
    return ""


def _codes(kind: Any) -> Codes:
    """Read an ``sa.Enum``, and the class behind it if it has one."""
    made = kind.enum_class
    said = made.__dict__.get("__doc__") if made else ""
    return Codes(
        values=list(kind.enums),
        same=made or (kind.name, tuple(kind.enums)),
        name=(made.__name__ if made else kind.name) or "",
        stored=kind.name or "",
        native=bool(kind.native_enum),
        description=(
            inspect.cleandoc(said) if said and said != "An enumeration." else ""
        ),
        meant=_values(kind),
    )


def _values(kind: Any) -> dict[str, str]:
    """Give the text each member of a Python enum stands for, if another."""
    if kind.enum_class is None:
        return {}
    members = {
        name: member.value
        for name, member in kind.enum_class.__members__.items()
    }
    return {
        code: value
        for code, value in members.items()
        if code in kind.enums and isinstance(value, str) and value != code
    }


def _resolves(key: sa.ForeignKey) -> bool:
    """Say whether the table a foreign key leads to is there."""
    from sqlalchemy.exc import NoReferenceError  # noqa: PLC0415 - see load

    try:
        return key.column is not None
    except NoReferenceError:
        return False


def _whole(index: sa.Index) -> bool:
    """Say whether an index holds for all rows, and is of columns only."""
    limits = [
        value
        for options in index.dialect_options.values()
        for name, value in options.items()
        if name == "where"
    ]
    return all(v is None for v in limits) and len(index.columns) == len(
        index.expressions
    )


def _unique(table: sa.Table) -> list[tuple[str, list[str]]]:
    """List the unique keys, a unique index being one too, in one order."""
    from sqlalchemy import UniqueConstraint  # noqa: PLC0415 - see load

    found: list[tuple[str, list[str]]] = [
        (str(c.name or ""), [str(column.name) for column in c.columns])
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    ]
    found += [
        (str(i.name or ""), [str(column.name) for column in i.columns])
        for i in table.indexes
        if i.unique and _whole(i)
    ]
    return sorted(found, key=lambda one: (one[1], one[0]))


def _sql(expression: Any) -> str:
    """Write a constraint as SQL, its values in it."""
    try:
        text = str(expression.compile(compile_kwargs={"literal_binds": True}))
    except Exception:  # noqa: BLE001 - only to be shown then
        text = str(expression)
    return " ".join(text.split())
