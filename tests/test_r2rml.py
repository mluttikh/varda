"""The mart as RDF: what the mapping says, and what an engine makes of it.

The questions are asked through Morph-KGC, an R2RML engine this repository
has no part in, on the example's own tables. The other tests read the
mapping as an engine would, and run its queries in DuckDB.
"""

from __future__ import annotations

import json
import pathlib
import shutil
from typing import Any

import duckdb
import pytest
import yaml

from varda import api, cli, relation, suggest
from varda.ext import Options
from varda.project import site

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
MAPPING = "rdf/mart.r2rml.ttl"
RR = "http://www.w3.org/ns/r2rml#"
ACME = "https://example.org/acme/def/"
ONT = f"{ACME}ontology/"
ID = "https://example.org/acme/id/"
CARRIER = "tables/transport/carrier.yaml"
MODE = "tables/transport/transport_mode.yaml"
SHIPMENT = "tables/transport/shipment.yaml"
SETTING = "generators:\n  r2rml: {rows: https://example.org/acme/id/}\n"
DUCKDB = Options(dialect="duckdb")

ROWS = """
INSERT INTO mart.dim_date VALUES
  (20260330, '2026-03-30', 2026, '2026-03', 'Monday'),
  (20260331, '2026-03-31', 2026, '2026-03', 'Tuesday');
INSERT INTO mart.dim_party VALUES
  (1, 'P-1042', 'Van Dijk Flowers', 'NL'),
  (2, 'P/22 10', 'Nordlys Interiør', 'NO');
INSERT INTO mart.dim_carrier VALUES
  (1, 'ACMR', 'Rhine Road Freight'), (2, 'NSEA', 'North Sea Lines');
INSERT INTO mart.dim_transport_mode VALUES
  (1, 'ROAD', 'Road'), (2, 'SEA', 'Sea');
INSERT INTO mart.dim_shipping_unit_type VALUES (1, 'EUR', 1500);
INSERT INTO mart.fct_shipment
  (shipped_date_key, shipper_key, consignee_key, carrier_key,
   transport_mode_key, shipment_number, tracking_number, direction,
   unit_count, total_gross_weight_kg)
VALUES
  (20260330, 1, 2, 1, 1, 'S-1', 'ACME-1', 'OUT', 2, 1400.5),
  (20260331, 2, 1, 1, 1, 'S-2', 'ACME-2', 'RET', 1, 312),
  (20260331, 1, 2, 2, 2, 'S-3', 'ACME-3', 'OUT', 1, 4210.5);
INSERT INTO mart.fct_shipment_unit
  (shipping_unit_type_key, shipment_number, unit_sequence, gross_weight_kg)
VALUES (1, 'S-1', 1, 702.5), (1, 'S-1', 2, 698);
"""


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    """Copy the example project, to change it."""
    root = tmp_path / "logistics"
    shutil.copytree(EXAMPLES / "logistics", root)
    return root


def change(root: pathlib.Path, file: str, old: str, new: str) -> None:
    path = root / file
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def mapping(root: pathlib.Path, options: Options = DUCKDB) -> str:
    """Generate the mapping of a project, which has to conform."""
    return api.generate(api.load(root), options).artifacts[MAPPING]


def refused(root: pathlib.Path) -> str:
    """Generate, and say why that did not go."""
    with pytest.raises(api.GeneratorFailedError) as failed:
        api.generate(api.load(root))
    return str(failed.value)


def notes(text: str) -> str:
    """Read the comments of a mapping as one line."""
    lines = [n[1:].strip() for n in text.splitlines() if n.startswith("#")]
    return " ".join(lines)


def database(root: pathlib.Path, rows: str) -> duckdb.DuckDBPyConnection:
    """Make the project's tables, and fill them."""
    made = api.generate(api.load(root), DUCKDB).artifacts
    connection = duckdb.connect(str(root / "acme.duckdb"))
    connection.execute(made["sql/mart.sql"])
    connection.execute(rows)
    return connection


def query_of(text: str, table: str) -> str:
    """Read the query a table's rows are taken with, as an engine does."""
    rdflib = pytest.importorskip("rdflib")
    rr = rdflib.Namespace(RR)
    graph = rdflib.Graph().parse(data=text, publicID="https://m.example/")
    at = rdflib.URIRef(f"https://m.example/#{table}")
    source = graph.value(at, rr.logicalTable)
    return str(graph.value(source, rr.sqlQuery))


