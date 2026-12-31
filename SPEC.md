# Varda — implementation specification

**Version 0.12.0 · status: experimental. The format is new and may still
change; 1.0 is where that stops.**

This document is the brief for whoever takes Varda forward. It says what
exists, what was deliberately left out, which decisions must not be quietly
reversed, and what to build next in what order.

---

## 1. What Varda is

A way to write a dimensional model as a folder of short YAML files, one per
fact, dimension or bridge, in the words of dimensional modeling. Around it: a
form in the browser, the rules that check a model, a documentation site, and
generators that build from it.

The critical property, and the reason the design is shaped this way: **somebody
who knows the business and knows what a fact and a dimension are can write a
model, and understands every word in it.** Anything proposed later that asks
them to learn something about Varda's own insides first is the wrong shape.

The second critical property: **the core is small, and organizations add to it
themselves.** Cost centers, retention policy, data classification, ownership —
these differ per organization and none of them belong in Varda. A project
declares its own in `fields/`, without code; an extension does it for several
projects, with rules and generators.

The third: **what a model means is said in the organization's own vocabulary,**
with `means:` and a term from a pinned release of it. Varda checks the term and
never copies its definition into a model.

Until 0.4 a model was a LinkML schema with annotations, and the critical
property was that every LinkML tool could read it. That was given up knowingly,
for the first property above. `docs/design.md`, *Why a model is a folder of
table files*, has the reasoning.

## 2. What exists today

