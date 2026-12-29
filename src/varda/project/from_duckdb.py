"""Read the tables of a DuckDB database, for :mod:`.importer`.

From DuckDB's own catalog, and not through SQLAlchemy: its reflection of a
DuckDB database stops at a table of PostgreSQL's that DuckDB doesn't have.
The file is opened to read only, and no row of it is read.

DuckDB is not a dependency: whoever has such a database has it already.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from .found import Codes, Column, Found, ImportFailedError, Reference, Table

if TYPE_CHECKING:
    from collections.abc import Mapping

    import duckdb

    Tables = Mapping[tuple[str, str], Table]
    #: The types that list their codes: schema, name and codes.
    Named = list[tuple[str, str, tuple[str, ...]]]

#: The word a table file has for each type.
_KINDS = {
    "BOOLEAN": "boolean",
    "INTEGER": "integer",
    "BIGINT": "bigint",
    "DOUBLE": "double",
    "VARCHAR": "text",
    "DATE": "date",
    "TIME": "time",
    "TIMESTAMP": "timestamp",
    "TIMESTAMP WITH TIME ZONE": "timestamptz",
    "UUID": "uuid",
    "JSON": "json",
    "VARIANT": "variant",
}
#: Those that become another, which holds each of their values. A `UBIGINT`
#: is what `hash()` gives and a `HUGEINT` what `sum()` does, and half of the
#: hashes don't fit in a `BIGINT`.
_WIDER = {
    "TINYINT": "integer",
    "SMALLINT": "integer",
    "UTINYINT": "integer",
    "USMALLINT": "integer",
    "UINTEGER": "bigint",
    "UBIGINT": "decimal(20,0)",
    "HUGEINT": "decimal(38,0)",
    "TIMESTAMP_S": "timestamp",
    "TIMESTAMP_MS": "timestamp",
}
#: Those that lose something.
_LESS = {
    "FLOAT": ("float", "numbers of single precision, now double"),
    "TIMESTAMP_NS": ("timestamp", "nanoseconds, now microseconds"),
    "TIME WITH TIME ZONE": (
        "time",
        "times with a time zone, now without",
    ),
}
_DECIMAL = re.compile(r"decimal\((\d+),(\d+)\)", re.IGNORECASE)
_TEXT = re.compile(r"'((?:[^']|'')*)'")

_COLUMNS = """
SELECT t.schema_name, t.table_name, t.comment, c.column_name, c.data_type,
       c.is_nullable, c.column_default, c.comment, i.is_generated = 'ALWAYS'
FROM duckdb_tables() AS t
JOIN duckdb_columns() AS c USING (database_name, schema_name, table_name)
LEFT JOIN information_schema.columns AS i
    ON i.table_catalog = t.database_name AND i.table_schema = t.schema_name
    AND i.table_name = t.table_name AND i.column_name = c.column_name
WHERE t.database_name = current_database() AND NOT t.internal
    AND NOT t.temporary
ORDER BY t.schema_name, t.table_name, c.column_index
"""
_CONSTRAINTS = """
SELECT schema_name, table_name, constraint_type, constraint_column_names,
       expression, referenced_table, referenced_column_names
FROM duckdb_constraints()
WHERE database_name = current_database()
ORDER BY schema_name, table_name, constraint_index
"""
_INDEXES = """
SELECT schema_name, table_name, index_name, is_unique, expressions::VARCHAR[]
FROM duckdb_indexes()
WHERE database_name = current_database()
ORDER BY schema_name, table_name, index_name
"""
_TYPES = """
SELECT DISTINCT schema_name, type_name, labels
FROM duckdb_types()
WHERE database_name = current_database() AND logical_type = 'ENUM'
    AND NOT internal
ORDER BY schema_name, type_name
"""
_VIEWS = """
SELECT v.schema_name, v.view_name, c.column_name, c.data_type
FROM duckdb_views() AS v
JOIN duckdb_columns() AS c
    ON c.database_name = v.database_name AND c.schema_name = v.schema_name
    AND c.table_name = v.view_name
