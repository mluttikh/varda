# Linking to a vocabulary

A mart's tables and columns stand for things that somebody has defined: a
shipment, a gross weight, a transport mode. When those definitions are kept in
an RDF vocabulary or ontology, a model can point at them. `means:` does that, on
a table, a column, a measure, a referenced dimension, a code list and a code:

```yaml
fact: Shipment
means: acmeo:Shipment
dimensions:
  carrier: {to: Carrier, means: acmeo:hasCarrier}
measures:
  total_gross_weight_kg:
    type: weight
    additivity: additive
    means: {close: acmeo:grossWeight}
```

To try it with a small vocabulary of your own, follow
[Terms and data together](https://mluttikh.github.io/termloom/getting-started/with-data/).

You need not know whether a term is a class, a property or a concept. The
vocabulary says so, and Varda checks that it fits.

## What `means:` can say

| | |
| --- | --- |
| `means: acmeo:Shipment` | This is what it is |
| `means: {close: acmeo:grossWeight}` | It is nearly that. Also `exact`, `related`, `narrow` and `broad`, as SKOS has them |
| `means: {wanted: The country a party is established in}` | The vocabulary has no term for it yet. This is what is missing |
| `means: {nothing: technical}` | It means nothing, and that is on purpose |

`wanted` is a request to whoever keeps the vocabulary. Write what the term should
mean, as the start of its definition. The `description` can then say what this
column holds. The site lists the requests, and so does
[the manifest](#publish-what-the-model-means). The answer
[comes back to this place](#get-an-answer-to-a-request).

A column that holds something else in each row, such as the value of a parameter,
says which column to look at: [`means: {from: parameter}`](concepts.md#when-the-meaning-differs-per-row).

`nothing` takes one of three reasons:

| | |
| --- | --- |
| `technical` | It is there for the machinery, such as a load number |
| `external` | It means something defined elsewhere, such as a source system's own field |
| `out_of_scope` | The vocabulary leaves it out on purpose, such as the calendar |

What a table says with `wanted` or `nothing` holds for its columns too.

### A table whose rows are links

Most tables hold things: each row is a shipment. In some, each row only says that
two things belong together, such as a disruption and a station it affects. Such a
table means a relation:

```yaml
fact: DisruptionStation
fact_type: factless
grain_columns: [disruption_number, station]
means: railo:affectsStation
dimensions:
  station: Station
degenerate_dimensions:
  disruption_number: {type: integer}
```

You only name the relation. Varda finds the two ends in the row's key:

- `station` is a dimension it references, so it names a row of `Station`.
- `disruption_number` is the whole key of the fact `Disruption`, by the same name
  and type, so it names a row of that.

Both tables have to say with `means:` what kind of thing their rows are. The
vocabulary says that the relation leads from a disruption to a station, so that
is how each row is read. If either could come first, as in what is part of what,
the first column of the grain does. If an end is missing or unclear,
[V913](reference/rules.md#v913) says why.

Other columns of such a table can still have a meaning of their own, but the RDF
has only the relation.

### A number of a thing without a table

A table of train stops has the number of the train service, and also who runs the
service and with what type of train. There is no table of services. Still, the
vocabulary says that an operator runs a *service* and not a stop. Say what the
number stands for, and what goes with it:

```yaml
fact: TrainStop
grain_columns: [stop_number]
means: railo:Stop
dimensions:
  operator: {to: Operator, means: railo:runBy}
  train_type: {to: TrainType, means: railo:hasTrainType}
degenerate_dimensions:
  stop_number: {type: integer, means: dcterms:identifier}
  service_number:
    type: integer
    means: railo:partOfService
    determines: [operator, train_type]
```

- `means:` names the relation from the row to the thing. The vocabulary says that
  *part of service* leads to a train service, so that is what the number stands for.
- `determines:` lists the columns that are the same in every row with this number.
  What they mean is about the service. A property that the vocabulary gives to
  stops stays the stop's.

Varda [checks in the rows](concepts.md#what-goes-with-a-number) that what you list
is the same. In the RDF, each service becomes a thing of its own.

The [file for the vocabulary](#publish-what-the-model-means) says it too, in `of`
at each of those columns. termloom reads that since 0.17.

If the services do have a table, with this number as its whole key by the same name
and type, then the number names a row of it. `determines:` isn't needed for that.

A dimension can have `determines:` too. If a delivery's dock determines its
warehouse, the warehouse is about the dock and not about the delivery. A property
that the vocabulary gives to docks is then right for it. In the RDF, the dock gets
the relation to the warehouse.

Three things to know:

- One number is one thing, in every table where it stands for the same kind of
  thing. If two systems each have an order 4711, put the system in the number, or
  make a table with both as its key.
- The relation has to lead to one kind of thing.
- A thing's address is made of its kind, as in `train-service/4711`. Name a table
  that you add later the same, `TrainService`, and the addresses stay as they are.

Nobody asks for a meaning until you do. In `varda.yaml`, or in one folder's
`_folder.yaml`:

```yaml
requirements:
  table: {means: required}
  measures: {means: recommended}
```

Begin with the tables. Asking for every column on the first day gives a finding
on each of them.

## Pin a release

Varda doesn't read the vocabulary's Turtle or its website. It reads a *digest*:
one JSON file per release, in the
[`ontology-digest/1`](https://mluttikh.github.io/termloom/reference/ontology-digest/)
format, that lists every term with its kind, names, status, replacement and
codes. [termloom](https://mluttikh.github.io/termloom/) attaches one to every
release. Say in `varda.yaml` where the releases are:

```yaml
vocabulary:
  releases: {acme: github:acme/vocabulary}
```

And pull one, in the project's folder:

```console
$ varda bind pull acme 1.4.0
```

That copies the digest into `meaning/` and pins it:

```yaml
vocabulary:
  pinned: {acme: meaning/acme-1.4.0.digest.json}
  releases: {acme: github:acme/vocabulary}
```

`github:OWNER/REPO` stands for termloom's release files on GitHub
(`https://github.com/OWNER/REPO/releases/download/v{version}/acme-{version}-digest.json`,
where `acme` is the name you pull). For releases published anywhere else, write
the address with `{version}` in it. `pull` also takes a file or an address
instead of a version.

The file is pinned rather than fetched, so a check gives the same answer
offline and on every machine. A new release then arrives as a change that
somebody reviews, not as a build that went red overnight.

### When the releases ask for a login

For a GitHub server of your company's own, put its host before the repository:

```yaml
vocabulary:
  releases: {acme: github:ghe.acme.com/data/vocabulary}
```

If the server or the repository isn't public, Varda needs a login. If you use
GitHub's own tool, `gh`, log in there once, and that is all:

```console
$ gh auth login --hostname ghe.acme.com
```

In CI, or without `gh`, give a token that may read the repository, in the
variables that `gh` has for it too:

| The repository is on | Set |
|---|---|
| github.com, or a host that ends in `.ghe.com` | `GH_TOKEN` or `GITHUB_TOKEN` |
| A server of your own | `GH_ENTERPRISE_TOKEN` or `GITHUB_ENTERPRISE_TOKEN`, and `GH_HOST` with the host |

A token never goes in `varda.yaml`, because that file is in Git. `GH_HOST` is
there for safety: anybody who opens a pull request can write another host in
`varda.yaml`, and it would get your token. In GitHub Actions on that same server
you don't need it, because Actions says which server it is.

If Python doesn't trust the certificate of your server, set `SSL_CERT_FILE` to
the file with your company's certificates.

A login is only for `github:`. An address with `{version}` in it has to be open
to whoever runs Varda.

### When there is a newer release

```console
$ varda bind pull --check
acme 1.5.0 is out; you have 1.4.0
  run varda bind pull acme
```

Without a version, `varda bind pull acme` takes the newest. `varda doctor` tells
you too, and `varda upgrade --add` adds a workflow that looks once a week and
fails when there is one. `varda check` never asks: its answer depends on your
files alone. This works for releases on GitHub, with `github:` in `releases:`.

If the vocabulary's repository [asks for a login](#when-the-releases-ask-for-a-login),
that workflow needs a token too: the one Actions makes itself can read only the
repository it runs in. Add a secret called `VOCABULARY_TOKEN` to the repository
of your tables. If you have the workflow already, `varda upgrade` renews it.

### Terms from other vocabularies

A termloom digest also has the standard properties that data uses most, such as
`rdfs:label`, `skos:definition` and `dcterms:identifier`. A column that means
one of them is checked like any other.

For a vocabulary the digest doesn't have, such as QUDT's units, name it under
`standard`, by prefix or by namespace IRI. Its terms are then accepted as they
are:

```yaml
vocabulary:
  standard: [qudt, unit]
```

Varda knows the common prefixes (rdf, rdfs, owl, xsd, skos, dcterms, dc, schema,
foaf, prov, dcat, time, geo, qudt, unit, quantitykind). The pinned digest brings
its own. Any other goes under `prefixes:` in `varda.yaml`.

Of all of these but QUDT, varda also knows the terms. `varda check` says so when
you name one that isn't there ([`V912`](reference/rules.md#v912)):

```
WARN  V912  tables/depot.yaml:12 latitude
      geo:lat: GeoSPARQL (http://www.opengis.net/ont/geosparql#) has no lat; if it is from another vocabulary, say which address geo stands for under prefixes: in varda.yaml
```

schema.org and OWL-Time still get new terms. In those two, `varda check` only
reports a name that looks like one it knows, such as `schema:latitood`.

## Have terms proposed

Most meanings follow from a model's names and joins. `varda bind suggest` works
them out, for every table and column without one, and says why:

```console
$ varda bind suggest my-mart
Carrier: means: acmeo:Carrier  "Carrier" (acmeo:Carrier)
    its name is the class's: carrier
Carrier.scac: means: dcterms:identifier  "Identifier" (dcterms:identifier)
    the table's natural key: what identifies a row
Shipment.carrier_key: means: acmeo:hasCarrier  "has carrier" (acmeo:hasCarrier)
    joins Carrier, whose rows are Carrier (proposed above); has carrier goes from Shipment to Carrier; it is still a draft in the ontology
Shipment.total_gross_weight_kg: means: {close: acmeo:grossWeight}  "gross weight" (acmeo:grossWeight)
    its name has the property's, gross weight, and more: total

nothing found for ShipmentUnit.shipping_unit_type_key, ShipmentUnit.unit_sequence

write them with --apply, or the ones you choose with --accept TABLE[.COLUMN], or take them over in `varda edit`
```

What it looks at:

- **A referenced dimension** whose rows are a class: the relation from this
  table's class to that one. When two fit, as *has shipper* and *has consignee*
  both lead to a party, the one with the role's name.
- **Names**, read as words, without a unit at the end. That is a common one such
  as `kg`, or the column's own
  [UCUM code](concepts.md#a-unit-that-programs-can-read). A name with more in it,
  as *total* gross weight, is close. A column gets a property first, and
  otherwise a term. So a vocabulary that is only a list of terms works too:
  `gross_weight_kg` is the term *Gross weight*, and `duration` in the table
  `Shipment` is *Shipment duration*. A yes or no is never close to a term:
  `is_customer` isn't a customer.
- **Titles and other names**, where the name itself says nothing. `wdg_tns` with
  `title: Winding tension` is found by its title.
- **What every table has**: its natural key is the identifier
  (`dcterms:identifier`), a `…_name` the label (`rdfs:label`), and a
  `…_description` the description (`dcterms:description`). A key of several
  columns gets no identifier, because none of them identifies a row by itself.
- **Code lists** whose values are the codes of one term's narrower terms.

Retired terms are never proposed. A draft is, and the reason says so. A name
that fits two things equally is left for you.

If a name of yours isn't found, there are two places to add it. When everybody
calls the thing so, make it a synonym of the term in the vocabulary. When only
your table does, write [`also_called:`](reference/fields.md) there. Varda has no
list of words to ignore: *settings* of a machine are not a machine, and the
references of that table would get the relations of one.

Nothing is written until you say so. `--apply` writes every proposal, and
`--accept Shipment.carrier_key` (once for each) the ones you name. The form
shows the same proposals beside the field.

## Get an answer to a request

A request goes to the vocabulary with the manifest, under the name of its table
or column. Whoever keeps the vocabulary answers with a term, or says why there
will be none. The next digest you pull has the answers:

```console
$ varda bind pull acme 1.5.0
pinned acme 1.5.0 (was 1.4.0)
  1 added, 0 changed, 0 retired, 0 removed

answers to what these files ask for:
  Party.country_code: no: Use the ISO country codes.
  InventorySnapshot.quantity_on_hand: "Quantity on hand" (acme:quantity-on-hand)
```

Take a term over with one command. It writes `means: acme:quantity-on-hand` in
place of `wanted`:

```console
$ varda bind suggest --accept InventorySnapshot.quantity_on_hand
```

In `varda edit`, *Use it* beside the field does the same. After a no, name
another term, or say why it means nothing with `nothing:`. Until then
`varda check` reminds you of either answer, and the site shows it with the
request. Neither stops a run.

An answer is to the words of your request. If you change them, it is a new
request. The digest needs termloom 0.14 or later.

## Work beside the vocabulary's editor

When you keep the tables and the vocabulary on one computer, run both editors:
`varda edit` here, and [termloom](https://mluttikh.github.io/termloom/)'s
`termloom edit` in the vocabulary's project. They find each other, without any
settings:

- **Start this term** beside a column that wants one opens a new term in the
  vocabulary, with its name and definition filled in. It works before you
  publish the request.
- Once the term is saved there, the column offers it here, with *Use it
  already*. The search finds every term that is newer than your release too,
  marked as such.
- **Open the term** beside a meaning opens it in the vocabulary's editor. There,
  each term links back to the columns that use it.

What you pinned remains what counts. A term that is newer than your release is
still an error for `varda check`, until the vocabulary is released and you
[move to that release](#move-to-a-new-release).

varda looks for the editor at termloom's usual address,
`http://127.0.0.1:8001/`. For another address, or to stop looking, write a file
`varda.local.yaml` beside `varda.yaml`. It is for your computer only, so keep
it out of Git; a new project's `.gitignore` has it:

```yaml title="varda.local.yaml"
vocabulary:
  acme: http://127.0.0.1:9001/
  finance: false
```

### On the websites

With [the editor on your site](publishing.md#let-people-propose-changes-on-the-site),
*Start this term* and *Open the term* are there too. They go to the editor on
the vocabulary's website, once you pinned a release that says it has one
(`links` in the digest, since termloom 0.14). `bindings.json` says the same of
your site, so the vocabulary's editor opens a table or column in yours. In
`varda edit`, an editor that runs on your computer goes before the one on the
website.

Another tool can join in: `varda edit` serves `bindings.json` as the files are
now, and the `Link-Template` header
([RFC 9652](https://www.rfc-editor.org/rfc/rfc9652)) of the answer says how to
open a table or column. termloom describes
[what an editor of a vocabulary serves](https://mluttikh.github.io/termloom/guides/engineers/data/#work-beside-the-datas-editor).

## Code lists

A column that holds a code (`ROAD`, `RAIL`, `SEA`) holds one of a list somebody
decided. A code list is a file in `codes/`, and a column uses it as its type:

```yaml
codes: TransportModeCode
description: The means by which a shipment is moved from one place to another.
means: acme:transport-mode
values:
  AIR: {title: Air transport, means: acme:air-transport}
  RAIL: {title: Rail transport, means: acme:rail-transport}
  ROAD: {title: Road transport, means: acme:road-transport}
  SEA: {title: Sea transport, means: acme:sea-transport}
```

```yaml
attributes:
  transport_mode_code: TransportModeCode
```

The SQL then holds the column to the list with a `CHECK`, or with an enum type
of its own under `--enums native`. The SQLAlchemy module has a Python enum for
it.

When the codes are decided in the vocabulary, each term carries its code as a
`skos:notation`, and nobody has to copy them:

```console
$ varda bind enums acme:transport-mode
TransportModeCode: + AIR Air transport
TransportModeCode: + RAIL Rail transport
TransportModeCode: + ROAD Road transport
TransportModeCode: + SEA Sea transport

wrote codes/transport_mode_code.yaml
use it as the type of a column: `type: TransportModeCode`
```

What goes into the list:

- **Every term below the term, at any depth.** A list of warehouse kinds also
  holds the kinds of a kind.
- **Or the members of a group.** Name a group of terms (`skos:Collection`)
  instead, and the list is the codes of its members, in the group's order if it
  has one.
- **Drafts too.** A term without a code is skipped.
- **No retired terms.** The digest still has them, so you can always find what
  replaced one.
- **One code system per list.** When the terms have codes in several systems,
  your own and a customs authority's for example, choose one with `--system`.
  For the codes in the other system, make a second list of the same term:
  `varda bind enums acme:transport-mode --system acme:customs --name CustomsMode`.

`--name` gives the list another name than the term's.

`varda bind enums` without a term brings every list that `means:` a term up to
date. It adds the codes that are missing and takes away those whose term is
retired. It leaves the names you gave them, and says where they differ from the
vocabulary's. It also leaves a code the vocabulary doesn't know. `varda check` says when a list and the vocabulary disagree
([`V908`](reference/rules.md#v908)). If the vocabulary has no codes for the
term, the list is all yours.

## Check the meanings

With a digest pinned, `varda check` holds every meaning to it:

| Rule | | Reports |
| --- | --- | --- |
| [V901](reference/rules.md#v901) | error | A term the vocabulary doesn't have, with a guess at what was meant |
| [V902](reference/rules.md#v902) | error | The wrong kind of thing, such as a term on a table |
| [V903](reference/rules.md#v903) | warning | A property that belongs to another kind of thing than the table's rows, or than what a number that determines the column stands for |
| [V904](reference/rules.md#v904) | warning | A referenced dimension that means no relation, or one that leads to something else |
| [V905](reference/rules.md#v905) | error | A referenced dimension that means a value its natural key doesn't hold |
| [V906](reference/rules.md#v906) | error | A column that means a relation, or a property with another kind of value |
| [V907](reference/rules.md#v907) | error | A retired term, with what replaced it |
| [V908](reference/rules.md#v908) | warning | A code list that disagrees with the vocabulary |
| [V910](reference/rules.md#v910) | info | A term that is still a draft |
| [V911](reference/rules.md#v911) | info | A request that the vocabulary has answered |
| [V912](reference/rules.md#v912) | warning | A term that a standard vocabulary doesn't have |
| [V913](reference/rules.md#v913) | error | A table that means a relation, where the row's key doesn't name both ends |

## Move to a new release

```console
$ varda bind pull acme 1.5.0
pinned acme 1.5.0 (was 1.4.0)
  2 added, 1 changed, 2 retired (1 renamed), 0 removed

what changed for these files:
  tables/transport/shipment.yaml:23 tracking_number.means: acmeo:trackingNumber was renamed to acmeo:trackingCode
  tables/transport/shipment.yaml:40 total_gross_weight_kg.means: acmeo:grossWeight has a new definition

code lists:
  TransportModeCode: + BARGE Barge
  TransportModeCode: - SEA, as acme:sea-transport is deprecated
```

The pull changes the digest, the setting and the code lists that were up to date
together, so the upgrade is one change to review. It doesn't touch the tables. A
code list that differed already is left as it was, until you run
`varda bind enums`.

A code that had the name of its term gets the new name when the term does. A name
you chose yourself stays.

When a code goes from a list, rows that were loaded before can still hold it. The
pull says so, and the binding assertions find them.

A release doesn't change once it is out. If you pull a digest that says 1.5.0
while another 1.5.0 is pinned, varda stops and changes nothing. That happens with
a digest you made from the vocabulary's own files after its release. To try that
one, add `--replace`, and pull the release again when you are done, also with
`--replace`.

A renamed term means the same as before, so its new name can be written for you:

```console
$ varda bind fix my-mart
tables/transport/shipment.yaml:23 tracking_number.means: acmeo:trackingNumber -> acmeo:trackingCode (renamed)

wrote tables/transport/shipment.yaml
```

A deprecated term with one replacement may not mean quite the same, so `fix`
only writes that one with `--replaced`. A term with several replacements, or
none, is listed and left for you to decide. `--dry-run` writes nothing and exits
`1` when there is something to write, so a CI step can say that a fix is due.

Run `pull` and `enums` in the project's folder, or name it with `--model`. A
vocabulary that comes from a
[shared project](table-files.md#sharing-conformed-dimensions) is pulled in that
project, for everybody at once.

## Publish what the model means

`varda generate` writes `bindings.json`, a manifest of what each table and
column holds and means, under its name in the database:

```json
{
  "name": "mart.fct_shipment",
  "model": "Shipment",
  "role": "fact",
  "grain": ["shipment_number"],
  "grain_statement": "one row per shipment",
  "is": "https://example.org/acme/def/ontology/Shipment",
  "columns": [
    {"name": "shipper_key", "type": "integer", "required": true,
     "role": "foreign_key", "joins": "mart.dim_party", "on": "party_key",
     "is": "https://example.org/acme/def/ontology/hasShipper"},
    {"name": "total_gross_weight_kg", "type": "decimal", "required": true,
     "role": "measure", "unit": "kg", "unit_code": "kg",
     "additivity": "additive",
     "about": [{"iri": "https://example.org/acme/def/ontology/grossWeight",
                "match": "close"}]}
  ]
}
```

It also lists the digests the meanings were checked against, each code list with
the term, title and description of each code, and under `wanted` every table and
column that asks for a term, with the text of the request. In termloom's Review
room, *Start a term…* takes that text as the first draft of the definition.

IRIs are written in full. The file holds no data values, only codes. Its format
is `binding-manifest/1`, which termloom reads to show, on each term's page,
where data uses it.

The file is also JSON-LD: its `@context` says what each field is in RDF, in the
words of CSVW, R2RML, SKOS and Dublin Core. An RDF tool can load it together
with the vocabulary's digest and ask which columns hold which term.
[termloom's documentation](https://mluttikh.github.io/termloom/guides/engineers/data/#both-files-as-rdf)
has an example.

The source is named after `name`, `title` and `version` in `varda.yaml`. To name
it otherwise:

```yaml
generators:
  bindings:
    source: logistics-mart
    version: 2.3.0
    repository: https://github.com/acme/logistics-mart
```

### Link to your site

Say in `varda.yaml` where you publish the site that `varda site` writes:

```yaml
site: https://data.example.org/logistics/
```

The manifest then has that address, and the page of every table and column on
it. termloom uses them on its own website: a term's page links to the tables
that hold it, on your site. Your site already links each table to its terms, so
people can go both ways. Both sites also have a switch between *Vocabulary* and
*Data* in the same place, and the same frame around each page, so they read as
one. Yours goes to the site of the vocabulary you pin. If you pin several, it
goes to a page with every term your tables use.

The manifest also says who answers for a table. It takes that from the field
`ownership.owner`, if your project has [one](table-files.md#your-own-metadata).
To take it from another field, name that field:

```yaml
generators:
  bindings:
    owner: contact.team
```

Your site shows the vocabulary beside the tables:

- **Point at a term**, or move to it with the keyboard, to see its status, its
  module and its definition. A term that is no longer in use says what to use
  instead.
- **Search finds the terms the model uses**, by all their names, and leads to
  the vocabulary's website. A table is found by the other names of what it
  means too: *consignment* finds the table of shipments.

All of it comes from the pinned digest, so the site needs no connection to the
vocabulary's website and opens from a folder.

Where a foreign key means a relationship of the vocabulary, your site says how
many each side has: "Many-to-one: exactly one Shipper per Shipment; any number
of Shipments per Shipper". The words come from the digest, so they are the same
on both sites. Digests made by termloom 0.13 and older don't have them; the site
then leaves them out.

[Publish the site](publishing.md) shows how to put the site and the manifest on
GitHub Pages together.

## Comment the database

`varda generate` also writes `sql/comments.sql`, which sets a comment on every
table and column from the same meanings. Every SQL tool shows them beside the
column, and an agent reads them from the catalog before it writes a query:

```sql
COMMENT ON COLUMN "mart"."fct_shipment"."total_gross_weight_kg" IS 'The gross
weight of all the shipment''s units together. Close to: gross weight
(acmeo:grossWeight). Unit: kg.';
```

A comment says, in this order:

1. the model's description;
2. the term it means, with its name and definition;
3. the terms it is close or related to;
4. its codes and what each one means (up to 30);
5. its unit, and what it must not be summed across;
6. for a foreign key, the table and column it joins.

Run the file after `mart.sql`, and again on every release: it changes when the
vocabulary does, while the tables don't. On PostgreSQL, DuckDB and Snowflake it
is `COMMENT ON`. On SQL Server it sets the `MS_Description` extended property,
replacing any already set, and cuts a description at 3,750 characters.

[`python/mart.py`](sqlalchemy-info.md#the-comment) has the same comments. If you
create or migrate the tables with SQLAlchemy or Alembic, they are set already,
and you don't need this file.

### Keep the comments you have

You may have a database with comments of your own, and want a new one to be the
same. Then set this in `varda.yaml`:

```yaml
options:
  comments: description
```

Each comment is then the `description:` only, exactly as written, without even a
full stop added. A table or column without one gets no comment. It counts for
`comments.sql`, for `python/mart.py` and for the queries that compare a database
with them, so the three always agree.

Who reads only the database's catalog, such as an agent, then no longer sees the
unit, the codes and what must not be summed. They are still in `bindings.json`,
in `info` of the SQLAlchemy module and in `varda mcp`. So leave it at `full`, the
default, unless the comments have to stay the same.

`comments.sql` never clears a comment. If a database already has the full ones,
a column without a description keeps its comment until you clear it. Alembic does
clear it.

A sentence that is wrong, such as *Do not sum* at an index, comes from the table
file, where the column is a measure with `additivity: non_additive`. Correct it
there, because the website and `varda mcp` say it too: an index belongs under
`degenerate_dimensions:`.

Definitions are in the vocabulary's main language. `language: nl` under
`vocabulary:` takes another.

Because the text comes from the pinned digest, pulling a release that rewords a
definition changes `comments.sql` and `python/mart.py`, and `varda verify` fails
until you generate them again.

## Read the mart as RDF

Tools that work with RDF can read your tables as things of the vocabulary, and
answer questions in its words. How a row becomes such a thing is written in
R2RML, a standard of the W3C, and `varda generate` writes it from the meanings
you already gave.

It needs one thing no other file does: an address for each row. Say in
`varda.yaml` where the addresses start:

```yaml
generators:
  r2rml: {rows: https://data.example.org/id/}
```

An address is that, the table's name and the row's natural key, as in
`https://data.example.org/id/carrier/ACMR`. A fact has the columns of its
grain: `…/id/shipment-unit/S-26-000417/2`. Never a surrogate key, because a
reload may number the rows anew. Choose the start with care: other systems will
keep these addresses, so changing it later, or renaming a table, breaks them.
Nothing has to answer at an address, but it is best to use a domain you own.

`varda generate` then also writes `rdf/mart.r2rml.ttl`:

```turtle
<#Carrier> a rr:TriplesMap ;
  rr:logicalTable [ rr:sqlQuery """
    SELECT
      t."scac" AS "scac",
      t."carrier_name" AS "carrier_name"
    FROM "mart"."dim_carrier" t
  """ ] ;
  rr:subjectMap [ rr:template "https://example.org/acme/id/carrier/{\"scac\"}" ; rr:class acmeo:Carrier ] ;
  rr:predicateObjectMap [
    rr:predicate dcterms:identifier ;
    rr:objectMap [ rr:column "\"scac\"" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate rdfs:label ;
    rr:objectMap [ rr:column "\"carrier_name\"" ]
  ] .
```

**Only what you said exactly is in it.** A table is, when `means:` names a kind
of thing or [a relation](#a-table-whose-rows-are-links), and a column when it
names a property or a relation. What is only
`close:` or `related:` to a term, asks for one or means none is left out. A
comment in the file says what is left out, and why:

```turtle
# Left out:
# - direction: its codes mean terms, and no property says how a row has one;
#   dcterms:type could
# - unit_count: it is only related to acmeo:containsUnit
# - total_gross_weight_kg: it is only close to acmeo:grossWeight
```

- **A foreign key** becomes its relation, to the address of the row it joins.
  Where it means a property with a value, as `shipped on` has a date, it is the
  natural key of that row.
- **A table whose rows are links** makes no things of its own. Each row is one
  statement, such as *disruption 4711 affects station Utrecht Centraal*.
- **A [number of a thing without a table](#a-number-of-a-thing-without-a-table)**
  becomes its relation, to a thing with the properties that the number determines.
- **A column of codes** becomes the term each code means, if the column says by
  which property. `dcterms:type` says that a row is of that kind:

    ```yaml
    transport_mode_code: {type: TransportModeCode, means: dcterms:type}
    ```

- **A type 2 dimension** has several rows for one thing. The last version
  describes it, and facts of every version lead to it.
- **A [shared dimension](table-files.md#sharing-conformed-dimensions)** has the
  addresses its own project gives, so a party is one party in every mart.
- **A unit** is not in it. RDF gets the number, and the property's definition in
  the vocabulary has to say what it is measured in.

Everything the mapping names is in the output, personal data too: a party's name
has a property, so it becomes a statement. Decide who may see the result as you
do for the tables.

### Ask a question

Varda writes the mapping and doesn't run it. An engine does, such as
[Morph-KGC](https://morph-kgc.readthedocs.io/), which varda's own tests use, on
DuckDB. Tell it where the mapping and the database are, in `rows.ini`:

```ini
[CONFIGURATION]
output_file: rows.nt
number_of_processes: 1

[mart]
mappings: out/rdf/mart.r2rml.ttl
db_url: duckdb:///acme.duckdb
```

```console
$ uvx --python 3.12 --with duckdb-engine "morph-kgc[sqlite]" rows.ini
```

DuckDB lets one process at a time open a file, so the engine gets one; with
another database it can have more. And don't name a DuckDB file after the
schema: in `mart.duckdb`, DuckDB can't tell the schema `mart` from the database
`mart`, and refuses the query.

Load `rows.nt` together with the vocabulary, which termloom publishes as Turtle
under `downloads/` on its site. This asks how many shipments there are per kind
of transport, by the vocabulary's Dutch names, which no table has:

```sparql
PREFIX acmeo: <https://example.org/acme/def/ontology/>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>

SELECT ?mode (COUNT(?shipment) AS ?shipments) WHERE {
  ?shipment a acmeo:Shipment ;
    acmeo:usesTransportMode / dcterms:type / skos:prefLabel ?mode .
  FILTER (lang(?mode) = "nl")
} GROUP BY ?mode
```

### Check the rows against the vocabulary's rules

The vocabulary's rules, its SHACL shapes, can now check real rows: a tracking
number that has the wrong form, a shipment without one. With
[pySHACL](https://github.com/RDFLib/pySHACL), put the vocabulary and the rows in
one graph first:

```python
import pyshacl
import rdflib

data = rdflib.Graph()
data.parse("rows.nt").parse("acme.ttl")
shapes = rdflib.Graph().parse("acme-shapes.ttl")
conforms, _, report = pyshacl.validate(data, shacl_graph=shapes)
print(report)
```

Don't give it the vocabulary as `ont_graph`. pySHACL 0.40 then copies what each
individual in it leads to, ten steps deep, and in a vocabulary whose terms
refer to each other that takes minutes or more.

## Find where the data lags behind

Two things in the database don't change when the vocabulary does:

- **The rows.** When a term is retired, its code leaves the code list, but the
  rows already loaded still hold it.
- **The comments**, until your pipeline applies the new `comments.sql`.

`sql/binding_assertions.sql` finds both. Like `assertions.sql`, each query
returns nothing when all is well. Run it after a load and after applying the
comments. In DuckDB a table of the model can also be a view, such as one over
Parquet files:

```sql
-- dim_transport_mode: transport_mode_code holds a retired code
--   SEA: "Sea transport" (acme:sea-transport), deprecated; use "Road transport" (acme:road-transport)
SELECT "transport_mode_code", count(*) AS "row_count"
FROM "mart"."dim_transport_mode"
WHERE "transport_mode_code" IN (
      'SEA')
GROUP BY "transport_mode_code";
```

The comment above each query says what replaces each code, so you can write the
migration from the file.

Under `--enums native` the column is compared as text, because the type in the
database may still hold the code while the model's list doesn't. The type itself
must then be rebuilt to drop the code, which is why a list the vocabulary
changes is easiest to follow under the default, `check`.

The other two queries compare the database's own catalog with the comments
`comments.sql` sets, and return each table and column whose comment is missing
or different.