| Module | Lines | Responsibility |
| --- | --- | --- |
| `snapshot.py` | ~880 | The model as frozen data: `Model`, `Table`, `Column`, `Hierarchy`, `Level`, `UniqueKey`, `Ref`, `Annotations`, what an element means (`Mappings`, `Unit`, `Enumeration`), and the closed vocabularies as `StrEnum`s. **The public read API.** |
| `analysis.py` | ~530 | What Varda concludes from a snapshot: uniqueness claims, the key a foreign key lands on, what a column stores, creation order, level identity. Public, on a weaker promise. |
| `ext.py` | ~540 | `Extension`, `Rule`, `RuleSet`, `Finding`, `Issue`, `Report`, `Generator`, `Context`, `Options`, and re-exports of the snapshot and `analysis`. **The module a third party imports.** |
| `vocabulary.py` | ~63 | The metadata around a table and a column: what each extension and a project's `fields/` declare. |
| `registry.py` | ~810 | `Registry`: discovery, validation, and everything derived from one extension set. Where colliding extensions, malformed generator settings and an `output:` that cannot work are refused. |
| `api.py` | ~480 | Varda as a library: `load`, `check`, `generate`, `write`, `compare`. The rule engine and fail-closed generation live here. |
| `rules.py` | ~1900 | The 55 `V` rules. The six `P` rules are in `project/checks.py`, which makes the 61 rules there are. |
| `gen_sql.py` | ~1060 | SQL DDL, the dialects it is spelled in, how much of it the database is asked to police, who assigns a surrogate key, and how a code list is stored. |
| `gen_docs.py` | ~340 | Markdown reference. |
| `gen_sqlalchemy.py` | ~960 | SQLAlchemy Core tables, database-neutral, carrying what the model says to runtime under the `info` contract in `docs/sqlalchemy-info.md`. |
| `gen_assertions.py` | ~260 | The model's claims as queries over the data, for where a constraint cannot or should not run. |
| `claims.py` | ~580 | What a model says about its data, as data: the closed claim shapes, and `implied`, what Varda reads a model as claiming. Public; `implied` on `analysis`'s weaker promise. |
| `gen_expectations.py` | ~400 | Renders every active extension's claims, Varda's included, as queries over the data. |
| `gen_bindings.py` | ~350 | The binding manifest, `bindings.json`: what each table and column means, for the vocabulary's side to read. |
| `gen_comments.py` | ~360 | The database's own comments, `sql/comments.sql`: what each table and column means, from the model and the pinned vocabulary. |
| `gen_binding_assertions.py` | ~360 | `sql/binding_assertions.sql`: rows holding a code the vocabulary retired, and comments the database holds differently from `comments.sql`. |
| `gen_r2rml.py` | ~690 | `rdf/mart.r2rml.ttl`: how each row becomes a thing of the vocabulary, in R2RML, once `rows:` gives rows an address. |
| `generators.py` | ~106 | Varda's generators, registered through the public interface. |
| `bind.py` | ~960 | The pinned vocabulary: `vocabulary:` in `varda.yaml`, the `ontology-digest/1` files read as one (`Pinned`), what a term is, and the codes below it. |
| `standard.py` | ~75 | The terms of the common standard vocabularies, from `standard.json`, which `scripts/standard_names.py` writes. |
| `relation.py` | ~270 | A table whose rows are links: which columns of the grain are the two ends of its relation. And a number that stands for a thing: which kind, and which columns are about it. |
| `github.py` | ~250 | The releases of a repository that asks for a login, on github.com or a company's own server: which token, and to whom it goes. |
| `pin.py` | ~390 | `varda bind pull`: fetching a digest from a file, a URL or a release, pinning it, and saying what changed between two. |
| `fix.py` | ~83 | `varda bind fix`: which terms were renamed or replaced. |
| `suggest.py` | ~920 | `varda bind suggest`: proposing a term for what has none, each with its reason. |
| `mcp.py` | ~810 | `varda mcp`: the tables for AI assistants, over the Model Context Protocol. The three tools (`Answers`), the files read again when they change (`Server`), and the protocol. |
| `cli.py` | ~880 | The commands, each a call into `api` (or `bind`, or `project`) and the printing around it. |
| `project/` | ~14800 | Table files: reading and checking them (`source`, `fields`, `reader`, `checks`), writing a change into a file and leaving its other lines alone (`merge`), new names and taking away (`changes`, `columns`), what differs from the last commit (`pending`, `git`), following the vocabulary (`binding`), the dimensions one project shares with another (`shared`), who GitHub asks for a review (`codeowners`), starting a project and renewing its workflows (`making`, `start/`), or from the tables there are (`importer`, which reads them through `from_sqlalchemy` or `from_duckdb` into the few facts of `found`, and varda's own comments through `commented`), comparing a database with the model (`compared`), what is around the tables (`doctor`), what an editor completes from (`schema`), what a choice does to the table's own rows (`tryout`), the documentation site (`site`, `words`), the form in the browser (`editor`, `questions`, `server`, `static/`), the same form on a website (`web`, `browser`), and the vocabulary's editor beside it (`beside`). |
| `linkml/` | ~1600 | `varda convert`: a LinkML model of 0.4 or earlier and its `varda.toml`, read into a snapshot (`read`, `settings`) and written as table files (`write`). Needs the `linkml` extra. |

**35,289 lines of source**: 23,850 of code, 5,036 of docstrings, 1,436 of
comment, 3,791 blank. The prose share is deliberate and is house style —
this is a package other people extend, and the reasoning behind a
constraint is worth more to them than the constraint itself.

Plus `project/core.yaml`, which declares every field a table file can have, in
the language a project's own `fields/` uses. The form, the JSON Schema, the
checks and the reference page are all made from it. And 1,736 tests in
26,015 lines.

### The five seams

An extension plugs in at exactly five places. Everything else is internal.

1. **Fields** — a YAML file declaring metadata for a table and a column, in the
   language of a project's `fields/`. Its values are under the extension's
   prefix in a table file, and checked by `P001` like Varda's own.
2. **Rules** — a `RuleSet` whose codes all begin with the extension's tag.
   Merged into `Registry.rules`.
3. **Generators** — `Generator(name, artifacts, run, settings)`. Paths
   declared up front so collisions are caught at load; a path ending in `/`
   claims a directory, for output named by the model. `settings` declares
   what the generator reads under its name in `generators:` in `varda.yaml`.
4. **Claims** — a function from the model to what it claims about its
   data, built from the closed shapes in `varda.claims` and rendered beside
   Varda's own in `sql/expectations.sql`. A claim is about one table of the
   model being generated from (`Agrees` and `OnePerMember` follow its foreign keys), and one that is not stops the run with a
   `ClaimError` naming the extension.
5. **Distribution** — a `varda.extensions` entry point, or a module named under
   `extensions:` in `varda.yaml`.

## 3. Invariants

These are load-bearing. Each one is enforced in code and covered by a test.
Changing any of them is a design decision, not a refactor.

**I1 — One party, one namespace.** An extension owns exactly one prefix.
Reserved prefixes (`varda`, `skos`, …) are refused, duplicates are refused, and
a file in a project's `fields/` may not take an extension's name.
*`registry._check_prefixes`, `reader._own_groups`*

**I2 — Extensions add, they never redefine.** Widening `Additivity` from
outside would turn every generator's exhaustive dispatch into a silent
fallback path. Varda may widen its **own** enums in a minor release — that is
backward compatible, since no existing model breaks when a new value becomes
legal. A missing value is a request to file, not a reason to fork.

**I3 — The core goes through the public interface.** `varda` is itself an
`Extension`. If the core ever needs a privilege the mechanism does not offer,
that is a defect in the mechanism. *`registry.varda_extension`*

**I4 — Generation fails closed.** Errors refuse the run before a generator
is reached, because artifacts built from a model that does not conform look
finished and are not. Past that, every generator runs and every result is
collected before a single byte is written. A half-generated output tree is
worse than none: it looks complete, and the stale parts are the ones nobody
thinks to check. Every path a generator produces is checked before that
point, not only every path it declares: under a directory claim the names
come from the model, so a table named `../x` would otherwise pass every
check at load and be written outside the tree. *`api.generate`,
`test_generate_fails_closed`, `test_generate_refuses_a_nonconforming_model`,
`test_a_produced_path_leaving_its_directory_is_refused`*

**I11 — Somebody else's code failing is named, not re-raised.** A generator
that raises is reported as `{name} failed: …`; so is a rule, as
`{code} ({extension}) failed: …`. Both stop the run. The checking half of
this was missing until 0.4: the engine called each rule bare, so a
third-party rule reached the operator as a traceback through a package they
did not write, with no code to exempt and no extension named — on the
command that runs on every pull request. Skipping the rule and reporting the
rest was the alternative and is worse: a rule that cannot run is a check that
is not happening, and exiting zero would be the tool saying a model conforms
when part of the question was never asked. *`api.check`, `cli.main`,
`test_a_rule_that_raises_names_itself_and_the_extension_that_shipped_it`*

**I12 — An extension imports one module.** Everything an extension runs on is
reachable from `varda.ext` — `Extension`, `RuleSet`, `Finding`, `Generator`,
`Context`, the `Model` a rule walks and every element under it, and
`analysis` — types included. This was stated in four places and false in all
of them until 0.4: `Finding` and `RuleSet` lived in `varda.rules`, and a rule
annotated with its argument's type named `DimensionalModel` in `varda.model`.
`test_the_worked_example_imports_only_the_interface_module` reads the
fixture, type-only imports included, rather than trusting its docstring,
which is the narrow form of the conformance scan below.

The model an extension reads is `varda.snapshot`, public and versioned: a
field is added in a minor release and removed or retyped only in a major
one. `varda.analysis` is public on a weaker promise — an answer may become
stricter in a minor release while its signature holds. The reasoning is in
`docs/design.md`, under *Why an extension reads a snapshot*.

**I5 — Generated output is deterministic.** No timestamps, no hostnames, no
environment, no dict-ordering dependence. Output that changes when the model
did not makes "is this current?" unanswerable. Tables are sorted by name for
the same reason.

**I6 — Unknown values raise; they never default.** A type nobody knows
raises `GenerationError` naming the column. A column silently typed `TEXT` is
a bug that surfaces years later as a comparison that does not do what it
looks like.

**I7 — A code names its concern, and never means two things.** The band
says what a rule is about: `V6xx` is hierarchies, `V7xx` is measures. Within
a released major version a code is permanent — it goes in commit messages and
exemption lists, so renumbering is a breaking change to humans. Before 1.0
that permanence is not yet in force, and the bands were introduced by
renumbering every code that existed. What holds unconditionally is the second
half: retire a code by deleting it, and never reuse it for something else.

**I8 — Severity conflicts are refused, not resolved.** Two extensions naming
different severities for one code is an error naming both parties. Resolving
by load order makes behavior depend on discovery order, which is a
difference between machines nothing in either repository explains.
`varda.yaml` overrides everything, because the repository can see itself and
an upstream cannot.

**I9 — The typed boundary holds.** `project/reader.py` turns files into a
snapshot of frozen, concrete types, and a rule or a generator sees nothing
else. `mypy --strict` passes, and `warn_return_any` is the rule doing the work.
Do not switch it off to make a stubborn line pass. LinkML is known to
`varda.linkml` alone, which only `varda convert` uses, and Varda runs without
it installed.

**I13 — One declaration of a field.** The form, the JSON Schema, the checks and
the reference page are made from the same declaration, whether it is in
`core.yaml`, in an extension or in a project's `fields/`. A field that needed a
line of code in the form would be one an extension cannot have.

**I14 — Saving changes only what was changed.** The form, `varda bind` and a
rename write into a file as text, so comments, order and layout stay.
*`project/merge.py`*

I10, the permanence of the `https://w3id.org/varda` namespace, went with the
LinkML profile in 0.5. Nothing Varda writes uses that IRI any more. Models of
0.4 and earlier do.

## 4. Deliberately left out

The rationale matters as much as the list — several would be actively harmful to
add early.

| Deferred | Why |
| --- | --- |
| **Analytical functions** — parameters, implementation bindings, free formulas | Many fields for a feature most models never touch. It would double what a newcomer meets. Two fixed shapes, a ratio and a distinct count, are accepted for the core: see *After the pause* below. |
| **A second format** | Two formats mean every message, page and feature twice. `varda convert` reads the old one, once, and `varda import` somebody's tables. |
| **Lineage** | Every organization's is different; this is extension territory until a second real consumer exists. |
| **Extension conformance kit** | A test harness proving a third-party extension is deterministic and stays inside the public API. Worth nothing until third-party extensions exist. |
| **Data quality** | Claims about whether *rows* are right, beyond what the model itself says. A different layer with a different audience; do not blur it into the rules. |

## 5. What has shipped, and what is next

Two lists, and the split is deliberate. This section used to number the work
that had not happened yet, and every release that went out for some other
reason left it describing a version that had come and gone without doing what
it promised. A version number is earned by a release, not assigned to a plan,
so the plan does not carry one.

### Shipped

**0.6.1 — a check that finds nothing returns nothing.** The files with
checks always promised that, and eight kinds of query broke it: they count over
a whole table, and `count(*)` without a `GROUP BY` answers 0 with a row. A
pipeline that took any row for a violation reported 15 of the 29 checks of a
sound mart. Each now ends in `HAVING count(*) > 0`. The tests had read a row
holding 0 as nothing, so they agreed with the queries rather than with the
promise. *`test_every_check_of_an_empty_mart_returns_no_row`*

**0.6.1 — terms for columns.** `varda bind suggest` compared a column's name
with properties only. Our first project with real data had a vocabulary that is
a list of terms, and got nothing for `arrival_delay`, though *Arrival delay* was
there. It now looks at terms after properties. The same project needed two code
lists of one term, in two code systems, and `varda bind enums` makes both.

**0.6.2 — code lists follow the vocabulary.** We renamed and replaced terms on
purpose in that same project. A code kept the old name of its term, without a
word. Now it follows, unless somebody chose the name. A pull warns that rows
loaded before can hold a code that went, and the assertion for a code list says
what to do about a value that isn't in it.

**0.8 — a table can mean a relation.** Each row of `DisruptionStation` in that
project says that a disruption affects a station, and V902 took only a kind of
thing there, so those rows were left out of the RDF. `means:` of a table now also
takes a relation. No column names the ends: `relation.py` reads them from the
grain. A foreign key names the row it joins, and a number the row of the table
that has it as its whole key, by name and type. Domain and range say which end
is which; where both could be first, the grain's order does. V913 says why the
ends aren't clear. The mapping writes one statement for each row and no thing.
In the manifest the relation is under `about`, as `exact`: `is` is a class.
*`test_a_table_can_mean_a_relation`*

**0.8 — explained in full.** The question marks said a word's likeness to a
database and where it ends. That helps one kind of reader. Now each gives the
meaning, what people miss, and whose word it is (`formal`), and *Read more* leads
to `docs/building-blocks.md`: one section per word, from an example to the exact
statement and the SQL, with the database folded at the end. One page for every
reader, as nobody has to say first which reader they are. A test puts each piece
of YAML in an example project, and looks up each line of SQL in what comes out.
A finding leads to its rule, and ten rules show a mistake and its repair, which
are checked the same way. Grain, bridge and SCD type have a drawing: an SVG file in
`docs/pictures/` that the page takes in, so it follows light and dark.

**0.8 — the same explanation everywhere.** The form explained its words, and nobody
else did. A reader of the site never sees the form, and an assistant that is asked
what a grain is makes up its own answer. `project/explain.py` reads the words
from `core.yaml` and the rules from the registry, and the site, `varda explain`
and the MCP server's `explain` all say what it says. On the site the question
mark is a link to the documentation, so it works without JavaScript; with it, the
text opens in place. A word has one mark on a page, all closed. Under each word
of `docs/building-blocks.md`, *Not clear?* opens an issue with that word in its
title. Nothing is counted or tracked.
*`test_the_site_explains_its_words`,
`test_a_word_is_found_by_any_of_its_names`*

**0.12 — one code list can be stored in another way.** In a database where 9 columns had
their codes as text and the others as a type, `varda compare` reported a difference under
either mode of `enums`. `storage: text` or `storage: enum` at a code list goes before the
option, in every generated file. `varda import` turned such text into a type; it writes
`storage:` now, at the kind there are fewest of. `varda compare` names the setting.
*`tests/test_enum_storage.py`*

**0.12 — a vocabulary on a company's own GitHub.** `bind pull` and `--check` could read
only what is public on github.com. `github:HOST/OWNER/REPO` names another server, and
what asks for a login is read through GitHub's API, with the token that `gh` has or
the variables it reads. `varda.yaml` alone doesn't decide where a token goes: for a
company's server the environment names the host too, in `GH_HOST` or, in Actions,
`GITHUB_SERVER_URL`. A download that is sent on to another server gets no token. The
workflow that looks for a newer release takes one from the secret `VOCABULARY_TOKEN`.
*`tests/test_github.py`*

**0.12 — a comment can be the description only.** In a mart whose databases had
comments already, 1,465 columns and 132 tables of a new database differed in the
comment only. `comments: description` under `options:`, or `--comments`, gives each
description to the letter, in `comments.sql`, `python/mart.py` and
`binding_assertions.sql` together. `full` is the default.
*`tests/test_comments.py`*

**0.12 — the import knows varda's comments, and an index.** Its own sentences came back
as descriptions, and the next comment said them twice. `project/commented.py` takes them
off and writes the unit, the additivity, the grain, the version and the names of the
codes where a table file has them. A whole number called an index, a rank or a month was
a measure, so that somebody had to say it is non-additive; it is now a degenerate
dimension, and the report says so.
*`tests/test_import_comments.py`*

**0.12 — the module needn't be in Git.** In a mart of 60 folders, new tables of
different teams kept conflicting in the one generated module, which an ETL and an API
import. `examples/package` is a mart that is a Python package: a Hatch build hook runs
`varda generate` when it is installed, and Git has only the table files. The tutorial
shows its files, and advises this for many teams. A module for each folder was measured
and not made; `docs/design.md` has the numbers. Code lists are now sorted by name in the
module and among the `CREATE TYPE`s. They came in the order of the tables that use them,
so a new table could move another team's.
*`tests/test_package_example.py`*

**0.12 — a value whose name is in another column.** In a mart of fitted parameters
`value` held an offset in one row and a gain in the next, and nothing said so.
`means: {from: name}` names the columns that do, one or several: an order and a mode
together. `Column.means_from` has them. A code can have a `unit:`
(`PermissibleValue.unit_of_measure`), which is then the measure's, so nothing asks for
one there. Everything that describes the measure says to compare only rows with the
same name; `bindings.json` has it in `means_from` and `not_summed_over`, and the module
has a dictionary such as `FIT_PARAMETER_UNITS`. A value whose name may be empty claims,
as a `Requires`, that it has one. `docs/design.md` has why the value points at the name.
*`tests/test_means_from.py`*

**0.12 — a code's description is passed on.** `description:` at a code was accepted,
and went no further than the website, for a code without a title. `bindings.json`
and `varda mcp` have it now. The schema of `binding-manifest/1` allows it, and its
JSON-LD context reads it as `dcterms:description`, so the format stays the same.
*`test_a_code_says_what_it_is`*

**0.12 — a code that began long ago is no news.** In a catalogue of space objects
since 1942, the question which codes came or went named 48 codes, as nearly all
began after the first year. `gen_hints.came_or_went` now takes a code that stopped
before the last year, or that began in the last five: 20 there, and in the mart of
tenders all that mattered stayed.
*`test_a_code_that_began_long_ago_is_no_news`*

**0.11 — the hints show what is empty, and since when.** A mart of 225,994 Dutch
tender notices passed every check while half of its awards had no contract notice.
`sql/hints.sql` now has a query for each fact, with the percentage that is empty in
each column that may be, for each year, and one for each column with codes: the first
and last day of those that came or went. The year is that of the first date the fact
always has. The codes of a dimension are dated by one fact that links to it, the one
with a row for each member if there is one. There is no limit and nothing to declare.
*`tests/test_what_is_missing.py`*

**0.11 — an import reads names as words.** In Microsoft's AdventureWorks,
`FinanceKey` and `CalendarYear` were measures, as the rules looked for `_key` and
`_year`. In TPC-DS without declared keys 23 of 24 tables were dimensions, for
`ss_item_sk` has nothing of `i_item_sk` but its end. `kinds.plain` now compares
words, and `kinds._prefix` finds the letters that a table puts before its columns:
four at most, and no word of its name. All seven facts are found. One dimension is
still called a fact, as `hdemo` says nothing of `household_demographics`. In three
imports of two public databases, three of the 987 files of tables changed, all for
the better. *`test_names_in_capitals_are_read_as_words`,
`test_the_letters_before_each_column_are_seen`*

**0.10 — the tutorial says how to change a table that has data.** DuckDB refuses
to rename, remove or tighten a column of a table that a foreign key leads to, and
can't change a `CHECK`. Of 11 common changes on a filled mart, `ALTER TABLE` did
four. The page has a script that makes the database again and copies the rows. It
stops at a column that would go unnoticed, as a new name is a column less and an
empty one more. *`tests/test_changing_recipe.py`*

**0.10 — a link says which date decides the version.** In the mart of power
plants, rows of January 2022 led to another version of the same generator, and no
check saw it: each key exists and each total is right. `as_of: month` on the link
names the date, and `sql/expectations.sql` returns the rows outside the period of
their version. It is never guessed, as a fact can have several dates, and so can a
month: `as_of: month.last_day` is for a load that takes the version at its end. V411
refuses it where there is no version or no date. Snowflake's semantic views and
AtScale name the date on the link too, to find a version and not to check a stored
key. *`tests/test_as_of.py`*

**0.10 — a semi-additive measure says in which order to sum.** `varda mcp`, the
site and the comments in the database said "take the last value there". For the
capacity at the end of each year, Haiku 5.5 then took the last value of each
generator, so one that stopped in June still counted in December: right 1 time in
10. With "for a period, take only the rows of its last month, and sum those over
the other dimensions" it was right 7 times in 10. *`tests/test_mcp.py`*

**0.10 — a grain is about the member, not its version.** A mart of 809,256 real
rows had one row per generator per month, with a type-2 generator. A row for the
same generator and month on another version passed the unique key, and nothing
else noticed. The new claim `OnePerMember` looks behind each version in the
grain of a fact, by its durable or else its natural key. Not for a bridge, which
may list a member's groups again for each version.
*`tests/test_grain_of_versions.py`*

**0.10 — the project says which database it is for.** The tutorial gave
`--dialect` to `varda generate` only, so `varda mcp` told an assistant that a
DuckDB mart was PostgreSQL. `varda init --dialect` writes it in `varda.yaml`, and
without it `varda mcp` says that nobody has said.
*`tests/test_start.py`, `tests/test_mcp.py`*

**0.10 — a space typed is kept.** When the form was drawn again while somebody
typed a name, the space at its end was lost: "Country of" became "Countryof".
The field now keeps what is typed, and the place in it. *`scripts/web_check.py`*

**0.10 — an overview of hundreds of tables.** With 380 tables the first page of
the site was 129 screens high, and that of the editor much the same. With more
than 40 tables each group is now closed at first, and a list shows only the
first sentence of a description. A large bus matrix scrolls in its own frame,
where the names stay in view, and has a filter for facts and one for
dimensions. A small project looks as it did. *`tests/test_large_overview.py`*

**0.10 — the editor is quick with hundreds of tables.** It reads the project
again for each question of its page, so that a change made elsewhere is never
missed. With 380 tables, opening one took 4 seconds, nearly all of it reading
YAML that hadn't changed. What a text says is now kept, by the text itself. Opening
takes 0.4 seconds, and the preview after a change 0.3 instead of 1.5.
*`tests/test_editor_speed.py`*

**0.10 — facts are found without foreign keys.** In a public database of 362
tables without any (PUDL, about power in the US), `varda import duckdb` called each
table a dimension. Now a column that is named as the key of another table counts
as a reference, and a table with a date in its key and amounts in its rows is a
snapshot. That gives 279 facts, and its 46 tables of codes are all dimensions.
*`test_facts_are_found_without_foreign_keys`*

**0.10 — a long code without a meaning.** The same database had codes of 75
characters and more, on which the import failed.
*`test_a_long_code_without_a_meaning_is_imported`*

**0.10 — `variant`, for JSON that is queried.** DuckDB stores a `VARIANT` in
parts: one sum over 2 million documents took 0.005 seconds, and 0.12 over `JSON`.
It is a type of its own, as `->>` doesn't work on it, and a JSON text put in one
stays a text without an error. `assertions.sql` finds those. A `JSONB` is imported
as one. *`tests/test_variant.py`*

**0.10 — a view's comments are looked at.** `binding_assertions.sql` read
DuckDB's tables only, so a fact that is a view over Parquet files was without its
comment for good. It reads the views too, and no other database that is attached.
*`test_the_comments_of_a_view_are_held_too`*

**0.10 — JSON is a type, and lists and structs are not.** `json` is in every
dialect, under another name in Snowflake (`VARIANT`) and SQL Server
(`NVARCHAR(MAX)`). `V808` keeps it out of keys, levels and measures: DuckDB takes
`{"a": 1}` and `{"a":1}` as two keys. A list or a struct has no such type in SQL
Server, and a dimensional model has a place for it: a list is a bridge, and a
struct is columns. The import and `docs/concepts.md` say so.
*`tests/test_json.py`*

**0.10 — a file called `mart.duckdb`.** DuckDB names a database after its file,
and refuses a name that is the schema's too, so the generated SQL stopped at its
first table. `varda import duckdb` and `varda compare` know the file and say so.
`varda generate` doesn't, so `sql/mart.sql` has a note for DuckDB. Writing
`mart.mart` instead would tie the output to one file name.
*`tests/test_database_name.py`*

**0.10 — is the database still the model?** `varda compare FILE` says where a
DuckDB database differs. Its other side is not a list of what DuckDB calls each
type, but the model's own DDL, run in memory and read from the same catalog, so
the two can't drift apart. It compares a constraint only where the options ask
the database to hold it. A type that a table file can't say is a remark: as a
difference it would stay for good, and hide what is new. It found one thing at
once: a reference to a `decimal(20,0)` key had lost the size, and DuckDB refused
it. *`tests/test_compare.py`*

**0.10 — start from a DuckDB database.** `varda import duckdb` reads DuckDB's
own catalog, as SQLAlchemy's reflection fails on it. The rules of the import are
the same as before: `found.py` holds the few facts they need of a table, and each
reader fills those, so neither needs the other's library. A table made by a query
declares no key, and most in a pipeline are. The key of a dimension is then found
by its name, and said to be. A `UBIGINT`, which `hash()` gives, becomes
`decimal(20,0)`: half of the hashes don't fit in a `BIGINT`. A list, struct or
`JSON` gets no type, and is named. *`tests/test_import_duckdb.py`*

**0.10 — whole numbers above two billion, and time zones.** `bigint` and
`timestamptz` are types. The import made an `integer` of a `BIGINT`, and the
generated table refused 5,000,000,000. It dropped the time zone too. Each comes
down to the type it is a kind of, as `uuid` does to text, so the rules for whole
numbers hold, and `bindings.json` keeps the types that its readers know.
A reference has the type of its key, as before. *`tests/test_wide_types.py`*

**0.10 — a unit for programs.** `unit:` could hold a UCUM code and terms of QUDT,
and the design notes said the manifest carried them. It carried the label. Now
`bindings.json` and `varda mcp` have `unit_code`, `unit_is` and `quantity_kind`,
and `V713` refuses what can't be one. The form kept the code of the old unit when somebody typed
another. `varda bind suggest` leaves a column's own code out of its name, so no
list has to know `urad`. The label won't do for that: an `order_count` is no order.
*`tests/test_units.py`*

**0.10 — start from the tables there are.** `varda import sqlalchemy` writes
table files from a SQLAlchemy `MetaData`, once. It copies what the tables say and
leaves out what they don't, so `varda check` asks for it. A trial that guessed
instead had 4 of 10 measures of the examples wrong, and no check noticed. What
follows from a name only, what is not as it was and what stays behind are each
listed. No hooks: the files are text, to be changed by whatever is at hand.
*`test_the_tables_are_the_same_again`,
`test_nothing_that_the_tables_do_not_say_is_filled_in`*

**0.10 — a click that was lost.** The list of changes in the editor was drawn
again when a new count came in, also between the press and the release of a
button in it, which then did nothing. CI saw it once, in Firefox, as a sign-in
that didn't open. The list now waits, as the form did already.
*`scripts/web_check.py`, `presses`*

**0.10 — a warning that went away.** While GitHub couldn't be reached, the
editor said so once. The next save or *Try again* cleared it, and when that
failed for the same reason, nothing was said. Now it is said until it is sent.
*`scripts/web_check.py`, `loses_the_line`*

**0.10 — meaning at runtime.** `info["means"]` has what a table or column means,
as whole IRIs by how close they are, and `codes_mean` what a column's codes are
kinds of. A dictionary such as `TRANSPORT_MODE_MEANS` has the term of each code.
`bindings.json` had all of it, but the program that holds the `sa.Table` then
needed a second file. *`tests/test_means_at_runtime.py`*

**0.10 — one text for a comment.** `python/mart.py` set the description as the
comment, `sql/comments.sql` the description with the meaning, the unit and the
joins. After the second, Alembic wanted 44 of the comments of the logistics
example back as they were. Both now take `gen_comments.comments`, without an
option: one that is off would keep the two apart. *`tests/test_comments.py`*

**0.10 — proposals that fit.** On a project of 171 tables, `varda bind suggest`
called each part of a composite key the identifier of the row: 21 of its 33
proposals for columns. Only a key of one column is that. A boolean is no longer
close to a term. Titles and other names count for columns too, and for close
matches: abbreviated names have their words there. A list of words to ignore was
asked for and not made: `docs/binding.md` says why.
*`tests/test_proposals.py`*

**0.10 — a code list says what its type is called.** `physical_name:` on a code
list, for `--enums native`. SQLAlchemy calls the type of a class `CustomerId`
`customerid`, varda `customer_id`: `create_all` on such a database made a type
nobody used, and Alembic a migration to a type that isn't there. It also gives
a way out when a table has the name. `Enumeration` gains `physical`, and the form
says when a new name for a list renames its type. *`tests/test_type_names.py`*

**0.10 — a rule that doesn't hold for one table.** `skip: {V408: why}` on a table
or a column takes a warning away there, and nowhere else. The reason is the value,
so it can't be left out. The engine matches it after each finding has its place
in a file (`checks.exempted`), so it works for an extension's rules too.
`Report.exempted` has what was skipped. P004 names an exemption that skips
nothing. *`tests/test_exemptions.py`*

**0.10 — code lists in folders.** `codes/` is read as deep as `tables/`, where a
file in a folder was passed over without a word. `codes/transport` and
`tables/transport` are one folder, with one `_folder.yaml`, so `varda codeowners`
writes its owner for both, and names a code list that nobody owns. Two code
lists with one name are an error; the last one read used to win.
*`tests/test_code_folders.py`*

**0.10 — the keys are named once.** A mart whose keys are `id` and
`dim_customer_id` said so at every reference, and one that was forgotten became
`customer_key` with every check content. `naming:` in `varda.yaml` takes
`surrogate_key` and `reference` now, with `{role}` and `{table}` to fill in. They
name columns in the database only: the model keeps `customer_key`, so no file
changes with the convention, and a source's own `id` meets the surrogate key in
V802 and not in silence. `Column.physical_from_naming` says where a name came
from. `{table}` alone would lose the role of a single `ordered_on: Date`, which no
rule can see, so the documentation prefers `{role}`. A folder can't have a
convention: a table that moves keeps its names, and one mart has one convention.
*`tests/test_key_naming.py`*

**0.10 — dimensions from an installed package.** `shared:` takes
`package:acme_core/model`, which `[importmap]` could do before the table files.
`project/packages.py` finds the folder with `find_spec` and walks the rest, so no
code of the package runs; `importlib.resources` imports first. Messages, the site
and `Table.origin` have the name as it is written, never where it is installed. A
project that a package leads to by `../base` is named the same way. The editor on
a website has no packages: `web.bundle` puts such files under `.packages/`, and
the browser adds that folder to `sys.path`, so both find them by one route.
*`tests/test_packages.py`*

**0.10 — a code and what the source writes for it.** A team moving here kept
Python enums with the code as the name and the XML's text as the value, to get
from one to the other. `source_value` on a code says it, and the module has
`CONTRACT_KIND_FROM_SOURCE` beside the class. The class itself keeps the codes as
its values: a member is what a loader inserts, one code may be written in several
ways, and two members with one value would silently be one. It is a field of
varda's own and not of the project, because only then can varda write the lookup.
`""` is a value here and nowhere else. `PermissibleValue.source_values` has them.
*`tests/test_source_values.py`*

**0.10 — a text is what somebody wrote.** `version: 1.10` was 1.1, and so was a
value in a field of the project's own that holds text. A number the files are read
into now knows how it was written, and gives that where a text is wanted: `1.10`,
`+49` and `1e3` need no quotes. It is still a number to a bound or an `integer`
field, and one the form doesn't change stays as it is in the file.
*`test_a_text_that_looks_like_a_number_stays_as_written`,
`test_a_change_beside_a_number_leaves_it_as_written`*

**0.9 — what the tenders showed.** The first tables of a year of Dutch tenders
gave thirteen findings, and most ask for a sentence and not for a feature. Four
change what a model can say.

*A key can name a dimension.* A lot is known by its tender and a number, and the
tender had to be copied into the lot as text to say so. `natural_key` and a
dimension's `alternate_keys` take a role now. The column's role stays
`FOREIGN_KEY`, and `Column.identifies` says that it is in the key, so
`Table.natural_keys` has both. V310 refuses a link to one version, and a key that
leads back to its own table: naming a row in RDF follows the keys.
*A dimension determines too.* `lot: {to: Lot, determines: [tender]}`. Beside the
query within the fact there is `Agrees`, the one claim that reads a second table:
every row of a lot can agree on the wrong tender. It is only made where the two
keys are the same kind of key and no versions are between them.
*An amount needs its unit.* `unit: {from: currency}` with a currency that may be
empty claims, as a `Requires`, that an amount has one.
*Hints.* The value of a lot stood on each winner's row, and a sum was too high by
billions, with every check content. No rule can know, but the rows show it.
It asks it for the parts of one whole too, where the grain names a lot and the lot
its tender. `sql/hints.sql` is a file of its own because an expectation's promise is that a row
is a mistake, and this one is a question.

V910 says once that a vocabulary is mostly drafts, instead of on every column. V408
leaves an accumulating snapshot's dates alone: an empty one is a step to come.
*`tests/test_links_and_amounts.py`*

**0.9 — a unit that differs per row.** Dutch tenders are awarded in euros, dollars
and pounds in one column, and `unit:` took one label. Calling the amount
semi-additive over the currency left two warnings nobody could solve: no unit,
and nothing to take in place of the sum, as there is no last or highest of
dollars and euros. `unit: {from: currency}` names a dimension or a column of the
same table. `Column.unit_from` is that column, and `Column.unit` is then `None`.
The additivity stays about the other dimensions, and naming the currency in
`not_additive_over` too is refused. Everything that describes the measure says
to add up or compare only rows with the same one; `bindings.json` has it in
`unit_from` and in `not_summed_over`. A named type can't have one, since it
knows no table. SAP's `@Semantics.amount.currencyCode` and OData's
`ISOCurrency` point at a column in the same way. The conversion is the load's.
*`test_a_unit_can_differ_per_row`*

**0.8 — what goes with a number.** In that project a stop has the number of its
train service, and also the service's operator and type of train. V903 rightly
said that an operator runs a service and not a stop, and the only way out was a
table of services. `determines:` at a degenerate dimension lists the columns that
are the same in every row with one number. That is a functional dependency, so
`Determines`, which hierarchies already claimed, is written for each of them in
`sql/expectations.sql`. With `means:` naming a relation, the number stands for a
thing: the row of the table that has it as its whole key, or, with `determines`,
one without a table. The relation's range says what kind. Then V903 and V906 hold
the listed columns to that thing, and the mapping describes it once, under an
address made of its kind and the number. It is a list at the number and not a
field at each column, so that one place says what is known together. A person
declares it: Varda never infers it from rows. V208 says what can't be listed;
measures can't, and a key of two columns is left for when somebody needs it.
In the manifest a listed column has `of`: the number's column and the class of
the thing. Without it termloom holds the column to the row, as V903 did.
*`test_a_number_can_stand_for_a_thing_without_a_table`*

**0.7 — what is wrong gets a message.** Three mistakes in our first project
with real data went by in silence. `geo:lat` passed `varda check --strict`, as
varda had the address of GeoSPARQL and not its terms: V912 has them now, for
twelve vocabularies and in the package, so that a check still needs no network.
It is a warning, because a list can be behind, and for schema.org and OWL-Time,
which grow under one address, it only speaks of a name that looks like a known
one. `varda bind pull` replaced a release by a digest somebody had made since,
as both said 0.1.0: other content under the version that is pinned is refused
now, unless `--replace` is given. And with `bindings` moved by `output:`, a
published site had no `bindings.json`: `varda site` writes a copy there, only
then, so it never overwrites what `varda generate` put beside a site.
*`test_a_term_a_standard_vocabulary_lacks_is_reported`*

**0.7 — a second key for a fact.** In that project a stop has the source's
number, and a train also stops at a station once. `alternate_keys` was for a
dimension, so a test of our own said the second. Now a fact takes them beside
its grain, of dimensions and degenerate dimensions, and `unique_claims` did the
rest: the constraint, the assertion and the `info` of SQLAlchemy. A key that
holds all of the grain gets a warning, as it adds nothing. `P101` reads the
example rows against every key, of a dimension too. The form has a control for
alternate keys, which it left to the file before; and a choice under *More* no
longer closes *More*. `varda convert` keeps the unique keys of a fact.
*`test_a_fact_can_have_a_second_key`*

**0.7 — the license and the source.** Data that asks for credit had no place
to give it. `license:` and `sources:` in `varda.yaml` each have a title and an
address, and are at the foot of the site and in `bindings.json`, whose context
calls them `dcterms:license` and `dcterms:source`. termloom has the same two
settings, so the license of a pinned vocabulary comes with its digest and
stands behind its name.
*`test_the_license_and_the_sources_are_given`*

**0.7 — a text that is too long.** The width of a type was left out of
`assertions.sql`, as no level drops it. DuckDB does, on its own: it accepts
`VARCHAR(20)` and stores a longer text. So `Dialect` says how an engine that
does that measures a text, and for DuckDB the file has a query for each text
with a length. The other engines' files are as they were.
*`test_a_text_that_duckdb_lets_through_is_too_long`*

**0.6 — the mart as RDF.** A ninth generator, `r2rml`, writes how an RDF
tool reads the tables as things of the vocabulary, in the W3C's R2RML. It needs
an address for each row, which only a project can give, so it writes nothing
until `generators: r2rml: rows:` does. An address has the natural key or the
grain, never a surrogate key. Only what is meant exactly is written, and a
comment names the rest with the reason. The suite makes the example's rows into
RDF with Morph-KGC, an engine of somebody else's, and asks how many shipments
there are per kind of transport, in Dutch. Reasoning in `docs/design.md`.
*`test_an_engine_answers_in_the_vocabularys_words`,
`test_only_what_is_meant_exactly_is_written`,
`test_a_shared_row_has_the_address_its_own_project_gives`,
`test_a_dimension_with_history_is_one_thing`*

**0.6 — two editors on the web.** On one computer the editors find each
other by asking; on websites nothing can answer, so the files say it. The
digest and the manifest have `links`: a URI template for each link relation,
the same as the `Link-Template` header has, relative to the site as a page is.
`beside.online` reads the vocabulary's, and only an address within its website
becomes a link. Signing in needs no token where a project names a service,
`web_editor: {sign_in: …}`: termloom's feedback bot, which holds the secret that
GitHub asks for. The page takes a key from the address only in the tab that
went to sign in, as anybody could send a link with their own.
*`test_the_vocabularys_website_has_an_editor_too`,
`test_the_manifest_says_how_to_open_a_column_on_the_site`.*

**0.6 — saving and proposing from a website.** Who may write to the
repository signs in with a token, and each save is then also a commit on a
branch of their own; proposing opens a pull request. The part that every such
editor needs is termloom's own file, `static/kit/github.js`, which comes with
the design kit; `static/draft.js` adds which files a data mart has. The browser
keeps what GitHub doesn't have yet, each file with what it was before, so a
change made elsewhere shows as one: it waits for a choice, and no commit goes
over it. The page has a Content-Security-Policy and may only send to GitHub, as
the token is in it. `scripts/web_check.py` goes through it against a GitHub in
memory (`scripts/fake_github.py`): two computers, a line that drops, a proposal
that is accepted while the page is open.
*`test_a_draft_goes_on_at_another_computer`,
`test_a_change_from_elsewhere_waits_for_a_choice`,
`test_the_page_may_only_run_and_reach_what_it_needs`.*

**0.6 — the editor on a website.** Who misses a column is seldom who has
Git. With `web_editor: true`, `varda site` puts the form on the site, and varda
itself with it: `project/web.py` packs the package, PyYAML, the project's files
and one exact version of Pyodide, and `project/browser.py` answers the page
from a worker in the visitor's browser. It is not a second editor. The page and
the questions it asks (`project/questions.py`) are those of `varda edit`, so a
check can't say one thing here and another there; only what was there *before*
comes from the website's files instead of from Git. The alternative, the
checks written again in JavaScript, was half of varda twice. What somebody
changes stays in their browser until they ask for it: an issue with the change
in words and lines that `git apply` takes. No server but the website itself is
asked for anything. An extension is code the website does not have, so it is
refused, not left out in silence. `scripts/web_check.py` goes through all of it
in three browsers, in CI too.
*`test_the_website_has_all_the_editor_needs`,
`test_git_applies_a_request`,
`test_a_newer_website_goes_on_with_the_work`.*

**0.6 — what changed, and finding your way.** The form had no way to see
what somebody had done since the last commit, and none to go to a column but by
opening its table. *Changes* lists the files that Git calls different, in the
words of a model: `project/pending.py` sees a file that went and one that came
as one table with another name, and names the columns and fields that differ.
Undoing one table never leaves another with a mistake: what depends on it goes
back too, after a question, and the undo itself can be taken back. Varda only
asks Git questions (`project/git.py`) and never commits. ⌘K opens a palette
that finds by every name an element has, the vocabulary's included, and does
what the page can do; its keys and words are termloom's, so who knows one
editor knows the other. The editor also has the site's theme button.
*`test_undoing_takes_along_what_depends_on_it`,
`test_a_new_name_is_not_a_table_less_and_one_more`,
`test_every_column_can_be_found_and_gone_to`*

**0.6 — two editors that know each other.** `varda edit` and
`termloom edit` on one computer each open the right thing in the other.
`project/beside.py` fetches the digest that the vocabulary's editor serves and
reads from its `Link-Template` header (RFC 9652) how to open a term there
(`edit-form`) or start one (`create-form`); `/bindings.json` offers the same for
a table or column. So neither tool knows the other's addresses, and neither
exchange file got a field for them. The form offers *Start this term*, terms
that are newer than the pinned release, marked, and *Open the term*. The pin
remains what counts: `varda check` never looks. It is only the editor's, only
on this computer (`varda.local.yaml` can name another port and nothing
further away), and the page never waits for it.
*`test_the_vocabularys_editor_says_what_no_release_has`,
`test_the_local_file_names_an_editor_on_this_computer`*

**0.6 — a request gets its answer.** `means: {wanted: …}` sent a request
to the vocabulary, and nothing came back: somebody had to notice the new term
and type it. Each request now has an `id` in the manifest, the name people use
(`Party.country_code`), and termloom's digest has the answers under `requests`:
a term, or a no and why. `bind pull` lists them, `bind suggest` proposes the
term where it was asked for, and the form has *Use it* beside the field. V911
says it at `info`, as an answer stops nobody. An answer counts for the same
source, the same `id` and the same words, so a request that somebody changed is
a new one. `bind.answers` is the one place that decides this; the rule, the
proposals, the pull, the form and the site all read it.
*`test_an_answer_is_offered_where_it_was_asked_for`,
`test_an_answer_to_other_words_is_no_answer`*

**0.6 — the documentation has termloom's menu.** The site is built with
Zensical, as termloom's is, because Material for MkDocs gets no updates after
5 May 2027. The menu has the same parts: Getting started, Guides, Concepts and
Reference. Every page kept its address. termloom's site has a tutorial for both
tools, that ends with two websites linking to each other, and its repository
has the test that follows it.
*`test_every_page_is_in_the_menu`,
`test_nothing_installs_from_github_after_the_release`*

**0.6 — the same commands as termloom.** Somebody who describes data and
its vocabulary had two sets of commands to learn. `varda init` starts a project
with the workflow that publishes it, `varda serve` shows the site, and each
command finds the project it is in, or takes it from `-C`. `varda upgrade`
brings the workflows to a later version: each has a checksum in its first line,
so one that somebody changed is known and left alone. `varda doctor` looks at
what is around the tables, and it and `varda bind pull --check` say when a
vocabulary has a newer release. Only those two ask the web, and `pull` itself;
a check gives the same answer offline. The two tutorials start with the same
five commands.
*`test_upgrade_leaves_a_changed_workflow`,
`test_upgrade_writes_only_what_git_can_undo`,
`test_pull_says_whether_there_is_a_newer_release`,
`test_the_project_is_named_once_or_found`,
`test_the_tutorial_starts_as_termlooms_does`*

**0.6 — the same frame as the vocabulary's website.** The design kit now
has what is around a page too, and the site uses it: a top bar with a switch
between Vocabulary and Data, the search and the theme, where you are, a box with
what a reader looks up (folder, owner, source system, the name in the database),
On this page, and a footer with the versions a page was made from. The list of
tables stays at the left, and folds away on a phone. The page called Vocabulary
is now Terms used, because Vocabulary is where the switch goes. termloom's
repository has the check that compares the two websites in a browser.
*`test_every_page_has_the_frame`,
`test_the_switch_goes_to_the_vocabularys_website`,
`test_what_a_reader_looks_up_is_beside_the_table`,
`test_on_this_page_leads_to_each_part`*

**0.6 — one design kit.** The site's stylesheet had termloom's colours
copied in by hand, and nothing kept them equal. termloom now publishes its
colours, shared parts and icons as a folder, and `static/kit/` is a copy of it
that `scripts/design_kit.py` brings. The site and the editor take every colour,
corner and font size from it, and show a term's status with the icon its own
page has. A test compares the copy with the checksums it came with, and a weekly
workflow says when termloom has a newer one. A package both tools depend on
would have tied their releases together.
*`test_the_copy_is_as_termloom_made_it`,
`test_no_colour_corner_or_font_size_of_our_own`*

**0.6 — the manifest is RDF too.** `bindings.json` has a line `@context`,
the address of a JSON-LD context that termloom publishes beside the format's
schema. With it an RDF tool reads the same file as statements, in the words of
CSVW, R2RML, SKOS and Dublin Core, and can join them to the vocabulary's
digest. Varda writes the line and reads nothing with it, so it needs neither an
RDF library nor a connection.
*`test_the_manifest_can_be_read_as_rdf`*

**0.6 — the vocabulary in the site.** The site named a term and linked to
it, and a reader had to follow the link to learn more. A term now has a card
with its status, module and definition, and what replaces it when it is no
longer in use. The search finds the terms the model uses, by all their names,
and a table by the other names of what it means. Both come from one list,
written with the site from the pinned digest, so nothing is fetched and the
site still opens from a folder. The list holds the terms the model uses and not
the whole vocabulary, which has a search of its own.
*`test_the_search_finds_a_term_and_the_table_that_holds_it`,
`test_a_term_no_longer_in_use_says_so_beside_the_column`*

**0.6 — answers for AI assistants.** An assistant with a connection to the
database had its names, and guessed the rest. `varda mcp` serves the tables over
the Model Context Protocol with two tools, `list_tables` and `get_table` (and since 0.8 `explain`), which
have the names and answers of termloom's. Varda's say more, since there may be
no vocabulary server beside it: definitions, usage rules, what a type 2 history
asks of a query, which code is a kind of which, hierarchies and example rows.
It reads the files and nothing else. `bench/` holds 31 questions to measure
whether it helps, each with the right SQL and a likely mistake. The first
result, with a small model: 98% right with the tools, and 89% without.
*`test_it_says_all_that_termloom_says_of_the_same_tables`,
`test_it_finds_a_table_by_the_words_people_use`,
`test_the_rows_tell_a_mistake_apart`*

**0.6 — a join in the vocabulary's words.** The vocabulary knows how many
each side of a relationship has, and the site showed only its name. A digest can
now say it (`relationship`, optional in `ontology-digest/1`), and a table's page
shows it with each foreign key that means a relationship: "Many-to-one: exactly
one Shipper per Shipment; any number of Shipments per Shipper". The sentence is
the digest's own, so both sites say the same.
*`test_a_join_is_explained_in_the_words_of_the_vocabulary`*

**0.6 — links from the vocabulary to a table.** The site linked each table
to its terms, and nothing led back: `bindings.json` did not say where a table's
page is. A project can now say where its site is published, `site:` in
`varda.yaml`. The manifest then has `source.site`, and a `page` for every table
and every column that has a place on one. Every table also has a `title`, the
words people use for it, and its `owner`, from the field `ownership.owner` or
the one `generators: bindings: owner:` names. All of it is optional in
`binding-manifest/1`, so a reader of the old file reads the new one.
*`test_every_page_in_the_manifest_is_on_the_site`,
`test_the_manifest_says_who_answers_for_a_table`*

**0.6 — a request in its own words.** `bindings.json` listed the terms a
project wants, but with the column's description: what this column holds, and
not what the term should mean. It now carries the text of `means: {wanted: …}`,
and the description only where there is none. The manifest's format is the same,
because `wanted`'s `description` was always the request: termloom's Review room
starts a term's definition with it. `Table.wanted` and `Column.wanted` have the
text in the snapshot, so the site no longer goes back to the file for it.
*`test_a_request_goes_to_the_vocabulary_in_its_own_words`*

**0.5 — table files.** The largest break so far. A model is a folder with one
short YAML file per table, in Kimball's words, and no longer a LinkML schema.
With it came the form in the browser, the JSON Schema for editors, the documentation site, metadata of a project's own in
`fields/`, required fields a project decides on, folders, drafts, owners in
`CODEOWNERS`, conformed dimensions shared between projects, and `varda bind`
over all of it.

What went: the profile and its types schema, `varda importmap`, `varda.toml`,
extension vocabularies as LinkML profiles, and the 36 rules whose job was to
catch an annotation that was missing, misspelt or on the wrong thing. Reading
the files does that now, with the line it is on (`P001`, `P002`). LinkML's own
tools can no longer read a model. `varda convert`, behind the `linkml` extra,
turns an old model into table files and names everything it changed or left
behind. `docs/migrating.md` is the user's side of it.

**The entries below are from before the format changed,** and speak of a model
as it was then: a LinkML schema with annotations, and settings in `varda.toml`.
They are kept for their reasoning. Where they name a setting or an annotation,
`docs/migrating.md` says what it is now.

**0.1 — the profile and its rules.** The annotation vocabulary, the
conformance rules, the SQL and Markdown generators, the extension mechanism.

**0.2 — say what the output is.** Type facets, so a column states its width
and a generated star does not truncate to one character on SQL Server. Named
dialects, because there is no neutral SQL and the type table was
PostgreSQL's the whole time. A `uuid` type. `V306` and `V307`, so several
natural keys are not silently merged into one constraint that enforces
neither.

**0.3 — the checks reach where they were aimed.** A review found nineteen
places where a discipline this codebase already holds stopped one step short.
The config file validates what it is given the way an extension already did;
the caches behind those checks cannot go stale; a declared artifact path is
constrained by being declared; the emitted DDL escapes its schema name and
states each key once; a range resolves through its `typeof`, so a type the
schema declares generates instead of stopping the generator. Plus the two
extension-discovery routes a third party actually uses, which had never been
tested — and which broke the moment they were.

**0.4 — the model as objects, not only as a script.** A SQLAlchemy
Core generator: a `MetaData` and one `sa.Table` per table, no ORM, and no
database named anywhere in it — generic types throughout, so one module
serves every engine while the DDL goes on naming one at a time. Worth more
than a second rendering, because `info` carries the annotations to runtime —
a consumer refuses to sum a semi-additive measure across the dimension it is
not additive over, with no Varda installed — and `comment` reaches the
database catalog, which the DDL's `--` comments do not. It is held to the DDL
by execution: both are run against DuckDB at every constraint level and the
catalogs compared, and where the generic types differ from the dialect tables
a test pins each divergence rather than correcting it.

**0.4 — a model imports what it needs and nothing else.** The profile
is split: the vocabulary stays where the registry reads it, and a new
`types.yaml` carries the one type a model names. `imports: - varda` means
what it always did and no model needs an edit; what changed is that four
annotation classes and five enums stop arriving with it and stop appearing in
every stock generator's output. `Extension.types` generalizes it, the import
map is built from it alone, and `varda importmap --json` prints the map in
the shape a generator's `--importmap` reads.

**0.4 — the operator chooses when the check runs.** A constraint is a
claim about the data *and* an instruction to verify it on every write, and
Varda emitted the two together because SQL spells them with one word.
Checking is twenty-three times the cost of a bulk load on the engines that
really do it, and impossible on the ones that do not. `--constraints` now
takes a level — `enforced`, `asserted`, `none` — which `Dialect` renders into
whatever the engine has for saying it, and the claims a weaker level drops
move into `sql/assertions.sql` rather than disappearing. Design note and
measurements in `design/constraint-enforcement.md`.

**0.4 — the boundary is where it says it is.** Three findings from an
architecture review, and each is a discipline this codebase already holds
stopping one step short of where it was aimed. `Finding` and `RuleSet` move
to `varda.ext`, so the sentence four files repeat — an extension imports the
interface module — is true for the first time; `varda.rules` re-exports both,
so nothing written against the old import breaks. A rule that raises is now
caught and named the way a generator that raises has been since 0.1, on the
command that runs in everybody's CI rather than the one that writes files.
And a class reached through `imports:` is reported as what it is: findings
carry the file that declared them, `--skip-imported` drops another schema's
findings without dropping its tables from any rule, and `V801` reports a
physical-name collision against a class this model declares.

**0.4 — the extension interface, settled.** Breaking, once. The
model a rule walks is `varda.snapshot`, frozen data holding nothing from
LinkML, and what Varda concludes from it is `varda.analysis`; a rule yields
`Finding(subject, message)` and the engine adds the rest; the registry is an
object, found from the model's directory; and `varda.api` is the library the
CLI is built on. Every output tree is byte-identical but one ordering, which
now agrees across the three SQL artifacts. Reasoning in `docs/design.md`;
migration in `docs/extending.md`.

**0.4 — the committed output is checked.** `varda verify` generates
exactly as `generate` would with the same flags, writes nothing, and exits
`1` when a file under `--out` differs, is missing, or is one a generator
declares and no longer produces; `--diff` shows how. It is
`api.compare` and the printing around it. Line endings are not compared, so
a CRLF checkout passes, and a file no generator declares is never judged.

**0.5 — a generator can write what the model names.** Two changes to
the generator seam, both additive, because an OKF bundle — one Markdown file
per table, for agents to read — could not be written against it. A
declaration ending in `/` claims a directory: nothing may overlap it, case
ignored, every path produced under it is checked when it is produced, and
`verify` reports any file in it the run did not produce, which is the
removed-table half of the manifest the drift gate was waiting for. And a
generator declares `settings`, read from its own `[generator.<name>]` table
in `varda.toml`, checked at load for unknown tables, unknown keys and wrong
types, and handed over read-only on `Context.settings`. A file rather than
a flag, so `generate` and `verify` cannot disagree about it.

**0.5 — the snapshot carries what a model says it means.** A model
could give every table a `class_uri` and every measure a QUDT unit, pass
`check`, and reach every rule and generator with none of it: the snapshot
held Varda's annotations and a unit reduced to one label. It now holds
LinkML's own metaslots as written — `uri` (`class_uri`, `slot_uri`),
`title`, `aliases` and `mappings` on `Table` and `Column`,
`Column.unit_of_measure` with `unit` still its label, and `Model.enums`
with the `meaning` of each value — plus `Model.prefixes` and
`Model.expand`, and `Vocabulary.meaning` for the profile's own values.
Additive, and no vocabulary: nothing is annotated differently, no rule
reads any of it yet, and no generator's output changes. An undeclared IRI
is `None` rather than the one LinkML would mint, which is the same for a
`date_key` in every table; what such a column is called in RDF is the
generator's to decide. *`test_what_a_model_says_an_element_means_reaches_the_snapshot`*

**0.5 — a profile's declarations are enforced.** A profile declares
each annotation as a LinkML attribute, and LinkML enforces none of it on an
annotation, so `required`, the range and `multivalued` were documentation:
an extension wanting `cost_center` on every table wrote the declaration and
a rule saying it again. V006 reports a required annotation, or a required
field of a structured one, that is missing or blank; V007 a value its range
does not admit — a whole number, true or false, a number, a mapping where
one is declared, one value where a list is not. Enums stay V002's, which
reads a `multivalued` one value by value and a list where one is declared
as a list, and the type facets V803's, and every case a dedicated rule already reports is
skipped, named in `REPORTED_ELSEWHERE` and provoked by a test, so one
mistake is one finding. A scalar where `multivalued` allows a list is one
value of it, as `grain: order_id` always was. A profile class may name the
field a bare value stands for with `<prefix>:shorthand`, which is how a
`Level` is written as a column name, and the registry refuses one naming no
field. Two findings Varda did not make before: a hierarchy written as a
bare name was silently dropped, and `grain_statement: [a, b]` reached the
docs as a Python list. *`test_v006_an_extensions_required_annotation_is_enforced`*

**0.5 — the claims no constraint can state.** `sql/expectations.sql`,
from a fifth built-in generator, holds what a model says about its data
that DDL cannot: a type-2 dimension's versions are each in force for some
time and do not overlap, at most one is current, and the current one is the
latest — per business key, each claim holding a versioning column less that
column; and in a dimension that is not type 2, a level reached through a
foreign key sits under one parent, and a level declaring a key apart from
its name is named one way per key. A file of its own because
`assertions.sql` returns nothing exactly when the dropped constraints would
have held. Plain SQL, a flag read as `CAST(flag AS INTEGER) = 1`, executed
against DuckDB and parsed for every engine the assertions are. A plain
level's strict roll-up is not checked, because its column identifies a
member only under its parent; that needs a declaration, which is the next
step's. See `docs/design.md`, *Why expectations are a file of their own*.
*`test_the_expectations_find_a_broken_history`*

**0.5 — claims are a seam.** What `expectations.sql` checks is now
data: `varda.claims` holds five closed shapes — `Determines`,
`PeriodNonEmpty`, `PeriodsDisjoint`, `AtMostOneFlagged`, `FlaggedIsLatest`
— each with the element it is about and the sentence that labels it.
`claims.implied` is what Varda reads a model as claiming, public on
`analysis`'s weaker promise, and the generator only renders, dispatching
exhaustively. An extension adds claims through `Extension.claims`, rendered
beside Varda's and labelled `(claimed by <name>)`; a claim about a table
of another model, naming a column of another table, or with no statement
or no key is refused with `ClaimError`, as is a claims function that
raises. Data rather than SQL, so `varda.ext` stays free of SQL and another
renderer — a dbt test, a quality suite — reads the same claims without
deciding again what the model meant. Output is unchanged but for one
column alias: a dependency counts `"dependents"`, not `"parents"` or
`"names"`. The worked extension shows the seam doing what Varda does not:
Acme holds a dimension marked `acme:strict_hierarchies` to strict roll-up.
*`test_an_extensions_claim_is_rendered_and_says_who_made_it`*

**0.5 — what a semi-additive measure takes instead.** Two gaps the
semantic layers had closed and Varda had not. `varda:semi_additive_over` is
multivalued, so a headcount snapshot per month and per scenario sums across
neither; one name written alone is one of them, as every model before this
wrote it. And `varda:semi_additive_aggregate` — `LAST`, `FIRST`, `MIN`,
`MAX`, `AVERAGE` — says what the measure takes across those keys in place
of the sum, which is the half of the answer every report otherwise supplies
for itself. V703 checks each key and refuses one named twice; V708 refuses
an aggregate on anything but a semi-additive measure, V709 a first or last
across more than one order, and V710 warns on a semi-additive measure that
names none. The snapshot gains `Column.semi_additive_keys` and
`Column.semi_additive_aggregate`, with `semi_additive_over` kept as a
property answering the first key. The docs page names every key and the
aggregate; the SQLAlchemy `info` mapping carries `semi_additive_over` as a
list of names, always, and `semi_additive_aggregate` beside it. The retail
example's stock on hand takes `LAST`.
*`test_a_measure_may_be_semi_additive_over_several_keys`*

**0.5 — reporting as it is now.** A fact could reach a type-2
dimension only as it was when the fact happened. A `DURABLE_KEY` column
names one entity across all its versions, and a foreign key saying
`varda:lands_on: DURABLE_KEY` reaches it, so a fact carrying both kinds of
key reports by the attributes then or the attributes now — Kimball's type
7, with history still declared per table. The durable key's uniqueness is
derived as the natural key's is, and the history expectations are checked
per durable key as well. No `FOREIGN KEY` can land on a key that repeats
per version, so the DDL says why in a comment, the SQLAlchemy module emits
no `ForeignKey` and carries `lands_on` in `info`, and the orphan check
still runs; `analysis.Reference.enforceable` is the one place that decides
it. V308 refuses two durable keys, V309 warns on one that is not required,
V409 refuses `lands_on` off a foreign key or onto a durable key the target
lacks, and V103, V304, V305 and V605 cover the new role. The retail example
carries one. *`test_a_durable_reference_has_no_foreign_key_and_says_why`*

**0.5 — one step of history, in a column.** Kimball's type 3:
`varda:previous_of: category` on `prior_category` says the column holds
what `category` was before its last change, so a report can group by the
new value or the one it replaced. V507 refuses one that names no attribute
of its own table, names itself, sits on anything but an attribute, or
chains round in a cycle — a chain that ends is legal; V508 one that stores
another type or is narrower than its current value, which would cut the
longest values on the first change; and V509 one on a fact or a bridge,
whose rows are not revised, or on a `TYPE_0` dimension, which keeps every
original value. The snapshot gains `Column.previous_of`; the docs page and
the SQLAlchemy `info` mapping carry it. History is still declared per
table: this names a column's meaning, not a second slowly-changing type.
The retail example's products keep their prior category.
*`test_v507_a_chain_of_previous_values_that_comes_back`*

**0.5 — a hierarchy says what it guarantees.** A hierarchy declares
`strict` and `complete`, after Lenz and Shoshani's summarizability
conditions, and `sql/expectations.sql` checks both. `complete`, true by
default, claims every row holding a level holds the one above it — a brand
with no category drops out of every roll-up by category — through a sixth
claim shape, `Requires`; not where the parent column is required, which the
DDL states, and not for `complete: false`, which a path that may skip a
level says instead. `strict`, false by default because a plain level names a
member only under its parent, says each level's own key identifies it:
`analysis.identities` then gives each level its key alone, and every level
is held to one parent, as only a level reached through a foreign key was
before. Roll-up stays unchecked on a type-2 dimension, whose rows are
versions; completeness is checked there too. The snapshot's `Hierarchy`
gains both, the docs page marks a strict path and one that may skip levels,
and the SQLAlchemy `info` mapping carries both for every hierarchy, which
committed output will show as drift. Retail's date paths are strict and its
store geography may skip a region; its expectations gain ten queries.
*`test_a_strict_hierarchy_holds_each_member_to_one_parent`*

**0.5 — trees of any depth.** A hierarchy declares its `kind`:
`LEVELS`, the default and everything before this; `PARENT_CHILD`, a tree
each row places itself in through `parent`, a foreign key into its own
table; or `BRIDGED`, the same tree flattened into a bridge naming its
`ancestor`, `descendant` and `depth`, so a query reaches a whole
organization with one join. Each kind is read through its own fields: V608
refuses a hierarchy missing what its kind needs or carrying another kind's,
V609 a parent that is not a foreign key into the hierarchy's own table, and
V610 a bridge that is not a BRIDGE, ends that do not both reference the
dimension or are one column, and a depth that is not a whole number; V603
counts levels only on a path of levels, and `levels` is no longer required.
`sql/expectations.sql` gains three claim shapes and checks with them that no
member is its own parent (`Differs`), that the closure lists every
descendant as its own ancestor (`Reflexive`), and that the depth is zero
exactly there (`Distance`) — the last two about the bridge, which holds
every column they name. A longer cycle needs a recursive query and is not
checked. `claims.implied` now orders claims by the table each is about.
Found on the way: an enum-ranged field of a structured annotation reached
no rule, so `kind: TREE` passed; V007 now reads it against its enum. The
snapshot's `Hierarchy` gains `kind`, `parent`, `bridge`, `ancestor`,
`descendant`, `depth` and `written`; the docs page renders each kind, and
the SQLAlchemy `info` mapping carries `kind` and the fields that kind uses.
The snowflake example's salespeople report up a line held both ways.
*`test_a_tree_and_its_closure_are_checked_against_the_data`*

**0.5 — an enum is a column type.** V804 refused a range naming an
enum, so a code list — a transport mode, a shipment direction — was either
free text or a workaround outside the model, and nothing could check the
codes. A column ranged on an enum now holds one of its values' texts: it
is stored as text as wide as its longest code (a declared
`varda:max_length` may be wider, and V805 refuses one narrower), the DDL
gets `CHECK (col IN (…))` under `enforced` on the engines that have one,
the SQLAlchemy module a `CheckConstraint`, and `assertions.sql` a query
listing each value outside the list with its row count — the only form the
list takes on Snowflake, which has no `CHECK`, and under the weaker levels,
which say so beneath the table. An enum with no permissible values is
still refused. `Column` gains `enum`, and `Enumeration` gains `codes`.
This is the base for code lists taken from an ontology's notations.
*`test_an_enum_range_is_a_column_of_its_codes`*

**0.5 — code lists from the ontology.** A code list decided in an
ontology was copied into the model by hand, and went stale the day a steward
retired a term. The ontology now holds each term's code as a
`skos:notation`, and termloom publishes an `ontology-digest/1` file with
every release; a data package pins one under `[bind] ontologies` in
`varda.toml`. `varda bind enums acme:transport-mode` adds the term to
`[bind.enums]` and writes every list that table names into one generated
LinkML schema, `codes.yaml` by default, which the model imports: one
permissible value per code of the terms below the term at any depth, its
`meaning` the term, its title and description the term's name and
definition, the enum's `enum_uri` the term itself. Retired terms are left
out and named; a class, a retired term, a term with no coded terms below
it, one code on two terms and codes in several systems with none chosen are
refused before anything is written. Pinned rather than fetched, so checks
are offline and an ontology release is a reviewed diff; written by hand
rather than dumped, so the file's layout and diff are stable. `varda verify`
fails while the file is not what the pinned digests give. A new module,
`bind.py`, that nothing else imports; no rule reads the digest yet.
*`test_a_code_list_is_the_codes_below_a_term`*

**0.5 — what is not bound says why.** A model bound halfway could
not tell the column left on purpose from the one forgotten. `varda:unbound`,
on a table or a column, gives the reason — `TECHNICAL`, `PENDING`,
`EXTERNAL` or `OUT_OF_SCOPE`, the profile's ninth enum, so V002 checks it —
and V909 asks every table, or every table and column, for a binding or a
reason, at the level `[bind] require` sets: `off`, `tables` (the default) or
`columns`. Bound means LinkML's own fields as written — `class_uri`,
`slot_uri`, any mapping, or an enum whose codes mean terms — never the IRI
LinkML would mint. Surrogate keys, durable keys and versioning columns are
never asked, and a table's reason covers its columns. Bound and marked
unbound at once is reported at either level. Silent with no `[bind]` table,
so a model that binds nothing meets nothing new. `[bind]` is now checked
when the registry is built, on `Registry.bind`, so a misspelt level stops
every command rather than silently asking nothing. `Table.unbound` and
`Column.unbound` carry the reason; `bind.table_bound` and
`bind.column_bound` say what counts. The profile goes to 0.3.0.
*`test_columns_are_asked_when_bind_says_so`*

**0.5 — the bindings are held to the ontology.** A model could bind a
column to a property the stewards had renamed, a table to a term where a
class belongs, or a foreign key to a property of some other class, and every
check passed. With a digest pinned, nine rules read every binding — a
table's `class_uri`, a column's `slot_uri`, the mappings of both, and each
code list a column holds — as written, against it: V901 an IRI no digest
has, guessing from the name; V902 the wrong kind of thing, naming the class
that models a term; V903 a property whose domain does not include the
table's class or a class above it; V904 a foreign key not bound to an
object property whose range holds the referenced rows, a narrower range —
a role-playing dimension — being fine; V905 a foreign key bound to a
datatype property its target's natural key does not hold; V906 a column of
values bound to a link, or to another kind of value; V907 a retired term,
with its replacement and why, and a rename said to change nothing; V908 a
code list that disagrees with the notations below its term; and at `info`,
V910 a draft and V911 a request that the vocabulary has answered. The draft
is a code of its own because a rule has one severity. `[bind] standard` names the vocabularies bound without a digest,
by a prefix Varda knows or a digest declares, or by namespace IRI. The
digests are read when the registry is built, as `Registry.pinned`, so a
missing one stops every command. Silent with no digest pinned.
*`test_a_code_list_agrees_with_the_ontology`*

**0.5 — moving to the next release of the ontology.** Upgrading a
pinned digest was four edits that belong together — the new file in, the
old one out, `[bind] ontologies` changed, the code lists written again —
and a forgotten one showed up a day later in `verify`. `varda bind pull
acme 1.5.0` does all four. It finds the digest on disk, at an `http`,
`https` or `file` URL, or by version through `[bind] releases`: an address
with `{version}` in it, or `github:OWNER/REPO` for termloom's release files.
It writes it beside the one it replaces as `<name>-<version>.digest.json`,
edits the one line of `varda.toml` and reads the file back, removes the old
digest, and rewrites the code lists. Then it says what the release changes:
counts of what was added, changed, retired, renamed and removed; each code
list's codes gained and lost; and with `--model`, each binding of that model
the release touched — renamed, retired, redefined, given another domain or
range, or gone. The model is not changed; `check` holds it to the new
release. Nothing is written until the digest has been fetched and read. A
code list whose own term retired leaves `codes.yaml` as it was and exits
`1`. The walk over a model's bindings moved from the rules to
`bind.bindings`, so the rules and the pull read one list. A new module,
`pin.py`. *`test_a_pull_by_version_moves_the_package_on`*

**0.5 — the manifest of what the model means.** A sixth generator,
`bindings`, writes `bindings.json` in the `binding-manifest/1` format, whose
JSON Schema termloom publishes (a copy is in `tests/fixtures`, and the suite
validates every example against it). For each table and column, under its
name in the database: its role, grain and grain sentence, what it joins and
on which key, its unit, additivity and what it is not summed over, the class
or property it `is`, the terms it is `about` with their mapping grade, its
code list, and why it is unbound. Also each code list with the term each code
means and the code system the pinned digest puts them in, the digests the
bindings were checked against, and every `PENDING` table and column as a
`wanted` request with its description. IRIs in full; absent fields left out;
no data values. Written for every model, bound or not, like every
generator; the producer is named without its version, so upgrading Varda does
not fail `verify`. The source is named after the LinkML schema's `name`,
`title` and `version`, now on `Model`, unless `[generator.bindings]` says
otherwise. *`test_the_manifest_says_what_each_column_means`*

**0.5 — the database's own comments.** A seventh generator,
`comments`, writes `sql/comments.sql`: a comment on every table and column
with something to say, made of the model's description, the term it is with
its name and definition from the pinned digest, the terms it is about by
mapping grade, its codes with the term each means (up to 30), its unit,
what it must not be summed across, and what a foreign key joins. `COMMENT
ON` on PostgreSQL, DuckDB and Snowflake; on SQL Server the `MS_Description`
extended property, dropped and re-added so the file can run on every
release, and cut at 3,750 characters. `[generator.comments] language`
picks the language definitions are read in. Pulling a digest that rewords
a definition changes the file, so `verify` fails until it is regenerated.
The suite applies every example's comments to its DuckDB tables and reads
them back. *`test_the_comments_say_what_each_column_means`*

**0.5 — where the data has not caught up.** An eighth generator,
`binding_assertions`, writes `sql/binding_assertions.sql`, in the shape of
`assertions.sql`: nothing back when all is well. For every coded column,
the rows holding a code the pinned digest has retired — the codes of
retired terms below the list's term, in its code systems, and any code
still listed for a retired term — counted per code, with what replaces
each in the query's comment. And per tables and per columns, each whose
comment in the catalog is missing or differs from what `comments.sql`
sets: `duckdb_tables()`/`duckdb_columns()`, `obj_description`/
`col_description` on PostgreSQL, `information_schema` on Snowflake, and
`MS_Description` compared byte for byte on SQL Server. The language
definitions are quoted in moved from `[generator.comments] language` to
`[bind] language`, because both generators must quote the same words.
The suite loads rows holding a retired code into DuckDB and counts them,
and finds a comment changed and one cleared.
*`test_rows_holding_a_retired_code_are_counted`*,
*`test_comments_the_database_holds_differently_are_found`*

**0.5 — following the ontology's renames.** `varda bind fix MODEL`
writes, in the model file and in `[bind.enums]`, the IRI the pinned digest
gives for each retired one the model binds: a rename (`renamed`, one
`replacedBy`) always, a chain of them to its end, and a deprecated term's
one replacement with `--replaced`, because that one may not mean quite the
same. Several replacements, none, or a binding written in another file are
listed and left. The files are edited as text, so comments and layout stay;
a renamed code list term rewrites `codes.yaml` too. `--dry-run` exits `1`
when there is something to write. *`test_fix_follows_a_rename_and_lists_the_rest`*

**0.5 — proposing bindings.** `varda bind suggest MODEL` proposes,
for each table and column that binds nothing and gives no `varda:unbound`
reason, what it means in the pinned digests, with a reason: the
relationship a foreign key's join follows (domain and range, then name
where several fit), a class, term or property by name and synonym (a name
with more in it a close match, only where the entity's name is the head of
it or a grain word such as *snapshot* follows), the identifier, label and
description every table has, and the term whose codes an enum's values are,
as the `varda bind enums` command to run. Drafts are proposed and say so;
retired entities never are; two equal fits are left. Nothing is written
without `--apply` or `--accept`; each accepted binding is one line in the
model file, read back before it is written. On the termloom example mart
with its bindings removed, 28 of its 29 proposals are the bindings it had.
*`test_suggest_proposes_by_join_by_name_and_with_a_reason`*,
*`test_suggest_writes_only_what_is_accepted`*