def triples(root: pathlib.Path) -> Any:
    """Have the engine make the project's rows into RDF."""
    engine = pytest.importorskip("morph_kgc")
    file = root / "mart.ttl"
    file.write_text(mapping(root), encoding="utf-8")
    return engine.materialize(
        # DuckDB lets one process at a time open a file.
        "[CONFIGURATION]\nnumber_of_processes: 1\n"
        f"[mart]\nmappings: {file.as_posix()}\n"
        f"db_url: duckdb:///{(root / 'acme.duckdb').as_posix()}\n"
    )


def names(root: pathlib.Path) -> list[tuple[str, str, str]]:
    """List the vocabulary's names: the term, the language and the name."""
    digest = root / "meaning" / "acme.digest.json"
    entities = yaml.safe_load(digest.read_text(encoding="utf-8"))["entities"]
    return [
        (entity["iri"], language, name)
        for entity in entities
        for language, name in (entity.get("name") or {}).items()
    ]


# ---------------------------------------------------------------------------
# What an engine answers
# ---------------------------------------------------------------------------


@pytest.mark.filterwarnings("ignore")  # the engine's own
def test_an_engine_answers_in_the_vocabularys_words(
    project: pathlib.Path,
) -> None:
    """What the step is for: a question no column name is in."""
    rdflib = pytest.importorskip("rdflib")
    database(project, ROWS).close()
    graph = triples(project)
    label = rdflib.URIRef("http://www.w3.org/2004/02/skos/core#prefLabel")
    for iri, language, name in names(project):
        said = rdflib.Literal(name, lang=language)
        graph.add((rdflib.URIRef(iri), label, said))

    def ask(select: str) -> set[tuple[str, ...]]:
        prefixes = (
            f"PREFIX o: <{ONT}> PREFIX d: <http://purl.org/dc/terms/> "
            "PREFIX s: <http://www.w3.org/2004/02/skos/core#> "
            "PREFIX r: <http://www.w3.org/2000/01/rdf-schema#> "
            "PREFIX x: <http://www.w3.org/2001/XMLSchema#> "
        )
        return {tuple(map(str, row)) for row in graph.query(prefixes + select)}

    # How many shipments per kind of transport, in Dutch?
    assert ask(
        """SELECT ?mode (COUNT(?s) AS ?n) {
             ?s a o:Shipment ; o:usesTransportMode/d:type/s:prefLabel ?mode
             FILTER(lang(?mode) = "nl") } GROUP BY ?mode"""
    ) == {("Wegvervoer", "2"), ("Zeevervoer", "1")}
    # Who sent something on the last day of March, and with whom?
    assert ask(
        """SELECT ?from ?with {
             ?s o:shippedOn "2026-03-31"^^x:date ;
                o:hasShipper/r:label ?from ; o:hasCarrier/r:label ?with }"""
    ) == {
        ("Nordlys Interiør", "Rhine Road Freight"),
        ("Van Dijk Flowers", "North Sea Lines"),
    }
    # What do the units weigh together?
    assert ask(
        "SELECT (SUM(?kg) AS ?all) { ?u a o:ShippingUnit ; o:grossWeight ?kg }"
    ) == {("1400.5",)}
    # An address is an address, whatever is in the key.
    assert ask("SELECT ?p { ?p r:label 'Nordlys Interiør' }") == {
        (f"{ID}party/P%2F22%2010",)
    }
    assert ask("SELECT ?u { ?u a o:ShippingUnit }") == {
        (f"{ID}shipment-unit/S-1/1",),
        (f"{ID}shipment-unit/S-1/2",),
    }


# ---------------------------------------------------------------------------
# Rows, and where they have their address
# ---------------------------------------------------------------------------


