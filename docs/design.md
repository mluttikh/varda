# Design notes

The decisions that are expensive to reverse, and why they went the way they
did. The full handover specification lives in
[`SPEC.md`](https://github.com/mluttikh/varda/blob/main/SPEC.md).

## Invariants

Each is enforced in code and covered by a test. Changing one is a design
decision, not a refactor.

**One party, one namespace.** An extension owns exactly one prefix. Reserved
prefixes are refused; duplicates are refused.

**Extensions add, they never redefine.** Widening `Additivity` from outside
would turn every generator's exhaustive dispatch into a silent fallback.

**The core goes through the public interface.** `varda` is itself an
`Extension`. If the core needed a privilege the mechanism does not offer,
that is a defect in the mechanism.

**One declaration of a field.** The form, the JSON Schema an editor completes
from, the checks and the reference page are all made from the same few lines
that declare a field, whether they are Varda's, an extension's or a project's
own.

**Saving changes only what was changed.** The form, `bind` and a rename write a
change into a file as text. Comments, order and layout stay.

**Generation fails closed.** A model that does not conform is refused
before any generator runs, and once they run, every result is collected,
and every path it names checked, before a byte is written.

**Somebody else's code failing is reported, not re-raised.** A generator that
raises is named; so is a rule. Either stops the run — a rule that cannot run
is a check that is not happening, and reporting the rest would be the tool
saying a model conforms when part of the question was never asked.

**An extension imports one module.** Everything an extension runs on is in
`varda.ext`: the extension, its generators, the context they are given, and
the `Finding` and `RuleSet` its rules are written with.

**Generated output is deterministic.** No timestamps, no hostnames, no
environment, no dict-ordering dependence. Tables are sorted by name, so that
moving a file to another folder does not reorder the output.

**Unknown values raise; they never default.** A type nobody knows raises
`GenerationError` naming the column. A column silently typed `TEXT` is a bug
that surfaces years later as a comparison that does not do what it looks
like.

**A rule code never means two things.** `V707` goes in commit messages and
lists of skipped rules. Retire a code by deleting it; never reuse it.

**Severity conflicts are refused, not resolved.** See
[Extending](extending.md#severity).

**The typed boundary holds.** What is read from a file becomes a snapshot of
frozen, concrete types before a rule or a generator sees it.
`mypy --strict` passes. See *Why an extension reads a snapshot*.

## Why a model is a folder of table files

Until 0.4 a model was a LinkML schema with annotations: `varda:role: FACT` on a
class, `varda:additivity: ADDITIVE` on a slot. That gave Varda a parser, a type
system and a metamodel for free, and it kept one promise worth having: every
other LinkML tool could read a Varda model.

It asked a price of everybody who writes one. A domain expert who knows what a
fact and a dimension are had to learn what a class, a slot, a range and an
annotation are first, none of which is a word of dimensional modeling. A
two-table mart took some seventy lines, most of them structure. The surrogate
key, the foreign key's type and the version columns were written out although
they follow from the rest. A misspelt annotation was legal YAML and legal
LinkML, so almost half of Varda's rules existed to catch what the format let
through. And an editor could complete none of it.

Table files turn that around:

- **The words are Kimball's.** `fact`, `grain`, `degenerate_dimensions`,
  `additivity`. Where a column is in the file says what it is, so there is no
  role to write.
- **What follows is not written.** Varda adds the keys and the version columns.
- **One declaration makes the form, the completion, the check and the
  reference.** So a mistake is named with its line and a guess at what was
  meant, and a project's own metadata is treated exactly as Varda's.
- **One file per table** keeps a change small, a review readable, and an owner
  assignable.

Domain experts tried it before it became the only format, and it changed after
what they said. The words of dimensional modeling, for one, replaced simpler
ones that Varda had made up.

**What was lost** is that other LinkML tools can read a model. In practice that
bought little. `gen-erdiagram` drew no relationships, because a foreign key was
an annotation it could not see. Writing it as a LinkML reference instead made
`gen-owl` emit one property of two incompatible types. And a hierarchy came out
of `gen-owl` as one opaque text. What a model means now leaves Varda through
`means:` and the [binding manifest](binding.md#publish-what-the-model-means),
which names each term by its IRI and keeps the definitions where they are
maintained, in the vocabulary.

**Why not both formats?** Two formats mean every rule message, every page of
documentation and every feature twice, and a reader who has to choose before
they know the difference. A break costs less while few people depend on the old
one. `varda convert` reads it, behind an optional install, so nobody has to
write a model again.

**Why YAML and not a language of its own?** A language would read a little
better, and need a parser, a highlighter and an editor plugin that somebody has
to maintain. YAML has all of those, and a JSON Schema gives it completion and
explanation in the editors people already have.

## Why the core is this small

Every field in the core is one a newcomer meets before they can write a model,
and one that every organization inherits whether it wants it or not. Anything
that differs between organizations, as cost centers, retention and
classification all do, costs less as a file in `fields/` than as a core concept
everybody must ignore.

The first example had a source system and a refresh time. One of the first
people to try it fills tables from XML documents, at no fixed time, and neither
field made sense there. Both are in the example's own `fields/`, so another
project declares what it needs instead.

## Why an extension reads a snapshot

A rule walks a `Model`, and a `Model` is data: read once from the files, and
frozen. An extension depends on it and on nothing about how it was read.
That was tested in earnest: when the format changed from LinkML to table
files, the generators went on reading the same snapshot.

What Varda *concludes* from a model is kept apart from it, in `analysis`:
the uniqueness a dimension's roles imply, the key a foreign key lands on,
the order tables are created in. The model changes only when the
format does; a conclusion tightens whenever Varda finds a case it reads
wrongly. Two promises, kept in two places, so neither has to be the weaker
one.

The model is read even when it does not conform, because the rules need
something to inspect and `--force` generates from it. A name that resolves
to nothing is a `Ref` whose target is `None` — stated, rather than a column
silently missing from a list — and only `analysis` decides what a generator
does about it, so every generator does the same thing. A generator never
reads `Ref.target` itself, and a test holds it to that. The alternative, a
strict build beside a lenient one, would still have needed the lenient one
for the rules.

Four tests decide whether something belongs in the snapshot:

- **Data, not interpretation.** A field records what the model says. If
  Varda would have to decide something to fill it in — a derived key, an
  order, what a foreign key lands on — it is a function in `analysis`.
- **What was written stays.** Some rules need a value as it was written:
  whether a precision was declared at all, whether a physical name was
  declared or derived. So every element carries `annotations`, across every
  prefix, and that is also how an extension reads its own fields.
- **Lenient construction.** A value that is no choice leaves the typed field
  `None`. `P001` reports it, once and with its line, and the rules say
  nothing about it.
- **Built, then frozen.** Back-references make the graph cyclic, so the
  reader builds it in two passes and sets them before anything else sees
  the objects. Every reader gets a value that cannot change under it.

An extension imports `analysis` as a module, `from varda.ext import
analysis`, rather than its names. Every import is still from `varda.ext`,
and the weaker promise stays visible at each call site.

## Why a generator may claim a directory, and its settings are a file

A generator declared every path it would write before seeing a model, and
that was the whole of what made output safe to compose: two extensions
claiming one file were refused at load, and a path nobody declared stopped
the run. It also made one kind of output impossible. An OKF bundle is one
Markdown file per table, for agents to read, and its names exist only once
the model has been read.

A declaration ending in `/` claims a directory, and keeps every property
the exact path had by moving the checks to where the names now come from.
Collisions are still found at load — a directory collides with anything
inside it — and compared ignoring case, because macOS and Windows fold it.
Every produced path is checked when it is produced, because under a claim
the names are the model's: a table named `../x` passes every check a
declaration can be given. And the claim is the whole directory, so
`verify` can judge every file in it. A table removed from the model leaves
its page behind, and that is the half of the manifest the drift gate was
waiting for that a claim provides for free. The price is that the
directory is not shared with anybody, including a person: a hand-written
file goes beside it.

Settings answer what the model does not say — where a table physically
lives, the address a published bundle will have. They are under
`generators:` in `varda.yaml` rather than a flag or a field of `Options`. Not a flag,
because a generator whose output depends on how it was invoked breaks
generate-and-compare: `verify` would have to be given the same flags as
the `generate` that wrote the files, and nothing could check that it was.
A file is committed beside the model and found from it, so both commands
read one answer. Not `Options`, because every generator shares those, and
one extension's configuration in the core's own record is a privilege the
mechanism offers nobody else. Each generator declares the
keys it reads and their types, and the file is refused for anything else —
a misspelled setting would otherwise do nothing while reading exactly like
one that works.

## Why the run's options are in varda.yaml as well as flags

`--schema`, `--dialect`, `--constraints`, `--surrogate-keys`, `--enums` and
`--imported-in` were flags only (`--checks` came later). Each changes what is
written, so a project that needs four of them had to pass all four to every `generate`
and every `verify`, in pre-commit and in CI, and one forgotten showed only
as "mart.py differs". That is the argument for settings over flags above,
and it applies to these too.

`options:` holds them, keyed as the flags are spelled, so moving a
command line into the file is a copy. They stay one table for the whole
run, not a setting per generator, because the DDL and the module are
checked against each other and must be built with the same answers. A
flag overrides the file, for a one-off run. `api.generate` without
options reads the file too, so a script and the command line build the
same run.

Only these. `--out`, `--only`, `--strict`, `--skip-imported` and
`--force` decide where a run writes, what it runs and whether it may, not
what it writes, so forgetting one never makes `verify` disagree with
`generate`. Two databases that need different options are two runs,
with the flags for one of them.

## Why a file is moved by varda.yaml and not by its generator

Every file a run writes has a reader, and the readers look in different
places:

- a loader imports the module from a package;
- a docs site builds the model page from its own tree;
- a pipeline runs the assertions beside its other SQL.

One `--out` tree suits none of them. Running `generate` once per reader,
with `--only` and a different `--out`, works until CI has to repeat each
invocation exactly.

`output:` names a generator, by the name `--only` takes, and says where
its output goes: `sqlalchemy: src/warehouse/tables.py`. The first draft
keyed it by the path the generator declares, and the result read as one
path assigned to another. The generator's name is what a user already
types. A generator that writes several separate files has names of its own
under it, mapping each declared path to its target, because a single target
would not say which file it was for. It does not add a
setting to the generator. Moving a file is a question about the
project, not about the generator, so the core answers it once, and an
extension's generator is moved exactly as the core's are. Generators still
produce the paths they declare. The move happens only when a run is
written and compared, so no generator knows where its output lands, and
none has to.

A target is relative to `varda.yaml`, not to `--out` or to where the
command runs. That is the argument for settings over flags, one level up:
`verify` must find the file `generate` wrote, and the file in the
repository is the one answer both commands read. A target may not leave
that directory, so a moved file stays in the repository it describes.

The checks a declaration gets at load apply to a move too: a name or a
file nothing declares, a path spelled two ways, two moves onto one file,
ignoring case.
One check cannot run at load. A file still under `--out` is placed only
once `--out` is known, so a move onto it, or into a directory another
generator claims, is refused when the run starts, before anything is
written.

Moving one file claims only that file. A hand-written `__init__.py`
beside a moved module is left alone, which a directory claim could not
allow. A directory claim moves whole and stays whole.

The SQLAlchemy module stays one file, also when it is long. One for each folder
looks like the way to keep teams from a conflict in it. But a conflict needs two new
tables in the same place, and a small file has few places. We estimated it for 60
folders and 360 tables, with 10 open branches of one to three new tables each. The
chance of a conflict was 69% with one module. With one for each folder it was 37% if
the work is spread evenly, and 77% if a few teams do most of it. The conflicts are then
inside a team, and don't go away. `mart.sql` and `bindings.json` would have them as
before, and a file for each table needs a list of the files, which conflicts too.

A file that no branch has can't conflict. So the advice for many teams is a mart that is
a package, which generates its module when it is installed (`examples/package`). And a
new table moves nothing of others: the code lists are sorted by name, and not by the
table that uses them first.

A generated file that named another by path would be wrong after a move,
so none does. The DDL says *the assertions* check a code list, and the
module points to *the DDL generated with* `--dialect sqlserver`. Neither
names `sql/assertions.sql` or `sql/mart.sql`.

## Why a shared dimension is checked, and reported as somebody else's

A conformed dimension is declared once, in a project of its own, and used by
every mart. That is what `shared:` is for.

A shared dimension a mart uses is a table of that mart's model, and stays one.
The alternative is worse than it looks: the dimension is part of the generated
SQL and referenced by the facts, so a check that skipped it would pass a model
whose SQL creates a fact with a foreign key to a table the file never creates.
The rules need to see it too. A physical name that collides with a shared one is
a fault of *this* project that only a rule seeing both can find.

What a finding says is whose fault it is. Another team's unfinished dimension
fails every mart that uses it, so the finding names the project and the file it
is in. `--skip-imported` drops those reports — the findings, never the tables.
Every rule still sees every table, so nothing this project did wrong stops being
caught. It is on `generate` as well as `check`, because the two commands promise
not to disagree about whether a model is fit to generate from.

**Only what is used comes along.** A mart that shares from a project of forty
dimensions and uses three has three in its model and its SQL. And facts are not
shared at all: a fact that two marts need is a sign that one of them should read
the other.

**Nothing of it can be changed in the mart**, not a description and not an
owner. A dimension that each mart may adjust is conformed in name only.

**A folder, not a registry.** `shared:` is a path, so sharing works offline and
needs no server. Git submodules and monorepos already solve which version of it
a mart sees. For marts that are packages, `package:acme_core/model` is that
folder where Python has it installed, and the dependencies say which version.
It is not `pkg:`, which is how a package URL starts, and there
`pkg:pypi/acme-core` means something else. An extension can't share a project:
an installed extension is active by itself, and which dimensions a mart uses
should be in its own `varda.yaml`.

Whether a run *creates* a shared table is a separate question, and
`--imported-in` is how a run answers it. By default it does, beside the
model's own tables. Conformed dimensions that one mart's database holds
and the others attach are already there, and creating them again in every
mart is wrong. So `--imported-in core.main` names where they are, and every
generator follows: none creates, comments on or checks a table the run does
not create, and each names it where it is.

It is one run-wide option, not a setting per generator. The DDL and the
SQLAlchemy module are tested to describe the same database, so if one
generator skipped a table the others kept, they would describe two.

A reference into such a table is never a `FOREIGN KEY`, at any level. In
another database no engine can enforce one. Even within one database, the
table belongs to another deployment, which may drop and recreate it. The
reference stays in the model and in `info`, and the assertions check it.

## Why two identities are two keys

Varda derives a dimension's uniqueness from its natural key: the key alone for
types 0 and 1, and the key plus a version marker for type 2.

That assumes a dimension has one identity, which stops being true the moment it
is loaded from several sources that each identify the thing their own way — a
product with a barcode from one and a supplier part number from another.
Concatenating all of those columns into one constraint produces something weaker
than any single key, and inert as well, since a null on one side leaves the row
unchecked. Varda did exactly that for a long time, on the reasoning that a
merged key is better than no key. It is not.

So `natural_key` with several columns is one compound identity, a store known by
its chain code and its store number, and `alternate_keys` are several
identities, each a constraint of its own. The two want opposite constraints, and
only the model can say which it is.

The emitted `UNIQUE` has SQL's reading of nulls: two nulls are distinct, so both
rows are admitted. That is usually what a warehouse wants, and the only portable
choice: `UNIQUE NULLS NOT DISTINCT` is PostgreSQL 15 and later, and DuckDB will
not parse it. Where it has one answer, a dimension whose only identity may be
empty, [`V307`](reference/rules.md#v307) asks.

## Why a level's identity is derived and not declared

A level answers two questions that look like one. *What is this called* —
`city_name` holds "Springfield" — and *which member is it* — one of the
Springfields in Illinois, Massachusetts and Missouri. Mondrian keeps them
apart as `column` and `nameColumn`, SQL Server Analysis Services as
`KeyColumn` and `NameColumn`, SML and AtScale as `key_columns` and
`name_column`. Varda keeps them apart too, and writes down almost none of it.

The reason is that a hierarchy has already said what distinguishes a member.
Mondrian does not ask for a compound key; it asks whether a level's column is
unique across all parents, and when it is not, keys the member by the path of
levels above it. That path is the ordered list. So a level's identity is its
own key preceded by the key of every coarser level, and Varda derives it:

```yaml
geography: country_name > state_name > city_name
```

`city_name` is identified by country, state and city together. Nothing is
declared, and the same path in a snowflake — `country.country_name` and
the rest — derives `country_key, state_key, city_name` instead, because a
level reached through a reference is keyed by the foreign key it reaches
through.

What remains is the case those defaults cannot reach: a level whose name is
not what tells its members apart, shown as `product_name` and identified by
`sku`. That is a single column, so `by` names a single column:
`brand > product_name by sku`.

The alternative is to have a level declare the columns that identify it.
Such a declaration is the ancestor path written out by hand — a field
restating what the ordered list already says — and a level omitting it would
fall back to its own single column, which is wrong for exactly the
denormalized dimension a star schema exists to produce.

Nothing checks that members are distinct — that is a claim about data, the
same bargain [the grain sentence](#why-the-grain-sentence-is-not-checked-against-the-columns)
makes. [`V605`](reference/rules.md#v605) checks that a level and its key are
the kind of column that can be one.

A surrogate key and a foreign key make good keys and bad names: nobody drills
into `4718`. So they are legal after `by` and refused before it, which is the
same distinction from the other side.

## Why keys come first, and the rest as written

Column order rarely matters: a loader inserting by name does not see it. It
matters to a positional load, `COPY t FROM 'file.csv'` without a column list,
and to whoever reads the table in a SQL tool.

A file has its columns in groups, by what they are, so the table has too: keys,
what it references, its own columns, measures, and the version columns last.
Within a group the file decides. Nobody writes the surrogate key or the version
columns, so their place could not come from the file, and a fixed place for them
makes every dimension read the same.

Tables have no order to choose: they are sorted by name and by what references
what, so moving a file to another folder does not reorder the output.

## Why only one default additivity exists

A fact with hundreds of measures of one kind may say so once. But a default also
classifies the measure nobody has thought about yet, which is the one that
matters. Which default is safe depends on what a wrong one does.
`non_additive` refuses a sum that was allowed, which somebody notices.
`additive` sums a balance across time and `semi_additive` sums a ratio across
everything else, and both produce a plausible wrong number. So `non_additive`
is the only default, and the others are refused rather than applied. A measure's
own additivity still wins. Each measure reads as having its additivity, so no
generator and no extension needs to know about the default; the generated
documentation says which ones took it.

A folder can't give it, nor a `fact_type` or an `scd_type`. An `scd_type` of 2
adds columns, so a table that moves to another folder would change in the
database, and a new snapshot in a folder of transactions would become one
unnoticed. What repeats is the kind of measure, and a named type says that once,
additive ones included: whoever writes `money` has said what it is.

## Why an exemption is a reason

`skip: {V408: why}` has no form without a reason. A list of codes with a
`because:` beside it would need a check that both are there, and with two codes
nobody knows which one the reason is about.

It is for one table or column, and not for a folder. Switching a rule off for more
than somebody has looked at is what makes the next mistake go unseen. For the same
reason an exemption that skips nothing is a warning. Which warnings can be skipped
is the rule's own severity, whatever the project made of it: a project that turns
V408 into an error still has its exceptions.

## Why a unit is only a label

A unit is not a dimensional modeling concept. Nothing about a star schema
changes when a measure is euros rather than kilograms: the grain, the join
paths and the additivity are the same either way.

So `unit: EUR` is enough, and Varda does not check that it exists. A project
that wants more can be as precise as it needs, with
[a UCUM code or a QUDT term](concepts.md#a-unit-that-programs-can-read). The
generators use the label, and `bindings.json` carries the rest.

Varda does recommend one on every measure: two measures in different currencies
add up cleanly and wrongly.

One measure can have that problem by itself, when each row has its own currency.
`unit: {from: currency}` names the column that holds it. It is one field with two
forms, and not a second field, because a measure has one answer to the question
what its numbers are in. A bare `unit: currency` couldn't be told from a label.
The unit rules out adding up across currencies, so `additivity` is only about the
other dimensions. Varda says it wherever the measure is described and leaves the
conversion to the load: a rate is data.

## Why a value points at its name

In a table with a name and a value, the name says what the value is. So the value
has `means: {from: name}`: the same form as a unit that differs per row, and one
field for the question what a column means.

- **It points from the value to the name.** DDI-CDI, a standard for research data,
  has the same link the other way round. But a reader gets stuck at the value.
- **The value doesn't get the terms of the codes.** A code means a term, and a column
  means a property. The outputs lead to the name instead.
- **The unit is at the code**, because it goes with the name. Two places that say it
  is an error.
- **Combinations of two columns are not described one by one.** If order 2 with mode 1
  has a name of its own, that is a member of a dimension, and belongs in its rows.
- **The name need not be in the grain.** A table with a number for each value has a
  grain without it, so nothing asks for that.

## Why a size is part of the type

`text(20)` and `decimal(18,2)` are types with their size, and Varda asks for the
size of a decimal measure. Leaving it out is not neutral. A bare `VARCHAR` is
unbounded in PostgreSQL and means `VARCHAR(1)` in SQL Server, so every text
column would be cut to one character there. A bare `NUMERIC` is exact and
unconstrained in PostgreSQL and `DECIMAL(18, 3)` in DuckDB, where a unit price
of 0.123456 is stored as 0.123 and nothing is raised.

It is Varda's `text(20)` rather than a database's `VARCHAR(20)`, because the
first is a claim about the column and the second a choice of one engine for every
reader. Each dialect spells it its own way.

Nothing gets a default. A width nobody chose would be wrong in the direction
that looks like working output. [`V707`](reference/rules.md#v707) asks the
question where it costs most, of a decimal measure, and asks nothing of text,
because a warning that fires a dozen times on a small star gets switched off,
and takes the measures with it.

## Why a bound is checked on numbers only

A bound is a claim about data, so it follows a code list exactly: a `CHECK`
under `enforced` where the engine has one, a query in the assertions at
every level, a comment in the DDL wherever no `CHECK` is declared, and
`info` in the module. The DDL writes `BETWEEN` and the module
`between()`, so the two state one condition.

Only numbers. On text the order is the database's collation, so one `CHECK`
accepts different values on PostgreSQL and SQL Server. A date's literal is
spelled differently on every engine. A bound on either is a warning saying no
file carries it, rather than a `CHECK` that means different things in different
places. A minimum above the maximum is an error: no row could satisfy the
`CHECK`.

## Why the RDF mapping needs a setting, and writes so little

Every other generator writes its file for every model. `r2rml` writes nothing
until `rows:` says where the rows have their addresses, and that is not a
default waiting to be chosen. An address is a promise to whoever keeps it. One
Varda made up, from `iri:` say, would be in other people's systems before
anybody decided on it, and a different one later would break them all. It is a
setting in the committed file and not a flag, so `generate` and `verify` still
agree on what there is.

The key in an address is the natural key because it is the only one that means
something outside the database. A surrogate key is the loader's: number the rows
anew and every address names another thing.

The mapping holds only what is meant exactly, and a mart usually means a good
part of itself less than exactly. A total weight is close to a weight, and
written as one it would be summed with the weights of its parts. The binding
manifest has every grade, because a person reads it. An RDF tool reads no
grades: a statement is there or it isn't. So what is left out is named in a
comment, with the reason, and the way to have it in is to say what it means.

For the same reason a column of codes needs a property. The code says which term
it is and nothing says what the row has to do with it: *is a*, *travels by* and
*was refused because of* are all columns of codes. Varda could write one general
property for them all, and it would be a statement nobody made.

The queries join and choose the last version themselves, rather than leaving
that to R2RML's own joins. An engine then needs only the simplest part of the
standard, and what comes out can be read, and run, as plain SQL.

## Why assistants get a server, and so few tools

`docs/model.md` is a file per model that an assistant can read, and in a small
mart that is enough. In a large one it is a lot of text about tables nobody
asked about. A tool gives the one table, and finds it by the word the user
used, which may be in no file at all: *Zending* is in the vocabulary.

The tools have the names, the arguments and the words of termloom's. Two
servers that described one table differently would leave an assistant to work
out which is right. So the answers start from the binding manifest, which is
all termloom has, and a test holds them against what termloom said of the same
one. What varda adds, only the model knows.

The third tool, `explain`, is about words and not about tables. A person asks the
assistant what *semi-additive* means as easily as they ask it for a query. The
answer is the text the form has, with the address of the page that says more.

There is no tool that runs SQL. That would need a connection, with rights on
the data, and an assistant that has one doesn't need varda's.

An answer about a project with mistakes comes with a warning rather than not at
all. Somebody is often halfway a change, and the other tables are fine.

The protocol is written out in the module, about two hundred lines, because the
library for it would be the second dependency of a package that has one. It has
two generations. Until 2025-11-25 an assistant starts with `initialize`, and since
2026-07-28 each request says itself which version it speaks. Assistants change at
their own pace, so the server answers both.

## Why there is a dialect, and why its default is named

There is no neutral SQL to emit, and saying there was is how the wrong thing
got emitted for years. The type table was PostgreSQL's the whole time. Run
against SQL Server it produced `BOOLEAN`, which does not exist there, and
`TIMESTAMP`, which does exist and names a row-version counter with no date in
it — so `valid_from` and `valid_to`, the columns that hold a dimension's
history, would have held an incrementing number on a dimension that had just
passed every check. Nothing would have reported it.

So the default dialect is `postgres`, not `neutral`. The output has not
changed; the claim about it has. A dialect that is named can be checked, and
one that is assumed cannot.

```
varda generate my-mart --dialect sqlserver
```

| | `postgres` · `duckdb` · `snowflake` | `sqlserver` |
| --- | --- | --- |
| `timestamp` | `TIMESTAMP` | `DATETIME2` |
| `timestamptz` | `TIMESTAMP WITH TIME ZONE` | `DATETIMEOFFSET` |
| `boolean` | `BOOLEAN` | `BIT` |
| `double` | `DOUBLE PRECISION` | `FLOAT` |
| `uuid` | `UUID` | `UNIQUEIDENTIFIER` |
| `json` | `JSON`, and `VARIANT` in Snowflake | `NVARCHAR(MAX)` |
| `variant` | `JSONB` · `VARIANT` · `VARIANT` | `NVARCHAR(MAX)` |

A `Dialect` carries what actually differs and nothing else: the types with
another name, and how a schema is asked for. It is not an abstraction over
SQL. That is a transpiler, and a transpiler is a far larger thing to own than
a generator — the moment this grows a second opinion about `SELECT`, the
right answer is to stop and hand the output to one.

Engines are added by being verified, not by being plausible. `bigquery` and
`oracle` are absent for that reason: BigQuery has no `UNIQUE` constraint and
wants `NOT ENFORCED` on the keys it does have, and Oracle has no `CREATE
SCHEMA`, no UUID type, and spells half the base table differently. Neither is
a row in a type table, and half a dialect emits a file that looks right and
does not run.

DuckDB is the only engine the test suite can execute, which would leave three
tables nobody has ever run — the same condition that produced the `TIMESTAMP`
bug. So the tables are checked against sqlglot, which maintains the same
mapping as its entire purpose, for every type in every dialect. Where the two
disagree, one of them has moved and a person has to look.

One dialect refuses rather than emits. Under `sqlserver` a string column with
no width stops generation, because a `VARCHAR` with no length is
a `VARCHAR(1)` there and silently truncates every value to one character.
Widening it to `VARCHAR(MAX)` instead would have been the accommodating
choice and the wrong one: `MAX` columns cannot be key columns, so a natural
key emitted that way takes the whole file down at its `UNIQUE` constraint,
having read perfectly well.

## Why an empty schema names none

Every name is qualified by `--schema`, `mart` unless told otherwise,
because a DDL file whose tables land wherever the connection points is one
whose result depends on who ran it. But some warehouses want exactly that:
a PostgreSQL database that picks the schema through `search_path`, one DDL
deployed into a schema per tenant or per environment, SQLite in a test.

`--schema ""` used to render `CREATE SCHEMA ""` and `""."dim_customer"`,
which no engine accepts, and `sa.MetaData(schema="")`, whose tables are
keyed `.dim_customer`. Now it means no schema, in every generator. The
DDL creates no schema and says so in its place, and every file names its
tables bare. The module's `metadata` is `sa.MetaData()`. The catalog
queries in `binding_assertions.sql` ask for the engine's current schema
instead of a named one. On SQL Server, `comments.sql` declares that schema
once as `@schema`, because `sp_addextendedproperty` takes a name or a
variable and not a call.

It is the one flag every generator already reads, not a setting of the
module's. The module and the DDL are checked against each other by
building both, and a module without a schema beside a DDL file with one
would fail that check by design.

## Why enforcement is a level, not a switch

A constraint in a `CREATE TABLE` is two things at once. It is a claim about
the data — these columns identify a row, this key names a row that exists —
and it is an instruction to the engine to verify that claim on every write.
Varda emitted both together because SQL spells them with one word, and the
two have very different costs.

The checking dominates a bulk load. Measured on DuckDB against a 200,000-row
dimension and a 2,000,000-row fact, the same load takes twenty-three times as
long with the constraints in place as without, and the distribution is
lopsided: a dimension's `PRIMARY KEY` is around two percent of that overhead
and the fact table's grain `UNIQUE` and its foreign keys are the rest. Plenty
of warehouses are loaded by a pipeline that already guarantees these
properties, and pay for the guarantee a second time, row by row, forever.
Plenty of others run on an engine that cannot enforce a key at all.

So `--constraints` takes a level rather than a boolean, and the level names
what is wanted rather than what to emit.

`enforced` is the default and today's output. `asserted` says the claims hold
and the loader is what makes them hold. `none` asks for bare tables.

`asserted` is one intention with two renderings, and which one arrives is a
property of the engine. Snowflake, which records a key and never checks it,
gets `RELY` — the mark that turns a recorded key into one the optimizer will
eliminate a join against. PostgreSQL, DuckDB and SQL Server have no way to
say it, so the constraint is dropped and written into the file as a comment
naming what the loader is being trusted to hold. That is not a silent
degradation: the header names the level on every level, including the
default, and a claim that vanishes without a word is a claim nobody knows is
being made.

Two things stay at every level. `NOT NULL` is what a column *is* rather than
a claim about which rows go together, and it does not register on a load; a
surrogate key that loses its `PRIMARY KEY` picks it up instead, because half
of what a primary key says is free. Type facets stay for the same reason — a
`VARCHAR(20)` that stops being twenty characters wide is a different schema,
not a faster one.

The levels are ordered rather than independent because SQL orders them.
A foreign key's target must carry a primary or unique key, so a level that
dropped a dimension's `PRIMARY KEY` while keeping the facts' foreign keys
would emit DDL that does not parse. Three named levels cannot express that
combination; four booleans could.

A `CHECK` is the exception, and so it is a setting of its own, `--checks`.
It is a claim about one column's values: nothing in SQL depends on it, it
depends on nothing, and it needs no index. Measured on DuckDB against
2,000,000 rows, a bound and a code list add a fifth to a load with no
constraints, where a `PRIMARY KEY` adds four and a half times it, and a
`UNIQUE` more. So a mart at `asserted` for its keys' sake may keep its
`CHECK`s, and a mart at `enforced` may leave them to the assertions. Left
out, it follows the level, and the header names it only where it differs,
so a run that does not use it generates what it always did.

One refusal became conditional. Two dimensions that reference each other are
legal — `V404` permits it — and have no `CREATE TABLE` order that satisfies
both while the foreign keys are inline, so `enforced` refuses and names them.
Under the weaker levels the file declares no references, nothing in it
depends on the order, and the same model generates. The dependency ordering
still runs, so that changing the level produces a diff about constraints and
nothing else.

## Why a generated key draws from a sequence

A surrogate key is the load's to assign by default. A load that assigns
keys knows each one as it writes the facts that point at it. A key the
database fills in also hides a load that forgot it: `NOT NULL` refuses a
row with no key, and a default gives it one. That default is a trade, not
a mistake, and plenty of warehouses make it, so `--surrogate-keys
sequence` makes it on request. `loader` stays the default.

Under `sequence` each surrogate key gets a sequence of its own, and the
sequence is the key's default. Three choices in that sentence were made
against the obvious alternative.

**A sequence rather than an identity column.** DuckDB has no identity
column, in any of the three syntaxes the other engines use. SQL Server's
`IDENTITY` refuses a key it did not assign unless `IDENTITY_INSERT` is
switched on for that one table and session. A sequence exists on all four
dialects here, with one meaning on each.

**A default rather than an assignment.** A key the load does give is kept.
An unknown-member row at `-1`, which [`V408`](reference/rules.md#v408)
asks for, and a date dimension keyed `20240101` both give their own, and
both work unchanged under either mode.

**Only a whole number draws.** A sequence yields integers, so a key draws
only when its type is `integer` or `bigint`, or is declared in terms of one. A
`uuid` key with `DEFAULT nextval(...)` is refused by PostgreSQL at
`CREATE TABLE`.
DuckDB accepts it and then fails the first insert that leaves the key out.
So any other key stays the loader's, and the DDL says so in a comment
beneath the table. Refusing the run instead would make the mode unusable
for a model that mixes uuid and integer keys. A database-made uuid, such
as `gen_random_uuid()`, is a different default from a sequence, and no mode
asks for it.

**A name derived, not configured.** `<table>_<column>_seq` is
PostgreSQL's own name for a serial column's sequence. A mart adopted from a
database built that way already holds a sequence of that name, counting
from where its loader left off, and both generators name it rather than a
new one beside it. A configurable template would be one more setting to
get wrong, for databases that have not appeared yet. A sequence name that
another table or sequence already has stops generation, because
PostgreSQL keeps both in one namespace.

The SQLAlchemy module names each sequence twice on its column. As the
column's `server_default`, it is the database's default, for a table the
module creates and a loader that never goes through SQLAlchemy. It is also
the column's own default, so SQLAlchemy draws the next value itself when an
insert gives none. An adopted database needs that second one:
`create_all` creates what is missing and alters nothing, so an existing
table has no database default. Given only `server_default`, SQLAlchemy
leaves the key out of the insert, and `NOT NULL` refuses it.

It is a flag rather than a generator's setting, like `--constraints`. Two
generators must agree on it — the DDL and the module are checked against
each other by building both — and each generator's setting is its own.
Only a surrogate key draws. A durable key is shared by every version of a
type-2 member, so a default would give each version its own.

The module stops being database-neutral in this mode, and its header says
so: SQLAlchemy cannot create a table whose default is a sequence on an
engine without sequences, such as SQLite.

## Why a code list is text by default, and a type on request

A column whose type is a code list holds one of its codes. There are two honest
ways to store that, and `--enums` chooses between them.

`check`, the default, stores the code as text as wide as the longest one.
Under `enforced`, a `CHECK` lists the codes, and `assertions.sql` queries
for any value outside the list at every level. It runs on every engine.
The list is a constraint, so `asserted` and `none` can leave it to the
loader, like any other claim.

`native` makes each code list a type of its own, `CREATE TYPE … AS ENUM`,
on PostgreSQL and DuckDB. Snowflake and SQL Server have no such type and
store the list as `check` does, and the file says so. A type is what the
column is, not a claim about it, so it holds at every level, as
`VARCHAR(20)` does. A warehouse that already stores its codes as types
needs this, or the generated DDL is a migration from `ENUM` to `VARCHAR`.

`check` is the default because a code list changes. When an ontology
release retires a term, `bind enums` drops its code, and the rows already
loaded keep it until someone remaps them. Each engine makes this harder
for a type in its own way:

- PostgreSQL can add a value to an enum but can never remove one.
- DuckDB cannot alter an enum at all. A new list means a new type and every
  column holding it rewritten.
- A query comparing a PostgreSQL enum with a code its type does not hold
  is refused rather than answered. So `binding_assertions.sql` compares a
  native column as text.

DuckDB's `CHECK` is no easier to change, though. It can be neither dropped
nor added once the table exists. A list that an ontology owns is easiest
to follow under `check` with `--checks asserted`, where the list is a query
and not part of the table, whatever the level does with the keys.

**The type's name is derived, unless the list says its own.** It is made
from the list's name the way a table's is: `TransportMode` is
`transport_mode`. A database already holding that type meets it, and
`create_all` leaves it as it found it. `physical_name:` is for a database
that calls it something else. SQLAlchemy does by default: its type for a class
`TransportMode` is `transportmode`. Naming the list `Transportmode` instead
would change the Python class and what people read, only to suit the database.

There is no `naming:` for these types. What `naming:` has is a prefix or a
pattern, and `transportmode` is neither. One setting for all lists would also
rename the types that are already right.

A type whose name a table already has stops generation, because PostgreSQL
gives every table a type of its own name. Two lists with one type name stop it
too. A `physical_name:` solves both.

**A list can go its own way, with `storage:`.** A database that people made by
hand often has both, and then neither mode describes it: `varda compare` reported
the text columns under `native` and the types under `check`. That `compare` takes
one for the other was the alternative. But the two differ: a type refuses an
unknown code, sorts in the order of the list, and takes a migration to change. It
is a fact about the list and not about the run, so it is in the file of the list.
And not at a column: a list that is text in one table and a type in another is
two, until somebody has a reason for one.

It is a flag rather than a generator's setting, for the reason
`--surrogate-keys` is. The DDL and the module must agree on it, and so
must `binding_assertions.sql`, which compares the codes the DDL stores.

**The Python enum is generated either way.** The module has a `StrEnum`
for each code list, its values the codes. A member is the code, so a
loader can write `TransportMode.SEA` wherever it would write `"SEA"`.
Under `native` the column's `sa.Enum` is built from it, and a row reads
back as a member. Under `check` the column stays text and
`info["codes"]` names the class. A column typed by the class would refuse
to read a row holding a retired code, and those rows are exactly the ones
`binding_assertions.sql` exists to find.

Two details of the `sa.Enum` were each a bug before they were a line.
`values_callable` makes it store the codes: without it, SQLAlchemy stores
each member's name, so `road freight` would be stored as `V_road_freight`.
`create_constraint=False` stops it adding a `CHECK` of its own on an
engine with no enum type. That `CHECK` is named after the type, so two
tables holding one list would collide on SQL Server. The table's own
`CheckConstraint` takes its place there, emitted only where the engine
stores the enum as text.

## Why the SQLAlchemy generator is Core and not the ORM

A star schema has no object graph to map. Its rows arrive in bulk and are
read in aggregate, so the identity map, the unit of work and lazy loading are
costs with nothing on the other side, and mapped classes would double the
surface the generator has to keep correct. Core is also the layer that
matches what Varda already knows — a name, columns, types and constraints —
which is what makes the emitted module and `sql/mart.sql` two renderings of
one model rather than two models. Somebody who wants an ORM maps against the
`MetaData` this emits.

Two things a `MetaData` carries that a `.sql` file cannot, and they are the
reason this exists at all.

`sa.Table` and `sa.Column` both take an `info` mapping that SQLAlchemy stores
and never interprets, so what the model says reaches runtime. A consumer holding
the module reads `SEMI_ADDITIVE over date_key` off a column and refuses the
sum while the query is still being built, with no Varda installed. Until this
generator, a measure's additivity reached no machine-readable output at
all: the rules call an unclassified measure the
most expensive error a dimensional model produces, check it, and then the DDL
gives the semi-additive balance and the additive quantity the same `NUMERIC`
and records the difference nowhere.

`comment` becomes a real `COMMENT ON TABLE` or `COMMENT ON COLUMN` when the
metadata is created, which is where `information_schema` and every BI tool
look. The DDL writes descriptions as `--` comments and the parser discards
them.

It is the same text as in `comments.sql`. When the module had only the
description, a database had two sources for one comment: Alembic took back what
`comments.sql` had set, and `binding_assertions.sql` reported what `create_all`
had. So there was no option for it: one that is off for one of the two would be
that again.

`comments: description` is an option of the run, and all three read it. It came
with a mart whose databases had comments already, written by hand. There, 1,465
columns and 132 tables of a new database differed from an old one in the comment
only. It gives the description to the letter, because a full stop added is a
difference too. `full` stays the default: what an agent reads in the catalog
before it writes a query is what these comments are for. There is nothing in
between, such as full without the sentence about sums. A sentence that is wrong
is an answer in the table file that is wrong, and the website, `bindings.json`
and `varda mcp` repeat it.

## Why the SQLAlchemy module names no database

The DDL names one engine per run, deliberately, because there is no neutral
SQL. The SQLAlchemy module is the opposite artifact on purpose: generic types
throughout, no dialect imported, one file every engine reads. That is the
whole reason to have both.

Which means Varda does not correct SQLAlchemy's type table, and there is a
temptation to. `sa.DateTime()` compiles to `DATETIME` on SQL Server at every
server version rather than `DATETIME2` — 3.33 ms resolution and a floor at
1753, which is close to the bug the named dialects exist to prevent. One
`with_variant` would fix it.

It is not taken, because the same judgment was already delegated one line
away. Identifier quoting is SQLAlchemy's: it quotes reserved words and
anything not plain lower case and leaves the rest bare, where Varda quotes
everything, and Varda does not second-guess it — a per-dialect list is
maintained by people who do it for a living, which is the argument `sqlglot`
is already trusted on. What a type means on each engine is the same kind of
knowledge kept by the same people. Pinning one engine's spelling into every
module would take half of that judgment back while leaving the rest, and put
`from sqlalchemy.dialects import mssql` into modules read by people who will
never touch SQL Server.

Where Varda does have an engine-specific opinion, it is in `sql/mart.sql`
under `--dialect sqlserver`, which is the artifact for creating tables on a
named engine. The generated module's header says so, so a reader who needs
`DATETIME2` knows where it lives.

The divergences are pinned rather than left to chance: a test compiles every
range against PostgreSQL and SQL Server and asserts each lands either on what
the dialect tables name or on a listed exception — nine of them, each with the
reason it is tolerated. A new disagreement from either side fails there. Two
of the nine are worth knowing about because they read worse than they are:
`sa.Date()` and `sa.Time()` are gated on the *connected* server's version and
resolve correctly against any SQL Server 2008 or later, so `DATETIME` is what
they compile to with nothing connected and not what a real deployment gets.

One SQLAlchemy default is corrected, because it is not a dialect opinion at
all. An integer primary key renders as `SERIAL`, since SQLAlchemy reads it as
one the database generates; a warehouse surrogate key is assigned by the
loader, and a sequence default would quietly fill in for a load that left it
null. Every surrogate key carries `autoincrement=False`.

There is no second table of ranges. `gen_sql.TYPES` decides what a range
means, `gen_sqlalchemy.TYPES` says which generic type renders that decision,
and a test asserts the two cover the same ranges.

## Why the claims outlive the constraints

Turning enforcement off would otherwise withdraw a guarantee. Several
arguments in this package rest on a wrong model failing visibly at load — a
grain missing a column, a natural key that repeats — and all of them assume
the database is checking.

So the claims do not disappear when the constraints do. `sql/assertions.sql`
carries every one of them as a query that returns the rows breaking it and
nothing when it holds: uniqueness as `GROUP BY ... HAVING count(*) > 1`,
references as a `LEFT JOIN` finding rows with no target.

It is generated at every level, not only the weak ones, because it is worth
running against an enforcing database too and because a generator whose
output appears and disappears with a flag is one nobody wires into a
pipeline. Three properties make it more than a cheaper substitute. It runs
once per load rather than once per row, which is when the answer can differ.
It reports — a violated constraint aborts a transaction and names one row, a
violated assertion hands back every offending key and how many rows carry it.
And it is plain SQL, so it runs on the engines that have no Varda dialect and
cannot enforce a key at all; on a lakehouse this file is not the cheap option
but the only one.

Nulls follow SQL's reading, which is the reading the constraints use: a
`UNIQUE` key holding a null is not a duplicate, a null foreign key is not an
orphan. An assertion stricter than the constraint it stands in for would
report rows the database would have accepted, and a check that cries wolf is
one people switch off.

What it does not do is make claims of its own. It asserts exactly what the
DDL can be asked not to enforce — primary keys, uniqueness, references — and
nothing else. `NOT NULL` on an ordinary column is never dropped, so there is
nothing to relocate, and asserting it anyway would be this file starting to say
things the model did not. The length of a text is the exception, on one engine.
DuckDB takes `VARCHAR(20)` and stores a longer text without a word, so there the
DDL states a length that nothing holds. For DuckDB, and only there, the file has
a query for it. It is also the one query that isn't the same on every engine,
since they don't agree on what the function is called. Both generators read `analysis.unique_claims` for the same reason: one claim computed in two
places is one claim that eventually disagrees with itself.

## Why expectations are a file of their own

Some of what a model says about its data no constraint can state. A type-2
dimension's versions of one entity must not be in force at once, and only
the latest may be current; a level reached through a foreign key must sit
under one parent. These follow from roles and hierarchies the model already
declares, so checking them is not Varda making claims of its own — but they
are not claims the DDL could have enforced either, and `assertions.sql` is
defined by that. It returns nothing exactly when the dropped constraints
would have held, and a file that also returned rows for a sound history
would lose the one meaning that makes it safe to wire into a pipeline. So
the second kind of claim is `sql/expectations.sql`, written the same way:
plain SQL, one query per claim, nothing returned when it holds.

What it checks is decided by what the model's own semantics make checkable,
and they make less checkable than a first reading suggests. A plain level's
column identifies a member only under its parent — Springfield is a city in
several states, and the path names one of them — so a brand appearing under
two categories is two brands, not a fault, and the file says nothing about
it. Only an identity that stands alone can be held to one parent: a foreign
key, which names one row of another dimension, or a level in a hierarchy
declared `strict: true`, which says its values stand alone. Strict is off
by default because the Springfield reading is the one the path itself
implies; a default the other way would report sound models as broken.

Completeness is the opposite case, on by default. A row holding a brand and
no category drops out of every roll-up by category, under any reading of
what a brand is, so the hierarchy claims it unless it says
`complete: false`. Not where the parent column is required, which the DDL
already states.

A type-2 dimension's hierarchies are checked for completeness and nothing
more. Its rows are versions, and a city moving region is history rather
than a contradiction. Checking roll-up for each version alone needs the
current row, which only some designs mark, and the history checks
themselves are as narrow: the current row is
checked only where a flag names it, because a window closed by a far-future
sentinel has no current row a query could find without guessing the
sentinel. The overlap check still catches two open versions, sentinel or
null.

## Why hints are a third file

`additive` is a claim about the world, and no query can prove it. But an amount of
the whole that is repeated on each part leaves a trace: rows that differ only in
one column of the grain, all with the same amount. That is worth asking about and
is no mistake by itself. A row from `assertions.sql` or `expectations.sql` is one,
which is what makes it safe to stop a load on them. One query that may be wrong
would end that, so `hints.sql` stands apart. It is generated from `additivity`
alone, takes no threshold, and gives counts for a person to judge.

The percentage that is empty in each column, per year, has no threshold either. In
the tenders of eleven years, half of the awards had no contract notice, and every
check was content. A limit, such as *at most 5% empty*, asks for a number that nobody
knew. Reporting only what differs from the years before would have missed it, as it
was so in every year. So the query shows all years, and leaves the judging to whoever
knows the data. In the same way it shows the first and last day of a code, and no
check compares a code with a period: an award of 2018 rightly names a procedure that
the law had dropped in 2016.

## Why the grain sentence is not checked against the columns

A fact declares its grain twice — as columns and as a sentence — and nothing
compares them. That looks like an omission and is not.

A rule that compared them would have to read English prose, and it would be
right only for the phrasings it recognized: silent on `each row is one
shipment leg`, and wrong about `one row per order line` over a grain of order
number and line number, which is how the sentence is normally written. A check
that fires for some phrasings and not others is unreliable rather than weak,
and an unreliable check is worse than none — it invites you to stop looking
while giving you nothing to lean on.

The failure such a rule would reach for is caught exactly, further down. A
grain missing a column becomes a `UNIQUE` constraint that fails on load:
language-independent, and impossible to write around. Under
`--constraints asserted` or `none` the constraint is not there to fail, and
the same grain becomes a query in `sql/assertions.sql` that returns the rows
sharing it. Later than a load that aborts, and the argument holds either way:
the check is somewhere, it is not English, and nothing about how the sentence
is phrased changes what it finds.

There is a second cost, and it is the one that decides it. A rule shaping the
sentence teaches people to write for the rule. The sentence exists to carry
intent to a person, and a grain statement written to satisfy a linter has
already lost the thing it was for.

## Why type 2 does not require a validity window

The obvious rule — a type-2 dimension must have a start and an end column —
would reject working warehouses.

Type 2 is defined by keeping a row per change, not by how the current row is
identified, and at least three mechanisms are in normal use: a closed period,
a start plus a current flag with the end derived from the next row, and a bare
counter with no timestamps at all. Data Vault does not store an end column;
it computes one as a view over an insert-only satellite. Kimball recommends
effective date, expiration date and current indicator together, but that is a
recommendation rather than the definition.

So the rules are the ones that hold across all three. A versioning column on a
type 0 or type 1 dimension is an error, because those keep no versions to
bound. An end with no start is an error, because it bounds nothing. Two
columns claiming one role is an error. A type-2 dimension marking none of them
is a warning — something must distinguish the rows, and Varda cannot insist
which.

The same reasoning names the roles. `VERSION_START` rather than `valid_from`,
because dbt's `dbt_valid_from` and Data Vault's `LOAD_DATE` both record when
the warehouse observed a change rather than when it was true. A role named for
validity would invite asserting business time about a load timestamp, and
nothing in the model could tell.

## Why generated docs

The [fields](reference/fields.md), [rules](reference/rules.md) and
[command line](reference/cli.md) pages are built from the package at
docs-build time and never committed.

A hand-written table of the rules disagrees with the code within two
releases, and the disagreement is invisible because both halves look
authoritative. Reading the same registry `varda check` reads means the docs
and the tool cannot give different answers.

The same script documents *every* active extension, so an organization
building these docs with its own extension installed gets its own fields and
rules documented for free.

## Why the docs generator is a script, not a plugin

`scripts/gen_reference.py` writes plain Markdown into a git-ignored
`docs/reference/` before the site build, rather than hooking into a
generator's plugin API.

That has paid off once. The site was built with Material for MkDocs, which gets
no updates after 5 May 2027, and now with its successor
[Zensical](https://zensical.org), which termloom's site uses too. The script
didn't change, and neither did a page: a plugin would have had to be written
again.
