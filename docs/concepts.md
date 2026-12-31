# Concepts

Varda uses the words of dimensional modeling as Kimball does. This page says
what each one means *to Varda*: what it checks, what it generates, and what it
leaves to you. For what a word means, with an example, start at
[The building blocks](building-blocks.md). Every word a file can say is on the
page [Fields](reference/fields.md).

Three ideas carry most of the weight: what one row of a fact *is*, how a
measure may be aggregated, and what happens when a dimension value changes.

## Kinds of table

A table file starts with its kind: `fact:`, `dimension:` or `bridge:`. Nothing
is inferred from a name.

**Facts** are measurement events. They have a grain, references to dimensions,
and usually measures. Nothing points at them.

**Dimensions** are descriptive context: a natural key, and attributes that are
almost always text or categories.

**Bridges** resolve a many-to-many, such as a customer in three segments. They
usually carry an allocation factor, because a customer counted once per segment
is a customer counted three times.

A fact without measures is a *factless* fact and says so with
`fact_type: factless`. Without that, [`V706`](reference/rules.md#v706) asks
whether the measures were forgotten. An accumulating snapshot is the exception.
It may have only the dates of its steps, and stays an
`accumulating_snapshot`.

## Kinds of column

Where a column is in the file says what it is:

| In the file | On | What it is |
| --- | --- | --- |
| `natural_key` | dimension | The business key a loader matches on. It names one or more attributes |
| `dimensions` | fact, bridge, dimension | A reference to a dimension, by the role it plays |
| `degenerate_dimensions` | fact | An identifier without a dimension table of its own, such as an order number |
| `attributes` | dimension, bridge | What people filter, group and label by |
| `measures` | fact, bridge | A numeric quantity |

Some columns nobody writes, because they follow from the rest:

- **The surrogate key** of a dimension is the meaningless number that facts
  join to. *Customer* gets `customer_key`.
- **The foreign key** for each entry under `dimensions:`. The role `customer`
  becomes `customer_key`, with the type of the key it holds.
- **The version columns** of a type-2 dimension, [below](#history-what-happens-when-a-value-changes).

In the database the keys can have [other names](table-files.md#name-the-keys),
such as `id` and `dim_customer_id`.

To say something about such a column, or to give it another type, list it under
`attributes:` by its name, as in
`date_key: {description: "Surrogate key, YYYYMMDD."}` or
`customer_key: {type: bigint}`. The references to a key have its type.

The load assigns the surrogate key by default. `--surrogate-keys sequence`
gives each one that is a whole number a database sequence to draw from when the
load leaves it out. A key of another type, such as a `uuid`, stays the load's —
see [Design notes](design.md#why-a-generated-key-draws-from-a-sequence).

A dimension can be used twice, once for each role it plays:

```yaml
dimensions:
  order_date: Date
  ship_date: Date
```

A reference is required unless you say `required: false`. It is better to point
such a row at an "unknown" member than at nothing, and
[`V408`](reference/rules.md#v408) says so. Where nothing is right after all, the
reference can [say why](table-files.md#when-a-warning-doesnt-hold).

### Types

A column has a type: `text(20)`, `integer`, `bigint`, `decimal(18,2)`, `date`,
`timestamp`, `timestamptz`, `time`, `boolean`, `uuid`, `json`, `variant`, `uri`,
`float` or `double`. It can also be a [code list](table-files.md#what-is-in-the-folder), or
a type of your own from `varda.yaml`:

```yaml
types:
  weight:
    type: decimal(12,1)
    unit: kg
    minimum: 0
```

Every `weight` then has that precision, that unit and that lower bound, unless
the column says otherwise.

A type can also say the [additivity](#additivity-is-the-expensive-one), as that depends on what a
number is and not on the table it is in:

```yaml
types:
  money: {type: "decimal(18,2)", unit: EUR, additivity: additive}
  unit_price: {type: "decimal(18,4)", unit: EUR, additivity: non_additive}
```

A measure is then complete with `net_amount: money`. A dimension can have an
attribute of such a type too, where the additivity means nothing.

An `integer` ends at 2,147,483,647, and the database refuses a larger number. A
`bigint` is for what can pass that, such as bytes, or the key of a source with
many rows. A `timestamptz` is a moment, the same one in every time zone. A
`timestamp` is what a clock says, and doesn't say where.

A `json` column keeps what a source sent, as the text it was. A `variant` holds
the same in parts, so a query reads only the parts that it asks for. In DuckDB
that is much faster: a sum over one part of 2 million documents took 0.005
seconds instead of 0.12. Use a `variant` for what people query, and `json` to keep
the text or where a program needs `JSON`.

A `variant` is a `VARIANT` in DuckDB and Snowflake, and a `JSONB` in PostgreSQL.
SQL Server has none, and keeps the text. In DuckDB:

- It needs DuckDB 1.5 or later, and a file in the storage format of 1.5. A file
  from an older version doesn't take one. In DuckDB 1.5 a new file doesn't either,
  unless you make it with `ATTACH 'mart.duckdb' (STORAGE_VERSION 'v1.5.0')`.
- Load JSON text with `payload::JSON::VARIANT`. DuckDB takes the text itself too,
  but stores it as one long string. A query in `assertions.sql` finds that.
- Read a part with `payload.kind`. The `->>` of `JSON` gives an error.

Neither can be a key, a level or a measure ([`V808`](reference/rules.md#v808)). Put
a part that people filter or count by in a column of its own.

There is no type for a list or a struct. A list, such as the tags of a customer,
is a [bridge](building-blocks.md#bridge). The parts of a struct are columns.

A decimal measure without digits gets [`V707`](reference/rules.md#v707), because
the database would choose them for you: DuckDB stores a price of 0.123456 in a
bare `NUMERIC` as 0.123, and says nothing.

### The length of a text

`text(60)` is a text of at most 60 characters. PostgreSQL, Snowflake and SQL
Server refuse a longer one. DuckDB doesn't: it stores the text whole, and you
find out when you move the data to another database. With `--dialect duckdb`,
`sql/assertions.sql` therefore has a query for each text with a length, which
returns the values that are too long.

### Bounds

`minimum` and `maximum` say the lowest and the highest value a number may have.
Under `--constraints enforced` they become a `CHECK`, so a load with a share of
7 fails. At every level, `sql/assertions.sql` counts the rows outside the
bounds, and returns nothing when there are none.

`--checks` decides the `CHECK` apart from the level, for bounds and code lists
alike. `--constraints asserted --checks enforced` keeps each `CHECK` while the
keys are left to the loader. A `CHECK` needs no index, so it costs a bulk load
little, unlike `UNIQUE` or `FOREIGN KEY`. The other way, `--checks asserted`
under `enforced`, keeps the keys and makes each `CHECK` a query. That suits a
code list that the vocabulary changes on DuckDB, which can neither add nor drop
a `CHECK` once the table exists.

Put a bound with more digits than a float keeps, such as `99999999999999.99`,
in quotes, so it stays exact. Bounds are for numbers only
([`V807`](reference/rules.md#v807)): text sorts by the database's collation, and
each engine writes a date differently.

### Column order

In the database, the surrogate key comes first and the version columns last. In
a fact the references come next, then the degenerate dimensions and the
measures. In a dimension the attributes come before the references. Within each
of those, the order is the one in the file.

## Grain: what one row is

A fact and a bridge state their grain twice, in two forms that do different
jobs:

```yaml
grain: one row per product per line of a sales receipt
grain_columns: [order_number, product]
```

`grain_columns` names the references and degenerate dimensions that together
identify exactly one row. That is the grain proper, and stating it makes the
claim testable. It becomes a `UNIQUE` constraint in the SQL, or a query in the
generated assertions, as `--constraints` chooses.
[`V204`](reference/rules.md#v204) refuses a measure in it: a grain is what a row
*is*, not what it records.

`grain` says the same in words. It carries what a list of columns can't: *why*
those columns, and what a row means to somebody who reads the model rather than
queries it. A grain that can't be stated in one sentence is a sign that the
table does two jobs.

Nothing compares the sentence to the columns, deliberately — see
[Design notes](design.md#why-the-grain-sentence-is-not-checked-against-the-columns).

## Additivity is the expensive one

Every measure states its `additivity`:

| | |
| --- | --- |
| `additive` | Sums across every dimension. Sales amount, quantity, cost. |
| `semi_additive` | Sums across some dimensions but not others, almost always not across time. Account balance, stock level, headcount. |
| `non_additive` | Never sum. Ratios, percentages, unit prices, temperatures. Aggregate the components and compute it again. |

A semi-additive measure also says which dimensions it may not be summed across,
and what to take there instead:

```yaml
measures:
  quantity_on_hand:
    type: integer
    unit: count
    additivity: semi_additive
    not_additive_over: date
    aggregate: last
```

| `aggregate` | Across that dimension, take | For |
| --- | --- | --- |
| `last` | the value at the latest member | a closing balance, month-end stock |
| `first` | the value at the earliest member | an opening balance |
| `min` | the lowest value | the low point of a balance |
| `max` | the highest value | peak headcount |
| `average` | the mean over the members present | an average daily balance |

Across every other dimension the measure still sums: month-end stock for all
stores is each store's month-end stock, added up. `last` and `first` pick a
member by its place in an order, so they take one dimension to order by
([`V709`](reference/rules.md#v709)). A measure that is semi-additive over two
takes `min`, `max` or `average`. Leaving `aggregate` out is a warning rather
than an error: the model isn't wrong, only unfinished.

A fact whose measures are mostly positions, ratios or coefficients can classify
them all at once with `default_additivity: non_additive`. A measure's own
`additivity` still wins. `non_additive` is the only default there is, because a
default also classifies the measure somebody adds later without thinking about
it. Under `non_additive` that measure is refused a sum, and somebody notices.
Under any other it would be summed, and nobody would.

If several facts repeat that line, [name a type](#types) for each kind of
measure instead. It says the additivity once for the whole project, whichever it
is.

Check that a position really is non-additive. A balance or a holding usually
sums across accounts or instruments and only not across time, which makes it
semi-additive over the date.

!!! warning "Why this is an error and not a warning"
    Summing something that must not be summed produces a number that looks
    fine. Nobody's query breaks, no test fails, and the wrong figure reaches
    someone who acts on it. This is the one class of modeling error that is
    both easy to make and invisible afterwards.

A measure should also have a `unit`. Two measures in different currencies add up
without complaint, and wrongly. The unit is `EUR` or `kg`, not `currency` or
`weight` ([`V712`](reference/rules.md#v712)).

### A unit that programs can read

A label such as `µrad` is for people. A program that converts numbers, or
compares them with those of another source, needs a code. Give the unit one:

```yaml
types:
  temperature:
    type: float
    unit:
      symbol: mK
      ucum_code: mK
      exact_mappings: unit:MilliK
```

| In `unit:` | What it is | In `bindings.json` |
|---|---|---|
| `symbol` | What people read, here and on the website | `unit` |
| `ucum_code` | The code in [UCUM](https://ucum.org), such as `kg`, `urad` or `m3/h`. What you count goes in braces: `{each}`. Currencies have none | `unit_code` |
| `exact_mappings` | The same unit in QUDT, such as `unit:KiloGM`. Of several, the first is used | `unit_is` |
| `has_quantity_kind` | What it measures, such as `quantitykind:Mass`. Leave it out if the column's `means:` says so already | `quantity_kind` |

[`V713`](reference/rules.md#v713) refuses what can't be a code or a term. It
doesn't know every unit, so look yours up.

### When the unit differs per row

A sale can be in euros in one row and in dollars in the next. Then name the
dimension that holds the unit:

```yaml
dimensions:
  currency: Currency
measures:
  paid_amount:
    type: decimal(18,2)
    unit: {from: currency}
    additivity: additive
```

`from` takes a dimension or a degenerate dimension of the same table. `additive`
now means: over every other dimension. You don't repeat the currency in
`not_additive_over`. The website, the comments in the database, `bindings.json`
and the MCP server all say to add up or compare only rows with the same
currency. That holds for an average, a minimum and a maximum as well as for a
sum. Counting rows is fine. Varda describes this; it doesn't stop a query that
does it wrong.

Also keep the amount in one currency, if you know the rate: a second measure
such as `paid_amount_eur`, with `unit: EUR`. Kimball advises both, because people
want one total, and only the original amount can be checked against its source.
The conversion belongs in the program that loads the data.

A row with an amount and no currency can't be added up with any other. If the
currency may be empty, `sql/expectations.sql` has a query that finds those rows.

An amount whose currency is not known still needs a row to point at, such as an
*unknown* member of the dimension ([`V408`](reference/rules.md#v408)).

### When the meaning differs per row

Some tables have a column with a name and one with a value: a fit gives an offset,
a gain and twenty other parameters, each in a row of its own. The value alone says
nothing. Name the column that says what it is:

```yaml
degenerate_dimensions:
  fit_number: integer
  parameter: FitParameter
measures:
  value:
    type: double
    means: {from: parameter}
    additivity: non_additive
```

The code list has the names, and the unit of each:

```yaml
codes: FitParameter
description: What the fit of a sensor gives.
values:
  OFFSET: {title: Offset, unit: mK, description: Signal at zero input.}
  GAIN: {title: Gain, unit: mK/V, description: Change of the signal per volt.}
```

The website, the comments in the database, `bindings.json` and the MCP server then
say at the value to look at the parameter, and to add up or compare only rows with
the same one. The measure needs no `unit`, because the codes have it. If one code
has a unit, `varda check` asks for that of the others. Write `1` for a number
without one.

| What says what it is | Write |
|---|---|
| Two columns together, such as an order and a mode | `means: {from: [order, mode]}` |
| A plain number, such as the order of a coefficient | `means: {from: order}`, and say in the `description` of `order` how to read it. Its unit is in a column of its own: `unit: {from: unit}` |
| A dimension with a row for each parameter. Kimball calls it a *measure type dimension* | `means: {from: parameter}`, the name of the link. If the unit is there too, `unit: {from: parameter}` |

`from` takes dimensions and degenerate dimensions of the same table, and on a
dimension its other attributes. Varda describes this; it doesn't stop a query that
does it wrong.

**With a few names that don't change, make a measure of each instead.** `offset_mk` and
`gain_mk_per_v` in one row each have their own type, unit and additivity, and are easy to
compare. Kimball advises a value per row only for hundreds of possible measures, of
which a row would have a handful.

### An amount that is counted twice

`additive` says that a sum is right, and Varda can't know whether it is. The usual
mistake is an amount for the whole that is repeated on each part: the freight
charge of an order on each of its lines. `sql/hints.sql` looks for that. For each
additive amount, and each column of the grain, it takes the rows that differ in
that column only. If a column names a part of something, as a dock is known by its
warehouse, and `determines` that warehouse, it does the same for the docks of one
warehouse:

| with_several | all_the_same | counted_again |
| --- | --- | --- |
| 1204 | 1187 | 58310.50 |

Of 1204 orders with several lines, 1187 have the same freight charge on every
line, and a sum over the lines counts 58,310.50 too much. So the charge belongs to
the order, in a table with one row for each.

A row here is a question and not a mistake: two lines can have the same price. So
the file is separate from `sql/expectations.sql`, and a load shouldn't stop on it.
Counts and zeros are left out, as those are often equal by chance.

### What is empty, and since when

A column that may be empty can be empty in one row in a hundred, or in half of
them. Both are right as far as the model goes, so no check says anything. Then a
question about the time between two steps is answered from half of the rows, and
nobody notices.

`sql/hints.sql` has a query for each fact that shows it, in percent for each year.
The year is that of the first date that the fact always has:

| in_year | row_count | delivered_on_key | signed_by |
| --- | --- | --- | --- |
| 2024 | 41210 | 2.1 | 0.4 |
| 2025 | 43954 | 1.9 | 38.0 |
| 2026 | 45871 | 2.3 | 37.2 |

One shipment in fifty has no delivery date, which may be fine. Since 2025 more than
a third have nobody who signed. Perhaps a new carrier doesn't pass that on. If you
find the reason, write it in the `description` of the column: a table with an empty
cell says that something is missing, and never why.

For a code list it shows which codes came or went, with the first and the last day
they were used:

| code | row_count | first_day | last_day |
| --- | --- | --- | --- |
| FAX | 812 | 2023-01-02 | 2024-06-28 |

It shows a code that stopped before the last year, or that began in the last five
years. The codes of
a dimension get their dates from a fact that links to it. In the database of a tool
that you use for the first time, these two queries are a good place to start.

## History: what happens when a value changes

`scd_type` says what a dimension does when a source attribute changes: `0`
keeps the original, `1` overwrites it, `2` adds a row.

It sits on the table rather than on each attribute, deliberately. A mixed
dimension, with some attributes overwritten and others versioned, is a harder
object that Varda doesn't model. Split it into two dimensions.

Varda asks for the type, because "we never decided" and "we decided to
overwrite" look the same in a model and cost very differently two years later.

### How a type-2 dimension versions

Type 2 keeps a row per change. Varda adds the columns that tell those rows
apart:

| Column | What it holds |
| --- | --- |
| `valid_from` | When this version begins, inclusive |
| `valid_to` | When it ends, exclusive; empty while it is open |
| `is_current` | Whether it is the version in force now |
| `version_number` | A count of this member's versions, from 1 |

You get the first three. `version_columns` chooses others, because three ways
to find the current row are in normal use:

| | `version_columns` | The current row is |
| --- | --- | --- |
| Window | `[valid_from, valid_to]` | the one whose end is empty or far away |
| Flag | `[valid_from, is_current]` | the flagged one; the end follows from the next row |
| Counter | `[version_number]` | the highest one |

A type-2 dimension is unique on its natural key **plus** the start or the
counter, never on the natural key alone, which would reject the second version
of every row. `is_current` can't do that job: it is true of one version, so all
the older ones would repeat.

The period follows SQL:2011: closed at the start, open at the end. That is what
stops consecutive versions from overlapping at their boundary.
`sql/expectations.sql` checks that they don't, and that only the latest version
is current.

A fact links to one version. With a grain of one row per customer per month, the
`UNIQUE` constraint sees two versions of a customer as two customers, so a load
can add the same customer and month twice. `sql/expectations.sql` looks them up
by their durable key, or else their natural key, and returns the ones with more
than one row.

Nor does the database see that a row links to the wrong version. The key exists and
every total is right, but a report by an attribute that changed is wrong. Say which
date decides, and `sql/expectations.sql` finds those rows:

```yaml
fact: Sale
dimensions:
  date: Date
  customer: {to: Customer, as_of: date}
```

`as_of` names another dimension of the fact that is known by a date, or a degenerate
dimension that is a date. Varda doesn't guess it, because a fact can have several: an
order date and a delivery date.

A month has several dates too. `as_of: month` takes the one that the month is known by,
its natural key, which is often the first day. A load that takes the version at the end
of the month names that date:

```yaml
fact: Balance
dimensions:
  month: Month
  account: {to: Account, as_of: month.last_day}
```

*Month* then has an attribute `last_day` with the type `date`. A few things to know:

- **An accumulating snapshot** often moves its rows to the newest version while an order
  goes through its steps. No date decides then, so leave `as_of` out.
- **A version that starts in the middle of a day** counts for that whole day if the fact
  only knows the day.
- **Rows from before the first version** are returned as well. Usually the first version
  starts on the day you began to keep history. Give it an earlier start, or expect
  those rows.

!!! note "Version time is usually not business time"
    In practice `valid_from` records when the warehouse *noticed* a change, not
    when the change was true. dbt's `dbt_valid_from` and Data Vault's
    `LOAD_DATE` are both this, whatever they are called. Keeping both would be
    bitemporality, which Varda doesn't model.

### Reporting as it was, and as it is now

A fact's reference to a type-2 dimension names one version: the customer as they
were when the sale happened. That is usually the right answer, and sometimes the
wrong question. "Sales by the region each customer is in *today*" needs every
version of a customer to lead to the same row.

A **durable key** makes that possible: one value per member across all its
versions, assigned by the warehouse, and kept when the natural key itself
changes. The dimension asks for one, and a fact joins on it beside the surrogate
key. This is Kimball's type 7:

```yaml
dimension: Customer
scd_type: 2
natural_key: customer_id
durable_key: true
```

```yaml
fact: Sale
dimensions:
  customer: Customer            # as they were
  customer_durable:             # as they are now
    to: Customer
    joins_on: durable_key
```

Join on the first for history, and on the second plus the current flag for
today's attributes.

A durable key repeats once per version, as the natural key does, so it is unique
together with `valid_from`. For the same reason no `FOREIGN KEY` can land on it:
there is no single row to point at. The SQL says so in a comment, and
`sql/assertions.sql` still checks that every value names *some* version.

### One step of history, in a column

Type 3 keeps a change without adding a row. Beside `category` sits
`prior_category`, with what `category` was before its last change, so a report
can group sales by either:

```yaml
attributes:
  category: text(60)
  prior_category:
    type: text(60)
    previous_of: category
```

Both are attributes of one dimension, and the previous value has the same type,
at least as wide, since every change copies one into the other
([`V507`](reference/rules.md#v507), [`V508`](reference/rules.md#v508)). A type-0
dimension keeps every original value, so it has none
([`V509`](reference/rules.md#v509)). Previous values may chain, but not in a
circle.

## When one thing has two identities

Most dimensions need only a `natural_key`. Varda makes the constraint from it:
unique on those columns, plus the version for type 2. Several columns are one
compound key, as in `natural_key: [chain_code, store_number]`.

### A key with another dimension in it

Some things are only known within another one. Each warehouse numbers its docks
from 1, so dock 7 says nothing until you know the warehouse. Name the dimension in
the key:

```yaml
dimension: Dock
scd_type: 1
natural_key: [warehouse, dock_number]
dimensions:
  warehouse: Warehouse
attributes:
  dock_number: integer
```

The key is unique on `warehouse_key` and `dock_number`. So the warehouse has to be
loaded first, and its code isn't repeated in the table of docks. If *Warehouse* is
of type 2, it has a row for each version. Then give it a `durable_key`, and let the
link join on that with `joins_on: durable_key`. Otherwise each change of a
warehouse would give it new docks ([`V310`](reference/rules.md#v310)).

### More than one key

A dimension loaded from several sources often has two *alternative* identities,
because each source identifies the thing its own way. Those are
`alternate_keys`, used instead of a natural key:

```yaml
dimension: Product
scd_type: 2
alternate_keys:
  by_barcode:
    columns: [gtin]
    description: Rows from the sources that supply a barcode.
  by_supplier_part:
    columns: [supplier_code, supplier_part]
    description: Rows from the sources that identify a part by supplier.
```

Two keys are two constraints, and that is the point. One key over all three
columns would be weaker than either: a row without a `gtin` passes it without
being checked at all. Kept apart, each row is caught by the key its own source
filled in. For type 2, Varda adds the version to each of them.

!!! note "Two sources, one thing, two rows"
    A unique key stops one source from loading the same product twice. Nothing
    in the structure can tell you that a row from one source and a row from
    another are the *same* product. That is a decision the ETL makes, and Varda
    has no column for where it landed.

### A fact with a second key

A fact's own key is its grain. Often something else tells its rows apart too:
the source numbers each line, and a carrier also uses each tracking number only
once. Write that as an alternate key, beside the grain:

```yaml
fact: Shipment
grain: one row per shipment
grain_columns: [shipment_number]
alternate_keys:
  by_carrier:
    columns: [carrier, tracking_number]
    description: A carrier uses a number once.
```

The columns are dimensions and degenerate dimensions, as in the grain. Varda
makes a unique key of it, or a query in `sql/assertions.sql` when the database
doesn't check, and the page of the table shows it. A row where one of the columns
is empty isn't compared with any other, so make them `required` if every row has
them.

### What goes with a number

A table of order lines has the order number, and also the order's customer and
date. Those two are the same in every line of one order, and nothing in the table
says so. Say it at the number:

```yaml
fact: OrderLine
grain: one row per product in an order
grain_columns: [order_number, product]
dimensions:
  product: Product
  customer: Customer
  order_date: Date
degenerate_dimensions:
  order_number:
    type: code
    determines: [customer, order_date]
```

Varda writes a query for each in `sql/expectations.sql`. It returns the order
numbers with two customers or two dates, so none is what you want to see. Rows
where the number or the other column is empty aren't compared. The page of the
table says that these columns go together.

The columns are dimensions and other degenerate dimensions, never a measure. An
amount for the whole order that is repeated on each line counts once for every
line in a sum. It belongs in a table with one row for each order.

You decide what a number determines. Varda doesn't look for it in your rows: that
something is the same in every row today doesn't make it a rule.

A dimension can say it too. In a table of deliveries, the dock determines the
warehouse:

```yaml
dimensions:
  dock: {to: Dock, determines: [warehouse]}
  warehouse: Warehouse
```

This keeps the warehouse in the fact, where people filter on it, and says why it
can't be just any warehouse. *Dock* has a link to *Warehouse* as well, so Varda
writes a second query, which finds deliveries with another warehouse than their
dock has. It doesn't if the link leads to one version of a warehouse, because the
delivery and the dock can have met it at different times.

With a vocabulary, the number can also stand for the order itself. See
[A number of a thing without a table](binding.md#a-number-of-a-thing-without-a-table).

## Hierarchies: how a dimension is drilled

`hierarchies` names the paths people drill down, from coarse to fine:

```yaml
dimension: Store
hierarchies:
  geography: country > region > store_code
```

When the coarser levels are tables of their own, a snowflake, the dimension has
only keys to them, and a path of keys reads as numbers. Reach through the
reference instead:

```yaml
dimension: City
dimensions:
  country: Country
  region: Region
hierarchies:
  geography: country.country_name > region.region_name > city_name
```

A hierarchy makes claims of two kinds. The path itself is a declaration, and
Varda checks that the levels are real columns, distinct, at least two of them,
and the kind of column that can be a level. The rest is about data: that every
member has a parent, and only one. Those are queries in
`sql/expectations.sql`, as far as the hierarchy says they hold:

```yaml
hierarchies:
  geography:
    path: country > region > store_code
    description: An online store sells to its country, with no region.
    complete: false
```

| Declared | Checked |
| --- | --- |
| `complete: true`, the default | A row holding a level holds the level above it. |
| `complete: false` | Nothing: rows may skip a level. |
| `strict: true` | Each member of a level is in one member of the level above. |
| `strict: false`, the default | Only for a level reached through a reference, which names one row on its own. |

`strict` is off by default because a plain level usually names a member only
under its parent, as the next paragraph says. Switch it on where each value
stands alone: a month written `2024-03` is one month, in one year. Neither
roll-up is checked on a type-2 dimension, whose rows are versions; completeness
is.

Four things are worth knowing.

**Two members can share a name.** `city_name` holds "Springfield" for cities in
three states. Nothing extra is needed, because the path already says what tells
them apart: `country_name > state_name > city_name` identifies a city by all
three. Only when a level's name is not what tells its members apart *under one
parent*, say what does, with `by`:

```yaml
hierarchies:
  merchandise: brand > product_name by sku
```

**Weeks do not roll up into months.** `year > quarter > month > week > date`
looks like the obvious calendar and is wrong: a week straddles months and, under
ISO 8601, years. Real calendars have two paths that share their finest level:

```yaml
hierarchies:
  calendar:
    path: calendar_year > calendar_month > calendar_date
    description: How the business reports externally.
  iso_week:
    path: iso_year > iso_week > calendar_date
    description: How operations plans its weeks.
```

**A hierarchy in a type-1 dimension rewrites history.** Districts get redrawn
and products get recategorized, and when the dimension overwrites, last year's
numbers move into this year's regions. That is often what people want; it is
never what they expect. A hierarchy that has to stay put under historical
reporting belongs in a type-2 dimension.

**Not every path is a list of levels.** A reporting line is as deep as the
organization is. Two forms hold it, and a dimension may have both:

```yaml
dimension: Employee
dimensions:
  manager:
    to: Employee
    required: false
hierarchies:
  reporting_line:
    tree: manager            # each row names its manager
  organization:
    tree: organization       # the same tree, flattened into a bridge
    flattened_in: {bridge: Reporting, from: manager, to: employee, depth: depth}
```

The first is what a source system holds. The second is what a query wants,
because "every sale in this manager's organization" is then one join. The
bridge *Reporting* references *Employee* twice, as `manager` and as `employee`,
and its attribute `depth` is 0 for somebody and themselves. `examples/snowflake`
has the whole of it.

The expectations check that nobody is their own parent, that the bridge lists
every member as its own ancestor, and that the depth is zero there and nowhere
else. A longer circle, where A reports to B and B to A, takes a recursive query
that every engine spells differently, and is not checked.

## What Varda does not model

Data quality, whether the *rows* are right, is a different layer with a
different audience. Varda's rules answer "is this a legal dimensional model?",
never "is this data correct" and never "is this a good model". The last is a
review, and a rule that produces an argument gets switched off.
