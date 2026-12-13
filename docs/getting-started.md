# Getting started

## Install

```console
pip install varda
```

Python 3.11 or newer. The only runtime dependency is `linkml-runtime`.

## Annotate a model

Varda reads an ordinary LinkML schema. Classes carrying `varda:` annotations
are tables; anything else in the file is left alone.

```yaml title="mart.yaml"
id: https://example.org/mart
name: mart
prefixes:
  linkml: https://w3id.org/linkml/
  varda: https://w3id.org/varda/
default_prefix: mart
default_range: string
imports:
  - linkml:types

classes:

  DimCustomer:
    annotations:
      varda:role: DIMENSION
      varda:scd: TYPE_2
    attributes:
      customer_key:
        range: integer
        annotations:
          varda:role: SURROGATE_KEY
      customer_id:
        required: true
        annotations:
          varda:role: NATURAL_KEY
      country:
        annotations:
          varda:role: ATTRIBUTE
      region:
        annotations:
          varda:role: ATTRIBUTE
      valid_from:
        range: datetime
        annotations:
          varda:role: VERSION_START
      is_current:
        range: boolean
        annotations:
          varda:role: IS_CURRENT

  FctOrder:
    annotations:
      varda:role: FACT
      varda:fact_type: TRANSACTION
      varda:grain: [order_line]
      varda:grain_statement: one row per line of a customer order
    attributes:
      order_line:
        required: true
        annotations:
          varda:role: DEGENERATE_DIMENSION
      customer_key:
        range: integer
        required: true
        annotations:
          varda:role: FOREIGN_KEY
          varda:references: DimCustomer
      net_amount:
        range: decimal
        unit:
          symbol: EUR
        annotations:
          varda:role: MEASURE
          varda:additivity: ADDITIVE
          varda:precision: 18
          varda:scale: 2
```

Three things are doing the work here. `varda:role` on the class says what the
table *is*; `varda:role` on each column says what the column *is*; and the
grain pair says what one row of the fact represents — `varda:grain` as the
columns at which rows are unique, `varda:grain_statement` as the sentence.

!!! tip "The grain is the most valuable thing in the file"
    A fact table whose grain nobody can state in one sentence is one whose
    double counting nobody can rule out. If it takes two sentences, the table
    is usually doing two jobs.

    The two halves check each other. The columns make the claim testable —
    they become a `UNIQUE` constraint in the generated DDL, and a query in
    the generated assertions — and the sentence carries the intent a column
    list cannot.

## Check it

```console
$ varda check mart.yaml
2 tables checked against 82 rules (varda 0.4.0): 0 errors, 0 warnings
```

Introduce a mistake — misspell `varda:grain` as `varda:grian`, say — and:

```console
$ varda check mart.yaml
ERROR V001  FctOrder
        unknown table annotation 'varda:grian'; declare it in varda.yaml or fix the typo
ERROR V201  FctOrder
        no varda:grain; name the columns at which rows are unique

2 tables checked against 82 rules (varda 0.4.0): 2 errors, 0 warnings
```

`--strict` also fails on warnings, and on an exemption that names a rule
nobody registers — a suppression that has outlived the rule it suppressed.

## Generate from it

```console
$ varda generate mart.yaml --out out/
wrote out/docs/model.md
wrote out/sql/mart.sql

2 artifacts from 2 generators
```

Generation **fails closed**, twice over. The model is checked first and
errors refuse the run, because artifacts built from a model that does not
conform look finished and are not — a grain naming a column that does not
exist emits a table with no uniqueness at all. Then every generator runs and
every result is collected before a single byte is written, so a generator
that raises leaves no partial output tree behind. A half-generated estate is
worse than none: it looks complete, and the stale parts are the ones nobody
thinks to check.

`--force` generates regardless, for somebody mid-refactor who wants to see
the output. `--strict` refuses on warnings too, and `--exempt` skips a rule,
both meaning exactly what they mean to `check`.

Output is deterministic. Nothing is timestamped and nothing depends on the
environment, so the same model produces the same bytes and generated files
can be committed and diffed like any other source.

`--dialect` says which database the DDL is for — `postgres` by default, or
`duckdb`, `snowflake`, `sqlserver`. Worth setting rather than leaving: SQL
Server has no `BOOLEAN` and reads `TIMESTAMP` as a row-version counter with
no date in it, so `valid_from` on a type-2 dimension generated as PostgreSQL
would hold a number there.

```console
$ varda generate mart.yaml --out out/ --dialect sqlserver
```

A run's options decide what is written, so `verify` has to be given the
same ones as the `generate` that wrote the files, every time. Set them once
in `varda.toml` instead, under the flags' names, and neither command needs
them:

```toml title="varda.toml"
[options]
dialect = "duckdb"
schema = ""
constraints = "asserted"
surrogate-keys = "sequence"
enums = "native"
```

The keys are `schema`, `dialect`, `constraints`, `checks`, `surrogate-keys`,
`enums` and `imported-in`. A flag given on the command line overrides the file for
that run. `--out`, `--only`, `--strict` and the others stay flags: they
decide where a run writes or whether it may, not what it writes.

Each file goes under `--out` by default. When a file has a reader that looks
somewhere else, `[output]` in `varda.toml` moves it there. Two examples: a
module your loaders import from a package, and a page your docs site
builds. Each key is a generator, by the name `--only` takes, and each
value is where its output goes, relative to `varda.toml`:

