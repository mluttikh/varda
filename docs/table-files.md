# Table files (prototype)

!!! warning "A prototype, to find out whether people can work with it"

    Table files are a second way to write a model, beside LinkML. The format
    may still change after the first tests with people, so don't keep a real
    model in it yet. Everything on the other pages works as it did.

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
site use the same ones. What a word means is behind the *?* beside it.

There are two ways to write one: a form in the browser, and the file itself in
an editor that completes and explains each word. Both give the same file. When
you save in the form, only the lines you changed are written, so your comments
and your own layout stay. A comment goes along with the column below it, and
goes away when you remove that column.

## Try it

You need this repository and its `.venv`.
Work on a copy of the example, because the form saves into the folder it opens.
Give it a new name if you still have an earlier copy:

```bash
cp -R examples/logistics ~/varda-try
.venv/bin/varda edit ~/varda-try
```

That opens the form in your browser. *Documentation*, at the top right, is the
site for the same folder. Only your own computer can reach either one.

To write the files by hand, in Visual Studio Code with the *YAML* extension by
Red Hat:

```bash
.venv/bin/varda schema ~/varda-try
code ~/varda-try
```

Run `varda schema` again after you add a table, a type or a field of your own:
it is what the editor completes from.

The other commands:

| Command | What it does |
|---|---|
| `varda check ~/varda-try` | Says what is wrong, with the file and the line |
| `varda site ~/varda-try --out out/site` | Writes the documentation site |
| `varda generate ~/varda-try --out out/gen` | Writes the SQL and the rest, as for a LinkML model |
| `varda codeowners ~/my-mart` | Has GitHub ask a table's owner to review its changes |
| `varda convert model.yaml --out ~/my-mart` | Turns a LinkML model into table files, and says what it changed or left behind |

## What is in the folder

| | |
|---|---|
| `varda.yaml` | The name of the model, types to reuse, defaults, what is required, and the vocabulary |
| `tables/` | One file per fact, dimension or bridge, in folders if you like |
| `tables/…/_folder.yaml` | What the tables in a folder share, and what is required of them |
| `codes/` | One file per code list |
| `fields/` | Your own metadata. `fields/ownership.yaml` adds the owner, the steward and the rest to every table |
| `meaning/` | The digest of the vocabulary, as termloom publishes it |

**Your own metadata** needs no Python. A file in `fields/` says what the field
is called and what may be in it. From then on the form asks for it, the editor
completes it, `varda check` checks it and the site shows it. With
`show: badge` you can also group the tables by it, as the example does by owner
and by source system.

**The meaning** of a table or a column is one word, `means:`, with a term from
the vocabulary. If the term is not quite it, say how it relates:
`means: {close: acmeo:grossWeight}`. If the vocabulary has no term yet, say what
is missing, and it goes on a list for whoever keeps the vocabulary:
`means: {wanted: The country a party is established in}`.

### When the vocabulary changes

`varda bind` keeps the files in step with the vocabulary. Every command changes
only the lines it has to, and what it can't decide it lists for you.

| Command | What it does |
|---|---|
| `varda bind pull acme 1.5.0` | Takes another release, and says which of your tables and columns it touches. Code lists that were up to date stay so |
| `varda bind fix ~/my-mart` | Writes the new name of each term that was renamed. With `--replaced` also the one term that replaces a deprecated one, which may mean something a little different |
| `varda bind enums` | Brings the code lists up to date |
| `varda bind enums acme:transport-mode` | Makes the code list of a term |
| `varda bind suggest ~/my-mart` | Proposes a term for what has none yet, with the reason. `--apply` writes them all, `--accept Carrier` only that one |

Run `pull` and `enums` in the project's folder, or name it with `--model`. For
`pull`, give the digest's file or its address, or say once in `varda.yaml` where
the releases are, so a version number is enough:

```yaml
vocabulary:
  pinned: {acme: meaning/acme-1.4.0.digest.json}
  releases: {acme: github:acme/vocabulary}
```

A code list that `means:` a term has the codes the vocabulary keeps below that
term. `varda bind enums` adds the ones that are missing, and takes away those
whose term is retired. It leaves the names you gave them, and a code the
vocabulary doesn't know. If the vocabulary has no codes for the term, the list
is all yours.

