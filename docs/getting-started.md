# Getting started

This page builds a small mart with one fact and one dimension, checks it, and
generates its SQL.

## Install

```console
$ uv tool install varda
```

This tutorial needs varda 0.6 or newer; `uv tool upgrade varda` gets you there
from an older one. You need Python 3.11 or newer; the only dependency is PyYAML.

## Start a project

```console
$ varda init mart --title "Orders" --description "What customers order, line by line." --dialect duckdb
$ cd mart
```

A project is a folder with a `varda.yaml` and one file per table. `varda init`
wrote the first, which says what the model is called:

```yaml title="varda.yaml"
name: orders
title: Orders
description: What customers order, line by line.
version: 0.1.0
options:
  dialect: duckdb
```

`--dialect` says which database the tables are for: `postgres`, `duckdb`,
`snowflake` or `sqlserver`. Without it the SQL is for PostgreSQL, and [an AI
assistant](agents.md) that asks is told that nobody has said. You can add it to
`varda.yaml` later.

It also wrote a README, and a workflow in `.github/` that checks each pull
request and [publishes the website](publishing.md).

Do you have the tables in SQLAlchemy already? Then [import them](#import-them)
instead, and fill in what they don't say.

## See that it works

```console
$ varda check

0 tables checked against 61 rules (varda 0.12.0): 0 errors, 0 warnings
$ varda serve
```

`serve` shows the project's website in your browser: an empty one, that the
next steps fill. It makes each page again when you reload it, so leave it open
beside your files. Ctrl-C stops it.

!!! note "Do you also describe terms?"
    [termloom](https://mluttikh.github.io/termloom/getting-started/tutorial/1-create/),
    for vocabularies, starts with the same commands: `termloom init`,
    `termloom check` and `termloom serve`.
    [Terms and data together](https://mluttikh.github.io/termloom/getting-started/with-data/)
    makes one of each and links them.

## Describe two tables

Start with a dimension:

```yaml title="tables/customer.yaml"
dimension: Customer
description: Somebody who orders from us.
scd_type: 2
natural_key: customer_number
attributes:
  customer_number: text(20)
  customer_name: text(120)
  region: text(60)
  country: text(2)
```

And a fact that references it:

```yaml title="tables/order_line.yaml"
fact: OrderLine
description: A line of a customer's order.
fact_type: transaction
grain: one row per line of a customer order
grain_columns: [order_number, line_number]
dimensions:
  customer: Customer
degenerate_dimensions:
  order_number: text(20)
  line_number: integer
measures:
  quantity:
    type: integer
    unit: count
    additivity: additive
  net_amount:
    type: decimal(18,2)
    unit: EUR
    additivity: additive
    description: Line total after discount, without tax.
```

That is all. Varda adds what follows from it: the surrogate key of *Customer*,
the foreign key in *OrderLine*, and the version columns that type 2 needs.

!!! tip "The grain is the most valuable line in the file"
    A fact table whose grain nobody can state in one sentence is one whose
    double counting nobody can rule out. If it takes two sentences, the table
    is usually doing two jobs.

    `grain` is the sentence, for people. `grain_columns` says the same as
    columns, so it can be tested: they become a `UNIQUE` constraint in the
    SQL, and a query in the generated assertions.

## Write it in a form instead

```console
$ varda edit
```

This opens the project in the browser, with a form for each table. The question
mark beside a word, or F1 in its field, says in short what it means. *Read more*
leads to [the building blocks](building-blocks.md), where each word is explained
in full.
For the grain, the SCD type and the additivity it also shows what your choice
does, with your own columns and example rows.

The form writes the same files, and changes only the lines you changed. The
documentation site of the project is a click away. Press ⌘K, or Ctrl+K, to find
a table or a column, or to do something with it.
*Changes* lists [what differs from your last commit](table-files.md#what-you-changed-and-finding-your-way).

To write the files by hand, let your editor help. In Visual Studio Code, with
the *YAML* extension by Red Hat:

```console
$ varda schema
$ code .
```

The editor now completes each word, explains it when you point at it, and
underlines what can't be right. Run `varda schema` again after you add a table,
a type or a field of your own.

## Check it

```console
$ varda check
2 tables checked against 61 rules (varda 0.12.0): 0 errors, 0 warnings
```

Make a mistake, such as `addditive` for the additivity of `quantity` and
`line_nr` in the grain, and each comes with its file, its line and what was
probably meant:

```console
$ varda check
ERROR P001  tables/order_line.yaml:5 grain_columns
        line_nr is not a column of this table; did you mean line_number?
ERROR P001  tables/order_line.yaml:15 quantity.additivity
        addditive is not a choice here; did you mean additive?

2 tables checked against 61 rules (varda 0.12.0): 2 errors, 0 warnings
```

`--strict` also fails on warnings. `varda explain V204` says what one rule is
for, and `varda rules -v` lists every rule with the reasoning behind it.

## Generate from it

```console
$ varda generate --out out
wrote out/bindings.json
wrote out/docs/model.md
wrote out/python/mart.py
wrote out/sql/assertions.sql
wrote out/sql/binding_assertions.sql
wrote out/sql/comments.sql
wrote out/sql/expectations.sql
wrote out/sql/hints.sql
wrote out/sql/mart.sql

9 artifacts from 10 generators
```

The tenth, `r2rml`, writes a file only when a project
[says where its rows have an address](binding.md#read-the-mart-as-rdf).

`sql/mart.sql` creates the tables:

```sql
-- A line of a customer's order.
-- Grain: one row per line of a customer order
CREATE TABLE "mart"."fct_order_line" (
    "customer_key" INTEGER NOT NULL,
    "order_number" VARCHAR(20) NOT NULL,
    "line_number" INTEGER NOT NULL,
    "quantity" INTEGER NOT NULL,
    "net_amount" NUMERIC(18, 2) NOT NULL,
    UNIQUE ("order_number", "line_number"),
    FOREIGN KEY ("customer_key")
        REFERENCES "mart"."dim_customer" ("customer_key")
);
```

The model is checked first, and an error stops the run before anything is
written: SQL from a model that isn't right looks finished and isn't. `--force`
generates anyway, for when you want to see the output halfway a change.

The output is deterministic. Nothing in it depends on the time or the machine,
so you can commit it and compare it like any other source.

varda stops there: it defines the tables, and your own pipeline fills them. For
an example of one, see
[dutch-rail-mart](https://github.com/mluttikh/dutch-rail-mart), which loads two
years of train data into DuckDB. Its `load.py` reads what it needs, such as the
keys and the code lists, from the table definitions.

The SQL is for the database that `dialect:` names in `varda.yaml`. With
`--dialect` you get it for another one, for that run. They differ: SQL Server,
for one, has no `BOOLEAN`, and reads `TIMESTAMP` as a counter without a date in
it.

With DuckDB, don't call the file `mart.duckdb`. DuckDB names a database after its
file, and can't tell the database `mart` from the schema `mart`. Call it
`warehouse.duckdb`, for example, or choose another `--schema`. If the file has
to keep its name, attach it as another one:

```sql
ATTACH 'mart.duckdb' AS warehouse;
USE warehouse;
```

### Set the options once

The options decide what is written, so `varda verify` needs the same ones as
the `varda generate` that wrote the files. Set them in `varda.yaml`, and
neither command needs them:

```yaml
options:
  dialect: duckdb
  schema: ""
  constraints: asserted
  surrogate-keys: sequence
  enums: native
  comments: description
```

The keys are `schema`, `dialect`, `constraints`, `checks`, `surrogate-keys`,
`enums`, `imported-in` and `comments`, spelled as the flags are. A flag on the command line
goes before the file, for that run. The [command line](reference/cli.md) page
says what each one does.

### Put each file where it is read

Each file goes under `--out`. When something else reads it from another place,
such as a module your loaders import from a package, `output:` moves it there.
Each key is a generator, by the name `--only` takes, and each path starts at
the folder of `varda.yaml`:

```yaml
output:
  sqlalchemy: src/warehouse/tables.py
  docs: site/reference/model.md
```

`verify` looks for each file where `output:` put it. A file you write yourself
beside a moved one, such as an `__init__.py`, is left alone.

Every generator Varda ships writes one file. An extension's generator may write
a folder of files, which moves as a whole: `acme-pages: site/tables/`. One that
writes several separate files says where each goes:

```yaml
output:
  acme-export:
    acme/inventory.csv: data/inventory.csv
    acme/summary.md: docs/summary.md
```

Varda refuses an `output:` that can't work before it generates anything: a name
no generator has, a path outside the project's folder, or two files moved onto
one.

### Add indexes

Varda writes no indexes. Which ones help depends on the database and on the
questions people ask, and not on what a table means. Some you have already: a
database builds one for each primary key and unique key it enforces.

Add your own beside the generated module, in a file that Varda doesn't write:

```python title="indexes.py"
import sqlalchemy as sa

from mart import dim_customer, fct_order_line

INDEXES = [
    sa.Index("ix_fct_order_line_customer_key", fct_order_line.c.customer_key),
    sa.Index("ix_dim_customer_country", dim_customer.c.country),
]
```

Create them after the first load, which is faster without them:

```python
for index in INDEXES:
    index.create(engine, checkfirst=True)
```

All that `sa.Index` can do works here, such as several columns, or
`postgresql_where=` for a part of the rows. When a column gets another name,
the import fails, so an index can't go out of date unseen.

Once `indexes.py` is imported, the indexes belong to the tables, and
`metadata.create_all` creates them along with each new table. If you use
`sql/mart.sql` and not the module, keep the `CREATE INDEX` statements in a SQL
file of your own and run it after the load.

What helps differs from one database to the next:

- **PostgreSQL** has
  [no index on a foreign key](https://www.postgresql.org/docs/current/ddl-constraints.html)
  unless you make one. Start with the foreign keys of a large fact that people
  filter by.
- **SQL Server** has columnstore indexes, which
  [Microsoft recommends](https://learn.microsoft.com/en-us/sql/relational-databases/indexes/columnstore-indexes-design-guidance)
  for a star schema.
- **DuckDB** says that
  [its indexes don't make a join or a sum faster](https://duckdb.org/docs/current/guides/performance/indexing).
- **Snowflake** takes an index on a
  [hybrid table](https://docs.snowflake.com/en/user-guide/tables-hybrid-index) only.

## Add a hierarchy

A dimension can say how people drill down in it, from coarse to fine. Add this
to `tables/customer.yaml`:

```yaml
hierarchies:
  geography: country > region > customer_number
```

The site shows the path, and `sql/expectations.sql` gains a query that finds
each customer with a region and no country.

There is more to it than a list of columns. Weeks don't fit in months, two
products may share a name, and a snowflaked dimension reaches its levels
through a foreign key. [Concepts](concepts.md#hierarchies-how-a-dimension-is-drilled)
covers those, and `examples/snowflake` uses all of them.

## Share dimensions between marts

Two marts can only be compared by customer when they use the same *Customer*.
Keep such conformed dimensions in a project of their own, and name its folder in
the `varda.yaml` of each mart:

```yaml
shared: [../conformed]
```

If your marts are separate Python packages, name [an installed
package](table-files.md#from-an-installed-package) instead of a folder.

[Sharing conformed dimensions](table-files.md#sharing-conformed-dimensions)
says what a mart gets, and how to generate SQL for a database where they
already exist.

## Move from hand-written tables

If you have the tables in SQLAlchemy or in a DuckDB database already, you can
move to the generated ones a few at a time, such as one folder after another.
Describe them all first, and generate them all. A generated table that no code
uses yet does no harm, so don't mark it as a [draft](table-files.md#drafts): a
draft is unfinished, and is checked less.

### Import them

Varda writes the first version of the table files. Install it in the environment
your tables are used in. For a DuckDB database, name the file:

```console
$ varda import duckdb warehouse.duckdb --out my-mart
$ varda check my-mart
```

The database is opened to read only, and no row of it is read. DuckDB lets
nobody in while another program writes to the file, so wait for your pipeline,
or import a copy. If the tables are in several schemas, choose one with
`--schema`. It needs DuckDB 1.1 or later.

For tables in SQLAlchemy, name the module and the `MetaData` in it:

```console
$ varda import sqlalchemy legacy:metadata --out my-mart
$ varda check my-mart
```

With `legacy:Base`, a declarative base, the docstrings of the classes become
descriptions too. The module is imported, so whatever it does on import happens.

**What the tables say comes over**: names, types, `NOT NULL`, keys, references,
code lists, bounds and comments. Names of another convention become
[`naming:`](table-files.md#name-the-keys) or a `physical_name:`.

If varda wrote the comments, their sentences go back into the fields they came
from: the unit, the additivity, the grain, the names of the codes. What a term of
a vocabulary means stays in the description. Take it out when you link the term,
or the comment says it twice.

**What they don't say stays empty**, and `varda check` asks for it: the fact
type, the grain in words, the SCD type, and over what each measure may be summed.
Varda doesn't guess these. A stock level that is said to be additive passes every
check and gives wrong numbers. Nothing asks for
[hierarchies](#add-a-hierarchy), so add those yourself.

The command ends with a report:

| Under | What is there |
|---|---|
| *Inferred* | What follows from a name or a shape only, such as which tables are facts, which numbers are measures, and a key or a reference that the database doesn't declare. Look at each |
| *Changed* | What varda has in another way. `SMALLINT` becomes `integer`, for example, and a fact's primary key becomes a unique key |
| *Left behind* | What a table file has no place for, such as [indexes](#add-indexes), views, defaults, other `CHECK` constraints, and `info`. Put metadata of your own in [`fields/`](table-files.md#your-own-metadata) |

A table made with `CREATE TABLE … AS` declares no keys, as is usual in DuckDB. A
dimension's key is then found by its name, such as `customer_key`, and so are the
references to it. `varda check` asks for the natural keys and the grain.

Tables without `dim_` or `fct_` in their name are told apart by their foreign
keys, or else by the names of their columns:

- A table is a dimension if another one has its key, such as `customer_id` for
  `customers`.
- It is a fact if it has the key of another table and nobody has its own. It is
  one too if it has a date in its primary key and amounts in its rows.

In a fact, a whole number whose name ends in a word such as `index`, `sequence`,
`rank`, `position` or `month` becomes a degenerate dimension, and not a measure:
nobody adds those up. If one of them is an amount, move it to `measures:`.

Names are compared as words. `ProductKey` is read as `product_key`, and letters
that a table puts before its columns are left out: `ss_item_sk` in `store_sales`
leads to `i_item_sk` in `item`. An abbreviation is not always understood, such as
`addr` for `address`.

The report gives the reason for each. If a table is of the other kind, change the
first word of its file, and put its columns under the headings of that kind. DuckDB
also has lists and structs, for which varda has [no type](concepts.md#types). Such
a column has none in the table file until you choose one, or take it out.

In a Git repository, `varda upgrade my-mart --add` then adds the workflow that
checks each pull request.

This is for once. It never writes into a folder that has something in it, and
from then on you change the table files. An AI assistant can help to fill in what
is missing, but read its answers: it sees the same names as you.

### Use the names of the database

A table and its columns need the names they have in the database. The import has
seen to that. If you write the files yourself:
[`naming:`](table-files.md#name-the-keys) says how your keys are called,
`--schema` which schema they are in, and `physical_name:` any other name.

If your codes are stored as PostgreSQL enums, generate with `--enums native`, and
give each type the name it has. For a class `CustomerId`, SQLAlchemy has made
`customerid`, and varda's own name would be `customer_id`. So write
[`physical_name: customerid`](table-files.md#name-the-type-of-a-code-list) in the
code list. This lists the types, and how many columns use each:

```sql
SELECT n.nspname AS schema, t.typname AS type, count(c.oid) AS columns
FROM pg_type AS t
JOIN pg_namespace AS n ON n.oid = t.typnamespace
LEFT JOIN pg_attribute AS a
    ON a.atttypid IN (t.oid, t.typarray) AND NOT a.attisdropped
LEFT JOIN pg_class AS c ON c.oid = a.attrelid AND c.relkind IN ('r', 'p')
WHERE t.typtype = 'e'
GROUP BY n.nspname, t.typname
ORDER BY n.nspname, t.typname;
```

Do this before `create_all()`: that makes every type it doesn't find, also when
all the tables are there. A type with 0 columns may be left from such a run.
`DROP TYPE` removes it, and refuses while something still uses it.

If some codes are a type and others are text, write
[`storage:`](table-files.md#store-one-code-list-in-another-way) in the code lists
that differ from the rest.

### Compare them with the database

**A DuckDB database** has a command of its own:

```console
$ varda compare warehouse.duckdb my-mart
```

It names each table that isn't there, and each column, type, `NOT NULL`, key,
foreign key, code list and bound that is another one. It fails on a difference,
so CI or your pipeline can run it. It only reads, and it reads no rows. The order
of the columns doesn't count, nor do names in capitals.

Keys and checks are compared as far as [your options](#set-the-options-once) ask
the database to hold them. If your pipeline makes its tables with
`CREATE TABLE … AS`, set `constraints: none`, and run `sql/assertions.sql` after
each load. `NOT NULL` is compared in any case.

What can't agree is named and is no difference: a column of a type that a table
file doesn't have, such as a list or `HUGEINT`, and a table that only the database
has. Of a view, only the columns are compared.

**For another database**, [Alembic](https://alembic.sqlalchemy.org) says where a
generated table differs from the real one. This only reads:

```python title="compare.py"
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

import mart


def in_schema(name, kind, parents):
    return kind != "schema" or name == mart.metadata.schema


options = {"include_schemas": True, "include_name": in_schema}
with engine.connect() as connection:
    context = MigrationContext.configure(connection, opts=options)
    for difference in compare_metadata(context, mart.metadata):
        print(difference)
```

`remove_table` is a table that you haven't described, or one with another name.
`modify_type` between two enums with the same codes is a type with another name.
Correct the name, and don't run that migration: Alembic changes the column, but
doesn't make the new type.
Alembic
[doesn't see everything](https://alembic.sqlalchemy.org/en/latest/autogenerate.html#what-does-autogenerate-detect-and-what-does-it-not-detect):
compare the primary keys and `CHECK` constraints yourself.

### Choose which one counts

Put both in one `metadata`, with a list of what has moved. Here `legacy` is your
own module:

```python title="tables.py"
import sqlalchemy as sa

import legacy
import mart

MOVED = [
    mart.dim_customer,
]

metadata = sa.MetaData(schema=mart.metadata.schema)
for table in MOVED:
    table.to_metadata(metadata)
for table in legacy.metadata.tables.values():
    if table.key not in metadata.tables:
        table.to_metadata(metadata)
```

Let your code and Alembic's `target_metadata` use this `metadata`, as in
`metadata.tables["mart.dim_customer"]`. Foreign keys work between the two kinds,
so the order in which you move them doesn't matter. To move a table, add it to
the list. When `legacy` has nothing left that isn't in it, use `mart` itself and
delete both files.

Don't run `sql/mart.sql` on that database: it creates every table, also those
that are there.

A table that stays another team's is not one to move. See
[When they are already in the
database](table-files.md#when-they-are-already-in-the-database).

## Change a table that has data

When you change a table file, `sql/mart.sql` changes, and the tables in your database
don't. `varda compare` [says what is different](#compare-them-with-the-database). What
to do about it depends on who watches the keys. This section is about DuckDB.

**If the database holds the keys**, which is the default, DuckDB refuses many changes to
a table that another table refers to:

| Change | `ALTER TABLE` |
| --- | --- |
| A new column that may be empty | works |
| Another type for a measure | works; fewer decimals round your numbers without a warning |
| A longer `text(…)` | isn't needed: DuckDB doesn't hold a text to its length |
| A new column that is required | refused in a dimension that a fact links to |
| Another type or name for an attribute, or one less | the same |
| Type 1 becomes type 2 | the same |
| A new code in a code list, or another bound | not possible: a `CHECK` can't be changed |
| A new dimension in a fact | the column works, its foreign key can't be added |

For the rest, [make the database again](#make-it-again-with-its-rows).

**If your tables change often**, set `constraints: asserted` in `varda.yaml`. The
database then keeps its primary keys, and has no foreign keys, unique keys or checks.
Each of these changes is an `ALTER TABLE`, or nothing at all for a code. Run
`sql/assertions.sql` after each load, because nothing else finds a wrong key. A
database that has its keys already loses them by making it again once.

**If your tables are large**, do the same. DuckDB keeps an index for each key, and
looks up every row that you load. For the 23.5 million rows of TPC-DS we measured:

| `constraints` | Load | File |
| --- | --- | --- |
| `enforced`, the default | 51 seconds | 2.0 GB |
| `asserted` | 3 seconds | 340 MB |

All 162 queries of `sql/assertions.sql` together then took about a second.

Put the statements of one change between `BEGIN` and `COMMIT`. If one fails, `ROLLBACK`
undoes the others.

### Make it again with its rows

This makes a new file with the new tables, and copies the rows by the names of their
columns. It only reads the old file. For 800,000 rows it takes a few seconds. Stop your
pipeline first, or the rows that it adds in the meantime are missing.

```python title="rebuild.py"
import pathlib
import sys

import duckdb

BEFORE, AFTER = pathlib.Path("before.duckdb"), pathlib.Path("after.duckdb")
TABLES = pathlib.Path("out/sql/mart.sql")
# Where a column gets its values, if the old table has none of that name.
FROM = {
    "dim_customer.segment": "customer_group",  # this was its name
    "dim_customer.channel": "'unknown'",  # it is new, and required
}
# The columns that go away on purpose.
GONE = {"dim_customer.fax"}


def one(query):
    """Run a query that answers with one number."""
    return con.execute(query).fetchone()[0]


def tables(database):
    """Give the columns of each table, in the order they were made."""
    found = con.execute(
        "SELECT table_name, list(column_name ORDER BY column_index)"
        " FROM duckdb_columns() JOIN duckdb_tables()"
        " USING (database_name, schema_name, table_oid, table_name)"
        " WHERE database_name = ? AND schema_name = 'mart'"
        " GROUP BY table_oid, table_name ORDER BY table_oid",
        [database],
    )
    return dict(found.fetchall())


def copy(table, columns):
    """Copy the rows; in a tree, those whose parent is there already."""
    values = [FROM.get(f"{table}.{c}", f'"{c}"') for c in columns]
    names = ", ".join(f'"{c}"' for c in columns)
    rows = f"SELECT {', '.join(values)} FROM before.mart.{table}"
    parents = con.execute(
        "SELECT constraint_column_names[1], referenced_column_names[1]"
        " FROM duckdb_constraints() WHERE database_name = ?"
        " AND table_name = ? AND referenced_table = table_name",
        [AFTER.stem, table],
    ).fetchall()
    if parents:
        key = parents[0][1]
        rows = f"SELECT * FROM ({rows}) AS r({names}) WHERE {key} NOT IN"
        rows += f" (SELECT {key} FROM mart.{table})"
        for parent, _ in parents:
            rows += f" AND ({parent} IS NULL OR {parent} = {key} OR {parent}"
            rows += f" IN (SELECT {key} FROM mart.{table}))"
    while one(f"INSERT INTO mart.{table} ({names}) {rows}") and parents:
        pass


if AFTER.exists():
    sys.exit(f"{AFTER} is there already")
con = duckdb.connect(str(AFTER))
con.execute(TABLES.read_text(encoding="utf-8"))
con.execute(f"ATTACH '{BEFORE}' AS before (READ_ONLY)")
old, new = tables("before"), tables(AFTER.stem)

lost = {f"{t}.{c}" for t in new for c in old.get(t, ()) if c not in new[t]}
lost -= GONE | {f"{t.split('.')[0]}.{name}" for t, name in FROM.items()}
if lost:
    con.close()
    AFTER.unlink()
    sys.exit(f"say in FROM or GONE what happens to: {', '.join(sorted(lost))}")

for table, columns in new.items():
    if table not in old:
        continue
    said = [c for c in columns if f"{table}.{c}" in FROM]
    same = [c for c in columns if c in old[table] and c not in said]
    copy(table, same + said)
    names = ", ".join(f'"{c}"' for c in same)
    other = one(
        f"SELECT count(*) FROM (SELECT {names} FROM before.mart.{table}"
        f" EXCEPT ALL SELECT {names} FROM mart.{table})"
    )
    print(f"{table}: {other} rows are missing or have another value")

# With `surrogate-keys: sequence`, go on after the highest key.
for table, column, default in con.execute(
    "SELECT table_name, column_name, column_default FROM duckdb_columns()"
    " WHERE database_name = ? AND column_default LIKE 'nextval(%'",
    [AFTER.stem],
).fetchall():
    highest = one(f"SELECT max({column}) FROM mart.{table}") or 0
    one(f"SELECT max({default}) FROM range({highest})")

print("not copied:", ", ".join(sorted(old.keys() - new.keys())) or "nothing")
con.close()
```

1. Say in `FROM` and `GONE` what varda can't know. A column that has another name is a
   column less and a new one, for `varda compare` too. If `FROM` doesn't say where it
   comes from, the script stops. Without that, the new one would be empty, and nothing
   would tell you.
2. Run it, and look at the rows with another value. After fewer decimals or a shorter
   code there are some, and otherwise there should be none.
3. Run `varda compare after.duckdb`, and the queries in `sql/assertions.sql` and
   `sql/expectations.sql`.
4. Give the new file the name of the old one, and keep the old one until you are sure.

Two things to know:

- **Views, and tables that aren't in your model, are not copied.** The script names those
  tables, and not the views.
- **The file can't be called `mart.duckdb`** if the schema is `mart`: DuckDB can't tell
  them apart.

When type 1 becomes type 2, the rows you have are the first versions. Say since when they
hold, and that they are the current ones:

```python
FROM = {
    "dim_customer.valid_from": "TIMESTAMP '1900-01-01'",
    "dim_customer.is_current": "true",
}
```

## In CI

```yaml
- run: pip install varda
- run: varda check --strict
- run: varda verify --out out
```

If you commit the generated files, `verify` keeps them honest. It generates as
`generate` would, writes nothing, and fails if a file under `--out` differs, is
missing, or is left over from a run that no longer produces it:

```console
$ varda verify --out out
out/sql/mart.sql differs

1 of 9 artifacts from 10 generators out of date; run `varda generate` with the same options to update them
```

`--diff` shows how each file would change. Line endings are not compared, and a
file no generator writes, such as a README beside the output, is left alone.

### Generated files in Git

Leave them out of Git if you can, and run `varda generate` where you build. That is
what we advise when several teams change one mart, because a file that no branch has
can't conflict. Code that imports the SQLAlchemy module doesn't need it in Git
either: [make the mart a package](#make-the-mart-a-python-package).

Commit them if the place where you build can't install varda, or if you want to see
in a pull request what a change does to the SQL.

Two branches that each add a table usually merge by themselves. They conflict
when the new tables come right after each other in a generated file. Don't solve
that by hand. Merge the table files, and generate the rest again:

```console
$ varda generate --out out
$ git add .
$ git merge --continue
```

`varda verify` in your CI fails when somebody forgets it.

Don't set `merge=union` for these files in `.gitattributes`. Git then reports a merge
without conflicts, but mixes the lines of the two tables, and the Python module no
longer works.

On GitHub, a line in `.gitattributes` for each generated file folds it up in a
review:

```text
out/** linguist-generated=true
src/warehouse/tables.py linguist-generated=true
```

### Make the mart a Python package

An ETL and an API that import the SQLAlchemy module can install it, as they install
SQLAlchemy itself. The package runs `varda generate` when it is installed, so Git has
only the table files:

```text
mart/
  varda.yaml
  tables/
  codes/
  pyproject.toml
  hatch_build.py
  .gitignore                # has /src/acme_mart/tables.py
  src/acme_mart/
    __init__.py             # from .tables import *
    py.typed                # empty: type checkers then read the module
    tables.py               # written by varda, not in Git
```

Say in `varda.yaml` where the module goes:

```yaml
output:
  sqlalchemy: src/acme_mart/tables.py
```

Then add the package, here with [Hatch](https://hatch.pypa.io/):

```toml title="pyproject.toml"
[build-system]
# One minor release for everybody, so that everybody gets the same module.
requires = ["hatchling", "varda~=0.12.0"]
build-backend = "hatchling.build"

[project]
name = "acme-mart"
version = "1.0"
description = "The tables of Acme's sales mart"
requires-python = ">=3.11"
dependencies = ["sqlalchemy>=2"]

[tool.hatch.build.targets.wheel]
packages = ["src/acme_mart"]
# Git ignores the module, and Hatch leaves out what Git ignores.
artifacts = ["src/acme_mart/tables.py"]

[tool.hatch.build.targets.wheel.hooks.custom]

# uv builds the package again when one of these changes.
[tool.uv]
cache-keys = [
    { file = "pyproject.toml" },
    { file = "varda.yaml" },
    { file = "tables/**/*.yaml" },
    { file = "codes/**/*.yaml" },
    { file = "fields/**/*.yaml" },
    { file = "meaning/**/*.json" },
]
```

```python title="hatch_build.py"
"""Write the SQLAlchemy module when the package is built or installed."""

import subprocess
import sys

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class Generate(BuildHookInterface):
    """Run ``varda generate``, which knows from varda.yaml where it goes."""

    def initialize(self, version, build_data):
        """Generate before Hatch collects the files."""
        varda = [sys.executable, "-m", "varda", "generate", self.root]
        subprocess.run([*varda, "--only", "sqlalchemy"], check=True)
```

[`examples/package`](https://github.com/mluttikh/varda/tree/main/examples/package) has
all of these files. Installing needs Python 3.11 or newer.

**When the ETL and the API are in the same repository**, let them use the package from
its folder. With uv, each says so in its own `pyproject.toml`:

```toml title="etl/pyproject.toml"
[project]
name = "etl"
version = "1.0"
requires-python = ">=3.11"
dependencies = ["acme-mart"]

[tool.uv.sources]
acme-mart = { path = "../mart", editable = true }
```

With pip, that is `pip install -e mart -e etl`. The code imports the tables by name:

```python
from acme_mart import fct_sale
```

After you change a table, or get somebody else's change, `uv sync` or `varda generate`
writes the module again. With pip, use `varda generate`.

**When they are in another repository**, build the package in CI and put it in your
company's package index. Everybody then chooses when to take a new version.

**In CI**, run `varda check --strict`, install the package and test the ETL and the API.
Leave `varda verify` out for a module that isn't in Git: there is nothing to compare.

**To move a module that is in Git now**, do it when few branches are open:

```console
$ git rm --cached mart/src/acme_mart/tables.py
$ echo "/src/acme_mart/tables.py" >> mart/.gitignore
```

A branch that also changed the module has one last conflict. Solve it with `git rm` on
the module. If your code keeps its old import path, let `output:` point there.

## Look after it

```console
$ varda doctor
$ varda upgrade
```

`doctor` says what to do about a project besides its tables: whether its
workflows install the varda you use, whether a vocabulary has a newer release,
and whether the website is where `varda.yaml` says. `upgrade` brings the
workflows that `init` wrote to your version. It shows what would change and
asks first, and leaves a workflow that you changed as it is, except for the
version of varda it installs.

Each command works on the project you are in. For another one, name its folder:
`varda check ../mart`, or `varda -C ../mart check`.

Exit codes are part of the contract: `0` success, `1` the model or the run
failed, `2` the invocation was wrong.

## Next

- [The building blocks of a star schema](building-blocks.md) — each word with an
  example, the mistake to watch for and its formal definition
- [Concepts](concepts.md) — what Varda means by grain, additivity, history and
  hierarchies
- [Table files](table-files.md) — folders, required fields, your own metadata,
  drafts and owners
- [Fields](reference/fields.md) — every word a file can say
- [Linking to a vocabulary](binding.md) — what the tables mean, and code lists
  from the vocabulary's terms
- [Give AI assistants the tables](agents.md) — so they write SQL that is right
- [Extending](extending.md) — fields, rules and generators for several projects

Four examples ship with the source. `examples/retail` is a flat star that
touches every part of the core. `examples/snowflake` has what a flat star has
no use for: dimensions that reference dimensions, and a dimension that two
sources identify differently. `examples/logistics` has folders, metadata of its
own and a vocabulary. `examples/package` is a small mart that other Python code
installs.
