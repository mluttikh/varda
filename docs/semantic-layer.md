# Semantic layer, ontology, context layer: where varda fits

Many products now promise that an AI assistant will understand your data. They use
new words for it, and not all in the same way. This page says what the words
mostly mean, which part of it varda does, and when you need something else.

**In short:** varda holds what people decided about the tables: what a row is, how
tables join, what may be summed, what a code means. It checks that, and gives it to
people, databases and AI assistants. It doesn't calculate, so it is no semantic
layer. It can stand beside one.

## The words

| Word | What it mostly means | In varda |
| --- | --- | --- |
| **Semantic layer** | Metrics, dimensions and joins, defined once. A program makes the SQL from them. Cube, MetricFlow, Snowflake's semantic views and Databricks' metric views are examples | The same facts, dimensions and joins, and which sums are allowed. No metrics, and no program that runs a query |
| **Ontology** | In the standards (SKOS, OWL): concepts and how they relate. In some products: business objects linked to tables, sometimes with actions | The link from a table, a column or a code to a term, with `means:`. The terms are [in a vocabulary](binding.md), for example one made with [termloom](https://mluttikh.github.io/termloom/) |
| **Context layer** | All that an assistant needs to know besides the data: meaning, rules, metrics, who may see what | What is known about the tables, through [`varda mcp`](agents.md). Nothing about who may see what |
| **Context graph** | Mostly: a record of decisions, so that an earlier one can be found again. Some use it for any graph that feeds an assistant | Only for the model itself. It is in Git, so its history says who changed what |

## With a semantic layer

A semantic layer answers *what was the revenue per region*, and sees to it that
everybody gets the same number. varda makes sure that the tables below it are
right, and says what they hold. What varda has, and what you should look for in such a layer:

- **the grain**, as a sentence and as columns, with a query that tests it
- **why** a measure may not be summed over the date, and what to take instead
- **how history is kept**, and which key leads to which version
- **what each code means**, and which term of the vocabulary it is

You need a semantic layer as well when many reports must share one calculation, such
as a margin or a growth rate. varda can't describe a ratio yet.

[Apache Ossie](https://github.com/apache/ossie) is a format to exchange such models
between products. varda can't write it yet. It has no place for a semi-additive
measure at this moment, so a stock level would arrive as a number that anyone may
sum over the days.

## With a vocabulary

A table file says what a column holds *in this mart*. A vocabulary says what a word
means *in the whole company*, for all marts. Keep them apart, and link them: then a
definition is written once. [Terms and data
together](https://mluttikh.github.io/termloom/getting-started/with-data/) shows both
on one example.

Start with the tables. What helps an assistant write the right SQL is first of all
the grain, the joins, the sums and the codes: a
[benchmark of 109 data sets](https://arxiv.org/abs/2612.10226) found that those matter
more than a rich set of concepts. We [tested varda itself](agents.md#does-it-help) too.

## When something else fits better

| What you need | What fits better |
| --- | --- |
| One place that calculates every metric, for all reports | A semantic layer, such as Cube, MetricFlow or the one in your data platform |
| A list of all tables in the company, found by scanning databases | A data catalogue, such as DataHub or OpenMetadata |
| Rules about who may see which rows | Your database or data platform |
| Loading and transforming the data | dbt, SQLMesh or your own code |
| A guess at what undocumented tables mean | Tools that draft a model from query history. Let somebody check the result: varda's import doesn't guess, and lists what it couldn't know |