```toml title="varda.toml"
[output]
sqlalchemy = "src/warehouse/tables.py"
docs = "site/reference/model.md"
```

```console
$ varda generate mart.yaml --out out/
wrote out/sql/mart.sql
...
wrote site/reference/model.md
wrote src/warehouse/tables.py
```

`verify` looks for each file where `[output]` put it, so one `generate`
and one `verify` cover all of them, from any directory. A file you write
yourself beside a moved one, such as an `__init__.py`, is left alone.

Every generator Varda ships writes one file. An extension's generator
may write a directory of files, one per table, which moves as a whole to a
directory: `acme-pages = "site/tables/"`. One that writes several
separate files gets a table of its own, naming where each goes:

```toml title="varda.toml"
[output.acme-export]
"acme/inventory.csv" = "data/inventory.csv"
"acme/summary.md" = "docs/summary.md"
```

Varda refuses an `[output]` that cannot work before it generates anything:

- a name no generator has, or a file the generator doesn't write;
- a single path for a generator that writes several files;
- a target outside the directory `varda.toml` is in;
- a file moved to a directory, or a directory to a file;
- two files moved onto one.

A move onto a file still under `--out` is refused when the run starts, and
nothing is written.

## Share tables between models

Several marts often use the same conformed dimensions, such as a date or a
customer. Declare them once in a schema of their own, and import it by name.
When it ships in a Python package, `[importmap]` finds it where the package
is installed:

```toml title="varda.toml"
[importmap]
core = "pkg:core_models/linkml/core"
```

```yaml title="mart.yaml"
imports:
  - linkml:types
  - core
```

`pkg:` names a package and a path inside it. The YAML must be installed
with the package, as package data. A value without `pkg:` is a path
relative to `varda.toml`, such as `"../shared/core"`. Either may leave off
`.yaml`. `varda importmap --json` includes these names, for LinkML's own
generators.

The imported tables are the model's tables: every rule checks them, and a
finding about one says which file declared it. By default every run
creates them too, in its own schema. When they already exist somewhere
else, say where with `--imported-in`, as a schema or a database and a
schema. Here, one DuckDB file holds the conformed dimensions, and another
mart attaches it as `core`:

```console
$ varda generate mart.yaml --dialect duckdb --imported-in core.main
```

The run then creates only the mart's own tables. A foreign key into an
imported table becomes a comment rather than a `FOREIGN KEY`, because no
database enforces a key into another one. `sql/assertions.sql` checks it
instead, joining `"core"."main"."dim_date"`. The SQLAlchemy module leaves
the imported tables out of its `metadata`, and the key column's
`info["referenced_in"]` says where the join goes. Comments, expectations
and the bindings manifest cover only the mart's own tables, and name an
imported one where it is. Pass the same flag to `verify`.

## Add a drill path

A dimension can say how it is drilled. Add this to `DimCustomer`, coarsest
level first:

```yaml
    annotations:
      varda:role: DIMENSION
      varda:scd: TYPE_2
      varda:hierarchies:
        - name: geography
          levels: [country, region, customer_id]
```

Regenerate, and `out/docs/model.md` gains a line:

```
- **Drill path** (geography): `country` → `region` → `customer_id`
```

Varda checks that the levels are real columns, distinct, at least two of
them, and the kind of column a reader can drill. The part that matters most —
that every member has a parent, and only one — is a claim about data, so it
is checked against the data: `sql/expectations.sql` reports a row holding a
level without the one above it, and, where the hierarchy says `strict: true`,
a member found under two parents.

Optional, and there is more to it than a list of columns: weeks do not nest
inside months, a level's name is not always what tells its members apart, and
a snowflaked dimension reaches through a foreign key to find something
readable. [Concepts](concepts.md#hierarchies-how-a-dimension-is-drilled)
covers those, and `examples/snowflake.yaml` is a model that uses all of them.

## In CI

```yaml title=".github/workflows/model.yml"
- run: pip install varda
- run: varda check mart.yaml --strict
- run: varda verify mart.yaml --out out/
```

If you commit the generated files, `verify` keeps them honest. It
generates exactly as `generate` would with the same flags and the same
`[options]`, writes nothing,
and fails if anything under `--out` differs, is missing, or is left over from
a run that no longer produces it:

```console
$ varda verify mart.yaml --out out/
out/sql/mart.sql differs

1 of 8 artifacts from 8 generators out of date; run `varda generate` with the same options to update them
```

Files moved by `[output]` are compared where they are. `--diff` prints
how each file would change. Line endings are not compared,
so a checkout with CRLF passes, and files no generator declares, such as a
hand-written README beside the output, are left alone.

Exit codes are part of the contract: `0` success, `1` the model or the run
failed, `2` the invocation was wrong.

## Next

- [Concepts](concepts.md) — what Varda means by grain, role, additivity and SCD
- [Vocabulary](reference/vocabulary.md) — all twenty-one annotations
- [Binding to an ontology](binding.md) — code lists from the ontology's terms
- [Extending](extending.md) — adding your organization's own metadata

Two worked models ship with the source. `examples/retail.yaml` is a flat star
touching every part of the core; `examples/snowflake.yaml` carries the forms a
flat star has no use for — dimensions referencing dimensions, levels that
reach through a foreign key, and a dimension two sources identify
differently.
