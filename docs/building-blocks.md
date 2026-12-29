# The building blocks of a star schema

This page explains the words you meet when you describe tables for reporting:
what each means, when to use it and when not, the mistake to watch for, and its
formal definition. The question mark beside a word in `varda edit` says the same
in short, and *Read more* there leads here.

You need no knowledge beforehand. If you know dimensional modeling, the formal
definitions give Kimball's name for each word, the exact statement, and the SQL
that Varda makes from it. If you come from operational databases, open *Compared
with a database*: some words look like something you know and work differently.

The examples are about shops that sell products, and a company that transports
goods. The files are in
[`examples/`](https://github.com/mluttikh/varda/tree/main/examples).

## One idea behind all of it

**A total is right only if every number counts once.** In the middle is a *fact*
table with numbers. Around it are *dimension* tables with what you group and
filter by: the date, the product, the customer. That shape is the star. Every
question then has the same form: add up a number, for each value of a
description.

When a mistake breaks that, nothing fails. The query runs, and the total is
wrong. Most of the words below exist to prevent such a silent mistake.

## Kinds of table

### Fact

Something that happened or was measured, one row each time. It holds numbers, and links to what describes them.

*Sale* is a fact. Each row is one product on one receipt:

| Date | Product | Store | Receipt | Quantity | Net amount |
| --- | --- | --- | --- | --- | --- |
| 14 March | Tulip bulbs | Amsterdam | 1001 | 2 | 9.00 |
| 14 March | Watering can | Amsterdam | 1001 | 1 | 12.50 |

*Tulip bulbs* isn't in the table itself. The row links to the row of that product
in the dimension *Product*.

**Use it** for each kind of event or measurement you want to count or add up. Make
one table for each process: sales, deliveries, stock.

**The mistake to watch for** is to put two processes in one table. An order of 10
pieces is delivered in two parts, of 6 and 4. In one table with both numbers, the
two rows for the deliveries each repeat the 10, so 20 pieces seem to be ordered.
Make a fact for orders and one for deliveries. They share their dimensions, so a
report can still show them side by side.

**How to do it:** [Describe two tables](getting-started.md#describe-two-tables) in
the tutorial.

!!! abstract "Formal definition (Kimball: fact table)"

    A table in which each row records one measurement event at a declared
    [grain](#grain). A row consists of foreign keys to dimensions, [degenerate
    dimensions](#degenerate-dimensions) and numeric measures.

    Mind the words: Kimball calls the *numbers* facts and the table a fact table.
    Varda calls the table a fact and its numbers [measures](#measures).

    ```sql
    CREATE TABLE "mart"."fct_sale" (
        FOREIGN KEY ("product_key")
            REFERENCES "mart"."dim_product" ("product_key"),
    ```

    Varda checks that a fact has a reference ([V401](reference/rules.md#v401)) and
    that nothing else has measures but a fact or a bridge
    ([V704](reference/rules.md#v704)).

    Source: [Kimball, fact table
    structure](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/fact-table-structure/)

??? note "Compared with a database"

    A table of transactions or measurements. The difference: it holds only numbers
    and links. An order table in an operational database often has the customer's
    name and address too; here they are in a dimension.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Fact&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Dimension

What describes a fact: who, what, where, when. It has a row for each thing, with every column you want to filter or group by.

*Product* is a dimension, with one row for each product:

| SKU | Name | Brand | Category |
| --- | --- | --- | --- |
| TUL-RED-50 | Tulip bulbs | Nordbloom | Bulbs |
| CAN-05 | Watering can | Fernhill | Tools |

A report on sales by category reads the category here and the amounts in *Sale*.
The words that people see in a report come from dimensions, so write them out: a
name beside each code.

**Use it** for each thing you say *by* or *for each* about: sales by product, by
store, by month. The date is a dimension too, with a column for the month, the
year and the day of the week.

**The mistake to watch for** is to make a separate version for each fact: a
customer table for sales and another one for complaints. They soon differ, and
then nobody can compare the two for one customer. Make one table and let every
fact link to it. Kimball calls such a shared table a *conformed dimension*.

**How to do it:** [Kinds of table](concepts.md#kinds-of-table), and [Share
dimensions between marts](getting-started.md#share-dimensions-between-marts).

!!! abstract "Formal definition (Kimball: dimension table)"

    A table with a single-column primary key, the *surrogate key*, that has no
    meaning outside the database. All other columns depend on it. The table is
    deliberately not normalized: that a brand is in one category is repeated in
    every row of that brand.

    ```sql
    CREATE TABLE "mart"."dim_product" (
        "product_key" INTEGER PRIMARY KEY,
        UNIQUE ("sku")
    ```

    You don't write the surrogate key; Varda adds it. The load gives it a value.

    Source: [Kimball, dimension table
    structure](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/dimension-table-structure/)

??? note "Compared with a database"

    A lookup table or master data. The difference: it is wide on purpose. Brand and
    category stay in the product table, although they repeat.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Dimension&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Bridge

Links two dimensions when one member can have several of the other. It often needs a weight, or sums count the same thing twice.

A customer can be in several marketing segments, and a segment has many customers.
*CustomerSegment* has a row for each pair:

| Customer | Segment | Weight |
| --- | --- | --- |
| Van Dijk | Gardeners | 0.5 |
| Van Dijk | Online buyers | 0.5 |
| Nordlys | Online buyers | 1 |

<div class="picture">
--8<-- "docs/pictures/bridge.svg"
</div>

Van Dijk bought for 100. Multiplied by the weight, each segment gets 50, and the
segments together give 100 again.

**Use it** when one row of a fact belongs to several members of a dimension at
once. If each has at most one, you need no bridge: put a column in the dimension,
or a link in the fact.

**The mistake to watch for** is to add up over a bridge without the weight. Van
Dijk's 100 then counts in both segments, and the total is 200. For one segment
that can be what you want: *what did all gardeners buy?* But don't add up such
numbers. Store the weight, and say in the report which of the two it shows.

**How to do it:** `examples/retail/tables/customer_segment.yaml`, and
[Kinds of table](concepts.md#kinds-of-table).

!!! abstract "Formal definition (Kimball: bridge table)"

    A relation B between two dimensions C and S that is many-to-many, with a weight
    w on each pair. For every member c of C, the weights of its pairs add up to 1.
    The weighted sum over S is then equal to the sum without S.

    ```sql
    CREATE TABLE "mart"."bridge_customer_segment" (
        "allocation_factor" NUMERIC(9, 6) NOT NULL,
        UNIQUE ("customer_key", "segment_key"),
        CHECK ("allocation_factor" BETWEEN 0 AND 1)
    ```

    Varda doesn't check that the weights add up to 1. This query finds the
    customers where they don't:

    ```sql
    SELECT "customer_key", sum("allocation_factor")
    FROM "mart"."bridge_customer_segment"
    GROUP BY "customer_key"
    HAVING abs(sum("allocation_factor") - 1) > 0.00001
    ```

    If the dimension keeps versions, a key names a version. Each version then needs
    its own rows in the bridge.

    Source: [Kimball, multivalued dimensions and bridge
    tables](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/multivalued-dimension-bridge-table/)

??? note "Compared with a database"

    A junction table for a many-to-many relation. The difference is the weight. In
    an operational database you look up the pairs; here you add up through them.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Bridge&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

## What a row is

### Grain

What one row is, in a sentence. Everything else in the table has to fit it: a number about something bigger is counted twice.

<div class="picture">
--8<-- "docs/pictures/grain.svg"
</div>

The grain of *Sale* is *one row per product per line of a sales receipt*. So
receipt 1001, with three products, has three rows. A receipt number alone doesn't
tell you which row you mean; a receipt number and a product do.

**Decide it first,** before you choose the columns. Choose the finest detail that
the source has. You can always add up lines to receipts, but never split a receipt
into lines afterwards.

**The mistake to watch for** is a number that belongs to something bigger than the
row. The delivery of receipt 1001 costs 5.00. Write that on each of the three
lines, and the delivery costs add up to 15.00. Divide the 5.00 over the lines, or
make a second fact with one row per receipt.

**How to do it:** [Grain: what one row is](concepts.md#grain-what-one-row-is). If
you can't say it in one sentence, the table probably does two jobs.

!!! abstract "Formal definition (Kimball: grain)"

    The declaration of what a single row of the fact table represents. In terms of
    keys: there is a set of columns G, the [grain columns](#grain-columns), so that
    no two rows have the same values for G. Every other column depends on the whole
    of G, or on a part of it.

    A *measure* has to depend on the whole of G. The delivery costs above depend on
    the receipt number alone, and that is why their sum is wrong.

    Varda checks the columns, not the sentence, and can't see that a measure
    belongs to something bigger. [Design
    notes](design.md#why-the-grain-sentence-is-not-checked-against-the-columns) says
    why.

    Source: [Kimball,
    grain](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/grain/)

??? note "Compared with a database"

    What the primary key says without words. The difference: here you choose it
    first, as a sentence. The key columns follow from it, and so do the numbers that
    may be in the table.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Grain&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Grain columns

The same grain as columns. The dimensions and numbers, such as an order number, that together identify a row. Never a measure.

```yaml
fact: Sale
grain: one row per product per line of a sales receipt
grain_columns: [order_number, product]
```

The sentence is for people. The columns are for the database, which can then refuse
a row that is loaded twice.

**Use** as few as are needed. The store of a sale isn't in the list, because the
receipt number already decides the store.

**The mistake to watch for** is to add a column to get rid of an error. The
database refuses a second row for receipt 1001 and *Tulip bulbs*, so somebody adds
the date to the list. The error is gone. But when the same sales are now loaded
again with another date, they are in the table twice, and so is the money. Find out
why there are two rows. Either something was loaded twice, or a receipt really can
have two lines for one product, and then the line number belongs in the grain.

**How to do it:** [Grain: what one row is](concepts.md#grain-what-one-row-is).

!!! abstract "Formal definition (Relational theory: key)"

    A *candidate key* K of a table R: no two different rows of R have the same
    values for K, and that is no longer true if you leave out a column of K.

    ```sql
    UNIQUE ("order_number", "product_key")
    ```

    Varda makes this constraint, or the query that finds the duplicates. It can't
    see that a column is superfluous, as that depends on the rows. The columns have
    to be dimensions or degenerate dimensions ([V204](reference/rules.md#v204)), and
    filled in ([V207](reference/rules.md#v207)): in SQL, two rows with an empty value
    in the key don't count as equal.

    Source: E. F. Codd, [A Relational Model of Data for Large Shared Data
    Banks](https://doi.org/10.1145/362384.362685) (1970)

??? note "Compared with a database"

    A composite primary key. The difference: a row has no number of its own that
    identifies it. With such a number a row that is loaded twice looks like two rows.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Grain%20columns&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Fact type

When a row is written: once per event, once per period, or once per process and then updated. It is not about the subject.

One subject can have a table of each type. For a warehouse:

| Type | A row is | Example |
| --- | --- | --- |
| Transaction | one event, written once | 12 pieces came in at 10:41 |
| Periodic snapshot | the state at the end of a period | 480 pieces in stock on 14 March |
| Accumulating snapshot | one process, updated at each step | order 77: ordered, packed, sent |
| Factless | something that happened, without a number | a product was on offer in week 11 |

**Choose** *transaction* if you can: it has the most detail. Add a periodic
snapshot when people ask for a level at a moment, such as stock or a balance. Use
an accumulating snapshot to measure the time between steps.

**The mistake to watch for** is a periodic snapshot with only the rows that
changed. A product that wasn't sold on 14 March then has no row for that day, and
the total stock of that day is too low. Write a row for each product and store,
every day, also when nothing happened.

**How to do it:** [`fact_type`](reference/fields.md#fact_type) lists the choices.

!!! abstract "Formal definition (Kimball: types of fact table)"

    - *Transaction*: a row exists only if the event took place. Rows are added and
      not changed.
    - *Periodic snapshot*: a row for every combination of period and members, also
      without activity. Its measures are often
      [semi-additive](#additivity) over time.
    - *Accumulating snapshot*: a row for each pass through a process with a
      beginning and an end, with a date for every milestone. Rows are updated.
    - *Factless*: no measures. The row itself is the information, and you count rows.

    Varda makes the same SQL for each. A fact without measures has to say that it
    is factless ([V706](reference/rules.md#v706)), unless it is an accumulating
    snapshot with dates.

    Source: Kimball,
    [transaction](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/transaction-fact-table/),
    [periodic snapshot](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/periodic-snapshot-fact-table/),
    [accumulating snapshot](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/accumulating-snapshot-fact-table/),
    [factless](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/factless-fact-table/)

??? note "Compared with a database"

    A log of events, a daily count, or an order that moves through its stages. The
    difference: an operational system has one order table that does all of it. Here
    each way of writing has a table of its own.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Fact%20type&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Meaning

What a row stands for, as a link to your vocabulary. Two tables that link to the same term are about the same thing.

```yaml
fact: Shipment
means: acmeo:Shipment
```

A name isn't enough. One department's *shipment* is what a customer ordered,
another's is what one truck carries. The link leads to a definition that people
have agreed on. A column can have a meaning too.

**Use it** if your organization has a vocabulary, for example made with
[termloom](https://mluttikh.github.io/termloom/). Without one, write a good
description and leave this empty.

**The mistake to watch for** is to link to a term because it has the same name.
The vocabulary's *gross weight* is that of one shipping unit. The column
`total_gross_weight_kg` holds that of all units in a shipment. Linked as the same,
the weights of a shipment and of a pallet get compared. Read the definition, and
write `means: {close: acmeo:grossWeight}` if it is only nearly that.

**How to do it:** [What `means:` can say](binding.md#what-means-can-say).

!!! abstract "Formal definition (RDF: class or property)"

    This isn't part of a star schema. It says how to read the rows as statements in
    RDF. If a table means a class C, each row stands for a member of C. If a column
    means a property p, a row for the thing x with the value v says `x p v`. If it
    means a concept of a SKOS vocabulary, the table is about that concept, and
    nothing follows for its rows.

    ```turtle
    rr:subjectMap [ rr:template "https://example.org/acme/id/shipment/{\"shipment_number\"}" ; rr:class acmeo:Shipment ] ;
    ```

    This only holds for a plain `means:`. With `close`, `related`, `narrow` or
    `broad` Varda records the link and makes no statements from it.

    Source: [RDF Schema](https://www.w3.org/TR/rdf-schema/), and
    [R2RML](https://www.w3.org/TR/r2rml/) for the mapping

??? note "Compared with a database"

    A comment on the table. The difference: it is a link and not text, so a program
    can follow it, and it finds every table with the same meaning.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Meaning&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

## Dimensions through time

### Natural key

How the source recognizes a member, such as a customer number. Facts don't join on it: Varda adds a key of its own for that.

```yaml
dimension: Product
natural_key: sku
attributes:
  sku: text(20)
```

The load uses the natural key to find out whether a product is new or already
known. The facts use `product_key`, a number that Varda adds. So the source can
change its numbers without touching millions of sales.

**Choose** the identifier that the source itself uses. It can be several columns
together, such as a chain and a store number. One of them can be another dimension
that this one refers to: each warehouse numbers its docks from 1, so a dock is known
by its warehouse and a number.

**The mistake to watch for** is something that identifies people today but can
change, such as an e-mail address or a name. A customer with a new address becomes
a second customer, and the sales are split over the two. Take the number that the
source gives.

**How to do it:** [Kinds of column](concepts.md#kinds-of-column). If two sources
each have their own number, see [When one thing has two
identities](concepts.md#when-one-thing-has-two-identities). See also [A key with another
dimension in it](concepts.md#a-key-with-another-dimension-in-it).

!!! abstract "Formal definition (Kimball: natural key)"

    A key that comes from the operational system and follows its rules. In a
    dimension of type 0 or 1 it is unique. In type 2 it is unique for each version:

    ```sql
    UNIQUE ("sku")
    UNIQUE ("customer_id", "valid_from")
    ```

    Kimball distinguishes three keys. The *natural* key is the source's. The
    *surrogate* key names one row. The *durable* key names one member across all its
    versions, also if the natural key changes; see [Joins on](#joins-on).

    Source: [Kimball, natural, durable and supernatural
    keys](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/natural-durable-supernatural-key/)

??? note "Compared with a database"

    The business key, or often the primary key in the source. The difference: here
    it isn't the primary key, and in a dimension with versions it occurs more than
    once.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Natural%20key&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### SCD type

What happens to the old value when something changes: keep it, overwrite it, or add a row. What is overwritten is gone.

SCD stands for *slowly changing dimension*. A customer moves from the Netherlands
to Belgium in June. They bought for 90 in March and for 40 in July. What do the
sales by country say?

| Type | What the table does | Netherlands | Belgium |
| --- | --- | --- | --- |
| 0 | keeps the Netherlands | 130 | 0 |
| 1 | writes Belgium over it | 0 | 130 |
| 2 | adds a row for Belgium, from June | 90 | 40 |

<div class="picture">
--8<-- "docs/pictures/scd-type.svg"
</div>

None of the three is wrong. They answer different questions.

**Choose** type 2 if last year's report has to stay the same. Choose type 1 if only
the present counts, or if changes are mostly corrections. Type 0 is for what never
changes, such as the calendar.

**The mistake to watch for** is to choose type 1 because it is simpler, and to need
the history later. It isn't there any more. You can change to type 2 at any moment,
but only the changes from then on are kept. If you hesitate, choose type 2: you can
always report as if it was type 1.

**How to do it:** [History: what happens when a value
changes](concepts.md#history-what-happens-when-a-value-changes).

!!! abstract "Formal definition (Kimball: slowly changing dimension)"

    For a member m, let a(m, t) be the value of an attribute at time t. Type 0
    stores the first value. Type 1 stores the value at this moment. Type 2 stores a
    row for each period in which the value stayed the same. The periods of one
    member are closed at the start, open at the end, and don't overlap. So at each
    moment at most one version is in force. A fact links to the version of its own
    time.

    ```sql
    "valid_from" TIMESTAMP NOT NULL,
    "valid_to" TIMESTAMP,
    "is_current" BOOLEAN NOT NULL,
    UNIQUE ("customer_id", "valid_from"),
    ```

    `sql/expectations.sql` has queries that find periods that overlap, and a member
    with two current versions. If the fact says which date decides, with `as_of`, it
    also has one that finds links to the wrong version.

    Type 3, a column with the previous value, is
    [`previous_of`](concepts.md#one-step-of-history-in-a-column). Type 7 is
    [Joins on](#joins-on).

    Source: Kimball, [type
    0](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/type-0/),
    [type 1](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/type-1/),
    [type 2](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/type-2/)

??? note "Compared with a database"

    An update, or a history table beside the real one. The difference: with type 2
    the old and the new row are in the same table, and each fact links to the one of
    its time.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20SCD%20type&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

## Links to dimensions

### Dimensions

The dimension tables it links to, each in a role. The same date table can be the order date and the ship date.

A shipment has a shipper and a consignee. Both are companies, so both link to
*Party*:

```yaml
fact: Shipment
dimensions:
  shipper: {to: Party}
  consignee: {to: Party}
```

The word before the colon is the role, and it becomes the column. If the role is
the name of the table, `carrier: Carrier` is enough.

**Add** each description that has one value for a row. If a row can have several,
such as the segments of a customer, you need a [bridge](#bridge).

**The mistake to watch for** is to make a table for each role: one with shippers
and one with consignees. A company that does both is then in two tables. A new
address gets corrected in one of them, and nobody sees that it is one company. Make
one table, and link to it twice.

**How to do it:** [Kinds of column](concepts.md#kinds-of-column).

!!! abstract "Formal definition (Kimball: role-playing dimension)"

    One physical dimension that a fact references several times, each by a foreign
    key of its own. Each foreign key is a separate role, and a query joins the table
    once for every role it uses.

    ```sql
    FOREIGN KEY ("shipper_key")
        REFERENCES "mart"."dim_party" ("party_key"),
    FOREIGN KEY ("consignee_key")
        REFERENCES "mart"."dim_party" ("party_key"),
    ```

    Source: [Kimball, role-playing
    dimensions](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/role-playing-dimension/)

??? note "Compared with a database"

    Foreign keys. The difference: you name the role and the table, and Varda makes
    the column, its type and the constraint.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Dimensions&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Referenced dimensions

Another dimension that this one links to. In a star schema you usually leave it out, and keep its columns in this table.

A city is in a region and a country. There are two ways to say it. Usually you give
*City* the columns `region` and `country`. With a reference, *Region* and *Country*
are tables of their own:

```yaml
dimension: City
dimensions:
  region: Region
  country: Country
```

**Use it** if the other table has a life of its own: a fact also links to it
directly, or somebody else maintains it. Otherwise put the columns in this table.

**The mistake to watch for** is to split a table because values repeat. The brand
*Fernhill* is in 400 rows of *Product*, so somebody makes a table *Brand*, and one
for *Category*. That saves little space, and from then on everybody who makes a
report has to join four tables instead of two. Let the values repeat.

**How to do it:** [Hierarchies](concepts.md#hierarchies-how-a-dimension-is-drilled)
shows a path through a reference, and `examples/snowflake` has all of it.

!!! abstract "Formal definition (Kimball: outrigger or snowflaked dimension)"

    A foreign key from one dimension to another. An *outrigger* is a single such
    reference, for example to a date. A dimension is *snowflaked* if its hierarchy is
    normalized: each level has a table, with a foreign key to the next.

    ```sql
    CREATE TABLE "mart"."dim_city" (
        FOREIGN KEY ("region_key")
            REFERENCES "mart"."dim_region" ("region_key"),
    ```

    Both hold the same information as one wide table. Kimball allows an outrigger
    now and then, and advises against a snowflake.

    Source: Kimball,
    [outriggers](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/outrigger-dimension/),
    [snowflaked dimensions](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/snowflake-dimension/)

??? note "Compared with a database"

    A normalized design, where each thing is stored in one place. The difference is
    the purpose. Normalizing protects data that people change all day. These tables
    are filled by a load and read by reports, so few joins matter more.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Referenced%20dimensions&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Required

Yes, unless you say no. Link a missing customer to a row called "unknown". A report that joins the tables then keeps the row.

Somebody pays in cash, and nobody knows who they are. Add one row to *Customer* with
the name *Unknown*, and let such a sale link to that. A report by customer then has
a line *Unknown*, and its total is right.

**Say no** only where an empty link has a meaning of its own and people know it. The
manager of the highest director is an example.

**The mistake to watch for** is to leave the link empty because the customer isn't
known. Sales are 130, of which 40 without a customer. A report by country joins
*Sale* with *Customer*, and an ordinary join leaves out the rows without a customer.
The report says 90, and nothing shows that something is missing.

**How to do it:** [Kinds of column](concepts.md#kinds-of-column). Varda doesn't make
the row *Unknown*; add it in your load.

!!! abstract "Formal definition (SQL: NOT NULL)"

    ```sql
    "customer_key" INTEGER NOT NULL,
    ```

    A `FOREIGN KEY` alone doesn't ask for a value: it accepts `NULL`. A comparison
    with `NULL` is neither true nor false, so an inner join never returns that row.
    `NOT NULL` together with the foreign key says that each row has exactly one member.

    Varda gives a warning for a fact with an optional reference
    ([V408](reference/rules.md#v408)). For another column, `required: true` also
    makes it `NOT NULL`.

    Source: [Kimball, nulls in fact
    tables](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/fact-table-null/),
    and [PostgreSQL on
    constraints](https://www.postgresql.org/docs/current/ddl-constraints.html)

??? note "Compared with a database"

    `NOT NULL`. The difference: instead of allowing an empty value for *not known*,
    you make a member that says so.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Required&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Joins on

Which version of the member a row leads to: as it was at the time, unless you choose otherwise, or as it is now.

The customer from [SCD type](#scd-type) moved to Belgium in June. With the normal
link, the sale of March counts for the Netherlands. *Which country are our customers
in now, and what did they buy in total?* is another question. For that a sale has a
second link, to the customer and not to a version:

```yaml
fact: Sale
dimensions:
  customer: Customer
  customer_durable:
    to: Customer
    joins_on: durable_key
```

**Use it** if people ask both questions, and the dimension is of type 2. Give that
dimension `durable_key: true`. If they only ask about the present, type 1 is
simpler.

**The mistake to watch for** is to join on the durable key alone. This customer has
two versions, so each sale is found twice, and 130 becomes 260. Always ask for the
current version too:

```sql
SELECT c."country", sum(s."net_amount")
FROM "mart"."fct_sale" AS s
JOIN "mart"."dim_customer" AS c
  ON c."customer_durable_key" = s."customer_durable_key"
 AND c."is_current"
GROUP BY c."country"
```

**How to do it:** [Reporting as it was, and as it is
now](concepts.md#reporting-as-it-was-and-as-it-is-now).

!!! abstract "Formal definition (Kimball: type 7)"

    A fact with two foreign keys to one type-2 dimension. The surrogate key names one
    version: the one of the time of the fact. The durable key names the member, that
    is, the set of all its versions. With the condition that the version is the
    current one, the second leads to one row again.

    ```sql
    UNIQUE ("customer_durable_key", "valid_from")
    -- customer_durable_key references dim_customer.customer_durable_key, a durable
    -- key: it names an entity rather than one row, so no FOREIGN KEY can name it,
    ```

    `sql/assertions.sql` checks that each value belongs to some version.

    Source: [Kimball, type
    7](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/type-7/)

??? note "Compared with a database"

    A foreign key to something other than the primary key. The difference: the value
    occurs once for each version, so the database can't check it, and a join on it
    alone returns several rows.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Joins%20on&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

## Numbers in a fact

### Degenerate dimensions

A number that rows share, such as an order number, with nothing more to say about it. It stays in the fact, without a table.

```yaml
fact: Sale
degenerate_dimensions:
  order_number: text(20)
```

The three rows of receipt 1001 have the same `order_number`. You use it to see what
was bought together, and to find the receipt in the source.

**Use it** for the number of an order, a receipt, a ticket or a shipment. If there
is more to say about it, and it doesn't fit in a dimension that you already have,
make a dimension of it.

**The mistake to watch for** is to make a dimension with only that number in it. It
gets a row for almost every row of the fact, and each query needs one more join.
Nobody gets anything in return.

**How to do it:** [Kinds of column](concepts.md#kinds-of-column). What *is* the same
for the whole order, such as the customer, you say in [Goes with
it](#goes-with-it).

!!! abstract "Formal definition (Kimball: degenerate dimension)"

    A dimension key in a fact table without a dimension table. It is part of what you
    group by, and often of the [grain](#grain-columns), and has no foreign key.

    ```sql
    "order_number" VARCHAR(20) NOT NULL,
    ```

    *Degenerate* is used as in mathematics: the simplest case, in which nothing is
    left but the key. It isn't a judgement.

    Source: [Kimball, degenerate
    dimensions](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/degenerate-dimension/)

??? note "Compared with a database"

    The foreign key from an order line to its order. The difference: there is no
    order table at the other end. Its columns moved into dimensions of their own, such
    as the customer and the date.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Degenerate%20dimensions&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Goes with it

What is the same in every row with this number, such as the customer of an order. Varda writes a query that finds exceptions.

All rows of receipt 1001 have the same customer, date and store. In the table you
can't see that this is a rule. Say it at the number:

```yaml
fact: Sale
degenerate_dimensions:
  order_number:
    type: text(20)
    determines: [customer, date, store]
```

**Use it** if the number stands for a thing without a table of its own, such as an
order, and other columns say something about that thing. A dimension can have it too:
a delivery's dock determines its warehouse.

**The mistake to watch for** is to declare what happens to be so in today's rows.
Until now every order came from one store, so somebody adds the store. A year later
an order comes from two stores, which is allowed, and the check reports a mistake
that isn't one. Ask somebody who knows whether it can ever be different.

**How to do it:** [What goes with a
number](concepts.md#what-goes-with-a-number).

!!! abstract "Formal definition (Relational theory: functional dependency)"

    X → Y: for all rows r and s, if r and s have the same value for X, they have the
    same value for Y. Here X is the number, and Y each of the columns you list.

    SQL has no constraint for this. Varda writes a query for each column, and it
    should return nothing:

    ```sql
    SELECT "order_number", count(*) AS "dependents"
    FROM (
      SELECT DISTINCT "order_number", "customer_key"
      FROM "mart"."fct_sale"
      WHERE "order_number" IS NOT NULL
        AND "customer_key" IS NOT NULL
    ) AS "pairs"
    GROUP BY "order_number"
    HAVING count(*) > 1;
    ```

    The number is only a part of the grain here, so the table isn't in second normal
    form. In a fact table that is normal. A hierarchy that is `strict` makes the same
    claim for the levels of a dimension.

    Source: [Functional
    dependency](https://en.wikipedia.org/wiki/Functional_dependency)

??? note "Compared with a database"

    The columns that would be in an order table. The difference: there is no such
    table, so you say which columns would have been in it.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Goes%20with%20it&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Measures

The numbers you want to add up, average or compare, each with its unit. A house number is a number, but not a measure.

```yaml
fact: Sale
measures:
  quantity: {type: integer, unit: count, additivity: additive}
  net_amount: {type: "decimal(18,2)", unit: EUR, additivity: additive}
```

**Use it** for what is measured or counted in each row. A number that you filter or
group by, such as a size or a year, belongs in a dimension.

**The mistake to watch for** is one column with two units. Some amounts are in euros
and some in dollars, and their sum is a number without a meaning. No database
complains. Keep two amounts instead: the original one, which gets its unit from the
currency in its row, and one in a single currency, converted in the load.

```yaml
fact: Sale
degenerate_dimensions:
  currency:
    type: text(3)
    required: true
    description: The ISO 4217 code of the currency the customer paid in.
measures:
  paid_amount:
    type: decimal(18,2)
    unit: {from: currency}
    additivity: additive
    description: What the customer paid, in the currency of the sale.
  paid_amount_eur:
    type: decimal(18,2)
    unit: EUR
    additivity: additive
    description: The same amount, at the exchange rate of the day of the sale.
```

The currency can be a dimension with a table of its own too. Add up or compare `paid_amount` only for rows with the same currency. Counting rows is
always fine. The rate and the day you choose are part of what `paid_amount_eur` means,
so say them in its description.

**How to do it:** [`varda edit`](getting-started.md#write-it-in-a-form-instead), or
[the fields of a measure](reference/fields.md#a-measure).

!!! abstract "Formal definition (Kimball: facts)"

    A numeric value that depends on the whole [grain](#grain): a function from the
    grain to numbers of one unit. Kimball calls these numbers the *facts*.

    ```sql
    "quantity" INTEGER NOT NULL,
    "net_amount" NUMERIC(18, 2) NOT NULL,
    ```

    Each needs its [additivity](#additivity). A decimal number without digits gets a
    warning ([V707](reference/rules.md#v707)), as the database would then choose how
    much it rounds. Varda
    warns about a unit that is none, such as `currency` ([V712](reference/rules.md#v712)),
    but doesn't check that a value has the unit you say. If each row has its own,
    it writes a query that finds amounts without one.

    Source: [Kimball, facts for
    measurement](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/facts-for-measurement/)

??? note "Compared with a database"

    Numeric columns. The difference: not every number is a measure. A key, a year and a
    house number are numbers that nobody adds up.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Measures&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }

### Additivity

Over which dimensions you may add the numbers up. A wrong sum gives no error, only a wrong number. So the model has to say it.

Pieces in stock at the end of each day, in two stores:

| | Monday | Tuesday |
| --- | --- | --- |
| Amsterdam | 480 | 455 |
| Rotterdam | 120 | 120 |

Over the stores you may add up: on Tuesday there are 575 pieces. Over the days you
may not: there were never 935 pieces in Amsterdam.

| | You may add up | Example |
| --- | --- | --- |
| Additive | over every dimension | an amount, a quantity |
| Semi-additive | over some, usually not over time | stock, a balance, a number of employees |
| Non-additive | over none | a price per piece, a percentage, a temperature |

**To choose,** take two rows, and ask for each dimension: *if only this differs, is
the sum the right total?*

**The mistake to watch for** is to call a level additive because you can add it up.
The report on March then adds 31 days of stock, and is about thirty times too high.
Make it semi-additive over the date, and say what to take instead: the `last` value,
for example.

```yaml
fact: Inventory
measures:
  quantity_on_hand:
    additivity: semi_additive
    not_additive_over: date
    aggregate: last
```

A percentage can't be added up, and the average of percentages is mostly wrong too.
Store the two numbers it is made of, and divide after adding up.

**How to do it:** [Additivity](concepts.md#additivity-is-the-expensive-one).

!!! abstract "Formal definition (Kimball: additive, semi-additive and non-additive facts)"

    A measure m is additive over a dimension D if, for each fixed choice of the other
    dimensions, the value for a group of members of D is the sum of the values of
    those members. *Additive*: over every dimension of the table. *Semi-additive*:
    over some of them. *Non-additive*: over none.

    In research this belongs to *summarizability* (Lenz and Shoshani, 1997).

    It is a statement about the meaning of the number, so no constraint can check it.
    Varda asks for it with each measure, and passes it on: to the site, the SQL
    comments and AI assistants. If `aggregate` is `first` or `last`, there has to be one
    dimension to order by ([V709](reference/rules.md#v709)).

    Source: [Kimball, additive, semi-additive and non-additive
    facts](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/additive-semi-additive-non-additive-fact/)

??? note "Compared with a database"

    Nothing. A database adds up any numeric column that you ask it to, and that is
    exactly why the model has to say it.

[Not clear?](https://github.com/mluttikh/varda/issues/new?title=Not%20clear%3A%20Additivity&body=What%20did%20you%20want%20to%20know%2C%20and%20what%20was%20unclear%3F%0A%0A){ .not-clear target="_blank" rel="noopener" }
