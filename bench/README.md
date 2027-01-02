# Does an assistant write better SQL with `varda mcp`?

56 questions, each with the SQL that answers it. 31 are about two of the
examples, `logistics` and `retail`. The other 25 are about `marts/energy`, a harder
mart made for this: sixteen tables with names such as `F_USG_DLY.BAS_CD`, and 11
questions that need two facts. A model gets each question in three ways:

| | What it can read |
| --- | --- |
| `schema` | The tables, columns, types, keys and checks: what a database says of itself |
| `comments` | The same, and the comments that `varda generate` sets in the database |
| `tools` | The same as `schema`, and the tools of `varda mcp` |

The SQL it writes runs on made-up rows in DuckDB. It is right when its rows are
those of the right SQL. The order of rows and of columns doesn't matter, and
neither does a column too many. No model judges another.

41 questions have a `trap`: the query somebody writes who has only the names to
go by. It runs, and gives other rows. The other 15 are controls, which names are
enough for. They show whether the tools get in the way.

```console
pip install duckdb anthropic
python bench/ask.py                                  # what it would cost
python bench/ask.py --run --model claude-opus-5-6    # costs money
```

`--projects energy` asks only the questions about that mart.

With a Claude plan and [Claude Code](https://code.claude.com/docs) you need no
credit for the API:

```console
python bench/ask.py --run --model claude-haiku-5-5 --through claude-code
```

The model then gets the same words, none of Claude Code's own tools and none of
your settings, and the real `varda mcp`. It counts towards the limits of your
plan, and stops when 90% of one is used (`--most`). The dollars it reports are
what the API would have asked. Results of the two ways are kept apart.

`--run` stops at `--budget`, 5 dollars unless you say otherwise, give or take
the few questions under way. A run that stopped goes on when you start it again.
The answers are kept in `bench/results/`, which git ignores. When nothing can
be answered, because there is no credit or no sign-in, it stops at once.

Five things to know when you read a result:

- **The names in the examples are good ones.** A strong model may avoid most
  traps by itself, so the difference can be small. That is what the energy mart
  is for.
- **The questions were written by who wrote the tools.** They were fixed before
  any model saw them, but they are about what varda says.
- **A difference smaller than the ranges in the report is no difference.** Each
  question is asked three times, and three answers to one question are more alike
  than answers to three questions, so the true ranges are wider still.

- **A row too many is wrong.** *How many shipments did each carrier move?* gives
  no row for a carrier with none. A model that lists it with a 0 gets it wrong,
  though many people would be happy with it. Look at the wrong answers before
  you draw a conclusion.
- **A month in another form is wrong too.** *For each month* expects `2025-03`, as
  the mart has it, and not `2025-03-01`.

## Results

### `logistics` and `retail`

| When | Model | Through | Times | `schema` | `tools` |
| --- | --- | --- | --- | --- | --- |
| 2026-12-24 | Haiku 5.5, medium effort | Claude Code | 3 | 83 of 93 (89%) | 91 of 93 (98%) |

| Question | `schema` | `tools` | What went wrong |
| --- | --- | --- | --- |
| `carrier-february` | 0/3 | 3/3 | A carrier too many, with 0 shipments |
| `online` | 0/3 | 3/3 | Looked for *online* in the store's name |
| `monday` | 1/3 | 3/3 | Counted only the outbound shipments |
| `fiscal-quarter` | 2/3 | 3/3 | Looked for `Q2`, and it is written `FY25-Q2` |
| `dutch` | 2/3 | 2/3 | A carrier too many, with 0 shipments |
| `segment-revenue` | 3/3 | 2/3 | Took the segments of today, and not those at the sale |

The other 25 were right every time, both ways. `comments` was not asked.

### `energy`

2 January 2027, medium effort, through Claude Code, 3 times:

| Model | `schema` | `tools` | A question costs |
| --- | --- | --- | --- |
| Haiku 5.5 | 64 of 75 (85%) | 71 of 75 (95%) | $0.0007 and $0.0014 |
| Sonnet 5.6 | 64 of 75 (85%) | 75 of 75 (100%) | $0.0087 and $0.0170 |
| Opus 5.6 | 64 of 75 (85%) | 75 of 75 (100%) | $0.0152 and $0.0272 |

| Question | `schema`: Haiku, Sonnet, Opus | What went wrong |
| --- | --- | --- |
| `customers-invoiced` | 0/3, 0/3, 0/3 | Counted our own buildings as customers, which no name tells |
| `estimated` | 0/3, 1/3, 0/3 | Took code 2 for an estimate, and it is 3 |
| `used-and-billed` | 3/3, 0/3, 2/3 | Left out code `W`, district heat |
| `use-by-district` | 3/3, 0/3, 3/3 | The same |
| `grid-fee-and-total` | 1/3, 3/3, 3/3 | Took code 10 for the grid fee, and it is 20 |
| `owed-by-quarter` | 1/3, 3/3, 3/3 | Took the first month of the quarter, and not the last |
| `heat-peak` | 2/3, 3/3, 3/3 | Took all connections |
| `invoices-by-month`, `paid-by-month` | 3/3, 3/3, 1/3 each | Right numbers, with the month as a date |

With the tools only Haiku went wrong, 4 times, and each time in the same way. The
description of the invoices says to leave out our own use in a question about
how many *customers* there are. Haiku left it out when it counted *invoices* as
well: 3 times in `calls-and-invoices` and once in `invoices-by-month`.

**Nobody counted an amount twice.** In the 198 answers to the 11 questions that
need two facts, no wrong number came from a join that repeats rows, with the tools
or without. So these questions give no reason for `varda mcp` to warn about it.

The wording of six questions changed before this run: three before any model had
seen them, and three after a first pass by Haiku, as they could be read in two
ways. The answers to those three were thrown away. Haiku's first pass over the
other 22 counts as its first time.

`tests/test_bench.py` checks the questions without asking any model: that each
right query runs, and that the rows tell each trap from it.
