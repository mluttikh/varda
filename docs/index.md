# Varda

**Star schemas as short YAML files: checked, documented, linked to your
vocabulary, and turned into SQL.**

!!! warning "Experimental"
    Varda is published so it can be tried, not because the design has
    settled. The format may still change in ways that break a model written
    against an earlier version. Pin `varda~=0.12.0` — see [Status](#status).

    A model from 0.4 or earlier is a LinkML schema. One command
    [converts it](migrating.md).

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

```console
$ varda check examples/retail
8 tables checked against 61 rules (varda 0.12.0): 0 errors, 0 warnings
```

[Get started](getting-started.md){ .md-button .md-button--primary }
[What the words mean](building-blocks.md){ .md-button }
[See every field](reference/fields.md){ .md-button }

## Two ways to write it

`varda edit` opens the project as a form in the browser. `varda schema` makes
an editor such as Visual Studio Code complete and explain the files. Both give
the same file, and saving in the form changes only the lines you changed, so
your comments and layout stay. See [Table files](table-files.md).

## What you get from it

**A documentation site.** `varda site` writes a page per table, the bus matrix,
the vocabulary and your own metadata.

**Ten generators** — `sql`, `docs`, `assertions`, `expectations`, `hints`,
`sqlalchemy`, `bindings`, `comments`, `binding_assertions` and `r2rml`. All
deterministic: the same model gives the same bytes, so the output can be
committed and compared.

**The model at runtime.** `sqlalchemy` writes SQLAlchemy Core tables that carry
what the model says in their `info`. Code can read `SEMI_ADDITIVE` over
`date_key` off a column and refuse the sum while the query is still being
built, with no Varda installed. [What `info` holds](sqlalchemy-info.md) is a
written contract.

**Three levels of enforcement** — `--constraints enforced` (the default),
`asserted`, `none`. A constraint claims something about the data *and* asks the
database to check it on every write. The checking is most of the cost of a bulk
load, and a lakehouse can't do it at all. The weaker levels stop the checking
without losing the claim, which moves into `sql/assertions.sql`. What no
constraint can state, such as a type-2 history without overlaps, is in
`sql/expectations.sql`, as queries of the same kind. What only looks wrong, such
as an amount that is repeated on each part of a whole, is in `sql/hints.sql`. That
file also shows how much of each column is empty, per year.

**Four dialects** for the DDL — `postgres` (the default), `duckdb`,
`snowflake`, `sqlserver`. Named rather than assumed, because there is no
neutral SQL: `TIMESTAMP` is a row-version counter in T-SQL.

**A link to your vocabulary.** `means:` says what a table or a column stands
for, in an RDF vocabulary whose release you pin. Varda checks each term, takes
code lists from it, and says what a new release changes. See
[Linking to a vocabulary](binding.md).

**Answers for AI assistants.** `varda mcp` serves the tables to an assistant
that writes SQL: the grain, the joins, what each code stands for, and whether a
measure may be summed. See [Give AI assistants the tables](agents.md), and
[where varda fits](semantic-layer.md) beside a semantic layer or an ontology.

## Sixty-one rules

A code says where to look:

| | |
| --- | --- |
| `P001`–`P004` | The files — a word that doesn't exist, a grain naming no column, a measure without its additivity, what is still missing, and an exemption that skips nothing |
| `P101`–`P102` | The example rows — two with the same grain, a value that doesn't fit its column |
| `V204`–`V208` | Grain — a column that locates no row or may be empty, and a number or link that determines nothing it could |
| `V304`–`V310` | Identity — a business key that repeats, two identities with nothing to tell them apart, a key that leads to a version |
| `V401`–`V411` | References — a fact without dimensions, a foreign key pointing at a fact, one typed unlike the key it names |
| `V503`–`V509` | History — a version column on a dimension that keeps no versions, a previous value of nothing |
| `V602`–`V610` | Hierarchies — a path of one level, a level nobody can read, a tree whose parent is no key into its own table |
| `V704`–`V713` | Measures — a decimal without its precision, a last value over two dimensions at once, a unit that is none |
| `V801`–`V808` | Names and types — two tables with one name in the database, a column narrower than its codes, bounds in the wrong order, JSON as a key |
| `V901`–`V913` | The vocabulary — a term it doesn't have, a retired one, a property of another kind of thing, a code list that disagrees with it |

[Browse the rules](reference/rules.md), each with its reasoning.

## The core is small on purpose

Varda knows facts, dimensions, bridges, grain, additivity, history and
hierarchies. It knows nothing of owners, source systems, cost centers or
retention, because those differ per organization. A project declares its own in
[a file of its `fields/` folder](table-files.md#your-own-metadata), without
code. What several projects share, or what needs rules or generators of its
own, goes in an [extension](extending.md).

## Why every measure states its additivity

A structural mistake usually breaks a query, and someone notices.

An additivity mistake returns a number that looks entirely reasonable and is
wrong, to someone who will act on it. Summing an account balance across time,
or averaging a ratio, produces output that passes every sanity check a person
applies by eye. That is why `additivity` is required on every measure, and why
a semi-additive measure must name the dimension it can't cross.

## Status

**0.12.0 — experimental.** The code is tested and the generators are
deterministic; what may still change is the format. Varda has been tried on
marts of public data, up to 800,000 rows, and not yet in production that we know
of. No third party has written an extension.

0.5 is the largest break so far: a model is no longer a LinkML schema, so
LinkML's own tools can't read it. [From 0.4 to 0.5](migrating.md) says what to
do, and the design notes say
[why](design.md#why-a-model-is-a-folder-of-table-files).

A rule code is never reused for a different rule. The numbers freeze at 1.0.
