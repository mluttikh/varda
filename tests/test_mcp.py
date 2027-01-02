"""``varda mcp``: the tables, served to AI assistants."""

from __future__ import annotations

import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
from typing import Any

import jsonschema  # type: ignore[import-untyped]
import pytest

from varda import api, gen_bindings, mcp

HERE = pathlib.Path(__file__).parent
SCHEMA = HERE / "fixtures" / "binding-manifest-1.schema.json"
PROTOCOL = HERE / "fixtures" / "mcp-2026-07-28.schema.json"
EXAMPLES = HERE.parent / "examples"
ACME = "https://example.org/acme/def/"


def rpc(server: mcp.Server, *messages: Any) -> list[dict[str, Any]]:
    """Send lines, and read the lines that come back."""
    out = io.StringIO()
    lines = [m if isinstance(m, str) else json.dumps(m) for m in messages]
    mcp.serve(server, lines, out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def message(method: str, at: Any = 1, **params: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": at, "method": method, "params": params}


def result(server: mcp.Server, name: str, given: Any) -> dict[str, Any]:
    call = message("tools/call", name=name, arguments=given)
    answer: dict[str, Any] = rpc(server, call)[0]["result"]
    return answer


def tool(server: mcp.Server, name: str, **given: str) -> dict[str, Any]:
    said = result(server, name, given)
    assert not said.get("isError"), said
    structured: dict[str, Any] = said["structuredContent"]
    assert json.loads(said["content"][0]["text"]) == structured
    return structured


def failing(server: mcp.Server, name: str, given: Any) -> str:
    said = result(server, name, given)
    assert said["isError"] is True
    return str(said["content"][0]["text"])


def column(table: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(
        c for c in table["columns"] if c["name"] == name
    )
    return found


@pytest.fixture(scope="module")
def logistics() -> mcp.Server:
    return mcp.Server(EXAMPLES / "logistics")


@pytest.fixture(scope="module")
def retail() -> mcp.Server:
    return mcp.Server(EXAMPLES / "retail")


@pytest.fixture
def copy(tmp_path: pathlib.Path) -> pathlib.Path:
    return shutil.copytree(EXAMPLES / "logistics", tmp_path / "logistics")


# ---------------------------------------------------------------------------
# The protocol
# ---------------------------------------------------------------------------


def test_it_introduces_itself(logistics: mcp.Server) -> None:
    said = rpc(logistics, message("initialize", protocolVersion="2025-03-26"))[
        0
    ]

    assert said["id"] == 1
    assert said["result"]["protocolVersion"] == "2025-03-26"
    assert said["result"]["serverInfo"]["name"] == "varda"
    assert "Acme Logistics data mart" in said["result"]["instructions"]
    assert "list_tables" in said["result"]["instructions"]


def test_a_version_it_does_not_know_gets_its_newest(
    logistics: mcp.Server,
) -> None:
    said = rpc(logistics, message("initialize", protocolVersion="1999-01-01"))

    assert said[0]["result"]["protocolVersion"] == mcp.PROTOCOLS[-1]


def stateless(method: str, at: Any = 1, **params: Any) -> dict[str, Any]:
    """Write a request of the protocol since 2026-07-28."""
    meta = {
        f"{mcp.OWN}protocolVersion": "2026-07-28",
        f"{mcp.OWN}clientInfo": {"name": "test", "version": "1"},
        f"{mcp.OWN}clientCapabilities": {},
    }
    return message(method, at, **{"_meta": meta, **params})


def test_it_can_be_discovered(logistics: mcp.Server) -> None:
    said = rpc(logistics, stateless("server/discover"))[0]["result"]
    old = rpc(logistics, message("initialize"))[0]["result"]

    assert said["supportedVersions"] == ["2026-07-28"]
    assert said["capabilities"] == {"tools": {}}
    assert said["instructions"] == old["instructions"]
    assert said["_meta"][f"{mcp.OWN}serverInfo"] == old["serverInfo"]


@pytest.mark.parametrize(
    ("asked", "definition"),
    [
        (stateless("server/discover"), "DiscoverResult"),
        (stateless("tools/list"), "ListToolsResult"),
        (
            stateless(
                "tools/call",
                name="get_table",
                arguments={"table": "dim_party"},
            ),
            "CallToolResult",
        ),
        (stateless("tools/call", name="drop_table"), "CallToolResult"),
    ],
)
def test_an_answer_is_as_the_protocol_has_it(
    logistics: mcp.Server, asked: dict[str, Any], definition: str
) -> None:
    """The schema is the protocol's own, cut down to what a server says."""
    schema = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    schema["$ref"] = f"#/$defs/{definition}"

    said = rpc(logistics, asked)[0]["result"]

    jsonschema.validate(said, schema)
    assert said["resultType"] == "complete"


def test_both_generations_get_the_same_answers(logistics: mcp.Server) -> None:
    given = {"name": "get_table", "arguments": {"table": "dim_party"}}
    old, new, tools, listed = rpc(
        logistics,
        message("tools/call", **given),
        stateless("tools/call", **given),
        message("tools/list"),
        stateless("tools/list"),
    )

    assert new["result"]["content"] == old["result"]["content"]
    assert listed["result"]["tools"] == tools["result"]["tools"]
    assert "resultType" not in old["result"]


@pytest.mark.parametrize(
    ("meta", "code"),
    [
        ({}, -32602),
        ({"protocolVersion": "2026-07-28"}, -32602),
        ({"protocolVersion": 7, "clientCapabilities": {}}, -32602),
        ({"protocolVersion": "1999-01-01", "clientCapabilities": {}}, -32022),
        # This one starts with `initialize`, so no request may name it.
        ({"protocolVersion": "2025-11-25", "clientCapabilities": {}}, -32022),
    ],
)
def test_a_request_has_to_say_what_it_speaks(
    logistics: mcp.Server, meta: dict[str, Any], code: int
) -> None:
    named = {mcp.OWN + name: value for name, value in meta.items()}
    asked = message("server/discover", _meta=named)

    error = rpc(logistics, asked)[0]["error"]

    assert error["code"] == code
    if code == -32022:
        assert error["data"] == {
            "supported": ["2026-07-28"],
            "requested": meta["protocolVersion"],
        }


def test_what_the_protocol_took_out_is_gone(logistics: mcp.Server) -> None:
    said = rpc(logistics, stateless("ping"), stateless("initialize", 2))

    assert [a["error"]["code"] for a in said] == [-32601, -32601]


def test_it_lists_its_tools(logistics: mcp.Server) -> None:
    tools = rpc(logistics, message("tools/list"))[0]["result"]["tools"]

    assert [t["name"] for t in tools] == [
        "list_tables",
        "get_table",
        "explain",
    ]
    assert all(t["inputSchema"]["type"] == "object" for t in tools)


def test_it_answers_each_line_and_no_notification(
    logistics: mcp.Server,
) -> None:
    said = rpc(
        logistics,
        message("ping", "a"),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        "",
        "{no json",
        [],
        message("resources/list", 4),
    )

    assert said[0] == {"jsonrpc": "2.0", "id": "a", "result": {}}
    assert [a["error"]["code"] for a in said[1:]] == [-32700, -32600, -32601]


def test_a_mistake_of_its_own_does_not_end_it(
    logistics: mcp.Server,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def broken(*_: Any) -> None:
        raise ZeroDivisionError

    monkeypatch.setattr(mcp, "_called", broken)
    said = rpc(logistics, message("tools/call"), message("ping", 2))

    assert said[0]["error"]["code"] == -32603
    assert said[1]["result"] == {}
    assert "ZeroDivisionError" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "given", "said"),
    [
        ("drop_table", {}, "Tools: list_tables, get_table, explain"),
        ("get_table", {}, "table is needed"),
        ("get_table", {"table": 7}, "table is a text, and not 7"),
        ("get_table", {"tabel": "x"}, "There is no argument 'tabel'"),
        ("list_tables", {"source": "sales"}, "Sources: logistics"),
        ("get_table", {"table": "fct_shipmnt"}, "mean mart.fct_shipment?"),
        ("get_table", {"table": "haulier"}, "mean mart.dim_carrier?"),
        ("get_table", {"table": "zebra"}, "Tables: mart.dim_carrier,"),
    ],
)
def test_a_wrong_call_says_how_to_do_it_right(
    logistics: mcp.Server, name: str, given: Any, said: str
) -> None:
    assert said in failing(logistics, name, given)


# ---------------------------------------------------------------------------
# list_tables
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("aggregate", "said"),
    [
        ("last", "take only the rows of its last snapshot date, and sum those"),
        ("first", "take only the rows of its first snapshot date, and sum"),
        ("max", "sum over the other dimensions first, then take the highest"),
        ("average", "first, then take the average of the totals"),
    ],
)
def test_it_says_in_which_order_to_sum(
    copy: pathlib.Path, aggregate: str, said: str
) -> None:
    """Each product's own last value is not what the last day had.

    One that was sold out in June then counts in the stock of December.
    """
    path = copy / "tables/warehousing/inventory_snapshot.yaml"
    text = path.read_text(encoding="utf-8")
    assert "aggregate: last" in text
    text = text.replace("aggregate: last", f"aggregate: {aggregate}")
    path.write_text(text, encoding="utf-8")
    table = tool(mcp.Server(copy), "get_table", table="InventorySnapshot")
    told = [c["summing"] for c in table["columns"] if "aggregate" in c]
    assert told
    assert all(said in one for one in told)


def test_it_names_the_database_the_project_is_for(
    copy: pathlib.Path,
) -> None:
    """And no other: a flag of one run isn't in the project."""
    with (copy / "varda.yaml").open("a", encoding="utf-8") as file:
        file.write("options: {dialect: duckdb}\n")
    server = mcp.Server(copy)
    assert tool(server, "list_tables")["engine"] == "duckdb"
    table = tool(server, "get_table", table="Shipment")
    assert table["engine"] == "duckdb"


def test_it_lists_every_table(logistics: mcp.Server) -> None:
    said = tool(logistics, "list_tables")

    assert said["engine"] == mcp.UNSAID
    assert len(said["tables"]) == 11
    shipment = next(
        t for t in said["tables"] if t["table"] == "mart.fct_shipment"
    )
    assert shipment["role"] == "fact"
    assert shipment["row_is"]["name"] == "Shipment"
    assert "consignment" in shipment["also_called"]


@pytest.mark.parametrize(
    ("query", "table"),
    [
        ("haulier", "mart.dim_carrier"),
        ("hauliers", "mart.dim_carrier"),
        ("consignment", "mart.fct_shipment"),
        ("Zending", "mart.fct_shipment"),
        ("stock level", "mart.fct_inventory_snapshot"),
        ("article", "mart.dim_sku"),
        ("cross-dock", "mart.dim_warehouse"),
        ("Europallet", "mart.dim_shipping_unit_type"),
    ],
)
def test_it_finds_a_table_by_the_words_people_use(
    logistics: mcp.Server, query: str, table: str
) -> None:
    found = tool(logistics, "list_tables", query=query)["tables"]

    assert found[0]["table"] == table


def test_it_says_where_the_words_were(logistics: mcp.Server) -> None:
    found = tool(logistics, "list_tables", query="Europallet")["tables"]

    assert found[0]["matches"] == ["shipping_unit_type_code: Euro pallet"]


def test_nothing_found_names_all_there_is(logistics: mcp.Server) -> None:
    said = tool(logistics, "list_tables", query="zebra")

    assert said["tables"] == []
    assert "mart.dim_carrier" in said["note"]


# ---------------------------------------------------------------------------
# get_table
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["mart.fct_shipment", "fct_shipment", "Shipment", " Shipment "]
)
def test_a_table_goes_by_its_names(logistics: mcp.Server, name: str) -> None:
    said = tool(logistics, "get_table", table=name)

    assert said["name"] == "mart.fct_shipment"
    assert said["grain"] == ["shipment_number"]
    assert said["grain_statement"] == "one row per shipment"
    assert said["notice"] == mcp.NOTICE