**0.5 — the `info` contract.** `docs/sqlalchemy-info.md` names every
key the SQLAlchemy module writes, and a test holds it to `TABLE_INFO` and
`COLUMN_INFO`, so reading `info` is a contract rather than a guess. Three
changes made it one worth writing down. Every active extension's declared
annotations are copied, under `info["extensions"][prefix]` rather than at
the top level, where a prefix such as `unit` would overwrite Varda's own
key; an extension could add a generator but not write into this module, a
privilege the core held alone (I3). Every table and column a value names is
physical, as the `sa.Table` a consumer holds is — `grain` named model
columns beside `unique_unenforced`'s physical ones — except `references`,
the model's class, now with `referenced_table` and `referenced_column`
beside it, which without a `ForeignKey` are the only way to the join. And
`unique_keys` replaces `unique_unenforced` at every level, since under
`none` the claims were said nowhere in the module; `codes_unenforced` is
written under `none` as well as `asserted`. Breaking for a consumer of the
two renamed keys. An unquoted YAML date is written as ISO text rather than
as a call to `datetime` the module does not import.
*`test_the_info_contract_is_written_down`*,
*`test_an_extensions_annotations_reach_info`*,
*`test_info_names_what_the_database_holds`*

**0.5 — a key the database assigns.** `--surrogate-keys sequence`,
read by `sql` and `sqlalchemy` from `Options.surrogate_keys` so the two
cannot disagree, gives each surrogate key a sequence named
`<table>_<column>_seq` and makes it the key's default: `CREATE SEQUENCE …
START WITH 1` ahead of the table, and `nextval`, `NEXT VALUE FOR` or
`.NEXTVAL` as the dialect spells it. `loader` stays the default. A
default rather than an identity column, because DuckDB has none and SQL
Server's refuses a key it did not assign — which an unknown-member row at
`-1` and a date key `20240101` both are. The derived name is PostgreSQL's
own for a serial column, so a mart adopted from a database built that way
meets the sequences it already has; a name that another table already has
stops generation. The module names the sequence as the column's default as
well as its `server_default`, because `create_all` alters no existing
table and an adopted table has no database default — held by a test that
adopts a DuckDB whose sequence has already counted, through
`duckdb-engine`, now a dev dependency. A durable key never draws. Every
header names the mode, and the module's says that an engine without
sequences, such as SQLite, cannot create its tables in this mode.
*`test_the_module_draws_keys_on_a_database_it_did_not_create`*,
*`test_a_sequence_assigns_a_key_the_load_leaves_out`*,
*`test_the_module_and_the_ddl_build_the_same_database`*

**0.5 — how a code list is stored.** `--enums check|native`, read
by `sql`, `sqlalchemy` and `binding_assertions` from `Options.enums`.
`check` stays the default and changes nothing in the DDL. `native` makes
each code list a type on PostgreSQL and DuckDB, `CREATE TYPE "mart"."<enum
name made physical>" AS ENUM (…)` ahead of the tables, the column typed by
it and no `CHECK`, at every level, because a type is not a claim a level
may drop. Snowflake and SQL Server have no enum type: they keep `check`'s
DDL, and the header says so. A type named as a table, or two enums that
come to one type name, stop generation. The module now has a `StrEnum` for
every code list, in either mode, whose values are the codes. Its members
are named as the codes where Python allows, and otherwise as names spelled
from them. Under `native` a column is typed by `sa.Enum(<class>,
name=…, metadata=metadata, values_callable=…, create_constraint=False)`,
so it reads back as a member. Without `values_callable`, SQLAlchemy stores
member names. Its own constraint would be named after the type and collide
on SQL Server. The table's `CheckConstraint` is kept, guarded by
`ddl_if`, for an engine that stores the enum as text. Under `check` the
column stays text, so a row holding a retired code still reads, and a new
column key in the `info` contract, `codes`, names the class.
`codes_unenforced` leaves out a column held by a type.
`binding_assertions.sql` compares a native column as text, because
PostgreSQL refuses an enum compared with a code its type lacks. The design
note sets out why `check` is the default: PostgreSQL never drops an enum
value, and DuckDB cannot alter a type — nor drop or add a `CHECK`. A code
list's `CheckConstraint` is now laid out as `ruff format` writes it, which
it was not: no example model held one, and now a test formats one.
*`test_the_module_and_the_ddl_build_the_same_code_lists`*,
*`test_native_enums_adopt_a_database_that_has_the_types`*,
*`test_the_module_has_each_code_list_as_an_enum_class`*,
*`test_a_retired_code_is_counted_in_an_enum_type`*

