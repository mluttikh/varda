# Binding to an ontology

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