def test_a_join_says_where_to_and_what_it_means(logistics: mcp.Server) -> None:
    table = tool(logistics, "get_table", table="fct_shipment")
    shipper = column(table, "shipper_key")

    assert (shipper["joins"], shipper["on"]) == ("mart.dim_party", "party_key")
    assert shipper["is"]["definition"].startswith("The party that sends")
    assert shipper["relationship"]["shape"] == "many-to-one"


def test_a_measure_says_whether_it_is_summed(
    logistics: mcp.Server, retail: mcp.Server
) -> None:
    stock = tool(logistics, "get_table", table="fct_inventory_snapshot")
    quantity = column(stock, "quantity_on_hand")
    sale = tool(retail, "get_table", table="fct_sale")

    assert quantity["additivity"] == "semi_additive"
    assert quantity["not_summed_over"] == ["snapshot_date_key"]
    assert quantity["aggregate"] == "last"
    assert quantity["summing"]
    assert "summing" not in column(sale, "net_amount")
    assert column(sale, "unit_price")["summing"]


def test_a_unit_has_its_code_and_terms(copy: pathlib.Path) -> None:
    """All that the manifest has, to convert a number with."""
    settings = copy / "varda.yaml"
    written = settings.read_text(encoding="utf-8")
    plain = "{symbol: kg, ucum_code: kg}"
    assert plain in written
    full = (
        "{symbol: kg, ucum_code: kg, exact_mappings: unit:KiloGM, "
        "has_quantity_kind: quantitykind:Mass}"
    )
    settings.write_text(written.replace(plain, full), encoding="utf-8")

    table = tool(mcp.Server(copy), "get_table", table="fct_shipment")

    weight = column(table, "total_gross_weight_kg")
    assert {k: weight[k] for k in ("unit", "unit_code")} == {
        "unit": "kg",
        "unit_code": "kg",
    }
    assert weight["unit_is"] == "http://qudt.org/vocab/unit/KiloGM"
    assert weight["quantity_kind"].endswith("/quantitykind/Mass")


