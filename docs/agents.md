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
- the unit's [UCUM code and QUDT term](concepts.md#a-unit-that-programs-can-read),
  if it has them, so that an assistant can convert with it
- each **code**, what it stands for, and which other code it is a kind of: a
  Euro pallet is a pallet
- the ways to roll it up, its example rows, and its page on your website
- the vocabulary's **usage rules** for the terms involved, such as *Count
  shipments, not parcels, for shipment volume*

Everything that isn't filled in is left out. So the answers are as good as the
files: an assistant can't know that a measure is a daily position if its
`additivity` says it is additive.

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

The source has a fixed list of questions to measure that with, in
[`bench/`](https://github.com/mluttikh/varda/tree/main/bench). A model answers
each one with and without the tools, and the SQL it writes runs on made-up
rows.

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
  itself. A database with names such as `T_SHP.DIR_CD` was not measured.
- An answer with the tools took 6 seconds and not 4.5, and cost almost three
  times as much: $0.0012 and not $0.0004.

You can repeat it on your own Claude plan: see the
[README of `bench/`](https://github.com/mluttikh/varda/tree/main/bench#readme).