**0.5 — no schema.** `--schema ""` rendered `CREATE SCHEMA ""` and
`""."dim_customer"`, which no engine accepts, and `sa.MetaData(schema="")`,
whose tables are keyed `.dim_customer`. It now means no schema, in every
generator. `mart.sql` creates none and says so in its place. Every file
names tables, sequences and enum types bare, through
`gen_sql.qualified`, and `analysis.dotted` does the same for prose and
JSON. The module's `metadata` is `sa.MetaData()`, so a table is
`metadata.tables["dim_customer"]` and SQLite creates the tables with
nothing changed by hand. `binding_assertions.sql` reads the engine's
current schema from its catalog: `current_schema()` on DuckDB and
PostgreSQL, `CURRENT_SCHEMA()` on Snowflake, and `SCHEMA_NAME()` on SQL
Server. There, `comments.sql` declares it once as `@schema`, because
`sp_addextendedproperty` takes no call. `bindings.json` leaves out
`source.schema`. It is the shared flag and not a module setting, as the
report proposed, because the module and the DDL are checked against each
other.
*`test_an_empty_schema_names_none`*,
*`test_the_module_and_the_ddl_agree_without_a_schema`*,
*`test_the_module_without_a_schema_keys_its_tables_by_name`*,
*`test_sql_server_comments_without_a_schema_name_the_default_one`*

