# Extending

Varda's core is small on purpose. Cost centers, retention, data
classification, ownership — these differ per organization, and none of them
belong in Varda.

Most of it takes no code. A file in a project's `fields/` folder
[declares your own metadata](table-files.md#your-own-metadata), and from then on
the form asks for it, `varda check` checks it and the site shows it.

An *extension* is a Python package, for what a file in one project can't do:

- the same fields in several projects;
- rules of your own;
- generators of your own;
- claims about the data, checked by a query.

It imports `varda.ext` and nothing else from Varda.

## Fields

An extension brings a file in the same language as a project's `fields/`:

```yaml title="acme_ext/fields.yaml"
title: Acme
help: How Acme runs its tables.

table:
  cost_center:
    title: Cost center
    required: true
    help: The cost center that pays for this table's storage.
  retention_days:
    title: Retention
    type: integer
    help: How many days rows are kept before they are deleted.

column:
  sensitivity:
    title: Sensitivity
    help: Acme's data classification.
    choices:
      public: May leave Acme.
      internal: Acme staff only.
      restricted: Named access list only.
```

And a module that exports the extension:

```python title="acme_ext/__init__.py"
import pathlib

from varda.ext import Extension

EXTENSION = Extension(
    name="acme",
    prefix="acme",
    version="1.2.0",
    fields=pathlib.Path(__file__).parent / "fields.yaml",
    package="acme_ext",
)
```

Ship the YAML with the package, as package data. A project then names the
module in its `varda.yaml`:

```yaml
extensions: [acme_ext]
```

Or advertise it as an entry point, and it is active in every project on a
machine where it is installed:

```toml title="pyproject.toml"
[project.entry-points."varda.extensions"]
acme = "acme_ext:EXTENSION"
```

A table gives the values under the extension's prefix:

```yaml
fact: Sale
acme: {cost_center: CC-4471, retention_days: 90}
```

They are checked, completed, asked for in the form and shown on the site, just
as Varda's own are:

```console
$ varda check my-mart
ERROR P001  tables/store.yaml:17 acme.cost_centre
        there is no field cost_centre in Acme; did you mean cost_center?
ERROR P001  tables/store.yaml:17 acme.retention_days
        thirty is not a whole number
```

A project's `requirements:` and `defaults:` work for them too. The values reach
the generated files: `docs/model.md` lists them with the table, and
`python/mart.py` has them in `table.info["extensions"]["acme"]`, for code that
runs without Varda. [The `info` contract](sqlalchemy-info.md) lists every key.

## Adding rules

```python title="acme_ext/__init__.py"
import pathlib
from collections.abc import Iterator

from varda.ext import Extension, Finding, Model, RuleSet

RULES = RuleSet(tag="ACME")


@RULES.rule("ACME101", "error", "Every fact says how long its rows are kept")
def acme101(model: Model) -> Iterator[Finding]:
    for table in model.facts:
        if table.annotations.of("acme").get("retention_days") is None:
            yield Finding(
                table,
                "no retention_days under acme:; a fact grows until somebody "
                "says when its rows go",
            )


EXTENSION = Extension(
    name="acme",
    prefix="acme",
    version="1.2.0",
    fields=pathlib.Path(__file__).parent / "fields.yaml",
    rules=RULES,
    package="acme_ext",
)
```

Write a rule for what a field can't declare. That every table names a cost
center is `required: true` in the file. That only *facts* need a retention
period in every project is a condition on the kind of table, so it is a rule.

A rule yields what is wrong and with what: the table, column, hierarchy or
unique key, and a message. The code and severity are the decorator's, and Varda
adds them, along with the file and the line.

Every rule code must begin with the extension's tag, which defaults to the
prefix in capitals. A rule code ends up in commit messages and in lists of
skipped rules, so one code may never mean two things.

## Reading the model

A rule and a generator both walk a `Model`: frozen data, read once.
`model.tables` are sorted by name, each table's `columns` include the ones Varda
adds, and the selections a rule usually wants are already there:
`model.facts`, `table.foreign_keys`, `table.measures`, `table.versioning`.

The model speaks of columns where a file speaks of roles. The reference
`customer: Customer` is a column `customer_key` with the role `FOREIGN_KEY`.

An extension reads its own values with `annotations.of`, which sees nothing
outside its prefix. The files in a project's `fields/` are read the same way, by
the name of the file:

```python
table.annotations.of("acme").get("cost_center")
column.annotations.of("acme").get("sensitivity")
table.annotations.of("ownership").get("owner")
```

A name in a file that should lead to something, such as a foreign key's target
or a grain column, is a `Ref`: the name, and the element it resolved to, or
`None`. A model with errors is still read, so a rule can say what is wrong with
it.

What an element *means* is there too:

```python
table.uri  # the term from `means:`, or None
table.mappings.close  # from `means: {close: …}`; also exact, related, …
table.unbound  # why there is none: PENDING for `wanted`, TECHNICAL, …
table.wanted  # what the term it asks for should mean
column.unit_of_measure  # every part of `unit`; column.unit is its label
model.enum("TransportModeCode")  # a code list, and the meaning of each code
model.expand("acmeo:Shipment")  # the IRI in full
```

What Varda *concludes* from a model is `analysis`, not the model itself:

```python
from varda.ext import analysis

analysis.unique_claims(table)  # what the DDL makes UNIQUE
analysis.reference(column)  # the table and key a foreign key lands on
analysis.creation_order(model)  # every reference target before its referrer
analysis.identities(hierarchy)  # what identifies a member of each level
```

The two carry different promises. The model's fields change only when the
format does. An answer from `analysis` may become stricter in a minor release,
while its signature holds.

## Adding claims

A rule asks whether a model is legal. A claim is what a legal model says about
the rows it will hold that no constraint can state: that one column determines
another, or that the versions of one member never overlap. Varda renders every
claim as a query in `sql/expectations.sql`, which returns the rows that break
it, and renders an extension's beside its own.

An extension hands over a function from the model to its claims:

```python
import itertools
from collections.abc import Iterator

from varda.ext import Claim, Determines, Extension, Model


def claims(model: Model) -> Iterator[Claim]:
    for table in model.dimensions:
        if not table.annotations.of("acme").get("strict_hierarchies"):
            continue
        for hierarchy in table.hierarchies:
            levels = hierarchy.levels
            for parent, child in itertools.pairwise(levels):
                if parent.is_reference or child.is_reference:
                    continue
                if parent.column is None or child.column is None:
                    continue
                yield Determines(
                    hierarchy,
                    f"each {child.spec} is in one {parent.spec}",
                    (child.column,),
                    (parent.column,),
                )


EXTENSION = Extension(name="acme", prefix="acme", claims=claims, ...)
```

The query says who claimed it:

```sql
-- dim_product.merchandise: each brand is in one category (claimed by acme)
```

The shapes are closed: `Determines`, `PeriodNonEmpty`, `PeriodsDisjoint`,
`AtMostOneFlagged`, `FlaggedIsLatest`, `Requires`, `Differs`, `Reflexive`,
`Distance`, `Agrees`, `OnePerMember` and `InForce`. Each has a `subject`, the table,
column or hierarchy it is about,
and a `statement`, the sentence a report shows. Every claim is about one table
and names only its columns. `Agrees`, `OnePerMember` and `InForce` also name some of a table
that a foreign key leads to. One that doesn't, or names a table of another model,
stops the run with a `ClaimError` naming the extension: the query would
otherwise fail in the warehouse, long after the run that wrote it. Varda's own
are `claims.implied(model)`.

## Adding generators

```python
from varda.ext import Generator


def run(ctx):
    return {"acme/inventory.csv": render(ctx.model)}


GENERATOR = Generator(
    name="acme-inventory",
    artifacts=("acme/inventory.csv",),
    run=run,
)
```

Give it to the extension as `generators=(GENERATOR,)`.

`run` returns `{path: content}` and never touches the disk. So when one
generator fails, nothing at all is written. Paths are declared up front, so two
extensions claiming the same file are caught before the run rather than by one
overwriting the other.

A declared path is where the file goes under `--out`, unless the project moves
it with [`output:`](getting-started.md#put-each-file-where-it-is-read). A
generator returns the paths it declares and never needs to know where its output
lands. So don't refer to another file by its path in what you write.

`ctx` holds the model and the options of the run: `ctx.options.schema` (empty
when the run names none), `ctx.options.dialect`, `ctx.options.constraints`,
`ctx.options.surrogate_keys`, `ctx.options.enums`, and `ctx.options.imported`,
where the shared tables already are, or `None` when the run creates them.
`ctx.options.placement` answers the two questions that last one raises:
`creates(table)`, and `dotted(table)` for where a table is. A generator written
against an earlier version keeps working when an option is added.

### Output named by the model

Some output has a file per table, and its names exist only once the model is
read. A declaration ending in `/` claims a directory for that:

```python
def run(ctx):
    return {
        f"acme/tables/{table.physical}.md": render(table)
        for table in ctx.model.tables
    }


GENERATOR = Generator(name="acme-pages", artifacts=("acme/tables/",), run=run)
```

The claim is the whole directory:

- **Nothing may overlap it.** Another generator declaring something inside it,
  or around it, is refused. Upper and lower case count as the same, because
  macOS and Windows see it that way.
- **Every path is checked again when it is produced.** The names come from the
  model, so a path that leaves the output folder, or differs from another only
  in case, stops the run before anything is written.
- **`varda verify` judges the whole directory.** A file in it that the run did
  not produce, of a table since removed, is reported. So a hand-written file
  doesn't belong there.

### Settings

What a generator needs to know and the model doesn't say, such as the address a
page will have, goes in `varda.yaml`, under the generator's name:

```yaml
generators:
  acme-pages:
    base_url: https://data.acme.example/mart/
```

The generator declares what it reads, and finds it on `ctx.settings`:

```python
def run(ctx):
    base = ctx.settings.get("base_url", "/")
    ...


GENERATOR = Generator(
    name="acme-pages",
    artifacts=("acme/tables/",),
    settings={"base_url": str},
    run=run,
)
```

A setting is a `str`, `int`, `float` or `bool`. Varda refuses a setting no
generator declares, and a value of the wrong type: a misspelt setting would
otherwise do nothing while reading exactly like one that works.

## Severity

An extension may propose another severity for any rule, including one it does not
own:

```python
EXTENSION = Extension(..., severity_defaults={"V707": "error"})
```

Two extensions naming *different* severities for one rule are refused, with both
named. The project decides in the end, in `varda.yaml`:

```yaml
rules:
  skip: [V807]
  severity: {V707: error}
```

The severities are `error`, `warning` and `info`. An `info` never stops a run,
not even under `--strict`. There is deliberately no severity an extension can
set and a project can't lower: the project could skip the rule anyway.

A table can also [skip one of your warnings](table-files.md#when-a-warning-doesnt-hold)
with a reason, by its code. It can't skip an error.

## What an extension may not do

**One party, one namespace; extensions add, they never redefine.** An extension
may not:

- take a prefix that is reserved (`varda`, `skos`, `dcterms`, `owl`, …), that
  another extension has, or that is the name of a file in the project's
  `fields/`;
- give a rule a code outside its own tag;
- add a value to `TableRole`, `Additivity`, or any other of Varda's own lists.

The last is the important one. Every generator handles each of those values and
stops at one it doesn't know. Widening a list from outside would turn that into
a silent guess.

All of it is refused when a project is read, with an error naming both parties.
A warning nobody reads would give a project that half works for two years.

!!! note "A missing value is a request to file, not a reason to fork"
    Varda may widen its **own** lists in a minor release. No existing model
    breaks when a new value becomes legal.

## Using Varda as a library

The command line is a thin layer over `varda.api`, so anything it does is
available without it, to a pre-commit hook, a dbt integration or a notebook:

```python
from varda import api

model = api.load("my-mart")  # a project's folder
report = api.check(model)  # report.errors, report.warnings
generation = api.generate(model)  # options: from varda.yaml; raises on errors
api.write(generation, "out")
drift = api.compare(generation, "out")  # what `varda verify` reports
assert drift.clean  # drift.changed, drift.missing, drift.extra
```

`api.load("my-mart", [EXTENSION])` adds an extension that the project doesn't
name, which is what a test of an extension wants.

## Seeing what is active

In a project's folder:

```console
$ varda ext acme
acme 1.2.0  [acme:]
    origin      /srv/my-mart/varda.yaml
    rule tag    ACME
    rules       2
    fields      /srv/venv/lib/python3.12/site-packages/acme_ext/fields.yaml
    table       cost_center, retention_days, strict_hierarchies
    column      sensitivity
    claims      rendered in sql/expectations.sql
```

Varda is in the list of `varda ext` too, because it *is* an `Extension`. If the
core ever needed a privilege the mechanism does not offer, that would be a
defect in the mechanism.

`tests/fixtures/acme_ext/` in the source is a complete example. An extension
written for 0.4 or earlier needs [a few changes](migrating.md#an-extension).
