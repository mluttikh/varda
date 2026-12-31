# Table files

A model is a folder with one small file per table:

```yaml
fact: Shipment
description: A shipment handed to a carrier.
fact_type: transaction
grain: one row per shipment
grain_columns: [shipment_number]
means: acmeo:Shipment
dimensions:
  shipped_date: Date
  carrier: Carrier
degenerate_dimensions:
  shipment_number: code
measures:
  total_gross_weight_kg:
    type: weight
    additivity: additive
    description: The gross weight of all the units together.
```

The words are the ones of dimensional modeling, and the form, the file and the
site use the same ones. What a word means is behind the *?* beside it, and on
the page [Fields](reference/fields.md).

There are two ways to write one: a form in the browser, and the file itself in
an editor that completes and explains each word. Both give the same file. When
you save in the form, only the lines you changed are written, so your comments
and your own layout stay. A comment goes along with the column below it, and
goes away when you remove that column.

## Try it on an example

The example `logistics` has folders, metadata of its own and a vocabulary. Work
on a copy, because the form saves into the folder it opens:

```console
$ git clone https://github.com/mluttikh/varda
$ cp -R varda/examples/logistics my-mart
$ varda edit my-mart
```

That opens the form in your browser. *Documentation*, at the top right, is the
site for the same folder. Only your own computer can reach either one.

To write the files by hand, in Visual Studio Code with the *YAML* extension by
Red Hat:

```console
$ varda schema my-mart
$ code my-mart
```

Run `varda schema` again after you add a table, a type or a field of your own:
it is what the editor completes from.

## What is in the folder

| | |
|---|---|
| `varda.yaml` | The name of the model, types to reuse, defaults, what is required, the vocabulary, and the options for generating |
| `tables/` | One file per fact, dimension or bridge, in folders if you like |
| `tables/…/_folder.yaml` | What the tables in a folder share, and what is required of them |
| `codes/` | One file per code list, in the same folders if you like |
| `fields/` | Your own metadata. `fields/ownership.yaml` adds the owner, the steward and the rest to every table |
| `meaning/` | The digest of the vocabulary, as termloom publishes it |

### What `varda.yaml` can say

