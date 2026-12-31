# The SQLAlchemy `info` contract

The `sqlalchemy` generator writes `python/mart.py`, one `sa.Table` per table.
Every table and every column carries an `info` mapping. SQLAlchemy stores it
and never reads it, so this is where the model reaches runtime. A consumer
holding the module can read `SEMI_ADDITIVE` off a column, or the owner of a
table, with no Varda installed.

This page lists every key the module writes. A test holds it to the
generator, so a key the generator writes and this page leaves out, or the
other way round, fails the build. Until 1.0 a key may still change, and
the release that changes one says so.

```python
from mart import metadata

fact = metadata.tables["mart.fct_inventory"]
fact.info["grain"]  # ["date_key", "product_key", "store_key"]
fact.c["quantity_on_hand"].info["semi_additive_over"]  # ["date_key"]
fact.c["product_key"].info["referenced_table"]  # "dim_product"
```

Rules that hold for every key:

- **Absent means unsaid.** A key is written only when the model says
  something for it. A consumer reads `info.get(key)` and treats a missing
  key as "the model makes no claim", never as an error.
- **Names are physical.** A table or column named in a value is named as the
  database knows it, the same name as the `sa.Table` or `sa.Column` you hold.
  The exceptions are `references`, which keeps the table's name in the model, and
  `codes`, which names a class of the module.
- **Values are plain data:** strings, whole numbers, numbers, `True` or
  `False`, lists and mappings with string keys. An enum value is its name as
  a string, such as `"FACT"`. A date in metadata of your own is ISO 8601
  text, such as `"2026-11-30"`.
- **The constraint level changes nothing here except `codes_unenforced`.**
  `--constraints` and `--checks` decide which constraints are declared on
  the `sa.Table`.
  The claims are in `info` whatever the level.

## The comment

