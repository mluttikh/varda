"""Ask an AI model for SQL, with and without what ``varda mcp`` says.

The question it answers: does an assistant get the right SQL more often when
it can ask the project what the tables mean? Each question of
``questions.yaml`` is put to a model in three ways:

``schema``
    With the tables, columns, types, keys and checks: what a database says of
    itself.
``comments``
    The same, and the comments ``sql/comments.sql`` sets, as some teams stop
    there.
``tools``
    The same as ``schema``, and the two tools of ``varda mcp``.

The SQL that comes back runs on made-up rows, and its rows are compared with
those of the right SQL. No model judges another.

    python bench/ask.py                                  # what it would cost
    python bench/ask.py --run --model claude-opus-5-6    # costs money

It needs `pip install duckdb anthropic`, and a sign-in for the Claude API.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import dataclasses
import functools
import importlib
import itertools
import json
import math
import pathlib
import re
import sys
import threading
from collections import defaultdict
from typing import TYPE_CHECKING, Any, Protocol

import duckdb
import yaml

from varda import api, gen_comments, gen_sql, mcp

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

HERE = pathlib.Path(__file__).parent
EXAMPLES = HERE.parent / "examples"
ARMS = ("schema", "comments", "tools")

#: Dollars for a million tokens: read, written to the cache, read from it,
#: and written by the model. From platform.claude.com/docs, 2026-12-24.
PRICES = {
    "claude-opus-5-6": (4.0, 5.0, 0.20, 20.0),
    "claude-sonnet-5-6": (2.0, 2.5, 0.10, 10.0),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
}

#: The most calls to the model for one question. More is a model that is lost.
TURNS = 12
#: The most columns whose order is tried: the question named them, in order.
WIDEST = 6
#: How long a query may run, in seconds.
PATIENCE = 20.0
#: How far a number may be from the right one: half a cent.
NEAR = 0.005

SYSTEM = """\
You write SQL for DuckDB. Answer the question with one SELECT statement that \
runs as it is, in one ```sql block. Return exactly the columns that are \
asked for, in that order, and don't round. The data runs until today, and \
you can't look at it. If the question can be read in more than one way, take \
the most likely one.

The database:

"""


# ---------------------------------------------------------------------------
# The questions and the rows
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Question:
    """One question, the SQL that answers it, and a likely mistake."""

    project: str
    id: str
    ask: str
    columns: tuple[str, ...]
    sql: str
    trap: str = ""
    knows: str = ""

    @property
    def text(self) -> str:
        """The question as it is put to a model."""
        columns = ", ".join(self.columns)
        return f"{self.ask}\n\nColumns: {columns}."


def questions() -> list[Question]:
    """Read the fixed list."""
    data = yaml.safe_load((HERE / "questions.yaml").read_text("utf-8"))
    return [
        Question(project, **{**one, "columns": tuple(one["columns"])})
        for project, asked in data.items()
        for one in asked
    ]


class Mart:
    """One example project: its tables with rows in them, and its tools."""

    def __init__(self, name: str) -> None:
        """Read the project and fill its tables."""
        model = api.load(EXAMPLES / name)
        # The example is written for PostgreSQL, and is asked in DuckDB.
        model.registry.options = dataclasses.replace(
            model.registry.options, dialect="duckdb"
        )
        tables = gen_sql.generate(model, "mart", "duckdb")
        self.schema = _bare(tables)
        self.comments = _bare(
            gen_comments.generate(model, dialect_name="duckdb")
        )
        self.answers = mcp.Answers(model)
        self._said: dict[str, str] = {}
        server = mcp.Server(EXAMPLES / name)
        said = mcp.handle(server, {"id": 1, "method": "initialize"}) or {}
        self.instructions = str(said["result"]["instructions"])
        self._base = duckdb.connect()
        self._base.execute(tables)
        self._base.execute((HERE / f"rows_{name}.sql").read_text("utf-8"))
        # What a model writes runs here: it may read the rows and no file.
        self._base.execute("SET enable_external_access = false")
        self._base.execute("SET lock_configuration = true")

    def rows(self, sql: str) -> list[tuple[Any, ...]]:
        """Run one SELECT, and nothing else."""
        found = duckdb.extract_statements(sql)
        if len(found) != 1 or found[0].type != duckdb.StatementType.SELECT:
            msg = "not one SELECT statement"
            raise ValueError(msg)
        cursor = self._base.cursor()
        timer = threading.Timer(PATIENCE, cursor.interrupt)
        timer.start()
        try:
            return cursor.execute(found[0]).fetchall()
        finally:
            timer.cancel()

    def call(self, name: str, given: dict[str, Any]) -> str:
        """Answer a call of a tool, as the server writes it."""
        tools: dict[str, Callable[..., dict[str, Any]]] = {
            "list_tables": self.answers.list_tables,
            "get_table": self.answers.get_table,
        }
        if name not in tools:
            msg = f"There is no tool {name!r}."
            raise mcp.ToolError(msg)
        key = json.dumps([name, given], sort_keys=True)
        if key not in self._said:
            answer = tools[name](**given)
            said = json.dumps(answer, ensure_ascii=False, indent=1)
            self._said[key] = said
        return self._said[key]


@functools.cache
def mart_of(name: str) -> Mart:
    """Make a mart once: nothing that is asked of it changes it."""
    return Mart(name)


def _bare(sql: str) -> str:
    """Leave out the remarks: a database does not keep them."""
    lines = [x for x in sql.splitlines() if not x.lstrip().startswith("--")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# ---------------------------------------------------------------------------
# Is it right?
# ---------------------------------------------------------------------------


def same(right: Sequence[Any], given: Sequence[Any]) -> bool:
    """Compare rows: in any order, and with columns moved or to spare."""
    if len(right) != len(given):
        return False
    if not right:
        return True
    wide, wanted = len(given[0]), len(right[0])
    if wide < wanted or wide > WIDEST:
        return False
    return any(
        _matched(right, [[row[i] for i in order] for row in given])
        for order in itertools.permutations(range(wide), wanted)
    )


def _matched(right: Sequence[Any], given: list[list[Any]]) -> bool:
    """Find each right row once among the given ones."""
    left = list(given)
    for row in right:
        at = next((i for i, x in enumerate(left) if _alike(row, x)), None)
        if at is None:
            return False
        del left[at]
    return True


def _alike(right: Sequence[Any], given: Sequence[Any]) -> bool:
    return all(_equal(a, b) for a, b in zip(right, given, strict=True))


def _equal(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is b
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=NEAR)
    except (TypeError, ValueError):
        return str(a).strip() == str(b).strip()


def judge(mart: Mart, question: Question, text: str) -> tuple[str, str]:
    """Say whether an answer is right, and what SQL it held."""
    found = re.findall(
        r"```(?:sql|duckdb)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE
    )
    if not found:
        return "no sql", ""
    sql = str(found[-1]).strip()
    try:
        given = mart.rows(sql)
    except (duckdb.Error, ValueError) as exc:
        return f"fails: {str(exc).splitlines()[0]}", sql
    return "right" if same(mart.rows(question.sql), given) else "wrong", sql