def test_a_code_says_what_it_means_and_is_a_kind_of(
    logistics: mcp.Server,
) -> None:
    table = tool(logistics, "get_table", table="dim_shipping_unit_type")
    codes = column(table, "shipping_unit_type_code")["codes"]
    euro = next(v for v in codes["values"] if v["code"] == "EUR")

    assert codes["kinds_of"]["name"] == "Shipping unit"
    assert euro["means"] == {"iri": f"{ACME}euro-pallet", "name": "Euro pallet"}
    assert euro["kind_of"] == ["PAL"]
    assert "Europallet" in euro["also_called"]
    assert not any("kind_of" in v for v in codes["values"] if v != euro)


def test_a_code_says_what_it_is(copy: pathlib.Path) -> None:
    """In the manifest too, and only for a code that has a description."""
    file = copy / "codes" / "transport_mode_code.yaml"
    text = file.read_text(encoding="utf-8")
    old = "SEA: {title: Sea,"
    assert old in text
    said = "By ship, also over inland water."
    new = f"SEA: {{title: Sea, description: '{said}',"
    file.write_text(text.replace(old, new), encoding="utf-8")
    server = mcp.Server(copy)
    table = tool(server, "get_table", table="dim_transport_mode")
    codes = column(table, "transport_mode_code")["codes"]["values"]
    assert {c["code"]: c.get("description") for c in codes} == {
        "ROAD": None,
        "RAIL": None,
        "SEA": said,
        "AIR": None,
    }
    assert all("description" not in c for c in codes if c["code"] != "SEA")
    manifest = json.loads(gen_bindings.generate(api.load(copy)))
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(manifest)
    lists = {c["name"]: c["codes"] for c in manifest["code_lists"]}
    described = [c for c in lists["TransportModeCode"] if "description" in c]
    assert [(c["code"], c["description"]) for c in described] == [("SEA", said)]