`comment` isn't a part of `info`. It is the text that `create_all()` and Alembic
set in the database, and the same as in
[`sql/comments.sql`](binding.md#comment-the-database): the description, what
the table or column means, its codes, its unit, what it must not be summed
across, and what it joins. It is for people and agents to read. A program reads
`info`.

- **It can be the description only**, with
  [`comments: description`](binding.md#keep-the-comments-you-have). Then it is that
  text to the letter, and `info` still has the rest.
- **It changes with the vocabulary.** When a release rewords a definition,
  Alembic finds another comment. Such a migration changes no data.
- **It isn't cut to a length.** `comments.sql` cuts a text for SQL Server at 3,750
  characters, but this module doesn't know which database it is for. Keep the
  description short if your database refuses one.

## On a table

| Key | Value | Written when |
|---|---|---|
| `role` | The table's role, `"FACT"`, `"DIMENSION"` or `"BRIDGE"` | Always, for a valid model |
| `grain` | The columns a row is unique on, as a list | The table has `grain_columns` |
| `unique_keys` | Every combination of columns the table claims is unique, as a list of lists: the grain first, then alternate keys, then the natural and durable keys of a dimension that has none. The primary key is not among them | The table claims any |
| `codes_unenforced` | The columns whose code list the module does not check with a `CheckConstraint` or an enum type | The module declares no `CHECK`, under `--constraints asserted` or `none` or `--checks asserted`, and the table has a coded column stored as text, as `--enums check` stores it |
| `grain_statement` | What one row is, in words | The table has a `grain` |
| `scd` | How the dimension keeps history, `"TYPE_0"`, `"TYPE_1"` or `"TYPE_2"` | The dimension has an `scd_type` |
| `fact_type` | The kind of fact table, `"TRANSACTION"`, `"PERIODIC_SNAPSHOT"`, `"ACCUMULATING_SNAPSHOT"` or `"FACTLESS"` | The fact has a `fact_type` |
| `hierarchies` | The drill paths, as a list of mappings; see [Hierarchies](#hierarchies) | The dimension has `hierarchies` |
| `means` | What each row is or is about, as whole IRIs; see [Meaning](#meaning) | The table has a `means` with a term |
| `extensions` | Your own metadata, and that of each extension; see [Your own metadata](#your-own-metadata) | The table has a value for it |

## On a column

| Key | Value | Written when |
|---|---|---|
| `role` | The column's role, such as `"MEASURE"`, `"ATTRIBUTE"` or `"FOREIGN_KEY"` | Always, for a valid model |
| `references` | The name in the model of the table a foreign key points at, such as `"Product"` | The column is a foreign key |
| `referenced_table` | The physical name of that table, such as `"dim_product"` | The reference resolves to a table with the key it lands on |
| `referenced_column` | The physical name of the key column in that table the join lands on | Same as `referenced_table` |
| `referenced_in` | Where that table is when the module does not hold it: the schema, or the database and schema, such as `"core.main"` | The table is shared and the run was given `--imported-in` |
| `lands_on` | Which key of that table the foreign key holds, `"DURABLE_KEY"` | The reference says `joins_on` |
| `previous_of` | The column this one holds the previous value of | The attribute says `previous_of` |
| `determines` | The columns that are the same in every row with one value of this one, always a list | The dimension or degenerate dimension says `determines` |
| `as_of` | The column whose date decides which version the foreign key leads to, such as `"date_key"` | The dimension says `as_of` |
| `as_of_date` | The date itself: that column, or one of the table it leads to, such as `"dim_month.last_day"` | Same as `as_of` |
| `natural_key` | `True` for a foreign key that is a part of its table's natural key. Match a member on it together with the columns whose `role` is `"NATURAL_KEY"` | The table's natural or alternate key names the dimension |
| `additivity` | How the measure may be aggregated, `"ADDITIVE"`, `"SEMI_ADDITIVE"` or `"NON_ADDITIVE"` | The measure has an `additivity`, or takes the table's default |
| `semi_additive_over` | The columns the measure may not be summed across, always a list | The measure says `not_additive_over` |
| `semi_additive_aggregate` | What to take instead of the sum, `"LAST"`, `"FIRST"`, `"MIN"`, `"MAX"` or `"AVERAGE"` | The measure says `aggregate` |
| `unit` | The unit of measure, as the label a reader would recognize | The column, or its type, has a `unit` |
| `unit_from` | The column that holds the unit of each row, such as `"currency_key"`. Add up or compare only rows with the same one | The column has `unit: {from: …}`; then it has no `unit` |
| `means_from` | The columns that say, together, what this one holds in each row, such as `["name"]`: always a list. Add up or compare only rows with the same ones | The column has `means: {from: …}` |
| `minimum_value` | The lowest value the column may hold, a number | A number column, or its type, has a `minimum` |
| `maximum_value` | The highest value the column may hold, a number | A number column, or its type, has a `maximum` |
| `codes` | The module's enum class holding the column's codes, by name, such as `"TransportMode"` | The column's type is a code list |
| `codes_mean` | The IRI of the term that the codes are kinds of | The column's type is a code list with a `means` |
| `means` | What the column holds, as whole IRIs; see [Meaning](#meaning) | The column has a `means` with a term |
| `extensions` | Your own metadata, and that of each extension; see [Your own metadata](#your-own-metadata) | The column has a value for it |

Without a `ForeignKey`, which `asserted` and `none` do not declare,
`referenced_table` and `referenced_column` are the join:

```python
key = fact.c["product_key"]
target = metadata.tables[f"mart.{key.info['referenced_table']}"]
join = fact.join(target, key == target.c[key.info["referenced_column"]])
```

Under `--schema ""` the module's `metadata` names no schema, and a table is
keyed by its name alone: `metadata.tables["fct_inventory"]`.

A shared table that the run was told is elsewhere, with
`--imported-in core.main`, is not in `metadata` at all. Then no level
declares a `ForeignKey` to it, and `referenced_in` says where the join goes:

```python
key = fact.c["date_key"]
where = key.info.get("referenced_in")  # "core.main"
```

Each code list is a `StrEnum` of the module, named as the list is
wherever Python takes that name, its values the codes. Under `--enums
native` the column is typed by it and reads back as a member. Under
`check` the column is text — so that a row holding a code the list has
since dropped still reads — and `codes` is the way to the class:

```python
mode = shipment.c["mode"]
TransportMode = getattr(mart, mode.info["codes"])
TransportMode("SEA")  # TransportMode.SEA, and == "SEA"
```

### From a source to a code

A list whose codes have a
[`source_value`](table-files.md#codes-that-a-source-writes-differently) comes
with a dictionary, named as the list with `_FROM_SOURCE` after it:

```python
mart.CONTRACT_KIND_FROM_SOURCE["public-works"]  # ContractKind.PUBLIC_WORKS
```

What it gives is the code itself, ready to insert. A text that isn't listed
raises a `KeyError`. In pandas, `.map()` with the dictionary makes it `NaN`
instead, so look for those before you load.

## Meaning

`means` has the terms of the vocabulary, by how close each one is:

```python
shipment.info["means"]
# {"is": "https://example.org/acme/def/ontology/Shipment"}
shipment.c["total_gross_weight_kg"].info["means"]
# {"close": ["https://example.org/acme/def/ontology/grossWeight"]}
```

| Key | Value |
|---|---|
| `is` | The class each row is, or the property or relation the column holds: one IRI |
| `exact`, `close`, `related`, `narrow`, `broad` | Terms that say the same, almost the same, and so on: always a list |

A term that is a concept, and not a class or a property, is under `exact`, also
when the table file only says `means: acme:shipping-unit`.
[`bindings.json`](binding.md#publish-what-the-model-means) makes the same
difference.

A column with a code list often has its meaning there, so read `codes_mean` as
well. What each code means is in a dictionary beside the class, with only the
codes that have a meaning:

```python
mode = shipment.c["mode"]
mode.info["codes_mean"]  # "https://example.org/acme/def/transport-mode"
mart.TRANSPORT_MODE_MEANS["SEA"]
# "https://example.org/acme/def/sea-transport"
```

Codes that have a [unit](concepts.md#when-the-meaning-differs-per-row) come with a
dictionary too. The column with the numbers says which column has the codes:

```python
told = fit.c["value"].info["means_from"]  # ["parameter"]
mart.FIT_PARAMETER_UNITS["GAIN"]  # "mK/V"
```

The names and definitions of the terms are in [the comment](#the-comment) and in
`bindings.json`. A `means` that only says `wanted` or `nothing` isn't here.

## Hierarchies

Each entry of a table's `hierarchies` has `name` and `kind`. It also has the
fields of that kind and no others, so a consumer reads `kind` first and then
the fields it names.

| Kind | Fields |
|---|---|
| `LEVELS` | `levels`: the levels, least granular first, each a column of this table, or `fk_column.column` for a level reached through a foreign key; `strict` and `complete`, `True` or `False` |
| `PARENT_CHILD` | `parent`: the column of this table that holds each row's parent |
| `BRIDGED` | `bridge`: the bridge table; `ancestor`, `descendant` and `depth`: its columns |

## Your own metadata

`extensions` holds the values of a project's own `fields/` and of every active
extension, one mapping per name: the name of the file, or the extension's
prefix.

```python
table.info["extensions"]
# {"ownership": {"owner": "finance"}, "acme": {"retention_days": 90}}
```

- **Varda's keys stay at the top level, and everybody else's go under
  `extensions`.** Placing them at the top level would let a file named `unit`
  overwrite the `unit` every consumer reads.
- **Names are sorted**, so changing the order in a file changes nothing in the
  module.
- **Every value is copied.** A field can't be held back, so do not put in a
  model what should not be in the module.
