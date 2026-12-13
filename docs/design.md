# Design notes

The decisions that are expensive to reverse, and why they went the way they
did. The full handover specification lives in
[`SPEC.md`](https://github.com/mluttikh/varda/blob/main/SPEC.md).

## Invariants

Each is enforced in code and covered by a test. Changing one is a design
decision, not a refactor.

**One party, one namespace.** An extension owns exactly one prefix. Reserved
prefixes are refused; duplicates are refused.

**Extensions add, they never redefine.** An extension may not redeclare an
enum or class another extension owns. Widening `Additivity` from outside
would turn every generator's exhaustive dispatch into a silent fallback.

**The core goes through the public interface.** `varda` is itself an
`Extension`. If the core needed a privilege the mechanism does not offer,
that is a defect in the mechanism.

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
environment, no dict-ordering dependence. Tables are sorted by name so that
moving a class in the source does not reorder the output.

**Unknown values raise; they never default.** An unmapped SQL range raises
`GenerationError` naming the column. A column silently typed `TEXT` is a bug
that surfaces years later as a comparison that does not do what it looks
like.

**Rule codes are permanent.** `V703` goes in commit messages and exemption
lists. Retire a code by deleting it; never reuse it.

**Severity conflicts are refused, not resolved.** See
[Extending](extending.md#severity).

**The typed boundary holds.** One internal module reads LinkML, and what it
hands on is a snapshot of frozen, concrete types holding nothing LinkML made.
`mypy --strict` passes. See *Why an extension reads a snapshot*.

**The profile namespace never changes.** See below.

## Why an extension reads a snapshot

A rule walks a `Model`, and a `Model` is data: read once from the LinkML
schema, frozen, and holding nothing LinkML made. The alternative — a typed
view reading a live `SchemaView` on every access — handed out the LinkML
objects underneath it, and an extension used them. That made LinkML's
untyped classes part of what an extension depended on, whatever the
documentation said, and left nothing that could be versioned.

What Varda *concludes* from a model is kept apart from it, in `analysis`:
the uniqueness a dimension's roles imply, the key a foreign key lands on,
the order tables are created in. The model changes only when the
vocabulary does; a conclusion tightens whenever Varda finds a case it reads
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
- **Raw annotations stay.** Some rules need an annotation as it was
  written, not as it was parsed: whether a facet was declared at all,
  whether a physical name was declared or derived, the value that would not
  parse. So every element carries `annotations`, across every prefix, and
  that is also how an extension reads its own vocabulary.
- **Lenient construction.** A value outside its enum leaves the typed field
  `None` and stays in `annotations`, where V002 reports it. The rules that
  ask whether an annotation is missing read the raw annotation, so a
  misspelled role is reported once, not also as absent.
- **Built, then frozen.** Back-references make the graph cyclic, so the
  adapter builds it in two passes and sets them before anything else sees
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
lives, the address a published bundle will have. They are a table in
`varda.toml` rather than a flag or a field of `Options`. Not a flag,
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

## Why the run's options are in varda.toml as well as flags

`--schema`, `--dialect`, `--constraints`, `--surrogate-keys`, `--enums` and
`--imported-in` were flags only (`--checks` came later). Each changes what is written, so a
project that needs four of them had to pass all four to every `generate`
and every `verify`, in pre-commit and in CI, and one forgotten showed only
as "mart.py differs". That is the argument for settings over flags above,
and it applies to these too.

`[options]` holds them, keyed as the flags are spelled, so moving a
command line into the file is a copy. They stay one table for the whole
run, not a setting per generator, because the DDL and the module are
checked against each other and must be built with the same answers. A
flag overrides the file, for a one-off run. `api.generate` without
options reads the file too, so a script and the command line build the
same run.

Only these six. `--out`, `--only`, `--strict`, `--skip-imported` and
`--force` decide where a run writes, what it runs and whether it may, not
what it writes, so forgetting one never makes `verify` disagree with
`generate`. One `[options]` serves every model under its `varda.toml`,
as `[output]` does. Two models that need different options are two
directories.

## Why a file is moved by varda.toml and not by its generator

Every file a run writes has a reader, and the readers look in different
places:

- a loader imports the module from a package;
- a docs site builds the model page from its own tree;
- a pipeline runs the assertions beside its other SQL.

One `--out` tree suits none of them. Running `generate` once per reader,
with `--only` and a different `--out`, works until CI has to repeat each
invocation exactly.

`[output]` names a generator, by the name `--only` takes, and says where
its output goes: `sqlalchemy = "src/warehouse/tables.py"`. The first draft
keyed it by the path the generator declares, and the result read as one
path assigned to another. The generator's name is what a user already
types. A generator that writes several separate files has a table of its
own, `[output.<name>]`, mapping each declared path to its target, because
a single target would not say which file it was for. It does not add a
setting to the generator. Moving a file is a question about the
project, not about the generator, so the core answers it once, and an
extension's generator is moved exactly as the core's are. Generators still
produce the paths they declare. The move happens only when a run is
written and compared, so no generator knows where its output lands, and
none has to.

A target is relative to `varda.toml`, not to `--out` or to where the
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

A generated file that named another by path would be wrong after a move,
so none does. The DDL says *the assertions* check a code list, and the
module points to *the DDL generated with* `--dialect sqlserver`. Neither
names `sql/assertions.sql` or `sql/mart.sql`.

## Why a foreign key is an annotation and not a LinkML reference

A foreign key could be written the LinkML way: `range: DimCustomer`, with the
dimension's surrogate key marked `identifier: true`. That would show the
relationship to the stock generators, which `varda:references` does not.
Run against linkml 1.11, the same two-table model written both ways gives:

| | `range: integer` + `varda:references` | `range: DimCustomer` + `identifier: true` |
| --- | --- | --- |
| `gen-erdiagram` | no relationship | drawn, as `\|\|--\|\|` — one-to-one, where a fact to a dimension is many-to-one |
| `gen-json-schema` | `integer` | `integer` |
| `gen-pydantic` | `int` | `int` |
| `gen-owl` | `customer_key` is a `DatatypeProperty` | `customer_key` is a `DatatypeProperty` **and** an `ObjectProperty` |

OWL settles it. Attributes of the same name share one property IRI, so a
fact's foreign key and the dimension's surrogate key become one property,
typed two incompatible ways. OWL 2 DL requires object and data properties to
be disjoint, so the ontology is no longer valid. This is not an edge case.
Kimball naming gives a foreign key its target's key name, and all 16 foreign
keys in `retail.yaml` and `snowflake.yaml` follow it. Avoiding the clash
would mean renaming every foreign key or giving each its own `slot_uri`.

The change would get one diagram tool a relationship drawn with the wrong
cardinality and leave JSON Schema and Pydantic unchanged. It would also break
OWL for every model, reverse V804, and make a column's type depend on its
target. The relationships belong in Varda's own ERD generator, which can draw
many-to-one correctly.

## Why the namespace is a w3id.org IRI

The schema `id` is `https://w3id.org/varda` and the `varda:` prefix expands
to `https://w3id.org/varda/`.

Both are copied into the `prefixes:` block of every model anyone writes and
into every RDF graph generated from one. They can therefore never change.

A domain can lapse, be sold, or outlive the organization that registered it,
and a lapsed domain baked into published schemas is unrecoverable.
[w3id.org](https://w3id.org), run by the W3C Permanent Identifier Community
Group, separates the identifier — permanent — from the redirect target, which
is a one-line change. LinkML itself works this way.

## Why the profile is split, and which half a model imports

Varda ships two schemas. `varda.yaml` is the vocabulary — the annotation
classes, the enumerations, the shapes of the structured annotations.
`types.yaml` holds one type, `uuid`, and is what `imports: - varda` resolves
to. A model imports the second and never the first.

The split exists because a LinkML import is a **union**. Everything the
imported schema declares becomes part of the importing schema, and every
generator that walks the class list emits it. While the vocabulary was
importable, a model following the documentation got four classes it never
declared, and every stock tool duly rendered them:

```
gen-erdiagram   12 entities, 4 of them ColumnAnnotations, Hierarchy,
                Level, TableAnnotations — none of which is a table
gen-json-schema 4 phantom $defs, plus 5 enums nothing is ranged on
gen-pydantic    4 phantom models
gen-owl         4 phantom owl:Class, for objects never instantiated
```

That falsified the claim this package is built on — that a Varda-annotated
model is an ordinary LinkML schema every other tool reads correctly. The
claim was true for a model that did not import the profile and false for one
that did, which was the configuration the docs told people to write.

The two files are read by different parties for different reasons, and that
is what makes the split natural rather than a workaround. The vocabulary is
*read*: `varda check` opens it off disk, which is why a model never needed to
import it to be validated. The type is *imported*: a range has to resolve for
the file to be a legal LinkML schema at all, and LinkML has no `uuid` among
its built-in types. Reading needs no import. Only naming does.

So `Extension` carries both, and `varda importmap` is built from `types`
alone. An extension that declares only annotations — which is most of them —
appears in the map not at all, and a model cannot import it even by mistake.
An extension that does declare a type puts it in its own types schema, and a
load-time check refuses one carrying a class or an enum, where the message
can name the file.

`imports: - varda` still means what it always did, so no existing model needs
an edit. What changed is what arrives.

One thing the split does not fix. `imports: - varda` is symbolic, so a stock
tool run straight at a model cannot resolve it — the generators take
`--importmap FILE` and read JSON, which is what `varda importmap --json` is
for:

```console
$ varda importmap --json > im.json
$ gen-erdiagram --importmap im.json mart.yaml
```

A model that never names `uuid` needs no import and no map, which is the
common case and is why `examples/snowflake.yaml` carries neither.

## Why an imported class is checked, and reported as somebody else's

A model is not always one file. A conformed dimension is declared once and
imported by every mart that uses it — that is what `imports:` is for, and a
dimensional tool should expect to meet it.

Everything reachable through `imports:` is a table of this model, and stays
one. The alternative is worse than it looks: an imported dimension is emitted
into this model's DDL and referenced by its facts, so a check that skipped it
would pass a model whose generated file creates a fact with a foreign key to
a table the file never creates. The rules need to see it too — a physical
name colliding with an imported one, a foreign key naming a class that does
not exist, a level reaching through a key into another schema are all faults
of *this* model that only a rule seeing both files can find.

What was missing was whose fault a finding is. Another team's unfinished
dimension failed every mart importing it, in a message naming a class that
appears in none of the files the reader has open:

```
ERROR V302  DimStore  (imported from conformed.yaml)
        no NATURAL_KEY column; nothing here says what makes two source
        rows the same business entity
```

`--skip-imported` drops those reports — the findings, never the tables. Every
rule still sees every class, so nothing a local model did wrong stops being
caught; what goes away is the report of a fault somebody in another
repository has to fix. It is on `generate` as well as `check`, because the
two commands promise not to disagree about whether a model is fit to generate
from, and the imported tables are emitted either way.

Whether a run *creates* an imported table is a separate question, and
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

One rule moved to make that safe. `V801` names the class a colliding physical
name is reported against, and it named the first in sorted order — which for
an imported class files the fault under the schema that was there first, and
would let `--skip-imported` hide a name this model chose. It now names a class
this model declares wherever one of them is, and the message still names both.

## Why annotations rather than a new format

A model annotated with Varda is a legal LinkML schema. Every other LinkML
generator consumes it and ignores what it does not understand.

The alternative — forking the metamodel, or inventing a format — buys
stricter validation at the cost of leaving the ecosystem. Nothing that reads
LinkML would read the fork, and every tool would have to be rewritten. The
validation Varda gives up is recovered by `varda check`, which is a smaller
thing to maintain than a parser.

## Why annotations are not a bolt-on

The obvious objection to the section above is that annotations are an escape
hatch — an untyped bag the metamodel tolerates rather than a way of saying
anything. That is not what LinkML means by them, and the difference has a
name in the language.

LinkML is self-describing: its metamodel is a LinkML schema, and every schema
is an instance of it. `instantiates` is the metaslot for extending that
metamodel. An element names a **metaclass**, and the metaclass's attributes
are the annotation keys legal on that element — typed, with ranges, and
required or not.

Which is the mechanism this profile already is. `TableAnnotations` and
`ColumnAnnotations` declare attributes with ranges and requiredness;
`varda:applies_to` says which kind of object each governs — a table, a
column, an enum or one of its values; the registry reads
them; `V001` refuses a tag they do not declare and `V004` refuses a shape
they do not describe. Varda built the pattern the language sanctions, and for
three releases did not write the line that says so:

```yaml
DimCustomer:
  instantiates: [varda:TableAnnotations]
  annotations:
    varda:role: DIMENSION
```

It is optional, and the shipped examples do not use it — deliberately. Every
annotated column is governed by the same class, so the declaration restates
what the next line already implies, and a model carrying it on every column
would be forty-two copies of one constant. Worse, an optional declaration
demonstrated everywhere teaches that it is required: the examples are read to
be copied.

What it adds, where somebody wants it, is a standard name for a relationship
that is otherwise knowledge held inside `registry.py` — legible to a reader,
and to any LinkML tool that grows `instantiates` enforcement, which the
language's own documentation describes as under development. `V005` checks it
when written, because the failure that matters is not a misspelling but
`varda:ColumnAnnotations` on a class: a real name, in an active profile, and
wrong.

One measurement is worth recording, because the obvious reading of it is
wrong. Because the metamodel is a LinkML schema, a model can be validated as
an *instance* of it. Doing that accepts every scalar annotation and rejects
`varda:grain` and `varda:hierarchies`, on both shipped examples.

That is not this profile failing to conform. An annotation value is ranged on
`linkml:Any`, and the JSON Schema derived from the metamodel renders it as
`["null", "boolean", "object", "number", "string"]` — a nested object of any
depth passes and a list does not, which is not a restriction anything named
`AnyValue` is meant to carry. The same file renders the same union with
`"array"` included a few hundred lines further down. Adding the word takes
both examples to zero.

So the structured annotations are conformant and the tool disagrees, which is
an upstream bug rather than an argument for restructuring anything here. The
profile reaches for LinkML's vocabulary before its own — `unique_keys` for
uniqueness, `unit` for units — on the reasoning in *Why uniqueness is
LinkML's and roles are Varda's*, not on this.

## Why the vocabulary is this small

Twenty-one annotations is not a first cut on the way to forty. It is the
deliberate size.

Every annotation in the core is one a newcomer has to read before they can
write a model, and one that every organization inherits whether it wants it
or not. Anything that differs between organizations — and cost centers,
retention and classification all do — costs less as an extension than as a
core concept everybody must ignore.

The parts deliberately left out of 0.1, with the reasoning for each, are
listed in `SPEC.md` §4. Analytical functions, model diffing, lineage export
and the drift gate all exist in a larger internal prototype and were cut.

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
levels: [country_name, state_name, city_name]
```

`city_name` is identified by country, state and city together. Nothing is
declared, and the same list in a snowflake — `country_key.country_name` and
the rest — derives `[country_key, state_key, city_name]` instead, because a
reference level is keyed by the foreign key it reaches through.

What remains is the case those defaults cannot reach: a level whose name is
not what tells its members apart, shown as `product_name` and identified by
`sku`. That is a single column, so `key` is a single column.

The alternative is to have a level declare the columns that identify it.
Such a declaration is the ancestor path written out by hand — a field
restating what the ordered list already says — and a level omitting it would
fall back to its own single column, which is wrong for exactly the
denormalized dimension a star schema exists to produce.

Nothing checks that members are distinct — that is a claim about data, the
same bargain [the grain sentence](#why-the-grain-sentence-is-not-checked-against-the-columns)
makes. [`V607`](reference/rules.md#v607) checks a declared key exists and is
the kind of column that can identify something.

A surrogate key and a foreign key make good keys and bad names: nobody drills
into `4718`. So they are legal in `key` and refused in `column`, which is the
same distinction from the other side.

## Why column order is LinkML's, and `rank` changes it

Column order rarely matters: a loader inserting by name does not see it. It
matters to a positional load, `COPY t FROM 'file.csv'` without a column
list. It also matters when a refactor that changes no meaning, such as
moving a foreign key into a shared slot, reorders the DDL, fails `verify`,
and leaves a rebuilt database ordered differently from the deployed one.

LinkML induces a class's own `slots:` before its own `attributes:`, so a
model had no way to put a shared slot after an attribute without making
every column a slot. `rank` is LinkML's own way to say where an element
goes, and it reaches a column per table through `slot_usage`. So Varda
honours it, as SchemaView's own ordering does: ranked columns first,
unranked ones after, each keeping LinkML's order. Rank 0 is a rank, though
SchemaView's helper sorts by `rank or inf` and loses it.

No Varda annotation for this, and no order by role (keys, then dimensions,
then measures). The first would be vocabulary for something LinkML already
says. The second would reorder every model that exists and impose a style.
Tables are not ranked: they are sorted by name and by what references what,
so moving a class in the file does not reorder the output.

## Why a target makes a foreign key, and only one default additivity exists

Both answer a model with hundreds of columns that repeat the same two
lines. LinkML has no way to share them: annotations do not pass down a
slot's `is_a`, so an abstract `position` slot carrying a role and an
additivity gives its children neither.

A foreign key wrote its role and its target, and the target already said
which role. `varda:references` on any other role used to pass: the
module's `info` said the column joined the table, while the DDL declared no
key and the assertions checked none. [`V410`](reference/rules.md#v410)
refuses it now. With that, a target means a foreign key, so the role may be
left off, as a level's identity is derived rather than declared.

A default additivity is a different kind of saving, because a default also
classifies the measure nobody has thought about yet, the one
[`V701`](reference/rules.md#v701) exists for. Which default is safe depends
on what a wrong one does. `NON_ADDITIVE` refuses a sum that was allowed,
which somebody notices. `ADDITIVE` sums a balance across time and
`SEMI_ADDITIVE` sums a ratio across everything else, and both produce a
plausible wrong number. So `NON_ADDITIVE` is the only default, and
[`V711`](reference/rules.md#v711) refuses the others rather than applying
them. A measure's own additivity still wins. Each measure reads as having
its additivity, so no generator and no extension needs to know about the
default; the docs page says which ones took it.

## Why a bound is LinkML's, and checked on numbers only

LinkML already has `minimum_value` and `maximum_value`, so Varda reads
those rather than adding vocabulary, as it reads `unit`. Until it did,
the model stated a bound and every generated file dropped it without a
word. A bound declared on a type reaches every column of that type, which
SchemaView does not do by itself.

A bound is a claim about data, so it follows a code list exactly: a `CHECK`
under `enforced` where the engine has one, a query in the assertions at
every level, a comment in the DDL wherever no `CHECK` is declared, and
`info` in the module. The DDL writes `BETWEEN` and the module
`between()`, so the two state one condition.

Only numbers. LinkML allows a bound on any range, but on text the order
is the database's collation, so one `CHECK` accepts different values on
PostgreSQL and SQL Server. A date's literal is spelled differently on
every engine. A bound on either is a warning saying no file carries it,
rather than a `CHECK` that means different things in different places.
A bound that is not a number, or a minimum above the maximum, is an error:
no row could satisfy the `CHECK`.

## Why uniqueness is LinkML's and roles are Varda's

A role says what part a column plays: the business identity a loader matches
on, the meaningless key facts join to, the instant a version began. LinkML's
`unique_keys` says which combinations of columns are unique. Neither follows
from the other — a surrogate key is unique and is not a business key,
`valid_from` belongs in a type-2 dimension's unique key without being an
identity — so both are read, and neither restates the other. Where a native
does say the same thing as an annotation, the annotation goes; this is not
that case.

Where the constraint comes from is the part worth stating. Varda derives one
from the roles: a type-2 dimension is unique on its natural key plus a version
marker. That derivation assumes a dimension has one natural key, which stops
being true the moment it is loaded from several sources that each identify the
thing their own way — a product with a barcode from one and a supplier part
number from another. Concatenating every natural key column into one
constraint produces something weaker than any single key, and inert as well,
since a null on one side leaves the row unchecked.

So a declared `unique_keys` replaces the derived constraint rather than joining
it. A table says it one way or the other, and one fact keeps one place to be
written.

And where several natural keys are present and nothing is declared, nothing is
derived. The concatenated constraint above was emitted in exactly that case
for a long time, on the reasoning that a merged key is better than no key; it
is not. Two natural keys mean either one compound identity — a store known by
its chain code and its store number — or two alternative ones, and the two
want opposite constraints: `UNIQUE (a, b)` for the first, `UNIQUE (a)` and
`UNIQUE (b)` for the second. A role says which columns are business
identifiers and cannot say how many identities they make, so `V306` asks the
model, as an error. Both silent answers are wrong: the merged form enforces
something nobody meant, and deriving nothing leaves an identity the database
does not hold.

One thing Varda does not read, and it is worth knowing which way it falls.
LinkML's `unique_keys` carries `consider_nulls_inequal`, and the defaults are
opposite on the two sides: LinkML counts two nulls as **equal** — the rows are
duplicates — while SQL counts them as distinct and admits both. The emitted
`UNIQUE` is always SQL's reading, so a key over a nullable column is enforced
more loosely than the schema states. That is usually the reading a warehouse
wants, and it is the only portable one: `UNIQUE NULLS NOT DISTINCT` is
PostgreSQL 15 and later, and DuckDB will not parse it. `V307` asks the
question where it has one answer — a dimension whose only identity is
nullable is a dimension whose uniqueness does not hold for the rows a repeated
load produces.

One asymmetry is worth knowing. Columns inherit — `class_induced_slots` pulls
a parent's slots down — and `unique_keys` do not: LinkML drops them from the
induced class. Varda walks `class_ancestors` by hand, because a table that
inherits its columns and loses the constraint over them is a disagreement
nobody can debug.

## What LinkML's OWL output carries

LinkML's OWL generator turns Varda's scalar annotations into ordinary triples
— `varda:role "DIMENSION"`, `varda:scd "TYPE_1"`. `varda:hierarchies` is
structured rather than scalar, and comes out as a single opaque literal
holding a printed Python structure. Nothing can query it.

So a model's roles and SCD types reach an RDF consumer and its drill paths do
not. That is worth knowing before reading the OWL output as a complete
mapping of a model.

## Why units are LinkML's and not Varda's

A unit is not a dimensional modeling concept. Nothing about a star schema
changes when a measure is euros rather than kilograms: the grain, the join
paths and the additivity rules are all the same either way. A unit is a
property of a quantity, and quantities are older and better standardized
than dimensional modeling is.

LinkML already carries one. Its `unit` slot has `slot_uri: qudt:unit` and a
`UnitOfMeasure` range holding `symbol`, `ucum_code`, `abbreviation`,
`descriptive_name` and `exact_mappings` — so a model can name a unit as
loosely or as precisely as it needs, and bind it to QUDT or UCUM, without
Varda inventing a vocabulary for it.

```yaml
net_amount:
  range: decimal
  unit:
    symbol: EUR
```

A `varda:unit` alongside that would be a second place to write one fact,
and two places to write one fact is how models come to disagree with
themselves. `V705` still asks every measure to declare a unit — two measures
in different currencies add up cleanly and wrongly — it just asks the
question of LinkML's slot.

## Why type facets are Varda's and not LinkML's

A unit is LinkML's because LinkML has one. A width is Varda's because LinkML
has none: there is no `maximum_length` on a slot or on a type, and no
`precision` or `scale` anywhere in the metamodel. The only native way to
bound a string is `pattern: '^.{0,80}$'`, which is a validation constraint no
generator reads back out as a width. So the choice is not between reading a
native and restating it. It is between carrying the fact and dropping it.

Dropping it is not neutral, which is the part worth stating. A column with no
declared width emits a bare `VARCHAR`, and a bare `VARCHAR` is unbounded in
PostgreSQL and means `VARCHAR(1)` in SQL Server — every string column in a
generated star truncating to one character on one major engine. A bare
`NUMERIC` is exact and unconstrained in PostgreSQL and `DECIMAL(18, 3)` in
DuckDB, where a unit price of 0.123456 is stored as 0.123 and nothing is
raised. A dialect settles the spelling of a type and not its width, so a
fact the model never stated is still a number the database picks.

```yaml
customer_id:
  range: string
  annotations:
    varda:role: NATURAL_KEY
    varda:max_length: 20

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

They are facets rather than one `physical_type: VARCHAR(80)` because a facet
is a claim about the column and an opaque type string is a claim about one
database. `V803` can check that a width sits on a range that has one, that a
scale has a precision beside it, and that the scale fits — none of which is
reachable inside a string the generator has to pass through untouched. The
same three numbers are re-spelled per dialect — see below — where a stored
`VARCHAR(80)` would already have chosen one engine for every reader.

Nothing gets a default. A width nobody chose is the same silent fallback the
range table refuses when it raises rather than mapping an unknown range to
`TEXT`: it would be wrong in the direction that looks like working output.
`V707` asks the question where it costs most — of a decimal measure, which
is a number somebody acts on — and asks nothing of strings, because a warning
that fires a dozen times on a small star is a warning that gets switched off,
and it would take the measures with it.

## Why a range is resolved through its `typeof`

A range names a type, and in LinkML a type may be declared in terms of
another one. A schema writing `money: {typeof: decimal}` and ranging a
measure on `money` is ordinary LinkML, and every LinkML generator resolves it
the same way: follow `typeof` until something concrete is reached.

Varda reads the chain rather than the name the slot happens to mention, and
reads it nearest first. Both halves matter. Reading only the name meant a
declared type validated cleanly and then stopped the generator — the pair of
answers that costs most, because the clean one is the one people trust.
Reading nearest first is what keeps `uuid` a `UUID`: it is declared
`typeof: string`, so a chain resolved from the far end would find `VARCHAR`
and hand back a 36-character column that sorts and compares as text.

The same chain answers whether a facet applies, which is why `money` may
carry a `precision`. Asking only the range dropped the facet and silenced
`V707` at the same time, so a measure on a declared decimal type went
unwidened and unwarned at once — the failure wearing both of its faces.

## Why there is a dialect, and why its default is named

There is no neutral SQL to emit, and saying there was is how the wrong thing
got emitted for years. The type table was PostgreSQL's the whole time. Run
against SQL Server it produced `BOOLEAN`, which does not exist there, and
`TIMESTAMP`, which does exist and names a row-version counter with no date in
it — so `valid_from` and `valid_to`, the two columns every `V5xx` rule is
about, would have held an incrementing number on a dimension those rules had
just certified. Nothing would have reported it.

So the default dialect is `postgres`, not `neutral`. The output has not
changed; the claim about it has. A dialect that is named can be checked, and
one that is assumed cannot.

```
varda generate mart.yaml --dialect sqlserver
```

| | `postgres` · `duckdb` · `snowflake` | `sqlserver` |
| --- | --- | --- |
| `datetime` | `TIMESTAMP` | `DATETIME2` |
| `boolean` | `BOOLEAN` | `BIT` |
| `double` | `DOUBLE PRECISION` | `FLOAT` |
| `uuid` | `UUID` | `UNIQUEIDENTIFIER` |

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
no `varda:max_length` stops generation, because a `VARCHAR` with no length is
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
only when its type is `integer` or is declared in terms of it. A `uuid` key
with `DEFAULT nextval(...)` is refused by PostgreSQL at `CREATE TABLE`.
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

A column ranged on an enum holds one of its codes. There are two honest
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

**A name derived, not configured.** The type is the enum's name made
physical, the way a table's name is: `TransportMode` is
`transport_mode`. A database already holding types named that way meets
them, and `create_all` leaves them as it found them. A type whose name a
table already has stops generation, because PostgreSQL gives every table a
type of its own name. Two enums whose names make one type name stop it too.
A database whose type is named otherwise is best met by naming the enum
after it.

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
and never interprets, so the annotations reach runtime. A consumer holding
the module reads `SEMI_ADDITIVE over date_key` off a column and refuses the
sum while the query is still being built, with no Varda installed. Until this
generator, `varda:additivity` and `varda:semi_additive_over` reached no
machine-readable output at all: the rules call an unclassified measure the
most expensive error a dimensional model produces, check it, and then the DDL
gives the semi-additive balance and the additive quantity the same `NUMERIC`
and records the difference nowhere.

`comment` becomes a real `COMMENT ON TABLE` or `COMMENT ON COLUMN` when the
metadata is created, which is where `information_schema` and every BI tool
look. The DDL writes descriptions as `--` comments and the parser discards
them.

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
nothing else. `NOT NULL` on an ordinary column and the width of a type are
never dropped, so there is nothing to relocate, and asserting them anyway
would be this file starting to say things the model did not. Both generators
read `analysis.unique_claims` for the same reason: one claim computed in two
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

The [vocabulary](reference/vocabulary.md), [rules](reference/rules.md) and
[command line](reference/cli.md) pages are built from the package at
docs-build time and never committed.

A hand-written table of eighty-two rules disagrees with the code within two
releases, and the disagreement is invisible because both halves look
authoritative. Reading the same registry `varda check` reads means the docs
and the tool cannot give different answers.

The same script documents *every* active extension, so an organization
building these docs with its own extension installed gets its own vocabulary
documented for free.

## Why the docs generator is a script, not a plugin

`scripts/gen_reference.py` writes plain Markdown into a git-ignored
`docs/reference/` before the site build, rather than hooking into a
generator's plugin API.

The static-site tooling here is in flux. MkDocs last shipped 1.6.1 in August
2024 and has announced a 2.0 that will not support existing plugins, themes
or config files. Material for MkDocs reaches end of life on 5 November 2026,
with [Zensical](https://zensical.org) as its successor, and
[ProperDocs](https://properdocs.org) continuing MkDocs 1.x.

A plugin would bind these docs to whichever of those wins. A script that
writes Markdown works with all of them — verified: this site builds
identically under Material for MkDocs, ProperDocs and Zensical, from the same
unchanged `mkdocs.yml`.
