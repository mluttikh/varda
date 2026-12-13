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
  The exceptions are `references`, which keeps the model's class name, and
  `codes`, which names a class of the module.
- **Values are plain data:** strings, whole numbers, numbers, `True` or
  `False`, lists and mappings with string keys. An enum value is its name as
  a string, such as `"FACT"`. A date in an extension's annotation is ISO 8601
  text, such as `"2026-11-30"`.
- **The constraint level changes nothing here except `codes_unenforced`.**
  `--constraints` and `--checks` decide which constraints are declared on
  the `sa.Table`.
  The claims are in `info` whatever the level.

## On a table

| Key | Value | Written when |
|---|---|---|
| `role` | The table's role, a [`TableRole`](reference/vocabulary.md#tablerole) such as `"FACT"` | Always, for a valid model |
| `grain` | The columns a row is unique on, as a list | The model declares `varda:grain` |
| `unique_keys` | Every combination of columns the table claims is unique, as a list of lists: the grain first, then declared keys, then the natural and durable keys of a dimension that declares none. The primary key is not among them | The table claims any |
| `codes_unenforced` | The columns whose code list the module does not check with a `CheckConstraint` or an enum type | The module declares no `CHECK`, under `--constraints asserted` or `none` or `--checks asserted`, and the table has a coded column stored as text, as `--enums check` stores it |
| `grain_statement` | What one row is, in words | The model declares `varda:grain_statement` |
| `scd` | How the dimension keeps history, a [`SlowlyChangingType`](reference/vocabulary.md#slowlychangingtype) | The model declares `varda:scd` |
| `fact_type` | The kind of fact table, a [`FactType`](reference/vocabulary.md#facttype) | The model declares `varda:fact_type` |
| `hierarchies` | The drill paths, as a list of mappings; see [Hierarchies](#hierarchies) | The model declares `varda:hierarchies` |
| `extensions` | Each active extension's annotations; see [Extensions](#extensions) | An active extension's annotation is on the table |

## On a column

| Key | Value | Written when |
|---|---|---|
| `role` | The column's role, a [`ColumnRole`](reference/vocabulary.md#columnrole) such as `"MEASURE"` | Always, for a valid model |
| `references` | The model's class name of the table a foreign key points at, such as `"DimProduct"` | The model declares `varda:references` |
| `referenced_table` | The physical name of that table, such as `"dim_product"` | The reference resolves to a table with the key it lands on |
| `referenced_column` | The physical name of the key column in that table the join lands on | Same as `referenced_table` |
| `referenced_in` | Where that table is when the module does not hold it: the schema, or the database and schema, such as `"core.main"` | The table is imported and the run was given `--imported-in` |
| `lands_on` | Which key of that table the foreign key holds, a [`ReferencedKey`](reference/vocabulary.md#referencedkey) | The model declares `varda:lands_on` |
| `previous_of` | The column this one holds the previous value of | The model declares `varda:previous_of` |
| `additivity` | How the measure may be aggregated, an [`Additivity`](reference/vocabulary.md#additivity) | The model declares `varda:additivity` |
| `semi_additive_over` | The columns the measure may not be summed across, always a list | The model declares `varda:semi_additive_over` |
| `semi_additive_aggregate` | What to take instead of the sum, a [`SemiAdditiveAggregate`](reference/vocabulary.md#semiadditiveaggregate) | The model declares `varda:semi_additive_aggregate` |
| `unit` | The unit of measure, as the label a reader would recognize | The model gives LinkML's `unit` |
| `minimum_value` | The lowest value the column may hold, a number | The model gives LinkML's `minimum_value` on a number column, or on its type |
| `maximum_value` | The highest value the column may hold, a number | The model gives LinkML's `maximum_value` on a number column, or on its type |
| `codes` | The module's enum class holding the column's codes, by name, such as `"TransportMode"` | The column's range is an enum with codes |
| `extensions` | Each active extension's annotations; see [Extensions](#extensions) | An active extension's annotation is on the column |

Without a `ForeignKey`, which `asserted` and `none` do not declare,
`referenced_table` and `referenced_column` are the join:

```python
key = fact.c["product_key"]
target = metadata.tables[f"mart.{key.info['referenced_table']}"]
join = fact.join(target, key == target.c[key.info["referenced_column"]])
```

Under `--schema ""` the module's `metadata` names no schema, and a table is
keyed by its name alone: `metadata.tables["fct_inventory"]`.

A table the model imports and the run was told is elsewhere, with
`--imported-in core.main`, is not in `metadata` at all. Then no level
declares a `ForeignKey` to it, and `referenced_in` says where the join goes:

```python
key = fact.c["date_key"]
where = key.info.get("referenced_in")  # "core.main"
```

Each code list is a `StrEnum` of the module, named as the schema's enum
wherever Python takes that name, its values the codes. Under `--enums
native` the column is typed by it and reads back as a member. Under
`check` the column is text — so that a row holding a code the list has
since dropped still reads — and `codes` is the way to the class:

```python
mode = shipment.c["mode"]
TransportMode = getattr(mart, mode.info["codes"])
TransportMode("SEA")  # TransportMode.SEA, and == "SEA"
```

## Hierarchies

Each entry of a table's `hierarchies` has `name` and `kind`, a
[`HierarchyKind`](reference/vocabulary.md#hierarchykind). It also has the
fields of that kind and no others, so a consumer reads `kind` first and then
the fields it names.

| Kind | Fields |
|---|---|
| `LEVELS` | `levels`: the levels, least granular first, each a column of this table, or `fk_column.column` for a level reached through a foreign key; `strict` and `complete`, `True` or `False` |
| `PARENT_CHILD` | `parent`: the column of this table that holds each row's parent |
| `BRIDGED` | `bridge`: the bridge table; `ancestor`, `descendant` and `depth`: its columns |

## Extensions

`extensions` holds the annotations of every active extension, one mapping per
prefix. Each annotation sits under its name without the prefix:

```python
table.info["extensions"]
# {"gov": {"owner": "finance", "reviewed_on": "2026-11-30"}}
```

- **Varda's keys stay at the top level, and every extension's go under
  `extensions`.** Placing a prefix at the top level would let an extension
  named `unit` overwrite the `unit` every consumer reads. One mapping per
  prefix keeps each party to its own namespace, which is what invariant I1
  promises everywhere else.
- **Only what an active profile declares is copied.** An annotation under a
  prefix no installed extension owns is reported by
  [V003](reference/rules.md#v003) and left out. The module publishes only
  what Varda has checked.
- **Prefixes and annotations are sorted by name**, so reordering a model
  changes nothing in the module.
- **Every declared annotation is copied.** A profile cannot hold one back,
  so do not put in a model what should not be in the module.

Generation stops with an error when an annotation's value has no Python
literal, such as a YAML `.nan`.