def test_nothing_is_written_without_an_address_for_rows(
    project: pathlib.Path,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    change(project, "varda.yaml", SETTING, "")
    assert MAPPING not in api.generate(api.load(project)).artifacts
    args = [str(project), "--out", str(tmp_path / "out")]
    assert cli.main(["generate", *args]) == 0
    assert cli.main(["verify", *args]) == 0
    # Asked for by name, it says what it needs.
    capsys.readouterr()
    assert cli.main(["generate", *args, "--only", "r2rml"]) == 0
    assert "r2rml: rows:" in capsys.readouterr().out


def test_a_mapping_left_behind_is_said(
    project: pathlib.Path,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = [str(project), "--out", str(tmp_path / "out")]
    assert cli.main(["generate", *args]) == 0
    change(project, "varda.yaml", SETTING, "")
    capsys.readouterr()
    assert cli.main(["verify", *args]) == 1
    assert "no longer generated" in capsys.readouterr().out


@pytest.mark.parametrize(
    "given",
    [
        "https://example.org/acme/id",
        "example.org/id/",
        '"https://example.org/{table}/"',
        '"https://example.org/my rows/"',
    ],
)
def test_an_address_that_cannot_be_one_is_refused(
    project: pathlib.Path, given: str
) -> None:
    change(project, "varda.yaml", f"rows: {ID}", f"rows: {given}")
    assert "ending in / or #" in refused(project)


def test_what_a_row_is_needs_a_vocabulary(project: pathlib.Path) -> None:
    retail = project.parent / "retail"
    shutil.copytree(EXAMPLES / "retail", retail)
    settings = retail / "varda.yaml"
    text = settings.read_text(encoding="utf-8")
    settings.write_text(f"{text}\n{SETTING}", encoding="utf-8")
    assert "none is pinned" in refused(retail)


def test_a_shared_row_has_the_address_its_own_project_gives(
    project: pathlib.Path,
) -> None:
    """A party is one party, whichever mart it is read from."""
    conformed = project.parent / "conformed"
    shutil.copytree(project, conformed)
    for folder in ("transport", "warehousing"):
        shutil.rmtree(conformed / "tables" / folder)
    shutil.rmtree(project / "tables" / "shared")
    own = "https://example.org/people/"
    change(conformed, "varda.yaml", f"rows: {ID}", f"rows: {own}")
    change(project, "varda.yaml", "name: ", "shared: [../conformed]\nname: ")

    text = api.generate(api.load(project), force=True).artifacts[MAPPING]
    assert f'"{own}party/{{\\"shipper_key__party_code\\"}}"' in text
    assert f'"{ID}carrier/' in text

    # Somewhere else in the database it is still the same party, and the run
    # that makes that table writes what the party is.
    options = Options(dialect="duckdb", imported="core.main")
    there = api.generate(api.load(project), options, force=True)
    text = there.artifacts[MAPPING]
    assert "<#Party>" not in text
    assert f'"{own}party/{{\\"shipper_key__party_code\\"}}"' in text
    assert '"core"."main"."dim_party"' in text

    change(conformed, "varda.yaml", SETTING.replace(ID, own), "")
    text = api.generate(api.load(project), force=True).artifacts[MAPPING]
    assert f'"{ID}party/{{\\"shipper_key__party_code\\"}}"' in text


def test_a_dimension_with_history_is_one_thing(project: pathlib.Path) -> None:
    """The last version describes it, and any version leads to it."""
    party = "tables/shared/party.yaml"
    change(project, party, "scd_type: 1", "scd_type: 2")
    connection = database(
        project,
        """
        INSERT INTO mart.dim_party
          (party_key, party_code, party_name, country_code, valid_from,
           is_current)
        VALUES (1, 'P-1', 'Dijk Flowers', 'NL', '2025-01-01', false),
               (2, 'P-1', 'Van Dijk Flowers', 'NL', '2026-01-01', false),
               (3, 'P-2', 'Nordlys Interiør', 'NO', '2025-01-01', true);
        """,
    )
    query = query_of(mapping(project), "Party")
    # Also when none is current, because the party left.
    assert sorted(connection.execute(query).fetchall()) == [
        ("P-1", "Van Dijk Flowers"),
        ("P-2", "Nordlys Interiør"),
    ]


def test_the_address_of_a_fact_has_its_whole_grain(
    project: pathlib.Path,
) -> None:
    """Never a surrogate key, which a reload may number anew."""
    stock = "tables/warehousing/inventory_snapshot.yaml"
    change(project, stock, "{close: acme:inventory}", "acmeo:Shipment")
    change(project, stock, "  sku: {", "  sku: {means: acmeo:hasCarrier, ")
    model = api.load(project)
    text = api.generate(model, DUCKDB, force=True).artifacts[MAPPING]
    names = "snapshot_date_key__calendar_date", "warehouse_key__warehouse_code"
    more = "storage_location_key__location_code", "sku_key__sku_code"
    parts = "/".join(f'{{\\"{name}\\"}}' for name in (*names, *more))
    assert f'"{ID}inventory-snapshot/{parts}"' in text
    # A thing that is not in the mapping is not pointed to either.
    assert "sku_key: it joins Sku, which is left out" in notes(text)


# ---------------------------------------------------------------------------
# What is said, and what is not
# ---------------------------------------------------------------------------


def test_only_what_is_meant_exactly_is_written(project: pathlib.Path) -> None:
    text = mapping(project)
    said = notes(text)
    for expected in (
        "Date: it means nothing in the vocabulary",
        (
            "Warehouse: it means acme:warehouse, which is a term and not a "
            "kind of thing"
        ),
        "InventorySnapshot: it is only close to acme:inventory",
        "country_code: its term is asked for, and not there yet",
        "unit_count: it is only related to acmeo:containsUnit",
        "total_gross_weight_kg: it is only close to acmeo:grossWeight",
        "direction: its codes mean terms, and no property says",
    ):
        assert expected in said
    # A key that is there for the database needs no explanation.
    assert "carrier_key:" not in said
    assert "<#Warehouse>" not in text


def test_a_code_needs_a_property_to_be_a_term(project: pathlib.Path) -> None:
    text = mapping(project)
    assert f"WHEN 'SEA' THEN '{ACME}sea-transport'" in text
    change(project, MODE, ", means: dcterms:type", "")
    text = mapping(project)
    assert "sea-transport" not in text
    assert "its codes mean terms, and no property says" in notes(text)
    # A property that holds a text has the code itself.
    old = "{type: TransportModeCode}"
    new = "{type: TransportModeCode, means: dcterms:identifier}"
    change(project, MODE, old, new)
    text = mapping(project)
    assert "sea-transport" not in text
    assert 'rr:column "\\"transport_mode_code\\""' in text


def test_values_have_the_datatype_of_their_column(
    project: pathlib.Path,
) -> None:
    text = mapping(project)
    date = 'rr:column "\\"shipped_date_key__calendar_date\\"" ; rr:datatype '
    assert f"{date}xsd:date" in text
    weight = 'rr:column "\\"gross_weight_kg\\"" ; rr:datatype xsd:decimal'
    assert weight in text
    # A whole number in a property of decimals is a decimal.
    unit = "tables/transport/shipment_unit.yaml"
    change(project, unit, "type: weight", "type: integer\n    unit: kg")
    assert weight in mapping(project)


def test_a_name_no_one_would_choose_is_still_read(
    project: pathlib.Path,
) -> None:
    """Quotes, braces and backslashes survive SQL, the template and Turtle."""
    odd = 'physical_name: \'the "{code}" \\ """\''
    change(project, CARRIER, "    title: SCAC\n", f"    {odd}\n")
    connection = database(
        project,
        "INSERT INTO mart.dim_carrier VALUES (1, 'ACMR', 'Rhine Road')",
    )
    query = query_of(mapping(project), "Carrier")
    assert connection.execute(query).fetchall() == [("ACMR", "Rhine Road")]


def test_a_long_name_is_not_cut_by_the_database(project: pathlib.Path) -> None:
    long = "physical_name: " + "x" * 60
    change(project, CARRIER, "    title: SCAC\n", f"    {long}\n")
    query = query_of(mapping(project), "Shipment")
    aliases = [
        line.rsplit(" AS ", 1)[1].strip('",')
        for line in query.splitlines()
        if " AS " in line
    ]
    assert len(set(aliases)) == len(aliases)
    assert max(map(len, aliases)) <= 63


@pytest.mark.parametrize(
    "dialect", ["postgres", "duckdb", "snowflake", "sqlserver"]
)
def test_every_query_is_one_the_database_reads(
    project: pathlib.Path, dialect: str
) -> None:
    sqlglot = pytest.importorskip("sqlglot")
    text = mapping(project, Options(dialect=dialect, schema=""))
    read = "tsql" if dialect == "sqlserver" else dialect
    for table in ("Carrier", "Shipment", "TransportMode"):
        assert sqlglot.parse_one(query_of(text, table), read=read)


LINK = "tables/transport/shipment_party.yaml"
LINKS = """\
fact: ShipmentParty
description: A party a shipment goes to.
fact_type: factless
grain: one row per party per shipment
grain_columns: [party, shipment_number]
means: acmeo:hasConsignee
dimensions:
  party: Party
  shipped_date: Date
degenerate_dimensions:
  shipment_number: {type: code, description: The shipment.}
"""


LINKED = """
INSERT INTO mart.fct_shipment_party
  (party_key, shipped_date_key, shipment_number)
VALUES (1, 20260330, 'S-1'), (2, 20260330, 'S-1');
"""


def test_a_table_can_mean_a_relation(project: pathlib.Path) -> None:
    """Each row is one statement, from a fact's own number to a dimension."""
    (project / LINK).write_text(LINKS, encoding="utf-8")
    text = mapping(project)
    own = text[text.index("# Left out:\n# - shipped_date") :]
    own = own[: own.index(" .\n")]
    assert "<#ShipmentParty> a rr:TriplesMap" in own
    assert "rr:class" not in own
    assert own.count("rr:predicate ") == 1
    assert f'rr:template "{ID}shipment/{{\\"shipment_number\\"}}"' in own
    assert "no part of it" in notes(own)
    connection = database(
        project,
        f"{ROWS}{LINKED}",
    )
    found = connection.execute(query_of(text, "ShipmentParty")).fetchall()
    connection.close()
    assert {frozenset(row) for row in found} == {
        frozenset({"S-1", "P-1042"}),
        frozenset({"S-1", "P/22 10"}),
    }
    made = api.generate(api.load(project), DUCKDB).artifacts
    said = json.loads(made["bindings.json"])
    table = next(t for t in said["tables"] if t["model"] == "ShipmentParty")
    assert "is" not in table  # a class, for who reads the manifest
    iri = f"{ONT}hasConsignee"
    assert table["about"] == [{"iri": iri, "match": "exact"}]
    line = "Each row links shipment_number to party_key by"
    assert line in made["sql/comments.sql"]
    page = site.build(api.load(project))["tables/shipment-party.html"]
    assert "Each row links Shipment number to Party." in page


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        (
            "grain_columns: [party, shipment_number]",
            "grain_columns: [party]",
            "the row's key doesn't name both",
        ),
        (
            "  shipment_number: {type: code",
            "  shipment_number: {type: integer",
            "shipment_number: no table has it as its whole key",
        ),
        (
            "party: Party",
            "party: Date",
            "party_key: Date doesn't say what its rows are",
        ),
    ],
)
def test_a_relation_without_two_ends_is_said(
    project: pathlib.Path, old: str, new: str, why: str
) -> None:
    (project / LINK).write_text(LINKS, encoding="utf-8")
    change(project, LINK, old, new)
    (said,) = [
        str(f.message)
        for f in api.check(api.load(project)).issues
        if f.code == "V913"
    ]
    assert said.startswith("acmeo:hasConsignee is a relation: it leads from")
    assert why in said


