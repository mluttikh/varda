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
hold is the codes of the terms below one term. Varda reads that list from the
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
release. Copy it into the data package and name it in `varda.toml`:

```toml
[bind]
ontologies = { acme = "meaning/acme-1.4.0.digest.json" }
```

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