def test_the_usage_rules_of_the_terms_come_along(
    logistics: mcp.Server,
) -> None:
    table = tool(logistics, "get_table", table="fct_shipment")
    terms = {rule["term"] for rule in table["usage_rules"]}
    stock = tool(logistics, "get_table", table="fct_inventory_snapshot")

    # Of the table, of what a key leads to, and of a code.
    assert {"Shipment", "Shipper", "Return shipment"} <= terms
    assert "summed across dates" in stock["usage_rules"][0]["rule"]


def test_the_rules_of_a_term_not_in_use_stay_away(copy: pathlib.Path) -> None:
    path = copy / "meaning" / "acme.digest.json"
    digest = json.loads(path.read_text(encoding="utf-8"))
    for entity in digest["entities"]:
        if entity["iri"] == f"{ACME}inventory":
            entity["status"] = "draft"
    path.write_text(json.dumps(digest), encoding="utf-8")

    table = tool(mcp.Server(copy), "get_table", table="fct_inventory_snapshot")

    assert "usage_rules" not in table
    assert table["about"][0]["status"] == "draft"


def test_a_table_that_keeps_its_history_says_so(retail: mcp.Server) -> None:
    customer = tool(retail, "get_table", table="dim_customer")

    assert "distinct customer_id" in customer["history"]
    assert "is_current true" in customer["history"]
    assert "history" not in tool(retail, "get_table", table="dim_store")