def test_the_first_of_the_key_comes_first_where_both_could(
    project: pathlib.Path,
) -> None:
    """What is part of what: the vocabulary can't say which end is which."""
    digest = next((project / "meaning").glob("*.json"))
    said = json.loads(digest.read_text(encoding="utf-8"))
    entity = next(
        e for e in said["entities"] if e["iri"] == f"{ONT}hasConsignee"
    )
    entity["domain"] = entity["range"] = [f"{ONT}Party"]
    digest.write_text(json.dumps(said), encoding="utf-8")
    links = LINKS.replace(
        "[party, shipment_number]", "[whole, part, shipment_number]"
    ).replace("  party: Party", "  part: Party\n  whole: Party")
    (project / LINK).write_text(links, encoding="utf-8")
    model = api.load(project)
    table = next(t for t in model.tables if t.name == "ShipmentParty")
    found = relation.of(model, table)
    assert found is not None
    assert [c.name for c in found.columns] == ["whole_key", "part_key"]


# ---------------------------------------------------------------------------
# A number that stands for a thing
# ---------------------------------------------------------------------------

SCAN = "tables/transport/scan.yaml"
SCANS = """\
fact: Scan
description: A scan of a shipping unit on its way.
fact_type: factless
grain: one row per scan
grain_columns: [scan_number]
means: acmeo:Scan
dimensions:
  day: Date
  carrier: {to: Carrier, means: acmeo:drivenBy}
degenerate_dimensions:
  scan_number: {type: code, means: dcterms:identifier}
  trip_number:
    type: code
    description: The trip the unit was on.
    means: acmeo:duringTrip
    determines: [day, carrier]
"""
TRIP = "tables/transport/trip.yaml"
TRIPS = """\
dimension: Trip
description: A trip of one truck.
scd_type: 1
natural_key: trip_number
means: acmeo:Trip
attributes:
  trip_number: {type: code, means: dcterms:identifier}
"""
SCANNED = """
INSERT INTO mart.fct_scan (day_key, carrier_key, scan_number, trip_number)
VALUES (20260330, 1, 'A', 'T 1'), (20260330, 1, 'B', 'T 1'),
       (20260331, 2, 'C', 'T 2');
"""