# ---------------------------------------------------------------------------
# Asking
# ---------------------------------------------------------------------------


class Models(Protocol):
    """What answers: the Claude API, or a stand-in for it."""

    def create(self, **request: Any) -> Any:
        """Answer one request."""


@dataclasses.dataclass
class Spent:
    """The tokens of some requests, by what they cost."""

    fresh: int = 0
    stored: int = 0
    reused: int = 0
    written: int = 0

    def add(self, usage: Any) -> None:
        """Count one answer's."""
        self.fresh += usage.input_tokens
        self.stored += usage.cache_creation_input_tokens or 0
        self.reused += usage.cache_read_input_tokens or 0
        self.written += usage.output_tokens

    def dollars(self, model: str) -> float:
        """Say what they cost."""
        fresh, stored, reused, written = PRICES[model]
        total = self.fresh * fresh + self.stored * stored
        total += self.reused * reused + self.written * written
        return total / 1_000_000


def request(mart: Mart, arm: str, model: str, effort: str) -> dict[str, Any]:
    """Write what every call for a question has in common."""
    system = SYSTEM + mart.schema
    if arm == "comments":
        system += "\n\n" + mart.comments
    out: dict[str, Any] = {
        "model": model,
        "max_tokens": 16000,
        "output_config": {"effort": effort},
        "cache_control": {"type": "ephemeral"},
    }
    if arm == "tools":
        system += "\n\n" + mart.instructions
        out["tools"] = [
            {
                "name": tool["name"],
                "description": tool["description"],
                "input_schema": tool["inputSchema"],
            }
            for tool in mcp.TOOLS
        ]
    return {**out, "system": system}