A vocabulary that comes from a [shared project](#sharing-conformed-dimensions)
is pulled in that project, for everybody at once.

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

A folder is for people only. The names in the database, and the links between
tables, don't depend on it, so a table can move to another folder and nothing
else changes. For the same reason two tables can't have the same name in
different folders. A folder may hold other folders, and the nearest one wins.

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

## Your own metadata

Varda itself knows nothing of owners or source systems. Both come from the
example's own files in `fields/`, so change them, or delete what doesn't fit
your project, together with its values in `varda.yaml` and in the tables.
`varda check` names every value you missed.

If your tables come from XML documents, for example, and nobody loads them at a
fixed time, this can be the whole of `fields/source.yaml`:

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

| In a field | What it does |
|---|---|
| `type:` | What it holds: `text` when you leave it out, or `long text`, `integer`, `decimal`, `boolean`, `date`, `email`, `link` or `github` |
| `choices:` | The values to choose from, each with what it means. Without it, people type what they like |
| `many: true` | It may hold several values |
| `show: badge` | Show it beside a table's title, and group the tables by it |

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

`varda codeowners ~/my-mart` writes them to the repository's `CODEOWNERS` file:
a line for each folder with an owner, and one for each table with another owner
than its folder. The lines go between two marks, and Varda leaves the rest of
the file alone.

Run it again when an owner changes, or when a table gets another name or
folder. `varda codeowners ~/my-mart --check` writes nothing and fails when the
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
- **In the database**, `varda generate` creates the shared dimensions too. If
  they are already there, say in which schema: `--imported-in core`.

The path starts at the folder of `varda.yaml`, so it has to be the same for
everybody: a folder beside this one in the same repository, or a git submodule.
A project may share from a project that shares from another.

A new name for a shared dimension changes the files of its own project only.
`varda check` in each mart then names the places that still have the old one.

If you convert a LinkML model that imports another, the imported tables come
along as copies. Convert the other schema by itself, name its folder under
`shared:`, and delete the copies.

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

A finished table can't use a draft: its foreign key would point at a table that
isn't there. `varda check` names such a table, and so does the form when you
mark the draft.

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

## Files from the first version

The words in the files changed after the first people tried them. `varda check`
names the new word for each old one:

| Before | Now |
|---|---|
| `kind: snapshot`, `accumulating` | `fact_type: periodic_snapshot`, `accumulating_snapshot` |
| `history: fixed`, `overwrite`, `versioned` | `scd_type: 0`, `1`, `2` |
| `unique`, `key`, `keys` | `grain_columns`, `natural_key`, `alternate_keys` |
| `columns` | `degenerate_dimensions` in a fact, `attributes` elsewhere |
| `sum: always`, `never`, `{except: …, take: …}` | `additivity: additive`, `non_additive`, `semi_additive` with `not_additive_over` and `aggregate` |
| `drill`, `by`, `previous` | `hierarchies`, `joins_on`, `previous_of` |
| `at_least`, `at_most`, `stored_as` | `minimum`, `maximum`, `physical_name` |
| `ask_for` in `varda.yaml` | `requirements:` |

## Test it with people

The question is whether somebody who knows the business and the basics of
dimensional modeling, but not Varda, can define a table without help. The set-up is the one termloom uses, so the scores
can be compared.

**Who.** Five people who never saw Varda: three domain experts who know what a
fact and a dimension are, and two people who model data.

**Set-up.** A fresh copy of the example for each person, with the form open in
the browser and the folder open in the editor (`varda schema` run).

**How.** One person at a time, 45 minutes, side by side or with a shared screen.
Ask them to think aloud. Don't help, and don't explain the screen. If somebody
is stuck for two minutes, note it and go on. Write down where they hesitate and
what they expected instead.

**Tasks.** Read each one out; don't use the words on the screen.

| # | For | Task | Done when |
|---|---|---|---|
| 1 | everyone | "Customers report goods that were damaged on the way. For each claim you know the day, the customer, the carrier and the amount in euros. Set this up." | The fact is saved, with nothing left to fill in |
| 2 | everyone | "From now on, questions about carriers go to the warehouse team. All other tables of the transport team stay with them." | *Carrier* has the owner *Warehousing*, and the folder still has *Transport* |
| 3 | everyone | "For each kind of shipping unit we record the most it may weigh. Make clear what that means, in the company's own vocabulary." | `max_gross_weight_kg` has a `means:`, either a term or what is wanted |
| 4 | everyone | "A colleague wants to add up the stock of all days in March. Is that right?" Start on the documentation site. | They say no, and why |
| 5 | everyone | "Goods come back to a warehouse. For each return you know the day, the warehouse, the article and the number of pieces. Set this up", the *other* way: in the file after the form, or in the form after the file. | The fact is saved, and `varda check` has no errors |
| 6 | modellers | "Every table has to say how many years its data is kept. Make sure nobody can forget it." | A new file in `fields/`, and the field is required |
| 7 | modellers | "The finance team brings in tables of its own, from SAP. Make a place for them, where a table can't go without an example." | A folder with the owner and the source, and `examples` required |

Let the first, third and fifth person start with the form, and the other two
with the file, with a domain expert in both groups. They do tasks 1 to 3 that
way. The questionnaire comes after task 4, so it is about the way they started
with. Then do task 5, and ask: *Which of the two would you use? What was the
most confusing moment?*

The questionnaire is the System Usability Scale: the ten statements in
termloom's `docs/contributing/usability-tests.md`, scored with its
`scripts/sus.py`. For `role`, use `expert-form`, `expert-file`, `modeller-form`
and `modeller-file`, so each gets its own average.

**What the result decides:**

| Result | Then |
|---|---|
| Domain experts score 75 or more and do tasks 1 to 4 without help | Build on this format |
| The form works and the file does not | The form becomes the way in, and the file is for storage and review |
| People get stuck on the same words in both | Change the words, and test those with two new people |
| Neither works | Change the format before anything else is built on it |

Five people show where the format goes wrong. They are too few to prove that one
way is better than the other by a few points.

## What the prototype does not do yet

- **In the form**, you can only change what is required in `varda.yaml`, and
  nothing in `fields/`. Alternate keys, some hierarchies and a folder in a
  folder can only be written by hand.
- **Sharing** is for tables, code lists, types and the vocabulary. The files in
  `fields/` are not shared, so each project has its own.
- **Drafts** are tables only. A code list can't be one.
- **Owners on GitHub** are for tables and their folders. Code lists have no
  metadata of your own, so nobody is asked about those.
- **In the editor**, completion also offers words that belong to another kind of
  table. `varda check` tells you when you take one.
- **The site** can't be styled or extended yet.