@pytest.fixture
def scans(project: pathlib.Path) -> pathlib.Path:
    """Add scans, each during a trip that has no table."""
    digest = project / "meaning" / "acme.digest.json"
    said = json.loads(digest.read_text(encoding="utf-8"))
    said["entities"] += [
        {
            "iri": f"{ONT}{name}",
            "kind": kind,
            "status": "approved",
            "name": {"en": label},
            "domain": [f"{ONT}{c}" for c in domain],
            "range": [f"{ONT}{c}" for c in reach],
        }
        for name, label, kind, domain, reach in (
            ("Scan", "Scan", "class", (), ()),
            ("Trip", "Trip", "class", (), ()),
            ("duringTrip", "during trip", "object", ("Scan",), ("Trip",)),
            ("drivenBy", "driven by", "object", ("Trip",), ("Carrier",)),
        )
    ]
    digest.write_text(json.dumps(said), encoding="utf-8")
    (project / SCAN).write_text(SCANS, encoding="utf-8")
    return project


def found(root: pathlib.Path, *codes: str) -> list[str]:
    """List what a check finds, of these rules or of all."""
    return [
        f"{i.code} {i.message}"
        for i in api.check(api.load(root)).issues
        if i.severity != "info" and (not codes or i.code in codes)
    ]