def ask(
    models: Models, mart: Mart, question: Question, common: dict[str, Any]
) -> dict[str, Any]:
    """Put one question to a model, answering its calls of the tools.

    No other model steps in for one that declines, as the Claude API can
    arrange: the answer would be that model's, and this counts one model's.
    """
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": question.text}
    ]
    spent, calls = Spent(), []
    for _ in range(TURNS):
        answer = models.create(**common, messages=messages)
        spent.add(answer.usage)
        if answer.stop_reason != "tool_use":
            text = "".join(b.text for b in answer.content if b.type == "text")
            how, sql = judge(mart, question, text)
            if how == "no sql" and answer.stop_reason != "end_turn":
                how = str(answer.stop_reason)
            break
        messages.append({"role": "assistant", "content": answer.content})
        results = []
        for block in answer.content:
            if block.type == "tool_use":
                calls.append([block.name, block.input])
                results.append(_result(mart, block))
        messages.append({"role": "user", "content": results})
    else:
        how, sql = "never answered", ""
    return {
        "how": how,
        "sql": sql,
        "calls": calls,
        "spent": dataclasses.asdict(spent),
    }


def _result(mart: Mart, block: Any) -> dict[str, Any]:
    """Run one call of a tool; a mistake in it is for the model to mend."""
    said = {"type": "tool_result", "tool_use_id": block.id}
    try:
        return {**said, "content": mart.call(block.name, dict(block.input))}
    except (mcp.ToolError, TypeError) as exc:
        return {**said, "content": str(exc), "is_error": True}


# ---------------------------------------------------------------------------
# A run
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Case:
    """One time one question is asked in one way."""

    question: Question
    arm: str
    time: int

    @property
    def key(self) -> tuple[str, str, int]:
        """What tells it from the others."""
        return (self.question.id, self.arm, self.time)


class Run:
    """All the asking for one model, within a budget, kept in a file."""

    def __init__(
        self, models: Models, args: argparse.Namespace, out: pathlib.Path
    ) -> None:
        """Take who answers, how to ask, and where to keep the answers."""
        self.models = models
        self.args = args
        self.out = out
        self.marts = {q.project: mart_of(q.project) for q in questions()}
        self.cost = 0.0
        self._lock = threading.Lock()

    def cases(self) -> list[Case]:
        """List what is still to ask: a run that stopped goes on."""
        done = {(r["id"], r["arm"], r["time"]) for r in read(self.out)}
        every = [
            Case(q, arm, time)
            for time in range(1, self.args.times + 1)
            for q in questions()
            for arm in self.args.arms
        ]
        return [case for case in every if case.key not in done]

    def one(self, case: Case) -> str:
        """Ask one, and write down what came of it."""
        if self.cost >= self.args.budget:
            return "over budget"
        args, question = self.args, case.question
        mart = self.marts[question.project]
        common = request(mart, case.arm, args.model, args.effort)
        try:
            said = ask(self.models, mart, question, common)
        except Exception as exc:  # noqa: BLE001 — the line failed, not the model
            # Not in the file, so it is not counted as a wrong answer, and
            # the next run asks it again.
            return f"not asked: {type(exc).__name__}: {exc}"
        spent = Spent(**said["spent"])
        dollars = spent.dollars(args.model)
        with self._lock:
            self.cost += dollars
            with self.out.open("a", encoding="utf-8") as file:
                row = {
                    "id": question.id,
                    "arm": case.arm,
                    "time": case.time,
                    "control": not question.trap,
                    **said,
                    "dollars": round(dollars, 6),
                }
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
        return str(said["how"])

    def all(self) -> dict[str, int]:
        """Ask everything that is left, and count what did not get through."""
        failed: dict[str, int] = defaultdict(int)
        with concurrent.futures.ThreadPoolExecutor(self.args.jobs) as pool:
            for how in pool.map(self.one, self.cases()):
                if how.startswith(("not asked", "over budget")):
                    failed[how] += 1
        return failed