| Setting | What it is for |
|---|---|
| `name`, `title`, `description`, `version` | What the model is called. Only `name` is needed |
| `license`, `sources` | [What others may do with the data, and where it comes from](publishing.md#give-the-license-and-the-source) |
| `iri` | What identifies the model outside this folder |
| `site` | [Where its documentation site is published](binding.md#link-to-your-site), so that the vocabulary's website can link to each table |
| `web_editor` | `true` puts [the editor on that site](publishing.md#let-people-propose-changes-on-the-site) too, so that anybody can propose a change. With `sign_in:` below it, [people sign in to GitHub without a token](publishing.md#sign-in-without-a-token) |
| `types` | [Types](concepts.md#types) to use in any table, as in `weight: {type: "decimal(12,1)", unit: kg}` |
| `naming` | How table names in the database start, as in `naming: {fact: fact_}`. Without it that is `dim_`, `fct_` and `bridge_`. Write `""` for no start at all. It also says [what the keys are called](#name-the-keys) |
| `defaults` | Your own metadata for every table, until a folder or the table says otherwise |
| `requirements` | [What is required](#what-is-required) |
| `shared` | [Projects whose dimensions this one uses](#sharing-conformed-dimensions) |
| `codeowners` | [Which field has the owners on GitHub](#owners-on-github) |
| `vocabulary`, `prefixes` | [The vocabulary that `means:` picks from](binding.md) |
| `options`, `output`, `generators` | [What `varda generate` writes, and where](getting-started.md#set-the-options-once). `generators: r2rml: rows:` gives [each row an address](binding.md#read-the-mart-as-rdf) |
| `rules` | Rules to skip, and rules with another severity, as in `rules: {skip: [V707], severity: {V506: error}}` |
| `extensions` | [Extensions](extending.md) by the module they are in |

### Name the keys

A dimension *Customer* gets a surrogate key `customer_key`, and so does a fact
that references it. If your warehouse has a convention of its own, say it once:

```yaml
naming:
  surrogate_key: id
  reference: "dim_{role}_id"
```

The key of `dim_customer` is then `id` in the database, and the foreign key of
the role `customer` is `dim_customer_id`.

| In a name | What it becomes | In |
|---|---|---|
| `{role}` | The role a dimension plays, such as `shipper` | `reference` |
| `{table}` | The physical name of the dimension, such as `dim_party` | `reference` and `surrogate_key` |

Prefer `{role}`. A shipment with a `shipper` and a `consignee`, both a *Party*,
then gets `dim_shipper_id` and `dim_consignee_id`. With `"{table}_id"` both would
be `dim_party_id`, which [`V802`](reference/rules.md#v802) refuses. A single role
such as `ordered_on` would be `dim_date_id`, and the database wouldn't show what
the date is of.

- **Only the database changes.** In the files the key is still `customer_key`,
  and that is the name to [describe it by](concepts.md#kinds-of-column).
- **What a table says itself wins**: a `physical_name:` of a reference or a key,
  and the `surrogate_key:` of a dimension.
- **A durable key keeps its name**, such as `customer_durable_key`. A reference
  that joins on it is named like any other.
- **A [shared dimension](#sharing-conformed-dimensions)** has the names its own
  project gives it. Your references to it have yours.

There is one convention for the whole project, so a folder can't have its own.
In a project that is in use already, a change here renames columns in the
database.

## Name the type of a code list

With [`enums: native`](getting-started.md#set-the-options-once), each code list
is a type of its own in PostgreSQL and DuckDB. `CustomerId` is then the type
`customer_id`. If the database has it under another name, say so:

```yaml
codes: CustomerId
description: What a customer is known by.
physical_name: customerid
values: {VAT: VAT number, KVK: Chamber of Commerce number}
```

SQLAlchemy writes such names: unless you give an `sa.Enum` a name, its type is
the class name in lower case.

- **Only the database changes.** The Python class is still `CustomerId`, and so
  is the `type:` of a column.
- **It also helps with a name that is taken.** PostgreSQL gives each table a type
  of its own name, so a table `status` and a code list *Status* can't both have
  it. `varda generate` says so.
- **A [shared](#sharing-conformed-dimensions) code list** has the name its own
  project gives it.
- **Without `enums: native`** a code is stored as text, and this name isn't used,
  unless the list has `storage: enum`.

## Store one code list in another way

`enums:` under `options:` is for the whole project. A database that is there
already can have both: most codes in a type of their own, and a few as text. Say
so in the code lists that differ:

```yaml
codes: SalesChannel
storage: text
values: {WEB: Website, SHOP: Shop}
```

| `storage:` | A column with these codes is |
|---|---|
| `text` | Text, with a `CHECK` that lists the codes, as with `enums: check` |
| `enum` | A type of its own, as with `enums: native` |
| not there | What `enums:` says |

It counts for all files that varda generates, and for `varda compare`, which names
the setting where it would solve a difference. `varda import` writes it for you.

- **It is for the whole list.** If a list is text in one table and a type in
  another, make two lists.
- **Snowflake and SQL Server have no such type**, so there a code is always text.
- **Only for a database that is there already.** In a new one, choose one way for
  all.

## Codes that a source writes differently

A code in the database is often not what the source has: `public-works` in an XML
document, and `PUBLIC_WORKS` in the warehouse. Write what the source has beside
the code:

```yaml
codes: ContractKind
description: What a contract is for.
values:
  PUBLIC_WORKS: {title: Public works, source_value: public-works}
  SUPPLIES: {title: Supplies, source_value: [supplies, goods]}
  UNKNOWN: {title: Unknown, source_value: ""}
```

[The Python module](sqlalchemy-info.md#from-a-source-to-a-code) then has a
dictionary that leads from one to the other, so your load needs no list of its
own. The site shows the source values too.

- **Several values may mean one code**, and `""` is a value like any other: an
  empty element or attribute.
- **One value can't mean two codes.** `varda check` names both.
- **Leave it out** for a code that the source never has, such as one the load
  gives by itself. A code doesn't count as its own source value: write
  `source_value: ROAD` for a source that has `ROAD` as well.

It says nothing about the source itself. If two sources write the same text for
different codes, one list can't hold both.

## Folders

Put tables in a folder when they have something in common: a business process, a
source system, a team. The folder can then say it once, in `_folder.yaml`:

```yaml
title: Transport
description: Moving goods from a shipper to a consignee.
defaults:
  ownership: {owner: Transport, steward: transport-data@acme.example}
  source: {system: TMS}
```

Every table in the folder has that owner and that source, unless its own file
says otherwise. The form shows such a value with where it comes from, and the
site shows the table as if it had said so itself.

`defaults:` is for your own metadata. What makes a table what it is, such as its
`fact_type` or `scd_type`, is in its own file, so that nobody forgets to think
about it. The additivity of measures can be in [a type](concepts.md#types).

A folder is for people only. The names in the database, and the links between
tables, don't depend on it, so a table can move to another folder and nothing
else changes. For the same reason two tables can't have the same name in
different folders. A folder may hold other folders, and the nearest one wins.

**Code lists** can be in folders too. `codes/transport/` is the same folder as
`tables/transport/`, so there is one `_folder.yaml`, below `tables/`. A folder
with only code lists can have one there as well. From it a code list gets its
[owner on GitHub](#owners-on-github), and nothing else. Put a list that several
folders use in the folder of the team that decides on it, or directly in
`codes/`.

## What is required

Some projects can't start before every owner is known, and others want a first
draft on the screen. So each project decides, in `varda.yaml` or on the page
*Required fields* of the form:

```yaml
requirements:
  table:
    means: required
    ownership: {owner: required, steward: recommended}
  fact: {examples: recommended}
  measures: {unit: required, description: recommended}
```

| Level | Until it is filled in |
|---|---|
| `required` | An error, and nothing is generated |
| `recommended` | A warning, which counts as an error with `--strict` |
| `optional` | Nothing is said |

The parts are `table` for every table, `dimension`, `fact`, `bridge` and `codes`
for one kind of file, and the names of the lists in a file for what is in them:
`dimensions`, `degenerate_dimensions`, `attributes`, `measures` and `values`.

Varda has its own answer for each field, which holds until you give another. A
fact needs a grain and a fact type, for example, but you may make both optional.
Only what a table can't be built without is always required, such as the type of
a column. A folder can ask for more or for less, with the same `requirements:`
in its `_folder.yaml`. The form shows at once which tables would miss something.

## When a warning doesn't hold

A rule can be right in general and wrong about one column. Say so where it is,
with the reason:

```yaml
fact: Tender
dimensions:
  awarded_to:
    to: Supplier
    required: false
    skip: {V408: A tender without a winner has no supplier}
```

`varda check` leaves that warning out from then on, also with `--strict`, and
still gives it for every other column. It counts the exemptions at the end, and
the site shows each one with its reason. In the form, press *Not here* beside a
warning.

- **On a table**, `skip:` holds for its columns too. Prefer the column: another
  one that is added later then gets the warning.
- **Only a warning** can be skipped. An error means that the table contradicts
  itself, or that nothing right can be generated from it.
- **An exemption without use** gets a warning of its own
  ([`P004`](reference/rules.md#p004)), so take it out when the rule finds
  nothing there any more.
- **A folder can't have one**, because each new table in it would be exempted
  without anybody deciding that.

To skip a rule everywhere, or to make it an error or only information, use
[`rules:`](#what-vardayaml-can-say) in `varda.yaml`. What a file has to say is
up to [`requirements:`](#what-is-required).

## Your own metadata

Varda itself knows nothing of owners or source systems. A file in `fields/`
says what a field is called and what may be in it. From then on the form asks
for it, the editor completes it, `varda check` checks it and the site shows it.
It needs no Python.

A field holds text unless its `type:` says otherwise, and text is kept as it is
written: `1.10` stays `1.10`, without quotes.

The name of the file is the name in a table. If your tables come from XML
documents, for example, this can be the whole of `fields/source.yaml`:

```yaml
title: Source
help: Which XML documents fill a table.
table:
  documents:
    title: Document types
    many: true
    show: badge
    help: The kinds of XML document the rows come from.
```

A table then says `source: {documents: [ShipmentOrder, TransportStatus]}`. The
site shows each document type with all the tables it fills.

Fields under `table:` are for a table, and fields under `column:` for a column
or a measure:

| In a field | What it does |
|---|---|
| `title:`, `help:` | What people read, in the form and on the site |
| `type:` | What it holds: `text` when you leave it out, or `long text`, `integer`, `decimal`, `boolean`, `date`, `email`, `link` or `github` |
| `choices:` | The values to choose from, each with what it means. Without it, people type what they like |
| `required: true` | Nothing is generated until it is filled in |
| `many: true` | It may hold several values |
| `pattern:` | What a value has to look like, as a regular expression |
| `example:` | An example, shown in the form |
| `show: badge` | Show it beside a table's title, and group the tables by it. For a column, `show: column` gives it a column in the site's tables |

The owners and source systems in the example `logistics` come from its own
`fields/`. Change those files, or delete what doesn't fit your project,
together with its values in `varda.yaml` and in the tables. `varda check` names
every value you missed.

When several projects need the same fields, or a rule to go with them, put them
in an [extension](extending.md).

## Owners on GitHub

GitHub can ask the owner of a table to review each change to it. For that, the
owner has to be a name on GitHub, in `fields/ownership.yaml`:

```yaml
table:
  owner:
    title: Owner
    type: github
    many: true
    show: badge
```

Write a person as `mona` and a team as `acme/transport`. Leave out the `@`,
because YAML only takes that in quotes. Then say in `varda.yaml` which field has
the owners:

```yaml
codeowners: ownership.owner
```

`varda codeowners my-mart` writes them to the repository's `CODEOWNERS` file:
a line for each folder with an owner, and one for each table with another owner
than its folder. The code lists in `codes/transport/` have the owner of
`tables/transport/`, and those directly in `codes/` the one that `defaults:` in
`varda.yaml` names. The lines go between two marks, and Varda leaves the rest of
the file alone.

Run it again when an owner changes, when a table gets another name or folder, or
when a folder gets its first code list. `varda codeowners my-mart --check` writes nothing and fails when the
file is out of date, so your CI can catch it.

A few things are up to GitHub:

- It uses the last line that matches, so a line below Varda's wins over them.
- It only asks people and teams with write access to the repository. Varda
  can't check that a name exists or has access.
- It waits with asking until a pull request is no longer a draft.
- It goes by the file on the branch you merge into. So when a change gives a
  table another owner, the old owner is asked to review it.
- Asking is all it does, unless the branch's protection rules say *Require
  review from Code Owners*.

## Sharing conformed dimensions

Two marts can only be compared by customer or by date when they use the same
dimension. So keep the conformed dimensions in a project of their own, and name
its folder in the `varda.yaml` of each mart:

```yaml
shared: [../conformed]
```

From then on `customer: Customer` works in the mart as if the dimension were
there. The form lists it under the name of the other project, and the bus matrix
and the site show it too.

- **What you get** is every dimension of that project, with the bridges, the
  types and the code lists it needs, and the vocabulary it pins. Only what your
  tables use becomes part of your model. Facts are never shared.
- **A shared dimension stays what it is.** Its own project decides its name in
  the database, its defaults and its metadata, and it can only be changed there.
  `varda check` in the mart also names what is wrong with the dimensions you
  use. With `--skip-imported` it leaves that to their owner.
- **One name is one table.** A mart can't have a `Customer` of its own beside
  the shared one. A shared draft can't be used until it is finished.

The path starts at the folder of `varda.yaml`, so it has to be the same for
everybody: a folder beside this one in the same repository, or a git submodule.
A project may share from a project that shares from another.

### From an installed package

When each mart is a Python package or repository of its own, a path from one to
the other differs on every computer. Put the conformed project in a package, and
name that instead:

```yaml
shared: ["package:acme_core/model"]
```

That is the folder `model` inside the package `acme_core`, by the name Python
imports it with. In the package's repository it looks like this:

```text
pyproject.toml              name = "acme-core", version = "1.2.0"
src/acme_core/__init__.py
src/acme_core/model/varda.yaml
src/acme_core/model/tables/customer.yaml
src/acme_core/model/codes/contract_kind.yaml
```

- **Which version you get** is up to your dependencies, as in
  `acme-core~=1.2`. A new version can change a mart, so run `varda check` and look
  at what `varda generate` makes of it.
- **Install both in one environment.** Varda only finds a package where it runs
  itself, so a `varda` that `uvx` or `pipx` installed apart won't. In
  [the workflow](publishing.md) that publishes your model, add the package to the
  `pip install` line.
- **The build has to include the YAML files.** Hatchling and uv do that by
  themselves. With setuptools, list them under `package-data`.
- Varda runs nothing of the package to find it.

A package may share from another package, and from a folder beside it in the same
one, as in `../base`.

### What comes along

| | |
|---|---|
| Dimensions, and the bridges they need | Yes, those your tables use |
| Code lists, with their `source_value`s | Yes, also for a column of your own |
| Named types, and the vocabulary with its prefixes | Yes |
| Facts | No |
| Your own metadata in `fields/`, and rules | No. Put those in an [extension](extending.md), which the same package can hold |

Each mart's SQL and Python module have what they use of it, so two marts each
have a class `ContractKind`. Their members are equal, as both are the code.

A new name for a shared dimension changes the files of its own project only.
`varda check` in each mart then names the places that still have the old one.

### When they are already in the database

`varda generate` creates the shared dimensions too. If another project's SQL
already did, say where they are, as a schema or as a database and a schema.
Here one DuckDB file holds the conformed dimensions, and the mart attaches it as
`core`:

```console
$ varda generate my-mart --dialect duckdb --imported-in core.main
```

The run then creates only the mart's own tables. A foreign key to a shared
dimension becomes a comment, because no database enforces a key into another
one. `sql/assertions.sql` checks it instead, joining
`"core"."main"."dim_date"`. The SQLAlchemy module leaves the shared tables out
of its `metadata`, and the key column's `info["referenced_in"]` says where the
join goes. Set it once as `imported-in` under `options:`, so `varda verify`
knows it too.

## Drafts

A table that isn't finished yet can say so, with a tick in the form or a line in
the file:

```yaml
fact: DamageClaim
draft: true
```

A draft is in the form and on the site, marked as one, and left out of
everything Varda generates. So it doesn't hold up the other tables, whatever it
still misses. `varda check` lists that as information, also with `--strict`.
Without the word, one unfinished table stops `varda generate` for the whole
project, because half a model looks finished and isn't.

A table that is finished, but that your own code still creates, is no draft. See
[Move from hand-written tables](getting-started.md#move-from-hand-written-tables).

A finished table can't use a draft: its foreign key would point at a table that
isn't there. `varda check` names such a table, and so does the form when you
mark the draft.

## Example rows

A table can hold two or three made-up rows, which say more to most people than
a description:

```yaml
examples:
  - {scac: ACMR, carrier_name: Rhine Road Freight}
  - {scac: NSEA, carrier_name: North Sea Lines}
```

In a fact, a dimension is named by its role, as in `carrier: North Sea Lines`.
The site shows the rows, and `varda check` holds them to the table: two rows
with the same grain, or a value that doesn't fit its column, mean that the
table or the example is wrong.

## Another name, and taking away

In the form, *Rename* and *Delete* are at the top of a table, a code list or a
folder. A column, a measure or a dimension's role has *Rename* below its own
fields.

- **Rename** changes the name in the table's own file and in every file that
  uses it, and nothing else in them, so comments stay. A column's name also
  changes in the grain, the keys, the hierarchies and the example rows. It
  doesn't change in descriptions, so read those again. Before you confirm, it
  shows which tables follow and which names change in the database. To change
  only what people read, change the title.
- **Delete** is refused while another table uses this one, and for a folder with
  tables in it. *Undo* puts the file back, for as long as you don't stop the
  editor.

Both are refused while some file can't be read, because it might use the table.

**The order** of the columns in a file is their order on the site and in the
database, after the keys, which come first. In the form, drag a column by its
handle, or press Alt with an arrow key.

## What you changed, and finding your way

When the project is in Git, *Changes* at the top of the form counts the tables,
code lists, folders and settings that differ from the last commit. It lists
them with what is different: a new column, another definition, a new name.

- **Undo** puts one of them back as the last commit has it. When another change
  can't do without it, such as a fact that uses a new dimension, varda says
  which one, and undoes them together or not at all. *Put them back* takes the
  undo back.
- varda never commits. Do that with Git, as usual.

Press ⌘K, or Ctrl+K, to find a table, a column, a code or a term by any of its
names, also those from the vocabulary: `consignment` finds the table
`Shipment`. The same box does things: type `new fact`, `rename` or
`go to grain`. Start with `/` to see only what you can do from where you are,
and press `?` for all shortcuts. termloom's editor has the same keys.

The button at the top right makes the editor light or dark, or as your computer
is set. On the documentation site it is the same button.

## What it does not do yet

- **In the form**, you can only change what is required in `varda.yaml`, and
  nothing in `fields/`. Alternate keys, some hierarchies and a folder in a
  folder can only be written by hand.
- **Changes** lists what the form can change. For `fields/` and the pinned
  vocabulary, ask Git.
- **Sharing** is for tables, code lists, types and the vocabulary. The files in
  `fields/` are not shared; an [extension](extending.md) is the way to use the
  same ones in several projects.
- **Drafts** are tables only. A code list can't be one.
- **Owners on GitHub** are for tables and their folders. Code lists have no
  metadata of your own, so nobody is asked about those.
- **In the editor**, completion also offers words that belong to another kind of
  table. `varda check` tells you when you take one.
- **The site** can't be styled or extended yet.