def test_a_table_says_how_it_rolls_up(retail: mcp.Server) -> None:
    store = tool(retail, "get_table", table="dim_store")["hierarchies"][0]

    assert store["levels"] == ["country", "region", "store_code"]
    assert "with no region" in store["description"]


def test_example_rows_come_along(logistics: mcp.Server) -> None:
    table = tool(logistics, "get_table", table="fct_shipment")

    assert table["examples"][0]["shipped_date"] == "2026-03-31"


def test_a_term_without_a_name_goes_by_its_address(
    logistics: mcp.Server,
) -> None:
    table = tool(logistics, "get_table", table="dim_transport_mode")
    means = column(table, "transport_mode_code")["is"]

    assert means["name"] == means["iri"] == "http://purl.org/dc/terms/type"


@pytest.mark.parametrize("name", ["logistics", "retail", "snowflake"])
def test_every_table_of_the_examples_has_an_answer(name: str) -> None:
    server = mcp.Server(EXAMPLES / name)

    for one in tool(server, "list_tables")["tables"]:
        table = tool(server, "get_table", table=one["table"])
        assert len(table["columns"]) == one["columns"]


# ---------------------------------------------------------------------------
# The same answers as termloom's
# ---------------------------------------------------------------------------

ANSWERS = json.loads(
    (HERE / "fixtures" / "termloom_tables.json").read_text(encoding="utf-8")
)


def missing(theirs: Any, ours: Any, at: str = "") -> list[str]:
    """List what an answer lacks, or says otherwise."""
    if isinstance(theirs, dict) and isinstance(ours, dict):
        return [
            found
            for key, value in theirs.items()
            # Each names its source, and words a relationship, its own way.
            if key not in {"source", "version", "words"}
            for found in (
                missing(value, ours[key], f"{at}.{key}")
                if key in ours
                else [f"{at}.{key}"]
            )
        ]
    if isinstance(theirs, list) and isinstance(ours, list):
        if len(theirs) != len(ours):
            return [f"{at}: {len(ours)} of {len(theirs)}"]
        pairs = enumerate(zip(theirs, ours, strict=True))
        return [f for i, (a, b) in pairs for f in missing(a, b, f"{at}[{i}]")]
    return [] if theirs == ours else [f"{at}: {ours!r}, not {theirs!r}"]


