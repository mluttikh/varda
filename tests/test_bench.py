"""The questions of ``bench/``, without asking any model.

That each right SQL runs, that the likely mistake gives other rows, and that
the asking, counting and stopping work, with a stand-in for the model.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import duckdb
import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

BENCH = pathlib.Path(__file__).parents[1] / "bench"


def _loaded() -> Any:
    """Load the script, which is no part of the package."""
    spec = importlib.util.spec_from_file_location("ask", BENCH / "ask.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ask"] = module
    spec.loader.exec_module(module)
    return module


ask = _loaded()
QUESTIONS = ask.questions()
ALL = pytest.mark.parametrize("question", QUESTIONS, ids=lambda q: q.id)


@pytest.fixture(scope="module")
def marts() -> dict[str, Any]:
    return {name: ask.mart_of(name) for name in {q.project for q in QUESTIONS}}


@ALL
def test_the_right_sql_answers(question: Any, marts: dict[str, Any]) -> None:
    rows = marts[question.project].rows(question.sql)

    assert rows
    assert len(rows[0]) == len(question.columns)
    assert all(value is not None for row in rows for value in row)


@ALL
def test_the_rows_tell_a_mistake_apart(
    question: Any, marts: dict[str, Any]
) -> None:
    mart = marts[question.project]
    if not question.trap:
        assert not question.knows
        return

    assert question.knows
    assert not ask.same(mart.rows(question.sql), mart.rows(question.trap))


@ALL
def test_the_answer_is_not_in_what_a_model_reads(
    question: Any, marts: dict[str, Any]
) -> None:
    mart = marts[question.project]
    read = mart.schema + mart.comments + mart.instructions
    read += "".join(
        mart.call("get_table", {"table": said["name"]})
        for said, _ in mart.answers.tables()
    )

    assert question.ask not in read


def test_a_question_has_its_own_name_and_there_are_controls() -> None:
    assert len({q.id for q in QUESTIONS}) == len(QUESTIONS)
    assert sum(not q.trap for q in QUESTIONS) >= len(QUESTIONS) // 4


def test_a_database_says_no_more_than_its_names(marts: dict[str, Any]) -> None:
    mart = marts["retail"]

    assert "--" not in mart.schema
    assert "Non-additive" not in mart.schema
    assert "Non-additive" in mart.comments


@pytest.mark.parametrize(
    ("given", "is_same"),
    [
        ([("b", 2.004), ("a", 1)], True),
        ([(1, "a"), (2, "b")], True),
        ([("a", 1, "more"), ("b", 2, "more")], True),
        ([("a", 1)], False),
        ([("a", 1), ("b", 3)], False),
        ([("a", 1), ("a", 1)], False),
        ([("a",), ("b",)], False),
        ([("a", None), ("b", 2)], False),
    ],
)
def test_rows_are_compared_by_what_they_say(
    given: list[Any], *, is_same: bool
) -> None:
    assert ask.same([("a", 1), ("b", 2)], given) is is_same


@pytest.mark.parametrize(
    ("text", "how"),
    [
        ("```sql\nSELECT count(*) FROM mart.dim_sku\n```", "wrong"),
        ("There is no way to tell.", "no sql"),
        ("```sql\nSELECT nothing FROM nowhere\n```", "fails"),
        ("```sql\nDROP TABLE mart.dim_sku\n```", "fails: not one SELECT"),
        ("```sql\nSELECT 1; SELECT 2\n```", "fails: not one SELECT"),
        ("```sql\nSELECT * FROM read_csv('/etc/hosts')\n```", "fails"),
    ],
)
def test_an_answer_is_judged_by_its_rows(
    text: str, how: str, marts: dict[str, Any]
) -> None:
    said, _ = ask.judge(marts["logistics"], QUESTIONS[0], text)

    assert said.startswith(how)


def test_what_a_model_writes_reads_no_files(
    marts: dict[str, Any], tmp_path: pathlib.Path
) -> None:
    file = tmp_path / "secret.csv"
    file.write_text("a\n1\n", encoding="utf-8")

    with pytest.raises(duckdb.Error, match="disabled"):
        marts["retail"].rows(f"FROM '{file.as_posix()}'")


# ---------------------------------------------------------------------------
# Asking, with a stand-in
# ---------------------------------------------------------------------------


def said(stop: str, *blocks: Any) -> SimpleNamespace:
    usage = SimpleNamespace(
        input_tokens=1000,
        output_tokens=100,
        cache_creation_input_tokens=None,
        cache_read_input_tokens=500,
    )
    return SimpleNamespace(stop_reason=stop, content=list(blocks), usage=usage)


def use(name: str, **given: str) -> SimpleNamespace:
    return SimpleNamespace(
        type="tool_use", id=f"{name}-1", name=name, input=given
    )


def text(words: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=words)


class Knowing:
    """Looks a table up if it can, and then gives the right SQL.

    Without the tools it falls into the trap.
    """

    def __init__(self) -> None:
        """Keep what is asked."""
        self.requests: list[dict[str, Any]] = []

    def create(self, **request: Any) -> SimpleNamespace:
        """Answer from the list."""
        self.requests.append(json.loads(json.dumps(request, default=str)))
        first = request["messages"][0]["content"]
        question = next(q for q in QUESTIONS if q.text == first)
        if "tools" in request and len(request["messages"]) == 1:
            return said(
                "tool_use",
                use("list_tables"),
                use("get_table", table="nothing"),
                use("get_table", wrong="argument"),
            )
        sql = question.sql
        if "tools" not in request:
            sql = question.trap or sql
        return said("end_turn", text(f"So:\n```sql\n{sql}\n```"))


@pytest.fixture
def run(tmp_path: pathlib.Path) -> Callable[..., Any]:
    def make(models: Any, **given: Any) -> Any:
        args = {
            "arms": ("schema", "tools"),
            "times": 1,
            "model": "claude-opus-5-6",
            "effort": "medium",
            "jobs": 2,
            "budget": 100.0,
            "projects": None,
        }
        space = argparse.Namespace(**{**args, **given})
        asks = models
        if hasattr(models, "create"):
            asks = ask.Api(models, space.model, space.effort)
        return ask.Run(asks, space, tmp_path / "out.jsonl")

    return make


def test_a_run_counts_what_each_way_gets_right(
    run: Callable[..., Any], tmp_path: pathlib.Path
) -> None:
    models = Knowing()

    assert run(models).all() == {}

    rows = ask.read(tmp_path / "out.jsonl")
    assert len(rows) == 2 * len(QUESTIONS)
    assert all(r["how"] == "right" for r in rows if r["arm"] == "tools")
    traps = [r for r in rows if r["arm"] == "schema" and not r["control"]]
    assert {r["how"] for r in traps} == {"wrong"}
    # 1,000 tokens at $4, 500 at $0.20 and 100 at $20 a million.
    assert traps[0]["dollars"] == pytest.approx(0.0061)
    told = ask.report(rows)
    assert "| tools | 100% (" in told
    assert "| schema | " in told
    assert "- volume: schema 0/1, tools 1/1" in told


def test_a_mistake_in_a_call_goes_back_to_the_model(
    run: Callable[..., Any],
) -> None:
    models = Knowing()
    run(models, arms=("tools",)).all()

    second = next(r for r in models.requests if len(r["messages"]) > 1)
    results = second["messages"][-1]["content"]
    assert [bool(r.get("is_error")) for r in results] == [False, True, True]
    assert "There is no table 'nothing'" in results[1]["content"]


def test_a_run_goes_on_where_it_stopped(run: Callable[..., Any]) -> None:
    first = run(Knowing(), jobs=1, budget=0.05)
    failed = first.all()

    assert failed["over budget"] == len(first.cases())
    assert 0 < failed["over budget"] < 2 * len(QUESTIONS)

    second = run(Knowing())
    assert second.all() == {}
    assert second.cases() == []


def test_a_line_that_fails_is_no_wrong_answer(
    run: Callable[..., Any], tmp_path: pathlib.Path
) -> None:
    class Down:
        """A line that is out."""

        def create(self, **_request: Any) -> Any:
            """Fail."""
            msg = "overloaded"
            raise ConnectionError(msg)

    failed = run(Down()).all()

    assert failed == {
        "not asked: ConnectionError: overloaded": 2 * len(QUESTIONS)
    }
    assert ask.read(tmp_path / "out.jsonl") == []


@pytest.mark.parametrize("falls", [1, 2])
def test_only_a_first_failure_stops_the_run(
    falls: int, run: Callable[..., Any], tmp_path: pathlib.Path
) -> None:
    class Shaky(Knowing):
        """Answers all but one."""

        asked = 0

        def create(self, **request: Any) -> Any:
            """Fail one time."""
            self.asked += 1
            if self.asked == falls:
                raise ConnectionError
            return super().create(**request)

    failed = run(Shaky(), arms=("schema",), jobs=1).all()

    lost = len(QUESTIONS) if falls == 1 else 1
    assert sum(failed.values()) == lost
    rows = ask.read(tmp_path / "out.jsonl")
    assert len(rows) == len(QUESTIONS) - lost


def test_no_credit_stops_the_run_at_once(
    run: Callable[..., Any], tmp_path: pathlib.Path
) -> None:
    class Poor:
        """A sign-in without credit."""

        asked = 0

        def create(self, **_request: Any) -> Any:
            """Refuse, as the API does."""
            self.asked += 1
            exc = RuntimeError(f"no credit, request {self.asked}")
            exc.status_code = 400  # type: ignore[attr-defined]
            raise exc

    models = Poor()

    failed = run(models, jobs=1).all()

    assert models.asked == 1
    assert failed == {
        "not asked: RuntimeError: no credit, request 1": 2 * len(QUESTIONS)
    }
    assert ask.read(tmp_path / "out.jsonl") == []


# ---------------------------------------------------------------------------
# Through Claude Code, with a stand-in
# ---------------------------------------------------------------------------

HAIKU = "claude-haiku-5-5"


def events(arm: str, sql: str, **end: Any) -> list[dict[str, Any]]:
    """Make what Claude Code prints about one question."""
    server = [{"name": "varda", "status": "connected"}]
    call = {
        "type": "tool_use",
        "name": "mcp__varda__get_table",
        "input": {"table": "fct_sale"},
    }
    usage = {
        "input_tokens": 2,
        "cache_creation_input_tokens": 3000,
        "cache_read_input_tokens": 0,
        "output_tokens": 500,
    }
    window = {"five_hour": {"utilization": 0.5}}
    return [
        {
            "type": "system",
            "subtype": "init",
            "apiKeySource": "none",
            "mcp_servers": server if arm == "tools" else [],
        },
        {
            "type": "rate_limit_event",
            "rate_limit_info": {"utilization": 0.4, "unifiedWindows": window},
        },
        {
            "type": "assistant",
            "message": {
                "model": HAIKU,
                "content": [call] if arm == "tools" else [],
            },
        },
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "stop_reason": "end_turn",
            "result": f"```sql\n{sql}\n```",
            "usage": usage,
            "total_cost_usd": 0.001,
            **end,
        },
    ]


class Started:
    """Stands in for starting Claude Code."""

    def __init__(
        self, change: Callable[[list[dict[str, Any]]], Any] | None = None
    ) -> None:
        """Keep the commands; ``change`` spoils what comes back."""
        self.commands: list[list[str]] = []
        self.given: list[dict[str, Any]] = []
        self.change = change

    def __call__(self, command: list[str], **given: Any) -> SimpleNamespace:
        """Answer with the right SQL."""
        self.commands.append(command)
        self.given.append(given)
        question = next(q for q in QUESTIONS if q.text == command[2])
        arm = "tools" if "--mcp-config" in command else "schema"
        out = events(arm, question.sql)
        if self.change:
            self.change(out)
        lines = "\n".join(json.dumps(event) for event in out)
        return SimpleNamespace(stdout=lines, stderr="")


def through(start: Started, most: float = 0.9) -> Any:
    return ask.ClaudeCode(HAIKU, "medium", most, start)


def test_claude_code_answers_on_the_plan(
    run: Callable[..., Any],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "costs money")
    monkeypatch.setenv("CLAUDECODE", "1")
    start = Started()

    assert run(through(start), model=HAIKU).all() == {}

    rows = ask.read(tmp_path / "out.jsonl")
    assert {r["how"] for r in rows} == {"right"}
    assert {r["dollars"] for r in rows} == {0.001}
    calls = [r["calls"] for r in rows if r["arm"] == "tools"]
    assert calls[0] == [["get_table", {"table": "fct_sale"}]]
    env = start.given[0]["env"]
    assert "ANTHROPIC_API_KEY" not in env
    assert "CLAUDECODE" not in env
    assert "PATH" in {name.upper() for name in env}


def test_claude_code_gets_the_same_words_and_only_the_tools(
    marts: dict[str, Any],
) -> None:
    question = QUESTIONS[0]
    mart = marts[question.project]
    asks = through(Started())
    for arm in ("schema", "tools"):
        command = asks.command(mart, question, arm)
        words = command[command.index("--system-prompt-file") + 1]
        same = ask.request(mart, arm, HAIKU, "medium")["system"]
        assert pathlib.Path(words).read_text(encoding="utf-8") == same
        assert command[command.index("--tools") + 1] == ""
        assert ("--mcp-config" in command) == (arm == "tools")
        assert "--strict-mcp-config" in command


def spoil(at: int, **change: Any) -> Callable[[list[dict[str, Any]]], None]:
    return lambda out: out[at].update(change)


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (spoil(-1, is_error=True, result="Limit reached"), "Limit reached"),
        (spoil(0, apiKeySource="ANTHROPIC_API_KEY"), "an API key"),
        (spoil(0, mcp_servers=[{"status": "failed"}]), "varda mcp didn't"),
        (lambda out: out.clear(), "no answer"),
    ],
)
def test_claude_code_that_can_not_go_on_stops_the_run(
    change: Any, why: str, run: Callable[..., Any], tmp_path: pathlib.Path
) -> None:
    start = Started(change)

    failed = run(through(start), arms=("tools",), jobs=1).all()

    assert len(start.commands) == 1
    ((how, count),) = failed.items()
    assert why in how
    assert count == len(QUESTIONS)
    assert ask.read(tmp_path / "out.jsonl") == []


def test_claude_code_leaves_some_of_the_plan(run: Callable[..., Any]) -> None:
    start = Started()

    failed = run(through(start, most=0.5), jobs=1).all()

    assert len(start.commands) == 1
    assert "not asked: 50% of the plan's limit is used" in failed


@pytest.mark.parametrize(
    ("change", "how"),
    [
        (
            spoil(-1, subtype="error_max_turns", is_error=True, result=None),
            "never answered",
        ),
        (
            spoil(-1, stop_reason="refusal", is_error=True, result=""),
            "refusal",
        ),
        (
            spoil(2, message={"model": "claude-other", "content": []}),
            "answered by claude-other",
        ),
    ],
)
def test_claude_code_tells_no_answer_from_a_wrong_one(
    change: Any, how: str, marts: dict[str, Any]
) -> None:
    question = QUESTIONS[0]

    out = through(Started(change))(marts[question.project], question, "schema")

    assert out["how"] == how


@pytest.mark.parametrize(
    ("answer", "how"),
    [
        (said("tool_use", use("list_tables")), "never answered"),
        (said("refusal"), "refusal"),
        (said("max_tokens", text("```sql\nSELECT")), "max_tokens"),
    ],
)
def test_no_answer_is_told_from_a_wrong_one(
    answer: Any, how: str, marts: dict[str, Any]
) -> None:
    models = SimpleNamespace(create=lambda **_: answer)
    mart = marts["logistics"]

    out = ask.ask(models, mart, QUESTIONS[0], {})

    assert out["how"] == how


def test_without_run_it_asks_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "anthropic", None)

    assert ask.main([]) == 0

    told = capsys.readouterr().out
    assert "Nothing was asked" in told
    assert "claude-opus-5-6: between $" in told
