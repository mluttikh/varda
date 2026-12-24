# Does an assistant write better SQL with `varda mcp`?

31 questions about two of the examples, `logistics` and `retail`, each with the
SQL that answers it. A model gets each question in three ways:

| | What it can read |
| --- | --- |
| `schema` | The tables, columns, types, keys and checks: what a database says of itself |
| `comments` | The same, and the comments that `varda generate` sets in the database |
| `tools` | The same as `schema`, and the two tools of `varda mcp` |

The SQL it writes runs on made-up rows in DuckDB. It is right when its rows are
those of the right SQL. The order of rows and of columns doesn't matter, and
neither does a column too many. No model judges another.

22 questions have a `trap`: the query somebody writes who has only the names to
go by. It runs, and gives other rows. The other 9 are controls, which names are
enough for. They show whether the tools get in the way.

```console
pip install duckdb anthropic
python bench/ask.py                                  # what it would cost
python bench/ask.py --run --model claude-opus-5-6    # costs money
```

`--run` stops at `--budget`, 5 dollars unless you say otherwise, give or take
the few questions under way. A run that stopped goes on when you start it again.
The answers are kept in `bench/results/`, which git ignores.

Three things to know when you read a result:

- **The names in the examples are good ones.** A strong model may avoid most
  traps by itself, so the difference can be small. In a database with names such
  as `T_SHP.DIR_CD` it would be larger.
- **The questions were written by who wrote the tools.** They were fixed before
  any model saw them, but they are about what varda says.
- **A difference smaller than the ranges in the report is no difference.** Each
  question is asked three times, and three answers to one question are more alike
  than answers to three questions, so the true ranges are wider still.

`tests/test_bench.py` checks the questions without asking any model: that each
right query runs, and that the rows tell each trap from it.
