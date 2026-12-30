"""Keys with a link in them, what goes with a member, and amounts.

A port has berths, and a berth is known by its port and a number. A ship
calls at a berth, and pays harbor dues in the currency of its choice. The
queries run on rows, because a query that finds nothing looks like one that
works.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import textwrap
from typing import TYPE_CHECKING

import duckdb
import pytest

from varda import api
from varda.ext import Options
from varda.project import site
from varda.project.editor import Editor

if TYPE_CHECKING:
    from collections.abc import Mapping

FILES = {
    "varda.yaml": """
        name: harbor
        """,
    "tables/date.yaml": """
        dimension: Date
        description: The calendar.
        scd_type: 0
        natural_key: day
        attributes: {day: date}
        """,
    "tables/port.yaml": """
        dimension: Port
        description: A place where ships load and unload.
        scd_type: 1
        natural_key: unlocode
        attributes: {unlocode: text(5)}
        """,
    "tables/berth.yaml": """
        dimension: Berth
        description: A place in a port where one ship can lie.
        scd_type: 1
        natural_key: [port, berth_number]
        dimensions:
          port: Port
        attributes:
          berth_number: integer
        """,
    "tables/dues.yaml": """
        fact: HarborDues
        description: What was paid for a ship that lay at a berth.
        fact_type: transaction
        grain: one row per call per payer
        grain_columns: [call_number, payer]
        dimensions:
          berth: {to: Berth, determines: [port]}
          port: Port
          paid_on: Date
        degenerate_dimensions:
          call_number: integer
          payer: text(20)
          currency: text(3)
        measures:
          dues:
            type: decimal(9,2)
            unit: {from: currency}
            additivity: additive
            required: false
            description: The dues, without VAT.
        """,
}
EXAMPLES = pathlib.Path(__file__).parents[1] / "examples"
BERTH, DUES = "tables/berth.yaml", "tables/dues.yaml"


@pytest.fixture
def harbor(tmp_path: pathlib.Path) -> pathlib.Path:
    """Write the project."""
    for rel, text in FILES.items():
        path = tmp_path / "harbor" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
    return tmp_path / "harbor"


def change(root: pathlib.Path, file: str, old: str, new: str) -> None:
    path = root / file
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")


def found(root: pathlib.Path) -> list[str]:
    return [
        f"{i.code} {i.subject}: {i.message}"
        for i in api.check(api.load(root)).issues
    ]


def made(root: pathlib.Path) -> Mapping[str, str]:
    model = api.load(root)
    return api.generate(model, Options(dialect="duckdb")).artifacts


ROWS = """
INSERT INTO mart.dim_date BY NAME SELECT 1 date_key, DATE '2026-03-01' "day";
INSERT INTO mart.dim_port BY NAME
  FROM (VALUES (1, 'NLRTM'), (2, 'BEANR')) t(port_key, unlocode);
INSERT INTO mart.dim_berth BY NAME
  FROM (VALUES (1, 1, 7), (2, 2, 7)) t(berth_key, port_key, berth_number);
INSERT INTO mart.fct_harbor_dues BY NAME
  FROM (VALUES (1, 1, 1, 100, 'Acme', 'EUR', 50.00),
               (1, 1, 1, 101, 'Acme', NULL, NULL),
               (2, 2, 1, 102, 'Acme', 'USD', 0),
               (2, 2, 1, 102, 'Rhine', 'USD', 0))
  t(berth_key, port_key, paid_on_key, call_number, payer, currency, dues);
