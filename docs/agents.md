# Give AI assistants the tables

An AI assistant that writes SQL from names alone guesses: that stock may be
summed over the days of a month, that `shipper_key` is the customer, what `XD`
stands for. The query runs, the number looks reasonable, and nobody sees that
it is wrong. Your project says all of this already. `varda mcp` lets an
assistant ask for it.

It is a small server that speaks the
[Model Context Protocol](https://modelcontextprotocol.io) (MCP), which Claude
Code, Claude Desktop, Visual Studio Code, Cursor and other assistants
understand. The assistant starts it on your own computer. It reads the
project's files, so it never sees a row of data, makes no network calls and
changes nothing.

## Add it to an assistant

**Claude Code**, for yourself:

```console
claude mcp add varda -- varda -C /path/to/your/mart mcp
```

Or for everyone who works in a repository, with a file `.mcp.json` in it:

```json
{
  "mcpServers": {
    "varda": {"command": "varda", "args": ["-C", "/path/to/your/mart", "mcp"]}
  }
}
```

**Other assistants** take the same two things, the command `varda` and the
arguments `-C /path/to/your/mart mcp`. Look for *MCP servers* in their
settings.

The path is the folder with `varda.yaml`. Change a file, and the next answer
has the change. While the project has mistakes, each answer comes with a
warning that names the first one.

## What it can ask

| Tool | What it answers |
| --- | --- |
| `list_tables` | The tables: what a row of each is, what people call it, and its description. With `query`, only the tables some words lead to: a name, another name, a term of the vocabulary in any language, or what a code means. `haulier` finds the carriers, and `cross-dock` the warehouses |
| `get_table` | One table, by its name in the database or in the model |
| `explain` | What a word such as *grain* or *semi-additive* means, or what a rule such as `V204` is for: Varda's own short text, the formal name, and the address of the full explanation. So an assistant doesn't have to make up its own |

What `get_table` says of a table:

- its **grain**, as columns and as a sentence
- its **history**: on a type 2 dimension, which column to count distinct, and
  how to get the present state
- each column's type, role and description, and the **definition** of the term
  it means
- each foreign key's table and column, and how many each side of the
  relationship has
- each measure's unit, whether it may be **summed**, over what not, and what to
  take instead; or the column that holds the unit of each row
- for a value whose [meaning differs per row](concepts.md#when-the-meaning-differs-per-row),
  the columns that say what it is, and the unit of each code
- the unit's [UCUM code and QUDT term](concepts.md#a-unit-that-programs-can-read),
  if it has them, so that an assistant can convert with it
- each **code**, what it stands for, its description, and which other code it is
  a kind of: a Euro pallet is a pallet
- the ways to roll it up, its example rows, and its page on your website
- the vocabulary's **usage rules** for the terms involved, such as *Count
  shipments, not parcels, for shipment volume*

Everything that isn't filled in is left out. So the answers are as good as the
files: an assistant can't know that a measure is a daily position if its
`additivity` says it is additive.

## Write a rule at the number it is about

Some numbers need a rule: *leave out shipments that were cancelled*, or *count
only customers with a contract*. Write it in the `description` of the measure,
even when the column that it needs is in another table:

```yaml
measures:
  days_late:
    description: >-
      Days after the promised day. In a question about how punctual carriers are,
      count only shipments of a Customer where has_delivery_agreement is true. But
      if the question itself names a customer, count all of that customer's shipments.
```

An assistant reads the tables that it seems to need. For *how late are our
carriers?* that isn't *Customer*, so it never sees a rule that is written there.
In that place, a line that points to the measure is enough.

A question such as *how many shipments were there?* counts rows, and has no
measure to read. A rule for that belongs in the `description` of the fact.

Say also when the rule doesn't hold. Otherwise an assistant uses it for a
question that asks for exactly what the rule leaves out. And name what is counted:
a small model took *leave out our own use when you count customers* for a rule about
counting invoices too.

We measured this in a mart of real public tenders, on 31 December 2026, with
Claude Haiku 5.5 and `varda mcp`. The rule was which tenders to count in a
question about competition. Each question was asked three times:

| Right answers | Rule in another table | Rule at the measure, with its exception |
| --- | --- | --- |
| 6 questions that need the rule | 6 of 18 | 18 of 18 |
| 4 questions that don't | 6 of 12 | 12 of 12 |

Six new questions, written before the second run, went right as well, all 18
times.

The same day we did it with two other marts, of trains and of objects in space.
There the rule is about which rows to count, such as *leave out the buses that
replace a train*. It moved to the description of the fact:

| Right answers | Rule in another table, or only in the README | Rule at the fact, with its exception |
| --- | --- | --- |
| 9 questions that need the rule | 8 of 27 | 25 of 27 |
| 3 questions that don't | 9 of 9 | 8 of 9 |

The three wrong answers on the right did follow the rule, and missed something
else in the question. Eight new questions went right all 24 times.

It is one model and three marts, and who wrote the rules wrote the questions.

## With a vocabulary in termloom

`termloom mcp` has the same two tools for tables, with the same names and the same words
in the answers, for every table bound to the vocabulary. It also has the
vocabulary itself: its terms, how they connect, and its articles. varda's
answers go further into one mart. They have definitions, usage rules, history
and example rows, because there may be no other server to ask.

- Work in one mart, or have no termloom vocabulary: `varda mcp`.
- Work across several marts, or on the vocabulary: `termloom mcp`.
- Both at once is fine. An assistant keeps them apart by the name you gave each.

See [Give AI assistants the vocabulary](https://mluttikh.github.io/termloom/guides/engineers/agents/)
in termloom's documentation.

## Does it help?

Yes, most of all in a database with short names. The source has a fixed list of
questions to measure that with, in
[`bench/`](https://github.com/mluttikh/varda/tree/main/bench). A model answers
each one with and without the tools, and the SQL it writes runs on made-up
rows.

### With names that say little

A made-up energy supplier has sixteen tables with names such as `F_USG_DLY.BAS_CD`.
On 2 January 2027 three models answered 25 questions about it, each three times:

| Right answers | Claude Haiku 5.5 | Claude Sonnet 5.6 | Claude Opus 5.6 |
| --- | --- | --- | --- |
| The tables, as a database shows them | 64 of 75 (85%) | 64 of 75 (85%) | 64 of 75 (85%) |
| The same, with `varda mcp` | 71 of 75 (95%) | 75 of 75 (100%) | 75 of 75 (100%) |

- **A stronger model didn't do better without the tools.** What it lacks isn't skill.
  Nobody can see that code 3 is an estimate, that `W` is heat, or that the
  company's own buildings are no customers.
- 4 of Opus's 11 wrong answers had the right numbers and wrote the month as
  `2025-03-01` instead of `2025-03`. Without those it is 68 of 75.
- The 4 wrong answers with the tools were all Haiku's, and had one cause: a usage
  rule about counting customers, which it also used when it counted invoices.
- An answer cost about twice as much: for Opus 5.6 $0.027 and not $0.015.
- No model added up an amount twice where a question needs two facts.

It is a mart of our own making, and who wrote the tables wrote the questions.

### With clear names

The first result is from 24 December 2026: Claude Haiku 5.5, a small model, on
31 questions, each asked three times. It had `list_tables` and `get_table`, as
`explain` came later.

| | Right | Questions with a trap | Easy questions |
| --- | --- | --- | --- |
| The tables, as a database shows them | 83 of 93 (89%) | 61 of 66 | 22 of 27 |
| The same, with `varda mcp` | 91 of 93 (98%) | 64 of 66 | 27 of 27 |

It helped where a name says too little. *What did our online stores sell?* went
wrong every time without the tools, because no store has *online* in its name.
With them it went right every time: an online store is one without a region.

Read it as a good sign, and not as proof:

- With the tools it did better on 4 questions, worse on 1, and the same on 26.
- 5 of the 12 wrong answers only listed a carrier too many, with 0 shipments.
  Without those it is 6 wrong against 1.
- The names in the examples are clear ones, and the model avoided most traps by
  itself.
- An answer with the tools took 6 seconds and not 4.5, and cost almost three
  times as much: $0.0012 and not $0.0004.

You can repeat it on your own Claude plan: see the
[README of `bench/`](https://github.com/mluttikh/varda/tree/main/bench#readme).