**0.5 — where each file goes.** An `[output]` table in
`varda.toml` moves a generator's output from under `--out` to where its
reader looks, for example `sqlalchemy = "src/warehouse/tables.py"`. The key
is the generator's name, as `--only` takes it. A generator that declares
several artifacts has a table of its own, `[output.<name>]`, mapping each
declared path to its target. The target is relative to `varda.toml`, so
`generate` and `verify` place it the same from any directory. A directory
claim moves whole, to a directory. Generators are unchanged:
`api.write` and `api.compare` apply the move through
`Generation.where`, so an extension's generator moves as the core's do.
Refused at load:
- a name no generator has, or an artifact the generator does not
  declare;
- a single path for a generator that declares several;
- a path inside a directory claim;
- a target that leaves `varda.toml`'s directory or is spelled more than
  one way;
- a file moved to a directory, or the reverse;
- two moves that overlap, ignoring case.

A move onto a file still under `--out`, or into a directory another
generator claims there, raises `api.PlacementError` when the run is
written or compared, and nothing is written. Moving a file claims only
that file, so a hand-written `__init__.py` beside a moved module is left
alone. The DDL's notes and the module's header named
`assertions.sql`, `comments.sql` and `sql/mart.sql` by path, which a
move would make wrong. They now say what each file is. This replaces a
module-name setting for the SQLAlchemy generator, which would have
answered the same question for one generator.
*`test_output_moves_an_artifact_where_its_reader_looks`*,
*`test_output_moves_a_claimed_directory_whole`*,
*`test_output_moves_each_file_of_a_generator_that_writes_several`*,
*`test_output_refuses_a_move_that_cannot_work`*,
*`test_output_refuses_a_move_onto_a_file_left_under_out`*