def read(path: pathlib.Path) -> list[dict[str, Any]]:
    """Read the answers of a run."""
    if not path.exists():
        return []
    lines = path.read_text("utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def report(rows: Iterable[dict[str, Any]]) -> str:
    """Say how often each way got it right, and where they differ."""
    rows = list(rows)
    lines = ["| | right | traps | controls | a question costs |"]
    lines.append("| --- | --- | --- | --- | --- |")
    for arm in ARMS:
        own = [r for r in rows if r["arm"] == arm]
        if own:
            traps = [r for r in own if not r["control"]]
            plain = [r for r in own if r["control"]]
            cost = sum(r["dollars"] for r in own) / len(own)
            shares = " | ".join(_share(x) for x in (own, traps, plain))
            lines.append(f"| {arm} | {shares} | ${cost:.4f} |")
    lines += ["", "Right, of the times asked, where not always:", ""]
    for name in dict.fromkeys(r["id"] for r in rows):
        own = [r for r in rows if r["id"] == name]
        if any(r["how"] != "right" for r in own):
            by = [
                f"{arm} {_count([r for r in own if r['arm'] == arm])}"
                for arm in ARMS
                if any(r["arm"] == arm for r in own)
            ]
            lines.append(f"- {name}: {', '.join(by)}")
    return "\n".join(lines)


def _count(rows: Sequence[dict[str, Any]]) -> str:
    return f"{sum(r['how'] == 'right' for r in rows)}/{len(rows)}"


def _share(rows: Sequence[dict[str, Any]]) -> str:
    """Give a share with the range it may lie in, 95 times of 100 (Wilson)."""
    if not rows:
        return "-"
    n, z = len(rows), 1.96
    p = sum(r["how"] == "right" for r in rows) / n
    middle = (p + z * z / (2 * n)) / (1 + z * z / n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    spread /= 1 + z * z / n
    return f"{p:.0%} ({middle - spread:.0%} to {middle + spread:.0%})"


# ---------------------------------------------------------------------------
# What it would cost
# ---------------------------------------------------------------------------

#: Letters to a token, on the low side: SQL and JSON have short tokens.
LETTERS = 2.8
#: What a model writes for a question, thinking included: little, and much.
WRITES = (600, 4000)


def estimate(
    model: str, arms: Sequence[str], times: int
) -> tuple[float, float]:
    """Say what a run costs, at least and at most, without asking anything.

    The least is with the cache at work and little thinking. The most is
    with no cache at all, and much thinking.
    """
    low = high = 0.0
    fresh, stored, reused, written = PRICES[model]
    marts = {q.project: mart_of(q.project) for q in questions()}
    for q, arm in itertools.product(questions(), arms):
        mart = marts[q.project]
        steps = rehearsal(mart, q, arm)
        common = request(mart, arm, model, "medium")
        first = len(json.dumps(common)) + len(q.text)
        sizes = [int(n / LETTERS) for n in [first, *steps]]
        seen = list(itertools.accumulate(sizes))
        # Another question of the same project left the start in the cache.
        low += (sum(sizes[1:]) * stored + sum(seen[:-1]) * reused) / 1e6
        low += sizes[0] * reused / 1e6 + WRITES[0] * written / 1e6
        high += sum(seen) * fresh / 1e6 * 1.25 + WRITES[1] * written / 1e6
    return low * times, high * times


def rehearsal(mart: Mart, question: Question, arm: str) -> list[int]:
    """Say how long the answers of the tools are to who looks up it all."""
    if arm != "tools":
        return []
    names = sorted(set(re.findall(r"mart\.\w+", question.sql)))
    tables = sum(len(mart.call("get_table", {"table": n})) for n in names)
    return [len(mart.call("list_tables", {})), tables]


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """Say what a run costs, or do one."""
    parser = argparse.ArgumentParser(
        description="Does an assistant write better SQL with varda mcp?"
    )
    parser.add_argument("--model", choices=PRICES, action="append")
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=ARMS)
    parser.add_argument("--times", type=int, default=3)
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument(
        "--budget", type=float, default=5.0, help="stop at so many dollars"
    )
    parser.add_argument(
        "--run", action="store_true", help="ask, which costs money"
    )
    parser.add_argument("--out", type=pathlib.Path, default=HERE / "results")
    args = parser.parse_args(argv)
    say = sys.stdout.write
    models = args.model or list(PRICES)
    if not args.run:
        n = len(questions()) * len(args.arms) * args.times
        say(f"{n} answers a model. Nothing was asked; --run does.\n")
        for model in models:
            low, high = estimate(model, args.arms, args.times)
            say(f"{model}: between ${low:.2f} and ${high:.2f}\n")
        return 0
    if len(models) != 1 or not args.model:
        parser.error("--run needs one --model")
    args.model = models[0]
    client = importlib.import_module("anthropic").Anthropic(max_retries=5)
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / f"{args.model}-{args.effort}.jsonl"
    run = Run(client.messages, args, out)
    failed = run.all()
    say(report(read(out)) + f"\n\nThis run cost ${run.cost:.2f}.\n")
    for how, count in failed.items():
        say(f"{count} times: {how}\n")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
