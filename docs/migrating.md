# From 0.4 to 0.5

Until 0.4 a model was a LinkML schema with annotations. From 0.5 it is a folder
of [table files](table-files.md), and that is the only format Varda reads.
[Design notes](design.md#why-a-model-is-a-folder-of-table-files) says why.

!!! warning "What you give up"
    LinkML's own tools, such as `gen-owl`, `gen-pydantic`, `gen-json-schema` and
    `gen-erdiagram`, can't read a model any more. If you depend on one of them,
    stay on `varda~=0.4.0`.

Nothing changes in the database. The SQL of a converted model creates the same
tables, columns and constraints, though some come in another order.

## Convert a model

`varda convert` reads the old model, so it needs LinkML's reader, which is no
longer installed by default:

```console
$ pip install "varda[linkml]~=0.10.0"
$ varda convert mart.yaml --out my-mart
$ varda check my-mart
```

It takes the settings from the `varda.toml` above the model along, copies a
pinned digest, and says what it changed or left behind. Read that list. It never
writes into a folder that has something in it, so your old files stay as they
are.

Then see for yourself that nothing changed in the database. Generate from the
old model with 0.4 and from the new one with 0.5, and compare the two. Expect
differences of three kinds only:

- the lines at the top, which name the source and the options;
- the order of the tables, which follows their new names, and the order of the
  columns: [keys come first](concepts.md#column-order). A load that names its
  columns doesn't notice. A positional one, such as `COPY` without a list of
  columns, does;
- the SQLAlchemy module's `info`, which has more keys, and in `references` the
  new name of the table, such as `Customer` for `DimCustomer`. The physical
  names are the same.

`varda check` may ask for something that 0.4.0 didn't, such as what to take
instead of the sum of a semi-additive measure.

## What a word is now

| In a LinkML model | In a table file |
| --- | --- |
| a class `FctSale` with `varda:role: FACT` | `fact: Sale`, in `tables/sale.yaml` |
| `varda:grain`, `varda:grain_statement` | `grain_columns`, `grain` |
| `varda:fact_type: PERIODIC_SNAPSHOT` | `fact_type: periodic_snapshot` |
| `varda:scd: TYPE_2` | `scd_type: 2` |
| `SURROGATE_KEY`, and the versioning roles | nothing: Varda adds the columns |
| `DURABLE_KEY` | `durable_key: true` |
| `NATURAL_KEY` | `natural_key`, which names the attributes |
| `unique_keys` | `alternate_keys` |
| `FOREIGN_KEY` with `varda:references` | an entry under `dimensions` |
| `varda:lands_on: DURABLE_KEY` | `joins_on: durable_key` |
| `DEGENERATE_DIMENSION`, `ATTRIBUTE`, `MEASURE` | `degenerate_dimensions`, `attributes`, `measures` |
| `varda:additivity: SEMI_ADDITIVE` | `additivity: semi_additive` |
| `varda:semi_additive_over`, `varda:semi_additive_aggregate` | `not_additive_over`, `aggregate` |
| `range` with `varda:max_length`, or `varda:precision` and `varda:scale` | `type: text(20)`, `type: decimal(18,2)` |
| `minimum_value`, `maximum_value` | `minimum`, `maximum` |
| `varda:hierarchies` with `levels` | `hierarchies`, as `country > region > city` |
| `class_uri`, `slot_uri`, and the mappings | `means` |
| `varda:unbound: PENDING`, or another reason | `means: {wanted: …}`, `means: {nothing: technical}` |
| an enum | a file in `codes/` |
| `imports:` of another model | [`shared:`](table-files.md#sharing-conformed-dimensions) |
| a column's `rank` | the order in the file |

## Settings

`varda.toml` is gone. Its settings are in `varda.yaml`. Some of those on the left
were never in a release, and are here for whoever used `main`:

| `varda.toml` | `varda.yaml` |
| --- | --- |
| `[options]`, `[output]` | `options:`, `output:`. Paths start at the folder of `varda.yaml` |
| `[generator.NAME]` | `generators: {NAME: …}` |
| `exempt`, `[severity]` | `rules: {skip: …, severity: …}` |
| `[bind]` with `ontologies` | `vocabulary:` with `pinned` |
| `[bind]` with `require` | [`requirements:`](table-files.md#what-is-required), with `means` |
| `[bind.enums]` | `means:` in the code list's own file |
| `[[extension]]` with a `profile` | a file in [`fields/`](table-files.md#your-own-metadata) |
| `extensions` | `extensions:` |
| `[importmap]` with `pkg:` | [`shared:`](table-files.md#from-an-installed-package) with `package:` |
| `varda importmap` | gone |

`varda convert` does all of this, except for sharing. The tables of an imported
model come along as copies. To share them, convert the other model by itself,
name its folder or its package under `shared:`, and delete the copies.

## Commands

Every command takes the project's folder where it took the model's file:
`varda check my-mart`. `varda bind enums` writes one file per code list, no
longer a `codes.yaml` with all of them, and `varda bind pull` changes
`varda.yaml`.

## Rules

Almost half of the rules had one job: to catch an annotation that was missing,
misspelt or on the wrong thing. The files are now checked for that as a whole,
by [`P001`](reference/rules.md#p001) and [`P002`](reference/rules.md#p002), with
the line and what was probably meant. So these codes are gone: `V001` to `V007`,
`V101` to `V104`, `V201` to `V203`, `V301` to `V303`, `V402`, `V403`, `V410`,
`V501`, `V502`, `V601`, `V604`, `V606` to `V608`, `V701` to `V703`, `V705`,
`V710`, `V711`, `V803`, `V804` and `V909`. The others keep their code and their
meaning. Take the old codes out of any `--exempt` in your CI, or `--strict`
fails on them.

## An extension

- `profile`, a LinkML schema, is now `fields`, a file in
  [the language of a project's `fields/` folder](extending.md#fields). The
  values are written under the prefix, as `acme: {cost_center: CC-4471}`, no
  longer as `acme:cost_center`.
- An annotation that held fields of its own has no counterpart. Make each of
  them a field.
- `types` is gone. A project names its types under `types:`.
- Annotations on an enum or its values are gone.
- `api.load(path, registry)` is now `api.load(path, [EXTENSION])`, for the
  extensions a project doesn't name itself.
- `varda.ext` no longer has `Declared`.
- Rules, generators and claims work as they did. A rule still reads
  `table.annotations.of("acme")`. But a table is named `Sale` rather than
  `FctSale`, and generator settings come from `varda.yaml`.