def map_of(text: str, name: str) -> str:
    """Read one triples map."""
    own = text[text.index(f"<#{name}> a rr:TriplesMap") :]
    return own[: own.index(" .\n")]


def test_a_number_can_stand_for_a_thing_without_a_table(
    scans: pathlib.Path,
) -> None:
    """The trip gets an address, and what its number determines."""
    assert not found(scans)
    text = mapping(scans)
    row, trip = map_of(text, "Scan"), map_of(text, "Scan-trip_number")
    at = f'rr:template "{ID}trip/{{\\"trip_number\\"}}"'
    assert f"rr:predicate acmeo:duringTrip ;\n    rr:objectMap [ {at}" in row
    assert "drivenBy" not in row
    assert f"rr:subjectMap [ {at} ; rr:class acmeo:Trip ]" in trip
    assert trip.count("rr:predicate ") == trip.count("acmeo:drivenBy") == 1
    connection = database(scans, f"{ROWS}{SCANNED}")
    rows = connection.execute(query_of(text, "Scan-trip_number")).fetchall()
    connection.close()
    assert sorted(rows) == [("T 1", "ACMR"), ("T 2", "NSEA")]


def test_what_a_number_determines_is_checked_and_shown(
    scans: pathlib.Path,
) -> None:
    made = api.generate(api.load(scans), DUCKDB).artifacts
    connection = database(scans, f"{ROWS}{SCANNED}")
    checks = [
        part
        for part in made["sql/expectations.sql"].split(";")
        if 'every row with one "trip_number"' in part
    ]
    assert len(checks) == 2
    assert not any(connection.execute(sql).fetchall() for sql in checks)
    connection.execute("UPDATE mart.fct_scan SET day_key = 20260331")
    connection.execute(
        "UPDATE mart.fct_scan SET carrier_key = 2 WHERE scan_number = 'B'"
    )
    assert [connection.execute(sql).fetchall() for sql in checks] == [
        [],
        [("T 1", 2)],
    ]
    connection.close()
    said = json.loads(made["bindings.json"])
    table = next(t for t in said["tables"] if t["model"] == "Scan")
    of = {c["name"]: c.get("of") for c in table["columns"]}
    assert of.pop("carrier_key") == {
        "column": "trip_number",
        "is": f"{ONT}Trip",
    }
    # The day means nothing yet, so there is nothing to be about.
    assert not any(of.values())
    line = "The same in every row with one value: day_key, carrier_key."
    assert line in made["sql/comments.sql"]
    assert '"determines": ["day_key", "carrier_key"]' in made["python/mart.py"]
    reference = next(t for r, t in made.items() if r.endswith("model.md"))
    assert "each has one `day_key`, `carrier_key`" in reference
    page = site.build(api.load(scans))["tables/scan.html"]
    assert (
        "Rows with the same Trip number have the same Day and Carrier. "
        "Each number is one trip." in page
    )