WHERE v.database_name = current_database() AND NOT v.internal
ORDER BY v.schema_name, v.view_name, c.column_index
"""


def read(path: str) -> Found:
    """Read the tables of a database file."""
    duckdb = _library()
    try:
        with duckdb.connect(path, read_only=True) as database:
            return _read(database)
    except duckdb.Error as exc:
        msg = f"{path} cannot be read: {exc}"
        raise ImportFailedError(msg) from exc


def made_by(ddl: str) -> Found:
    """Read the tables that a script makes, in a database in memory.

    So what a model stands for is said by the same catalog as what is there,
    and there is no second list of what DuckDB calls each type.
    """
    duckdb = _library()
    try:
        with duckdb.connect() as database:
            database.execute(ddl)
            return _read(database)
    except duckdb.Error as exc:
        msg = f"DuckDB can't make the tables of the model: {exc}"
        raise ImportFailedError(msg) from exc


def _library() -> Any:
    """Import DuckDB, or say what is needed."""
    try:
        import duckdb  # noqa: PLC0415 - whoever has such a file has it
    except ImportError as exc:
        msg = (
            "DuckDB is not installed here; install varda in the environment "
            "your pipeline runs in, or duckdb beside varda"
        )
        raise ImportFailedError(msg) from exc
    if duckdb.__version__.startswith(("0.", "1.0.")):
        # Its catalog doesn't say what a foreign key leads to.
        msg = f"this needs DuckDB 1.1 or later, not {duckdb.__version__}"
        raise ImportFailedError(msg)
    return duckdb


def _read(database: duckdb.DuckDBPyConnection) -> Found:
    def rows(query: str) -> list[tuple[Any, ...]]:
        return database.execute(query).fetchall()

    named = [(where, name, tuple(of)) for where, name, of in rows(_TYPES)]
    tables: dict[tuple[str, str], Table] = {}
    for where, called, said, name, stored, empty, default, about, made in rows(
        _COLUMNS
    ):
        table = tables.setdefault(
            (where, called.casefold()),
            Table(name=called, schema=where, description=said or ""),
        )
        column = _column(table, name, stored, named)
        column.nullable = empty
        column.description = about or ""
        column.computed = bool(made)
        column.default = default is not None and not made
        if column.default and default.startswith("nextval("):
            table.numbered = column
        table.columns[name] = column
    for one in rows(_CONSTRAINTS):
        _constraint(tables, one)
    for table in tables.values():
        if table.numbered not in table.key:
            table.numbered = None
        elif table.numbered is not None:
            table.numbered.default = False
    for where, on, name, unique, of in rows(_INDEXES):
        _index(tables[where, on.casefold()], name, of, unique=unique)
    for table in tables.values():
        table.unique.sort(key=lambda one: (one[1], one[0]))
    views = _views(rows(_VIEWS), named)
    [(called,)] = rows("SELECT current_database()")
    return Found(list(tables.values()), {"dialect": "duckdb"}, views, called)


def _views(rows: list[tuple[Any, ...]], named: Named) -> list[Table]:
    """Read the views, which have columns and nothing else."""
    views: dict[tuple[str, str], Table] = {}
    for where, called, name, stored in rows:
        view = views.setdefault((where, called), Table(called, where))
        view.columns[name] = _column(view, name, stored, named)
    return list(views.values())


def _column(
    table: Table,
    name: str,
    stored: str,
    named: Named,
) -> Column:
    """Read a column's type."""
    if stored.startswith("ENUM("):
        codes = _codes(table, stored, named)
        return Column(name, table, "code", stored=stored, codes=codes)
    kind, lost = _LESS.get(stored, (_KINDS.get(stored, ""), ""))
    if stored in _WIDER:
        kind = _WIDER[stored]
        lost = f"{stored}, now {kind}"
    sized = _DECIMAL.fullmatch(kind or stored)
    if sized is None:
        return Column(name, table, kind, stored=stored, lost=lost)
    return Column(
        name,
        table,
        "decimal",
        stored=stored,
        precision=int(sized[1]),
        scale=int(sized[2]),
        lost=lost,
    )


def _codes(table: Table, stored: str, named: Named) -> Codes:
    """Read a list of codes, and which type it is.

    The catalog gives a column's codes and not what their type is called, so
    that is the one type with these codes: in the table's own schema, or else
    in another. Of two such types, neither is it.
    """
    values = tuple(v.replace("''", "'") for v in _TEXT.findall(stored))
    same = [(where, name) for where, name, of in named if of == values]
    near = [one for one in same if one[0] == table.schema] or same
    name = near[0][1] if len(near) == 1 else ""
    return Codes(
        values=list(values), same=(name, values), name=name, stored=name
    )


def _named(table: Table) -> dict[str, Column]:
    """Find a column by its name in any case.

    A constraint has the name as whoever wrote it did: a column ``Id`` can
    have the key ``PRIMARY KEY(ID)``.
    """
    return {c.name.casefold(): c for c in table.columns.values()}


def _constraint(tables: Tables, row: tuple[Any, ...]) -> None:
    """Read a key, a foreign key or a ``CHECK``."""
    where, on, kind, names, expression, to, theirs = row
    table = tables[where, on.casefold()]
    own = _named(table)
    if kind == "PRIMARY KEY":
        table.key = [own[name.casefold()] for name in names]
    elif kind == "UNIQUE":
        table.unique.append(("", [own[n.casefold()].name for n in names]))
    elif kind == "CHECK":
        table.checks.append(expression or "")
    elif kind == "FOREIGN KEY" and to is not None:
        target = tables.get((where, to.casefold()))
        found = _named(target) if target else {}
        for name, their in zip(names, theirs, strict=True):
            own[name.casefold()].references.append(
                Reference(
                    said=f"{to}.{their}",
                    target=found.get(their.casefold()),
                    alone=len(names) == 1,
                )
            )


def _index(table: Table, name: str, of: list[str], *, unique: bool) -> None:
    """Read an index: a unique key, if it is unique and of columns only."""
    plain = [e[1:-1].replace('""', '"') if e.startswith('"') else e for e in of]
    own = _named(table)
    if unique and all(e.casefold() in own for e in plain):
        table.unique.append((name, [own[e.casefold()].name for e in plain]))
    else:
        table.indexes.append(name)