**0.5 — annotations on an enum and its values.** LinkML read
annotations on an enum or a permissible value, and the snapshot dropped
them, so nothing checked them and no generator could read them:
`varda:max_length: oops` on a value passed with no finding. A profile may
now declare annotation classes with `applies_to: enum` and `applies_to:
permissible_value`. The V0xx rules walk them like a table's and a
column's: V001 for an undeclared tag, V002 for a value outside its enum,
V003 for an unknown prefix, V004 for a stray field, V005 for
`instantiates`, V006 for a required one missing, and V007 for the wrong
type. `Enumeration` gains `annotations`, `instantiates` and `origin`.
`PermissibleValue` gains `annotations`, `instantiates` and `enum`, its
enum. Both are `Element`s, rendered `TransportMode` and
`TransportMode.ROAD`. An imported enum's findings name its file, and
`--skip-imported` leaves them out. A column ranged on an enum holds the
model's own `Enumeration`, not a copy. Varda declares nothing for either
target, so any `varda:` annotation there is now an error, and a prefix
no extension owns is now V003's warning there too. This is the generic
half of a request for Python enums whose value is a source system's
spelling. An extension can now declare that and generate it.
*`test_an_enum_and_its_values_carry_their_annotations`*,
*`test_annotations_on_an_enum_are_checked_as_a_tables_are`*,
*`test_an_imported_enums_findings_name_its_file`*

