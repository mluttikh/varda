# Varda

[![CI](https://github.com/mluttikh/varda/actions/workflows/ci.yml/badge.svg)](https://github.com/mluttikh/varda/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/varda)](https://pypi.org/project/varda/)
[![Python](https://img.shields.io/pypi/pyversions/varda)](https://pypi.org/project/varda/)
[![Docs](https://img.shields.io/badge/docs-mluttikh.github.io%2Fvarda-2F6B57)](https://mluttikh.github.io/varda/)
[![Status: experimental](https://img.shields.io/badge/status-experimental-orange)](#status)

**Star schemas as short YAML files: checked, documented, linked to your
vocabulary, and turned into SQL.**

> **Experimental.** Varda is published so it can be tried, not because the
> design has settled. The format may still change in ways that break a model
> written against an earlier version. Pin `varda~=0.11.0`.

> **Coming from 0.4?** A model is a folder of table files now, no longer a
> LinkML schema. One command converts it:
> [From 0.4 to 0.5](https://mluttikh.github.io/varda/migrating/).

A model is a folder with one file per fact, dimension or bridge, in the words
of dimensional modeling:

```yaml
fact: Sale
description: A line on a sales receipt.
fact_type: transaction
grain: one row per product per line of a sales receipt
grain_columns: [order_number, product]
dimensions:
  date: Date
  customer: Customer
  product: Product
degenerate_dimensions:
  order_number: text(20)
measures:
  quantity: {type: integer, unit: count, additivity: additive}
  unit_price:
    type: decimal(18,4)
    unit: EUR
    additivity: non_additive
    description: Price of one unit.
```

Write it by hand in an editor that completes and explains each word, or fill
in a form in the browser. Both give the same file. Varda then checks it and
generates from it:

```console
$ varda check examples/retail
8 tables checked against 61 rules (varda 0.11.0): 0 errors, 0 warnings

$ varda generate examples/retail --out out/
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

Full documentation: **<https://mluttikh.github.io/varda/>**

## Install

```console
uv tool install varda

varda init my-mart --title "My data mart"
cd my-mart
varda check
varda serve     # the website, still empty: Ctrl-C stops it
varda edit      # write tables in the browser
```

Python 3.11 or newer. The only dependency is PyYAML.

## What it gives you

**A form, and an editor that knows the words.** `varda edit` opens a project
in the browser. `varda schema` makes Visual Studio Code, and any other editor
that reads a JSON Schema, complete and explain the files. Saving in the form
changes only the lines you changed, so your comments and layout stay.

**A documentation site.** `varda site` writes one with a page per table, the
bus matrix, the vocabulary and your own metadata.

**Your own metadata, without code.** A file in the project's `fields/` folder
declares an owner, a source system or a retention period. From then on the form
asks for it, `varda check` checks it, and the site shows it and groups the
tables by it.

**A link to your vocabulary.** `means: acmeo:Shipment` says what a table or a
column stands for, in an RDF vocabulary whose release you pin. Varda checks
each term, brings code lists up to date, and says what a new release changes.
See [Linking to a vocabulary](https://mluttikh.github.io/varda/binding/).

**Answers for AI assistants.** `varda mcp` serves the tables to an assistant
that writes SQL: the grain, the joins, what each code stands for, and whether a
measure may be summed.
See [Give AI assistants the tables](https://mluttikh.github.io/varda/agents/).

**Conformed dimensions, shared.** A mart names another project's folder under
`shared:` and uses its dimensions as if they were its own.

**Sixty-one rules** that catch the mistakes worth catching. The code says where
to look:

| | |
| --- | --- |
| `P001`–`P004` | the files — a word that doesn't exist, a grain naming no column, a measure without its additivity, what is still missing, and an exemption that skips nothing |
| `P101`–`P102` | the example rows — two with the same grain, a value that doesn't fit its column |
| `V204`–`V208` | grain — a column that locates no row or may be empty, and a number that determines nothing it could |
| `V304`–`V310` | identity — a business key that repeats, two identities with nothing to tell them apart |
| `V401`–`V411` | references — a fact without dimensions, a foreign key pointing at a fact, one typed unlike the key it names |
| `V503`–`V509` | history — a version column on a dimension that keeps no versions, a previous value of nothing |
| `V602`–`V610` | hierarchies — a path of one level, a level nobody can read, a tree whose parent is no key into its own table |
| `V704`–`V713` | measures — a decimal without its precision, a last value over two dimensions at once, a unit that is none |
| `V801`–`V808` | names and types — two tables with one name in the database, a column narrower than its codes, bounds in the wrong order, JSON as a key |
| `V901`–`V913` | the vocabulary — a term it doesn't have, a retired one, a property of another kind of thing, a code list that disagrees with it |

Every measure has to say its additivity, because that is where the expensive
errors live. A structural mistake usually breaks a query. An additivity mistake
returns a number that looks reasonable and is wrong, to someone who will act on
it.

**Ten generators** — `sql`, `docs`, `assertions`, `expectations`, `hints`,
`sqlalchemy`, `bindings`, `comments`, `binding_assertions` and `r2rml` —
producing runnable DDL, a Markdown reference, the model's claims as queries
over the data, questions about amounts that may be counted twice, SQLAlchemy
Core tables, a manifest of what each table and column means, the same meanings
as the database's own comments, queries for where the data has not caught up
with the vocabulary, and a mapping to read the rows as RDF. All deterministic:
the same model gives the same bytes, so the output can be committed and
compared.

**The model reaches runtime.** `sqlalchemy` writes one `sa.Table` per table,
with what the model says in the `info` that SQLAlchemy stores and never
interprets. Code that holds the module, with no Varda installed, can refuse a
query before it runs:

```
sum(quantity_on_hand) grouped by ['product_key'] → REFUSED
    quantity_on_hand is SEMI_ADDITIVE over date_key
```

**Three levels of enforcement** — `--constraints enforced`, `asserted` or
`none`. A constraint is a claim about the data and an instruction to check it
on every write. Checking takes most of the time of a bulk load, and some
warehouses can't do it at all. What the database stops policing moves into
`sql/assertions.sql`, which runs once per load and reports what it finds.

**Four dialects** — `postgres`, `duckdb`, `snowflake` and `sqlserver`.

## Extending it

Varda's core is small on purpose. What is specific to one project goes in its
`fields/` folder. What several projects share, or what needs a rule or a
generator of its own, goes in an extension: a Python package that imports
`varda.ext` and nothing else.

```python
@RULES.rule("ACME101", "error", "Every fact says how long its rows are kept")
def acme101(model):
    for table in model.facts:
        if table.annotations.of("acme").get("retention_days") is None:
            yield Finding(table, "no retention_days under acme:")
```

**One party, one namespace; extensions add, they never redefine.** An extension
may add fields, rules, generators and claims under its own name. It may not
change what `semi_additive` means. See
[Extending](https://mluttikh.github.io/varda/extending/), and
`tests/fixtures/acme_ext/` for a complete example.

## Commands

| | |
| --- | --- |
| `varda init FOLDER --title TITLE` | start a project |
| `varda check` | say what is wrong, with the file and the line; `--strict` fails on warnings too, `--skip-imported` leaves shared tables to their owner |
| `varda serve` | show the website in the browser |
| `varda edit` | edit the project in the browser |
| `varda doctor` | look at the workflows, the vocabulary and the website |
| `varda upgrade` | bring the workflows varda made to this version |
| `varda schema` | make an editor complete and explain the files |
| `varda generate --out DIR` | check, then write the SQL and the rest; `--force` to generate from a model with errors |
| `varda verify --out DIR` | fail if the files under `DIR` are not what `generate` would write; `--diff` shows how |
| `varda site --out DIR` | write the documentation site; `--editor` puts the form on it too, to propose a change from the browser |
| `varda codeowners` | have GitHub ask a table's owner to review its changes |
| `varda bind pull NAME [VERSION]` | pin a release of a vocabulary, and say what it changes; `--check` says whether there is a newer one |
| `varda bind enums [TERM]` | bring the code lists up to date, or make one from a term |
| `varda bind suggest` | propose a term for what has none, each with its reason |
| `varda bind fix` | write the new name of each term that was renamed |
| `varda rules` | list every rule, `-v` for the reasoning |
| `varda explain WORD` | say what a word (`grain`) or a rule (`V204`) means, and where it is explained in full |
| `varda ext` | describe the active extensions |
| `varda import sqlalchemy MODULE:NAME --out FOLDER` | write table files from tables you have in SQLAlchemy, and list what they don't say |
| `varda import duckdb FILE --out FOLDER` | the same, from the tables in a DuckDB database |
| `varda compare FILE` | say where a DuckDB database differs from the tables of the model |
| `varda convert MODEL --out FOLDER` | turn a LinkML model of Varda 0.4 or earlier into table files; needs `pip install "varda[linkml]"` |

Each works on the project you are in. For another one, name its folder after the
command, or before it with `-C`.

Exit codes are part of the contract: `0` success, `1` the model or the run
failed, `2` the invocation was wrong.

## Status

**0.11.0 — experimental.** Published so it can be tried, not because the design
has settled. It has been tried on marts of public data, up to 800,000 rows,
and not yet in production that we know of. No third party has written an extension.
Pin it:

```
varda~=0.11.0
```

0.5 is the largest break so far. Until 0.4 a model was a LinkML schema with
annotations. Now it is a folder of table files, and LinkML's own tools, such as
`gen-owl` and `gen-pydantic`, can't read it. `varda convert` turns an old model
into a new one and says what it changed or left behind. If you need the LinkML
tools, stay on `varda~=0.4.0`. [Why the format
changed](https://mluttikh.github.io/varda/design/#why-a-model-is-a-folder-of-table-files)
is in the design notes.

A rule code is never reused for a different rule. The numbers freeze at 1.0.

## Building the documentation

```console
pip install -e ".[docs]"
python scripts/gen_reference.py
zensical serve
```

Then open <http://localhost:8000>. With `uv`, nothing needs installing first:

```console
uv run python scripts/gen_reference.py
uv run --extra docs zensical serve --open
```

If port 8000 is taken, add `-a localhost:8010`.

The fields, rules and command-line pages are generated from the package into a
git-ignored `docs/reference/`, so they can't drift from the code. Run the script
again after changing the code.

To build the static site the way CI does:

```console
python scripts/gen_reference.py
zensical build --clean --strict
```

## License

MIT.
