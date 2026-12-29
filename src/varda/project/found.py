"""Tables somebody has already, as the import reads them.

One small description for every place they can be in. :mod:`.from_sqlalchemy`
and :mod:`.from_duckdb` fill it, and :mod:`.importer` makes files from it. So
what a table seems to be is decided once, and somebody with a DuckDB file
needs no SQLAlchemy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Hashable, Mapping


class ImportFailedError(Exception):
    """There is nothing here that can be read, and the message says why."""


@dataclass
class Found:
    """All the tables there are, and what to know of where they are."""

    tables: list[Table]
    #: What ``varda.yaml`` needs under ``options:`` to write for that place.
    options: Mapping[str, str] = field(default_factory=dict)
    #: The views, as tables with nothing but columns. The import names them.
    views: list[Table] = field(default_factory=list)
    #: What the database is called, where a schema can have the same name.
    database: str = ""

    def clash(self, schema: str) -> str:
        """Say that a schema and its database have one name, if they do.

        The generated SQL then stops at its first table, and so does a query
        of anybody's own.
        """
        if not schema or self.database.casefold() != schema.casefold():
            return ""
        return (
            f"the database is called {self.database}, from the name of its "
            f"file, and so is the schema. DuckDB can't tell them apart, and "
            "refuses the SQL that varda generates. Rename the file, or attach "
            "it as another name: ATTACH '<file>' AS warehouse; USE warehouse;"
        )


@dataclass(eq=False)
class Table:
    """One table."""

    name: str
    schema: str = ""
    description: str = ""
    columns: dict[str, Column] = field(default_factory=dict, repr=False)
    #: The columns of its primary key, in the order the key has.
    key: list[Column] = field(default_factory=list, repr=False)
    #: Its unique keys, a unique index being one too: a name, and columns.
    unique: list[tuple[str, list[str]]] = field(default_factory=list)
    #: Each ``CHECK``, as SQL.
    checks: list[str] = field(default_factory=list)
    #: The indexes that are no unique key.
    indexes: list[str] = field(default_factory=list)
    #: The key that the database numbers.
    numbered: Column | None = field(default=None, repr=False)
    #: What else somebody wrote down about it, by its name.
    info: list[str] = field(default_factory=list)


@dataclass(eq=False)
class Column:
    """One column."""

    name: str
    table: Table = field(repr=False)
    #: The word a table file has for what it holds, ``code`` for a type that
    #: lists its values, or ``""`` where varda has nothing like it.
    kind: str
    #: What the database calls the type, where the reader knows.
    stored: str = ""
    length: int | None = None
    precision: int | None = None
    scale: int | None = None
    #: What of its type a table file can't say.
    lost: str = ""
    codes: Codes | None = None
    nullable: bool = True
    description: str = ""
    references: list[Reference] = field(default_factory=list, repr=False)
    computed: bool = False
    default: bool = False
    info: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        """Name it as the report does."""
        return f"{self.table.name}.{self.name}"


@dataclass
class Reference:
    """A foreign key, as one of its columns has it."""

    #: Where it leads, in words, and the column if that was read too.
    said: str
    target: Column | None = None
    #: Whether this column is all of it.
    alone: bool = True
    #: Whether it says what happens on a change.
    acts: bool = False


@dataclass
class Codes:
    """A type that lists its values."""

    values: list[str]
    #: What is the same for every column that has this very list.
    same: Hashable
    #: What to call the list, and what the database calls the type.
    name: str = ""
    stored: str = ""
    #: Whether the database has a type for it, or stores text.
    native: bool = True
    description: str = ""
    #: What the source writes for a code, where that differs.
    meant: Mapping[str, str] = field(default_factory=dict)
