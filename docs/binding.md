# Binding to an ontology

Binding a model says what its tables and columns mean in an ontology: each
table names the class of thing a row is, each column the property or term it
holds. LinkML already has the fields for that (`class_uri`, `slot_uri`, the
graded mappings, an enum's `enum_uri` and each value's `meaning`), so Varda
adds two things: code lists taken from the ontology, and a way to say why
something isn't bound.

A column that holds a code (`ROAD`, `RAIL`, `SEA`) holds one of a list somebody
decided. When that list is decided in an ontology, the codes belong there too.
Each term carries its code as a `skos:notation`, and the list a column may
hold is the codes of the terms below one term, or of the members of a group of
terms. Varda reads that list from the
ontology and writes it into the model as a LinkML enum. From there it is an
ordinary column type: a `CHECK` in the DDL, a `CheckConstraint` in the
SQLAlchemy module, and a query in `sql/assertions.sql` where the database
doesn't check it.

## Pin the ontology's digest

Varda doesn't read the ontology's Turtle or its website. It reads a *digest*:
one JSON file per release, in the
[`ontology-digest/1`](https://mluttikh.github.io/termloom/reference/ontology-digest/)
format, that lists every term with its kind, names, status, replacement and
codes. [termloom](https://mluttikh.github.io/termloom/) attaches one to every
release. Say where the releases are, and pull one:

```toml
[bind]
releases = { acme = "github:acme/ontology" }
```

```console
$ varda bind pull acme 1.4.0
pinned acme 1.4.0 as meaning/acme-1.4.0.digest.json
```

That copies the digest into `meaning/` and names it in `varda.toml`:

```toml
[bind]
ontologies = { acme = "meaning/acme-1.4.0.digest.json" }
releases = { acme = "github:acme/ontology" }
```

`github:OWNER/REPO` stands for termloom's release files on GitHub
(`https://github.com/OWNER/REPO/releases/download/v{version}/acme-{version}-digest.json`,
where `acme` is the name you pull). For releases published anywhere else,
write the address with `{version}` in it. `pull` also takes a file or a URL
instead of a version.

The file is pinned rather than fetched, so a check gives the same answer
offline and on every machine. A new release of the ontology then arrives as
a diff that somebody reviews, not as a build that went red overnight.

## Write the code lists

Name the term whose narrower terms are the list:

```console
$ varda bind enums acme:transport-mode
added TransportModeCode to [bind.enums] in varda.toml
TransportModeCode: 4 codes below acme:transport-mode (AIR, RAIL, ROAD, SEA)

wrote codes.yaml (1 code list)
import it from the model, as in `imports: [codes]`, and use each list as a column's range
```

That adds a line to `varda.toml`:

```toml
[bind.enums]
TransportModeCode = "acme:transport-mode"
```

It also writes every list that table names into `codes.yaml`:

```yaml
enums:
  TransportModeCode:
    title: Transport mode
    description: The means by which a shipment is moved from one place to another.
    enum_uri: acme:transport-mode
    # From acme 1.4.0, in code system acme:transport-codes.
    permissible_values:
      AIR:
        title: Air transport
        description: Moving shipments by aircraft.
        meaning: acme:air-transport
      ...
```

The model imports the file and ranges a column on the enum:

```yaml
imports:
  - linkml:types
  - codes
classes:
  FctShipment:
    attributes:
      transport_mode:
        range: TransportModeCode
        annotations:
          varda:role: DEGENERATE_DIMENSION
```

What goes into a list:

- **Every term below the term, at any depth**, not only the next level. A
  list of warehouse kinds also holds the kinds of a kind.
- **Drafts are included.** A term without a code is skipped. Whether it should
  have one is for the ontology's own checks to say.
- **A deprecated or withdrawn term is left out**, and the command says so
  (`left out XD: acme:cross-dock is deprecated`). It stays in the digest, so
  you can always find what replaced it.
- **One code system per list.** When the terms carry codes in several systems
  (your own and a customs authority's, say), choose one:
  `varda bind enums acme:transport-mode --system acme:customs-codes`, or in the
  file, `TransportModeCode = { term = "acme:transport-mode", system = "acme:customs-codes" }`.

### From a group of terms

A list that isn't a branch of the hierarchy, such as the load carriers a
warehouse system offers or the steps of a process, can be a *group of terms*
in the ontology (`skos:Collection`, as termloom keeps them). Name the group
instead of a term:

```console
$ varda bind enums acme:load-carriers
added LoadCarriersCode to [bind.enums] in varda.toml
LoadCarriersCode: 3 codes in acme:load-carriers (CTR, EUR, PLT)
```

The list is the codes of the group's members. A group inside it adds its own
members in its place. When the group's order matters (`skos:OrderedCollection`,
"ordered" in the digest), the codes keep that order; otherwise they are sorted.
Retired members are left out and named, as for a term. The enum's `enum_uri` is
the group, and `varda check` holds a hand-written list to the group's members
in the same way. This needs a digest with `groups`, which termloom writes from
0.8 on.

The command refuses a term that gives no list: a class rather than a term, a
retired term (it names the replacement), a term with no coded terms below it,
or one code given to two terms. In each case nothing is written.

The enum's name comes from the term's name, so "Transport mode" gives
`TransportModeCode`. Use `--name` to choose another. To change where the file
goes, set `codes = "model/codes.yaml"` under `[bind]`; the path is relative to
`varda.toml`.

## Say what isn't bound

A table is bound when it says what each of its rows is: a `class_uri`, or an
exact, close or related mapping to a term. A column is bound when it says
what it holds: a `slot_uri`, a mapping, or a code list whose codes mean
terms. Some things mean nothing in the ontology, and that's fine once the
model says so with `varda:unbound`:

| | |
| --- | --- |
| `TECHNICAL` | It's there for the machinery: load metadata, a sequence number, a calendar. |
| `PENDING` | It should mean something the ontology doesn't have yet. Its description says what, as a request to the stewards. |
| `EXTERNAL` | It means something defined outside the ontologies you've pinned, such as a source system's own field. |
| `OUT_OF_SCOPE` | The ontology deliberately doesn't cover it. |

```yaml
DimCalendar:
  annotations:
    varda:role: DIMENSION
    varda:unbound: TECHNICAL      # covers its columns too
FctShipment:
  class_uri: acmeo:Shipment
  attributes:
    load_batch:
      annotations:
        varda:role: DEGENERATE_DIMENSION
        varda:unbound: TECHNICAL
```

Rule V909 asks for one or the other, as a warning (an error under
`--strict`). How far it reaches is set under `[bind]`:

```toml
[bind]
require = "columns"   # off | tables | columns; tables by default
```

- **`tables`**, the default, asks every table. Binding starts table by table,
  so a first `[bind]` table isn't met with a finding on every column.
- **`columns`** asks every column as well. Surrogate keys, durable keys and
  versioning columns are a star's machinery and are never asked, and a table's
  reason covers its columns.
- **`off`** asks nothing.

A model without a `[bind]` table isn't asked at all. A table or column that is
bound *and* marked `varda:unbound` is reported at either level, because one of
the two is out of date.

## Have bindings proposed

Most of a model's bindings follow from its names and its joins. `varda bind
suggest` works them out from the pinned digests, for every table and column
that binds nothing and gives no reason not to, and says why for each:

```console
$ varda bind suggest model.yaml
DimCarrier: class_uri acmeo:Carrier  "Carrier" (acmeo:Carrier)
    its name is the class's: carrier
DimCarrier.scac: slot_uri dcterms:identifier  "Identifier" (dcterms:identifier)
    the table's natural key: what identifies a row
FctShipment.carrier_key: slot_uri acmeo:hasCarrier  "has carrier" (acmeo:hasCarrier)
    joins DimCarrier, whose rows are Carrier (proposed above); has carrier goes from Shipment to Carrier
FctShipment.total_gross_weight_kg: close_mappings acmeo:grossWeight  "gross weight" (acmeo:grossWeight)
    its name has the property's, gross weight, and more: total
FctInventorySnapshot: close_mappings acme:inventory  "Inventory" (acme:inventory)
    its name has the term's, inventory, and more: snapshot

code lists, to write from the ontology:
  TransportModeCode (DimTransportMode.transport_mode_code): its values (AIR, RAIL, ROAD, SEA) are codes of the terms below "Transport mode" (acme:transport-mode)
    varda bind enums acme:transport-mode --name TransportModeCode

nothing found for 2 tables or columns: FctShipmentUnit, DimParty.country_code

write them with --apply, or the ones you choose with --accept TABLE[.COLUMN]
```

What it looks for:

- **A foreign key** that joins a table whose rows are a class: the
  relationship from this table's class to that one, by its domain and range.
  When two fit, as *has shipper* and *has consignee* both join parties, the
  one whose name is the column's.
- **Names**, read as words, without a table's `Dim` or `Fct`, a key's `_key`
  or a unit at the end. A table named as a class is that class (`class_uri`);
  one named as a term, one of its synonyms or one of its search-only names
  (misspellings and other words people search with: `searchNames` in
  termloom's digests from 0.5 on) is about that term (`exact_mappings`); a `… type` table lists the kinds of a term. A column
  named as a property holds it (`slot_uri`), if its kind of value fits; when
  the property's domain is another class, the match is close. A name with
  more in it, as *total* gross weight or inventory *snapshot*, is a close
  match (`close_mappings`); *shipment* in *shipment unit* is not, because
  the table is about units.
- **What every table has**: its natural key is the identifier
  (`dcterms:identifier`), a `…_name` the label (`rdfs:label`), a
  `…_description` the description (`dcterms:description`), when the digest
  holds them or `[bind] standard` names their vocabulary.
- **Code lists**: an enum whose values are the codes of the terms below one
  term is that term's code list. `bind suggest` prints the `varda bind enums`
  command that writes it from the ontology, in place of the model's own.

Retired entities are never proposed. A draft is, and the reason says so;
an approved entity that fits as well comes first. A name that fits two
things equally is left for you.

Nothing is written until you say so. `--apply` writes every proposal,
`--accept FctShipment.carrier_key` (once for each) the ones you name. Each
is one line, `slot_uri: acmeo:hasCarrier`, under the element's title and
description, so your comments and layout stay; one the file holds in
another form, such as an inline `{range: …}`, or in another file, is
listed for you to add by hand. Then `varda check` holds the new bindings to
the digest like any other.

## Check the bindings

With a digest pinned, `varda check` holds every binding to it. It checks a
table's `class_uri`, a column's `slot_uri`, the mappings of both, and the code
lists columns hold. The IRIs are read as the model wrote them:

| Rule | | Reports |
| --- | --- | --- |
| V901 | error | An IRI that no pinned digest has, with a guess from its name: `acmeo:trackingNumbr` gets "did you mean "tracking number" (acmeo:trackingNumber)?" Also a prefix the model never declared. |
| V902 | error | The wrong kind of thing: a term as a `class_uri` (the message names the class that models it), a class as a `slot_uri`, a code meaning something that isn't a term. |
| V903 | warning | A property whose domain doesn't include the table's class, counting the classes above it. |
| V904 | warning | A foreign key bound to something other than an object property, or to one whose range doesn't hold the referenced table's rows. A range narrower than the table is fine: a dimension of every party can play the shipper. |
| V905 | error | A foreign key bound to a datatype property (a date key bound to `acmeo:shipDate`) when the referenced table's one natural key doesn't hold that kind of value. |
| V906 | error | A column of values bound to an object property (unless it holds codes, which name things), or to a datatype property of another kind of value. |
| V907 | error | A binding to a deprecated or withdrawn term, naming what replaced it and why. A renamed one says that the new IRI means the same. |
| V908 | warning | A code list that disagrees with the ontology: a code whose meaning isn't below the list's term (or in its group), a code that isn't its term's code, a code meaning nothing, a coded term with no value. |
| V909 | warning | A table or column bound to nothing that doesn't say why (see above). |
| V910 | info | A binding to a term still in draft. |

The binding rules (V909 aside) only run when `[bind]` pins a digest.

A termloom digest also carries the standard properties data binds to most:
`rdfs:label` and `rdfs:comment`, the SKOS labels, `skos:definition` and
`skos:notation`, and `dcterms:identifier`, `title`, `description`, `created`
and `modified`. It marks them `external`. A column bound to one of them is
checked and described like any other binding, and `comments.sql` gives its
name and definition.

For a vocabulary the digest doesn't carry, such as QUDT's units, name it
under `standard`, by prefix or namespace IRI, and its IRIs are accepted as
they are:

```toml
[bind]
standard = ["qudt", "unit"]
```

Varda knows the common prefixes (rdf, rdfs, owl, xsd, skos, dcterms, dc,
schema, foaf, prov, dcat, time, geo, qudt, unit, quantitykind). Any other is
read from a pinned digest's prefixes, or written as its namespace IRI.

## Move to a new release

```console
$ varda bind pull acme 1.5.0 --model model.yaml
pinned acme 1.5.0 as meaning/acme-1.5.0.digest.json (was 1.4.0)
removed meaning/acme-1.4.0.digest.json
  2 added, 1 changed, 2 retired (1 renamed), 0 removed

code lists:
  TransportModeCode: + PIPE; - SEA
wrote codes.yaml

what changed for model.yaml:
  FctShipment.shipment_number: slot_uri acmeo:trackingNumber was renamed to acmeo:trackingCode
  FctShipment.weight: slot_uri acmeo:grossWeight has a new definition

run `varda check model.yaml` to see what the model has to change
```

The pull changes the digest, `varda.toml` and the code lists together, so the
upgrade is one diff to review. It doesn't change the model. `varda check`
then holds the model to the new release: the renamed property is now V907,
which says what to write instead.

If a code list's own term was retired, the pull still pins the digest but
leaves `codes.yaml` as it was, and exits `1`: choosing the list's new term is
yours to do, unless it was renamed (below).

### Follow the renames

A renamed term means the same as before, so the new IRI can be written for
you:

```console
$ varda bind fix model.yaml
FctShipment.shipment_number: slot_uri acmeo:consignmentNumber -> acmeo:trackingNumber (renamed)

left as they are:
  DimShipper.code: slot_uri acmeo:shipperCode is withdrawn; use acmeo:hasShipper (run with --replaced to write it)

wrote model.yaml (1 IRI)

run `varda check model.yaml` to see what is left
```

It changes the model file and the terms in `[bind.enums]`, as text, so
your comments and layout stay; a renamed code list term writes
`codes.yaml` again. A term renamed twice lands on its current name.

A deprecated term with one replacement may not mean quite the same, so
`fix` only writes it when you add `--replaced`. A term with several
replacements, or none, is listed and left for you to decide. So is a
binding written in another file than the model's.

`--dry-run` writes nothing and exits `1` when there is something to
write, so a CI step can say that a fix is due.

## Publish what the model means

`varda generate` writes `bindings.json`, the binding manifest, for every
model. It says what each table and column holds and means, under its name in
the database:

```json
{
  "name": "mart.fct_shipment",
  "model": "FctShipment",
  "role": "fact",
  "grain": ["shipment_number"],
  "grain_statement": "one row per shipment sent",
  "is": "https://example.org/acme/def/ontology/Shipment",
  "columns": [
    {"name": "shipper_key", "type": "integer", "required": true,
     "role": "foreign_key", "joins": "mart.dim_party", "on": "party_key",
     "is": "https://example.org/acme/def/ontology/hasShipper"},
    {"name": "weight", "type": "decimal", "required": false,
     "role": "measure", "unit": "kg", "additivity": "additive",
     "about": [{"iri": "https://example.org/acme/def/ontology/grossWeight",
                "match": "close"}]}
  ]
}
```

It also lists:

- the digests the bindings were checked against;
- each code list, with the term each code means and the code system they're
  in;
- under `wanted`, every table and column marked `varda:unbound: PENDING`,
  with its description, as a request to the ontology's stewards.

IRIs are written in full. The file holds no data values, only codes. Its
format is `binding-manifest/1`, which termloom reads to show, on each term's
page, where data uses it.

The source is named after the LinkML schema's `name`, `title` and `version`.
To name it otherwise, for instance with the version the package is released
under, set it in `varda.toml`:

```toml
[generator.bindings]
source = "logistics-mart"
version = "2.3.0"
repository = "https://github.com/acme/logistics-mart"
```

## Comment the database

`varda generate` also writes `sql/comments.sql`, which sets a comment on
every table and column from the same meanings. Every SQL tool shows them
beside the column, and an agent reads them from the catalog before it
writes a query:

```sql
COMMENT ON COLUMN "mart"."fct_shipment"."mode" IS 'Codes, each a kind of
Transport mode (acme:transport-mode): RAIL = Rail transport; ROAD = Road
transport; SEA = Sea transport.';
COMMENT ON COLUMN "mart"."fct_shipment"."weight" IS 'Close to: gross weight
(acmeo:grossWeight). Unit: kg. Do not sum across date_key; take the last
value.';
```

A comment says, in this order:

1. the model's description;
2. the term the table's rows or the column are, with its name and
   definition;
3. the terms it's about, by mapping grade;
4. its codes and the term each one means (up to 30);
5. its unit, and what it must not be summed across;
6. for a foreign key, the table and column it joins.

A table or column with nothing to say gets no statement.

Run the file after `mart.sql`, and again on every release: it changes
when the ontology does, while the tables don't. On PostgreSQL, DuckDB and
Snowflake it's `COMMENT ON`. On SQL Server it sets the `MS_Description`
extended property, replacing any already set, and cuts a description at
3,750 characters.

Definitions are read in the ontology's main language. To read them in
another, set it under `[bind]`, where every generator that quotes the
ontology reads it:

```toml
[bind]
language = "nl"
```

Because the text comes from the pinned digest, pulling a release that
rewords a definition changes `comments.sql`, and `varda verify` fails until
you regenerate it.

## Find where the data lags behind

Two things in the database don't change when the ontology does:

- **The rows.** When a term is retired, its code leaves the code list at
  the next `varda bind enums`, but the rows already loaded still hold it.
- **The comments**, until your pipeline applies the new `comments.sql`.

`sql/binding_assertions.sql` finds both. Like `assertions.sql`, each query
returns nothing when all is well. Run it after a load and after applying
the comments:

```sql
-- fct_shipment: mode holds a retired code
--   PIPE: "Pipeline transport" (acme:pipeline-transport), deprecated; use "Road transport" (acme:road-transport)
SELECT "mode", count(*) AS "row_count"
FROM "mart"."fct_shipment"
WHERE "mode" IN (
      'PIPE')
GROUP BY "mode";
```

Under `--enums native` the column is compared as text,
`CAST("mode" AS VARCHAR)`: the type in the database may still hold the
code while the model's list doesn't, and PostgreSQL refuses to compare an
enum with a code its type lacks. Under `native` the type itself must be
rebuilt to drop the code, which is why a list the ontology changes is
easiest to follow under the default `check`.

A retired code is one of a retired term below the code list's term, in the
list's code system, or one still in the list whose term was retired since.
The comment above each query says what replaces each code, so you can write
the migration from the file.

The other two queries compare the database's own catalog with the comments
`comments.sql` sets, one for tables and one for columns, and return each
whose comment is missing or different. Each dialect reads its own catalog:
`duckdb_tables()` and `duckdb_columns()` on DuckDB, `obj_description` and
`col_description` on PostgreSQL, `information_schema` on Snowflake, and the
`MS_Description` property on SQL Server.

## Keep them current

`codes.yaml` is generated, so don't edit it. To update it, change
`[bind.enums]` or pin a newer digest, then run `varda bind enums` again with no
arguments. `varda verify` fails while the file differs from what the pinned
digests give, the same way it fails on DDL that was never regenerated:

```console
$ varda verify model.yaml --out out
codes.yaml is not what the pinned digests give; run `varda bind enums` to update it
```

A hand-written enum still works as a column type. It just isn't held to the
ontology.