"""


@pytest.fixture
def filled(harbor: pathlib.Path) -> duckdb.DuckDBPyConnection:
    """Make the tables, and put rows in them that are right."""
    con = duckdb.connect()
    con.execute(made(harbor)["sql/mart.sql"])
    con.execute(ROWS)
    return con


def answers(
    con: duckdb.DuckDBPyConnection, sql: str
) -> dict[str, list[tuple[object, ...]]]:
    """Run each query of a file, and give the rows of those that have any."""
    out = {}
    for block in sql.split("\n\n"):
        if "SELECT" in block:
            rows = con.execute(block).fetchall()
            if rows:
                out[block.splitlines()[0].removeprefix("-- ")] = rows
    return out


# --- a key with a link in it ------------------------------------------------


def test_a_member_can_be_recognized_by_another_one(
    harbor: pathlib.Path,
) -> None:
    assert not found(harbor)
    table = api.load(harbor).table("Berth")
    assert table is not None
    assert [c.name for c in table.natural_keys] == ["port_key", "berth_number"]
    files = made(harbor)
    assert 'UNIQUE ("port_key", "berth_number")' in files["sql/mart.sql"]
    # What a loader reads: a link is a link, and also a part of the key.
    berth = files["python/mart.py"].partition('"dim_berth"')[2]
    port = berth.partition('"port_key"')[2].partition("sa.Column")[0]
    assert '"natural_key": True' in port
    assert '"role": "FOREIGN_KEY"' in port
    page = site.build(api.load(harbor))["tables/berth.html"]
    assert "Port, Berth number" in page


def test_one_number_in_two_ports_is_two_berths(
    filled: duckdb.DuckDBPyConnection,
) -> None:
    with pytest.raises(duckdb.ConstraintException):
        filled.execute(
            "INSERT INTO mart.dim_berth BY NAME SELECT 3 berth_key,"
            " 2 port_key, 7 berth_number"
        )


def test_a_key_can_be_only_a_link(harbor: pathlib.Path) -> None:
    change(harbor, BERTH, "[port, berth_number]", "port")
    assert not found(harbor)
    assert 'UNIQUE ("port_key")' in made(harbor)["sql/mart.sql"]


def test_a_link_can_be_in_an_alternate_key(harbor: pathlib.Path) -> None:
    change(
        harbor,
        BERTH,
        "natural_key: [port, berth_number]",
        "alternate_keys:\n  in_port: [port, berth_number]",
    )
    assert not found(harbor)
    assert 'UNIQUE ("port_key", "berth_number")' in made(harbor)["sql/mart.sql"]


def test_nothing_is_recognized_by_itself(harbor: pathlib.Path) -> None:
    """Not at once, and not by way of another one either."""
    change(harbor, BERTH, "port: Port", "port: Berth")
    said = "Berth would be recognized by itself"
    assert any("V310" in f and said in f for f in found(harbor))
    change(harbor, BERTH, "port: Berth", "port: Port")
    change(
        harbor,
        "tables/port.yaml",
        "natural_key: unlocode",
        "natural_key: [first, unlocode]\ndimensions: {first: Berth}",
    )
    both = [f for f in found(harbor) if f.startswith("V310")]
    assert [said in f for f in both].count(True) == 1
    assert len(both) == 2


def test_a_name_that_is_no_link_either_is_refused(
    harbor: pathlib.Path,
) -> None:
    change(harbor, BERTH, "[port,", "[harbor,")
    [one] = [f for f in found(harbor) if f.startswith("P001")]
    assert "is not an attribute or referenced dimension of this table" in one


def test_v310_a_key_with_a_version_in_it(harbor: pathlib.Path) -> None:
    """A port with a new name would otherwise have new berths."""
    change(harbor, "tables/port.yaml", "scd_type: 1", "scd_type: 2")
    [one] = [f for f in found(harbor) if f.startswith("V310")]
    assert one.startswith("V310 tables/berth.yaml:6")
    change(
        harbor,
        "tables/port.yaml",
        "scd_type: 2",
        "scd_type: 2\ndurable_key: true",
    )
    change(
        harbor, BERTH, "port: Port", "port: {to: Port, joins_on: durable_key}"
    )
    assert not any("V310" in f for f in found(harbor))


def test_a_new_name_for_a_link_goes_into_the_key(harbor: pathlib.Path) -> None:
    renamed(harbor, BERTH, "port", "harbor")
    text = (harbor / BERTH).read_text(encoding="utf-8")
    assert "natural_key: [harbor, berth_number]" in text
    assert "  harbor: Port" in text


# --- what goes with a member ------------------------------------------------


def test_a_row_and_its_member_name_the_same_other_one(
    harbor: pathlib.Path, filled: duckdb.DuckDBPyConnection
) -> None:
    sql = made(harbor)["sql/expectations.sql"]
    assert not answers(filled, sql)
    # Every row of berth 1 agrees with the others, and all of them are wrong.
    filled.execute(
        "UPDATE mart.fct_harbor_dues SET port_key = 2 WHERE berth_key = 1"
    )
    [(label, rows)] = answers(filled, sql).items()
    assert label == (
        'fct_harbor_dues.berth_key: "port_key" is the "port_key" of its '
        '"berth_key"'
    )
    assert rows == [(1, 2, 1, 2)]
    filled.execute(
        "UPDATE mart.fct_harbor_dues SET port_key = 1 WHERE call_number = 100"
    )
    assert len(answers(filled, sql)) == 2


def test_only_what_is_declared_is_compared(harbor: pathlib.Path) -> None:
    """A ship can lie at a berth and pay in another port."""
    change(harbor, DUES, "{to: Berth, determines: [port]}", "Berth")
    assert (
        "its" not in made(harbor)["sql/expectations.sql"].partition("mart.")[2]
    )


def test_versions_are_not_compared(harbor: pathlib.Path) -> None:
    """The row and the berth may have met the port at other times."""
    change(harbor, "tables/port.yaml", "scd_type: 1", "scd_type: 2")
    sql = api.generate(api.load(harbor), force=True).artifacts[
        "sql/expectations.sql"
    ]
    assert 'has the same "port_key"' in sql
    assert '"expected"' not in sql


def test_the_page_says_what_goes_with_a_member(harbor: pathlib.Path) -> None:
    page = site.build(api.load(harbor))["tables/harbor-dues.html"]
    assert "Rows with the same Berth have the same Port." in page


def test_a_new_name_goes_into_what_a_member_determines(
    harbor: pathlib.Path,
) -> None:
    renamed(harbor, DUES, "port", "harbor")
    assert "determines: [harbor]" in (harbor / DUES).read_text(encoding="utf-8")


def renamed(root: pathlib.Path, file: str, old: str, new: str) -> None:
    edit = Editor(root)
    given = {"section": "dimensions", "old": old, "name": new}
    edit.rename_column(file, given, edit.table(file)["hash"])


# --- amounts ----------------------------------------------------------------


def test_an_amount_without_its_currency_is_found(
    harbor: pathlib.Path, filled: duckdb.DuckDBPyConnection
) -> None:
    sql = made(harbor)["sql/expectations.sql"]
    filled.execute(
        "UPDATE mart.fct_harbor_dues SET currency = NULL"
        " WHERE call_number = 100"
    )
    assert answers(filled, sql) == {
        'fct_harbor_dues.dues: every "dues" has a "currency", which says '
        "what it is in": [(1,)]
    }


def test_a_currency_that_is_always_there_needs_no_query(
    harbor: pathlib.Path,
) -> None:
    change(
        harbor,
        DUES,
        "currency: text(3)",
        "currency: {type: text(3), required: true}",
    )
    assert "says what it is in" not in made(harbor)["sql/expectations.sql"]


def repeats(con: duckdb.DuckDBPyConnection, sql: str) -> dict[str, object]:
    """Give the answers about repeated amounts, and not the other hints."""
    return {k: v for k, v in answers(con, sql).items() if "repeated" in k}


def test_an_amount_of_the_whole_on_each_part_is_a_hint(
    harbor: pathlib.Path, filled: duckdb.DuckDBPyConnection
) -> None:
    files = made(harbor)
    # Zeros for two payers say nothing.
    assert not repeats(filled, files["sql/hints.sql"])
    filled.execute("UPDATE mart.fct_harbor_dues SET dues = 80 WHERE dues = 0")
    [(label, rows)] = repeats(filled, files["sql/hints.sql"]).items()
    assert label == 'fct_harbor_dues.dues: is it repeated for each "payer"?'
    assert rows == [(1, 1, 80)]
    # It is no mistake as far as the model goes.
    assert not answers(filled, files["sql/expectations.sql"])
    filled.execute(
        "UPDATE mart.fct_harbor_dues SET dues = 81 WHERE payer = 'Rhine'"
    )
    assert not repeats(filled, files["sql/hints.sql"])


def test_an_amount_of_a_port_on_each_of_its_berths_is_a_hint(
    harbor: pathlib.Path,
) -> None:
    """One row for each berth, so nothing in the grain repeats."""
    change(harbor, DUES, "[call_number, payer]", "[berth]")
    change(harbor, DUES, "per call per payer", "per berth")
    assert not [f for f in found(harbor) if f.startswith("V208")]
    files = made(harbor)
    # A berth has one row here, so it agrees with itself.
    assert 'has the same "port_key"' not in files["sql/expectations.sql"]
    assert 'is the "port_key" of its' in files["sql/expectations.sql"]
    con = duckdb.connect()
    con.execute(files["sql/mart.sql"])
    con.execute(ROWS.partition("INSERT INTO mart.fct")[0])
    con.execute(
        "INSERT INTO mart.dim_berth BY NAME"
        " SELECT 3 berth_key, 1 port_key, 8 berth_number"
    )
    con.execute(
        """INSERT INTO mart.fct_harbor_dues BY NAME
        FROM (VALUES (1, 1, 60.00), (3, 1, 60.00), (2, 2, 60.00))
          t(berth_key, port_key, dues)
          CROSS JOIN (SELECT 1 paid_on_key, 1 call_number, 'Acme' payer,
                      'EUR' currency)"""
    )
    [(label, rows)] = repeats(con, files["sql/hints.sql"]).items()
    assert label.endswith('repeated for each "berth_key" of one "port_key"?')
    assert rows == [(1, 1, 60)]


def test_a_count_and_what_isnt_added_up_give_no_hint(
    harbor: pathlib.Path,
) -> None:
    change(harbor, DUES, "additivity: additive", "additivity: non_additive")
    assert "is it repeated" not in made(harbor)["sql/hints.sql"]
    change(harbor, DUES, "additivity: non_additive", "additivity: additive")
    change(harbor, DUES, "decimal(9,2)", "integer")
    assert "is it repeated" not in made(harbor)["sql/hints.sql"]


# --- what a snapshot of steps lacks -----------------------------------------


def test_v408_leaves_the_steps_still_to_come(harbor: pathlib.Path) -> None:
    change(
        harbor, DUES, "paid_on: Date", "paid_on: {to: Date, required: false}"
    )
    assert [f[:4] for f in found(harbor)] == ["V408"]
    change(harbor, DUES, "transaction", "accumulating_snapshot")
    assert not found(harbor)
    change(harbor, DUES, "port: Port", "port: {to: Port, required: false}")
    [one] = found(harbor)
    assert one.startswith("V408 tables/dues.yaml:8 port")


# --- names ------------------------------------------------------------------


def test_a_code_keeps_its_letters_without_their_accents(
    harbor: pathlib.Path,
) -> None:
    (harbor / "codes").mkdir()
    (harbor / "codes" / "stage.yaml").write_text(
        "codes: Stage\nvalues: {één fase: One, São Tomé: Two}\n",
        encoding="utf-8",
    )
    change(harbor, DUES, "payer: text(20)", "payer: Stage")
    text = made(harbor)["python/mart.py"]
    assert 'V_een_fase = "één fase"' in text
    assert 'V_Sao_Tome = "São Tomé"' in text


# --- what the vocabulary's findings say --------------------------------------


@pytest.fixture
def logistics(tmp_path: pathlib.Path) -> pathlib.Path:
    """Copy the example with a vocabulary, to change it."""
    root = tmp_path / "logistics"
    shutil.copytree(EXAMPLES / "logistics", root)
    return root


def drafted(root: pathlib.Path, terms: set[str]) -> None:
    """Make some terms of the pinned vocabulary a draft again."""
    path = root / "meaning" / "acme.digest.json"
    digest = json.loads(path.read_text(encoding="utf-8"))
    for one in digest["entities"]:
        if not terms or one["iri"].rpartition("/")[2] in terms:
            one["status"] = "draft"
    path.write_text(json.dumps(digest), encoding="utf-8")


def test_v910_says_once_that_a_vocabulary_is_mostly_drafts(
    logistics: pathlib.Path,
) -> None:
    drafted(logistics, {"carrier", "warehouse"})
    few = [f for f in found(logistics) if f.startswith("V910")]
    assert len(few) > 1
    assert all("is still a draft" in f for f in few)
    drafted(logistics, set())
    [one] = [f for f in found(logistics) if f.startswith("V910")]
    assert one.startswith("V910 varda.yaml:")
    assert "terms in use are still a draft in the vocabulary" in one


def test_v901_names_the_standard_vocabulary_to_add(
    logistics: pathlib.Path,
) -> None:
    """The release has some of its terms, so it looked like the release's."""
    change(logistics, "varda.yaml", "standard: [rdfs, dcterms]", "standard: []")
    carrier = "tables/transport/carrier.yaml"
    change(
        logistics, carrier, "means: acmeo:Carrier", "means: dcterms:publisher"
    )
    [one] = [f for f in found(logistics) if "dcterms:publisher" in f]
    assert "so add dcterms under vocabulary: standard: in varda.yaml" in one


def test_a_wrong_reason_leads_to_wanted(logistics: pathlib.Path) -> None:
    """Whoever writes *pending* there is waiting for a term."""
    carrier = "tables/transport/carrier.yaml"
    change(
        logistics, carrier, "means: acmeo:Carrier", "means: {nothing: pending}"
    )
    [one] = [f for f in found(logistics) if "pending" in f]
    assert "{wanted: what it should mean}" in one


def test_the_terms_page_has_the_codes(logistics: pathlib.Path) -> None:
    page = site.build(api.load(logistics))["vocabulary.html"]
    lists = '<a href="codes/transport-mode-code.html">'
    assert re.search(rf"{lists}[^<]+</a>, the code list", page)
    assert re.search(rf"{lists}[^<]+</a>, code RAIL", page)