def test_a_number_leads_to_its_row_where_there_is_one(
    scans: pathlib.Path,
) -> None:
    """The address stays the same when the trips get a table."""
    (scans / TRIP).write_text(TRIPS, encoding="utf-8")
    assert not found(scans)
    text = mapping(scans)
    at = f'rr:template "{ID}trip/{{\\"trip_number\\"}}"'
    for name in ("Trip", "Scan", "Scan-trip_number"):
        assert at in map_of(text, name)
    # The table alone is enough for the link, and says what it is about.
    change(scans, SCAN, "    determines: [day, carrier]\n", "")
    change(scans, SCAN, "{to: Carrier, means: acmeo:drivenBy}", "Carrier")
    assert not found(scans)
    text = mapping(scans)
    assert at in map_of(text, "Scan")
    assert "Scan-trip_number" not in text


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        (
            "    determines: [day, carrier]\n",
            "",
            [
                "V903 list it under determines: of trip_number",
                "V906 list under determines: what all its rows share",
            ],
        ),
        (
            "[day, carrier]",
            "[carrier, trip_number]",
            ["P001 trip_number is this column itself"],
        ),
        (
            "[day, carrier]",
            "[carrier, dya]",
            ["P001 dya is not a dimension or degenerate dimension"],
        ),
        (
            "grain_columns: [scan_number]",
            "grain_columns: [trip_number]",
            ["V208 trip_number alone is the grain, so each has one row"],
        ),
    ],
)
def test_a_wrong_determines_is_said(
    scans: pathlib.Path, old: str, new: str, why: list[str]
) -> None:
    change(scans, SCAN, old, new)
    said = found(scans)
    assert len(said) == len(why), said
    for line, expected in zip(sorted(said), why, strict=True):
        code, _, words = expected.partition(" ")
        assert line.startswith(code)
        assert words in line


def test_a_measure_is_not_determined(scans: pathlib.Path) -> None:
    """An amount for the whole trip on every scan is counted twice."""
    more = "measures:\n  distance: {type: integer, unit: km, "
    more += "additivity: additive, description: Of the trip.}\n"
    (scans / SCAN).write_text(
        SCANS.replace("[day, carrier]", "[carrier, distance]") + more,
        encoding="utf-8",
    )
    (line,) = found(scans)
    assert "distance is a measure" in line
    assert "a table with one row for each trip_number" in line


def test_a_thing_is_not_put_where_another_is(scans: pathlib.Path) -> None:
    """A table with the trips by another key, and one with the same name."""
    other = TRIPS.replace("trip_number", "trip_code")
    (scans / TRIP).write_text(other, encoding="utf-8")
    (line,) = found(scans, "V906")
    assert "Trip has a row for each, and this is not its key" in line
    (scans / TRIP).write_text(
        other.replace("acmeo:Trip", "{nothing: technical}"), encoding="utf-8"
    )
    said = notes(mapping(scans))
    assert "trip_number: the rows of Trip are at the addresses" in said


def test_a_property_of_the_row_stays_the_rows(scans: pathlib.Path) -> None:
    """What the vocabulary says of a scan is not said of its trip."""
    digest = scans / "meaning" / "acme.digest.json"
    text = digest.read_text(encoding="utf-8")
    said = json.loads(text)
    entity = next(e for e in said["entities"] if e["iri"] == f"{ONT}drivenBy")
    entity["domain"] = [f"{ONT}Scan"]
    digest.write_text(json.dumps(said), encoding="utf-8")
    assert not found(scans)
    made = mapping(scans)
    assert "acmeo:drivenBy" in map_of(made, "Scan")
    assert "acmeo:drivenBy" not in map_of(made, "Scan-trip_number")