@pytest.mark.parametrize(
    "said", ANSWERS, ids=lambda s: s["arguments"].get("table", s["tool"])
)
def test_it_says_all_that_termloom_says_of_the_same_tables(
    said: dict[str, Any], logistics: mcp.Server
) -> None:
    """`termloom mcp`, given the manifest of the same project, said this."""
    ours = tool(logistics, said["tool"], **said["arguments"])

    assert missing(said["answer"], ours) == []


# ---------------------------------------------------------------------------
# The files, as they are when asked
# ---------------------------------------------------------------------------


def test_it_sees_a_change(copy: pathlib.Path) -> None:
    server = mcp.Server(copy)
    before = server.answers()
    assert server.answers() is before

    path = copy / "tables" / "transport" / "carrier.yaml"
    written = path.read_text(encoding="utf-8")
    path.write_text(
        written.replace("[haulier,", "[trucker, haulier,"), encoding="utf-8"
    )

    found = tool(server, "list_tables", query="trucker")["tables"]
    assert [t["table"] for t in found] == ["mart.dim_carrier"]


def test_a_project_that_is_gone_is_said_and_can_come_back(
    copy: pathlib.Path,
) -> None:
    server = mcp.Server(copy)
    path = copy / "varda.yaml"
    written = path.read_text(encoding="utf-8")
    tool(server, "list_tables")

    path.unlink()
    assert "can't be read now" in failing(server, "list_tables", {})
    assert rpc(server, message("initialize"))[0]["result"]["serverInfo"]

    path.write_text(written, encoding="utf-8")
    assert len(tool(server, "list_tables")["tables"]) == 11


def test_a_file_halfway_a_change_leaves_the_others(copy: pathlib.Path) -> None:
    path = copy / "tables" / "transport" / "shipment.yaml"
    path.write_text("fact: [", encoding="utf-8")

    said = tool(mcp.Server(copy), "list_tables")

    assert len(said["tables"]) == 10
    assert "shipment.yaml:1: this is not readable" in said["warning"]


def test_mistakes_in_the_project_are_a_warning(copy: pathlib.Path) -> None:
    path = copy / "tables" / "transport" / "shipment.yaml"
    written = path.read_text(encoding="utf-8")
    path.write_text(
        written.replace(
            "grain_columns: [shipment_number]", "grain_columns: [x]"
        ),
        encoding="utf-8",
    )
    server = mcp.Server(copy)

    said = tool(server, "get_table", table="dim_carrier")
    assert "varda check" in said["warning"]


def test_the_command_speaks_utf_8_and_nothing_but_the_protocol(
    copy: pathlib.Path,
) -> None:
    """Whatever the computer's own encoding is, as on Windows."""
    path = copy / "tables" / "shared" / "party.yaml"
    asked = [
        message("initialize"),
        message("tools/call", 2, name="get_table", arguments={"table": "ü"}),
        message(
            "tools/call", 3, name="get_table", arguments={"table": "dim_party"}
        ),
    ]
    text = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in asked)
    assert "Interiør" in path.read_text(encoding="utf-8")

    done = subprocess.run(  # noqa: S603 - this very interpreter
        [sys.executable, "-m", "varda", "-C", str(copy), "mcp"],
        input=text.encode("utf-8"),
        capture_output=True,
        check=True,
        timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
    )

    lines = done.stdout.decode("utf-8").split("\n")
    said = [json.loads(line) for line in lines if line]
    assert [a["id"] for a in said] == [1, 2, 3]
    assert "'ü'" in said[1]["result"]["content"][0]["text"]
    rows = said[2]["result"]["structuredContent"]["examples"]
    assert rows[1]["party_name"] == "Nordlys Interiør"