**0.5 — shared models: `[importmap]` and `--imported-in`.** Marts
that share conformed dimensions declared once in a Python package had no
way to import them: a relative path into site-packages differs on every
machine, and the import map held only extension `types`. `[importmap]` in
`varda.toml` names a schema a model imports by name, either
`pkg:<package>/<path>`, found where the package is installed without
importing it, or a path relative to `varda.toml`. It refuses LinkML's and
an extension's prefix as a name, an absolute path, a package that is not
installed and a schema that is not there. `Extension.types` still refuses
classes: a shared model is the project's choice, not an extension's.
Every run created the imported tables in its own schema, which is wrong
when one mart's database already holds them and the others attach it.
`--imported-in WHERE`, on `generate` and `verify`, names where they
already are, a schema or `database.schema`. It is one run-wide option,
`Options.imported`, not a setting per generator, so the DDL and the
module still describe one database. Every generator then leaves those
tables out: no `CREATE TABLE`, sequence, enum type, comment, claim or
manifest entry for them. Each names an imported table where it is. A
reference into one is never a `FOREIGN KEY` or `sa.ForeignKey`: across
databases no engine enforces it, so the DDL says so in a comment, and the
assertions check it against `"core"."main"."dim_date"`. The module's
`info` gains `referenced_in`. `analysis.Placement`, also
`Options.placement`, answers which tables a run creates and where each
is, for an extension's generator too.
*`test_a_run_told_where_imported_tables_are_creates_only_its_own`*,
*`test_the_module_holds_only_the_tables_the_run_creates`*,
*`test_every_generator_leaves_an_imported_table_to_whoever_creates_it`*,
*`test_a_model_imports_a_schema_an_installed_package_ships`*,
*`test_an_importmap_entry_that_finds_nothing_is_refused`*

**0.5 — fix: only a whole-number surrogate key draws from a
sequence.** `--surrogate-keys sequence` gave every surrogate key
`DEFAULT nextval(...)`, a `uuid` key too. PostgreSQL refused that table at
`CREATE TABLE`. DuckDB accepted it and failed the first insert that left
the key out: `Unimplemented type for cast (BIGINT -> UUID)`. `varda check`
said nothing, since a uuid surrogate key is legal. Now a key draws only
when its type chain holds `integer`, so a schema's own
`bigint: {typeof: integer}` still does. Any other key stays the loader's,
and the DDL says so in a comment beneath the table. The SQLAlchemy module
gives it no `sa.Sequence`, and its header says which keys draw.
`gen_sql.countable` is the one test, for both generators.
*`test_only_a_whole_number_key_draws_from_a_sequence`*,
*`test_the_module_draws_only_a_whole_number_key`*

**0.5 — fix: a description is the module's `comment=` as
written.** The SQLAlchemy module wrapped a table's or a column's
description with `textwrap.wrap` and its defaults. That dropped newlines,
collapsed doubled spaces, and broke a hyphenated word at the hyphen and
rejoined it with a space: `operator-facing` came back as
`operator- facing`. `create_all` sets that text as the database's
`COMMENT`, where `information_schema` and every BI tool read it. Strings in
`info` were already split exactly. `comment=` now goes through the same
`_string`, so it reads back character for character.
*`test_a_description_is_the_comment_as_written`*

**0.5 — `[options]`: the run's options in `varda.toml`.** The six
options every generator shares were flags only. A project needing
`--schema "" --constraints asserted --surrogate-keys sequence --enums
native` passed them to every `generate` and `verify`, in pre-commit and in
CI, and one forgotten showed only as "mart.py differs". That is the
settings-over-flags argument in *Design notes*, which the options had
escaped. `[options]` sets them, keyed as the flags are spelled: `schema`,
`dialect`, `constraints`, `surrogate-keys`, `enums`, `imported-in`. A flag
overrides the file, and each flag now defaults to "not given" for that.
`Registry.options` holds the file's, Varda's defaults for anything it does
not set. `api.generate` without options takes them, so a script builds the
run the CLI does. A key that is no option is refused, as is a value that
is not a string. Values are not checked against the core's names, as the
flags' are not. `--out`, `--only`, `--strict`, `--skip-imported` and
`--force` stay flags: none changes what is written.
*`test_options_in_the_config_are_the_run_generate_and_verify_share`*,
*`test_the_library_reads_the_options_the_cli_does`*,
*`test_options_that_set_nothing_are_refused`*

**0.5 — a column's `rank` sets its place.** LinkML induces a
class's own `slots:` before its own `attributes:`, so a foreign key
declared once as a shared slot came before every attribute beside it, and
the model had no way to say otherwise. Varda now orders a table's columns
by LinkML's `rank`, on the slot or in `slot_usage` for one table. Ranked
columns come first, lowest first, and the rest follow in LinkML's order,
as SchemaView's own ordering by rank does. A rank of 0 counts, which
SchemaView's `rank or inf` loses. A model that ranks nothing keeps the
order it had. One that already ranks columns, for the docs or protobuf
generators, gets its DDL and module in that order. Tables are not ranked.
*`test_a_reused_slot_comes_before_every_attribute_beside_it`*,
*`test_a_rank_puts_a_column_where_the_model_says`*,
*`test_a_rank_on_the_slot_holds_in_every_table_using_it`*,
*`test_a_rank_of_zero_is_a_rank_and_a_tie_keeps_the_induced_order`*