def test_a_relation_has_to_lead_to_one_kind_of_thing(
    scans: pathlib.Path,
) -> None:
    digest = scans / "meaning" / "acme.digest.json"
    text = digest.read_text(encoding="utf-8")
    for reach, why in (
        (["Trip", "Pallet"], "and nothing says which"),
        ([], "doesn't say what kind of thing it leads to"),
    ):
        said = json.loads(text)
        entity = next(
            e for e in said["entities"] if e["iri"] == f"{ONT}duringTrip"
        )
        entity["range"] = [f"{ONT}{c}" for c in reach]
        digest.write_text(json.dumps(said), encoding="utf-8")
        assert any(why in line for line in found(scans, "V906"))


def test_a_meaning_is_proposed_for_what_a_number_determines(
    scans: pathlib.Path,
) -> None:
    """From the trip to the carrier: from a scan, nothing leads there."""
    change(scans, SCAN, "{to: Carrier, means: acmeo:drivenBy}", "Carrier")
    model = api.load(scans)
    proposed = {s.where: s.written for s in suggest.plan(model).found}
    assert proposed["Scan.carrier_key"] == "acmeo:drivenBy"


LINKED_SCAN = """\
fact: Scan
description: A scan of a pallet on the way.
fact_type: factless
grain: one row per scan
grain_columns: [scan_number]
means: acmeo:Scan
dimensions:
  trip: {to: Trip, means: acmeo:duringTrip, determines: [carrier]}
  carrier: {to: Carrier, means: acmeo:drivenBy}
degenerate_dimensions:
  scan_number: {type: text(10), means: dcterms:identifier}
"""


@pytest.fixture
def linked(scans: pathlib.Path) -> pathlib.Path:
    """Let a scan link to its trip, and not only have its number."""
    (scans / TRIP).write_text(TRIPS, encoding="utf-8")
    (scans / SCAN).write_text(LINKED_SCAN, encoding="utf-8")
    return scans


def test_what_a_link_determines_is_about_its_member(
    linked: pathlib.Path,
) -> None:
    """The carrier drives the trip, and not the scan."""
    assert not found(linked, "V903", "V904", "V208")
    model = api.load(linked)
    text = mapping(linked)
    row, trip = map_of(text, "Scan"), map_of(text, "Scan-trip_key")
    assert "acmeo:drivenBy" not in row
    assert "acmeo:drivenBy" in trip
    at = f'rr:template "{ID}trip/{{\\"trip_key__trip_number\\"}}"'
    assert at in row
    assert f"rr:subjectMap [ {at} ; rr:class acmeo:Trip ]" in trip
    said = json.loads(api.generate(model, DUCKDB).artifacts["bindings.json"])
    table = next(t for t in said["tables"] if t["model"] == "Scan")
    of = {c["name"]: c.get("of") for c in table["columns"] if c.get("of")}
    assert of == {"carrier_key": {"column": "trip_key", "is": f"{ONT}Trip"}}


def test_v903_names_the_link_that_could_determine_it(
    linked: pathlib.Path,
) -> None:
    change(linked, SCAN, ", determines: [carrier]", "")
    [one] = found(linked, "V903")
    assert one.endswith(
        "if it is the same in every row with one trip, list it under "
        "determines: of trip"
    )


def test_a_fact_about_each_member_is_about_the_same_thing(
    linked: pathlib.Path,
) -> None:
    """One row for each trip says more about it, and is no second trip."""
    (linked / "tables/transport/trip_result.yaml").write_text(
        LINKED_SCAN.replace("fact: Scan", "fact: TripResult")
        .replace("grain_columns: [scan_number]", "grain_columns: [trip]")
        .replace("per scan", "per trip")
        .replace("means: acmeo:Scan", "means: acmeo:Trip")
        .replace("means: acmeo:duringTrip, ", ""),
        encoding="utf-8",
    )
    text = mapping(linked)
    assert "trip-result/" not in text
    own = map_of(text, "TripResult")
    assert f'rr:subjectMap [ rr:template "{ID}trip/' in own


def test_an_address_has_the_order_of_the_key(linked: pathlib.Path) -> None:
    """As the file has it, and not as the table has its columns."""
    change(
        linked,
        TRIP,
        "natural_key: trip_number\n",
        "natural_key: [carrier, trip_number]\n"
        "dimensions: {carrier: {to: Carrier, means: acmeo:drivenBy}}\n",
    )
    at = 'trip/{\\"carrier_key__scac\\"}/{\\"trip_number\\"}'
    assert at in map_of(mapping(linked), "Trip")