**0.5 — less repetition: a target makes a foreign key, and a table
may default its measures to non-additive.** A model with hundreds of
measures and keys repeated the same lines on each, and LinkML has no way to
share them: annotations do not pass down a slot's `is_a`. A column with
`varda:references` and no role is now a `FOREIGN_KEY`, since only a foreign
key may name a table. New **V410** refuses `varda:references` on any other
role. Until now it passed, and the module's `info` said the column joined a
table while the DDL declared no key and the assertions checked none. V102
no longer fires for a column with a target. New table annotation
`varda:default_additivity`, on a fact or bridge (V104), makes every measure
that declares no additivity `NON_ADDITIVE`, and a measure's own still wins.
New **V711** refuses any other default and does not apply it, so V701 still
names each measure: under `ADDITIVE` or `SEMI_ADDITIVE` a measure nobody
classified would be summed. The snapshot gives each measure its resolved
additivity, so rules, generators and extensions read an ordinary value.
`Column.additivity_from_table` says where it came from, and the docs page
marks it "(the table's default)". 80 rules and 21 annotations.
*`test_a_column_naming_a_table_is_a_foreign_key_without_saying_so`*,
*`test_only_a_foreign_key_references_a_table`*,
*`test_a_table_may_make_its_unclassified_measures_non_additive`*,
*`test_a_default_that_would_let_a_measure_be_summed_is_refused`*,
*`test_a_default_additivity_belongs_on_a_fact_or_bridge`*

**0.5 — bounds on number columns.** LinkML's `minimum_value` and
`maximum_value` were dropped by every generator without a word, so a
model saying a share lies between 0 and 1 produced tables that took 7.
Varda now reads them on a number column, or else on the nearest type of
its chain that declares one: SchemaView does not hand a type's bound to its
columns. They are checked as a code list is. Under `enforced` there is a
`CHECK ("share" BETWEEN 0 AND 1)` where the engine has `CHECK`, and an
`sa.CheckConstraint` with `between()` in the module, so the two build one
catalog. `assertions.sql` counts the rows outside at every level, and the
DDL says so in a comment wherever no `CHECK` is declared. The module's
`info` gains `minimum_value` and `maximum_value`, and the docs page names
the bounds. A bound is written as its digits, so `0.1` stays 0.1, and a
quoted one keeps more digits than a float would. New **V806** (error)
refuses a bound that is not a number, or a minimum above the maximum. New
**V807** (warning) says a bound on anything but a number reaches no file:
text orders by collation, and a date's literal differs per engine. The
retail example bounds `allocation_factor` from 0 to 1. 82 rules.
*`test_a_bound_is_a_check_the_database_keeps`*,
*`test_a_bound_left_to_the_loader_is_queried_and_said`*,
*`test_a_bound_on_a_type_bounds_every_column_of_it`*,
*`test_the_module_checks_a_bound_as_the_ddl_does`*,
*`test_a_bound_that_cannot_be_checked_is_refused`*,
*`test_a_bound_on_anything_but_a_number_is_said_to_be_unchecked`*

**0.5 — `--checks`, a `CHECK` apart from the level.** Bounds and
code lists were a `CHECK` only under `enforced`, so a mart at `asserted`,
there to spare its bulk loads the indexes `UNIQUE` and `FOREIGN KEY` build,
lost the `CHECK (value >= 0)` its tables had. A `CHECK` needs no index and
no other constraint, and none needs it: on DuckDB a bound and a code list
add a fifth to a 2,000,000-row load, a `PRIMARY KEY` four and a half times
it. `--checks enforced` or `asserted`, or `checks` under `[options]`,
decides it for the DDL and the module alike; left out, it follows the
level, as before. The header names it only where it differs, so nothing
regenerates for a run that does not use it. `asserted` under `enforced`
keeps the keys and makes each `CHECK` a query, for a code list an ontology
changes on DuckDB, which can neither add nor drop a `CHECK`. Snowflake has
none either way, and the comment says so.
*`test_checks_can_be_enforced_without_the_keys`*,
*`test_checks_can_be_left_to_the_assertions_under_enforced`*,
*`test_checks_as_the_level_has_them_change_nothing`*,
*`test_the_module_and_the_ddl_agree_on_checks`*,
*`test_checks_are_an_option_and_a_flag`*

**0.5 — extension annotations on the docs page.** `docs/model.md`
showed none of an extension's annotations, though `varda check` checked
them and the module's `info` carried them, and a catalogue's owner, cost
center and sensitivity are what a reader of that page looks for. A table's
are now a table of their own, **Extension annotations**, after its facts,
because a catalogue may put six or more on a table and the facts run into
one paragraph. A column's are in its Notes, before its description. Which
annotations is `analysis.extension_annotations`, which the module's `info`
now reads too, so the page and the module cannot disagree: only what an
active profile declares, none of Varda's own, and nothing empty. A list is
joined with commas and a structured value written as its fields. No hook
for an extension to render its own section: a generic rendering of
declared data needs none, and a page laid out another way is a generator.
A table's facts are now a list, one item each. As bare lines Markdown read
them as one paragraph, so every page ran "`fct_sale` **Grain:** …" on.
*`test_each_fact_about_a_table_is_its_own_item`*,
*`test_the_docs_page_shows_an_extensions_annotations`*,
*`test_an_extensions_value_is_written_for_a_reader`*,
*`test_a_model_without_extensions_has_no_annotation_table`*

### Next, in the order it is worth doing

**The first user.** Somebody with a dimensional model in a DuckDB database that
exists already, which pipelines fill and which people and AI assistants query.
They don't use dbt. What helps them comes first.

**New features wait.** Until that user works with Varda on their own mart, the
work is on what there is: what fails, what loses data, and what misleads. A
change that repairs a feature for this user is not a new feature.

#### First: dependable on DuckDB

What was found without that user is done: importing a database, comparing one
with the model, and what each of those ran into. What comes next should come from
their own mart: what `varda import duckdb` says of it, and what `varda compare`
says a week later.

One thing is open until then. `varda compare` counts a missing `NOT NULL` as a
difference at every level of `constraints:`, and a table made with `CREATE TABLE …
AS` has none. If their pipeline makes its tables that way, it should be a remark
under `none`.

#### Also during the pause

- `varda generate` refuses a project without tables. It now writes nine files
  and exits 0.
- `varda init` writes a first dimension, and `varda.yaml` says which version of
  the format it is in.
- An installed extension is active only in a project that names it.
- The tests of the rules and the generators describe their models in table files,
  not in LinkML.
- `bench/` asks its questions about the first user's schema, `comments` included.

#### After the pause

**Compare two versions of a model.** `varda diff` names what breaks a report
without breaking its SQL: another grain, additivity, unit or SCD type. It
compares two snapshots, not two files, so it doesn't wait for a stable format:
the snapshot stayed when the format went from LinkML to table files.

**A ratio and a distinct count.** A non-additive measure says that it can't be
summed, and not what to do instead. `ratio:` names two measures and
`count_distinct:` a column or a role. They are closed shapes, as the claims are,
so every generator handles each of them, and no file holds SQL.

**`varda check --format json|sarif`,** a formatter over `Report`.

#### When somebody asks

- **Exports**: dbt (sources, models and tests), Apache Ossie and the Open Data
  Contract Standard, each from the snapshot, with the project's own metadata.
- **More databases**: BigQuery and Databricks, and dialects that an extension
  registers rather than names.
- **An ERD**, which is mechanical against `snapshot.py`.
- **The conformance kit.** `varda ext --check NAME` runs a third-party extension
  against a fixture model twice, asserts identical findings and artifacts, and
  scans for imports of anything outside `varda.ext`. The scan exists in narrow
  form as `test_the_worked_example_imports_only_the_interface_module`.
- **A constraint naming convention** for the SQLAlchemy module, which Alembic
  needs to alter or drop a constraint. It costs the byte-level agreement between
  the module and `sql/mart.sql`.
- **The rest of the drift gate**: `Artifact(path, compare)`, for output that can
  differ harmlessly, and a manifest of what the last run wrote, so a file left by
  a generator since removed is found.

**1.0 — freeze the format.**
The commitment at 1.0 is that the words of a table file and the rule codes do
not change meaning within the major version. Do not reach it before at least two real
organizations have written an extension, because the extension mechanism is
the part most likely to need a breaking change and 1.0 is where that stops
being possible.

Explicitly *not* on the roadmap: a hosted service, a metadata server, a query
engine, runtime data validation. The form edits files on one person's computer
and stays that. Varda describes models and generates from them. Anything that
runs in production alongside the data is a different product.

## 6. Working on it

```console
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
./run_all.sh
```

`run_all.sh` is the gate. It runs, in order: `ruff check`, `ruff format
--check`, `actionlint`, `mypy --strict`, `pytest`, the documentation checks,
then `varda check --strict` on every example, every dialect at every
enforcement level, `varda convert` on two LinkML models, and then regenerates
and diffs two trees to prove output is deterministic. All must pass. There is
no "warnings are fine" mode.

### Continuous integration

`.github/workflows/ci.yml` runs on every push to `main` and every pull
request, in five parallel jobs:

| Job | What it does |
| --- | --- |
| `lint` | `ruff check` and `ruff format --check`, as separate steps so a failure says which |
| `types` | `mypy --strict`. One interpreter only — `python_version` is pinned to 3.11, so a matrix would repeat one answer |
| `test` | `pytest` on 3.11, 3.12, 3.13, 3.14 and 3.15 on Linux, plus 3.12 on Windows |
| `gate` | `./run_all.sh` — the same script run locally |
| `package` | builds, `twine check --strict`, asserts the YAML the package reads and `py.typed` are in the wheel, then installs the wheel in a clean venv and runs the CLI from it |

The `gate` job invoking `run_all.sh` rather than restating its steps is
deliberate: CI and the local gate cannot drift apart, and anything added to
one is added to both. `varda verify` went into `run_all.sh` that way, and
CI picked it up with no change to the workflow.

The two extra `test` cells are for path handling, not for language
differences. This package reads a tree of files, writes others beside them
and joins POSIX-style artifact paths, so a separator bug is plausible on
Windows in a way a 3.13-only language bug is not.

The `package` job's wheel check earns its place: `core.yaml` and the form's
pages are data, and setuptools will happily build a wheel without them if
`package-data` is misconfigured. That failure appears only for someone who
`pip install`ed, and never for anyone working from a source checkout.

### Documentation

```console
pip install -e ".[docs]"
python scripts/gen_reference.py   # again after changing the code
zensical serve                    # http://localhost:8000
```

`docs/reference/` — fields, rules, command line, and the words of the form
beside those of a database — is generated from the
package by `scripts/gen_reference.py` and git-ignored. It is a script rather
than a plugin of the site generator, so moving from Material for MkDocs to
Zensical changed no page. The setup is `zensical.toml`; its menu and theme are
termloom's, and a page's address is its file's, so a page moves in the menu
without moving on the web.

### House rules

- **80 columns**, enforced. Applies to generated output too — it is read by
  people even though it is written by a machine.
- **Comments argue; docstrings explain why.** A comment restating the code
  is noise. A comment saying why the obvious approach was rejected is the
  most valuable line in the file. Follow the existing density.
- **Ruff deviations are justified in `pyproject.toml`,** each with the
  reason it is specific to this codebase rather than to taste. There are
  four. Adding a fifth needs the same treatment; blanket `noqa` does not.
- **Every rule needs a test that provokes it,** named for the failure it
  catches rather than for the rule number.
- **The examples must stay clean.** Each passes with no errors and no
  warnings, and there is a test asserting it. An example that does not conform
  is worse than none: it is the first thing anybody copies.

### Definition of done for a new rule

1. Registered with a code in the right family and a title that reads as a
   statement of the property, not of the violation.
2. A message that says what to do, not only what is wrong, in the words of a
   table file.
3. A test provoking it, and if the rule is a judgment call, a docstring
   explaining the reasoning that `varda rules -v` will print.
4. Severity chosen deliberately: `error` only if it is unambiguously illegal.
   Anything arguable is a `warning`, or it gets switched off wholesale.

## 7. Release

Repository <https://github.com/mluttikh/varda>. PyPI project name `varda`.

The documentation site is GitHub Pages at
<https://mluttikh.github.io/varda/>, built from `docs/` by
`.github/workflows/docs.yml`. `varda.readthedocs.io` and the bare `varda`
GitHub organization are both held by an unrelated bioinformatics project,
which is why neither is the home.

Releases go out through `.github/workflows/release.yml`, triggered by
publishing a GitHub release. It re-runs the whole gate, checks the tag,
the distribution metadata and `__version__` all agree, builds, and
uploads via **PyPI
Trusted Publishing** — no API token is stored in the repository. A token in
repository secrets is a long-lived credential granting upload rights to
anyone who can run a workflow; OIDC issues one scoped to this workflow and
valid for minutes.

The gate runs again at release time rather than trusting an earlier green
CI run, because publishing is the one irreversible action here: a version
cannot be re-uploaded to PyPI once it exists, even after a yank.

`workflow_dispatch` publishes to TestPyPI, which is worth exercising before
the first real upload.

**One-time setup on PyPI**, at
<https://pypi.org/manage/account/publishing/> — add a pending publisher for
project `varda`, owner `mluttikh`, repository `varda`, workflow
`release.yml`, environment `pypi`. Until that exists the release workflow
fails at the upload step, which is the intended behavior rather than a
surprise. Attaching required reviewers to the `pypi` environment in
repository settings puts a human between a merged tag and a permanent
upload.
