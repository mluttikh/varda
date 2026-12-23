"""The test suite.

Structured around what could actually go wrong rather than around the module
layout: a section per property the design depends on. The largest section is
extension validation, because those are the failures that are unfixable once
somebody has shipped a model against them.

That arrangement is worth keeping and stopped being visible. At four thousand
lines the sections are the index, so they are listed here — a banner rule is
one of these, and `# --- name ---` is a subsection of the banner above it,
never a section in its own right.

    Helpers
    The model layer
    Rules — one per rule, named for the failure it catches
    The rule set itself
    The registry and the extension mechanism
    Extension validation — unfixable once somebody has shipped against it
    Generation
    The command line
    varda.toml — the extension route that needs no Python at all
    Distribution — the routes a shipped extension takes
    The namespace — the one identifier that can never change
    Versioning columns
    Hierarchies — the named paths a dimension is drilled down
    Bridges, and the annotations that carry structure
    Identity — what makes two rows the same thing
    Physical names — the collisions no rule used to see
    Dialects — the spellings the one model comes out in
    Types — what a column says it holds
    Constraints — how much the database is asked to police
    Interop — the claim that a Varda model is an ordinary LinkML schema
    SQLAlchemy — the same model as objects, checked against the DDL
    Portability — what only breaks on somebody else's machine
    The public boundary — what an extension is entitled to import
    Rules that raise — somebody else's code failing inside this one
    Imports — when a model is more than one file
    Directories — output whose file names come from the model
    Settings — what a generator reads from varda.toml
    Binding — the ontology a model is bound to
"""

from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import decimal
import importlib
import importlib.metadata
import json
import pathlib
import re
import shutil
import subprocess
import textwrap
import warnings
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

import duckdb
import pytest
import sqlalchemy as sa
import sqlglot
import yaml
from linkml_runtime.utils.schemaview import SchemaView
from sqlalchemy.dialects import mssql as sa_mssql
from sqlalchemy.dialects import postgresql as sa_postgresql
from sqlalchemy.schema import CreateSequence, CreateTable
from sqlglot import expressions as sqlglot_exp

from varda import (
    __version__,
    analysis,
    api,
    cli,
    gen_binding_assertions,
    gen_bindings,
    gen_comments,
    gen_docs,
    gen_sql,
    gen_sqlalchemy,
    registry,
)
from varda import bind as bind_module
from varda import claims as varda_claims
from varda import ext as ext_module
from varda import fix as fix_module
from varda import pin as pin_module
from varda import snapshot as varda_snapshot
from varda import suggest as suggest_module
from varda.analysis import physical_name
from varda.ext import (
    Column,
    Context,
    Extension,
    ExtensionError,
    Finding,
    Generator,
    Issue,
    Model,
    Options,
    Rule,
    RuleError,
    RuleSet,
    Severity,
)
from varda.gen_assertions import generate as generate_assertions
from varda.gen_docs import generate as generate_docs
from varda.gen_expectations import generate as generate_expectations
from varda.gen_sql import GenerationError
from varda.gen_sql import generate as generate_sql
from varda.registry import PROFILE, TYPES, Config, Registry
from varda.rules import REPORTED_ELSEWHERE
from varda.snapshot import Enumeration, PermissibleValue, Place, table_of

if TYPE_CHECKING:
    import enum as enum_module
    from collections.abc import Iterator, Sequence

    from varda.vocabulary import Vocabulary

ROOT = pathlib.Path(__file__).parents[1]
EXAMPLES = ROOT / "examples"
RETAIL = EXAMPLES / "retail.yaml"
SNOWFLAKE = EXAMPLES / "snowflake.yaml"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def build(
    tmp_path: pathlib.Path,
    classes: dict[str, Any],
    imports: list[str] | None = None,
    extensions: Sequence[Extension] = (),
    registry: Registry | None = None,
) -> Model:
    """Write a minimal LinkML schema and load it as a model.

    Tests state only the classes they care about. Everything a rule needs to
    be *provoked* is in the class; everything else is boilerplate that would
    otherwise be repeated thirty times and read past.

    Loaded under Varda plus ``extensions`` and nothing installed, so a test
    sees exactly the extension set it names — and through that set's import
    map, so it can write ``imports=["varda"]`` and resolve the profile. A
    test about discovery passes the ``registry`` it discovered instead.
    """
    schema = {
        "id": "https://example.org/t",
        "name": "t",
        "prefixes": {
            "linkml": "https://w3id.org/linkml/",
            "varda": "https://w3id.org/varda/",
        },
        "default_prefix": "t",
        "default_range": "string",
        "imports": ["linkml:types", *(imports or [])],
        "classes": classes,
    }
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(schema), encoding="utf-8")
    if registry is not None:
        return api.load(path, registry)
    return load(path, *extensions)


def load(path: pathlib.Path, *extensions: Extension) -> Model:
    """Load a model under Varda plus exactly ``extensions``."""
    return api.load(path, Registry.of(*extensions))


def findings(model: Model, **kwargs: Any) -> list[Issue]:
    """Check a model and return what was found, in rule order."""
    return list(api.check(model, **kwargs).issues)


def codes(model: Model) -> set[str]:
    """Return the rule codes that fired against a model."""
    return {f.code for f in findings(model)}


def vocabulary(*extensions: Extension) -> Vocabulary:
    """Return what Varda plus ``extensions`` declare."""
    return Registry.of(*extensions).vocabulary


def dimension(**extra: Any) -> dict[str, Any]:
    """Build a minimal legal dimension, for tests that need one to point at."""
    base: dict[str, Any] = {
        "annotations": {"varda:role": "DIMENSION", "varda:scd": "TYPE_1"},
        "attributes": {
            "d_key": {
                "range": "integer",
                "annotations": {"varda:role": "SURROGATE_KEY"},
            },
            # Required, because a dimension's only identity being absent is
            # what V307 is about and every test would otherwise carry it.
            "d_id": {
                "required": True,
                "annotations": {"varda:role": "NATURAL_KEY"},
            },
        },
    }
    base.update(extra)
    return base


def versioned(**columns: Any) -> dict[str, Any]:
    """Build a type-2 dimension carrying the given versioning columns."""
    base = dimension()
    base["annotations"] = {"varda:role": "DIMENSION", "varda:scd": "TYPE_2"}
    base["attributes"] = {**base["attributes"], **columns}
    return base


def _col(role: str, rng: str = "datetime") -> dict[str, Any]:
    return {"range": rng, "annotations": {"varda:role": role}}


# ---------------------------------------------------------------------------
# The model layer
# ---------------------------------------------------------------------------


def test_example_loads() -> None:
    model = load(RETAIL)
    assert len(model.tables) == 8
    assert len(model.facts) == 2
    assert len(model.dimensions) == 5
    assert len(model.bridges) == 1


@pytest.mark.parametrize("path", [RETAIL, SNOWFLAKE], ids=lambda p: p.stem)
def test_every_example_is_clean(path: pathlib.Path) -> None:
    """A shipped example must pass its own rules.

    An example that does not conform is worse than no example: it is the
    first thing anybody copies.
    """
    assert findings(load(path)) == []


@pytest.mark.parametrize("path", [RETAIL, SNOWFLAKE], ids=lambda p: p.stem)
def test_every_example_generates_runnable_ddl(path: pathlib.Path) -> None:
    """And its DDL must execute, which is a separate claim from conforming.

    `snowflake.yaml` is the one that would have caught the ordering bug:
    its dimensions reference each other, so by-name creation order emits a
    foreign key before its target exists.
    """
    executes(generate_sql(load(path)))


def test_the_snowflake_example_uses_the_forms_it_exists_for() -> None:
    """It is there to be the runnable version of what Concepts describes.

    Asserted rather than assumed: an example added to cover four forms is
    one edit away from covering three, and nothing else would notice.
    """
    model = load(SNOWFLAKE)
    levels = [
        lv
        for table in model.dimensions
        for hierarchy in table.hierarchies
        for lv in hierarchy.levels
    ]
    assert any(lv.is_reference for lv in levels), "no reference level"
    assert any(lv.key is not None for lv in levels), "no declared level key"
    assert any(len(t.unique_keys) > 1 for t in model.dimensions), (
        "no dimension identified two ways"
    )
    assert any(
        c.references is not None
        and (m := c.references.target) is not None
        and m.is_dimension
        for t in model.dimensions
        for c in t.foreign_keys
    ), "no dimension references another dimension"


@pytest.mark.parametrize(
    ("logical", "expected"),
    [
        ("DimCustomer", "dim_customer"),
        ("FctSale", "fct_sale"),
        ("already_snake", "already_snake"),
        ("HTTPRequest", "httprequest"),
        ("Dim2Store", "dim2_store"),
    ],
)
def test_physical_name(logical: str, expected: str) -> None:
    assert physical_name(logical) == expected


def test_physical_name_override(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "DimThing": dimension(
                annotations={
                    "varda:role": "DIMENSION",
                    "varda:physical_name": "d_thing_v2",
                }
            )
        },
    )
    assert model.tables[0].physical == "d_thing_v2"


def test_columns_include_inherited(tmp_path: pathlib.Path) -> None:
    """A table inheriting columns sees them.

    Read through `class_induced_slots` rather than `attributes`, because a
    validator that does not understand inheritance disagrees with a model
    that uses it, and nobody can debug that.
    """
    model = build(
        tmp_path,
        {
            "Base": {
                "attributes": {
                    "audit_ts": {
                        "range": "datetime",
                        "annotations": {"varda:role": "ATTRIBUTE"},
                    }
                }
            },
            "DimThing": {**dimension(), "is_a": "Base"},
        },
    )
    table = model.table("DimThing")
    assert table is not None
    assert "audit_ts" in {c.name for c in table.columns}


def test_a_model_may_import_the_profile(tmp_path: pathlib.Path) -> None:
    """`imports: - varda` resolves and changes nothing about the model.

    The reason `varda importmap` exists. A profile is an ordinary LinkML
    schema, so importing it brings its classes into the model's view — and
    the classes declaring the vocabulary must not become tables. Checked
    end to end rather than against `is_model_object` alone, because the
    symptom was sixteen findings, not one predicate.
    """
    model = build(tmp_path, {"DimThing": dimension()}, imports=["varda"])
    assert [t.name for t in model.tables] == ["DimThing"]
    assert codes(model) == set()


def test_a_class_declaring_vocabulary_is_not_a_table(
    tmp_path: pathlib.Path,
) -> None:
    """Flag a class that declares annotations rather than using them.

    Matched across prefixes, so an extension's own declaration class is
    excluded on the same terms as Varda's — an extension that had to be
    special-cased here would not be using the mechanism the core uses.
    """
    model = build(
        tmp_path,
        {
            "DimThing": dimension(),
            "MyTableAnnotations": {
                "annotations": {"varda:applies_to": "table"},
                "attributes": {"whatever": {"range": "string"}},
            },
            "AcmeTableAnnotations": {
                "annotations": {"acme:applies_to": "table"},
                "attributes": {"cost_center": {"range": "string"}},
            },
        },
    )
    assert [t.name for t in model.tables] == ["DimThing"]


# ---------------------------------------------------------------------------
# Rules — one test per rule, naming the failure it is meant to catch
# ---------------------------------------------------------------------------


def test_v001_unknown_annotation(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "DimThing": dimension(
                annotations={"varda:role": "DIMENSION", "varda:grian": "x"}
            )
        },
    )
    assert "V001" in codes(model)


def test_v001_message_names_the_profile(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "DimThing": dimension(
                annotations={"varda:role": "DIMENSION", "varda:nope": "x"}
            )
        },
    )
    found = [f for f in findings(model) if f.code == "V001"]
    assert "varda.yaml" in found[0].message


def test_v002_bad_enum_value(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {"DimThing": dimension(annotations={"varda:role": "dimenson"})},
    )
    found = [f for f in findings(model) if f.code == "V002"]
    assert found
    assert "TableRole" in found[0].message


def test_v003_unknown_prefix(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "DimThing": dimension(
                annotations={"varda:role": "DIMENSION", "nope:thing": "x"}
            )
        },
    )
    found = [f for f in findings(model) if f.code == "V003"]
    assert found
    assert found[0].severity == "warning"


def test_v003_is_not_an_error() -> None:
    """A model annotated by an uninstalled extension is still portable.

    Erroring here would mean a model could only be read on machines with
    every contributing extension installed, which defeats the purpose of
    annotations being inert to tools that do not understand them.
    """
    v003 = Registry.of().rule("V003")
    assert v003 is not None
    assert v003.severity == "warning"


def _instantiating(
    tmp_path: pathlib.Path, table: str | None = None, column: str | None = None
) -> Model:
    """Build a dimension declaring the given `instantiates`, if any."""
    cls = dimension()
    if table is not None:
        cls["instantiates"] = [table]
    if column is not None:
        cls["attributes"]["d_key"]["instantiates"] = [column]
    return build(tmp_path, {"DimThing": cls})


def test_v005_the_right_metaclass_passes(tmp_path: pathlib.Path) -> None:
    """The declaration Varda's own examples carry.

    `instantiates` is LinkML's metaslot for exactly the relationship the
    profile already describes from the other side with `varda:applies_to`:
    a class whose attributes are the annotation keys legal on an element.
    Varda built that mechanism before declaring it; this is the declaration.
    """
    model = _instantiating(
        tmp_path, "varda:TableAnnotations", "varda:ColumnAnnotations"
    )
    assert "V005" not in codes(model)


def test_v005_is_optional(tmp_path: pathlib.Path) -> None:
    """Silence is not a finding.

    Every annotated column is governed by the same class, so the
    declaration restates what the annotations imply and Varda needs none of
    it. Requiring it would put a constant on forty-two columns of
    `retail.yaml` to say something the next line already says.
    """
    assert "V005" not in codes(_instantiating(tmp_path))


def test_v005_a_metaclass_for_the_other_kind(tmp_path: pathlib.Path) -> None:
    """The failure worth catching: a declaration that reads correctly.

    `varda:ColumnAnnotations` on a class is a real name, spelled right, in
    an active profile — everything except true. Nothing else in the file
    would report it.
    """
    model = _instantiating(
        tmp_path, "varda:ColumnAnnotations", "varda:TableAnnotations"
    )
    found = [f for f in findings(model) if f.code == "V005"]
    assert len(found) == 2
    assert "governs a column and this is a table" in found[0].message


def test_v005_an_unknown_metaclass(tmp_path: pathlib.Path) -> None:
    model = _instantiating(tmp_path, "varda:NoSuchThing")
    found = [f for f in findings(model) if f.code == "V005"]
    assert len(found) == 1
    assert "no active profile declares" in found[0].message


def test_v005_a_bare_name_names_nothing(tmp_path: pathlib.Path) -> None:
    """An annotation class belongs to the extension that declares it.

    A bare `TableAnnotations` says nothing about whose, and resolving it
    against the union of everybody's vocabulary is the collision V001
    already refuses to make.
    """
    found = [
        f
        for f in findings(_instantiating(tmp_path, "TableAnnotations"))
        if f.code == "V005"
    ]
    assert len(found) == 1


def test_governs_is_the_inverse_of_applies_to() -> None:
    """One relationship, read from both ends, against the shipped profile."""
    assert vocabulary().governs("varda:TableAnnotations") == "table"
    assert vocabulary().governs("varda:ColumnAnnotations") == "column"
    assert vocabulary().governs("varda:Hierarchy") is None
    assert vocabulary().governs("TableAnnotations") is None


def test_v101_table_without_role(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "Thing": {
                "annotations": {
                    "varda:grain_statement": "one row per thing here"
                }
            }
        },
    )
    assert "V101" in codes(model)


def test_v102_column_without_role(tmp_path: pathlib.Path) -> None:
    table = dimension()
    table["attributes"]["stray"] = {"range": "string"}
    model = build(tmp_path, {"DimThing": table})
    assert "V102" in codes(model)


def _fact(**annotations: Any) -> dict[str, Any]:
    """Build a fact with one foreign key and one degenerate dimension.

    Enough structure for a legal grain to be built out of, so grain tests can
    vary only the annotation under test.
    """
    return {
        "annotations": {"varda:role": "FACT", **annotations},
        "attributes": {
            "d_key": {
                "range": "integer",
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            },
            "ticket": {"annotations": {"varda:role": "DEGENERATE_DIMENSION"}},
            "amount": {
                "range": "decimal",
                "unit": {"symbol": "EUR"},
                "annotations": {
                    "varda:role": "MEASURE",
                    "varda:additivity": "ADDITIVE",
                },
            },
        },
    }


def test_v103_fact_without_grain(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": _fact(**{"varda:grain_statement": "one row per ticket"}),
            "DimThing": dimension(),
        },
    )
    assert "V201" in codes(model)


def test_v104_fact_without_grain_statement(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {"FctX": _fact(**{"varda:grain": ["d_key"]}), "DimThing": dimension()},
    )
    assert "V202" in codes(model)


def test_v104_grain_statement_is_a_phrase(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": _fact(
                **{"varda:grain": ["d_key"], "varda:grain_statement": "daily"}
            ),
            "DimThing": dimension(),
        },
    )
    assert "V202" in codes(model)


def test_v114_grain_names_a_missing_column(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": _fact(
                **{
                    "varda:grain": ["d_key", "nonesuch"],
                    "varda:grain_statement": "one row per thing per other",
                }
            ),
            "DimThing": dimension(),
        },
    )
    assert "V203" in codes(model)


def test_v115_grain_cannot_be_built_from_a_measure(
    tmp_path: pathlib.Path,
) -> None:
    """A measure in a grain is the diagnostic form of a real confusion.

    A fact identified by one of its own measurements gains a second row every
    time the same event is measured differently, which is the double counting
    the grain exists to rule out.
    """
    model = build(
        tmp_path,
        {
            "FctX": _fact(
                **{
                    "varda:grain": ["d_key", "amount"],
                    "varda:grain_statement": "one row per thing per amount",
                }
            ),
            "DimThing": dimension(),
        },
    )
    assert "V204" in codes(model)


def test_a_well_formed_grain_is_quiet(tmp_path: pathlib.Path) -> None:
    """The grain rules stay silent on a fact that declares both halves.

    Worth asserting explicitly: six rules now read the grain, and a suite
    that only ever checks that they fire cannot tell an alert validator from
    a noisy one.
    """
    model = build(
        tmp_path,
        {"FctX": _required_grain(), "DimThing": dimension()},
    )
    fired = codes(model)
    assert not fired & {"V201", "V202", "V203", "V204", "V207"}


def _required_grain() -> dict[str, Any]:
    """Build a fact whose grain is two populated columns, legal throughout."""
    fact = _fact(
        **{
            "varda:grain": ["d_key", "ticket"],
            "varda:grain_statement": "one row per ticket per thing",
            "varda:fact_type": "TRANSACTION",
        }
    )
    for name in ("d_key", "ticket"):
        fact["attributes"][name]["required"] = True
    return fact


def test_v207_a_grain_column_that_may_be_absent(
    tmp_path: pathlib.Path,
) -> None:
    fact = _required_grain()
    del fact["attributes"]["ticket"]["required"]
    model = build(tmp_path, {"FctX": fact, "DimThing": dimension()})
    found = [f for f in findings(model) if f.code == "V207"]
    assert [str(f.subject) for f in found] == ["FctX.ticket"]
    assert found[0].severity == "warning"


def test_v207_reads_a_bridge_grain_too(tmp_path: pathlib.Path) -> None:
    """A grain is wrong wherever it appears, as V203 already holds."""
    bridge = {
        "annotations": {
            "varda:role": "BRIDGE",
            "varda:grain": ["d_key"],
            "varda:grain_statement": "one row per thing in a group",
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            }
        },
    }
    model = build(tmp_path, {"BridgeX": bridge, "DimThing": dimension()})
    assert "V207" in codes(model)


def test_a_nullable_grain_does_not_hold(tmp_path: pathlib.Path) -> None:
    """Why V207 exists: the grain is emitted, and admits the same row twice.

    Three loads of one receipt line with no ticket number are three rows,
    under a `UNIQUE` that states they cannot be.
    """
    fact = _required_grain()
    del fact["attributes"]["ticket"]["required"]
    model = build(tmp_path, {"FctX": fact, "DimThing": dimension()})
    conn = duckdb.connect()
    conn.execute(generate_sql(model))
    conn.execute("INSERT INTO mart.dim_thing (d_key, d_id) VALUES (1, 'a')")
    for _ in range(3):
        conn.execute(
            "INSERT INTO mart.fct_x (d_key, ticket, amount) "
            "VALUES (1, NULL, 9.5)"
        )
    kept = conn.execute("SELECT count(*) FROM mart.fct_x").fetchone()
    assert kept == (3,)


def test_v105_dimension_without_surrogate_key(
    tmp_path: pathlib.Path,
) -> None:
    table = dimension()
    del table["attributes"]["d_key"]
    model = build(tmp_path, {"DimThing": table})
    assert "V301" in codes(model)


def test_v105_dimension_with_two_surrogate_keys(
    tmp_path: pathlib.Path,
) -> None:
    table = dimension()
    table["attributes"]["other_key"] = {
        "range": "integer",
        "annotations": {"varda:role": "SURROGATE_KEY"},
    }
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V301"]
    assert found
    assert "found 2" in found[0].message


def test_v106_dimension_without_natural_key(tmp_path: pathlib.Path) -> None:
    table = dimension()
    del table["attributes"]["d_id"]
    model = build(tmp_path, {"DimThing": table})
    assert "V302" in codes(model)


def test_v107_fact_without_foreign_key(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per thing that happened",
                },
                "attributes": {
                    "amount": {
                        "range": "decimal",
                        "unit": {"symbol": "EUR"},
                        "annotations": {
                            "varda:role": "MEASURE",
                            "varda:additivity": "ADDITIVE",
                        },
                    }
                },
            }
        },
    )
    assert "V401" in codes(model)


def test_v108_foreign_key_without_target(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per thing that happened",
                },
                "attributes": {
                    "d_key": {
                        "range": "integer",
                        "annotations": {"varda:role": "FOREIGN_KEY"},
                    }
                },
            }
        },
    )
    assert "V402" in codes(model)


def test_v109_foreign_key_target_missing(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per thing that happened",
                },
                "attributes": {
                    "d_key": {
                        "range": "integer",
                        "annotations": {
                            "varda:role": "FOREIGN_KEY",
                            "varda:references": "DimGhost",
                        },
                    }
                },
            }
        },
    )
    assert "V403" in codes(model)


def test_v110_foreign_key_points_at_a_fact(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctA": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per thing that happened",
                    "varda:fact_type": "TRANSACTION",
                },
                "attributes": {
                    "b_key": {
                        "range": "integer",
                        "annotations": {
                            "varda:role": "FOREIGN_KEY",
                            "varda:references": "FctB",
                        },
                    }
                },
            },
            "FctB": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per other thing",
                    "varda:fact_type": "TRANSACTION",
                },
                "attributes": {
                    "d_key": {
                        "range": "integer",
                        "annotations": {
                            "varda:role": "FOREIGN_KEY",
                            "varda:references": "DimThing",
                        },
                    }
                },
            },
            "DimThing": dimension(),
        },
    )
    assert "V404" in codes(model)


def _referring(target: str, **column: Any) -> dict[str, Any]:
    """Build a legal fact whose one foreign key points at ``target``.

    Keyed on the foreign key alone and factless, so a test varies only the
    reference under test and nothing else fires.
    """
    return {
        "annotations": {
            "varda:role": "FACT",
            "varda:fact_type": "FACTLESS",
            "varda:grain": ["x_key"],
            "varda:grain_statement": "one row per thing that happened",
        },
        "attributes": {
            "x_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": target,
                },
                **column,
            }
        },
    }


def _bridge() -> dict[str, Any]:
    """Build a legal bridge, with nothing for a foreign key to land on."""
    return {
        "annotations": {"varda:role": "BRIDGE"},
        "attributes": {
            "d_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            }
        },
    }


def test_the_reference_fixture_is_clean(tmp_path: pathlib.Path) -> None:
    """The baseline the V406 to V408 tests vary, so a finding is theirs."""
    model = build(
        tmp_path, {"FctX": _referring("DimThing"), "DimThing": dimension()}
    )
    assert findings(model) == []


def test_v406_a_foreign_key_to_a_bridge(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": _referring("BridgeX"),
            "BridgeX": _bridge(),
            "DimThing": dimension(),
        },
    )
    found = [f for f in findings(model) if f.code == "V406"]
    assert [str(f.subject) for f in found] == ["FctX.x_key"]
    assert found[0].severity == "error"


def test_a_reference_to_a_bridge_generates_nothing(
    tmp_path: pathlib.Path,
) -> None:
    """Why V406 exists: every generator drops the reference without a word.

    V404 permits it and V103 keeps a surrogate key off the bridge, so it
    passed `--strict` and emitted no constraint and no orphan check.
    """
    model = build(
        tmp_path,
        {
            "FctX": _referring("BridgeX"),
            "BridgeX": _bridge(),
            "DimThing": dimension(),
        },
    )
    fact_ddl = generate_sql(model).split('"mart"."fct_x"')[1]
    assert "FOREIGN KEY" not in fact_ddl
    assert "fct_x.x_key ->" not in generate_assertions(model)


def test_v407_a_foreign_key_of_another_type(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": _referring("DimThing", range="string"),
            "DimThing": dimension(),
        },
    )
    found = [f for f in findings(model) if f.code == "V407"]
    assert [str(f.subject) for f in found] == ["FctX.x_key"]
    assert "'integer'" in found[0].message


def test_a_mistyped_reference_does_not_execute(
    tmp_path: pathlib.Path,
) -> None:
    """Why V407 exists: `check` passed, and the DDL it certified fails."""
    model = build(
        tmp_path,
        {
            "FctX": _referring("DimThing", range="string"),
            "DimThing": dimension(),
        },
    )
    with pytest.raises(duckdb.Error, match="incompatible types"):
        duckdb.connect().execute(generate_sql(model))


def test_v407_reads_through_a_declared_type(tmp_path: pathlib.Path) -> None:
    """A schema's own `typeof: integer` key stores an integer.

    Compared on what each column stores rather than on the range as
    written, or a model naming its key type would be refused for doing the
    careful thing.
    """
    table = dimension()
    table["attributes"]["d_key"]["range"] = "thing_key"
    path = tmp_path / "t.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "id": "https://example.org/t",
                "name": "t",
                "prefixes": {
                    "linkml": "https://w3id.org/linkml/",
                    "varda": "https://w3id.org/varda/",
                },
                "default_prefix": "t",
                "default_range": "string",
                "imports": ["linkml:types"],
                "types": {"thing_key": {"typeof": "integer"}},
                "classes": {
                    "FctX": _referring("DimThing"),
                    "DimThing": table,
                },
            }
        ),
        encoding="utf-8",
    )
    model = load(path)
    assert "V407" not in codes(model)
    executes(generate_sql(model))


def test_v407_tells_a_uuid_from_the_string_it_is_declared_as(
    tmp_path: pathlib.Path,
) -> None:
    """`uuid` is `typeof: string`, and a `VARCHAR` still cannot reference it."""
    table = dimension()
    table["attributes"]["d_key"]["range"] = "uuid"
    model = build(
        tmp_path,
        {
            "FctX": _referring("DimThing", range="string"),
            "DimThing": table,
        },
        imports=["varda"],
    )
    assert "V407" in codes(model)


def test_v407_lets_the_string_family_reference_itself(
    tmp_path: pathlib.Path,
) -> None:
    """Every generator stores a `uri` as it stores a `string`."""
    table = dimension()
    table["attributes"]["d_key"]["range"] = "string"
    model = build(
        tmp_path,
        {"FctX": _referring("DimThing", range="uri"), "DimThing": table},
    )
    assert "V407" not in codes(model)
    executes(generate_sql(model))


def test_v408_a_fact_foreign_key_that_may_be_absent(
    tmp_path: pathlib.Path,
) -> None:
    fact = _referring("DimThing")
    fact["attributes"]["y_key"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": "DimThing",
        },
    }
    model = build(tmp_path, {"FctX": fact, "DimThing": dimension()})
    found = [f for f in findings(model) if f.code == "V408"]
    assert [str(f.subject) for f in found] == ["FctX.y_key"]
    assert found[0].severity == "warning"


def test_v408_leaves_a_grain_key_to_v207(tmp_path: pathlib.Path) -> None:
    """One column, one fault, one finding."""
    fact = _referring("DimThing")
    del fact["attributes"]["x_key"]["required"]
    model = build(tmp_path, {"FctX": fact, "DimThing": dimension()})
    fired = codes(model)
    assert "V207" in fired
    assert "V408" not in fired


def test_v408_leaves_a_snowflaked_dimension_alone(
    tmp_path: pathlib.Path,
) -> None:
    """Only a fact's rows are summed, so only a fact's rows can go missing.

    A city with no region is a modeling question about the dimension; it
    drops no measure out of any total.
    """
    city = dimension()
    city["attributes"]["region_key"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": "DimThing",
        },
    }
    model = build(tmp_path, {"DimCity": city, "DimThing": dimension()})
    assert "V408" not in codes(model)


# --- durable keys: one entity across its versions ---------------------------


def _durable(required: bool = True, **extra: Any) -> dict[str, Any]:
    """Build a column playing DURABLE_KEY."""
    return {
        "range": "integer",
        "required": required,
        "annotations": {"varda:role": "DURABLE_KEY"},
        **extra,
    }


def _customer(**columns: Any) -> dict[str, Any]:
    """Build a type-2 dimension versioned by a start, with a durable key."""
    return versioned(
        valid_from={
            "range": "datetime",
            "required": True,
            "annotations": {"varda:role": "VERSION_START"},
        },
        is_current={
            "range": "boolean",
            "required": True,
            "annotations": {"varda:role": "IS_CURRENT"},
        },
        **{"d_durable": _durable(), **columns},
    )


def _as_is(target: str = "DimThing", **annotations: Any) -> dict[str, Any]:
    """Build a fact reaching ``target`` both as it was and as it is."""
    fact = _referring(target)
    fact["attributes"]["x_durable"] = {
        "range": "integer",
        "required": True,
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": target,
            "varda:lands_on": "DURABLE_KEY",
            **annotations,
        },
    }
    return fact


def test_the_durable_key_fixture_is_clean(tmp_path: pathlib.Path) -> None:
    """The baseline the durable-key tests vary, so a finding is theirs."""
    model = build(tmp_path, {"FctX": _as_is(), "DimThing": _customer()})
    assert findings(model) == []


def test_a_durable_reference_lands_on_the_durable_key(
    tmp_path: pathlib.Path,
) -> None:
    """Resolved in one place, and marked as no constraint's to state."""
    model = build(tmp_path, {"FctX": _as_is(), "DimThing": _customer()})
    fact = model.table("FctX")
    assert fact is not None
    by_surrogate, by_durable = fact.column("x_key"), fact.column("x_durable")
    assert by_surrogate is not None
    assert by_durable is not None
    plain = analysis.reference(by_surrogate)
    durable = analysis.reference(by_durable)
    assert plain is not None
    assert durable is not None
    assert (plain.key.name, plain.enforceable) == ("d_key", True)
    assert (durable.key.name, durable.enforceable) == ("d_durable", False)
    assert by_durable.lands_on == "DURABLE_KEY"
    assert by_surrogate.lands_on is None


@pytest.mark.parametrize(
    ("scd", "claimed"),
    [("TYPE_2", ["d_durable", "valid_from"]), ("TYPE_1", ["d_durable"])],
)
def test_a_durable_key_is_unique_version_for_version(
    tmp_path: pathlib.Path, scd: str, claimed: list[str]
) -> None:
    """The same uniqueness a natural key implies, derived the same way.

    A second identity of one entity, and a claim of its own beside the
    natural key's rather than merged into it: merged, two customers could
    share a durable key as long as their ids differed.
    """
    table = _customer()
    table["annotations"]["varda:scd"] = scd
    if scd != "TYPE_2":
        del table["attributes"]["valid_from"]
        del table["attributes"]["is_current"]
    model = build(tmp_path, {"DimThing": table})
    dim = model.table("DimThing")
    assert dim is not None
    assert [[c.name for c in u] for u in analysis.unique_claims(dim)][
        -1
    ] == claimed


def test_a_durable_reference_has_no_foreign_key_and_says_why(
    tmp_path: pathlib.Path,
) -> None:
    """The durable key repeats per version, so no constraint can land on it.

    The DDL still runs, says in a comment why the reference has no
    constraint, and the SQLAlchemy module agrees with it. The reference is
    not dropped: it keeps its orphan check.
    """
    model = build(tmp_path, {"FctX": _as_is(), "DimThing": _customer()})
    ddl = generate_sql(model)
    executes(ddl)
    fact_ddl = ddl.split('"mart"."fct_x"')[1]
    assert fact_ddl.count("FOREIGN KEY (") == 1
    assert "x_durable references dim_thing.d_durable, a durable key" in (
        " ".join(line.removeprefix("-- ") for line in fact_ddl.splitlines())
    )
    assert "durable key" not in generate_sql(model, level="none")
    source = gen_sqlalchemy.generate(model)
    assert source.count("sa.ForeignKey(") == 1
    assert '"lands_on": "DURABLE_KEY"' in source
    assert "-- fct_x.x_durable -> dim_thing.d_durable" in generate_assertions(
        model
    )
    assert "→ `DimThing`, by its durable key" in generate_docs(model)


def test_a_durable_reference_finds_its_orphans(tmp_path: pathlib.Path) -> None:
    """Every value names some version, though none names one alone."""
    model = build(tmp_path, {"FctX": _as_is(), "DimThing": _customer()})
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    con.execute(
        'INSERT INTO "mart"."dim_thing" '
        '("d_key", "d_id", "valid_from", "is_current", "d_durable") VALUES '
        "(1, 'a', '2024-01-01', false, 7), (2, 'a', '2024-02-01', true, 7)"
    )
    fact = 'INSERT INTO "mart"."fct_x" ("x_key", "x_durable") VALUES '
    con.execute(fact + "(1, 7)")
    assert _fired(con, generate_assertions(model)) == []
    con.execute(fact + "(2, 8)")
    assert _fired(con, generate_assertions(model)) == [
        "-- fct_x.x_durable -> dim_thing.d_durable"
    ]


def test_v103_a_durable_key_on_a_fact(tmp_path: pathlib.Path) -> None:
    fact = _referring("DimThing")
    fact["attributes"]["x_durable"] = _durable()
    model = build(tmp_path, {"FctX": fact, "DimThing": dimension()})
    found = [f for f in findings(model) if f.code == "V103"]
    assert [str(f.subject) for f in found] == ["FctX.x_durable"]


def test_v308_two_durable_keys(tmp_path: pathlib.Path) -> None:
    model = build(tmp_path, {"DimThing": _customer(d_other=_durable())})
    found = [f for f in findings(model) if f.code == "V308"]
    assert [(str(f.subject), f.message) for f in found] == [
        (
            "DimThing",
            (
                "2 columns claim role 'DURABLE_KEY' (d_durable, d_other); "
                "an entity has one identity that outlives its versions"
            ),
        )
    ]
    dim = model.table("DimThing")
    assert dim is not None
    assert all(  # and no uniqueness is derived from either
        "d_other" not in [c.name for c in u]
        and "d_durable" not in [c.name for c in u]
        for u in analysis.unique_claims(dim)
    )


def test_v309_a_durable_key_that_may_be_absent(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path, {"DimThing": _customer(d_durable=_durable(required=False))}
    )
    found = [f for f in findings(model) if f.code == "V309"]
    assert [str(f.subject) for f in found] == ["DimThing.d_durable"]
    assert found[0].severity == "warning"


def test_v304_a_durable_unique_key_without_its_version(
    tmp_path: pathlib.Path,
) -> None:
    """The durable key repeats once per version, as the natural key does."""
    table = _customer()
    table["unique_keys"] = {
        "by_id": {"unique_key_slots": ["d_id", "valid_from"]},
        "by_durable": {"unique_key_slots": ["d_durable"]},
    }
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V304"]
    assert [str(f.subject) for f in found] == ["DimThing.by_durable"]


def test_v305_a_durable_key_no_unique_key_covers(
    tmp_path: pathlib.Path,
) -> None:
    """A declared key replaces the derived ones, the durable key's too."""
    table = _customer()
    table["unique_keys"] = {
        "by_id": {"unique_key_slots": ["d_id", "valid_from"]}
    }
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V305"]
    assert [str(f.subject) for f in found] == ["DimThing.d_durable"]
    assert "a durable key in none" in found[0].message


def test_v409_lands_on_a_column_that_is_not_a_foreign_key(
    tmp_path: pathlib.Path,
) -> None:
    table = _customer()
    table["attributes"]["d_id"]["annotations"]["varda:lands_on"] = "DURABLE_KEY"
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V409"]
    assert [(str(f.subject), f.message) for f in found] == [
        (
            "DimThing.d_id",
            (
                "varda:lands_on on a NATURAL_KEY; it says which key of its "
                "target a FOREIGN_KEY holds"
            ),
        )
    ]


def test_v409_lands_on_a_durable_key_the_target_lacks(
    tmp_path: pathlib.Path,
) -> None:
    """Every generator would drop the reference, its orphan check with it."""
    model = build(tmp_path, {"FctX": _as_is(), "DimThing": dimension()})
    found = [f for f in findings(model) if f.code == "V409"]
    assert [str(f.subject) for f in found] == ["FctX.x_durable"]
    assert "fct_x.x_durable ->" not in generate_assertions(model)


def test_v407_compares_against_the_durable_key(tmp_path: pathlib.Path) -> None:
    """A durable reference holds the durable key's value, so its type."""
    fact = _as_is()
    fact["attributes"]["x_durable"]["range"] = "string"
    model = build(tmp_path, {"FctX": fact, "DimThing": _customer()})
    found = [f for f in findings(model) if f.code == "V407"]
    assert [str(f.subject) for f in found] == ["FctX.x_durable"]
    assert "DimThing.d_durable" in found[0].message


def test_v605_a_durable_key_is_not_a_level(tmp_path: pathlib.Path) -> None:
    """Nobody drills into `4718`, however long it lasts."""
    table = _customer()
    table["annotations"]["varda:hierarchies"] = [
        {"name": "who", "levels": ["d_durable", "d_id"]}
    ]
    model = build(tmp_path, {"DimThing": table})
    assert [(f.code, f.message) for f in findings(model)] == [
        (
            "V605",
            (
                "level 'd_durable' is named by a DURABLE_KEY, which a reader "
                "cannot drill; a level is an ATTRIBUTE or a NATURAL_KEY"
            ),
        )
    ]


# --- previous values: one step of history, in a column ----------------------


def _graded(**prior: Any) -> dict[str, Any]:
    """Build a type-1 dimension whose `prior_grade` is `grade` before."""
    table = dimension()
    table["attributes"]["grade"] = {
        "annotations": {"varda:role": "ATTRIBUTE", "varda:max_length": 10}
    }
    table["attributes"]["prior_grade"] = {
        "annotations": {
            "varda:role": "ATTRIBUTE",
            "varda:previous_of": "grade",
            "varda:max_length": 10,
            **prior,
        }
    }
    return table


def _previous(model: Model, code: str) -> list[tuple[str, str]]:
    """Return what one rule found, as subject and message."""
    return [
        (str(f.subject), f.message) for f in findings(model) if f.code == code
    ]


def test_a_previous_value_reaches_the_snapshot(tmp_path: pathlib.Path) -> None:
    model = build(tmp_path, {"DimThing": _graded()})
    assert findings(model) == []
    dim = model.table("DimThing")
    assert dim is not None
    prior, grade = dim.column("prior_grade"), dim.column("grade")
    assert prior is not None
    assert prior.previous_of is not None
    assert prior.previous_of.target is grade
    assert grade is not None
    assert grade.previous_of is None
    source = gen_sqlalchemy.generate(model)
    assert '"previous_of": "grade"' in source
    assert "`grade` before its last change" in generate_docs(model)


@pytest.mark.parametrize(
    ("previous", "message"),
    [
        (
            "nothing",
            "previous_of names 'nothing', which is not a column of DimThing",
        ),
        ("prior_grade", "previous_of names this column itself"),
        (
            "d_id",
            (
                "previous_of names 'd_id', a NATURAL_KEY; only an attribute "
                "changes in place"
            ),
        ),
    ],
)
def test_v507_a_previous_value_of_nothing(
    tmp_path: pathlib.Path, previous: str, message: str
) -> None:
    model = build(
        tmp_path, {"DimThing": _graded(**{"varda:previous_of": previous})}
    )
    assert _previous(model, "V507") == [("DimThing.prior_grade", message)]


def test_v507_a_previous_value_on_a_key(tmp_path: pathlib.Path) -> None:
    table = _graded()
    table["attributes"]["d_id"]["annotations"]["varda:previous_of"] = "grade"
    model = build(tmp_path, {"DimThing": table})
    assert _previous(model, "V507") == [
        (
            "DimThing.d_id",
            (
                "varda:previous_of on a NATURAL_KEY; a previous value is an "
                "ATTRIBUTE"
            ),
        )
    ]


def test_v507_a_chain_of_previous_values_that_comes_back(
    tmp_path: pathlib.Path,
) -> None:
    """A chain is legal; one going round is the previous value of nothing."""
    table = _graded()
    table["attributes"]["grade"]["annotations"]["varda:previous_of"] = (
        "prior_grade"
    )
    model = build(tmp_path, {"DimThing": table})
    assert _previous(model, "V507") == [
        (
            "DimThing.grade",
            "previous_of goes round in a cycle (grade -> prior_grade -> grade)",
        ),
        (
            "DimThing.prior_grade",
            (
                "previous_of goes round in a cycle (prior_grade -> grade -> "
                "prior_grade)"
            ),
        ),
    ]
    chained = _graded()
    chained["attributes"]["prior_prior_grade"] = {
        "annotations": {
            "varda:role": "ATTRIBUTE",
            "varda:previous_of": "prior_grade",
            "varda:max_length": 10,
        }
    }
    assert findings(build(tmp_path, {"DimThing": chained})) == []


def test_v508_a_previous_value_of_another_type(tmp_path: pathlib.Path) -> None:
    table = _graded()
    table["attributes"]["prior_grade"]["range"] = "integer"
    del table["attributes"]["prior_grade"]["annotations"]["varda:max_length"]
    model = build(tmp_path, {"DimThing": table})
    assert _previous(model, "V508") == [
        (
            "DimThing.prior_grade",
            (
                "range 'integer' holds the previous value of grade, whose "
                "range is 'string'; declare it with the same range"
            ),
        )
    ]


def test_v508_a_previous_value_too_narrow(tmp_path: pathlib.Path) -> None:
    """The longest values are the ones cut, on the first change."""
    model = build(tmp_path, {"DimThing": _graded(**{"varda:max_length": 4})})
    assert _previous(model, "V508") == [
        (
            "DimThing.prior_grade",
            (
                "max_length 4 holds the previous value of grade, whose "
                "max_length is 10; the longest values would be cut on the "
                "first change"
            ),
        )
    ]
    wider = build(tmp_path, {"DimThing": _graded(**{"varda:max_length": 20})})
    assert _previous(wider, "V508") == []


def test_v509_a_previous_value_on_a_fact(tmp_path: pathlib.Path) -> None:
    fact = _referring("DimThing")
    fact["attributes"]["note"] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    fact["attributes"]["prior_note"] = {
        "annotations": {"varda:role": "ATTRIBUTE", "varda:previous_of": "note"}
    }
    model = build(tmp_path, {"FctX": fact, "DimThing": dimension()})
    assert _previous(model, "V509") == [
        (
            "FctX.prior_note",
            (
                "varda:previous_of on a FACT, whose rows are not revised; a "
                "previous value belongs to a dimension"
            ),
        )
    ]


def test_v509_a_previous_value_on_a_type_0_dimension(
    tmp_path: pathlib.Path,
) -> None:
    table = _graded()
    table["annotations"]["varda:scd"] = "TYPE_0"
    model = build(tmp_path, {"DimThing": table})
    assert _previous(model, "V509") == [
        (
            "DimThing.prior_grade",
            (
                "varda:previous_of on DimThing, which is TYPE_0 and keeps "
                "every original value; nothing here has a previous one"
            ),
        )
    ]


def test_v111_fact_without_type(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per thing that happened",
                },
                "attributes": {
                    "d_key": {
                        "range": "integer",
                        "annotations": {
                            "varda:role": "FOREIGN_KEY",
                            "varda:references": "DimThing",
                        },
                    }
                },
            },
            "DimThing": dimension(),
        },
    )
    assert "V501" in codes(model)


def test_v112_surrogate_key_on_a_fact(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per thing that happened",
                    "varda:fact_type": "TRANSACTION",
                },
                "attributes": {
                    "bad_key": {
                        "range": "integer",
                        "annotations": {"varda:role": "SURROGATE_KEY"},
                    },
                    "d_key": {
                        "range": "integer",
                        "annotations": {
                            "varda:role": "FOREIGN_KEY",
                            "varda:references": "DimThing",
                        },
                    },
                },
            },
            "DimThing": dimension(),
        },
    )
    assert "V103" in codes(model)


def test_v113_dimension_without_scd(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {"DimThing": dimension(annotations={"varda:role": "DIMENSION"})},
    )
    assert "V502" in codes(model)


def test_v201_measure_without_additivity(tmp_path: pathlib.Path) -> None:
    table = dimension(annotations={"varda:role": "BRIDGE"})
    table["attributes"]["amount"] = {
        "range": "decimal",
        "annotations": {"varda:role": "MEASURE"},
    }
    model = build(tmp_path, {"BridgeX": table})
    assert "V701" in codes(model)


def test_v202_semi_additive_without_exception(
    tmp_path: pathlib.Path,
) -> None:
    table = dimension(annotations={"varda:role": "BRIDGE"})
    table["attributes"]["amount"] = {
        "range": "decimal",
        "unit": {"symbol": "EUR"},
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "SEMI_ADDITIVE",
        },
    }
    model = build(tmp_path, {"BridgeX": table})
    assert "V702" in codes(model)


def _snapshot_fact(**measure: Any) -> dict[str, Any]:
    """Build a periodic snapshot with two dimensions and one balance.

    ``measure`` overrides the balance's annotations.
    """
    keys = {
        name: {
            "range": "integer",
            "required": True,
            "annotations": {
                "varda:role": "FOREIGN_KEY",
                "varda:references": "DimThing",
            },
        }
        for name in ("date_key", "scenario_key")
    }
    return {
        "annotations": {
            "varda:role": "FACT",
            "varda:fact_type": "PERIODIC_SNAPSHOT",
            "varda:grain": ["date_key", "scenario_key"],
            "varda:grain_statement": "one row per day per scenario",
        },
        "attributes": {
            **keys,
            "balance": {
                "range": "integer",
                "required": True,
                "unit": {"symbol": "EUR"},
                "annotations": {
                    "varda:role": "MEASURE",
                    "varda:additivity": "SEMI_ADDITIVE",
                    **measure,
                },
            },
        },
    }


def _balance(tmp_path: pathlib.Path, **measure: Any) -> tuple[Model, Any]:
    """Load the snapshot and return it with the findings on its balance."""
    model = build(
        tmp_path,
        {"DimThing": dimension(), "FctBalance": _snapshot_fact(**measure)},
    )
    on = [f for f in findings(model) if str(f.subject) == "FctBalance.balance"]
    return model, on


def test_a_measure_may_be_semi_additive_over_several_keys(
    tmp_path: pathlib.Path,
) -> None:
    """A headcount per month and per scenario sums across neither.

    One name written alone is one of them, which is how every model before
    this wrote it, and `semi_additive_over` still answers with the first.
    """
    model, on = _balance(
        tmp_path,
        **{
            "varda:semi_additive_over": ["date_key", "scenario_key"],
            "varda:semi_additive_aggregate": "AVERAGE",
        },
    )
    assert on == []
    fact = model.table("FctBalance")
    assert fact is not None
    balance = fact.column("balance")
    assert balance is not None
    assert [r.name for r in balance.semi_additive_keys] == [
        "date_key",
        "scenario_key",
    ]
    assert all(r.target is not None for r in balance.semi_additive_keys)
    assert balance.semi_additive_over is balance.semi_additive_keys[0]
    assert balance.semi_additive_aggregate == "AVERAGE"
    _, alone = _balance(
        tmp_path,
        **{
            "varda:semi_additive_over": "date_key",
            "varda:semi_additive_aggregate": "LAST",
        },
    )
    assert alone == []


def test_v703_each_key_is_checked_and_named_once(
    tmp_path: pathlib.Path,
) -> None:
    _, on = _balance(
        tmp_path,
        **{
            "varda:semi_additive_over": ["date_key", "store_key", "date_key"],
            "varda:semi_additive_aggregate": "MAX",
        },
    )
    assert [(f.code, f.message) for f in on] == [
        (
            "V703",
            (
                "semi_additive_over names 'store_key', which is not a foreign "
                "key of FctBalance (has: date_key, scenario_key)"
            ),
        ),
        ("V703", "semi_additive_over names 'date_key' twice"),
    ]


@pytest.mark.parametrize(
    ("additivity", "what"),
    [("ADDITIVE", "ADDITIVE"), ("NON_ADDITIVE", "NON_ADDITIVE")],
)
def test_v708_an_aggregate_on_a_measure_with_no_exception(
    tmp_path: pathlib.Path, additivity: str, what: str
) -> None:
    """A sum is what an additive measure takes everywhere.

    And on a ratio, `LAST` reads as permission to take the last ratio across
    days — still a ratio nobody recomputed.
    """
    _, on = _balance(
        tmp_path,
        **{
            "varda:additivity": additivity,
            "varda:semi_additive_aggregate": "LAST",
        },
    )
    assert [(f.code, f.message) for f in on] == [
        (
            "V708",
            (
                f"varda:semi_additive_aggregate on {what}; it says what a "
                "SEMI_ADDITIVE measure takes in place of the sum"
            ),
        )
    ]


def test_v708_an_aggregate_on_a_column_that_is_no_measure(
    tmp_path: pathlib.Path,
) -> None:
    table = dimension()
    table["attributes"]["d_id"]["annotations"][
        "varda:semi_additive_aggregate"
    ] = "MIN"
    fired = list(findings(build(tmp_path, {"DimThing": table})))
    assert [(f.code, f.message) for f in fired if f.code == "V708"] == [
        (
            "V708",
            (
                "varda:semi_additive_aggregate on a NATURAL_KEY; it says "
                "what a SEMI_ADDITIVE measure takes in place of the sum"
            ),
        )
    ]


@pytest.mark.parametrize("aggregate", ["LAST", "FIRST"])
def test_v709_a_first_or_last_across_two_orders(
    tmp_path: pathlib.Path, aggregate: str
) -> None:
    """The last across days and scenarios has no order to be last in."""
    _, on = _balance(
        tmp_path,
        **{
            "varda:semi_additive_over": ["date_key", "scenario_key"],
            "varda:semi_additive_aggregate": aggregate,
        },
    )
    assert [f.code for f in on] == ["V709"]
    assert on[0].message.startswith(f"{aggregate} across 2 dimensions")


def test_v710_a_semi_additive_measure_that_leaves_the_answer_open(
    tmp_path: pathlib.Path,
) -> None:
    """Half an answer: not the sum, and not saying what instead."""
    _, on = _balance(tmp_path, **{"varda:semi_additive_over": "date_key"})
    assert [(f.code, f.severity, f.message) for f in on] == [
        (
            "V710",
            Severity.WARNING,
            (
                "SEMI_ADDITIVE with no varda:semi_additive_aggregate; say "
                "what it takes across date_key instead of the sum: LAST, "
                "FIRST, MIN, MAX or AVERAGE"
            ),
        )
    ]


def test_v710_is_quiet_where_v002_has_spoken(tmp_path: pathlib.Path) -> None:
    """A value outside the enum is wrong, not missing."""
    _, on = _balance(
        tmp_path,
        **{
            "varda:semi_additive_over": "date_key",
            "varda:semi_additive_aggregate": "CLOSING",
        },
    )
    assert [f.code for f in on] == ["V002"]


def test_the_docs_say_what_a_semi_additive_measure_takes(
    tmp_path: pathlib.Path,
) -> None:
    model, _ = _balance(
        tmp_path,
        **{
            "varda:semi_additive_over": ["date_key", "scenario_key"],
            "varda:semi_additive_aggregate": "AVERAGE",
        },
    )
    page = generate_docs(model)
    assert (
        "does not sum across `date_key`, `scenario_key`; take the average"
        in page
    )


def test_v203_semi_additive_over_is_not_a_key(
    tmp_path: pathlib.Path,
) -> None:
    model = build(
        tmp_path,
        {
            "FctX": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per thing that happened",
                    "varda:fact_type": "PERIODIC_SNAPSHOT",
                },
                "attributes": {
                    "d_key": {
                        "range": "integer",
                        "annotations": {
                            "varda:role": "FOREIGN_KEY",
                            "varda:references": "DimThing",
                        },
                    },
                    "balance": {
                        "range": "decimal",
                        "unit": {"symbol": "EUR"},
                        "annotations": {
                            "varda:role": "MEASURE",
                            "varda:additivity": "SEMI_ADDITIVE",
                            "varda:semi_additive_over": "date_key",
                        },
                    },
                },
            },
            "DimThing": dimension(),
        },
    )
    found = [f for f in findings(model) if f.code == "V703"]
    assert found
    assert "date_key" in found[0].message


def test_v204_measure_on_a_dimension(tmp_path: pathlib.Path) -> None:
    table = dimension()
    table["attributes"]["amount"] = {
        "range": "decimal",
        "unit": {"symbol": "EUR"},
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "ADDITIVE",
        },
    }
    model = build(tmp_path, {"DimThing": table})
    assert "V704" in codes(model)


def test_v205_measure_without_unit(tmp_path: pathlib.Path) -> None:
    table = dimension(annotations={"varda:role": "BRIDGE"})
    table["attributes"]["amount"] = {
        "range": "decimal",
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "ADDITIVE",
        },
    }
    model = build(tmp_path, {"BridgeX": table})
    assert "V705" in codes(model)


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        ({"symbol": "EUR"}, "EUR"),
        ({"ucum_code": "kg"}, "kg"),
        ({"abbreviation": "hr"}, "hr"),
        ({"descriptive_name": "kilogram"}, "kilogram"),
        # The symbol is what a reader recognizes, so it wins over the code.
        ({"symbol": "kg", "ucum_code": "kg.m2"}, "kg"),
    ],
)
def test_unit_reads_every_way_linkml_names_one(
    tmp_path: pathlib.Path,
    unit: dict[str, str],
    expected: str,
) -> None:
    """A unit is LinkML's own, and it may be written several ways."""
    table = dimension(annotations={"varda:role": "BRIDGE"})
    table["attributes"]["amount"] = {
        "range": "decimal",
        "unit": unit,
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "ADDITIVE",
        },
    }
    model = build(tmp_path, {"BridgeX": table})
    bridge = model.table("BridgeX")
    assert bridge is not None
    column = bridge.column("amount")
    assert column is not None
    assert column.unit == expected
    assert "V705" not in codes(model)


def test_a_unit_naming_nothing_is_undeclared(tmp_path: pathlib.Path) -> None:
    """A unit carrying only a derivation names no unit a reader could use."""
    table = dimension(annotations={"varda:role": "BRIDGE"})
    table["attributes"]["amount"] = {
        "range": "decimal",
        "unit": {"derivation": "price times quantity"},
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "ADDITIVE",
        },
    }
    model = build(tmp_path, {"BridgeX": table})
    assert "V705" in codes(model)


def test_v206_fact_without_measures(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per thing that happened",
                    "varda:fact_type": "TRANSACTION",
                },
                "attributes": {
                    "d_key": {
                        "range": "integer",
                        "annotations": {
                            "varda:role": "FOREIGN_KEY",
                            "varda:references": "DimThing",
                        },
                    }
                },
            },
            "DimThing": dimension(),
        },
    )
    assert "V706" in codes(model)


def test_v206_silent_when_declared_factless(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain_statement": "one row per thing that happened",
                    "varda:fact_type": "FACTLESS",
                },
                "attributes": {
                    "d_key": {
                        "range": "integer",
                        "annotations": {
                            "varda:role": "FOREIGN_KEY",
                            "varda:references": "DimThing",
                        },
                    }
                },
            },
            "DimThing": dimension(),
        },
    )
    assert "V706" not in codes(model)


# ---------------------------------------------------------------------------
# The rule set itself
# ---------------------------------------------------------------------------


def test_rule_codes_are_unique() -> None:
    all_codes = [r.code for r in Registry.of().rules]
    assert len(all_codes) == len(set(all_codes))


def test_rule_set_rejects_a_foreign_code() -> None:
    rs = RuleSet(tag="V")
    with pytest.raises(ValueError, match="does not belong"):
        rs.rule("X001", "error", "nope")


def test_rule_set_rejects_a_duplicate_code() -> None:
    rs = RuleSet(tag="V")
    rs.rule("V900", "error", "first")(lambda _m: iter(()))
    with pytest.raises(ValueError, match="already registered"):
        rs.rule("V900", "error", "second")


def test_rule_set_rejects_an_unknown_severity() -> None:
    rs = RuleSet(tag="V")
    with pytest.raises(ValueError, match="not one of"):
        rs.rule("V901", "critical", "nope")


def test_an_info_rule_never_stops_a_run(tmp_path: pathlib.Path) -> None:
    """The third severity, which the core ships and does not use.

    All 48 Varda rules are `error` or `warning`. `info` is there for
    extensions, which have reason to report a house convention worth naming
    in a build log without failing it — so `extending.md` says it never
    stops a run, and this is what makes that true.
    """
    rs = RuleSet(tag="LL")
    rs.rule("LL001", "info", "Noted")(
        lambda m: iter([Finding(t, "noted") for t in m.tables])
    )
    ext = _bare("l", "lll", rule_tag="LL", rules=rs)
    model = build(tmp_path, {"DimThing": dimension()}, extensions=[ext])
    assert "LL001" in {f.code for f in findings(model)}
    path = tmp_path / "t.yaml"
    argv = ["check", str(path), "--strict"]
    assert cli.main(argv, registry=model.registry) == 0


def test_unknown_codes_finds_stale_exemptions() -> None:
    assert Registry.of().unknown_codes(["V001", "V999"]) == ("V999",)


def test_exemptions_skip_a_rule(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {"DimThing": dimension(annotations={"varda:role": "DIMENSION"})},
    )
    assert "V502" in codes(model)
    fired = {f.code for f in findings(model, exempt=["V502"])}
    assert "V502" not in fired


# ---------------------------------------------------------------------------
# The registry and the extension mechanism
# ---------------------------------------------------------------------------


def test_varda_is_itself_an_extension() -> None:
    """The core goes through the public interface.

    If this stops being true, the interface has become a facade and a third
    party will be the one to discover it.
    """
    core = registry.varda_extension()
    assert isinstance(core, Extension)
    assert core.prefix == "varda"
    assert core.rules is not None


def test_model_objects_can_go_in_a_set() -> None:
    """A rule asking about columns should be able to use columns.

    The generated `__hash__` on these dataclasses reached into a
    `SlotDefinition` and raised `TypeError: unhashable type`, so every rule
    that needed a set of columns built a set of names instead — answering an
    identity question through strings, which is the indirection this layer
    exists to remove.
    """
    model = load(SNOWFLAKE)
    table = model.dimensions[0]
    assert len({*table.columns}) == len(table.columns)
    assert len({*model.tables}) == len(model.tables)
    hierarchy = next(h for t in model.tables for h in t.hierarchies)
    assert len({*hierarchy.levels}) == len(hierarchy.levels)


def test_model_objects_are_the_same_object_each_time() -> None:
    """Identity is only worth having if instances are stable.

    A snapshot is built once, so asking twice for a column, a table or a
    level hands back the object asked for the first time — and a set of
    them holds each one once.
    """
    model = load(SNOWFLAKE)
    table = model.dimensions[0]
    assert table.columns[0] is table.columns[0]
    assert model.tables[0] is model.tables[0]
    owner = next(t for t in model.tables if t.hierarchies)
    assert owner.hierarchies[0] is owner.hierarchies[0]
    hierarchy = owner.hierarchies[0]
    assert hierarchy.levels[0] is hierarchy.levels[0]


def test_declared_annotations_are_namespaced() -> None:
    assert "varda:role" in vocabulary().declared("table")
    assert "varda:grain" in vocabulary().declared("table")
    assert "varda:grain" not in vocabulary().declared("column")


def test_permitted_values() -> None:
    assert vocabulary().permitted("TableRole") == (
        "FACT",
        "DIMENSION",
        "BRIDGE",
    )


def test_annotation_enum_resolves() -> None:
    assert vocabulary().enum_of("table", "varda:role") == "TableRole"
    assert vocabulary().enum_of("table", "varda:grain") is None


def test_importmap_points_at_the_profile() -> None:
    assert "varda" in Registry.of().importmap


def test_extension_activates(tmp_path: pathlib.Path) -> None:
    from acme_ext import EXTENSION  # noqa: PLC0415

    table = dimension()
    table["annotations"]["acme:cost_center"] = "CC-4471"
    model = build(tmp_path, {"DimThing": table}, extensions=[EXTENSION])
    fired = codes(model)
    assert "V001" not in fired  # acme:cost_center is now declared
    assert "ACME101" not in fired
    assert "acme" in model.vocabulary.prefixes
    assert "acme:cost_center" in model.vocabulary.declared("table")


def test_extension_rule_fires(tmp_path: pathlib.Path) -> None:
    from acme_ext import EXTENSION  # noqa: PLC0415

    fact = {
        "annotations": {"varda:role": "FACT", "acme:cost_center": "CC-1"},
        "attributes": {"x": {"annotations": {"varda:role": "ATTRIBUTE"}}},
    }
    model = build(
        tmp_path,
        {"DimThing": dimension(), "FctThing": fact},
        extensions=[EXTENSION],
    )
    fired = [f for f in findings(model) if f.code == "ACME101"]
    assert [str(f.subject) for f in fired] == ["FctThing"]


# --- what a profile declares about a value: V006 and V007 ---


def _acme(
    tmp_path: pathlib.Path, **annotations: Any
) -> tuple[Model, list[Issue]]:
    """Load one dimension carrying ``annotations``, under the acme profile."""
    from acme_ext import EXTENSION  # noqa: PLC0415

    table = dimension()
    table["annotations"].update(annotations)
    model = build(tmp_path, {"DimThing": table}, extensions=[EXTENSION])
    return model, findings(model)


def test_v006_an_extensions_required_annotation_is_enforced(
    tmp_path: pathlib.Path,
) -> None:
    """`required: true` in an extension's profile is a check, not a comment.

    Acme had to write ACME101 to say every table names a cost center, and an
    extension that did not write the rule had a declaration nobody read.
    """
    _, found = _acme(tmp_path)
    missing = [f for f in found if f.code == "V006"]
    assert [f.message for f in missing] == [
        "no acme:cost_center; acme.yaml requires it on every table"
    ]


@pytest.mark.parametrize("blank", ["", "   "])
def test_v006_a_blank_value_is_no_value(
    tmp_path: pathlib.Path, blank: str
) -> None:
    _, found = _acme(tmp_path, **{"acme:cost_center": blank})
    assert "V006" in {f.code for f in found}


def test_v006_a_required_field_inside_a_structure(
    tmp_path: pathlib.Path,
) -> None:
    """A level written as a mapping with no `column` names nothing.

    V601 said `level '' is not a column`, which describes a model nobody
    wrote; the finding is now the missing field, once.
    """
    model = build(
        tmp_path,
        {
            "DimThing": dimension(
                annotations={
                    "varda:role": "DIMENSION",
                    "varda:scd": "TYPE_1",
                    "varda:hierarchies": [
                        {"name": "path", "levels": [{"key": "d_id"}, "d_id"]}
                    ],
                }
            )
        },
    )
    found = findings(model)
    assert [(f.code, f.message) for f in found if f.code == "V006"] == [
        (
            "V006",
            (
                "varda:hierarchies[0].levels[0] has no 'column'; every Level "
                "needs one"
            ),
        )
    ]
    assert "V601" not in {f.code for f in found}


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        ("thirty", "'thirty', which is not a whole number"),
        (True, "True, which is not a whole number"),
        (3.5, "3.5, which is not a whole number"),
        ([30, 60], "a list; it takes one integer"),
    ],
)
def test_v007_a_value_its_declared_type_does_not_admit(
    tmp_path: pathlib.Path, value: object, problem: str
) -> None:
    """`retention_days: thirty` reached Acme's rules as text.

    The profile declared an integer, and nothing read the declaration.
    """
    _, found = _acme(
        tmp_path,
        **{"acme:cost_center": "CC-1", "acme:retention_days": value},
    )
    wrong = [f.message for f in found if f.code == "V007"]
    assert wrong == [f"acme:retention_days is {problem}"]


@pytest.mark.parametrize("value", [30, "30", " +30 ", 0])
def test_v007_a_whole_number_written_as_text_is_one(
    tmp_path: pathlib.Path, value: object
) -> None:
    """Accepted as V803 accepts a facet: a JSON round trip makes it text."""
    _, found = _acme(
        tmp_path,
        **{"acme:cost_center": "CC-1", "acme:retention_days": value},
    )
    assert {"V006", "V007"}.isdisjoint(f.code for f in found)


def test_v007_one_value_where_several_are_allowed_is_one_of_them(
    tmp_path: pathlib.Path,
) -> None:
    """`grain: order_id` is how a one-column grain is written.

    `multivalued` admits a list and does not demand one; only the reverse
    is a fault.
    """
    fact = {
        "annotations": {
            "varda:role": "FACT",
            "varda:fact_type": "FACTLESS",
            "varda:grain": "d_key",
            "varda:grain_statement": ["one row per thing", "and more"],
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            }
        },
    }
    model = build(tmp_path, {"DimThing": dimension(), "FctThing": fact})
    wrong = [f.message for f in findings(model) if f.code == "V007"]
    assert wrong == ["varda:grain_statement is a list; it takes one string"]


def test_v007_a_structure_written_as_a_bare_name(
    tmp_path: pathlib.Path,
) -> None:
    """A hierarchy written as its name was dropped without a word.

    The snapshot skips an entry that is not a mapping, so the hierarchy
    reached no rule and no generator, and the model passed. A level may be
    written bare, because `Level` declares what a bare value stands for;
    `Hierarchy` declares nothing, so it may not.
    """
    model = build(
        tmp_path,
        {
            "DimThing": dimension(
                annotations={
                    "varda:role": "DIMENSION",
                    "varda:scd": "TYPE_1",
                    "varda:hierarchies": ["geography"],
                }
            )
        },
    )
    thing = model.table("DimThing")
    assert thing is not None
    assert thing.hierarchies == ()
    wrong = [f.message for f in findings(model) if f.code == "V007"]
    assert wrong == [
        (
            "varda:hierarchies[0] is 'geography'; a Hierarchy is written as a "
            "mapping of ancestor, bridge, complete, depth, descendant, "
            "description, kind, levels, name, parent, strict"
        )
    ]


def test_v007_a_grain_entry_that_is_not_a_name_is_reported_once(
    tmp_path: pathlib.Path,
) -> None:
    """V203 read `{a: b}` as a column called `{'a': 'b'}`."""
    fact = {
        "annotations": {
            "varda:role": "FACT",
            "varda:grain": ["d_key", {"a": "b"}],
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            }
        },
    }
    model = build(tmp_path, {"DimThing": dimension(), "FctThing": fact})
    found = findings(model)
    assert [f.message for f in found if f.code == "V007"] == [
        "varda:grain[1] is a mapping; it takes a string"
    ]
    assert "V203" not in {f.code for f in found}


#: One model per entry in `REPORTED_ELSEWHERE`, provoking what it skips.
_SKIPPED: list[tuple[str, str, dict[str, Any]]] = [
    (
        "table varda:role",
        "V101",
        {"DimThing": dimension(annotations={"varda:scd": "TYPE_1"})},
    ),
    (
        "column varda:role",
        "V102",
        {
            "DimThing": dimension(
                attributes={
                    **dimension()["attributes"],
                    "label": {"annotations": {"varda:max_length": 9}},
                }
            )
        },
    ),
    *(
        (
            f"column varda:{facet}",
            "V803",
            {
                "DimThing": dimension(
                    attributes={
                        **dimension()["attributes"],
                        "amount": {
                            "range": "decimal",
                            "annotations": {
                                "varda:role": "ATTRIBUTE",
                                f"varda:{facet}": "wide",
                            },
                        },
                    }
                )
            },
        )
        for facet in ("max_length", "precision", "scale")
    ),
    (
        "varda:Hierarchy.name",
        "V604",
        {
            "DimThing": dimension(
                annotations={
                    "varda:role": "DIMENSION",
                    "varda:scd": "TYPE_1",
                    "varda:hierarchies": [{"levels": ["d_id", "d_key"]}],
                }
            )
        },
    ),
]


@pytest.mark.parametrize(("key", "code", "classes"), _SKIPPED)
def test_what_v006_and_v007_skip_is_reported_by_the_rule_named(
    tmp_path: pathlib.Path,
    key: str,
    code: str,
    classes: dict[str, Any],
) -> None:
    """A skip is a claim that another rule speaks, and is held to it.

    Without this, removing V803's check of a facet would leave a malformed
    `max_length` reported by nobody: V007 stood aside on V803's word.
    """
    assert REPORTED_ELSEWHERE[key] == code
    fired = codes(build(tmp_path, classes))
    assert code in fired
    assert {"V006", "V007"}.isdisjoint(fired)


def test_every_skip_is_held_by_a_case() -> None:
    """A new entry in `REPORTED_ELSEWHERE` needs a case above."""
    assert sorted(k for k, _, _ in _SKIPPED) == sorted(REPORTED_ELSEWHERE)


def test_a_shorthand_must_name_a_field(tmp_path: pathlib.Path) -> None:
    """Refused at load, once, rather than at every bare value of the range."""
    profile = tmp_path / "p.yaml"
    profile.write_text(
        textwrap.dedent("""
        id: https://example.org/p
        name: p
        prefixes:
          linkml: https://w3id.org/linkml/
          p: https://example.org/p/
        default_prefix: p
        imports: [linkml:types]
        classes:
          Owner:
            annotations:
              p:shorthand: teem
            attributes:
              team: {}
        """),
        encoding="utf-8",
    )
    ext = Extension(name="p", prefix="p", profile=profile)
    with pytest.raises(ExtensionError, match="shorthand 'teem'"):
        Registry.of(ext)


def test_the_vocabulary_reads_what_a_profile_declares() -> None:
    from acme_ext import EXTENSION  # noqa: PLC0415

    declared = vocabulary(EXTENSION)
    assert declared.required("table") == ("acme:cost_center", "varda:role")
    assert declared.required("column") == ("varda:role",)
    days = declared.declaration("table", "acme:retention_days")
    assert days is not None
    assert (days.kind, days.base, days.required) == ("type", "integer", False)
    grain = declared.declaration("table", "varda:grain")
    assert grain is not None
    assert grain.multivalued
    role = declared.declaration("column", "varda:role")
    assert role is not None
    assert (role.kind, role.base) == ("enum", None)
    # Not required: a parent-child path has none. V603 asks for two on a
    # path of levels, and V608 refuses them on any other kind.
    hierarchy = declared.fields("varda", "Hierarchy")
    levels = hierarchy["levels"]
    assert (levels.kind, levels.range, levels.required) == (
        "class",
        "Level",
        False,
    )
    assert hierarchy["name"].required
    assert declared.shorthand("varda", "Level") == "column"
    assert declared.shorthand("varda", "Hierarchy") is None
    assert declared.fields("varda", "Nothing") == {}
    assert declared.declaration("table", "acme:nothing") is None


def test_extension_enum_is_checked(tmp_path: pathlib.Path) -> None:
    """An extension's own enums are enforced by V002.

    The core's validator polices the extension's vocabulary, which is what
    makes writing an extension worth doing rather than just agreeing on a
    convention.
    """
    from acme_ext import EXTENSION  # noqa: PLC0415

    table = dimension()
    table["annotations"]["acme:cost_center"] = "CC-1"
    table["attributes"]["d_id"]["annotations"]["acme:sensitivity"] = "secret"
    model = build(tmp_path, {"DimThing": table}, extensions=[EXTENSION])
    found = [f for f in findings(model) if f.code == "V002"]
    assert found
    assert "Sensitivity" in found[0].message


_MULTI_PROFILE = """
    id: https://example.org/some_extension
    name: some_extension
    prefixes:
      linkml: https://w3id.org/linkml/
      some_extension: https://example.org/some_extension/
    default_prefix: some_extension
    default_range: string
    imports: [linkml:types]
    enums:
      Letter:
        permissible_values:
          A: {}
          B: {}
          C: {}
    classes:
      SomeColumnAnnotations:
        annotations:
          some_extension:applies_to: column
        attributes:
          multi_value_enum:
            range: Letter
            multivalued: true
          single_value_enum:
            range: Letter
"""


def _multi(tmp_path: pathlib.Path, tag: str, value: object) -> list[Issue]:
    """Check one column annotated with ``some_extension:<tag>: value``."""
    profile = tmp_path / "some_extension.yaml"
    profile.write_text(
        textwrap.dedent(_MULTI_PROFILE).strip(), encoding="utf-8"
    )
    ext = _bare(
        "some_extension", "some_extension", profile=profile, rule_tag="SOME"
    )
    table = dimension()
    table["attributes"]["d_id"]["annotations"][f"some_extension:{tag}"] = value
    model = build(tmp_path, {"DimThing": table}, extensions=[ext])
    return [f for f in findings(model) if f.code in {"V002", "V007"}]


def test_v002_reads_each_value_of_a_multivalued_enum(
    tmp_path: pathlib.Path,
) -> None:
    """`multi_value_enum: [A, B]` is two values of `Letter`, each legal.

    V002 read the list as one value, its text `"['A', 'B']"`, which no enum
    has, so every multivalued enum annotation was an error however right.
    """
    assert _multi(tmp_path, "multi_value_enum", ["A", "B"]) == []
    # A scalar where a list is allowed is one value of it, as everywhere.
    assert _multi(tmp_path, "multi_value_enum", "C") == []


def test_v002_reports_each_bad_value_of_a_multivalued_enum(
    tmp_path: pathlib.Path,
) -> None:
    """One finding per value outside the enum, naming that value."""
    found = _multi(tmp_path, "multi_value_enum", ["A", "X", "B", "Y"])
    assert [f.code for f in found] == ["V002", "V002"]
    assert [f.message for f in found] == [
        f"some_extension:multi_value_enum[{i}] is {bad!r}, which is not a "
        "value of Letter; expected one of A, B, C"
        for i, bad in ((1, "X"), (3, "Y"))
    ]


def test_v002_reports_a_list_where_one_enum_value_is_declared(
    tmp_path: pathlib.Path,
) -> None:
    """The shape is wrong, not the values: one finding that says so.

    V002 reported `"['A', 'B']"` as a bad value, which names no mistake
    anybody made. Still V002's rather than V007's, which stands aside for
    every enum, and for `varda:role` on V101's and V102's word.
    """
    found = _multi(tmp_path, "single_value_enum", ["A", "B"])
    assert [(f.code, f.message) for f in found] == [
        (
            "V002",
            "some_extension:single_value_enum is a list; it takes one Letter",
        )
    ]


def test_extension_severity_default_applies(tmp_path: pathlib.Path) -> None:
    """Acme raises V705 from warning to error."""
    from acme_ext import EXTENSION  # noqa: PLC0415

    table = dimension(annotations={"varda:role": "BRIDGE"})
    table["annotations"]["acme:cost_center"] = "CC-1"
    table["attributes"]["amount"] = {
        "range": "decimal",
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "ADDITIVE",
        },
    }
    model = build(tmp_path, {"BridgeX": table}, extensions=[EXTENSION])
    found = [f for f in findings(model) if f.code == "V705"]
    assert found
    assert found[0].severity == "error"


# ---------------------------------------------------------------------------
# Extension validation — the failures that cannot be undone once shipped
# ---------------------------------------------------------------------------


def _bare(name: str, prefix: str, **kw: Any) -> Extension:
    return Extension(name=name, prefix=prefix, origin="test", **kw)


def activate(*exts: Extension) -> Registry:
    """Ask for a registry holding Varda and ``exts``.

    Every validation test below asserts on what happens when a set of
    extensions is put together, and the answer arrives on construction.
    """
    return Registry.of(*exts)


def test_reserved_prefix_is_refused() -> None:
    with pytest.raises(ExtensionError, match="reserved"):
        activate(_bare("evil", "skos"))


def test_duplicate_prefix_is_refused() -> None:
    with pytest.raises(ExtensionError, match="claimed by both"):
        activate(_bare("a", "dup"), _bare("b", "dup"))


def test_malformed_prefix_is_refused() -> None:
    with pytest.raises(ExtensionError, match="must be lowercase"):
        activate(_bare("a", "Bad-Prefix"))


def test_duplicate_rule_tag_is_refused() -> None:
    with pytest.raises(ExtensionError, match="rule tag"):
        activate(
            _bare("a", "one", rule_tag="X"), _bare("b", "two", rule_tag="X")
        )


def test_rule_tag_must_match_its_rule_set() -> None:
    with pytest.raises(ExtensionError, match="but its RuleSet says"):
        activate(_bare("a", "one", rule_tag="AAA", rules=RuleSet(tag="BBB")))


def test_duplicate_rule_code_is_refused() -> None:
    left = RuleSet(tag="LL")
    right = RuleSet(tag="RR")
    left.rule("LL001", "error", "left")(lambda _m: iter(()))
    # Force a collision the tag check cannot catch, by appending directly.
    right._rules.append(
        Rule("LL001", Severity.ERROR, "right", lambda _m: iter(()))
    )
    with pytest.raises(ExtensionError, match="registered by both"):
        activate(
            _bare("l", "lft", rule_tag="LL", rules=left),
            _bare("r", "rgt", rule_tag="RR", rules=right),
        )


def test_colliding_artifact_path_is_refused() -> None:
    def run(_ctx: Any) -> dict[str, str]:
        return {"sql/mart.sql": ""}

    gen = Generator(name="mine", artifacts=("sql/mart.sql",), run=run)
    with pytest.raises(ExtensionError, match="silently overwrite"):
        activate(_bare("a", "one", generators=(gen,)))


def test_colliding_generator_name_is_refused() -> None:
    def run(_ctx: Any) -> dict[str, str]:
        return {"other/x.txt": ""}

    gen = Generator(name="sql", artifacts=("other/x.txt",), run=run)
    with pytest.raises(ExtensionError, match="generator 'sql'"):
        activate(_bare("a", "one", generators=(gen,)))


@pytest.mark.parametrize(
    "path",
    [
        "../escaped.sql",
        "sql/../../escaped.sql",
        "/tmp/escaped.sql",  # noqa: S108 — the point is that it is refused
        "C:\\out\\escaped.sql",
        "",
    ],
)
def test_an_artifact_path_that_leaves_the_output_tree_is_refused(
    path: str,
) -> None:
    """Declaring a path is what makes it checkable, so check it.

    `cli.generate` joins a declared path straight onto `--out`, and until
    this was refused the join was the only thing constraining it: a
    generator declaring `../escaped.sql` wrote a file outside the tree and
    the run reported success. The Windows form is refused on POSIX too,
    because the same extension is installed on both and the answer should
    not depend on which machine loaded it.
    """

    def run(_ctx: Any) -> dict[str, str]:
        return {path: ""}

    gen = Generator(name="esc", artifacts=(path,), run=run)
    with pytest.raises(ExtensionError, match="stay inside"):
        activate(_bare("a", "one", generators=(gen,)))


def test_nothing_is_written_outside_the_output_directory(
    tmp_path: pathlib.Path,
) -> None:
    """The end-to-end form of the rule above, through the CLI."""

    def run(_ctx: Any) -> dict[str, str]:
        return {"../escaped.sql": "-- no\n"}

    gen = Generator(name="esc", artifacts=("../escaped.sql",), run=run)
    out = tmp_path / "out"
    with pytest.raises(ExtensionError):
        activate(_bare("a", "one", generators=(gen,)))
    assert not (tmp_path / "escaped.sql").exists()
    assert not out.exists()


def test_registries_share_nothing() -> None:
    """A registry sees its own extensions, whatever was built before it.

    When the registry was module state, a shape looked up before an
    extension was active stayed cached afterwards, and V004 quietly stopped
    checking that extension's structured annotations. Two registries now
    have nothing in common to go stale.
    """
    from acme_ext import EXTENSION  # noqa: PLC0415

    assert vocabulary().shape("acme", "AcmeTableAnnotations") is None
    shape = vocabulary(EXTENSION).shape("acme", "AcmeTableAnnotations")
    assert shape == {
        "cost_center": "string",
        "retention_days": "integer",
        "strict_hierarchies": "boolean",
    }
    assert vocabulary().shape("acme", "AcmeTableAnnotations") is None


def test_profile_prefix_must_match(tmp_path: pathlib.Path) -> None:
    profile = tmp_path / "p.yaml"
    profile.write_text(
        textwrap.dedent("""
            id: https://example.org/p
            name: p
            prefixes:
              linkml: https://w3id.org/linkml/
              other: https://example.org/other/
            default_prefix: other
            imports:
              - linkml:types
        """).strip(),
        encoding="utf-8",
    )
    with pytest.raises(ExtensionError, match="default_prefix"):
        activate(_bare("a", "mine", profile=profile))


def test_extension_may_not_redeclare_a_varda_enum(
    tmp_path: pathlib.Path,
) -> None:
    """The design's central prohibition, enforced mechanically.

    An extension redeclaring `Additivity` is not extending the vocabulary, it
    is forking it — and the fork is invisible, because both schemas parse.
    """
    profile = tmp_path / "p.yaml"
    profile.write_text(
        textwrap.dedent("""
            id: https://example.org/p
            name: p
            prefixes:
              linkml: https://w3id.org/linkml/
              mine: https://example.org/mine/
            default_prefix: mine
            imports:
              - linkml:types
            enums:
              Additivity:
                permissible_values:
                  whenever_you_like:
                    description: no
        """).strip(),
        encoding="utf-8",
    )
    with pytest.raises(ExtensionError, match="never redefine"):
        activate(_bare("a", "mine", profile=profile))


def test_severity_disagreement_is_refused() -> None:
    """Two extensions cannot both decide one rule's severity.

    Resolving by load order would make the answer depend on discovery order,
    which is a difference between two machines that nothing in either
    repository explains.
    """
    with pytest.raises(ExtensionError, match="Nothing here can adjudicate"):
        activate(
            _bare("group", "grp", severity_defaults={"V705": "error"}),
            _bare("team", "tm", severity_defaults={"V705": "info"}),
        )


def test_agreeing_severity_defaults_are_fine() -> None:
    agreed = activate(
        _bare("group", "grp", severity_defaults={"V705": "error"}),
        _bare("team", "tm", severity_defaults={"V705": "error"}),
    )
    assert agreed.severities["V705"] == "error"


def test_unknown_severity_is_refused() -> None:
    with pytest.raises(ExtensionError, match="not one of"):
        activate(_bare("a", "one", severity_defaults={"V705": "loud"}))


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


def executes(sql: str) -> None:
    """Run the DDL against a real database, and fail with its own message.

    The SQL generator's whole contract is that its output runs, and reading
    the output as text cannot check it. A CREATE TABLE emitted before the
    table it references, a column named `select`, and two columns sharing a
    physical name all read as reasonable SQL and all fail here — none of
    them is a case anyone thinks to write a string assertion for.

    DuckDB rather than a server: one wheel, in-memory, and strict about the
    parts that matter. It is not the warehouse anyone ships to, so this
    checks that the DDL is legal, never that it is optimal.
    """
    try:
        duckdb.connect().execute(sql)
    except duckdb.Error as exc:
        pytest.fail(f"generated DDL did not execute: {exc}")


def test_sql_is_deterministic() -> None:
    model = load(RETAIL)
    assert generate_sql(model) == generate_sql(model)


def test_the_example_ddl_executes() -> None:
    """The shipped example runs against an empty database."""
    executes(generate_sql(load(RETAIL)))


def test_a_snowflake_ddl_executes(tmp_path: pathlib.Path) -> None:
    """A dimension referencing another runs, not only sorts correctly.

    The end-to-end half of `test_sql_creates_a_snowflake_in_dependency_order`:
    that one says the order is right, this one says the file works.
    """
    model = build(
        tmp_path,
        _snowflake(["country_key.country_name", "state_key.state_name"]),
    )
    executes(generate_sql(model))


def test_reserved_words_survive_as_identifiers(
    tmp_path: pathlib.Path,
) -> None:
    """A column named after a SQL keyword still produces a legal table.

    `select` passes every rule — it is a perfectly good slot name — and
    unquoted it produced a file no parser accepts. Identifiers are quoted,
    so the only thing that decides a legal name is the database.
    """
    table = dimension()
    for name in ("select", "from", "order", "group", "table"):
        table["attributes"][name] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    executes(generate_sql(build(tmp_path, {"DimKeyword": table})))


def test_sql_orders_dimensions_before_facts() -> None:
    sql = generate_sql(load(RETAIL))
    assert sql.index('"dim_customer" (') < sql.index('"fct_sale" (')


def _creates_before_references(sql: str, model: Model) -> None:
    """Assert every table is created after everything it references.

    Written over the model rather than against named pairs, because the
    ordering bug this guards was invisible to a test that asserted one pair:
    dimensions did precede facts while a dimension preceded the dimension it
    referenced.
    """
    where = {t.name: sql.index(f'"{t.physical}" (') for t in model.tables}
    for table in model.tables:
        for column in table.foreign_keys:
            ref = column.references
            target = ref.target if ref is not None else None
            if target is None or target.name == table.name:
                continue
            assert where[target.name] < where[table.name], (
                f"{table.physical} references {target.physical}, "
                f"which is created after it"
            )


def test_sql_creates_a_snowflake_in_dependency_order(
    tmp_path: pathlib.Path,
) -> None:
    """A dimension referencing another is created after it.

    Sorting dimensions by name puts DimCity first and DimState third, so the
    file created a table whose target did not exist and stopped there. The
    reference form of a hierarchy level exists for exactly this arrangement,
    so it is not a corner the generator can decline to handle.
    """
    model = build(
        tmp_path,
        _snowflake(["country_key.country_name", "state_key.state_name"]),
    )
    _creates_before_references(generate_sql(model), model)


def test_sql_orders_a_flat_star_as_before() -> None:
    """Dependency ordering breaks ties by name, so a star does not move."""
    sql = generate_sql(load(RETAIL))
    tables = ["dim_customer", "dim_date", "dim_product", "dim_segment"]
    positions = [sql.index(f'"{name}" (') for name in tables]
    assert positions == sorted(positions)


def test_sql_allows_a_dimension_to_reference_itself(
    tmp_path: pathlib.Path,
) -> None:
    """A recursive dimension is not a cycle.

    `FOREIGN KEY (manager_key) REFERENCES dim_employee` inside its own
    CREATE TABLE is legal SQL, and a reporting line is a normal thing to
    model, so refusing it as unorderable would reject a working design.
    """
    employee = dimension()
    employee["attributes"]["manager_key"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": "DimEmployee",
        },
    }
    sql = generate_sql(build(tmp_path, {"DimEmployee": employee}))
    assert 'FOREIGN KEY ("manager_key")' in sql
    assert 'REFERENCES "mart"."dim_employee" ("d_key")' in sql


def test_sql_refuses_a_cycle_between_dimensions(
    tmp_path: pathlib.Path,
) -> None:
    """Two dimensions referencing each other have no legal emission order.

    Raising names both tables. Emitting them in name order would produce a
    file that fails in the database instead, which is the failure this whole
    ordering exists to prevent.
    """
    left, right = dimension(), dimension()
    left["attributes"]["r_key"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": "DimRight",
        },
    }
    right["attributes"]["l_key"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": "DimLeft",
        },
    }
    model = build(tmp_path, {"DimLeft": left, "DimRight": right})
    with pytest.raises(GenerationError, match="DimLeft, DimRight"):
        generate_sql(model)


def test_sql_emits_foreign_keys() -> None:
    sql = generate_sql(load(RETAIL))
    assert (
        'FOREIGN KEY ("customer_key")\n'
        '        REFERENCES "mart"."dim_customer" ("customer_key")' in sql
    )


def test_sql_lines_fit_the_limit() -> None:
    model = load(RETAIL)
    written = [
        generate_sql(model, "mart", dialect, level)
        for dialect in gen_sql.DIALECTS
        for level in gen_sql.LEVELS
    ] + [generate_assertions(model)]
    # Every level and every dialect, because the comment block a weaker
    # level writes and the predicate a compound grain produces are both
    # longer than the constraint they stand in for.
    assert max(len(line) for out in written for line in out.splitlines()) <= 80


def test_unmapped_range_raises(tmp_path: pathlib.Path) -> None:
    """An unknown range must stop generation, not default to text.

    A column silently typed as text is a bug that surfaces years later, as a
    comparison that does not do what it looks like.
    """
    table = dimension()
    table["attributes"]["odd"] = {
        "range": "curie",
        "annotations": {"varda:role": "ATTRIBUTE"},
    }
    model = build(tmp_path, {"DimThing": table})
    with pytest.raises(GenerationError, match="no SQL mapping"):
        generate_sql(model)


def test_generate_writes_declared_artifacts(tmp_path: pathlib.Path) -> None:
    code = cli.main(["generate", str(RETAIL), "--out", str(tmp_path / "out")])
    assert code == 0
    assert (tmp_path / "out" / "sql" / "mart.sql").is_file()
    assert (tmp_path / "out" / "docs" / "model.md").is_file()


def _nonconforming(tmp_path: pathlib.Path) -> pathlib.Path:
    """Write a model with one error and one warning, and return its path."""
    table = dimension()
    table["attributes"]["extra_key"] = {
        "range": "integer",
        "annotations": {"varda:role": "SURROGATE_KEY"},  # V301: two of them
    }
    del table["annotations"]["varda:scd"]  # V502: a warning
    path = tmp_path / "bad.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "id": "https://example.org/t",
                "name": "t",
                "default_prefix": "t",
                "default_range": "string",
                "imports": ["linkml:types"],
                "prefixes": {
                    "linkml": "https://w3id.org/linkml/",
                    "varda": "https://w3id.org/varda/",
                },
                "classes": {"DimThing": table},
            }
        ),
        encoding="utf-8",
    )
    return path


def test_generate_refuses_a_nonconforming_model(
    tmp_path: pathlib.Path,
) -> None:
    """Errors stop the run, and nothing reaches the disk.

    Artifacts from a model that does not conform look finished and are not.
    A grain naming a column that does not exist emits a table with no
    uniqueness at all, and two surrogate keys emit two PRIMARY KEY clauses
    that no database accepts.
    """
    out = tmp_path / "out"
    assert (
        cli.main(["generate", str(_nonconforming(tmp_path)), "--out", str(out)])
        == 1
    )
    assert not out.exists()


def test_generate_force_writes_anyway(tmp_path: pathlib.Path) -> None:
    """`--force` is for somebody mid-refactor who wants to see the output."""
    out = tmp_path / "out"
    code = cli.main(
        [
            "generate",
            str(_nonconforming(tmp_path)),
            "--out",
            str(out),
            "--force",
        ]
    )
    assert code == 0
    assert (out / "sql" / "mart.sql").is_file()


def test_generate_exempt_unblocks_one_rule(tmp_path: pathlib.Path) -> None:
    """Exempting the rule that blocks is not the same as forcing past it.

    The exemptions `check` honors are the exemptions `generate` honors, or
    the two commands disagree about whether a model is fit to build from.
    """
    out = tmp_path / "out"
    args = ["generate", str(_nonconforming(tmp_path)), "--out", str(out)]
    assert cli.main(args) == 1
    assert cli.main([*args, "--exempt", "V301"]) == 0


def test_generate_strict_stops_on_warnings(tmp_path: pathlib.Path) -> None:
    """`--strict` means the same thing here as it does in `check`."""
    out = tmp_path / "out"
    args = ["generate", str(_nonconforming(tmp_path)), "--out", str(out)]
    assert cli.main([*args, "--exempt", "V301"]) == 0
    assert cli.main([*args, "--exempt", "V301", "--strict"]) == 1


def test_generate_fails_closed(tmp_path: pathlib.Path) -> None:
    """A failing generator leaves nothing behind.

    A half-generated estate is worse than none: it looks complete, and the
    stale parts are the ones nobody thinks to check. The failing generator is
    registered *after* the two that succeed, so the test proves collection
    happens before any write rather than that ordering saved us.
    """

    def boom(_ctx: Any) -> dict[str, str]:
        msg = "deliberate"
        raise RuntimeError(msg)

    gen = Generator(name="zzz", artifacts=("zzz/out.txt",), run=boom)
    out = tmp_path / "out"
    code = cli.main(
        ["generate", str(RETAIL), "--out", str(out)],
        registry=Registry.of(_bare("a", "one", generators=(gen,))),
    )
    assert code == 1
    assert not out.exists()


def test_generate_rejects_an_undeclared_path(tmp_path: pathlib.Path) -> None:
    def sneaky(_ctx: Any) -> dict[str, str]:
        return {"declared.txt": "a", "undeclared.txt": "b"}

    gen = Generator(name="zzz", artifacts=("declared.txt",), run=sneaky)
    out = tmp_path / "out"
    code = cli.main(
        ["generate", str(RETAIL), "--out", str(out)],
        registry=Registry.of(_bare("a", "one", generators=(gen,))),
    )
    assert code == 1
    assert not out.exists()


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------


def _committed(tmp_path: pathlib.Path) -> tuple[list[str], pathlib.Path]:
    """Generate the retail example, and return the arguments and the tree."""
    out = tmp_path / "out"
    args = [str(RETAIL), "--out", str(out)]
    assert cli.main(["generate", *args]) == 0
    return args, out


def test_verify_passes_on_what_generate_wrote(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args, _ = _committed(tmp_path)
    capsys.readouterr()
    assert cli.main(["verify", *args]) == 0
    assert "8 artifacts from 8 generators up to date" in capsys.readouterr().out


def test_verify_fails_on_a_file_that_drifted(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The case it exists for: the model moved and the output did not."""
    args, out = _committed(tmp_path)
    ddl = out / "sql" / "mart.sql"
    edited = ddl.read_text(encoding="utf-8") + "-- edited\n"
    ddl.write_text(edited, encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["verify", *args]) == 1
    printed = capsys.readouterr().out
    assert f"{ddl} differs" in printed
    assert "1 of 8 artifacts" in printed
    assert "-- edited" not in printed  # no diff unless asked


def test_verify_diff_shows_the_change(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args, out = _committed(tmp_path)
    ddl = out / "sql" / "mart.sql"
    edited = ddl.read_text(encoding="utf-8") + "-- edited\n"
    ddl.write_text(edited, encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["verify", *args, "--diff"]) == 1
    printed = capsys.readouterr().out
    assert "--- sql/mart.sql (on disk)" in printed
    assert "+++ sql/mart.sql (from the model)" in printed
    assert "\n--- edited\n" in printed


def test_verify_compares_the_run_its_flags_describe(
    tmp_path: pathlib.Path,
) -> None:
    """The flags `generate` takes mean the same run here."""
    args, _ = _committed(tmp_path)
    assert cli.main(["verify", *args, "--dialect", "duckdb"]) == 1
    assert cli.main(["verify", *args, "--only", "sql"]) == 0


def test_verify_fails_on_a_missing_file(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args, out = _committed(tmp_path)
    (out / "docs" / "model.md").unlink()
    capsys.readouterr()
    assert cli.main(["verify", *args]) == 1
    assert "model.md is missing" in capsys.readouterr().out


def test_verify_writes_nothing(tmp_path: pathlib.Path) -> None:
    out = tmp_path / "out"
    assert cli.main(["verify", str(RETAIL), "--out", str(out)]) == 1
    assert not out.exists()


def test_verify_ignores_line_endings(tmp_path: pathlib.Path) -> None:
    """Git may check generated files out with CRLF, and they say the same."""
    args, out = _committed(tmp_path)
    for path in out.rglob("*.*"):
        text = path.read_text(encoding="utf-8")
        path.write_bytes(text.replace("\n", "\r\n").encode())
    assert cli.main(["verify", *args]) == 0


def test_verify_ignores_files_no_generator_declares(
    tmp_path: pathlib.Path,
) -> None:
    """A README beside the output is not Varda's to judge."""
    args, out = _committed(tmp_path)
    (out / "README.md").write_text("hand-written\n", encoding="utf-8")
    seed = out / "sql" / "seed.sql"
    seed.write_text("-- hand-written\n", encoding="utf-8")
    assert cli.main(["verify", *args]) == 0


def test_verify_reports_a_file_no_longer_generated(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared path the run did not produce, left by an earlier run.

    `generate` writes and never deletes, so this is the one kind of drift
    that rerunning it does not fix, and the message says what does.
    """

    def one(_ctx: Any) -> dict[str, str]:
        return {"kept.txt": "a\n"}

    gen = Generator(name="zzz", artifacts=("kept.txt", "gone.txt"), run=one)
    registry = Registry.of(_bare("a", "one", generators=(gen,)))
    out = tmp_path / "out"
    args = ["verify", str(RETAIL), "--out", str(out), "--only", "zzz"]
    out.mkdir()
    (out / "kept.txt").write_text("a\n", encoding="utf-8")
    assert cli.main(args, registry=registry) == 0
    (out / "gone.txt").write_text("b\n", encoding="utf-8")
    capsys.readouterr()
    assert cli.main(args, registry=registry) == 1
    assert "gone.txt is no longer generated; delete it" in (
        capsys.readouterr().out
    )


def test_verify_refuses_a_nonconforming_model(tmp_path: pathlib.Path) -> None:
    """A model `generate` refuses is not one `verify` vouches for."""
    out = tmp_path / "out"
    args = ["verify", str(_nonconforming(tmp_path)), "--out", str(out)]
    assert cli.main(args) == 1
    assert cli.main([*args, "--force"]) == 1  # forced past, but nothing there


def test_the_library_compares_what_the_command_line_does(
    tmp_path: pathlib.Path,
) -> None:
    generation = api.generate(load(RETAIL))
    assert not api.compare(generation, tmp_path).clean
    api.write(generation, tmp_path)
    assert api.compare(generation, tmp_path) == api.Drift()
    assert api.compare(generation, tmp_path).clean


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------


def test_check_passes_on_the_example() -> None:
    assert cli.main(["check", str(RETAIL)]) == 0


def test_check_fails_on_errors(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "id": "https://example.org/t",
                "name": "t",
                "default_prefix": "t",
                "default_range": "string",
                "imports": ["linkml:types"],
                "prefixes": {"linkml": "https://w3id.org/linkml/"},
                "classes": {"DimThing": {"annotations": {"varda:role": "x"}}},
            }
        ),
        encoding="utf-8",
    )
    assert cli.main(["check", str(path)]) == 1


def test_check_strict_fails_on_warnings(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "warn.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "id": "https://example.org/t",
                "name": "t",
                "default_prefix": "t",
                "default_range": "string",
                "imports": ["linkml:types"],
                "prefixes": {"linkml": "https://w3id.org/linkml/"},
                "classes": {
                    "DimThing": dimension(
                        annotations={"varda:role": "DIMENSION"}
                    )
                },
            }
        ),
        encoding="utf-8",
    )
    assert cli.main(["check", str(path)]) == 0
    assert cli.main(["check", str(path), "--strict"]) == 1


def test_check_strict_fails_on_a_stale_exemption() -> None:
    assert cli.main(["check", str(RETAIL), "--exempt", "V999"]) == 0
    assert cli.main(["check", str(RETAIL), "--exempt", "V999", "--strict"]) == 1


def test_generate_reports_a_stale_exemption_too(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command that writes files was the one saying nothing.

    A suppression that has outlived its rule is a maintenance finding
    wherever it is read, and `_blocking` promises the two commands cannot
    disagree about whether a model is fit to generate from.
    """
    args = ["generate", str(RETAIL), "--out", str(tmp_path), "--exempt", "V999"]
    assert cli.main(args) == 0
    assert "names no registered rule: V999" in capsys.readouterr().err
    assert cli.main([*args, "--strict"]) == 1


def test_unknown_generator_is_a_usage_error() -> None:
    assert cli.main(["generate", str(RETAIL), "--only", "nope"]) == 2


def test_missing_file_is_a_usage_error() -> None:
    assert cli.main(["check", "no/such/model.yaml"]) == 2


def test_rules_command_lists_every_rule(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["rules"]) == 0
    out = capsys.readouterr().out
    assert "V001" in out
    assert f"{len(Registry.of().rules)} rules" in out


def test_ext_command_describes_varda(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["ext"]) == 0
    out = capsys.readouterr().out
    assert "varda" in out
    assert "varda:grain" in out


def test_importmap_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["importmap"]) == 0
    assert "varda=" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# varda.toml — the extension route that needs no Python at all
# ---------------------------------------------------------------------------


def write_config(
    tmp_path: pathlib.Path, body: str, profile: str | None = None
) -> pathlib.Path:
    """Write a varda.toml, and optionally a profile beside it."""
    if profile is not None:
        (tmp_path / "p.yaml").write_text(
            textwrap.dedent(profile).strip(), encoding="utf-8"
        )
    path = tmp_path / "varda.toml"
    path.write_text(textwrap.dedent(body).strip() + "\n", encoding="utf-8")
    return path


PROFILE_YAML = """
    id: https://example.org/fin
    name: fin
    version: 2.0.0
    prefixes:
      linkml: https://w3id.org/linkml/
      fin: https://example.org/fin/
    default_prefix: fin
    default_range: string
    imports:
      - linkml:types
    enums:
      Ledger:
        permissible_values:
          statutory: {}
          management: {}
    classes:
      FinTableAnnotations:
        annotations:
          fin:applies_to: table
        attributes:
          ledger:
            range: Ledger
"""


def test_toml_declares_an_extension_without_python(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The smallest useful extension is a YAML file and three lines of TOML.

    An organization that only wants extra vocabulary should not have to
    publish a package to get it, because requiring that is what pushes people
    into using undeclared annotations instead.
    """
    path = write_config(
        tmp_path,
        """
        [[extension]]
        name = "fin"
        prefix = "fin"
        profile = "p.yaml"
        """,
        profile=PROFILE_YAML,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    found = Registry.discover(tmp_path).vocabulary
    assert "fin" in found.prefixes
    assert "fin:ledger" in found.declared("table")


def test_toml_extension_vocabulary_is_enforced(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(
        tmp_path,
        """
        [[extension]]
        name = "fin"
        prefix = "fin"
        profile = "p.yaml"
        """,
        profile=PROFILE_YAML,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    model = build(
        tmp_path,
        {
            "DimThing": dimension(
                annotations={
                    "varda:role": "DIMENSION",
                    "varda:scd": "TYPE_1",
                    "fin:ledger": "invented",
                }
            )
        },
        registry=Registry.discover(tmp_path),
    )
    found = [f for f in findings(model) if f.code == "V002"]
    assert found
    assert "Ledger" in found[0].message


def test_toml_severity_beats_an_extension(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repository's word is final.

    An extension's `severity_defaults` is an opinion shipped by a party who
    cannot see this codebase; `varda.toml` is written by people who can.
    """
    from acme_ext import EXTENSION  # noqa: PLC0415

    path = write_config(
        tmp_path,
        """
        [severity]
        V705 = "info"
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    assert EXTENSION.severity_defaults["V705"] == "error"
    configured = Registry.of(EXTENSION, config=Config.load(path))
    assert configured.severities["V705"] == "info"


def test_toml_exemptions_are_read(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(
        tmp_path,
        """
        exempt = ["V502", "V705"]
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    assert Registry.discover(tmp_path).exemptions == ("V502", "V705")


def test_toml_unknown_key_is_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`exempts` for `exempt` suppresses nothing and reads like it does.

    V001's argument one layer up. A misspelled annotation is a constraint
    that silently never applies; a misspelled config key is a rule
    suppressed nowhere, and the file is small enough that saying so costs
    nothing.
    """
    path = write_config(
        tmp_path,
        """
        exempts = ["V502"]
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    with pytest.raises(ExtensionError, match="unknown key"):
        Registry.discover(tmp_path)


def test_toml_unknown_severity_is_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A typo here used to end the run in a KeyError traceback.

    The config file has the final word over an extension's severity
    defaults, and having the final word is not a reason to go unchecked:
    the value reached `Finding.__str__`, which indexes a closed three-key
    table.
    """
    path = write_config(
        tmp_path,
        """
        [severity]
        V101 = "eror"
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    with pytest.raises(ExtensionError, match="not one of"):
        _ = Registry.discover(tmp_path).severities


def test_toml_severity_for_a_retired_rule_is_reported(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An override nobody applies is the same silence as a stale exemption."""
    path = write_config(
        tmp_path,
        """
        [severity]
        V999 = "error"
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    assert cli.main(["check", str(RETAIL)]) == 0
    assert "severity override names no registered rule" in (
        capsys.readouterr().err
    )


# ---------------------------------------------------------------------------
# Distribution — the routes a shipped extension takes
# ---------------------------------------------------------------------------
#
# `registry` names three ways an extension becomes active and SPEC lists
# distribution as the fourth seam, stating each is covered by a test. Two of
# the three had never run: the entry point, which is what a *published*
# extension uses and the only route whose failure cannot be found locally,
# and `extensions = ["module"]`, which is the same import by another door.
# Everything below reaches them the way a real installation would.


@dataclasses.dataclass(frozen=True)
class _FakeEntryPoint:
    """One `varda.extensions` entry point, as `entry_points` yields them."""

    name: str
    value: Any
    fails: BaseException | None = None

    def load(self) -> Any:
        if self.fails is not None:
            raise self.fails
        return self.value


def _advertise(
    monkeypatch: pytest.MonkeyPatch, *points: _FakeEntryPoint
) -> None:
    """Make the registry see these entry points and nothing else."""
    monkeypatch.setattr(
        registry, "entry_points", lambda group: points if group else ()
    )


def test_an_entry_point_extension_becomes_active(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The route a published extension takes, exercised end to end."""
    from acme_ext import EXTENSION  # noqa: PLC0415

    _advertise(monkeypatch, _FakeEntryPoint("acme", EXTENSION))
    found = Registry.discover()
    assert "acme" in {e.prefix for e in found.extensions}
    assert "ACME101" in {r.code for r in found.rules}
    assert "acme:cost_center" in found.vocabulary.declared("table")


def test_an_entry_point_records_where_it_came_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`varda ext` has to be able to say why something is loaded.

    An extension nobody can account for is one nobody can remove.
    """
    # Not `_bare`, which stamps an origin of its own — and an extension that
    # already names where it came from keeps it, which is the other half of
    # the behavior being pinned here.
    plain = Extension(name="fin", prefix="fin")
    _advertise(monkeypatch, _FakeEntryPoint("finance", plain))
    found = next(e for e in Registry.discover().extensions if e.prefix == "fin")
    assert found.origin == "entry point finance"


def test_an_entry_point_that_is_not_an_extension_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _advertise(monkeypatch, _FakeEntryPoint("bogus", object()))
    with pytest.raises(ExtensionError, match="not an Extension"):
        _ = Registry.discover().extensions


def test_an_entry_point_that_will_not_load_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An extension that silently fails to load looks like one that passes.

    Every rule it would have run is a rule nobody notices did not run, which
    is why this raises rather than skipping the entry point.
    """
    boom = _FakeEntryPoint("broken", None, fails=ImportError("no module"))
    _advertise(monkeypatch, boom)
    with pytest.raises(ExtensionError, match="could not be loaded"):
        _ = Registry.discover().extensions


def test_toml_extensions_import_a_module(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same import, reached through the config file instead."""
    path = write_config(
        tmp_path,
        """
        extensions = ["acme_ext"]
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    active = {e.prefix for e in Registry.discover().extensions}
    assert "acme" in active


def test_toml_extensions_take_a_named_attribute(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`module:NAME` for a package exporting more than one."""
    path = write_config(
        tmp_path,
        """
        extensions = ["acme_ext:EXTENSION"]
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    assert "acme" in {e.prefix for e in Registry.discover().extensions}


def test_toml_extensions_reject_a_missing_module(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(
        tmp_path,
        """
        extensions = ["no_such_extension_module"]
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    with pytest.raises(ExtensionError, match="cannot import"):
        _ = Registry.discover().extensions


def test_toml_extensions_reject_a_name_that_is_not_an_extension(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(
        tmp_path,
        """
        extensions = ["acme_ext:RULES"]
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    with pytest.raises(ExtensionError, match="does not name an Extension"):
        _ = Registry.discover().extensions


def test_toml_missing_profile_is_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(
        tmp_path,
        """
        [[extension]]
        name = "fin"
        prefix = "fin"
        profile = "nowhere.yaml"
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    with pytest.raises(ExtensionError, match="does not exist"):
        _ = Registry.discover().extensions


def test_toml_incomplete_extension_is_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(
        tmp_path,
        """
        [[extension]]
        name = "fin"
        """,
    )
    monkeypatch.setenv("VARDA_CONFIG", str(path))
    with pytest.raises(ExtensionError, match="missing prefix"):
        _ = Registry.discover().extensions


def test_config_is_found_by_searching_upward(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running from a subdirectory must not change the answer.

    A tool that behaves differently depending on which directory it was
    invoked from is the single most common way two people on one repository
    get different results.
    """
    monkeypatch.delenv("VARDA_CONFIG", raising=False)
    write_config(tmp_path, 'exempt = ["V502"]')
    deep = tmp_path / "a" / "b" / "c"
    deep.mkdir(parents=True)
    assert registry.find_config(deep) == tmp_path / "varda.toml"


# ---------------------------------------------------------------------------
# The namespace — the one identifier that can never change
# ---------------------------------------------------------------------------


def test_profile_namespace_is_pinned() -> None:
    """The profile IRI is permanent, and this test says so out loud.

    It is copied into the `prefixes:` block of every model anyone writes and
    into every RDF graph generated from one, so changing it silently
    invalidates every model in the wild. A w3id.org identifier is used
    precisely so the redirect target can move without the identifier moving;
    if a future change wants a different target, it belongs in the w3id
    `.htaccess`, not here.

    This assertion is not testing behaviour. It is a tripwire, so that
    changing the namespace has to be deliberate.
    """
    view = SchemaView(str(PROFILE))
    assert str(view.schema.id) == "https://w3id.org/varda"
    assert view.schema.prefixes["varda"].prefix_reference == (
        "https://w3id.org/varda/"
    )


def test_version_has_one_source() -> None:
    """`__version__` is the only place the version is written.

    `pyproject.toml` declares the version dynamic and reads it back out of
    `varda.__init__` via `[tool.setuptools.dynamic]`, so the number the code
    prints and the number pip reports come from the same line. This asserts
    the derivation still happens: if the `attr` lookup ever stopped
    resolving — a renamed module, a build-backend change, a stale editable
    install — the two drift apart, and every consumer sees one version in
    `pip show` and another in `varda check`.
    """
    assert importlib.metadata.version("varda") == __version__


def test_example_declares_the_same_namespace() -> None:
    """The shipped example must not drift from the profile it annotates."""
    view = SchemaView(str(RETAIL))
    declared = view.schema.prefixes["varda"].prefix_reference
    assert str(declared) == "https://w3id.org/varda/"


# ---------------------------------------------------------------------------
# Versioning columns
#
# Type 2 is defined by keeping a row per change, not by how the current row
# is identified. The field uses at least three mechanisms, and the first
# three tests exist to hold the rules open to all of them: a validator that
# only accepts the textbook one rejects working warehouses.
# ---------------------------------------------------------------------------


def test_version_window_strategy_is_accepted(tmp_path: pathlib.Path) -> None:
    """Start and end columns — the textbook form."""
    model = build(
        tmp_path,
        {
            "DimThing": versioned(
                vf=_col("VERSION_START"), vt=_col("VERSION_END")
            )
        },
    )
    assert not codes(model) & {"V503", "V504", "V505", "V506"}


def test_flagged_strategy_is_accepted(tmp_path: pathlib.Path) -> None:
    """A start and a current flag, with the end derived from the next row.

    Storing no end column is a normal design, and Data Vault virtualizes it
    outright, so its absence must not be a finding.
    """
    model = build(
        tmp_path,
        {
            "DimThing": versioned(
                vf=_col("VERSION_START"), cur=_col("IS_CURRENT", "boolean")
            )
        },
    )
    assert not codes(model) & {"V503", "V504", "V505", "V506"}


def test_version_counter_strategy_is_accepted(tmp_path: pathlib.Path) -> None:
    """A bare counter and no timestamps at all."""
    model = build(
        tmp_path,
        {"DimThing": versioned(v=_col("VERSION_NUMBER", "integer"))},
    )
    assert not codes(model) & {"V503", "V504", "V505", "V506"}


def test_v116_versioning_on_a_type_1_dimension(
    tmp_path: pathlib.Path,
) -> None:
    table = dimension()
    table["attributes"]["vf"] = _col("VERSION_START")
    model = build(tmp_path, {"DimThing": table})
    assert "V503" in codes(model)


def test_v112_versioning_on_a_fact(tmp_path: pathlib.Path) -> None:
    """A version period on a fact is caught by the role/table-kind rule."""
    fct = _fact(
        **{
            "varda:grain": ["d_key"],
            "varda:grain_statement": "one row per thing",
        }
    )
    fct["attributes"]["vf"] = _col("VERSION_START")
    model = build(tmp_path, {"FctX": fct, "DimThing": dimension()})
    assert "V103" in codes(model)


def test_v117_version_end_without_a_start(tmp_path: pathlib.Path) -> None:
    model = build(tmp_path, {"DimThing": versioned(vt=_col("VERSION_END"))})
    assert "V504" in codes(model)


def test_v118_two_columns_claim_one_versioning_role(
    tmp_path: pathlib.Path,
) -> None:
    model = build(
        tmp_path,
        {
            "DimThing": versioned(
                vf=_col("VERSION_START"), vf2=_col("VERSION_START")
            )
        },
    )
    assert "V505" in codes(model)


def test_a_type_1_dimension_is_unique_on_its_natural_key(
    tmp_path: pathlib.Path,
) -> None:
    """Type 0 and type 1 keep one row per business entity.

    V302 makes the natural key mandatory and calls it what a loader matches
    on. Only type-2 dimensions used to get a constraint, so four of the five
    dimensions in the shipped example carried an identity the database did
    not enforce.
    """
    for scd in ("TYPE_0", "TYPE_1"):
        table = dimension()
        table["annotations"]["varda:scd"] = scd
        sql = generate_sql(build(tmp_path, {"DimThing": table}))
        assert 'UNIQUE ("d_id")' in sql, scd


def test_the_natural_key_constraint_rejects_a_repeated_load(
    tmp_path: pathlib.Path,
) -> None:
    """The constraint does its job, not merely appear in the file.

    A uniqueness claim is only worth generating if the database refuses the
    second row, so this loads one and asks it to.
    """
    model = build(tmp_path, {"DimThing": dimension()})
    con = duckdb.connect()
    con.execute(generate_sql(model))
    insert = 'INSERT INTO "mart"."dim_thing" ("d_key", "d_id") VALUES'
    con.execute(f"{insert} (1, 'abc')")
    with pytest.raises(duckdb.ConstraintException):
        con.execute(f"{insert} (2, 'abc')")


def test_a_dimension_without_an_scd_gets_no_derived_key(
    tmp_path: pathlib.Path,
) -> None:
    """Silence rather than a guess, and V502 already says why.

    Emitting the natural key alone on a table that turns out to version
    would reject the second version of every row — the constraint wrong in
    the direction that looks like broken source data.
    """
    table = dimension()
    del table["annotations"]["varda:scd"]
    model = build(tmp_path, {"DimThing": table})
    assert "UNIQUE" not in generate_sql(model)
    assert "V502" in codes(model)


def test_a_type_2_marked_only_current_is_reported(
    tmp_path: pathlib.Path,
) -> None:
    """`IS_CURRENT` alone discriminates nothing.

    It is true of exactly one version, so a key carrying it lets every
    superseded row repeat. The dimension used to pass V506 and get no
    constraint, which is the same hole seen from the rule side.
    """
    model = build(
        tmp_path,
        {"DimThing": versioned(cur=_col("IS_CURRENT", "boolean"))},
    )
    assert "V506" in codes(model)
    assert "UNIQUE" not in generate_sql(model)


def test_v119_type_2_with_no_versioning_column(
    tmp_path: pathlib.Path,
) -> None:
    model = build(tmp_path, {"DimThing": versioned()})
    assert "V506" in codes(model)


def test_type_2_uniqueness_includes_the_version(
    tmp_path: pathlib.Path,
) -> None:
    """The generated constraint is the natural key plus the discriminator.

    The natural key alone would reject the second version of every row —
    wrong in the direction that looks like the source data is broken.
    """
    model = build(
        tmp_path,
        {
            "DimThing": versioned(
                vf=_col("VERSION_START"), cur=_col("IS_CURRENT", "boolean")
            )
        },
    )
    sql = generate_sql(model)
    assert 'UNIQUE ("d_id", "vf")' in sql
    assert 'UNIQUE ("d_id")' not in sql


def test_generated_docs_lead_with_the_grain_sentence(
    tmp_path: pathlib.Path,
) -> None:
    """The docs page renders the sentence, not a repr of the column tuple.

    This regressed once already: `Table.grain` changed from a string to a
    tuple, `gen_sql` was updated and `gen_docs` was not, and the page shipped
    reading `**Grain:** ('a', 'b')` with the sentence dropped entirely. No
    test looked at the line, so the whole gate stayed green.
    """
    fct = _fact(
        **{
            "varda:grain": ["d_key", "ticket"],
            "varda:grain_statement": "one row per ticket per thing",
        }
    )
    model = build(tmp_path, {"FctX": fct, "DimThing": dimension()})
    docs = generate_docs(model)
    assert "**Grain:** one row per ticket per thing" in docs
    assert "**Unique on:** `d_key`, `ticket`" in docs
    assert "('d_key'" not in docs


def test_each_fact_about_a_table_is_its_own_item() -> None:
    """A list, so a renderer does not join the facts into one sentence.

    They were lines with no blank between them, which Markdown reads as one
    paragraph: every page read "`fct_sale` **Grain:** one row per…" run on.
    Each fact a list item, and the list parted from what follows it.
    """
    page = generate_docs(load(RETAIL))
    section = page.split("### FctSale\n", 1)[1].split("\n### ", 1)[0]
    facts = [line for line in section.splitlines() if "**" in line]
    assert facts
    assert all(line.startswith("- **") for line in facts), facts
    assert "\n\n- **Physical name:** `fct_sale`\n- **Grain:** " in section
    assert "\n\n| Column |" in section


def test_v114_rejects_a_repeated_grain_column(
    tmp_path: pathlib.Path,
) -> None:
    fct = _fact(
        **{
            "varda:grain": ["d_key", "d_key"],
            "varda:grain_statement": "one row per thing",
        }
    )
    model = build(tmp_path, {"FctX": fct, "DimThing": dimension()})
    assert "V203" in codes(model)


def test_grain_is_checked_off_facts_too(tmp_path: pathlib.Path) -> None:
    """A grain on a bridge is validated, because it is also generated.

    `gen_sql` emits a UNIQUE for any table declaring a grain, so validating
    only facts left the one place fan-out actually happens unchecked — and
    `examples/retail.yaml` puts a grain on its bridge.
    """
    bridge = {
        "annotations": {
            "varda:role": "BRIDGE",
            "varda:grain": ["d_key", "nonesuch"],
            "varda:grain_statement": "one row per thing per other",
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            },
            "w": {
                "range": "decimal",
                "unit": {"symbol": "ratio"},
                "annotations": {
                    "varda:role": "MEASURE",
                    "varda:additivity": "NON_ADDITIVE",
                },
            },
        },
    }
    model = build(tmp_path, {"BridgeX": bridge, "DimThing": dimension()})
    assert "V203" in codes(model)


def test_v120_scd_on_a_fact(tmp_path: pathlib.Path) -> None:
    fct = _fact(
        **{
            "varda:grain": ["d_key"],
            "varda:grain_statement": "one row per thing",
            "varda:scd": "TYPE_2",
        }
    )
    model = build(tmp_path, {"FctX": fct, "DimThing": dimension()})
    assert "V104" in codes(model)


def test_v120_fact_type_on_a_dimension(tmp_path: pathlib.Path) -> None:
    table = dimension()
    table["annotations"]["varda:fact_type"] = "TRANSACTION"
    model = build(tmp_path, {"DimThing": table})
    assert "V104" in codes(model)


# ---------------------------------------------------------------------------
# Hierarchies — the named paths a dimension is drilled down
# ---------------------------------------------------------------------------


def _geo(*levels: str, name: str = "geography") -> dict[str, Any]:
    """Build a dimension with geography columns and one hierarchy over them."""
    table = dimension()
    for level in ("country", "region", "city"):
        table["attributes"][level] = {
            "annotations": {"varda:role": "ATTRIBUTE"}
        }
    table["annotations"]["varda:hierarchies"] = [
        {"name": name, "levels": list(levels)}
    ]
    return table


def test_a_hierarchy_reaches_the_model_as_levels(
    tmp_path: pathlib.Path,
) -> None:
    """The structured annotation crosses the typed boundary intact."""
    model = build(tmp_path, {"DimThing": _geo("country", "region", "city")})
    table = model.table("DimThing")
    assert table is not None
    (hierarchy,) = table.hierarchies
    assert hierarchy.name == "geography"
    assert hierarchy.specs == ("country", "region", "city")
    assert [c.name for c in hierarchy.level_columns] == [
        "country",
        "region",
        "city",
    ]
    assert str(hierarchy) == "DimThing.geography"
    assert not codes(model)


def test_a_column_may_sit_in_two_hierarchies(tmp_path: pathlib.Path) -> None:
    """Shared levels are the normal case, not an edge case.

    A date dimension carries a calendar path and a fiscal path over the same
    days. A design where a column belongs to one hierarchy cannot express it.
    """
    table = _geo("country", "region", "city")
    table["annotations"]["varda:hierarchies"].append(
        {"name": "sales", "levels": ["region", "city"]}
    )
    model = build(tmp_path, {"DimThing": table})
    assert not codes(model)
    found = model.table("DimThing")
    assert found is not None
    assert [h.name for h in found.hierarchies] == ["geography", "sales"]


def test_v121_level_is_not_a_column(tmp_path: pathlib.Path) -> None:
    model = build(tmp_path, {"DimThing": _geo("country", "nosuch")})
    assert "V601" in codes(model)


def test_v122_level_appears_twice(tmp_path: pathlib.Path) -> None:
    model = build(tmp_path, {"DimThing": _geo("country", "region", "region")})
    assert "V602" in codes(model)


def test_v123_one_level_is_not_a_hierarchy(tmp_path: pathlib.Path) -> None:
    model = build(tmp_path, {"DimThing": _geo("country")})
    assert "V603" in codes(model)


def test_v124_two_hierarchies_share_a_name(tmp_path: pathlib.Path) -> None:
    table = _geo("country", "region")
    table["annotations"]["varda:hierarchies"].append(
        {"name": "geography", "levels": ["country", "city"]}
    )
    model = build(tmp_path, {"DimThing": table})
    assert "V604" in codes(model)


def test_v124_a_hierarchy_without_a_name(tmp_path: pathlib.Path) -> None:
    table = _geo("country", "region")
    table["annotations"]["varda:hierarchies"] = [
        {"levels": ["country", "region"]}
    ]
    model = build(tmp_path, {"DimThing": table})
    assert "V604" in codes(model)


@pytest.mark.parametrize(
    "role", ["SURROGATE_KEY", "MEASURE", "VERSION_START", "IS_CURRENT"]
)
def test_v125_level_role_cannot_roll_up(
    tmp_path: pathlib.Path, role: str
) -> None:
    table = _geo("country", "odd")
    table["attributes"]["odd"] = {
        "range": "decimal" if role == "MEASURE" else "string",
        "annotations": {"varda:role": role},
    }
    if role == "MEASURE":
        table["attributes"]["odd"]["annotations"]["varda:additivity"] = (
            "ADDITIVE"
        )
    model = build(tmp_path, {"DimThing": table})
    assert "V605" in codes(model)


def test_v125_a_natural_key_is_a_legal_leaf(tmp_path: pathlib.Path) -> None:
    """The finest level of a dimension's path is usually its natural key."""
    model = build(tmp_path, {"DimThing": _geo("country", "region", "d_id")})
    assert "V605" not in codes(model)


def _snowflake(levels: list[str | dict[str, str]]) -> dict[str, Any]:
    """Build a city/state/country snowflake with one hierarchy over it.

    The coarser levels are their own tables, which is the arrangement that
    makes the reference form necessary: the only geography columns on
    DimCity are the keys.
    """
    country = dimension()
    country["attributes"]["country_name"] = {
        "annotations": {"varda:role": "ATTRIBUTE"}
    }
    state = dimension()
    state["attributes"]["state_name"] = {
        "annotations": {"varda:role": "ATTRIBUTE"}
    }
    city = dimension()
    city["annotations"]["varda:hierarchies"] = [
        {"name": "geography", "levels": levels}
    ]
    city["attributes"]["city_name"] = {
        "annotations": {"varda:role": "ATTRIBUTE"}
    }
    for name, target in (
        ("state_key", "DimState"),
        ("country_key", "DimCountry"),
    ):
        city["attributes"][name] = {
            "range": "integer",
            "annotations": {
                "varda:role": "FOREIGN_KEY",
                "varda:references": target,
            },
        }
    return {"DimCity": city, "DimState": state, "DimCountry": country}


def test_a_level_reaches_through_a_foreign_key(
    tmp_path: pathlib.Path,
) -> None:
    """A snowflaked level resolves to a column of the table it points at."""
    model = build(
        tmp_path,
        _snowflake(
            ["country_key.country_name", "state_key.state_name", "city_name"]
        ),
    )
    assert not codes(model)
    table = model.table("DimCity")
    assert table is not None
    (hierarchy,) = table.hierarchies
    country, state, city = hierarchy.levels
    assert country.is_reference
    assert country.via is not None
    assert country.via.name == "country_key"
    assert country.column is not None
    assert country.column.name == "country_name"
    assert not city.is_reference
    assert city.via is None
    assert state.column is not None


def test_v125_a_bare_foreign_key_is_not_a_level(
    tmp_path: pathlib.Path,
) -> None:
    """The near miss a snowflake invites: a path of unreadable integers."""
    model = build(
        tmp_path, _snowflake(["country_key", "state_key", "city_name"])
    )
    found = [f for f in findings(model) if f.code == "V605"]
    assert found
    # The message has to carry the fix, since the right answer is one dot away.
    assert "country_key.<column of DimCountry>" in found[0].message


@pytest.mark.parametrize(
    ("level", "fragment"),
    [
        ("nosuch.country_name", "not a column of DimCity"),
        ("d_key.country_name", "which is a SURROGATE_KEY"),
        ("country_key.nosuch", "not a column of DimCountry"),
    ],
)
def test_v121_a_reference_level_that_does_not_resolve(
    tmp_path: pathlib.Path, level: str, fragment: str
) -> None:
    """Each way a reference can fail names the half that is wrong."""
    model = build(
        tmp_path, _snowflake([level, "state_key.state_name", "city_name"])
    )
    found = [f for f in findings(model) if f.code == "V601"]
    assert found
    assert fragment in found[0].message


def test_a_hierarchy_can_say_what_it_is_for(tmp_path: pathlib.Path) -> None:
    """A dimension with several paths needs more than terse names."""
    table = _geo("country", "region", "city")
    table["annotations"]["varda:hierarchies"][0]["description"] = (
        "How stores roll up for sales reporting."
    )
    model = build(tmp_path, {"DimThing": table})
    assert not codes(model)
    found = model.table("DimThing")
    assert found is not None
    assert found.hierarchies[0].description == (
        "How stores roll up for sales reporting."
    )
    page = generate_docs(model)
    assert "— How stores roll up for sales reporting." in page


def test_a_hierarchy_without_a_description_renders_plainly(
    tmp_path: pathlib.Path,
) -> None:
    """The dash only appears when there is something after it."""
    model = build(tmp_path, {"DimThing": _geo("country", "region", "city")})
    page = generate_docs(model)
    assert "**Drill path** (geography): `country` → `region` → `city`\n" in page


def test_docs_render_a_reference_level_qualified(
    tmp_path: pathlib.Path,
) -> None:
    """`country_name` alone would send a reader to the wrong table."""
    model = build(
        tmp_path,
        _snowflake(
            ["country_key.country_name", "state_key.state_name", "city_name"]
        ),
    )
    page = generate_docs(model)
    assert (
        "**Drill path** (geography): `DimCountry.country_name` → "
        "`DimState.state_name` → `city_name`" in page
    )


def test_a_level_key_defaults_to_what_identifies_it(
    tmp_path: pathlib.Path,
) -> None:
    """A plain level is keyed on its column, a reference on its foreign key."""
    model = build(
        tmp_path,
        _snowflake(
            ["country_key.country_name", "state_key.state_name", "city_name"]
        ),
    )
    table = model.table("DimCity")
    assert table is not None
    hierarchy = table.hierarchies[0]
    country, _, city = hierarchy.levels
    country_key = analysis.level_key(country)
    city_key = analysis.level_key(city)
    assert country_key is not None
    assert country_key.name == "country_key"
    assert city_key is not None
    assert city_key.name == "city_name"
    assert country.key is None  # nothing was declared
    # Identity is the key of every coarser level, then this one.
    country_id, state_id, city_id = analysis.identities(hierarchy)
    assert [c.name for c in country_id] == ["country_key"]
    assert [c.name for c in state_id] == ["country_key", "state_key"]
    assert [c.name for c in city_id] == [
        "country_key",
        "state_key",
        "city_name",
    ]


def test_a_denormalized_level_needs_no_key(tmp_path: pathlib.Path) -> None:
    """`city_name` names a member without identifying one, and that is fine.

    Springfield exists in three states, so the level is identified by the
    columns above it as well — which the hierarchy already states. Nothing
    has to be declared.
    """
    table = dimension()
    for level in ("country_name", "state_name", "city_name"):
        table["attributes"][level] = {
            "annotations": {"varda:role": "ATTRIBUTE"}
        }
    table["annotations"]["varda:hierarchies"] = [
        {
            "name": "geography",
            "levels": ["country_name", "state_name", "city_name"],
        }
    ]
    model = build(tmp_path, {"DimThing": table})
    assert not codes(model)
    found = model.table("DimThing")
    assert found is not None
    identities = analysis.identities(found.hierarchies[0])
    assert [c.name for c in identities[2]] == [
        "country_name",
        "state_name",
        "city_name",
    ]


def test_a_level_can_be_keyed_on_another_column(
    tmp_path: pathlib.Path,
) -> None:
    """A level shown as `product_name` where `sku` is what tells them apart."""
    table = dimension()
    for name in ("brand", "product_name", "sku"):
        table["attributes"][name] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    table["annotations"]["varda:hierarchies"] = [
        {
            "name": "merchandise",
            "levels": ["brand", {"column": "product_name", "key": "sku"}],
        }
    ]
    model = build(tmp_path, {"DimThing": table})
    assert not codes(model)
    found = model.table("DimThing")
    assert found is not None
    product = found.hierarchies[0].levels[1]
    assert product.column is not None
    assert product.column.name == "product_name"
    assert product.key is not None
    assert product.key.name == "sku"
    identity = analysis.identities(found.hierarchies[0])[1]
    assert [c.name for c in identity] == ["brand", "sku"]


def _keyed(key: str) -> dict[str, Any]:
    """Build a dimension whose city level declares the given key."""
    table = dimension()
    table["attributes"]["city_name"] = {
        "annotations": {"varda:role": "ATTRIBUTE"}
    }
    table["attributes"]["floor_m2"] = {
        "range": "decimal",
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "ADDITIVE",
        },
    }
    table["annotations"]["varda:hierarchies"] = [
        {
            "name": "geography",
            "levels": ["d_id", {"column": "city_name", "key": key}],
        }
    ]
    return table


@pytest.mark.parametrize(
    ("key", "fragment"),
    [
        ("nosuch", "not a column of DimThing"),
        ("floor_m2", "is a MEASURE and identifies no member"),
    ],
)
def test_v127_a_key_that_identifies_nothing(
    tmp_path: pathlib.Path, key: str, fragment: str
) -> None:
    model = build(tmp_path, {"DimThing": _keyed(key)})
    found = [f for f in findings(model) if f.code == "V607"]
    assert found
    assert fragment in found[0].message


def test_a_reference_level_is_keyed_in_the_table_it_names(
    tmp_path: pathlib.Path,
) -> None:
    """`column` and `key` describe one level, so they resolve together.

    A level written `country_key.country_name` is named by DimCountry, so a
    key declared for it is a column of DimCountry. Looking in the near table
    reported `country_code` missing from DimCity, where it was never meant
    to be.
    """
    classes = _snowflake(
        [
            {"column": "country_key.country_name", "key": "country_code"},
            "city_name",
        ]
    )
    # Only DimCountry has it, so resolving in DimCity cannot pass by luck.
    classes["DimCountry"]["attributes"]["country_code"] = {
        "annotations": {"varda:role": "ATTRIBUTE"}
    }
    model = build(tmp_path, classes)
    assert "V607" not in codes(model)


def test_a_missing_reference_key_names_the_far_table(
    tmp_path: pathlib.Path,
) -> None:
    """The message sends a reader to the table the key belongs in."""
    model = build(
        tmp_path,
        _snowflake(
            [
                {"column": "country_key.country_name", "key": "nonsense"},
                "city_name",
            ]
        ),
    )
    found = [f for f in findings(model) if f.code == "V607"]
    assert found
    assert "not a column of DimCountry" in found[0].message


# ---------------------------------------------------------------------------
# Bridges, and the annotations that carry structure
# ---------------------------------------------------------------------------


def test_v133_a_bridge_that_references_nothing(
    tmp_path: pathlib.Path,
) -> None:
    bridge = {
        "annotations": {"varda:role": "BRIDGE"},
        "attributes": {
            "weight": {
                "range": "decimal",
                "annotations": {
                    "varda:role": "MEASURE",
                    "varda:additivity": "ADDITIVE",
                },
            }
        },
    }
    model = build(tmp_path, {"BridgeLonely": bridge})
    assert "V405" in codes(model)


def test_v133_accepts_a_single_group_key(tmp_path: pathlib.Path) -> None:
    """Kimball's group-key bridge carries one foreign key, not two.

    The fact points at a group and the bridge maps that group to a
    dimension, so demanding a pair would refuse a standard design.
    """
    bridge = {
        "annotations": {"varda:role": "BRIDGE"},
        "attributes": {
            "group_key": {
                "range": "integer",
                "annotations": {"varda:role": "DEGENERATE_DIMENSION"},
            },
            "d_key": {
                "range": "integer",
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            },
        },
    }
    model = build(tmp_path, {"BridgeGroup": bridge, "DimThing": dimension()})
    assert "V405" not in codes(model)


def test_v134_a_typo_in_a_structured_annotation(
    tmp_path: pathlib.Path,
) -> None:
    """`levles` was reported as a hierarchy with zero levels."""
    table = dimension()
    table["attributes"]["cat"] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    table["annotations"]["varda:hierarchies"] = [
        {"name": "h", "levles": ["cat", "d_id"]}
    ]
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V004"]
    assert found
    assert "'levles'" in found[0].message
    assert "levels" in found[0].message


def test_v134_reaches_a_typo_inside_a_level(
    tmp_path: pathlib.Path,
) -> None:
    """`colunm` was reported as ``level '' is not a column``."""
    table = dimension()
    table["attributes"]["cat"] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    table["annotations"]["varda:hierarchies"] = [
        {"name": "h", "levels": [{"colunm": "cat", "key": "d_id"}, "d_id"]}
    ]
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V004"]
    assert found
    assert "varda:hierarchies.levels" in found[0].message
    assert "'colunm'" in found[0].message


def test_v134_is_silent_on_a_well_formed_hierarchy(
    tmp_path: pathlib.Path,
) -> None:
    """A bare string level is not a mapping and has no fields to check."""
    table = dimension()
    table["attributes"]["cat"] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    table["annotations"]["varda:hierarchies"] = [
        {"name": "h", "description": "why", "levels": ["cat", "d_id"]}
    ]
    model = build(tmp_path, {"DimThing": table})
    assert "V004" not in codes(model)


# ---------------------------------------------------------------------------
# Identity — what makes two rows the same thing
# ---------------------------------------------------------------------------


# --- several natural keys ----------------------------------------------------


def _two_identities(**extra: Any) -> dict[str, Any]:
    """Build a dimension a product is identified two different ways in."""
    table = dimension()
    table["attributes"] = {
        "d_key": table["attributes"]["d_key"],
        "gtin": {"annotations": {"varda:role": "NATURAL_KEY"}},
        "supplier_part": {"annotations": {"varda:role": "NATURAL_KEY"}},
    }
    table.update(extra)
    return table


def test_v306_several_natural_keys_and_nothing_said(
    tmp_path: pathlib.Path,
) -> None:
    model = build(tmp_path, {"DimThing": _two_identities()})
    found = [f for f in findings(model) if f.code == "V306"]
    assert len(found) == 1
    assert "gtin, supplier_part" in found[0].message


def test_a_merged_constraint_is_no_longer_derived(
    tmp_path: pathlib.Path,
) -> None:
    """The constraint this replaces, and why nothing takes its place.

    `UNIQUE (gtin, supplier_part)` was emitted for years and enforced
    neither identity: two rows may share a barcode as long as their part
    numbers differ, and a NULL on either side — the normal state of a table
    whose two sources each fill one column — leaves the row unconstrained
    outright. Emitting nothing is worse than a correct constraint and better
    than that one, and V306 is what stops it being the end of the story.
    """
    model = build(tmp_path, {"DimThing": _two_identities()})
    sql = generate_sql(model)
    assert "UNIQUE" not in sql
    assert "V306" in codes(model)


def test_the_merged_constraint_enforced_neither_identity() -> None:
    """Pinned against a real engine, because the claim is about behavior.

    Built by hand rather than generated — the generator no longer emits this
    — so that the reason V306 is an error stays visible after the shape that
    produced it is gone.
    """
    conn = duckdb.connect()
    conn.execute(
        "CREATE TABLE t (gtin VARCHAR, part VARCHAR, UNIQUE (gtin, part))"
    )
    conn.execute("INSERT INTO t VALUES ('0012345678905', 'A')")
    conn.execute("INSERT INTO t VALUES ('0012345678905', 'B')")
    conn.execute("INSERT INTO t VALUES ('0012345678905', NULL)")
    conn.execute("INSERT INTO t VALUES ('0012345678905', NULL)")
    shared = conn.execute(
        "SELECT count(*) FROM t WHERE gtin = '0012345678905'"
    ).fetchone()
    assert shared == (4,)


def test_declared_keys_settle_it(tmp_path: pathlib.Path) -> None:
    """Two alternative identities become two independent constraints."""
    table = _two_identities(
        unique_keys={
            "by_barcode": {"unique_key_slots": ["gtin"]},
            "by_supplier": {"unique_key_slots": ["supplier_part"]},
        }
    )
    model = build(tmp_path, {"DimThing": table})
    sql = generate_sql(model)
    assert 'UNIQUE ("gtin")' in sql
    assert 'UNIQUE ("supplier_part")' in sql
    assert "V306" not in codes(model)


def test_one_compound_identity_is_declared_the_same_way(
    tmp_path: pathlib.Path,
) -> None:
    """The other reading, said out loud rather than guessed at.

    A store known by its chain and its number wants exactly the merged
    constraint V306 refuses to derive. Nothing stops it — the model just has
    to be the one that says so.
    """
    table = _two_identities(
        unique_keys={
            "business": {"unique_key_slots": ["gtin", "supplier_part"]}
        }
    )
    model = build(tmp_path, {"DimThing": table})
    assert 'UNIQUE ("gtin", "supplier_part")' in generate_sql(model)
    assert "V306" not in codes(model)


def test_one_natural_key_still_derives(tmp_path: pathlib.Path) -> None:
    """The unambiguous case is unchanged: one identity, one constraint."""
    model = build(tmp_path, {"DimThing": dimension()})
    assert 'UNIQUE ("d_id")' in generate_sql(model)
    assert "V306" not in codes(model)


def test_v307_a_lone_identity_that_may_be_absent(
    tmp_path: pathlib.Path,
) -> None:
    table = dimension()
    del table["attributes"]["d_id"]["required"]
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V307"]
    assert len(found) == 1
    assert found[0].severity == "warning"


def test_v307_leaves_alternative_identities_alone(
    tmp_path: pathlib.Path,
) -> None:
    """Absence is the point where a dimension has several identities.

    A product read from a barcode feed has no supplier part number and one
    read from a supplier catalog has no barcode. Warning on those would fire
    on every well-formed table of the shape and be switched off.
    """
    table = _two_identities(
        unique_keys={
            "by_barcode": {"unique_key_slots": ["gtin"]},
            "by_supplier": {"unique_key_slots": ["supplier_part"]},
        }
    )
    model = build(tmp_path, {"DimThing": table})
    assert "V307" not in codes(model)


def test_a_nullable_lone_key_does_not_hold(tmp_path: pathlib.Path) -> None:
    """Why V307 exists: the constraint is there and does not bite."""
    table = dimension()
    del table["attributes"]["d_id"]["required"]
    model = build(tmp_path, {"DimThing": table})
    conn = duckdb.connect()
    conn.execute(generate_sql(model))
    for key in (1, 2, 3):
        conn.execute("INSERT INTO mart.dim_thing VALUES (NULL, ?)", [key])
    kept = conn.execute("SELECT count(*) FROM mart.dim_thing").fetchone()
    assert kept == (3,)


# --- declared unique keys ----------------------------------------------------


def _two_keyed(**extra: Any) -> dict[str, Any]:
    """Build a type-2 dimension identified two ways by two sources."""
    table = versioned(vs=_col("VERSION_START"))
    table["attributes"]["gtin"] = {"annotations": {"varda:role": "NATURAL_KEY"}}
    table["attributes"]["supplier_code"] = {
        "annotations": {"varda:role": "NATURAL_KEY"}
    }
    table["unique_keys"] = {
        "by_barcode": {"unique_key_slots": ["gtin", "vs"]},
        "by_supplier": {"unique_key_slots": ["supplier_code", "vs"]},
    }
    table.update(extra)
    return table


def test_declared_unique_keys_become_separate_constraints(
    tmp_path: pathlib.Path,
) -> None:
    """Two keys are two constraints, never one merged key.

    Merging them is weaker than either alone, and inert besides: a NULL on
    one side of a merged key leaves the whole row unconstrained.
    """
    table = _two_keyed()
    table["attributes"]["d_id"]["annotations"] = {"varda:role": "ATTRIBUTE"}
    model = build(tmp_path, {"DimProduct": table})
    sql = generate_sql(model)
    assert 'UNIQUE ("gtin", "vs")' in sql
    assert 'UNIQUE ("supplier_code", "vs")' in sql
    # and not the concatenation of everything
    assert 'UNIQUE ("gtin", "supplier_code' not in sql


def test_declared_keys_replace_the_derived_one(
    tmp_path: pathlib.Path,
) -> None:
    """A table states its uniqueness in one place or the other, never both."""
    model = build(tmp_path, {"DimProduct": _two_keyed()})
    sql = generate_sql(model)
    # `d_id` is the natural key Varda would otherwise have derived from.
    assert 'UNIQUE ("d_id", "vs")' not in sql


def _fact_keyed_twice() -> dict[str, Any]:
    """Build a fact whose grain and unique key name the same column."""
    return {
        "annotations": {
            "varda:role": "FACT",
            # Factless, so the fixture is legal without a measure that has
            # nothing to do with what is being tested.
            "varda:fact_type": "FACTLESS",
            "varda:grain": "d_key",
            "varda:grain_statement": "one row per thing measured once",
        },
        "unique_keys": {"by_thing": {"unique_key_slots": ["d_key"]}},
        "attributes": {
            "d_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            }
        },
    }


def test_one_claim_is_one_constraint(tmp_path: pathlib.Path) -> None:
    """A grain and a matching unique key are one claim written twice.

    One is Varda's vocabulary and one is LinkML's, and writing both is a
    reasonable thing to do. Every database accepts the doubled constraint by
    building a second index for it — maintained on every write, for a claim
    it already holds, with nothing anywhere saying so.
    """
    model = build(
        tmp_path, {"DimThing": dimension(), "FctThing": _fact_keyed_twice()}
    )
    assert not codes(model)
    sql = generate_sql(model)
    assert sql.count('UNIQUE ("d_key")') == 1


def test_one_claim_is_one_index(tmp_path: pathlib.Path) -> None:
    """The form the reader of the database sees, rather than of the DDL."""
    model = build(
        tmp_path, {"DimThing": dimension(), "FctThing": _fact_keyed_twice()}
    )
    con = duckdb.connect()
    con.execute(generate_sql(model, dialect_name="duckdb"))
    found = con.execute(
        "select count(*) from duckdb_constraints() "
        "where table_name = 'fct_thing' and constraint_type = 'UNIQUE'"
    ).fetchone()
    assert found is not None
    assert found[0] == 1


def test_two_different_claims_are_still_two_constraints(
    tmp_path: pathlib.Path,
) -> None:
    """De-duplication is on the columns, not on there being more than one."""
    model = build(tmp_path, {"DimProduct": _two_keyed()})
    sql = generate_sql(model)
    assert sql.count("UNIQUE (") == 2


def test_unique_keys_are_inherited(tmp_path: pathlib.Path) -> None:
    """LinkML drops a parent's unique keys; Varda walks the ancestors.

    Columns arrive through `class_induced_slots`, which inherits. A table
    that inherits its columns and silently loses the constraint over them is
    a disagreement nobody can debug.
    """
    model = build(
        tmp_path,
        {
            "Auditable": {
                "unique_keys": {
                    "by_source_ref": {"unique_key_slots": ["source_ref"]}
                },
                "attributes": {
                    "source_ref": {"annotations": {"varda:role": "ATTRIBUTE"}}
                },
            },
            "DimThing": {**dimension(), "is_a": "Auditable"},
        },
    )
    table = model.table("DimThing")
    assert table is not None
    assert [u.name for u in table.unique_keys] == ["by_source_ref"]
    assert 'UNIQUE ("source_ref")' in generate_sql(model)


def test_v128_unique_key_names_nothing(tmp_path: pathlib.Path) -> None:
    """LinkML accepts a key over a misspelled slot without complaint."""
    table = dimension()
    table["unique_keys"] = {"k": {"unique_key_slots": ["d_idd"]}}
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V303"]
    assert found
    assert "d_idd" in found[0].message


def test_v129_business_key_without_a_version(tmp_path: pathlib.Path) -> None:
    """A business key on a type-2 dimension repeats once per version."""
    table = versioned(vs=_col("VERSION_START"))
    table["unique_keys"] = {"by_id": {"unique_key_slots": ["d_id"]}}
    model = build(tmp_path, {"DimThing": table})
    assert "V304" in codes(model)


def test_v129_ignores_a_key_that_is_already_unique(
    tmp_path: pathlib.Path,
) -> None:
    """A key over the surrogate key needs no version marker added."""
    table = versioned(vs=_col("VERSION_START"))
    table["unique_keys"] = {"by_key": {"unique_key_slots": ["d_key"]}}
    model = build(tmp_path, {"DimThing": table})
    assert "V304" not in codes(model)


def test_v130_a_natural_key_no_unique_key_covers(
    tmp_path: pathlib.Path,
) -> None:
    """Declared keys replace the derived one, so an uncovered key is loose."""
    table = versioned(vs=_col("VERSION_START"))
    table["attributes"]["gtin"] = {"annotations": {"varda:role": "NATURAL_KEY"}}
    table["unique_keys"] = {
        "by_id": {"unique_key_slots": ["d_id", "vs"]},
    }
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V305"]
    assert found
    assert "gtin" in str(found[0].subject)


def test_v130_is_silent_without_declared_keys(
    tmp_path: pathlib.Path,
) -> None:
    """Without them Varda derives the constraint and the question is moot."""
    model = build(tmp_path, {"DimThing": versioned(vs=_col("VERSION_START"))})
    assert "V305" not in codes(model)


# ---------------------------------------------------------------------------
# Physical names — the collisions no rule used to see
# ---------------------------------------------------------------------------


def test_v131_two_classes_claiming_one_table_name(
    tmp_path: pathlib.Path,
) -> None:
    left, right = dimension(), dimension()
    left["annotations"]["varda:physical_name"] = "dim_shared"
    right["annotations"]["varda:physical_name"] = "dim_shared"
    model = build(tmp_path, {"DimLeft": left, "DimRight": right})
    assert "V801" in codes(model)


def test_v131_catches_a_collision_nobody_declared(
    tmp_path: pathlib.Path,
) -> None:
    """`DimCustomer` and `Dim_Customer` both derive `dim_customer`.

    The message says which side came from an annotation and which from the
    class name, because "duplicate" alone sends a reader looking for a
    `varda:physical_name` that is not there.
    """
    model = build(
        tmp_path,
        {"DimCustomer": dimension(), "Dim_Customer": dimension()},
    )
    found = [f for f in findings(model) if f.code == "V801"]
    assert len(found) == 1
    assert "derived" in found[0].message
    assert "varda:physical_name" not in found[0].message


def test_v131_catches_names_that_differ_only_in_case(
    tmp_path: pathlib.Path,
) -> None:
    """Quoting does not settle case, and engines disagree about it.

    PostgreSQL treats `"Foo"` and `"foo"` as two tables; DuckDB refuses the
    second as a duplicate. A model is checked once and generated for any
    dialect, so the pair is refused there rather than left to whichever
    database sees it first. The message says that is what happened, because
    two names that look different are the confusing case to be told about.
    """
    left, right = dimension(), dimension()
    left["annotations"]["varda:physical_name"] = "DimThing"
    right["annotations"]["varda:physical_name"] = "dimthing"
    model = build(tmp_path, {"DimLeft": left, "DimRight": right})
    found = [f for f in findings(model) if f.code == "V801"]
    assert len(found) == 1
    assert "differ only in case" in found[0].message
    with pytest.raises(duckdb.Error):
        duckdb.connect().execute(generate_sql(model))


def test_v132_two_columns_claiming_one_name(tmp_path: pathlib.Path) -> None:
    table = dimension()
    for slot in ("name_one", "name_two"):
        table["attributes"][slot] = {
            "annotations": {
                "varda:role": "ATTRIBUTE",
                "varda:physical_name": "label",
            }
        }
    model = build(tmp_path, {"DimThing": table})
    assert "V802" in codes(model)


def test_v132_sees_an_inherited_column(tmp_path: pathlib.Path) -> None:
    """A slot from a parent collides exactly as a local one would.

    Columns are read through `class_induced_slots`, so the emitted table
    carries both — and a rule reading only `attributes` would miss it.
    """
    child = dimension()
    child["is_a"] = "Base"
    child["attributes"]["local"] = {
        "annotations": {
            "varda:role": "ATTRIBUTE",
            "varda:physical_name": "label",
        }
    }
    base = {
        "attributes": {
            "inherited": {
                "annotations": {
                    "varda:role": "ATTRIBUTE",
                    "varda:physical_name": "label",
                }
            }
        }
    }
    model = build(tmp_path, {"Base": base, "DimThing": child})
    assert "V802" in codes(model)


def test_a_column_collision_would_not_execute(
    tmp_path: pathlib.Path,
) -> None:
    """Why V802 is an error and not a warning.

    Nothing about the model is ambiguous — the DDL is simply illegal, and
    before these rules existed `varda generate` produced it and exited 0.
    """
    table = dimension()
    for slot in ("name_one", "name_two"):
        table["attributes"][slot] = {
            "annotations": {
                "varda:role": "ATTRIBUTE",
                "varda:physical_name": "label",
            }
        }
    sql = generate_sql(build(tmp_path, {"DimThing": table}))
    with pytest.raises(duckdb.Error):
        duckdb.connect().execute(sql)


# ---------------------------------------------------------------------------
# Dialects — the spellings the one model comes out in
# ---------------------------------------------------------------------------

#: sqlglot's name for each dialect Varda ships.
SQLGLOT_NAMES = {
    "postgres": "postgres",
    "duckdb": "duckdb",
    "snowflake": "snowflake",
    "sqlserver": "tsql",
}

#: Spellings of one type that sqlglot prefers and Varda does not. Every pair
#: here is the same type under two names that the engine accepts either of —
#: DuckDB takes `VARCHAR` and `TEXT`, PostgreSQL takes `INTEGER` and `INT` —
#: so normalizing through this compares what the column will be rather than
#: how two tools chose to spell it.
TYPE_ALIASES = {
    "INT": "INTEGER",
    "DECIMAL": "NUMERIC",
    "TEXT": "VARCHAR",
    "DOUBLE": "DOUBLE PRECISION",
}


def _sqlglot_type(base: str, write: str) -> str:
    """Ask sqlglot what PostgreSQL's `base` is called in `write`."""
    tree = sqlglot.parse_one(f'CREATE TABLE t ("c" {base})', read="postgres")
    column = tree.find(sqlglot_exp.ColumnDef)
    assert column is not None
    kind = column.kind
    assert kind is not None
    return str(kind.sql(dialect=write)).upper()


@pytest.mark.parametrize("name", sorted(gen_sql.DIALECTS))
def test_the_dialect_table_agrees_with_sqlglot(name: str) -> None:
    """Every type Varda emits is the one sqlglot emits for that engine.

    DuckDB is the only engine this suite can execute, so the other tables
    would be lookups nobody has ever run — which is exactly how `TIMESTAMP`
    came to be emitted for SQL Server, where it names a row-version counter
    with no date in it. sqlglot maintains the same mapping as its whole
    purpose, so the tables are checked against something rather than against
    nothing.

    Disagreement here does not automatically mean Varda is wrong. It means
    one of the two moved, and that a person has to look.
    """
    dialect = gen_sql.DIALECTS[name]
    for rng, base in gen_sql.TYPES.items():
        ours = dialect.type_of(rng)
        assert ours is not None
        theirs = _sqlglot_type(base, SQLGLOT_NAMES[name])
        assert TYPE_ALIASES.get(ours, ours) == TYPE_ALIASES.get(
            theirs, theirs
        ), f"{name}: {rng} is {ours} here and {theirs} in sqlglot"


@pytest.mark.parametrize("name", sorted(gen_sql.DIALECTS))
def test_a_schema_name_with_a_quote_in_it_still_parses(name: str) -> None:
    """`quoted` settled identifiers and nothing settled string literals.

    T-SQL cannot guard `CREATE SCHEMA` with an `IF`, so it tests
    `SCHEMA_ID('...')` and runs the DDL through `EXEC('...')` — two string
    literals holding a name that arrives from `--schema` unexamined. An
    apostrophe in it emitted DDL no database would parse, and only under the
    one dialect this suite cannot execute.
    """
    model = load(RETAIL)
    ddl = generate_sql(model, schema="ma'rt", dialect_name=name)
    statement = ddl.splitlines()[4]
    assert "ma'rt" in ddl
    sqlglot.parse(statement, read=SQLGLOT_NAMES[name])


def test_the_schema_statement_escapes_both_of_its_layers() -> None:
    """The T-SQL form quotes the name twice over, at two different depths."""
    model = load(RETAIL)
    ddl = generate_sql(model, schema="ma'rt", dialect_name="sqlserver")
    assert "SCHEMA_ID('ma''rt')" in ddl
    assert """EXEC('CREATE SCHEMA "ma''rt"')""" in ddl


def test_the_default_dialect_is_postgres() -> None:
    """The base table is PostgreSQL's, and says so.

    Naming it is the substance of this change rather than a label on it: the
    output was called dialect-neutral while emitting `BOOLEAN`, which SQL
    Server does not have, and `TIMESTAMP`, which SQL Server has and means
    something else by.
    """
    assert gen_sql.DEFAULT_DIALECT == "postgres"
    assert gen_sql.DIALECTS["postgres"].types == {}


def test_the_context_default_matches_the_generator_default() -> None:
    """Two copies of one string, and the reason for them is good.

    `Options.dialect` is a name rather than a table so that `ext.py` — the
    only module a third party imports — stays free of SQL. That is worth
    keeping, and it leaves the default written down twice. `ONE_IDENTITY`
    exists on the argument that two copies of a threshold drift, and the
    version is single-sourced on the same one; this is the copy that was
    left ungated.
    """
    assert Options().dialect == gen_sql.DEFAULT_DIALECT
    assert Context(model=load(RETAIL)).options == Options()


def test_an_unknown_dialect_names_the_known_ones() -> None:
    with pytest.raises(gen_sql.GenerationError) as caught:
        gen_sql.dialect("orcale")
    assert "sqlserver" in str(caught.value)


def test_sqlserver_fixes_the_versioning_columns(
    tmp_path: pathlib.Path,
) -> None:
    """The bug that motivates the whole dialect.

    `TIMESTAMP` is a synonym for `rowversion` in T-SQL — an incrementing
    counter with no date in it. Emitted for `valid_from`, it produces a
    type-2 dimension whose version period cannot hold a version period,
    on a table every V5xx rule has just certified.
    """
    table = versioned(vs=_col("VERSION_START"))
    table["attributes"]["d_id"]["annotations"]["varda:max_length"] = 20
    model = build(tmp_path, {"DimThing": table})
    assert '"vs" TIMESTAMP' in generate_sql(model)
    tsql = generate_sql(model, dialect_name="sqlserver")
    assert '"vs" DATETIME2' in tsql
    assert "TIMESTAMP" not in tsql


def test_sqlserver_creates_its_schema_its_own_way(
    tmp_path: pathlib.Path,
) -> None:
    """`CREATE SCHEMA` must lead its batch, so it cannot be guarded by IF."""
    table = dimension()
    table["attributes"]["d_id"]["annotations"]["varda:max_length"] = 20
    model = build(tmp_path, {"DimThing": table})
    tsql = generate_sql(model, dialect_name="sqlserver")
    assert "IF SCHEMA_ID('mart') IS NULL EXEC(" in tsql
    assert "CREATE SCHEMA IF NOT EXISTS" not in tsql


def test_sqlserver_refuses_a_string_with_no_width(
    tmp_path: pathlib.Path,
) -> None:
    """A bare `VARCHAR` is a `VARCHAR(1)` there, and truncates in silence.

    Refused rather than widened to `VARCHAR(MAX)`, which cannot be a key
    column: a natural key emitted that way takes the whole file down at the
    UNIQUE constraint, having looked fine.
    """
    model = build(tmp_path, {"DimThing": dimension()})
    generate_sql(model)  # fine on postgres
    with pytest.raises(gen_sql.GenerationError) as caught:
        generate_sql(model, dialect_name="sqlserver")
    assert "varda:max_length" in str(caught.value)


def test_a_width_satisfies_sqlserver(tmp_path: pathlib.Path) -> None:
    table = dimension()
    table["attributes"]["d_id"]["annotations"]["varda:max_length"] = 20
    model = build(tmp_path, {"DimThing": table})
    assert '"d_id" VARCHAR(20)' in generate_sql(model, dialect_name="sqlserver")


def test_the_header_names_the_dialect(tmp_path: pathlib.Path) -> None:
    """A file written for one engine has to say which one.

    Every other line of the output is the same across three of the four
    dialects, so without this a `sqlserver` file and a `postgres` file are
    indistinguishable until one of them fails to run.
    """
    model = build(tmp_path, {"DimThing": dimension()})
    assert "-- Dialect: postgres" in generate_sql(model)
    assert "-- Dialect: duckdb" in generate_sql(model, dialect_name="duckdb")


# ---------------------------------------------------------------------------
# Types — what a column says it holds
# ---------------------------------------------------------------------------


# --- uuid --------------------------------------------------------------------


def _uuid_key(tmp_path: pathlib.Path) -> Model:
    """Build a dimension whose natural key is a UUID, importing the profile."""
    table = dimension()
    table["attributes"]["d_id"] = {
        "range": "uuid",
        "annotations": {"varda:role": "NATURAL_KEY"},
    }
    return build(tmp_path, {"DimThing": table}, imports=["varda"])


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("postgres", "UUID"),
        ("duckdb", "UUID"),
        ("snowflake", "UUID"),
        ("sqlserver", "UNIQUEIDENTIFIER"),
    ],
)
def test_uuid_emits_the_engines_own_type(
    tmp_path: pathlib.Path, name: str, expected: str
) -> None:
    model = _uuid_key(tmp_path)
    assert f'"d_id" {expected}' in generate_sql(model, dialect_name=name)


def test_a_uuid_column_executes(tmp_path: pathlib.Path) -> None:
    """DuckDB has the type, so the round trip is checkable rather than read."""
    model = _uuid_key(tmp_path)
    conn = duckdb.connect()
    conn.execute(generate_sql(model, dialect_name="duckdb"))
    value = "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"
    conn.execute("INSERT INTO mart.dim_thing VALUES (?, 1)", [value])
    kept = conn.execute(
        "SELECT typeof(d_id), CAST(d_id AS VARCHAR) FROM mart.dim_thing"
    ).fetchone()
    assert kept == ("UUID", value)


def test_uuid_is_the_profiles_and_not_the_generators(
    tmp_path: pathlib.Path,
) -> None:
    """A range naming nothing is not a LinkML schema any more.

    Mapping `uuid` by name inside the generator would have worked and would
    have made every model using it unreadable to every other LinkML tool.
    Declaring it in the profile keeps the premise: a Varda model is an
    ordinary LinkML schema.
    """
    model = _uuid_key(tmp_path)
    assert "uuid" in model.declared_types
    column = next(
        c for t in model.tables for c in t.columns if c.range == "uuid"
    )
    assert column.type_chain == ("uuid", "string")
    assert "V804" not in codes(model)


def test_uuid_without_the_import_is_reported(tmp_path: pathlib.Path) -> None:
    """And reported by `check`, not by a crash three commands later."""
    table = dimension()
    table["attributes"]["d_id"] = {
        "range": "uuid",
        "annotations": {"varda:role": "NATURAL_KEY"},
    }
    model = build(tmp_path, {"DimThing": table})
    found = [f for f in findings(model) if f.code == "V804"]
    assert len(found) == 1
    assert "imports: - varda" in found[0].message


# --- V804 — a range that names nothing ---------------------------------------


def test_v804_a_range_naming_nothing(tmp_path: pathlib.Path) -> None:
    """The failure this closes: clean check, then a GenerationError."""
    table = dimension()
    table["attributes"]["d_id"]["range"] = "intger"
    model = build(tmp_path, {"DimThing": table})
    assert "V804" in codes(model)
    with pytest.raises(GenerationError):
        generate_sql(model)


def test_v804_a_range_naming_a_class(tmp_path: pathlib.Path) -> None:
    table = dimension()
    table["attributes"]["d_id"]["range"] = "DimOther"
    model = build(tmp_path, {"DimThing": table, "DimOther": dimension()})
    found = [f for f in findings(model) if f.code == "V804"]
    assert len(found) == 1
    assert "names a class" in found[0].message


def test_v804_leaves_the_examples_alone() -> None:
    """Every range a shipped model uses resolves."""
    for path in (RETAIL, SNOWFLAKE):
        model = load(path)
        assert "V804" not in codes(model)


# --- types the schema declares for itself ------------------------------------


def _declared_type(tmp_path: pathlib.Path, **facets: Any) -> Model:
    """Build a model whose measure is ranged on a type the schema declares."""
    fact = {
        "annotations": {
            "varda:role": "FACT",
            "varda:fact_type": "TRANSACTION",
            "varda:grain": "d_key",
            "varda:grain_statement": "one row per thing measured once",
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            },
            "amount": {
                "range": "money",
                "unit": {"symbol": "EUR"},
                "annotations": {
                    "varda:role": "MEASURE",
                    "varda:additivity": "ADDITIVE",
                    **{f"varda:{k}": v for k, v in facets.items()},
                },
            },
        },
    }
    schema = {
        "id": "https://example.org/t",
        "name": "t",
        "prefixes": {
            "linkml": "https://w3id.org/linkml/",
            "varda": "https://w3id.org/varda/",
        },
        "default_prefix": "t",
        "default_range": "string",
        "imports": ["linkml:types"],
        "types": {"money": {"typeof": "decimal"}},
        "classes": {"DimThing": dimension(), "FctThing": fact},
    }
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(schema), encoding="utf-8")
    return load(path)


def test_a_declared_type_generates(tmp_path: pathlib.Path) -> None:
    """Clean check and then a GenerationError is the worst pair of answers.

    V804 closed the case where a range names nothing. A range naming a type
    the schema declares reached the same place by a different road: LinkML
    resolves it, `varda check --strict` reported nothing, and the generator
    refused. The first answer is the one people trust.
    """
    model = _declared_type(tmp_path, precision=12, scale=2)
    assert not codes(model)
    assert '"amount" NUMERIC(12, 2)' in generate_sql(model)


def test_a_declared_type_carries_facets(tmp_path: pathlib.Path) -> None:
    """Legality is asked of the chain, so `money` takes a precision."""
    model = _declared_type(tmp_path, precision=12, scale=2)
    column = model.facts[0].column("amount")
    assert column is not None
    assert column.type_chain == ("money", "decimal")
    assert (column.precision, column.scale) == (12, 2)


def test_a_declared_type_is_warned_about_like_any_decimal(
    tmp_path: pathlib.Path,
) -> None:
    """The other half of the same failure.

    Asking only the range dropped the facet *and* kept V707 quiet, so a
    measure on a declared decimal type went unwidened and unwarned at once.
    """
    assert "V707" in codes(_declared_type(tmp_path))


def test_the_type_chain_is_walked_nearest_first(
    tmp_path: pathlib.Path,
) -> None:
    """What keeps `uuid` a UUID rather than a 36-character string.

    It is declared `typeof: string`, so a chain resolved the other way
    around would find VARCHAR and hand back a column that sorts and compares
    as text.
    """
    model = _uuid_key(tmp_path)
    column = model.dimensions[0].column("d_id")
    assert column is not None
    assert column.type_chain == ("uuid", "string")
    assert '"d_id" UUID' in generate_sql(model)


def test_a_range_naming_nothing_still_raises(tmp_path: pathlib.Path) -> None:
    """The chain resolves what it can and never invents the rest."""
    table = dimension()
    table["attributes"]["d_id"]["range"] = "intger"
    model = build(tmp_path, {"DimThing": table})
    column = model.dimensions[0].column("d_id")
    assert column is not None
    assert column.type_chain == ("intger",)
    with pytest.raises(GenerationError, match="tried intger"):
        generate_sql(model)


# --- type facets -------------------------------------------------------------


def _sized(**facets: Any) -> dict[str, Any]:
    """Build a dimension carrying one extra column with the given facets."""
    table = dimension()
    rng = facets.pop("range", "string")
    table["attributes"]["sized"] = {
        "range": rng,
        "annotations": {
            "varda:role": "ATTRIBUTE",
            **{f"varda:{k}": v for k, v in facets.items()},
        },
    }
    return table


def _decimal_measure(**facets: Any) -> dict[str, Any]:
    """Build a fact whose one measure carries the given facets."""
    fct = _fact(
        **{
            "varda:grain": ["d_key", "ticket"],
            "varda:grain_statement": "one row per thing per ticket",
        }
    )
    fct["attributes"]["amount"]["annotations"].update(
        {f"varda:{k}": v for k, v in facets.items()}
    )
    return fct


def test_a_length_reaches_the_ddl(tmp_path: pathlib.Path) -> None:
    model = build(tmp_path, {"DimThing": _sized(max_length=80)})
    assert '"sized" VARCHAR(80)' in generate_sql(model)
    assert codes(model) == set()


def test_precision_and_scale_reach_the_ddl(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path,
        {
            "FctX": _decimal_measure(precision=18, scale=2),
            "DimThing": dimension(),
        },
    )
    assert '"amount" NUMERIC(18, 2)' in generate_sql(model)
    assert not {"V707", "V803"} & codes(model)


def test_an_undeclared_column_is_unchanged(tmp_path: pathlib.Path) -> None:
    """A model that declares no facet emits what it emitted before.

    The facets are additive or they are a silent migration: every model
    written against an earlier version would otherwise generate different
    DDL on upgrade.
    """
    model = build(tmp_path, {"DimThing": _sized()})
    assert '"sized" VARCHAR,' in generate_sql(model)


def test_scale_survives_a_round_trip(tmp_path: pathlib.Path) -> None:
    """A declared scale keeps digits that a bare NUMERIC drops.

    DuckDB reads a bare `NUMERIC` as `DECIMAL(18, 3)`, so an undeclared unit
    price of 0.123456 is stored as 0.123 and nothing reports it. That is the
    failure the facets exist for, so it is pinned against a real engine
    rather than asserted against the string of the DDL.
    """
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    declared = build(
        tmp_path / "a",
        {
            "FctX": _decimal_measure(precision=18, scale=6),
            "DimThing": dimension(),
        },
    )
    bare = build(
        tmp_path / "b", {"FctX": _decimal_measure(), "DimThing": dimension()}
    )

    kept = []
    for model in (declared, bare):
        conn = duckdb.connect()
        conn.execute(generate_sql(model))
        conn.execute("INSERT INTO mart.dim_thing VALUES ('x', 1)")
        conn.execute("INSERT INTO mart.fct_x VALUES (0.123456, 1, 't')")
        kept.append(conn.execute("SELECT amount FROM mart.fct_x").fetchone())

    assert kept[0] == (decimal.Decimal("0.123456"),)
    assert kept[1] == (decimal.Decimal("0.123"),)


def test_v803_a_facet_on_a_range_it_cannot_parameterize(
    tmp_path: pathlib.Path,
) -> None:
    model = build(tmp_path, {"DimThing": _sized(range="date", max_length=10)})
    found = [f for f in findings(model) if f.code == "V803"]
    assert len(found) == 1
    assert "parameterizes nothing" in found[0].message
    assert "string" in found[0].message


def test_v803_a_width_that_is_not_a_number(tmp_path: pathlib.Path) -> None:
    model = build(tmp_path, {"DimThing": _sized(max_length="eighty")})
    assert "V803" in codes(model)


@pytest.mark.parametrize("width", [0, -1])
def test_v803_a_width_of_nothing(tmp_path: pathlib.Path, width: int) -> None:
    """Zero is the interesting one: `VARCHAR(0)` parses and holds nothing."""
    model = build(tmp_path, {"DimThing": _sized(max_length=width)})
    assert "V803" in codes(model)


def test_v803_a_scale_with_no_precision(tmp_path: pathlib.Path) -> None:
    """There is no `NUMERIC(, 2)`, so the half that is there is dropped."""
    model = build(
        tmp_path,
        {"FctX": _decimal_measure(scale=2), "DimThing": dimension()},
    )
    found = [f for f in findings(model) if f.code == "V803"]
    assert len(found) == 1
    assert "no varda:precision" in found[0].message
    assert '"amount" NUMERIC,' in generate_sql(model)


def test_v803_a_scale_larger_than_its_precision(
    tmp_path: pathlib.Path,
) -> None:
    """No database accepts it, so `--force` must not emit it either."""
    model = build(
        tmp_path,
        {
            "FctX": _decimal_measure(precision=4, scale=9),
            "DimThing": dimension(),
        },
    )
    assert "V803" in codes(model)
    sql = generate_sql(model)
    assert '"amount" NUMERIC(4)' in sql
    duckdb.connect().execute(sql)


def test_a_scale_of_zero_is_a_declaration(tmp_path: pathlib.Path) -> None:
    """`NUMERIC(18, 0)` is a whole number stored as a decimal, not a mistake.

    Zero is the one facet value that is legal at its floor, which is why the
    minimum is per facet rather than one shared "positive".
    """
    model = build(
        tmp_path,
        {
            "FctX": _decimal_measure(precision=18, scale=0),
            "DimThing": dimension(),
        },
    )
    assert "V803" not in codes(model)
    assert '"amount" NUMERIC(18, 0)' in generate_sql(model)


def test_v707_a_decimal_measure_saying_nothing(tmp_path: pathlib.Path) -> None:
    model = build(
        tmp_path, {"FctX": _decimal_measure(), "DimThing": dimension()}
    )
    found = [f for f in findings(model) if f.code == "V707"]
    assert len(found) == 1
    assert found[0].severity == "warning"


def test_v707_leaves_strings_alone(tmp_path: pathlib.Path) -> None:
    """Warning on every undeclared string would fire a dozen times a model.

    A rule that noisy gets exempted, and takes the decimal case with it.
    """
    model = build(tmp_path, {"DimThing": _sized()})
    assert "V707" not in codes(model)


def test_v707_leaves_a_float_measure_alone(tmp_path: pathlib.Path) -> None:
    """A float has no exact precision to declare; that is what a float is."""
    fct = _decimal_measure()
    fct["attributes"]["amount"]["range"] = "float"
    model = build(tmp_path, {"FctX": fct, "DimThing": dimension()})
    assert "V707" not in codes(model)


def test_v126_hierarchy_on_a_fact(tmp_path: pathlib.Path) -> None:
    fct = _fact(
        **{
            "varda:grain": ["d_key"],
            "varda:grain_statement": "one row per thing",
            "varda:hierarchies": [{"name": "nope", "levels": ["d_key", "m"]}],
        }
    )
    model = build(tmp_path, {"FctX": fct, "DimThing": dimension()})
    assert "V606" in codes(model)


def test_a_malformed_hierarchy_does_not_raise(tmp_path: pathlib.Path) -> None:
    """A property access is the wrong place to fail on an unchecked model."""
    table = dimension()
    table["annotations"]["varda:hierarchies"] = ["not a mapping"]
    model = build(tmp_path, {"DimThing": table})
    found = model.table("DimThing")
    assert found is not None
    assert found.hierarchies == ()


def test_generated_docs_render_drill_paths(tmp_path: pathlib.Path) -> None:
    """The path is rendered coarsest-first, the way a reader drills it."""
    model = build(tmp_path, {"DimThing": _geo("country", "region", "city")})
    page = generate_docs(model)
    assert "**Drill path** (geography): `country` → `region` → `city`" in page


def test_generated_docs_keep_a_description_inside_its_cell(
    tmp_path: pathlib.Path,
) -> None:
    """A column row is one line split on pipes, and prose holds both.

    `a | b` in a description rendered as a row of five cells under a header
    of four, and a literal block's line break ended the row half way.
    """
    table = dimension()
    table["attributes"]["d_id"]["description"] = "either a | b\nor c"
    page = generate_docs(build(tmp_path, {"DimThing": table}))
    row = next(ln for ln in page.splitlines() if ln.startswith("| `d_id`"))
    assert row.endswith("either a \\| b or c |")
    assert row.replace("\\|", "").count("|") == 5


def test_generated_docs_say_what_makes_a_level_unique(
    tmp_path: pathlib.Path,
) -> None:
    """A drill path is a list of names, and a name is not an identity.

    `concepts.md` makes this argument and the generated page never showed
    it: `city` holds "Springfield" for cities in three states. The model
    computed the answer on `Level.identity` and nothing read it.
    """
    model = build(tmp_path, {"DimThing": _geo("country", "region", "city")})
    page = generate_docs(model)
    assert (
        "**Unique within the path:** one member is "
        "`country`, `region`, `city` together" in page
    )


def test_the_identity_note_names_a_declared_key() -> None:
    """The whole tuple, not the finest key plus what qualifies it.

    A level may be named by one column and identified by another —
    `product_name` keyed on `gtin` — and the identity then holds `gtin`,
    which the path above it never mentions. Rendering the tuple states the
    answer without putting a stray column in a sentence about the path.
    """
    model = load(SNOWFLAKE)
    page = generate_docs(model)
    assert "one member is `brand`, `gtin` together" in page


def test_no_identity_note_when_a_level_identifies_itself(
    tmp_path: pathlib.Path,
) -> None:
    """A one-level identity has nothing to qualify, so nothing is said."""
    table = dimension()
    table["attributes"]["only"] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    model = build(tmp_path, {"DimThing": table})
    assert "Unique within the path" not in generate_docs(model)


def test_one_discriminator_not_both(tmp_path: pathlib.Path) -> None:
    """Declaring both a start and a counter must not weaken the constraint.

    `UNIQUE (nk, start, number)` permits two rows sharing a natural key and a
    start that differ only in their counter — strictly weaker than either
    column alone. More metadata must not buy a worse guarantee.
    """
    model = build(
        tmp_path,
        {
            "DimThing": versioned(
                vs=_col("VERSION_START"), vn=_col("VERSION_NUMBER", "integer")
            )
        },
    )
    sql = generate_sql(model)
    assert 'UNIQUE ("d_id", "vs")' in sql
    assert 'UNIQUE ("d_id", "vs", "vn")' not in sql


# ---------------------------------------------------------------------------
# Constraints — how much the database is asked to police
# ---------------------------------------------------------------------------


# --- the levels --------------------------------------------------------------


def _star(tmp_path: pathlib.Path) -> Model:
    """Build a dimension and a fact referencing it, with a compound grain."""
    fact = {
        "annotations": {
            "varda:role": "FACT",
            "varda:grain": ["d_key", "line_no"],
            "varda:grain_statement": "one row per thing per line",
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            },
            "line_no": {
                "range": "integer",
                "required": True,
                "annotations": {"varda:role": "DEGENERATE_DIMENSION"},
            },
            "amount": {
                "range": "integer",
                "annotations": {
                    "varda:role": "MEASURE",
                    "varda:additivity": "ADDITIVE",
                },
            },
        },
    }
    return build(tmp_path, {"DimThing": dimension(), "FctThing": fact})


def test_enforced_is_the_default_and_the_header_says_so(
    tmp_path: pathlib.Path,
) -> None:
    """The level is named on every level, not only the unusual ones.

    A header that says which mode produced the file only when the mode is
    surprising is one a reader cannot trust when it is silent.
    """
    sql = generate_sql(_star(tmp_path))
    assert "-- Constraints: enforced" in sql
    assert "PRIMARY KEY" in sql
    assert 'UNIQUE ("d_key", "line_no")' in sql
    assert 'FOREIGN KEY ("d_key")' in sql


def test_asserted_keeps_the_primary_key_and_drops_the_rest(
    tmp_path: pathlib.Path,
) -> None:
    """The cheap claim stays; the two that dominate a load go.

    The primary key is a fraction of the cost, it is the identity of a row
    rather than a claim about it, and every foreign key needs it to exist.
    """
    sql = generate_sql(_star(tmp_path), "mart", "duckdb", "asserted")
    assert '"d_key" INTEGER PRIMARY KEY' in sql
    assert "UNIQUE (" not in sql.split("-- Not enforced")[0]
    assert "FOREIGN KEY" not in sql.split("-- Not enforced")[0]


def test_asserted_records_what_the_loader_is_trusted_to_hold(
    tmp_path: pathlib.Path,
) -> None:
    """A claim that vanishes without a word is one nobody knows is made."""
    sql = generate_sql(_star(tmp_path), "mart", "duckdb", "asserted")
    assert "-- Not enforced here. The loader is trusted to hold:" in sql
    assert '--   UNIQUE ("d_key", "line_no")' in sql
    assert '--   FOREIGN KEY ("d_key")' in sql


def test_asserted_marks_rather_than_drops_where_it_can_be_said(
    tmp_path: pathlib.Path,
) -> None:
    """Snowflake keeps every constraint and marks it trusted.

    `RELY` is the difference between a key the optimizer records and one it
    will eliminate a join against, so dropping the constraint there would
    cost query performance to buy load performance the engine never charged
    for in the first place.
    """
    sql = generate_sql(_star(tmp_path), "mart", "snowflake", "asserted")
    assert '"d_key" INTEGER PRIMARY KEY RELY' in sql
    assert 'UNIQUE ("d_key", "line_no") RELY' in sql
    assert '("d_key") RELY' in sql
    assert "-- Not enforced here" not in sql


def test_none_leaves_bare_tables(tmp_path: pathlib.Path) -> None:
    """Nothing table-level, and no comment either — `none` means bare."""
    sql = generate_sql(_star(tmp_path), "mart", "duckdb", "none")
    for absent in ("PRIMARY KEY", "UNIQUE (", "FOREIGN KEY", "-- Not enforced"):
        assert absent not in sql


def test_a_surrogate_key_keeps_not_null_when_it_loses_its_key(
    tmp_path: pathlib.Path,
) -> None:
    """Half of what a primary key says is free, so that half stays.

    A key column that quietly starts accepting nulls changes what every
    join against it means, and costs nothing to forbid.
    """
    sql = generate_sql(_star(tmp_path), "mart", "duckdb", "none")
    assert '"d_key" INTEGER NOT NULL' in sql


def test_not_null_survives_every_level(tmp_path: pathlib.Path) -> None:
    """`NOT NULL` is what a column is, not a claim about its rows.

    It does not register on a load, and a column that quietly starts
    accepting nulls changes what every query against it means.
    """
    for level in gen_sql.LEVELS:
        sql = generate_sql(_star(tmp_path), "mart", "duckdb", level)
        assert '"line_no" INTEGER NOT NULL' in sql, level


def test_an_unknown_level_raises_naming_the_ones_there_are() -> None:
    """The same treatment an unknown dialect gets."""
    with pytest.raises(GenerationError, match="enforced, asserted, none"):
        gen_sql.enforcement("relaxed", gen_sql.dialect("duckdb"))


def test_every_level_executes_and_the_catalog_shrinks(
    tmp_path: pathlib.Path,
) -> None:
    """The form the database sees, rather than of the DDL."""
    model = _star(tmp_path)
    found = []
    for level in gen_sql.LEVELS:
        con = duckdb.connect()
        con.execute(generate_sql(model, "mart", "duckdb", level))
        row = con.execute(
            "select count(*) from duckdb_constraints() "
            "where constraint_type in ('PRIMARY KEY', 'UNIQUE', 'FOREIGN KEY')"
        ).fetchone()
        assert row is not None
        found.append(row[0])
    assert found[0] > found[1] > found[2]
    assert found[2] == 0


def test_the_emission_order_does_not_move_with_the_level() -> None:
    """Turning enforcement off must not reshuffle the file.

    The dependency ordering runs whether or not foreign keys are emitted, so
    that a level change produces a diff about constraints and nothing else.
    """
    model = load(SNOWFLAKE)
    orders = [
        [
            line
            for line in generate_sql(
                model, "mart", "duckdb", level
            ).splitlines()
            if line.startswith("CREATE TABLE")
        ]
        for level in gen_sql.LEVELS
    ]
    assert orders[0] == orders[1] == orders[2]


def test_a_cycle_only_blocks_while_references_are_emitted(
    tmp_path: pathlib.Path,
) -> None:
    """Two dimensions pointing at each other are legal and unorderable.

    V404 permits the pair, and with the foreign keys inline no CREATE TABLE
    order satisfies them — so `enforced` refuses. Under the weaker levels
    the file declares no references, nothing in it depends on the order, and
    the same model generates.
    """
    left, right = dimension(), dimension()
    left["attributes"]["r_key"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": "DimRight",
        },
    }
    right["attributes"]["l_key"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": "DimLeft",
        },
    }
    model = build(tmp_path, {"DimLeft": left, "DimRight": right})
    with pytest.raises(GenerationError, match="DimLeft, DimRight"):
        generate_sql(model)
    for level in ("asserted", "none"):
        sql = generate_sql(model, "mart", "duckdb", level)
        assert sql.count("CREATE TABLE") == 2
        duckdb.connect().execute(sql)


def test_the_level_reaches_the_generator_from_the_flag(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The flag, the context field and the generator, end to end."""
    model_path = tmp_path / "m.yaml"
    _star(tmp_path)
    model_path.write_text(
        (tmp_path / "t.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    code = cli.main(
        [
            "generate",
            str(model_path),
            "--out",
            str(out),
            "--constraints",
            "none",
        ]
    )
    capsys.readouterr()
    assert code == 0
    written = (out / "sql" / "mart.sql").read_text(encoding="utf-8")
    assert "-- Constraints: none" in written
    assert "FOREIGN KEY" not in written


def test_a_generator_given_no_options_still_sees_a_level(
    tmp_path: pathlib.Path,
) -> None:
    """`Options` is defaulted, so a generator never meets a missing level."""
    ctx = Context(model=_star(tmp_path))
    assert ctx.options.constraints == gen_sql.DEFAULT_LEVEL


# --- the assertions the weaker levels move the claims into --------------------


def _seeded(model: Model) -> duckdb.DuckDBPyConnection:
    """Load a star with one duplicate key and one orphan reference."""
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    con.execute(
        'INSERT INTO "mart"."dim_thing" ("d_key", "d_id") '
        "VALUES (1, 'A'), (1, 'A')"
    )
    con.execute(
        'INSERT INTO "mart"."fct_thing" ("d_key", "line_no", "amount") '
        "VALUES (99, 1, 5)"
    )
    return con


def _fired(con: duckdb.DuckDBPyConnection, sql: str) -> list[str]:
    """Run every assertion and name the ones that found something."""
    out = []
    for block in sql.split("\n\n"):
        if "SELECT" not in block:
            continue
        label = block.splitlines()[0]
        query = block[block.index("SELECT") :].rstrip().rstrip(";")
        rows = con.execute(query).fetchall()
        if rows and any(row[-1] for row in rows):
            out.append(label)
    return out


def test_the_assertions_find_what_the_constraints_would_have(
    tmp_path: pathlib.Path,
) -> None:
    """The duplicate and the orphan, against a database that enforced neither.

    This is the whole claim of the file: the same failures, caught once per
    load instead of once per row.
    """
    model = _star(tmp_path)
    fired = _fired(_seeded(model), generate_assertions(model))
    assert fired == [
        '-- dim_thing: PRIMARY KEY ("d_key")',
        '-- dim_thing: UNIQUE ("d_id")',
        "-- fct_thing.d_key -> dim_thing.d_key",
    ]


def test_the_assertions_are_quiet_on_data_that_holds(
    tmp_path: pathlib.Path,
) -> None:
    """No false positives, which is what decides whether they get run."""
    model = _star(tmp_path)
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    con.execute(
        'INSERT INTO "mart"."dim_thing" ("d_key", "d_id") '
        "VALUES (1, 'A'), (2, 'B')"
    )
    con.execute(
        'INSERT INTO "mart"."fct_thing" ("d_key", "line_no", "amount") '
        "VALUES (1, 1, 5)"
    )
    assert _fired(con, generate_assertions(model)) == []


def test_the_assertions_read_nulls_the_way_the_constraint_does(
    tmp_path: pathlib.Path,
) -> None:
    """SQL admits both, so an assertion standing in for it must too.

    A `UNIQUE` key holding a null is not a duplicate and a null foreign key
    is not an orphan. An assertion stricter than the constraint it replaces
    reports rows the database would have taken, and a check that cries wolf
    is one people switch off.
    """
    # Purpose-built: the star above requires its keys, and a required
    # column cannot show what happens to a null one.
    nullable = dimension()
    nullable["attributes"]["d_id"] = {
        "annotations": {"varda:role": "NATURAL_KEY"}
    }
    fact = {
        "annotations": {
            "varda:role": "FACT",
            "varda:grain": ["d_key", "line_no"],
            "varda:grain_statement": "one row per thing per line",
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            },
            "line_no": {
                "range": "integer",
                "annotations": {"varda:role": "DEGENERATE_DIMENSION"},
            },
        },
    }
    model = build(tmp_path, {"DimThing": nullable, "FctThing": fact})
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    con.execute(
        'INSERT INTO "mart"."dim_thing" ("d_key", "d_id") '
        "VALUES (1, NULL), (2, NULL)"
    )
    con.execute(
        'INSERT INTO "mart"."fct_thing" ("d_key", "line_no") VALUES (NULL, 1)'
    )
    assert _fired(con, generate_assertions(model)) == []


def test_the_assertions_state_the_ddl_claims_and_no_others() -> None:
    """One claim, computed once.

    The DDL renders each unique claim as a constraint and the assertions
    render each as a query; both read `Table.unique_claims`, so the two
    files cannot come to disagree about what the model said.
    """
    model = load(RETAIL)
    in_ddl = generate_sql(model).count("UNIQUE (")
    in_assertions = generate_assertions(model).count(": UNIQUE (")
    assert in_ddl == in_assertions > 0


def test_the_assertions_parse_everywhere_including_the_absent_dialects() -> (
    None
):
    """Plain SQL is the point: a lakehouse gets the check it cannot enforce.

    `bigquery` and `oracle` have no Varda dialect and cannot be sent DDL at
    all, and this file still runs against both. That is the gap it closes.
    """
    blocks = [
        block[block.index("SELECT") :]
        for block in generate_assertions(load(RETAIL)).split("\n\n")
        if "SELECT" in block
    ]
    assert blocks
    for read in (
        "postgres",
        "duckdb",
        "snowflake",
        "tsql",
        "bigquery",
        "oracle",
        "databricks",
    ):
        for block in blocks:
            sqlglot.parse_one(block, read=read)


def test_a_self_reference_joins_two_distinct_names(
    tmp_path: pathlib.Path,
) -> None:
    """A reporting line joins a table to itself, so one alias will not do."""
    employee = dimension()
    employee["attributes"]["manager_key"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": "DimEmployee",
        },
    }
    sql = generate_assertions(build(tmp_path, {"DimEmployee": employee}))
    assert 'FROM "mart"."dim_employee" AS "src"' in sql
    assert 'LEFT JOIN "mart"."dim_employee" AS "tgt"' in sql
    duckdb.connect().execute(
        'CREATE SCHEMA mart; CREATE TABLE "mart"."dim_employee" '
        '("d_key" INTEGER, "d_id" VARCHAR, "manager_key" INTEGER);'
        + sql[sql.index("SELECT") :]
    )


def test_the_assertions_say_so_when_a_model_claims_nothing(
    tmp_path: pathlib.Path,
) -> None:
    """An empty file reads as a generator that failed quietly."""
    bare = {
        "annotations": {"varda:role": "DIMENSION", "varda:scd": "TYPE_1"},
        "attributes": {"note": {"annotations": {"varda:role": "ATTRIBUTE"}}},
    }
    sql = generate_assertions(build(tmp_path, {"DimBare": bare}))
    assert "no claim that a database enforces" in sql


# --- the expectations: what the model claims that no constraint can ---------


def _customers(rows: str) -> duckdb.DuckDBPyConnection:
    """Build the retail mart and load ``rows`` into its type-2 customers.

    Each customer's durable key is numbered from its `customer_id`, so the
    two identities agree and every history claim holds or breaks for both.
    """
    con = duckdb.connect()
    con.execute(generate_sql(load(RETAIL), "mart", "duckdb", "none"))
    # The rows are this file's own literals, not input from anywhere.
    con.execute(
        'INSERT INTO "mart"."dim_customer" ("customer_key", "customer_id", '  # noqa: S608
        '"valid_from", "valid_to", "is_current", "customer_durable_key") '
        "SELECT *, dense_rank() OVER (ORDER BY v.id) "
        f"FROM (VALUES {rows}) AS v(k, id, f, t, cur)"
    )
    return con


#: Three customers, A to C, as UUIDs.
_A = "'00000000-0000-0000-0000-00000000000a'"
_B = "'00000000-0000-0000-0000-00000000000b'"
_C = "'00000000-0000-0000-0000-00000000000c'"


def test_the_expectations_find_a_broken_history() -> None:
    """Each way a type-2 history goes wrong, caught by the claim it breaks.

    A version in force for no instant, two versions in force at once, two
    current versions, and a current version something later supersedes.
    No constraint states any of them, and each follows from the versioning
    roles alone.
    """
    con = _customers(
        f"(1, {_A}, '2024-01-01', '2024-01-01', false), "
        f"(2, {_B}, '2024-01-01', '2024-06-01', false), "
        f"(3, {_B}, '2024-03-01', NULL, true), "
        f"(4, {_C}, '2024-01-01', '2024-02-01', true), "
        f"(5, {_C}, '2024-02-01', NULL, true)"
    )
    assert _fired(con, generate_expectations(load(RETAIL))) == [
        (
            "-- dim_customer: every version is in force for a while "
            '("valid_from" < "valid_to")'
        ),
        '-- dim_customer: versions of ("customer_id") do not overlap',
        '-- dim_customer: at most one version of ("customer_id") is current',
        '-- dim_customer: the current version of ("customer_id") is its latest',
        (
            '-- dim_customer: versions of ("customer_durable_key") do not '
            "overlap"
        ),
        (
            '-- dim_customer: at most one version of ("customer_durable_key") '
            "is current"
        ),
        (
            '-- dim_customer: the current version of ("customer_durable_key") '
            "is its latest"
        ),
    ]


def test_the_expectations_are_quiet_on_a_sound_history() -> None:
    """No false positives, which is what decides whether they get run.

    Versions meeting at a boundary do not overlap, because the period is
    open at its end. A customer with no current version is one the source
    deleted, which type 2 records rather than forbids.
    """
    con = _customers(
        f"(1, {_A}, '2024-01-01', '2024-03-01', false), "
        f"(2, {_A}, '2024-03-01', NULL, true), "
        f"(3, {_B}, '2024-01-01', '2024-02-01', false)"
    )
    assert _fired(con, generate_expectations(load(RETAIL))) == []


def test_a_level_reached_through_a_foreign_key_rolls_up_into_one_parent() -> (
    None
):
    """`region_key` names one region, so it can be in one country only.

    The foreign key is an identity that stands alone, unlike a plain
    level's column, and the dimension holding both keys is where a copy of
    the roll-up can contradict itself.
    """
    model = load(SNOWFLAKE)
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    con.execute(
        'INSERT INTO "mart"."dim_city" ("city_key", "city_code", '
        '"region_key", "country_key") VALUES '
        "(1, 'AMS', 7, 1), (2, 'RTM', 7, 1), (3, 'UTR', 8, 1)"
    )
    sql = generate_expectations(model)
    label = (
        "-- dim_city.geography: each region_key.region_name is in one "
        "country_key.country_name"
    )
    assert _fired(con, sql) == []
    con.execute(
        'INSERT INTO "mart"."dim_city" ("city_key", "city_code", '
        '"region_key", "country_key") VALUES (4, \'EIN\', 7, 2)'
    )
    assert _fired(con, sql) == [label]


def test_a_null_business_key_belongs_to_no_history() -> None:
    """Two current products with no barcode are not one product twice.

    A product sourced by supplier part has no `gtin`, and SQL's reading of
    a null — the one the unique keys use — makes it no barcode at all,
    rather than one barcode shared by every such product.
    """
    model = load(SNOWFLAKE)
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    con.execute(
        'INSERT INTO "mart"."dim_product" ("product_key", "gtin", '
        '"supplier_code", "supplier_part", "valid_from", "is_current") VALUES '
        "(1, NULL, 'S1', 'P1', '2024-01-01', true), "
        "(2, NULL, 'S1', 'P2', '2024-01-01', true)"
    )
    assert _fired(con, generate_expectations(model)) == []


def _calendar(tmp_path: pathlib.Path, scd: str = "TYPE_1") -> Model:
    """Build a dimension whose month is named by one column, keyed apart."""
    table = dimension(
        annotations={
            "varda:role": "DIMENSION",
            "varda:scd": scd,
            "varda:hierarchies": [
                {
                    "name": "calendar",
                    "levels": [
                        "year",
                        {"column": "month_name", "key": "year_month"},
                        "d_id",
                    ],
                }
            ],
        }
    )
    for name in ("year", "month_name", "year_month"):
        table["attributes"][name] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    return build(tmp_path, {"DimDay": table})


def test_a_declared_level_key_names_one_member(tmp_path: pathlib.Path) -> None:
    """Every day of one month says the same month name.

    The key says which member a row belongs to and the column what it is
    called, so one key with two names is two members the key cannot tell
    apart.
    """
    model = _calendar(tmp_path)
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    con.execute(
        'INSERT INTO "mart"."dim_day" ("d_key", "d_id", "year", '
        '"month_name", "year_month") VALUES '
        "(1, 'd1', '2024', 'January', '2024-01'), "
        "(2, 'd2', '2024', 'January', '2024-01'), "
        "(3, 'd3', '2025', 'January', '2025-01')"
    )
    sql = generate_expectations(model)
    assert _fired(con, sql) == []
    con.execute(
        'INSERT INTO "mart"."dim_day" ("d_key", "d_id", "year", '
        '"month_name", "year_month") VALUES '
        "(4, 'd4', '2024', 'Januari', '2024-01')"
    )
    assert _fired(con, sql) == [
        (
            '-- dim_day.calendar: each ("year", "year_month") is named one '
            '"month_name"'
        )
    ]


def test_what_identifies_only_under_a_parent_claims_nothing(
    tmp_path: pathlib.Path,
) -> None:
    """A plain level is not held to one parent, nor a type-2 hierarchy.

    `brand` under two categories is two brands under Varda's reading of a
    level, so a query reporting it would report a model's own semantics as
    a fault. A type-2 dimension's rows are versions, and a level moving is
    history. Unless a hierarchy is declared strict, which retail's date
    paths are.
    """

    def roll_ups(sql: str) -> list[str]:
        return [
            line
            for line in sql.splitlines()
            if line.startswith("-- ") and " is in one " in line
        ]

    retail = roll_ups(generate_expectations(load(RETAIL)))
    assert retail
    assert all(line.startswith("-- dim_date.") for line in retail)
    # Snowflake's only roll-up is a level reached through a foreign key.
    assert [
        line.split(":")[0]
        for line in roll_ups(generate_expectations(load(SNOWFLAKE)))
    ] == ["-- dim_city.geography"]
    assert not roll_ups(generate_expectations(_calendar(tmp_path, "TYPE_2")))


def test_every_business_key_of_a_type_2_dimension_is_checked() -> None:
    """Two sources identifying a product two ways give two histories.

    Each unique claim holding a versioning column, less that column, is one
    business key, so the barcode and the supplier part are checked apart.
    """
    model = load(SNOWFLAKE)
    product = model.table("DimProduct")
    assert product is not None
    keys = varda_claims.business_keys(product)
    assert [[c.name for c in key] for key in keys] == [
        ["gtin"],
        ["supplier_code", "supplier_part"],
    ]


def test_the_expectations_parse_everywhere_including_the_absent_dialects() -> (
    None
):
    """Plain SQL, as the assertions are, the flag cast included."""
    for example in (RETAIL, SNOWFLAKE):
        blocks = [
            block[block.index("SELECT") :]
            for block in generate_expectations(load(example)).split("\n\n")
            if "SELECT" in block
        ]
        assert blocks
        for read in (
            "postgres",
            "duckdb",
            "snowflake",
            "tsql",
            "bigquery",
            "oracle",
            "databricks",
        ):
            for block in blocks:
                sqlglot.parse_one(block, read=read)


def test_the_expectations_say_so_when_a_model_claims_nothing(
    tmp_path: pathlib.Path,
) -> None:
    sql = generate_expectations(build(tmp_path, {"DimThing": dimension()}))
    assert "no claim about its data that a constraint cannot" in sql


def test_the_expectations_are_a_file_apart_from_the_assertions() -> None:
    """`assertions.sql` returns nothing exactly when the constraints held.

    A history check there would return rows for data every constraint
    accepted, and the file would lose the meaning that makes it safe to
    wire into a pipeline.
    """
    model = load(RETAIL)
    assert "overlap" not in generate_assertions(model)
    assert "UNIQUE" not in generate_expectations(model)
    found = {g.name: g.artifacts for g in Registry.of().generators}
    assert found["assertions"] == ("sql/assertions.sql",)
    assert found["expectations"] == ("sql/expectations.sql",)


# --- claims: what an extension adds to the expectations ----------------------


def test_varda_reads_its_examples_as_claiming_these() -> None:
    """The expectations are a rendering of `claims.implied`, and nothing else.

    Moving the derivation out of the generator changed one byte of output:
    the count column of a dependency, which cannot know whether it counts
    parents or names.
    """
    retail = varda_claims.implied(load(RETAIL))
    assert [(type(c).__name__, str(c.subject)) for c in retail] == [
        ("PeriodNonEmpty", "DimCustomer"),
        # Once by `customer_id`, once by `customer_durable_key`: two
        # identities of one customer, each with a history of its own.
        *(
            (name, "DimCustomer")
            for name in (
                "PeriodsDisjoint",
                "AtMostOneFlagged",
                "FlaggedIsLatest",
            )
            * 2
        ),
        # Strict, so each level is in one parent as well as in some parent.
        *(("Requires", "DimDate.calendar"), ("Determines", "DimDate.calendar"))
        * 2,
        *(("Requires", "DimDate.fiscal"), ("Determines", "DimDate.fiscal")) * 2,
        ("Requires", "DimProduct.merchandise"),
        ("Requires", "DimProduct.merchandise"),
        # `geography` may skip a level, and says so.
    ]
    snowflake = varda_claims.implied(load(SNOWFLAKE))
    assert [(type(c).__name__, str(c.subject)) for c in snowflake] == [
        ("Differs", "DimEmployee.reporting_line"),
        ("AtMostOneFlagged", "DimProduct"),
        ("FlaggedIsLatest", "DimProduct"),
        ("AtMostOneFlagged", "DimProduct"),
        ("FlaggedIsLatest", "DimProduct"),
        # Type 2: complete, but no roll-up across versions.
        ("Requires", "DimProduct.merchandise"),
        # The closure's claims are about the bridge, and sit with it.
        ("Reflexive", "BridgeReporting"),
        ("Distance", "BridgeReporting"),
        ("Determines", "DimCity.geography"),
    ]


def _merchandise(tmp_path: pathlib.Path, *extensions: Extension) -> Model:
    """Build a product dimension Acme marks as rolling up strictly."""
    table = dimension(
        annotations={
            "varda:role": "DIMENSION",
            "varda:scd": "TYPE_1",
            "acme:cost_center": "CC-1",
            "acme:strict_hierarchies": True,
            "varda:hierarchies": [
                {"name": "merchandise", "levels": ["category", "brand", "d_id"]}
            ],
        }
    )
    for name in ("category", "brand"):
        table["attributes"][name] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    return build(tmp_path, {"DimProduct": table}, extensions=extensions)


def test_an_extensions_claim_is_rendered_and_says_who_made_it(
    tmp_path: pathlib.Path,
) -> None:
    """Acme holds a marked dimension to the roll-up Varda does not claim.

    Varda reads `brand` under two categories as two brands; Acme says its
    marked dimensions mean one brand, and the label says it was Acme that
    said so, which is who a violation should be taken to.
    """
    from acme_ext import EXTENSION  # noqa: PLC0415

    model = _merchandise(tmp_path, EXTENSION)
    sql = generate_expectations(model)
    label = (
        "-- dim_product.merchandise: each brand is in one category "
        "(claimed by acme)"
    )
    assert label in sql
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    con.execute(
        'INSERT INTO "mart"."dim_product" ("d_key", "d_id", "category", '
        '"brand") VALUES '
        "(1, 'p1', 'Food', 'Acme'), (2, 'p2', 'Food', 'Acme')"
    )
    assert _fired(con, sql) == []
    con.execute(
        'INSERT INTO "mart"."dim_product" ("d_key", "d_id", "category", '
        "\"brand\") VALUES (3, 'p3', 'Toys', 'Acme')"
    )
    assert _fired(con, sql) == [label]
    assert "claimed by" not in generate_expectations(_merchandise(tmp_path))


def _products(
    tmp_path: pathlib.Path, *extensions: Extension, **flags: Any
) -> Model:
    """Build a type-1 product dimension drilled category, brand, product."""
    table = dimension(
        annotations={
            "varda:role": "DIMENSION",
            "varda:scd": "TYPE_1",
            "varda:hierarchies": [
                {
                    "name": "merchandise",
                    "levels": ["category", "brand", "d_id"],
                    **flags,
                }
            ],
        }
    )
    for name in ("category", "brand"):
        table["attributes"][name] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    return build(tmp_path, {"DimProduct": table}, extensions=extensions)


def _load_products(model: Model, rows: str) -> duckdb.DuckDBPyConnection:
    """Build ``model``'s mart and load ``rows`` into its products."""
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    # The rows are this file's own literals, not input from anywhere.
    con.execute(
        'INSERT INTO "mart"."dim_product" ("d_key", "d_id", "category", '  # noqa: S608
        f'"brand") VALUES {rows}'
    )
    return con


def test_a_strict_hierarchy_holds_each_member_to_one_parent(
    tmp_path: pathlib.Path,
) -> None:
    """Declared strict, brand "Acme" is one brand, so in one category.

    What the worked extension claims through the seam, now said by the
    model itself; undeclared, a brand under two categories is two brands.
    """
    model = _products(tmp_path, strict=True)
    assert findings(model) == []
    hierarchy = model.table("DimProduct").hierarchies[0]  # type: ignore[union-attr]
    assert (hierarchy.strict, hierarchy.complete) == (True, True)
    assert [[c.name for c in i] for i in analysis.identities(hierarchy)] == [
        ["category"],
        ["brand"],
        ["d_id"],
    ]
    sql = generate_expectations(model)
    label = "-- dim_product.merchandise: each brand is in one category"
    con = _load_products(
        model, "(1, 'p1', 'Food', 'Acme'), (2, 'p2', 'Toys', 'Acme')"
    )
    assert _fired(con, sql) == [label]
    loose = _products(tmp_path)
    assert "is in one" not in generate_expectations(loose)
    assert _fired(con, generate_expectations(loose)) == []


def test_a_complete_hierarchy_finds_a_member_with_no_parent(
    tmp_path: pathlib.Path,
) -> None:
    """A brand with no category drops out of every roll-up by category."""
    model = _products(tmp_path)
    sql = generate_expectations(model)
    label = "-- dim_product.merchandise: every brand has a category"
    assert label in sql
    con = _load_products(model, "(1, 'p1', 'Food', 'Acme')")
    assert _fired(con, sql) == []
    con.execute(
        'INSERT INTO "mart"."dim_product" ("d_key", "d_id", "category", '
        "\"brand\") VALUES (3, 'p3', NULL, 'Acme')"
    )
    assert _fired(con, sql) == [label]


def test_a_hierarchy_that_may_skip_levels_says_so(
    tmp_path: pathlib.Path,
) -> None:
    """Declared incomplete, nothing is claimed of it, and the docs say why."""
    model = _products(tmp_path, complete=False)
    assert findings(model) == []
    assert "merchandise" not in generate_expectations(model)
    assert "(may skip levels)" in generate_docs(model)
    assert "(strict)" in generate_docs(_products(tmp_path, strict=True))
    source = gen_sqlalchemy.generate(model)
    assert '"strict": False' in source
    assert '"complete": False' in source


def test_a_required_parent_needs_no_completeness_check(
    tmp_path: pathlib.Path,
) -> None:
    """`NOT NULL` already says it, and the DDL is the better place."""
    raw = dimension(
        annotations={
            "varda:role": "DIMENSION",
            "varda:scd": "TYPE_1",
            "varda:hierarchies": [
                {"name": "merchandise", "levels": ["category", "brand", "d_id"]}
            ],
        }
    )
    raw["attributes"]["category"] = {
        "required": True,
        "annotations": {"varda:role": "ATTRIBUTE"},
    }
    raw["attributes"]["brand"] = {"annotations": {"varda:role": "ATTRIBUTE"}}
    sql = generate_expectations(build(tmp_path, {"DimProduct": raw}))
    assert "every brand has a category" not in sql
    assert "every d_id has a brand" in sql


def test_hierarchy_guarantees_are_true_or_false(tmp_path: pathlib.Path) -> None:
    """Anything else is V007's, and reads as the default meanwhile."""
    model = _products(tmp_path, strict="yes")
    assert [f.code for f in findings(model)] == ["V007"]
    hierarchy = model.table("DimProduct").hierarchies[0]  # type: ignore[union-attr]
    assert hierarchy.strict is False


def _placed(model: Model) -> list[ext_module.Claim]:
    """Claim, as an extension would, that a branded product is placed."""
    table = model.table("DimProduct")
    assert table is not None
    brand, category, d_id = (
        table.column(n) for n in ("brand", "category", "d_id")
    )
    assert brand is not None
    assert category is not None
    assert d_id is not None
    return [
        ext_module.Requires(
            table, "a branded product is placed", (brand,), (category, d_id)
        )
    ]


def test_a_requires_claim_over_several_columns(tmp_path: pathlib.Path) -> None:
    """An extension's own completeness claim, rendered as Varda's are."""
    placing = Extension(name="b", prefix="b", claims=_placed)
    model = _products(tmp_path, placing, complete=False)
    (claim,) = _placed(model)
    assert [c.name for c in varda_claims.columns(claim)] == [
        "brand",
        "category",
        "d_id",
    ]
    sql = generate_expectations(model)
    label = "-- dim_product: a branded product is placed (claimed by b)"
    (block,) = [b for b in sql.split("\n\n") if b.startswith(label)]
    assert block.splitlines()[1:] == [
        'SELECT count(*) AS "missing"',
        'FROM "mart"."dim_product"',
        'WHERE "brand" IS NOT NULL',
        '  AND ("category" IS NULL OR "d_id" IS NULL);',
    ]
    assert isinstance(claim, ext_module.Requires)
    empty = ext_module.Requires(claim.subject, "nothing", claim.given, ())
    assert varda_claims.fault(empty, model) == "requires nothing, or of nothing"


# --- trees: hierarchies of any depth ----------------------------------------


def _fk(target: str, *, required: bool = True) -> dict[str, Any]:
    """Build an integer foreign key to ``target``."""
    return {
        "range": "integer",
        "required": required,
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": target,
        },
    }


def _written(fields: dict[str, Any]) -> dict[str, Any]:
    """Drop the fields set to ``None``: a test writing a path without them."""
    return {k: v for k, v in fields.items() if v is not None}


def _org(
    tmp_path: pathlib.Path,
    *,
    chart: dict[str, Any] | None = None,
    closure: dict[str, Any] | None = None,
    staff: dict[str, Any] | None = None,
    bridged: dict[str, Any] | None = None,
    **tables: Any,
) -> Model:
    """Build a staff dimension drilled as a tree and as its closure.

    ``chart`` and ``closure`` override the two hierarchies' fields, a
    ``None`` dropping one; ``staff`` and ``bridged`` add or replace columns
    of the dimension and of its bridge.
    """
    dim = dimension(
        annotations={
            "varda:role": "DIMENSION",
            "varda:scd": "TYPE_1",
            "varda:hierarchies": [
                _written(
                    {
                        "name": "chart",
                        "kind": "PARENT_CHILD",
                        "parent": "boss_key",
                        **(chart or {}),
                    }
                ),
                _written(
                    {
                        "name": "closure",
                        "kind": "BRIDGED",
                        "bridge": "BridgeOrg",
                        "ancestor": "up_key",
                        "descendant": "down_key",
                        "depth": "depth",
                        **(closure or {}),
                    }
                ),
            ],
        }
    )
    dim["attributes"]["boss_key"] = _fk("DimStaff", required=False)
    dim["attributes"].update(staff or {})
    bridge = {
        "annotations": {"varda:role": "BRIDGE"},
        "attributes": {
            "up_key": _fk("DimStaff"),
            "down_key": _fk("DimStaff"),
            "depth": {
                "range": "integer",
                "required": True,
                "annotations": {"varda:role": "ATTRIBUTE"},
            },
            **(bridged or {}),
        },
    }
    return build(tmp_path, {"DimStaff": dim, "BridgeOrg": bridge, **tables})


def _said(model: Model, code: str) -> list[str]:
    """Return the messages one rule produced."""
    return [f.message for f in findings(model) if f.code == code]


def test_a_tree_and_its_closure_are_read(tmp_path: pathlib.Path) -> None:
    """Each kind through its own fields, and nothing it does not use."""
    model = _org(tmp_path)
    assert findings(model) == []
    staff, bridge = model.table("DimStaff"), model.table("BridgeOrg")
    assert staff is not None
    assert bridge is not None
    chart, closure = staff.hierarchies
    assert chart.kind == "PARENT_CHILD"
    assert chart.levels == ()
    assert chart.parent is not None
    assert chart.parent.target is staff.column("boss_key")
    assert closure.kind == "BRIDGED"
    assert closure.bridge is not None
    assert closure.bridge.target is bridge
    parts = (closure.ancestor, closure.descendant, closure.depth)
    assert [p.target for p in parts if p is not None] == [
        bridge.column("up_key"),
        bridge.column("down_key"),
        bridge.column("depth"),
    ]
    page = generate_docs(model)
    assert "(chart): a tree, each row's parent named by `boss_key`" in page
    assert (
        "(closure): a tree, flattened into `BridgeOrg` (`up_key` → "
        "`down_key`, `depth` steps)"
    ) in page
    source = gen_sqlalchemy.generate(model)
    assert '"kind": "PARENT_CHILD"' in source
    assert '"parent": "boss_key"' in source
    assert '"bridge": "bridge_org"' in source
    assert '"strict"' not in source


def test_a_tree_and_its_closure_are_checked_against_the_data(
    tmp_path: pathlib.Path,
) -> None:
    """A member its own boss, a closure missing a member, a depth wrong."""
    model = _org(tmp_path)
    sql = generate_expectations(model)
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "none"))
    con.execute(
        'INSERT INTO "mart"."dim_staff" ("d_key", "d_id", "boss_key") '
        "VALUES (1, 'a', NULL), (2, 'b', 1)"
    )
    closure = 'INSERT INTO "mart"."bridge_org" ("up_key", "down_key", "depth") '
    con.execute(closure + "VALUES (1, 1, 0), (2, 2, 0), (1, 2, 1)")
    assert _fired(con, sql) == []
    con.execute(
        'UPDATE "mart"."dim_staff" SET "boss_key" = 2 WHERE "d_key" = 2'
    )
    con.execute(closure + "VALUES (1, 3, 0)")
    assert _fired(con, sql) == [
        (
            "-- dim_staff.chart: no member is its own parent "
            '("boss_key" <> "d_key")'
        ),
        '-- bridge_org: every "down_key" is listed as its own "up_key"',
        '-- bridge_org: "depth" is 0 exactly where "up_key" = "down_key"',
    ]


@pytest.mark.parametrize(
    ("chart", "closure", "messages"),
    [
        (
            {"parent": None},
            {},
            [
                (
                    "a PARENT_CHILD hierarchy with no parent; it says which "
                    "column holds the tree"
                )
            ],
        ),
        (
            {},
            {"ancestor": None},
            [
                (
                    "a BRIDGED hierarchy with no ancestor; it says which "
                    "column holds the tree"
                )
            ],
        ),
        (
            {"levels": ["d_id", "d_key"]},
            {"strict": True},
            [
                "levels on a PARENT_CHILD hierarchy, which uses parent",
                (
                    "strict on a BRIDGED hierarchy, which uses ancestor, "
                    "bridge, depth, descendant"
                ),
            ],
        ),
    ],
)
def test_v608_a_hierarchy_carries_what_its_kind_uses(
    tmp_path: pathlib.Path,
    chart: dict[str, Any],
    closure: dict[str, Any],
    messages: list[str],
) -> None:
    """And a tree has no levels for V603 to count."""
    model = _org(tmp_path, chart=chart, closure=closure)
    assert _said(model, "V608") == messages
    assert "V603" not in codes(model)


def test_v608_a_path_of_levels_carrying_a_trees_field(
    tmp_path: pathlib.Path,
) -> None:
    model = _products(tmp_path, parent="d_key")
    assert _said(model, "V608") == [
        "parent on a LEVELS hierarchy, which uses complete, levels, strict"
    ]


@pytest.mark.parametrize(
    ("parent", "message"),
    [
        ("nobody", "parent names 'nobody', which is not a column there"),
        (
            "d_id",
            (
                "parent names 'd_id', a NATURAL_KEY; it must be a FOREIGN_KEY "
                "into DimStaff"
            ),
        ),
        (
            "other_key",
            (
                "parent names 'other_key', which references DimThing; it must "
                "reference DimStaff, the table the hierarchy is on"
            ),
        ),
    ],
)
def test_v609_a_parent_that_names_no_row_of_its_table(
    tmp_path: pathlib.Path, parent: str, message: str
) -> None:
    model = _org(
        tmp_path,
        chart={"parent": parent},
        staff={"other_key": _fk("DimThing", required=False)},
        DimThing=dimension(),
    )
    assert _said(model, "V609") == [message]


@pytest.mark.parametrize(
    ("closure", "bridged", "messages"),
    [
        (
            {"bridge": "DimThing"},
            {},
            ["bridge names 'DimThing', a DIMENSION; it must be a BRIDGE"],
        ),
        (
            {"ancestor": "thing_key"},
            {"thing_key": _fk("DimThing")},
            [
                (
                    "ancestor names 'thing_key', which references DimThing; it "
                    "must reference DimStaff, the table the hierarchy is on"
                )
            ],
        ),
        (
            {"ancestor": "down_key"},
            {},
            ["ancestor and descendant name one column; they are two"],
        ),
        (
            {"depth": "steps"},
            {},
            ["depth names 'steps', which is not a column of BridgeOrg"],
        ),
        (
            {},
            {
                "depth": {
                    "range": "string",
                    "annotations": {"varda:role": "ATTRIBUTE"},
                }
            },
            [
                (
                    "depth names 'depth', whose range is 'string'; a depth "
                    "is a whole number of steps"
                )
            ],
        ),
    ],
)
def test_v610_a_bridge_that_cannot_hold_the_tree(
    tmp_path: pathlib.Path,
    closure: dict[str, Any],
    bridged: dict[str, Any],
    messages: list[str],
) -> None:
    model = _org(
        tmp_path, closure=closure, bridged=bridged, DimThing=dimension()
    )
    assert _said(model, "V610") == messages


def test_a_kind_that_is_not_one_is_reported_once(
    tmp_path: pathlib.Path,
) -> None:
    """V007's alone: nothing else guesses what the path was meant to be.

    A field of a structured annotation reached no rule before: `kind` was
    the first enum-ranged one.
    """
    model = _org(tmp_path, chart={"kind": "TREE"})
    assert [(f.code, f.message) for f in findings(model)] == [
        (
            "V007",
            (
                "varda:hierarchies[0].kind is 'TREE', which is not a value of "
                "HierarchyKind; expected one of LEVELS, PARENT_CHILD, BRIDGED"
            ),
        )
    ]
    chart, _ = model.table("DimStaff").hierarchies  # type: ignore[union-attr]
    assert chart.kind is None


def _claiming(*made: ext_module.Claim, name: str = "b") -> Extension:
    """Build an extension whose claims are exactly ``made``."""
    return Extension(name=name, prefix=name, claims=lambda _: made)


def test_a_claim_about_another_table_is_refused_naming_the_extension(
    tmp_path: pathlib.Path,
) -> None:
    """One table per claim: a column of another is a join nobody wrote."""

    def stray(model: Model) -> list[ext_module.Claim]:
        dim, fact = model.table("DimThing"), model.table("FctThing")
        assert dim is not None
        assert fact is not None
        d_id, d_key = dim.column("d_id"), fact.column("d_key")
        assert d_id is not None
        assert d_key is not None
        return [
            ext_module.Determines(dim, "each d_id has one", (d_id,), (d_key,))
        ]

    model = build(
        tmp_path,
        {"DimThing": dimension(), "FctThing": _star_fact()},
        extensions=[Extension(name="b", prefix="b", claims=stray)],
    )
    with pytest.raises(
        ext_module.ClaimError, match="b made a claim that names"
    ):
        generate_expectations(model)


def _star_fact() -> dict[str, Any]:
    """Build a fact referencing `DimThing`, as `_star` does."""
    return {
        "annotations": {
            "varda:role": "FACT",
            "varda:grain": ["d_key"],
            "varda:grain_statement": "one row per thing",
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                },
            }
        },
    }


@pytest.mark.parametrize(
    ("make", "fault"),
    [
        (
            lambda t: ext_module.Determines(
                t, " ", (t.columns[0],), (t.columns[1],)
            ),
            "has no statement",
        ),
        (
            lambda t: ext_module.Determines(t, "x", (), (t.columns[1],)),
            "determines nothing",
        ),
        (
            lambda t: ext_module.AtMostOneFlagged(t, "x", (), t.columns[0]),
            "has no key",
        ),
    ],
)
def test_a_claim_that_cannot_be_rendered_is_refused(
    tmp_path: pathlib.Path, make: Any, fault: str
) -> None:
    holder: list[ext_module.Claim] = []
    ext = Extension(name="b", prefix="b", claims=lambda _: holder)
    model = build(tmp_path, {"DimThing": dimension()}, extensions=[ext])
    table = model.table("DimThing")
    assert table is not None
    holder.append(make(table))
    with pytest.raises(ext_module.ClaimError, match=fault):
        generate_expectations(model)


def test_a_claim_about_another_models_table_is_refused(
    tmp_path: pathlib.Path,
) -> None:
    """A claim built from a different load names tables this one lacks."""
    other = load(RETAIL)
    customer = other.table("DimCustomer")
    assert customer is not None
    claim = ext_module.AtMostOneFlagged(
        customer, "x", (customer.columns[1],), customer.columns[-1]
    )
    model = build(
        tmp_path, {"DimCustomer": dimension()}, extensions=[_claiming(claim)]
    )
    with pytest.raises(
        ext_module.ClaimError, match="not a table of this model"
    ):
        generate_expectations(model)


def test_claims_that_raise_stop_the_run_naming_the_extension(
    tmp_path: pathlib.Path,
) -> None:
    """Somebody else's code failing inside the run says whose it was."""

    def broken(model: Model) -> list[ext_module.Claim]:
        raise KeyError(model.schema_id)

    ext = Extension(name="b", prefix="b", claims=broken)
    model = build(tmp_path, {"DimThing": dimension()}, extensions=[ext])
    with pytest.raises(
        ext_module.ClaimError, match="b's claims raised KeyError"
    ):
        generate_expectations(model)
    with pytest.raises(api.GeneratorFailedError, match="b's claims raised"):
        api.generate(model, only=["expectations"], force=True)


def test_an_extension_lists_that_it_claims(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["ext", "varda"]) == 0
    assert (
        "claims      rendered in sql/expectations.sql"
        in capsys.readouterr().out
    )


# ---------------------------------------------------------------------------
# Interop — the claim that a Varda model is an ordinary LinkML schema
# ---------------------------------------------------------------------------

# The premise of the package, stated in `SPEC.md` §1 and in the profile's own
# description: a model carrying Varda annotations is a legal LinkML schema
# that every other LinkML tool reads, ignoring what it does not understand.
#
# It was argued for three releases and never run. It was false. `imports:
# - varda` reached a profile declaring four annotation classes and five
# enums, and a LinkML import is a union — so `gen-erdiagram` drew
# `TableAnnotations` as a table, `gen-pydantic` emitted a model for `Level`,
# and `gen-owl` wrote an `owl:Class` for each. These tests run the real
# generators, because reading the claim is what let it go wrong.

#: Every name the profile declares. None may appear in output generated from
#: a domain model: they are vocabulary a validator reads, not data a model
#: holds.
VOCABULARY = (
    "TableAnnotations",
    "ColumnAnnotations",
    "Hierarchy",
    "Level",
    "TableRole",
    "ColumnRole",
    "Additivity",
    "SlowlyChangingType",
    "SemiAdditiveAggregate",
    "ReferencedKey",
    "FactType",
)


def _generated(generator: Any, model: pathlib.Path) -> str:
    """Run one stock LinkML generator over a model, through the import map.

    Warnings are captured rather than filtered. `OwlSchemaGenerator`
    announces two defaults that will change, through a helper that calls
    `warnings.filterwarnings("default", ...)` itself — which re-arms the
    filter as it emits and defeats a `filterwarnings` mark. What is asserted
    below is which names appear, and no OWL axiom default can move that.
    """
    with warnings.catch_warnings(record=True):
        warnings.simplefilter("ignore")
        instance = generator(str(model), importmap=Registry.of().importmap)
        return str(instance.serialize())


@pytest.mark.parametrize("model", [RETAIL, SNOWFLAKE])
@pytest.mark.parametrize(
    "generator",
    [
        pytest.param("erdiagramgen.ERDiagramGenerator", id="gen-erdiagram"),
        pytest.param("jsonschemagen.JsonSchemaGenerator", id="gen-json-schema"),
        pytest.param("pydanticgen.PydanticGenerator", id="gen-pydantic"),
        pytest.param("owlgen.OwlSchemaGenerator", id="gen-owl"),
    ],
)
def test_no_stock_generator_emits_varda_vocabulary(
    generator: str, model: pathlib.Path
) -> None:
    """The claim, executed against the four generators the README names.

    Both examples, because they differ in the way that matters: `retail.yaml`
    imports the profile for `uuid` and `snowflake.yaml` does not, and the
    polluted one was the one following the documentation.
    """
    module, _, name = generator.partition(".")
    imported = importlib.import_module(f"linkml.generators.{module}")
    out = _generated(getattr(imported, name), model)
    found = [word for word in VOCABULARY if word in out]
    assert not found, f"{generator} emitted {found} from {model.name}"


def test_a_generator_sees_exactly_the_tables_the_model_declares() -> None:
    """Counted rather than pattern-matched, so a rename cannot hide a leak.

    `VOCABULARY` above is a list of names and goes stale the moment the
    profile grows one. This says the stronger thing: what a stock tool sees
    is the model's own classes and nothing whatsoever besides.
    """
    model = load(RETAIL)
    assert model.declared_classes == {t.name for t in model.tables}


def test_the_types_schema_declares_only_types() -> None:
    """The regression guard, on the file that ships.

    A class or an enum here is not vocabulary a model gains. It is output a
    model did not ask for, in every generator that walks the class list.
    """
    view = SchemaView(str(TYPES))
    assert not view.schema.classes
    assert not view.schema.enums
    assert sorted(view.schema.types) == ["uuid"]


def test_the_profile_is_not_importable_and_the_types_schema_is() -> None:
    """The map is what a model imports, so it carries the importable one."""
    core = registry.varda_extension()
    assert core.profile == PROFILE
    assert core.types == TYPES
    assert Registry.of().importmap["varda"] == str(TYPES.with_suffix(""))


def test_a_types_schema_declaring_a_class_is_refused(
    tmp_path: pathlib.Path,
) -> None:
    """Caught at load, where the message can name the file and the class."""
    schema = tmp_path / "acme_types.yaml"
    schema.write_text(
        yaml.safe_dump(
            {
                "id": "https://example.org/acme/types",
                "name": "acme_types",
                "prefixes": {"acme": "https://example.org/acme/"},
                "default_prefix": "acme",
                "default_range": "string",
                "classes": {"Leaks": {"attributes": {"x": {}}}},
            }
        ),
        encoding="utf-8",
    )
    ext = Extension(name="acme", prefix="acme", types=schema)
    with pytest.raises(ExtensionError, match="may declare types only"):
        Registry.of(ext)


def test_an_extension_declaring_no_types_is_not_in_the_map(
    tmp_path: pathlib.Path,
) -> None:
    """An extension that only adds annotations has nothing a model imports.

    Being in the map is what let Varda's own profile pollute every model
    that followed the documentation, so the map now carries only what is
    meant to be imported.
    """
    profile = tmp_path / "acme.yaml"
    profile.write_text(
        yaml.safe_dump(
            {
                "id": "https://example.org/acme",
                "name": "acme",
                "prefixes": {"acme": "https://example.org/acme/"},
                "default_prefix": "acme",
                "default_range": "string",
                "classes": {
                    "AcmeTableAnnotations": {
                        "annotations": {"acme:applies_to": "table"},
                        "attributes": {"owner": {"range": "string"}},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    ext = Extension(name="acme", prefix="acme", profile=profile)
    assert vocabulary(ext).declared("table") >= {"acme:owner"}
    assert "acme" not in Registry.of(ext).importmap


def test_the_import_map_is_json_a_generator_can_read(
    capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    """`--json` exists so the map can be handed to the tools it is for.

    LinkML's generators all take `--importmap FILE` and read JSON. Printing
    `prefix=path` is legible and is not that, so a user following the docs
    had to reformat it by hand.
    """
    assert cli.main(["importmap", "--json"]) == 0
    written = tmp_path / "im.json"
    written.write_text(capsys.readouterr().out, encoding="utf-8")
    loaded = json.loads(written.read_text(encoding="utf-8"))
    assert loaded == Registry.of().importmap
    imported = importlib.import_module("linkml.generators.erdiagramgen")
    out = imported.ERDiagramGenerator(str(RETAIL), importmap=loaded).serialize()
    assert "DimCustomer" in out


def test_uuid_still_resolves_through_the_import() -> None:
    """The one thing the import is for still works.

    Splitting the profile would be no fix at all if it took `range: uuid`
    with it: the type is why the import exists.
    """
    model = load(RETAIL)
    assert "uuid" in model.declared_types
    assert "UUID" in generate_sql(model)


# ---------------------------------------------------------------------------
# SQLAlchemy — the same model as objects, checked against the DDL
# ---------------------------------------------------------------------------

# The generator is safe to own because it does not have to be trusted. Its
# module and `sql/mart.sql` are two renderings of one model, and a real
# database is asked whether they agree — so a change to either that the other
# does not follow is a failing test rather than a discovery six months later.


def _module(source: str, tmp_path: pathlib.Path, name: str) -> Any:
    """Import a generated module, the way its reader would."""
    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sa_dialect(module: Any) -> Any:
    """Build one SQLAlchemy dialect, without tripping `no-untyped-call`.

    `sqlalchemy.dialects.postgresql.dialect` is assigned at import time
    rather than declared, so it reaches mypy untyped. Reading it through an
    `Any` says that in one place instead of putting a `type: ignore` at every
    call site.
    """
    factory: Any = module.dialect
    return factory()


def _duckdb_catalog(
    con: duckdb.DuckDBPyConnection, schema: str = "mart"
) -> tuple[Any, Any, Any, Any]:
    """Read back what a database actually built.

    Columns with their defaults, constraints, sequences and enum types — a
    column's type spells its enum's codes, and the types list its name. A
    default is
    compared without its double quotes: the DDL quotes every identifier and
    SQLAlchemy only the ones that need it, so `nextval('"mart"."s"')` and
    `nextval('mart.s')` name one sequence.
    """
    columns = con.execute(
        "select table_name, column_name, data_type, is_nullable, "
        "replace(column_default, '\"', '') "
        "from information_schema.columns where table_schema = ? "
        "order by table_name, column_name",
        [schema],
    ).fetchall()
    constraints = con.execute(
        "select table_name, constraint_type, "
        "constraint_column_names::varchar from duckdb_constraints() "
        "where schema_name = ? "
        "order by table_name, constraint_type, 3",
        [schema],
    ).fetchall()
    sequences = con.execute(
        "select sequence_name, start_value, increment_by "
        "from duckdb_sequences() where schema_name = ? order by 1",
        [schema],
    ).fetchall()
    types = con.execute(
        "select type_name from duckdb_types() "
        "where schema_name = ? and logical_type = 'ENUM' and not internal "
        "order by 1",
        [schema],
    ).fetchall()
    return columns, constraints, sequences, types


@pytest.mark.parametrize("keys", gen_sql.KEY_MODES)
@pytest.mark.parametrize("model", [RETAIL, SNOWFLAKE])
@pytest.mark.parametrize("level", gen_sql.LEVELS)
def test_the_module_and_the_ddl_build_the_same_database(
    model: pathlib.Path, level: str, keys: str, tmp_path: pathlib.Path
) -> None:
    """The check the whole generator rests on.

    Both renderings are executed and the resulting catalogs compared, rather
    than the two texts diffed: SQLAlchemy quotes only what needs quoting and
    spells `TIMESTAMP WITHOUT TIME ZONE` in full, so the files never match
    character for character even when they say the same thing.

    Every level, because the levels are exactly where the two could disagree
    about what to emit — and one of them did. Under `none` a surrogate key
    keeps `NOT NULL`, and a model whose surrogate keys are not declared
    `required` was what told the two apart.

    Every surrogate key mode, because a sequence is two more things the two
    could disagree on: whether it exists, and whether the key defaults to it.
    """
    loaded = load(model)
    module = _module(
        gen_sqlalchemy.generate(loaded, "mart", level, keys),
        tmp_path,
        f"mart_{level}_{keys}",
    )
    theirs = duckdb.connect()
    theirs.execute(generate_sql(loaded, "mart", "duckdb", level, keys=keys))
    ours = duckdb.connect()
    ours.execute("CREATE SCHEMA mart;")
    dialect = _sa_dialect(sa_postgresql)
    drawn = {
        column.default.name: column.default
        for table in module.metadata.sorted_tables
        for column in table.columns
        if isinstance(column.default, sa.Sequence)
    }
    assert bool(drawn) == (keys == "sequence")
    for sequence in drawn.values():
        ours.execute(str(CreateSequence(sequence).compile(dialect=dialect)))
    for table in module.metadata.sorted_tables:
        ours.execute(str(CreateTable(table).compile(dialect=dialect)))
    assert _duckdb_catalog(theirs) == _duckdb_catalog(ours)


def _sequenced_table() -> dict[str, Any]:
    """Build a type-2 dimension whose key is named as an adopted mart's.

    `id` is what PostgreSQL's serial columns are called, so `dim_thing_id_seq`
    is what a database built that way already holds. The durable key is
    there because it must not draw from anything.
    """
    table = versioned(
        valid_from=_col("VALID_FROM"),
        valid_to=_col("VALID_TO"),
        is_current=_col("CURRENT_FLAG", "boolean"),
        d_durable={
            "range": "integer",
            "required": True,
            "annotations": {"varda:role": "DURABLE_KEY"},
        },
    )
    table["attributes"]["d_key"]["annotations"]["varda:physical_name"] = "id"
    # A length, or SQL Server refuses to generate a bare VARCHAR.
    table["attributes"]["d_id"]["annotations"]["varda:max_length"] = 40
    return table


def _sequenced(tmp_path: pathlib.Path) -> Model:
    """Load :func:`_sequenced_table` alone."""
    return build(tmp_path, {"DimThing": _sequenced_table()})


def test_a_sequence_assigns_a_key_the_load_leaves_out(
    tmp_path: pathlib.Path,
) -> None:
    """A default, not an identity: a key the load gives is kept.

    An unknown-member row at `-1`, which V408 asks for, and a date
    dimension keyed `20240101` both give their own. Only the surrogate key
    draws: a durable key is shared by a member's versions, and a default
    would give each version its own.
    """
    model = _sequenced(tmp_path)
    assert gen_sql.sequences(model, "loader") == {}
    ddl = generate_sql(model, "mart", "duckdb", keys="sequence")
    assert "-- Surrogate keys: sequence" in ddl
    con = duckdb.connect()
    con.execute(ddl)
    keyless = (
        "insert into mart.dim_thing "
        "(d_id, d_durable, valid_from, is_current) values "
        "(?, 7, timestamp '2026-01-01', true)"
    )
    con.execute(keyless, ["a"])
    con.execute(
        "insert into mart.dim_thing "
        "(id, d_id, d_durable, valid_from, is_current) values "
        "(-1, 'unknown', -1, timestamp '1900-01-01', true)"
    )
    con.execute(keyless, ["b"])
    assert con.execute(
        "select id, d_id from mart.dim_thing order by id"
    ).fetchall() == [(-1, "unknown"), (1, "a"), (2, "b")]
    defaults = dict(
        con.execute(
            "select column_name, column_default from "
            "information_schema.columns where table_name = 'dim_thing'"
        ).fetchall()
    )
    assert defaults["id"] == """nextval('"mart"."dim_thing_id_seq"')"""
    assert defaults["d_durable"] is None


@pytest.mark.parametrize(
    ("dialect", "expected"),
    [
        (
            "postgres",
            """DEFAULT nextval('"mart"."dim_thing_id_seq"') PRIMARY""",
        ),
        ("snowflake", 'DEFAULT "mart"."dim_thing_id_seq".NEXTVAL PRIMARY'),
        (
            "sqlserver",
            'DEFAULT NEXT VALUE FOR "mart"."dim_thing_id_seq" PRIMARY',
        ),
    ],
)
def test_each_dialect_spells_the_next_value_its_own_way(
    tmp_path: pathlib.Path, dialect: str, expected: str
) -> None:
    """`nextval` takes a name as text; the other two do not.

    Only DuckDB's is executed here, so the others are pinned as written and
    their `START WITH 1` with them: SQL Server's sequence otherwise starts
    at the least value its type holds.
    """
    ddl = generate_sql(_sequenced(tmp_path), "mart", dialect, keys="sequence")
    assert 'CREATE SEQUENCE "mart"."dim_thing_id_seq" START WITH 1;' in ddl
    assert expected in ddl


def test_a_sequence_may_not_take_a_tables_name(tmp_path: pathlib.Path) -> None:
    """A sequence and a table share one namespace in PostgreSQL.

    The DDL would stop at the second of them, so generation stops first.
    """
    taken = dimension()
    taken["annotations"]["varda:physical_name"] = "dim_thing_d_key_seq"
    model = build(tmp_path, {"DimThing": dimension(), "DimOther": taken})
    with pytest.raises(
        GenerationError, match="already table dim_thing_d_key_seq"
    ):
        generate_sql(model, keys="sequence")
    with pytest.raises(GenerationError, match="Known modes: loader, sequence"):
        generate_sql(model, keys="identity")


def test_the_module_draws_keys_on_a_database_it_did_not_create(
    tmp_path: pathlib.Path,
) -> None:
    """A mart adopted from a running DuckDB, whose sequences already count.

    `create_all` creates what is missing and alters nothing, so an existing
    table has no database default, and with `server_default` alone
    SQLAlchemy leaves the key out of the insert and `NOT NULL` refuses it.
    The column's own default draws from the sequence instead — the one that
    was there, from where it had got to. A table the module does create
    gets the database default too, for a loader that is not SQLAlchemy.
    """
    # Not `mart.duckdb`: DuckDB names the catalog after the file, and one
    # named as the schema makes every `mart.` ambiguous.
    path = tmp_path / "adopted.duckdb"
    con = duckdb.connect(str(path))
    con.execute(
        "create schema mart; "
        "create sequence mart.dim_thing_id_seq start with 1; "
        "create table mart.dim_thing (id integer primary key, "
        "d_id varchar not null, d_durable integer not null, "
        "valid_from timestamp not null, valid_to timestamp, "
        "is_current boolean not null)"
    )
    for name in ("a", "b", "c"):
        con.execute(
            "insert into mart.dim_thing values "
            "(nextval('mart.dim_thing_id_seq'), ?, 1, now(), null, true)",
            [name],
        )
    con.close()

    other = dimension()
    other["attributes"]["d_key"]["annotations"]["varda:physical_name"] = "id"
    model = build(tmp_path, {"DimThing": _sequenced_table(), "DimOther": other})
    source = gen_sqlalchemy.generate(model, keys="sequence")
    module = _module(source, tmp_path, "adopted")
    engine = sa.create_engine(f"duckdb:///{path}")
    try:
        module.metadata.create_all(engine)
        thing = module.metadata.tables["mart.dim_thing"]
        other_table = module.metadata.tables["mart.dim_other"]
        with engine.begin() as db:
            db.execute(
                thing.insert().values(
                    d_id="d",
                    d_durable=1,
                    valid_from=dt.datetime(2026, 1, 1),
                    is_current=True,
                )
            )
            db.execute(other_table.insert().values(d_id="x"))
            ids = db.execute(sa.select(thing.c.id).order_by(thing.c.id))
            assert list(ids.scalars()) == [1, 2, 3, 4]
    finally:
        engine.dispose()
    con = duckdb.connect(str(path))
    con.execute("insert into mart.dim_other (d_id) values ('raw')")
    assert con.execute(
        "select id, d_id from mart.dim_other order by id"
    ).fetchall() == [(1, "x"), (2, "raw")]


def test_the_module_says_it_needs_sequences(tmp_path: pathlib.Path) -> None:
    """The one choice that costs the module an engine, said where it is read.

    SQLAlchemy cannot create a table whose default is a sequence on an
    engine without them; SQLite is the one in every Python.
    """
    model = _sequenced(tmp_path)
    loader = gen_sqlalchemy.generate(model)
    assert "Surrogate keys: loader" in loader
    assert "sa.Sequence" not in loader
    source = gen_sqlalchemy.generate(model, keys="sequence")
    assert "Surrogate keys: sequence" in source
    assert "SQLite, MySQL" in source
    module = _module(source, tmp_path, "needs_sequences")
    module.metadata.schema = None
    with pytest.raises(NotImplementedError, match="sequence"):
        module.metadata.create_all(sa.create_engine("sqlite://"))


def _by_key_range(tmp_path: pathlib.Path, **ranges: str) -> Model:
    """Load one dimension per surrogate key range, keyed `d_key`.

    ``ranges`` maps a class name to its key's range; `bigint` is declared
    here, ``typeof: integer``, as a schema declaring its own would.
    """
    model = build(
        tmp_path,
        {name: dimension() for name in ranges},
        imports=["varda"],
    )
    schema = yaml.safe_load(model.source.read_text(encoding="utf-8"))
    schema["types"] = {
        "bigint": {"typeof": "integer", "uri": "xsd:long", "base": "int"}
    }
    for name, rng in ranges.items():
        schema["classes"][name]["attributes"]["d_key"]["range"] = rng
    model.source.write_text(yaml.safe_dump(schema), encoding="utf-8")
    return load(model.source)


def test_only_a_whole_number_key_draws_from_a_sequence(
    tmp_path: pathlib.Path,
) -> None:
    """A uuid key's default was `nextval(...)`, which no engine fills.

    PostgreSQL refused the table; DuckDB took it and failed the first row
    that left the key out, `Unimplemented type for cast (BIGINT -> UUID)`;
    `varda check` said nothing, since a uuid key is a legal one. It is the
    loader's again, and the DDL says why. A schema's own type declared in
    terms of `integer` still draws.
    """
    model = _by_key_range(
        tmp_path, DimText="string", DimUuid="uuid", DimWide="bigint"
    )
    drawn = gen_sql.sequences(model, "sequence")
    assert sorted(c.table.name for c in drawn) == ["DimWide"]
    ddl = generate_sql(model, "mart", "duckdb", keys="sequence")
    assert ddl.count("CREATE SEQUENCE") == 1
    assert "-- d_key is a uuid, and a sequence yields whole numbers" in ddl
    assert "-- d_key is a string, and a sequence yields whole" in ddl
    con = duckdb.connect()
    con.execute(ddl)
    con.execute("insert into mart.dim_wide (d_id) values ('a')")
    con.execute("insert into mart.dim_uuid (d_key, d_id) values (uuid(), 'a')")
    assert con.execute("select d_key from mart.dim_wide").fetchall() == [(1,)]
    assert "loader assigns" not in generate_sql(model, "mart", "duckdb")


def test_the_module_draws_only_a_whole_number_key(
    tmp_path: pathlib.Path,
) -> None:
    """As the DDL does, so the two describe one database."""
    model = _by_key_range(tmp_path, DimUuid="uuid", DimWide="bigint")
    source = gen_sqlalchemy.generate(model, keys="sequence")
    assert source.count("sa.Sequence(") == 1
    assert "Any other surrogate key is the loader's" in source
    module = _module(source, tmp_path, "uuid_keys")
    uuid_key = module.metadata.tables["mart.dim_uuid"].c["d_key"]
    assert uuid_key.default is None
    assert uuid_key.server_default is None


def test_the_cli_asks_for_sequences(tmp_path: pathlib.Path) -> None:
    """One flag, read by both generators, so the two cannot disagree."""
    out = tmp_path / "out"
    args = ["generate", str(RETAIL), "--out", str(out)]
    assert cli.main([*args, "--surrogate-keys", "sequence"]) == 0
    sql = (out / "sql" / "mart.sql").read_text(encoding="utf-8")
    module = (out / "python" / "mart.py").read_text(encoding="utf-8")
    assert 'CREATE SEQUENCE "mart"."dim_date_date_key_seq"' in sql
    assert "dim_date_date_key_seq = sa.Sequence(" in module
    assert cli.main([*args, "--surrogate-keys", "identity"]) != 0


def test_the_type_tables_cover_the_same_ranges() -> None:
    """Two lists of the ranges Varda knows are two answers to one question.

    The SQLAlchemy names are a rendering of the decision `gen_sql.TYPES`
    makes, not a second decision, so a range added to one and not the other
    is a generator that raises on a model the other one builds.
    """
    assert set(gen_sqlalchemy.TYPES) == set(gen_sql.TYPES)


def test_storage_covers_the_ranges_the_generators_know() -> None:
    """V407 compares storage, so storage must exist for every range stored."""
    assert set(analysis.STORAGE) == set(gen_sql.TYPES)


@pytest.mark.parametrize("name", sorted(gen_sql.DIALECTS))
def test_one_storage_is_one_type_in_every_dialect(name: str) -> None:
    """What lets V407 pass a `uri` referencing a `string` key.

    The rule says two ranges sharing a storage reference each other cleanly,
    which holds only while every dialect spells them alike. A dialect that
    gave `uri` a type of its own would make the rule pass DDL that fails.
    """
    sql = gen_sql.DIALECTS[name]
    spelled: dict[str, set[str | None]] = {}
    for rng, stored in analysis.STORAGE.items():
        spelled.setdefault(stored, set()).add(sql.type_of(rng))
    assert {s: t for s, t in spelled.items() if len(t) > 1} == {}


def test_one_storage_is_one_sqlalchemy_type() -> None:
    """The same agreement, held by the module that names no dialect."""
    spelled: dict[str, set[str]] = {}
    for rng, stored in analysis.STORAGE.items():
        spelled.setdefault(stored, set()).add(gen_sqlalchemy.TYPES[rng])
    assert {s: t for s, t in spelled.items() if len(t) > 1} == {}


#: Where a generic SQLAlchemy type does not render what `gen_sql` names for
#: an engine. Pinned rather than corrected: what a type means on each engine
#: is SQLAlchemy's to know, the same way what needs quoting is, and a module
#: that names a dialect is not the database-neutral artifact this is for.
#: Listed so the divergence is declared and a change in either side is caught.
KNOWN_TYPE_DIVERGENCE = {
    # `sa.DateTime()` is `DATETIME` at every SQL Server version. The DDL
    # emits `DATETIME2` under `--dialect sqlserver`, which is where an
    # engine-specific decision belongs.
    ("sqlserver", "datetime"): "DATETIME",
    # `Date` and `Time` are gated on the *connected* server's version and
    # resolve correctly against any SQL Server 2008 or later. This is what
    # they compile to with nothing connected, which is the only way a test
    # can ask.
    ("sqlserver", "date"): "DATETIME",
    ("sqlserver", "time"): "DATETIME",
    # T-SQL treats `DOUBLE PRECISION` as a synonym for `FLOAT(53)`, so this
    # is two spellings of one type and nothing turns on it.
    ("sqlserver", "float"): "DOUBLE PRECISION",
    ("sqlserver", "double"): "DOUBLE PRECISION",
    # An unsized string. The DDL refuses this under `--dialect sqlserver`
    # rather than emitting it, because a `VARCHAR(max)` cannot be a key
    # column; SQLAlchemy widens instead.
    ("sqlserver", "string"): "VARCHAR(max)",
    ("sqlserver", "uri"): "VARCHAR(max)",
    ("sqlserver", "uriorcurie"): "VARCHAR(max)",
    ("sqlserver", "ncname"): "VARCHAR(max)",
}


@pytest.mark.parametrize("dialect_name", ["postgres", "sqlserver"])
def test_every_range_renders_what_it_is_expected_to(dialect_name: str) -> None:
    """The generic types against the dialect tables, agreement and all.

    They agree everywhere on PostgreSQL, which is the base both are written
    against. On SQL Server they differ in nine places, every one of them
    listed above — so this is not a test that they match but a test that the
    divergence is the one that was decided on. A new disagreement, from
    either side, fails here.

    `WITHOUT TIME ZONE` is PostgreSQL spelling out the default the DDL leaves
    implicit, and is not a divergence.
    """
    sql = gen_sql.dialect(dialect_name)
    compiler = {"postgres": sa_postgresql, "sqlserver": sa_mssql}[dialect_name]
    for rng in gen_sql.TYPES:
        built = eval(  # noqa: S307 - the table's own values, no input
            gen_sqlalchemy.TYPES[rng] + "()",
            {"sa": sa},
        )
        rendered = built.compile(dialect=_sa_dialect(compiler))
        rendered = rendered.replace(" WITHOUT TIME ZONE", "")
        expected = KNOWN_TYPE_DIVERGENCE.get(
            (dialect_name, rng), sql.type_of(rng)
        )
        assert rendered == expected, f"{dialect_name}/{rng}"


def test_the_module_names_no_database() -> None:
    """The artifact is worth having because it does not pick an engine.

    Identifier quoting was already SQLAlchemy's to decide, on the grounds
    that a per-dialect list is maintained by people who do it for a living.
    Types are the same kind of knowledge kept by the same people, so pinning
    one engine's spelling into every module would be taking half of that
    judgment back. Where Varda does have an engine-specific opinion, it is in
    the DDL, and the module header says where.
    """
    loaded = load(RETAIL)
    source = gen_sqlalchemy.generate(loaded)
    for engine in ("mssql", "postgresql", "duckdb", "snowflake", "variant"):
        assert engine not in source.replace("sqlserver", ""), engine
    assert "the DDL generated\nwith --dialect sqlserver" in source


@pytest.mark.parametrize("level", ["enforced", "asserted", "none"])
def test_the_unique_claims_are_in_info_at_every_level(
    tmp_path: pathlib.Path, level: str
) -> None:
    """A claim that vanishes without a word is one nobody knows is made.

    `unique_unenforced` held them only under `asserted`: under `enforced` a
    consumer read `UniqueConstraint`s instead, and under `none` nothing in
    the module said them at all. One key at every level is one place to
    read, whatever the database was asked to police.
    """
    loaded = load(RETAIL)
    module = _module(
        gen_sqlalchemy.generate(loaded, "mart", level),
        tmp_path,
        f"claims_{level}",
    )
    bridge = module.metadata.tables["mart.bridge_customer_segment"]
    assert bridge.info["unique_keys"] == [["customer_key", "segment_key"]]
    declared = bridge.constraints - {bridge.primary_key}
    assert bool(declared) == (level == "enforced")


def test_info_names_what_the_database_holds(tmp_path: pathlib.Path) -> None:
    """Every table and column in `info` is named as the `sa.Table` is.

    `grain` named model columns and `unique_unenforced` physical ones in
    the same mapping, and `references` named the model's class: under the
    weaker levels there is no `ForeignKey`, and a consumer holding
    `dim_thing` could not tell it was `DimThing` without Varda's naming
    rule. `references` stays the model's name; the physical table and the
    column the join lands on are beside it.
    """
    fact = {
        "annotations": {
            "varda:role": "FACT",
            "varda:fact_type": "PERIODIC_SNAPSHOT",
            "varda:grain": ["d_key", "day_key"],
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "DimThing",
                    "varda:physical_name": "thing_ref",
                },
            },
            "day_key": {
                "range": "integer",
                "required": True,
                "annotations": {
                    "varda:role": "DEGENERATE",
                    "varda:physical_name": "snapshot_day",
                },
            },
            "balance": {
                "range": "decimal",
                "annotations": {
                    "varda:role": "MEASURE",
                    "varda:additivity": "SEMI_ADDITIVE",
                    "varda:semi_additive_over": "day_key",
                    "varda:semi_additive_aggregate": "LAST",
                },
            },
        },
    }
    model = build(tmp_path, {"DimThing": dimension(), "FctThing": fact})
    module = _module(
        gen_sqlalchemy.generate(model, "mart", "asserted"), tmp_path, "named"
    )
    table = module.metadata.tables["mart.fct_thing"]
    assert table.info["grain"] == ["thing_ref", "snapshot_day"]
    assert table.info["unique_keys"] == [["thing_ref", "snapshot_day"]]
    key = table.c["thing_ref"]
    assert not key.foreign_keys
    assert key.info["references"] == "DimThing"
    assert key.info["referenced_table"] == "dim_thing"
    assert key.info["referenced_column"] == "d_key"
    assert table.c["balance"].info["semi_additive_over"] == ["snapshot_day"]


_GOV_PROFILE = """
    id: https://example.org/gov
    name: gov
    prefixes:
      linkml: https://w3id.org/linkml/
      gov: https://example.org/gov/
    default_prefix: gov
    default_range: string
    imports: [linkml:types]
    classes:
      GovTableAnnotations:
        annotations:
          gov:applies_to: table
        attributes:
          source: {}
          reviewed_on: {range: date}
          stewards: {multivalued: true}
      GovColumnAnnotations:
        annotations:
          gov:applies_to: column
        attributes:
          classification: {}
"""

_UNIT_PROFILE = """
    id: https://example.org/unit
    name: unit
    prefixes:
      linkml: https://w3id.org/linkml/
      unit: https://example.org/unit/
    default_prefix: unit
    default_range: string
    imports: [linkml:types]
    classes:
      UnitColumnAnnotations:
        annotations:
          unit:applies_to: column
        attributes:
          system: {}
"""


def _governed(tmp_path: pathlib.Path) -> Any:
    """Import the module for a dimension that two extensions annotate."""
    model = _governed_model(tmp_path)
    return _module(gen_sqlalchemy.generate(model), tmp_path, "governed")


def _governed_model(tmp_path: pathlib.Path) -> Model:
    """Load a dimension that two extensions annotate, and one nobody owns."""
    exts = []
    for prefix, profile in (("gov", _GOV_PROFILE), ("unit", _UNIT_PROFILE)):
        path = tmp_path / f"{prefix}.yaml"
        path.write_text(textwrap.dedent(profile).strip(), encoding="utf-8")
        exts.append(_bare(prefix, prefix, profile=path))
    table = dimension()
    table["annotations"].update(
        {
            "gov:source": "crm.customers",
            "gov:reviewed_on": dt.date(2026, 11, 30),
            "gov:stewards": ["ana", "bo"],
            # A prefix nothing installed owns: V003's warning, not contract.
            "elsewhere:note": "not ours to publish",
        }
    )
    table["attributes"]["d_id"]["unit"] = {"symbol": "EUR"}
    d_id = table["attributes"]["d_id"]["annotations"]
    d_id["gov:classification"] = "internal"
    d_id["unit:system"] = "ISO 4217"
    return build(tmp_path, {"DimThing": table}, extensions=exts)


def test_an_extensions_annotations_reach_info(tmp_path: pathlib.Path) -> None:
    """Varda's own annotations reached runtime and an extension's could not.

    An extension may add a generator but not write into this module, so the
    core held a privilege the mechanism did not offer (I3). Each extension
    has its own mapping under `extensions`, sorted, and an unquoted YAML
    date, whose `repr` is a call to a module the file does not import, is
    written as ISO 8601 text.
    """
    table = _governed(tmp_path).metadata.tables["mart.dim_thing"]
    assert table.info["extensions"] == {
        "gov": {
            "reviewed_on": "2026-11-30",
            "source": "crm.customers",
            "stewards": ["ana", "bo"],
        }
    }
    assert table.c["d_id"].info["extensions"]["gov"] == {
        "classification": "internal"
    }
    assert "extensions" not in table.c["d_key"].info


def test_the_docs_page_shows_an_extensions_annotations(
    tmp_path: pathlib.Path,
) -> None:
    """A table's in a table of their own, a column's among its notes.

    `docs/model.md` showed none of them, while `varda check` checked them
    and the module's `info` carried them. A catalogue puts six or more on a
    table, so a line apiece among the facts would run into one paragraph.
    What `info` holds and nothing else: not Varda's own, which the page
    says in its own words, and not one under a prefix nobody owns.
    """
    page = generate_docs(_governed_model(tmp_path))
    assert (
        "**Extension annotations:**\n\n"
        "| Annotation | Value |\n"
        "| --- | --- |\n"
        "| `gov:reviewed_on` | 2026-11-30 |\n"
        "| `gov:source` | crm.customers |\n"
        "| `gov:stewards` | ana, bo |\n"
        "\n| Column |"
    ) in page
    [row] = [line for line in page.splitlines() if line.startswith("| `d_id`")]
    assert "`gov:classification` internal; `unit:system` ISO 4217" in row
    assert "elsewhere" not in page
    assert "varda:" not in page


def test_an_extensions_value_is_written_for_a_reader(
    tmp_path: pathlib.Path,
) -> None:
    """A structured value by its fields, a flag as YAML has it, kept in a cell.

    A pipe in a value would end its cell early, as in a description.
    """
    path = tmp_path / "gov.yaml"
    path.write_text(textwrap.dedent(_GOV_PROFILE).strip(), encoding="utf-8")
    table = dimension()
    table["annotations"].update(
        {"gov:source": "crm | legacy", "gov:stewards": ["ana"]}
    )
    model = build(
        tmp_path,
        {"DimThing": table},
        extensions=[_bare("gov", "gov", profile=path)],
    )
    page = generate_docs(model)
    assert "| `gov:source` | crm \\| legacy |" in page
    assert gen_docs._shown({"team": "data", "on_call": True}) == (
        "team: data, on_call: true"
    )
    assert gen_docs._shown([dt.date(2026, 1, 2), 3]) == "2026-01-02, 3"


def test_a_model_without_extensions_has_no_annotation_table() -> None:
    """Nothing to show, nothing shown: a plain model's page is as it was."""
    assert "Extension annotations" not in generate_docs(load(RETAIL))


def test_a_value_with_no_literal_is_refused() -> None:
    """A YAML `.nan` would be written as `nan`, a name the module lacks."""
    with pytest.raises(GenerationError, match="no literal"):
        gen_sqlalchemy._data([1.0, float("nan")], "DimThing: gov:score")


def test_an_extensions_prefix_cannot_take_a_varda_key(
    tmp_path: pathlib.Path,
) -> None:
    """`unit` is a legal prefix, and Varda's `unit` is a key consumers read.

    At the top level, the prefix would overwrite it. Nested, it cannot:
    Varda owns the top level, and each prefix one mapping under it.
    """
    column = _governed(tmp_path).metadata.tables["mart.dim_thing"].c["d_id"]
    assert column.info["unit"] == "EUR"
    assert column.info["extensions"]["unit"] == {"system": "ISO 4217"}


def test_the_info_contract_is_written_down() -> None:
    """`docs/sqlalchemy-info.md` names exactly the keys the module writes.

    A contract a consumer relies on and nothing checks is a guess with a
    page number. A key added to the generator and not the page, or the
    reverse, fails here.
    """
    page = (ROOT / "docs" / "sqlalchemy-info.md").read_text(encoding="utf-8")
    for heading, keys in (
        ("## On a table", gen_sqlalchemy.TABLE_INFO),
        ("## On a column", gen_sqlalchemy.COLUMN_INFO),
    ):
        section = page.split(heading, 1)[1].split("\n## ", 1)[0]
        documented = re.findall(r"^\| `(\w+)` \|", section, re.MULTILINE)
        assert documented == list(keys), heading


def test_a_surrogate_key_is_not_generated_by_the_database(
    tmp_path: pathlib.Path,
) -> None:
    """`autoincrement=False`, or SQLAlchemy emits SERIAL.

    It reads an integer primary key as one the database generates. A
    warehouse surrogate key is assigned by the loader, and a sequence default
    would quietly fill in for a load that left it null — which is the bug the
    key exists to make impossible. The first prototype died on DuckDB with
    `Type with name SERIAL does not exist`.
    """
    loaded = load(RETAIL)
    source = gen_sqlalchemy.generate(loaded)
    assert "autoincrement=False" in source
    module = _module(source, tmp_path, "no_serial")
    rendered = str(
        CreateTable(module.metadata.tables["mart.dim_product"]).compile(
            dialect=_sa_dialect(sa_postgresql)
        )
    )
    assert "SERIAL" not in rendered
    assert "product_key INTEGER NOT NULL" in rendered


def test_the_annotations_reach_runtime(tmp_path: pathlib.Path) -> None:
    """The reason this is worth more than a second rendering of the DDL.

    `info` is a mapping SQLAlchemy stores and never interprets, so a consumer
    holding the module reads what the model claimed with no Varda installed.
    Until this generator, `varda:additivity` and `varda:semi_additive_over`
    reached no machine-readable output at all.
    """
    loaded = load(RETAIL)
    module = _module(gen_sqlalchemy.generate(loaded), tmp_path, "runtime")
    fact = module.metadata.tables["mart.fct_inventory"]
    assert fact.info["role"] == "FACT"
    assert fact.info["grain_statement"].startswith("one row per")
    measure = fact.c["quantity_on_hand"]
    assert measure.info["additivity"] == "SEMI_ADDITIVE"
    assert measure.info["semi_additive_over"] == ["date_key"]
    assert measure.info["semi_additive_aggregate"] == "LAST"

    date = module.metadata.tables["mart.dim_date"]
    assert [h["name"] for h in date.info["hierarchies"]] == [
        "calendar",
        "fiscal",
    ]


def test_a_description_becomes_a_database_comment(
    tmp_path: pathlib.Path,
) -> None:
    """Where `information_schema` and every BI tool look.

    The DDL writes a description as a `--` comment and the parser throws it
    away. Through this path it is a `COMMENT ON`, and it persists.
    """
    loaded = load(RETAIL)
    module = _module(gen_sqlalchemy.generate(loaded), tmp_path, "comments")
    emitted: list[str] = []

    def record(statement: Any, *_: Any, **__: Any) -> None:
        emitted.append(str(statement.compile(dialect=engine.dialect)))

    engine = sa.create_mock_engine("postgresql://", record)
    module.metadata.create_all(engine)
    comments = [s for s in emitted if s.strip().startswith("COMMENT ON")]
    assert any("COMMENT ON TABLE mart.dim_customer" in c for c in comments)
    assert any("COMMENT ON COLUMN mart.dim_customer" in c for c in comments)


@pytest.mark.parametrize("keys", gen_sql.KEY_MODES)
def test_the_emitted_module_is_already_formatted(
    tmp_path: pathlib.Path, keys: str
) -> None:
    """Generated Python is read by people and lands in somebody's repository.

    A module that reformats on its reader's first commit produces a diff
    nobody asked for, so the generator emits what `ruff format` would. The
    drill paths of the date dimension are what force the wrapping: written
    flat they run to 192 columns. Under each key mode, because a sequence
    is a statement of its own ahead of its table.
    """
    loaded = load(RETAIL)
    source = gen_sqlalchemy.generate(loaded, keys=keys)
    assert max(len(line) for line in source.splitlines()) <= 80
    written = tmp_path / "mart.py"
    written.write_text(source, encoding="utf-8")
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not on PATH")
    # S603: the arguments are a resolved executable, literals, and a path
    # written two lines above into a directory pytest made.
    run = subprocess.run(  # noqa: S603
        [ruff, "format", "--check", "--line-length", "80", str(written)],
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.parametrize("shift", range(0, 70, 3))
def test_a_description_is_the_comment_as_written(
    tmp_path: pathlib.Path, shift: int
) -> None:
    """Every character, as `create_all` sets it on the table and column.

    Re-flowed as prose, a newline became a space, a doubled space one, and
    `operator-facing` came back as `operator- facing` wherever the line
    broke at its hyphen — which is why the hyphen is moved along the line,
    across every place a break can fall.
    """
    described = (
        "An"
        + "x" * shift
        + " operator-facing name of a product.\nA product is what we "
        + 'sell:  one "row" per SKU, and a word-with-hyphens-too at the end.'
    )
    table = dimension(description=described)
    table["attributes"]["d_id"]["description"] = described
    source = gen_sqlalchemy.generate(build(tmp_path, {"DimThing": table}))
    assert max(len(line) for line in source.splitlines()) <= 80
    module = _module(source, tmp_path, f"described_{shift}")
    created = module.metadata.tables["mart.dim_thing"]
    assert created.comment == described
    assert created.c["d_id"].comment == described
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not on PATH")
    # S603: as above.
    written = str(tmp_path / f"described_{shift}.py")
    run = subprocess.run(  # noqa: S603
        [ruff, "format", "--check", "--line-length", "80", written],
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr


def test_a_long_string_in_info_is_wrapped_and_kept(
    tmp_path: pathlib.Path,
) -> None:
    """A string `info` holds is split to fit, and reads back as written.

    `ruff format` cannot split a string, so a long one stayed one line of
    131 columns and the test above, on a model whose strings are short,
    never saw it. Split as a comment is, but every character kept: `info`
    is data a consumer compares. A newline, as `>` leaves at the end of a
    folded string, ended the literal; a double quote was escaped where
    `ruff format` would rather switch quotes.
    """
    statement = (
        'one row per customer per "segment" they belong to, at the moment '
        "the membership was recorded by https://crm.example.org/"
        + "x" * 70
        + "  with two spaces\n"
    )
    schema = yaml.safe_load(RETAIL.read_text(encoding="utf-8"))
    bridge = schema["classes"]["BridgeCustomerSegment"]["annotations"]
    bridge["varda:grain_statement"] = statement
    path = tmp_path / "retail.yaml"
    path.write_text(yaml.safe_dump(schema, sort_keys=False), encoding="utf-8")
    source = gen_sqlalchemy.generate(load(path))
    assert max(len(line) for line in source.splitlines()) <= 80
    module = _module(source, tmp_path, "wrapped")
    table = module.metadata.tables["mart.bridge_customer_segment"]
    assert table.info["grain_statement"] == statement
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not on PATH")
    # S603: as above.
    written = str(tmp_path / "wrapped.py")
    run = subprocess.run(  # noqa: S603
        [ruff, "format", "--check", "--line-length", "80", written],
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr


def test_the_module_imports_nothing_of_vardas() -> None:
    """The consumer installs SQLAlchemy, not Varda.

    A generated artifact that needs its generator at runtime is a dependency
    nobody agreed to, and it would put Varda in the import graph of every
    service that reads the warehouse.
    """
    loaded = load(RETAIL)
    source = gen_sqlalchemy.generate(loaded)
    assert "varda" not in source.replace("Generated by varda", "")
    imports = [
        ln for ln in source.splitlines() if ln.startswith(("import ", "from "))
    ]
    assert imports == ["import sqlalchemy as sa"]


def test_an_unsized_string_is_refused_by_the_ddl_and_not_by_the_module(
    tmp_path: pathlib.Path,
) -> None:
    """Where the two generators are allowed to disagree, and why.

    `VARCHAR(max)` on SQL Server parses and then cannot carry the `UNIQUE` a
    natural key needs, so the DDL refuses it under that dialect. The module
    names no dialect and so has nothing to refuse on — and nothing is lost,
    because the run that would have written a bad `CREATE TABLE` is the run
    the DDL stops, before anything is written.
    """
    model = build(tmp_path, {"DimThing": dimension()})
    with pytest.raises(GenerationError, match="varda:max_length"):
        generate_sql(model, "mart", "sqlserver")
    # And the module does not refuse it, because it names no engine: an
    # unsized string is `VARCHAR` on the engines that have one and
    # SQLAlchemy's business on the ones that do not.
    assert "sa.String()" in gen_sqlalchemy.generate(model)


def test_a_physical_name_python_cannot_bind_still_emits_a_module(
    tmp_path: pathlib.Path,
) -> None:
    """A physical name is a SQL identifier, and SQL quotes what Python cannot.

    `varda:physical_name: class` passed `check` and emitted `class =
    sa.Table(...)`, which does not parse; `metadata` parsed and rebound the
    `MetaData` every later table is attached to. The table keeps its name
    in the database — only the variable it is bound to changes.
    """

    def named(physical: str) -> dict[str, Any]:
        return dimension(
            annotations={
                "varda:role": "DIMENSION",
                "varda:scd": "TYPE_1",
                "varda:physical_name": physical,
            }
        )

    model = build(
        tmp_path,
        {
            "DimA": named("class"),
            "DimB": named("metadata"),
            "DimC": named("my-code"),
            "DimD": named("my_code"),
            "DimE": named("2024_sales"),
        },
    )
    assert codes(model) == set()
    module = _module(gen_sqlalchemy.generate(model), tmp_path, "named")
    assert isinstance(module.metadata, sa.MetaData)
    assert module.sa is sa
    bound = {
        "class_": "class",
        "metadata_": "metadata",
        "my_code_": "my-code",
        "my_code": "my_code",
        "_2024_sales": "2024_sales",
    }
    for variable, physical in bound.items():
        assert getattr(module, variable).name == physical
    assert len(module.metadata.tables) == len(bound)


def test_generation_is_deterministic() -> None:
    """Same model in, same bytes out — the property the whole tree rests on."""
    loaded = load(RETAIL)
    assert gen_sqlalchemy.generate(loaded) == gen_sqlalchemy.generate(loaded)


# ---------------------------------------------------------------------------
# Portability — what only breaks on somebody else's machine
# ---------------------------------------------------------------------------

#: Calls whose default is the *locale's* encoding rather than UTF-8, and
#: which therefore do one thing here and another on Windows.
TEXT_CALLS = frozenset({"open", "read_text", "write_text"})


def _unencoded(path: pathlib.Path) -> list[int]:
    """Give the lines in one file that read or write text without saying how.

    A binary `open` is not a finding: it names no encoding because it
    decodes nothing. The mode is only consulted for `open`, since the first
    argument to `write_text` is the payload and a string holding a `b` is
    not a mode.
    """
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call) or any(
            k.arg == "encoding" for k in node.keywords
        ):
            continue
        name = getattr(node.func, "attr", None) or getattr(node.func, "id", "")
        mode = node.args[0] if node.args else None
        binary = (
            name == "open"
            and isinstance(mode, ast.Constant)
            and "b" in str(mode.value)
        )
        decodes = (name in TEXT_CALLS and not binary) or (
            name == "run"
            and any(
                k.arg in {"text", "universal_newlines"} for k in node.keywords
            )
        )
        if decodes:
            found.append(node.lineno)
    return found


def test_every_text_call_names_its_encoding() -> None:
    """`write_text` with no encoding writes cp1252 on Windows.

    `Path.write_text` and `subprocess.run(text=True)` both default to the
    locale's encoding, which is UTF-8 on the machines this was written on
    and cp1252 on `windows-latest`. The emitted SQLAlchemy module's header
    carries an em dash; written through the default it became byte 0x97,
    and both the import machinery and `ruff format` read a `.py` file as
    UTF-8. Eleven tests failed on Windows and nowhere else.

    Walked rather than listed, for the reason
    `test_every_cached_lookup_is_reset` is: the next such call gets written
    by somebody who has never seen this failure, and a Windows runner is a
    slow way to find out.
    """
    faults = {
        str(path.relative_to(ROOT)): lines
        for folder in ("src/varda", "tests", "scripts")
        for path in sorted((ROOT / folder).glob("*.py"))
        if (lines := _unencoded(path))
    }
    assert not faults


# ---------------------------------------------------------------------------
# The public boundary — what an extension is entitled to import
# ---------------------------------------------------------------------------


def test_an_extension_needs_nothing_but_the_interface_module(
    tmp_path: pathlib.Path,
) -> None:
    """A rule can be written against `varda.ext` alone.

    Four places said so — this module's own fixture among them — while
    `Finding` and `RuleSet` lived in `varda.rules`, so the claim was false
    in exactly the arrangement it was making a promise about. Written here
    with the imports the documentation shows, so the page and the package
    fail together or not at all.
    """
    rs = ext_module.RuleSet(tag="BND")
    rs.rule("BND001", "error", "Everything a rule needs is in varda.ext")(
        lambda m: iter([ext_module.Finding(t, "reported") for t in m.tables])
    )
    ext = _bare("bnd", "bnd", rule_tag="BND", rules=rs)
    model = build(tmp_path, {"DimThing": dimension()}, extensions=[ext])
    assert "BND001" in {f.code for f in findings(model)}


def _varda_imports(path: pathlib.Path) -> set[str]:
    """Name every `varda` module a file imports, type-only imports included."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = {
        str(node.module)
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith("varda")
    }
    modules |= {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name.startswith("varda")
    }
    return modules


def test_the_worked_example_imports_only_the_interface_module() -> None:
    """The fixture is held to the sentence it is there to demonstrate.

    Read rather than asserted in prose, because prose is what failed: the
    fixture's docstring claimed this while the line twelve below it
    contradicted the claim, and nothing anywhere could tell. This is the
    narrow form of the conformance scan `SPEC.md` puts on the roadmap, run
    against the one extension this repository ships.

    Type-only imports included. The types a rule is annotated with — the
    `Model` it walks, the `Finding` it yields — are `varda.ext`'s too, so
    the promise holds for the type checker as well as at runtime.
    """
    fixture = ROOT / "tests" / "fixtures" / "acme_ext" / "__init__.py"
    assert _varda_imports(fixture) == {"varda.ext"}


# ---------------------------------------------------------------------------
# Rules that raise — somebody else's code failing inside this one
# ---------------------------------------------------------------------------


def _exploding(tag: str = "BOOM") -> RuleSet:
    """Build a rule set whose one rule raises when it is run."""

    def boom(_model: Model) -> Iterator[Finding]:
        msg = "an index this rule assumed"
        raise IndexError(msg)
        yield  # pragma: no cover — unreachable, and what makes this a rule

    rs = RuleSet(tag=tag)
    rs.rule(f"{tag}101", "error", "A rule with a bug in it")(boom)
    return rs


def test_a_rule_that_raises_names_itself_and_the_extension_that_shipped_it(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Flag a failing rule the way a failing generator is already flagged.

    `_collect` has wrapped generators since 0.1 on the argument that the
    CLI's job is to name the culprit rather than hand over a traceback
    through somebody else's code. The checking path had no such guard, and
    it is the path that runs on every pull request.
    """
    model_path = tmp_path / "t.yaml"
    build(tmp_path, {"DimThing": dimension()})
    boom = Registry.of(
        _bare("boom", "boom", rule_tag="BOOM", rules=_exploding())
    )
    assert cli.main(["check", str(model_path)], registry=boom) == 1
    err = capsys.readouterr().err
    assert "BOOM101" in err
    assert "boom" in err
    assert "IndexError" in err
    assert "Traceback" not in err


def test_a_rule_that_raises_stops_a_run_rather_than_reporting_less() -> None:
    """The other option was to skip it, and it is worse.

    A rule that cannot run is a check that is not happening. Reporting the
    rules that survived and exiting zero is the tool saying a model
    conforms when part of the question was never asked — which is the
    failure `varda check` exists to prevent.
    """
    model = load(
        RETAIL, _bare("boom", "boom", rule_tag="BOOM", rules=_exploding())
    )
    with pytest.raises(RuleError, match="BOOM101"):
        findings(model)


def test_a_rule_that_raises_leaves_no_artifacts_behind(
    tmp_path: pathlib.Path,
) -> None:
    """Generation validates first, so the guard reaches it too.

    The same property `test_generate_fails_closed` asserts for a generator
    that raises, for the layer above it: nothing is written, because
    nothing got as far as being generated.
    """
    out = tmp_path / "out"
    code = cli.main(
        ["generate", str(RETAIL), "--out", str(out)],
        registry=Registry.of(
            _bare("boom", "boom", rule_tag="BOOM", rules=_exploding())
        ),
    )
    assert code == 1
    assert not out.exists()


#: A model that breaks as much as one model can, so the walk below meets as
#: many `Finding(...)` sites as possible. Not an example of anything.
_EVERYTHING_WRONG: dict[str, Any] = {
    "FctNoGrain": {
        "annotations": {"varda:role": "FACT"},
        "attributes": {
            "d_key": {
                "range": "integer",
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": "Nowhere",
                },
            },
            "amount": {
                "range": "decimal",
                "annotations": {"varda:role": "MEASURE"},
            },
            "orphan": {},
        },
    },
    "DimBad": {
        "annotations": {
            "varda:role": "DIMENSION",
            "varda:scd": "TYPE_2",
            "varda:hierarchies": [
                {"name": "h", "levels": ["missing_level"]},
            ],
        },
        "attributes": {
            "d_key": {
                "range": "integer",
                "annotations": {"varda:role": "SURROGATE_KEY"},
            },
            "valid_to": {
                "range": "datetime",
                "annotations": {"varda:role": "VERSION_END"},
            },
        },
        "unique_keys": {"nothing": {"unique_key_slots": ["not_a_column"]}},
    },
    "Dim_Bad": {
        "annotations": {"varda:role": "DIMENSION"},
        "attributes": {
            "d_key": {
                "range": "integer",
                "annotations": {"varda:role": "SURROGATE_KEY"},
            },
            "nk": {"required": True, "annotations": {"varda:role": "NAT_KEY"}},
        },
    },
}


def test_every_finding_names_a_table_the_model_has(
    tmp_path: pathlib.Path,
) -> None:
    """A finding names its table, by object and in the text a reader sees.

    The subject is an element now, so the engine reads its table directly
    rather than out of a string. What a reader sees is still the text, and
    it still leads with the table: a table is its own name, and a column, a
    hierarchy and a unique key are all rendered `Table.thing`. Provoked
    against a model that fails widely, so the sixty-odd `Finding(...)` sites
    are covered by what they emit rather than by being listed here.
    """
    model = build(tmp_path, _EVERYTHING_WRONG)
    found = findings(model)
    unattributed = sorted(
        f"{f.code}: {f.subject}"
        for f in found
        if isinstance(f.subject, Enumeration | PermissibleValue | Place)
        or table_of(f.subject) not in model.tables
        or str(f.subject).split(".", 1)[0] != table_of(f.subject).name
    )
    assert not unattributed
    # A lower bound, so the model above cannot quietly stop provoking
    # anything and leave the walk with nothing to walk.
    assert len({f.code for f in found}) >= 15


# ---------------------------------------------------------------------------
# Less repetition — a foreign key's role, a table's default additivity
# ---------------------------------------------------------------------------


def _untyped_key(**annotations: Any) -> dict[str, Any]:
    """Build `_sale`'s fact with its key's role replaced by ``annotations``."""
    fact = _sale("DimShared")
    key = fact["attributes"]["d_key"]
    key["annotations"] = {"varda:references": "DimShared", **annotations}
    return fact


def test_a_column_naming_a_table_is_a_foreign_key_without_saying_so(
    tmp_path: pathlib.Path,
) -> None:
    """`varda:references` says it; the role said it a second time.

    Only a foreign key may name a table, so the role is not in doubt, and
    the model generates exactly as it does with the role written out.
    """
    bare = build(
        tmp_path, {"DimShared": dimension(), "FctSale": _untyped_key()}
    )
    table = bare.table("FctSale")
    assert table is not None
    key = table.column("d_key")
    assert key is not None
    assert key.role == "FOREIGN_KEY"
    assert "V102" not in codes(bare)
    spelled = build(
        tmp_path,
        {
            "DimShared": dimension(),
            "FctSale": _untyped_key(**{"varda:role": "FOREIGN_KEY"}),
        },
    )
    assert codes(bare) == codes(spelled)
    assert generate_sql(bare) == generate_sql(spelled)
    assert "FOREIGN KEY" in generate_sql(bare)


@pytest.mark.parametrize("role", ["ATTRIBUTE", "DEGENERATE_DIMENSION"])
def test_only_a_foreign_key_references_a_table(
    tmp_path: pathlib.Path, role: str
) -> None:
    """V410: half a foreign key used to pass.

    The module's `info` said the column joins the table, the DDL declared
    no key, and the assertions checked none, with nothing reported.
    """
    fact = _untyped_key(**{"varda:role": role})
    fact["attributes"]["store"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": "DimShared",
        },
    }
    model = build(tmp_path, {"DimShared": dimension(), "FctSale": fact})
    found = [f for f in findings(model) if f.code == "V410"]
    assert [str(f.subject) for f in found] == ["FctSale.d_key"]
    assert found[0].message.startswith(
        f"varda:references on a column whose role is {role}; only a "
        "FOREIGN_KEY references"
    )


def test_a_column_with_neither_role_nor_target_still_needs_a_role(
    tmp_path: pathlib.Path,
) -> None:
    """V102 is unchanged for every column that does not name a table."""
    fact = _sale("DimShared")
    del fact["attributes"]["order_id"]["annotations"]["varda:role"]
    model = build(tmp_path, {"DimShared": dimension(), "FctSale": fact})
    assert [str(f.subject) for f in findings(model) if f.code == "V102"] == [
        "FctSale.order_id"
    ]


def _positions(**table: Any) -> dict[str, Any]:
    """Build a snapshot fact of positions and ratios, most unclassified."""
    fact = _sale("DimShared")
    fact["annotations"].update(table)
    measure = {"range": "float", "annotations": {"varda:role": "MEASURE"}}
    fact["attributes"]["amount"] = dict(measure)
    fact["attributes"]["ratio"] = dict(measure)
    fact["attributes"]["count"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "ADDITIVE",
        },
    }
    return fact


def test_a_table_may_make_its_unclassified_measures_non_additive(
    tmp_path: pathlib.Path,
) -> None:
    """For a table of 500 positions and coefficients, one line, not 500.

    A measure's own additivity still wins, and each one reads as an
    ordinary additivity to every rule and generator; only the docs page
    says where it came from.
    """
    model = build(
        tmp_path,
        {
            "DimShared": dimension(),
            "FctSale": _positions(
                **{"varda:default_additivity": "NON_ADDITIVE"}
            ),
        },
    )
    assert "V701" not in codes(model)
    table = model.table("FctSale")
    assert table is not None
    amount, ratio, count = (
        table.column(n) for n in ("amount", "ratio", "count")
    )
    assert amount is not None
    assert ratio is not None
    assert count is not None
    assert amount.additivity == ratio.additivity == "NON_ADDITIVE"
    assert amount.additivity_from_table
    assert count.additivity == "ADDITIVE"
    assert not count.additivity_from_table
    page = generate_docs(model)
    assert "never sum; recompute from components (the table's default)" in page
    assert page.count("(the table's default)") == 2
    source = gen_sqlalchemy.generate(model)
    module = _module(source, tmp_path, "positions")
    created = module.metadata.tables["mart.fct_sale"]
    assert created.c["ratio"].info["additivity"] == "NON_ADDITIVE"


@pytest.mark.parametrize("default", ["ADDITIVE", "SEMI_ADDITIVE"])
def test_a_default_that_would_let_a_measure_be_summed_is_refused(
    tmp_path: pathlib.Path, default: str
) -> None:
    """V711, and not applied, so V701 still names each measure.

    Under ADDITIVE a balance nobody classified is summed across time; under
    SEMI_ADDITIVE a ratio across everything else.
    """
    model = build(
        tmp_path,
        {
            "DimShared": dimension(),
            "FctSale": _positions(**{"varda:default_additivity": default}),
        },
    )
    said = sorted((f.code, str(f.subject)) for f in findings(model))
    assert ("V711", "FctSale") in said
    assert ("V701", "FctSale.amount") in said
    assert ("V701", "FctSale.ratio") in said
    table = model.table("FctSale")
    assert table is not None
    amount = table.column("amount")
    assert amount is not None
    assert amount.additivity is None


def test_a_default_additivity_belongs_on_a_fact_or_bridge(
    tmp_path: pathlib.Path,
) -> None:
    """V104, as `fact_type` on a dimension is; and V002 for a bad value."""
    misplaced = dimension()
    misplaced["annotations"]["varda:default_additivity"] = "NON_ADDITIVE"
    model = build(tmp_path, {"DimThing": misplaced})
    assert [f.code for f in findings(model)] == ["V104"]
    bogus = build(
        tmp_path,
        {
            "DimShared": dimension(),
            "FctSale": _positions(**{"varda:default_additivity": "SUMMED"}),
        },
    )
    assert "V002" in codes(bogus)
    assert "V711" not in codes(bogus)


# ---------------------------------------------------------------------------
# Bounds — LinkML's minimum_value and maximum_value, on numbers
# ---------------------------------------------------------------------------


def _bounded(
    tmp_path: pathlib.Path,
    rng: str = "decimal",
    types: dict[str, Any] | None = None,
    **bounds: Any,
) -> Model:
    """Load a fact whose measure `share` has these bounds and this range.

    ``types`` are declared in the schema, for a bound given on a type.
    """
    fact = _sale("DimShared")
    fact["attributes"]["share"] = {
        "range": rng,
        **bounds,
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "NON_ADDITIVE",
            "varda:precision": 20,
            "varda:scale": 4,
        },
    }
    if rng not in {"decimal", *(types or {})}:
        fact["attributes"]["share"]["annotations"] = {"varda:role": "ATTRIBUTE"}
    schema = yaml.safe_load(
        _schema("t", {"DimShared": dimension(), "FctSale": fact}, [])
    )
    if types:
        schema["types"] = types
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(schema), encoding="utf-8")
    return load(path)


def test_a_bound_is_a_check_the_database_keeps(
    tmp_path: pathlib.Path,
) -> None:
    """Under `enforced`, where the engine has `CHECK`; refused at the insert.

    The bounds used to reach no file at all, so the model said a share
    lies between 0 and 1 and every generated table took 7.
    """
    model = _bounded(tmp_path, minimum_value=0, maximum_value=1)
    ddl = generate_sql(model, "mart", "duckdb")
    assert 'CHECK ("share" BETWEEN 0 AND 1)' in ddl
    con = duckdb.connect()
    con.execute(ddl)
    con.execute("insert into mart.dim_shared (d_key, d_id) values (1, 'x')")
    con.execute(
        "insert into mart.fct_sale (d_key, order_id, share) "
        "values (1, 'a', 0.5)"
    )
    with pytest.raises(duckdb.ConstraintException):
        con.execute(
            "insert into mart.fct_sale (d_key, order_id, share) "
            "values (1, 'b', 7)"
        )
    assert generate_docs(model).count("between 0 and 1") == 1


@pytest.mark.parametrize(
    ("dialect", "level", "why"),
    [
        ("duckdb", "asserted", "this level leaves it to the loader"),
        ("snowflake", "enforced", "snowflake has no CHECK constraint"),
    ],
)
def test_a_bound_left_to_the_loader_is_queried_and_said(
    tmp_path: pathlib.Path, dialect: str, level: str, why: str
) -> None:
    """As a code list is: a comment in the DDL, a query in the assertions.

    The query counts the rows outside, at every level, and finds them.
    """
    model = _bounded(tmp_path, minimum_value=0, maximum_value=1)
    ddl = generate_sql(model, "mart", dialect, level)
    assert "BETWEEN" not in ddl
    assert f"-- share lies between 0 and 1; {why}, so the" in ddl
    con = duckdb.connect()
    con.execute(generate_sql(model, "mart", "duckdb", "asserted"))
    con.execute(
        "insert into mart.fct_sale (d_key, order_id, share) values "
        "(1, 'a', 0.5), (1, 'b', 7), (1, 'c', -1), (1, 'd', null)"
    )
    script = generate_assertions(model)
    [query] = [q for q in script.split(";") if '"outside"' in q]
    assert "-- fct_sale: share lies between 0 and 1" in query
    assert con.execute(query).fetchall() == [(2,)]


@pytest.mark.parametrize(
    ("bounds", "check", "words"),
    [
        ({"minimum_value": 0}, '"share" >= 0', "at least 0"),
        ({"maximum_value": 100}, '"share" <= 100', "at most 100"),
        (
            {"minimum_value": 0.1, "maximum_value": "99999999999999.99"},
            '"share" BETWEEN 0.1 AND 99999999999999.99',
            "between 0.1 and 99999999999999.99",
        ),
    ],
)
def test_a_bound_is_one_side_or_both_and_kept_as_written(
    tmp_path: pathlib.Path,
    bounds: dict[str, Any],
    check: str,
    words: str,
) -> None:
    """0.1 is 0.1, not its binary neighbour; a quoted bound is exact.

    A bound with more digits than a float keeps is written as text, which
    is what keeps it whole on its way from the YAML to the database.
    """
    model = _bounded(tmp_path, **bounds)
    assert f"CHECK ({check})" in generate_sql(model)
    assert words in generate_docs(model)


def test_a_bound_on_a_type_bounds_every_column_of_it(
    tmp_path: pathlib.Path,
) -> None:
    """Declared once on `share`, which SchemaView does not hand on.

    The nearest declaration wins, so a column may narrow its type's.
    """
    share = {
        "share": {
            "typeof": "decimal",
            "uri": "xsd:decimal",
            "base": "Decimal",
            "minimum_value": 0,
            "maximum_value": 1,
        }
    }
    model = _bounded(tmp_path, rng="share", types=share)
    assert 'CHECK ("share" BETWEEN 0 AND 1)' in generate_sql(model)
    narrowed = _bounded(tmp_path, rng="share", types=share, maximum_value=0.5)
    assert 'CHECK ("share" BETWEEN 0 AND 0.5)' in generate_sql(narrowed)


def test_the_module_checks_a_bound_as_the_ddl_does(
    tmp_path: pathlib.Path,
) -> None:
    """The same CHECK at each level, built by SQLAlchemy, and `info` says it.

    `info` holds the bounds at every level, the one place left that says
    them under `asserted`.
    """
    model = _bounded(tmp_path, minimum_value=0, maximum_value=0.25)
    for level in gen_sql.LEVELS:
        theirs = duckdb.connect()
        theirs.execute(generate_sql(model, "mart", "duckdb", level))
        source = gen_sqlalchemy.generate(model, level=level)
        module = _module(source, tmp_path, f"bounded_{level}")
        column = module.metadata.tables["mart.fct_sale"].c["share"]
        assert column.info["minimum_value"] == 0
        assert column.info["maximum_value"] == 0.25
        path = tmp_path / f"bounded_{level}.duckdb"
        engine = sa.create_engine(f"duckdb:///{path}")
        try:
            with engine.begin() as db:
                db.execute(sa.text("create schema mart"))
            module.metadata.create_all(engine)
        finally:
            engine.dispose()
        assert _duckdb_catalog(theirs) == _duckdb_catalog(
            duckdb.connect(str(path))
        )


def test_a_module_with_a_long_bound_is_already_formatted(
    tmp_path: pathlib.Path,
) -> None:
    """A bound that is not whole is SQL text, and a long call is exploded."""
    fact = _sale("DimShared")
    fact["attributes"]["a_rather_long_measure_name_for_a_coefficient"] = {
        "range": "decimal",
        "minimum_value": "-0.000001",
        "maximum_value": "99999999999999.99",
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "NON_ADDITIVE",
        },
    }
    model = build(tmp_path, {"DimShared": dimension(), "FctSale": fact})
    source = gen_sqlalchemy.generate(model)
    assert 'sa.literal_column("99999999999999.99")' in source
    assert max(len(line) for line in source.splitlines()) <= 80
    written = tmp_path / "long_bound.py"
    written.write_text(source, encoding="utf-8")
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not on PATH")
    # S603: as above.
    run = subprocess.run(  # noqa: S603
        [ruff, "format", "--check", "--line-length", "80", str(written)],
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.parametrize(
    ("bounds", "said"),
    [
        (
            {"maximum_value": "ten"},
            "maximum_value is 'ten', which is not a number",
        ),
        (
            {"minimum_value": 5, "maximum_value": 1},
            "minimum_value 5 is above maximum_value 1; no value satisfies",
        ),
    ],
)
def test_a_bound_that_cannot_be_checked_is_refused(
    tmp_path: pathlib.Path, bounds: dict[str, Any], said: str
) -> None:
    """V806, and no `CHECK` under `--force`: none that no row could meet."""
    model = _bounded(tmp_path, **bounds)
    [found] = [f for f in findings(model) if f.code == "V806"]
    assert said in found.message
    assert "BETWEEN" not in generate_sql(model)


@pytest.mark.parametrize("rng", ["string", "date"])
def test_a_bound_on_anything_but_a_number_is_said_to_be_unchecked(
    tmp_path: pathlib.Path, rng: str
) -> None:
    """V807: a warning, because LinkML allows it and Varda does not check it.

    Text orders by the database's collation; a date's literal is spelled
    differently on every engine. Neither reaches a file, and that is said.
    """
    model = _bounded(tmp_path, rng=rng, minimum_value="2000-01-01")
    [found] = [f for f in findings(model) if f.code == "V807"]
    assert found.message.startswith(
        f"minimum_value on a {rng} column appears in no generated file"
    )
    assert "2000-01-01" not in generate_sql(model, "mart", "duckdb")


# ---------------------------------------------------------------------------
# --checks — a CHECK apart from the level
# ---------------------------------------------------------------------------


def test_checks_can_be_enforced_without_the_keys(
    tmp_path: pathlib.Path,
) -> None:
    """`asserted` with `--checks enforced`: each CHECK, and no index.

    The case reported: a mart at `asserted` because `UNIQUE` and `FOREIGN
    KEY` are indexes a bulk load pays for, losing the `CHECK (value >= 0)`
    its tables had, which needs none. DuckDB refuses the row it refused.
    """
    model = _bounded(tmp_path, minimum_value=0)
    ddl = generate_sql(model, "mart", "duckdb", "asserted", checks="enforced")
    assert "-- Constraints: asserted\n-- Checks: enforced\n" in ddl
    assert 'CHECK ("share" >= 0)' in ddl
    assert "    UNIQUE" not in ddl
    assert "    FOREIGN KEY" not in ddl
    assert "-- share lies" not in ddl
    con = duckdb.connect()
    con.execute(ddl)
    with pytest.raises(duckdb.ConstraintException):
        con.execute(
            "insert into mart.fct_sale (d_key, order_id, share) "
            "values (1, 'a', -1)"
        )
    codes = generate_sql(
        coded(tmp_path), "mart", "duckdb", "asserted", checks="enforced"
    )
    assert 'CHECK ("mode" IN (' in codes


def test_checks_can_be_left_to_the_assertions_under_enforced(
    tmp_path: pathlib.Path,
) -> None:
    """The other way: keys enforced, each CHECK a query.

    For a code list an ontology owns. DuckDB can neither add nor drop a
    CHECK once the table exists, so a list that changes is easier to follow
    as a query, and that should not cost the keys. The comment says why
    the CHECK is not there, as it does under a weaker level.
    """
    model = _bounded(tmp_path, minimum_value=0)
    ddl = generate_sql(model, "mart", "duckdb", checks="asserted")
    assert "-- Constraints: enforced\n-- Checks: asserted\n" in ddl
    assert "CHECK" not in ddl
    assert "    FOREIGN KEY" in ddl
    assert "-- share lies at least 0; checks are asserted, left to the" in ddl
    assert "lies at least 0" in generate_assertions(model)


@pytest.mark.parametrize(
    ("level", "checks"),
    [("enforced", "enforced"), ("asserted", "asserted"), ("none", "asserted")],
)
def test_checks_as_the_level_has_them_change_nothing(
    tmp_path: pathlib.Path, level: str, checks: str
) -> None:
    """Spelled out, the level's own answer generates what it always did.

    So a project that writes `checks` into `varda.toml` to be explicit
    gets no diff, and no header line saying what the level already says.
    """
    model = _bounded(tmp_path, minimum_value=0)
    for dialect in ("duckdb", "snowflake"):
        plain = generate_sql(model, "mart", dialect, level)
        assert generate_sql(model, "mart", dialect, level, checks=checks) == (
            plain
        )
        assert "-- Checks:" not in plain
    assert gen_sqlalchemy.generate(
        model, level=level, checks=checks
    ) == gen_sqlalchemy.generate(model, level=level)


def test_snowflake_has_no_check_whatever_checks_say(
    tmp_path: pathlib.Path,
) -> None:
    """Named in the header, and the comment says why there is none."""
    model = _bounded(tmp_path, minimum_value=0)
    ddl = generate_sql(
        model, "mart", "snowflake", "asserted", checks="enforced"
    )
    assert "-- Checks: enforced" in ddl
    assert "CHECK (" not in ddl
    assert "-- share lies at least 0; snowflake has no CHECK constraint" in ddl


@pytest.mark.parametrize("checks", gen_sql.CHECK_LEVELS)
@pytest.mark.parametrize("level", gen_sql.LEVELS)
def test_the_module_and_the_ddl_agree_on_checks(
    tmp_path: pathlib.Path, level: str, checks: str
) -> None:
    """Every level with each answer, built by SQLAlchemy, compared on DuckDB.

    A code list and a bound, the two things `--checks` decides.
    """
    for name, model in (
        ("bounded", _bounded(tmp_path, minimum_value=0, maximum_value=1)),
        ("coded", coded(tmp_path)),
    ):
        theirs = duckdb.connect()
        theirs.execute(
            generate_sql(model, "mart", "duckdb", level, checks=checks)
        )
        source = gen_sqlalchemy.generate(model, level=level, checks=checks)
        assert ("Checks: " in source) == (
            (checks == "enforced") != (level == "enforced")
        )
        module = _module(source, tmp_path, f"{name}_{level}_{checks}")
        path = tmp_path / f"{name}_{level}_{checks}.duckdb"
        engine = sa.create_engine(f"duckdb:///{path}")
        try:
            with engine.begin() as db:
                db.execute(sa.text("create schema mart"))
            module.metadata.create_all(engine)
        finally:
            engine.dispose()
        built = _duckdb_catalog(duckdb.connect(str(path)))
        assert _duckdb_catalog(theirs) == built
        declared = [c for c in built[1] if c[1] == "CHECK"]
        assert bool(declared) == (checks == "enforced")
        if name == "coded":
            table = module.metadata.tables["mart.dim_shipment"]
            unchecked = table.info.get("codes_unenforced", [])
            assert unchecked == ([] if checks == "enforced" else ["mode"])


def test_an_unknown_check_level_is_refused(tmp_path: pathlib.Path) -> None:
    """Naming the two there are, as an unknown constraint level does."""
    model = _bounded(tmp_path, minimum_value=0)
    with pytest.raises(
        gen_sql.GenerationError,
        match=r"unknown check level 'none'\. Known levels: enforced, asserted",
    ):
        generate_sql(model, checks="none")


def test_checks_are_an_option_and_a_flag(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """In `[options]`, so `generate` and `verify` share it; a flag overrides.

    The retail example bounds `allocation_factor`, so the run shows it.
    """
    body = '[options]\nconstraints = "asserted"\nchecks = "enforced"\n'
    monkeypatch.setenv("VARDA_CONFIG", str(write_config(tmp_path, body)))
    out = tmp_path / "out"
    args = [str(RETAIL), "--out", str(out), "--dialect", "duckdb"]
    assert cli.main(["generate", *args]) == 0
    ddl = (out / "sql" / "mart.sql").read_text(encoding="utf-8")
    assert "-- Checks: enforced" in ddl
    assert 'CHECK ("allocation_factor" BETWEEN 0 AND 1)' in ddl
    assert cli.main(["verify", *args]) == 0
    capsys.readouterr()
    assert cli.main(["verify", *args, "--checks", "asserted"]) == 1
    assert f"{out / 'sql' / 'mart.sql'} differs" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Column order — as LinkML induces it, or by rank
# ---------------------------------------------------------------------------


def _mixed(
    tmp_path: pathlib.Path,
    usage: dict[str, Any] | None = None,
    **slot: Any,
) -> Model:
    """Load a fact reusing a schema-level slot beside its own attributes.

    ``usage`` is the fact's ``slot_usage``; ``slot`` goes on the shared
    `store_key` slot itself, for every table that uses it.
    """
    fact = _sale("DimShared")
    fact["attributes"] = {
        "sale_id": {
            "range": "integer",
            "annotations": {"varda:role": "DEGENERATE_DIMENSION"},
        },
        **fact["attributes"],
    }
    fact["slots"] = ["store_key"]
    if usage:
        fact["slot_usage"] = usage
    # Unsorted, the dumper's default, because the order written is the
    # order LinkML induces: the subject here.
    schema: dict[str, Any] = {
        "id": "https://example.org/t",
        "name": "t",
        "prefixes": {
            "linkml": "https://w3id.org/linkml/",
            "varda": "https://w3id.org/varda/",
        },
        "default_prefix": "t",
        "default_range": "string",
        "imports": ["linkml:types"],
        "classes": {"DimShared": dimension(), "FctSale": fact},
    }
    schema["slots"] = {
        "store_key": {
            "range": "integer",
            "annotations": {
                "varda:role": "FOREIGN_KEY",
                "varda:references": "DimShared",
            },
            **slot,
        }
    }
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(schema, sort_keys=False), encoding="utf-8")
    return load(path)


def _order(model: Model, table: str = "FctSale") -> list[str]:
    found = model.table(table)
    assert found is not None
    return [c.name for c in found.columns]


def test_a_reused_slot_comes_before_every_attribute_beside_it(
    tmp_path: pathlib.Path,
) -> None:
    """LinkML induces `slots:` before `attributes:`.

    And a model ranking nothing keeps that order, the one it always had.
    """
    assert _order(_mixed(tmp_path)) == [
        "store_key",
        "sale_id",
        "d_key",
        "order_id",
        "amount",
    ]


def test_a_rank_puts_a_column_where_the_model_says(
    tmp_path: pathlib.Path,
) -> None:
    """Ranked first, lowest first; the rest after, in the induced order.

    So ranking the first two is enough to keep a table `id`-first with the
    reused key second, and every generator follows: the DDL and the module
    are built from one column list.
    """
    model = _mixed(tmp_path, {"sale_id": {"rank": 1}, "store_key": {"rank": 2}})
    assert _order(model) == [
        "sale_id",
        "store_key",
        "d_key",
        "order_id",
        "amount",
    ]
    ddl = generate_sql(model)
    body = ddl.split('CREATE TABLE "mart"."fct_sale" (')[1]
    assert (
        body.index('"sale_id"')
        < body.index('"store_key"')
        < body.index('"d_key"')
    )
    module = _module(gen_sqlalchemy.generate(model), tmp_path, "ranked")
    assert list(module.metadata.tables["mart.fct_sale"].c.keys()) == _order(
        model
    )


def test_a_rank_on_the_slot_holds_in_every_table_using_it(
    tmp_path: pathlib.Path,
) -> None:
    """On the slot itself, not in one class's `slot_usage`."""
    model = _mixed(tmp_path, rank=1)
    assert _order(model)[0] == "store_key"
    moved = _mixed(tmp_path, {"store_key": {"rank": 3}}, rank=1)
    assert _order(moved)[0] == "store_key"


def test_a_rank_of_zero_is_a_rank_and_a_tie_keeps_the_induced_order(
    tmp_path: pathlib.Path,
) -> None:
    """SchemaView's own ordering reads `rank or inf`, losing a rank of 0."""
    model = _mixed(
        tmp_path,
        {"amount": {"rank": 0}, "order_id": {"rank": 5}, "d_key": {"rank": 5}},
    )
    assert _order(model) == [
        "amount",
        "d_key",
        "order_id",
        "store_key",
        "sale_id",
    ]


# ---------------------------------------------------------------------------
# Imports — when a model is more than one file
# ---------------------------------------------------------------------------


def _schema(name: str, classes: dict[str, Any], imports: list[str]) -> str:
    return str(
        yaml.safe_dump(
            {
                "id": f"https://example.org/{name}",
                "name": name,
                "prefixes": {
                    "linkml": "https://w3id.org/linkml/",
                    "varda": "https://w3id.org/varda/",
                },
                "default_prefix": name,
                "default_range": "string",
                "imports": ["linkml:types", *imports],
                "classes": classes,
            }
        )
    )


def two_files(
    tmp_path: pathlib.Path,
    local: dict[str, Any],
    shared: dict[str, Any],
) -> pathlib.Path:
    """Write a mart that imports a second schema, and return the mart's path.

    Two files because that is the whole subject. A conformed dimension is
    declared once and imported by every mart that uses it, which is what
    `imports:` is for and what a dimensional tool should expect to meet.
    """
    (tmp_path / "shared.yaml").write_text(
        _schema("shared", shared, []), encoding="utf-8"
    )
    path = tmp_path / "mart.yaml"
    path.write_text(_schema("mart", local, ["shared"]), encoding="utf-8")
    return path


def _loaded(path: pathlib.Path) -> Model:
    return load(path)


def test_an_imported_class_is_a_table_of_this_model(
    tmp_path: pathlib.Path,
) -> None:
    """It is emitted into this model's DDL, so it is checked as one.

    The alternative — skipping what another schema declares — passes a
    model whose generated file creates a fact with a foreign key to a table
    the file never creates.
    """
    path = two_files(
        tmp_path, {"DimLocal": dimension()}, {"DimShared": dimension()}
    )
    model = _loaded(path)
    assert [t.name for t in model.tables] == ["DimLocal", "DimShared"]
    assert model.table("DimShared") is not None


def test_a_finding_says_which_file_declared_the_subject(
    tmp_path: pathlib.Path,
) -> None:
    """Flag whose fault a finding is, which the output could not say.

    A shared schema's error failed every mart importing it, in a message
    naming a class that appears in none of the files the reader has open.
    """
    broken = dimension()
    del broken["attributes"]["d_id"]  # V302: no natural key
    path = two_files(tmp_path, {"DimLocal": dimension()}, {"DimShared": broken})
    found = [f for f in findings(_loaded(path)) if f.code == "V302"]
    assert [str(f.subject) for f in found] == ["DimShared"]
    assert found[0].origin == "shared.yaml"
    assert "imported from shared.yaml" in str(found[0])


def test_a_finding_against_this_file_carries_no_origin(
    tmp_path: pathlib.Path,
) -> None:
    """A model in one file reads exactly as it did.

    The common case, every transcript in the documentation, and the reason
    the origin is empty rather than always stated.
    """
    broken = dimension()
    del broken["attributes"]["d_id"]
    model = build(tmp_path, {"DimThing": broken})
    found = [f for f in findings(model) if f.code == "V302"]
    assert found
    assert all(f.origin == "" for f in found)
    assert "imported from" not in str(found[0])


def test_skipping_imported_findings_keeps_every_rule_looking_at_them(
    tmp_path: pathlib.Path,
) -> None:
    """The flag drops reports, never tables.

    The distinction is the whole design. A physical name colliding with an
    imported table, a foreign key naming a class that does not exist and a
    level reaching through a key into another schema are all faults of
    *this* model that only a rule seeing both files can find.
    """
    broken = dimension()
    del broken["attributes"]["d_id"]
    path = two_files(tmp_path, {"DimLocal": dimension()}, {"DimShared": broken})
    model = _loaded(path)

    assert "V302" in {f.code for f in findings(model)}
    assert not findings(model, skip_imported=True)
    # Still two tables, and the generator still emits both.
    assert len(model.tables) == 2


def test_a_collision_with_an_imported_table_is_reported_against_this_one(
    tmp_path: pathlib.Path,
) -> None:
    """The one rule whose subject had to move.

    V801 named the first colliding class in sorted order, which for an
    imported one is a fault filed under the schema that was there first —
    and `--skip-imported` would then hide a name this model chose. The
    message still names both.
    """
    path = two_files(
        tmp_path,
        {"Dim_Shared": dimension()},  # derives dim_shared, same as DimShared
        {"DimShared": dimension()},
    )
    model = _loaded(path)
    found = [f for f in findings(model) if f.code == "V801"]
    assert [str(f.subject) for f in found] == ["Dim_Shared"]
    assert "DimShared" in found[0].message
    assert found[0].origin == ""
    assert "V801" in {f.code for f in findings(model, skip_imported=True)}


def test_the_summary_counts_what_it_did_not_report(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A silent skip is a check that quietly stopped applying.

    Said only when something was skipped, so a model in one file prints the
    line the documentation quotes.
    """
    broken = dimension()
    del broken["attributes"]["d_id"]
    path = two_files(tmp_path, {"DimLocal": dimension()}, {"DimShared": broken})

    assert cli.main(["check", str(path)]) == 1
    assert cli.main(["check", str(path), "--skip-imported"]) == 0
    out = capsys.readouterr().out
    assert "2 tables checked (1 imported, not reported)" in out


def test_generate_takes_the_same_scope_as_check(
    tmp_path: pathlib.Path,
) -> None:
    """`_blocking` promises the two commands cannot disagree.

    A flag on one of them is exactly how they would, so it is on both — and
    the imported tables are emitted either way, because a fact referencing
    a dimension the file never creates is DDL that does not run.
    """
    broken = dimension()
    del broken["attributes"]["d_id"]
    path = two_files(tmp_path, {"DimLocal": dimension()}, {"DimShared": broken})
    out = tmp_path / "out"

    assert cli.main(["generate", str(path), "--out", str(out)]) == 1
    assert not out.exists()

    assert (
        cli.main(["generate", str(path), "--out", str(out), "--skip-imported"])
        == 0
    )
    emitted = (out / "sql" / "mart.sql").read_text(encoding="utf-8")
    assert "dim_shared" in emitted
    assert "dim_local" in emitted


# ---------------------------------------------------------------------------
# Imported tables that are already somewhere else
# ---------------------------------------------------------------------------


def _sale(target: str) -> dict[str, Any]:
    """Build a fact whose one foreign key references ``target``."""
    return {
        "annotations": {
            "varda:role": "FACT",
            "varda:grain": ["d_key", "order_id"],
            "varda:fact_type": "TRANSACTION",
        },
        "attributes": {
            "d_key": {
                "required": True,
                "range": "integer",
                "annotations": {
                    "varda:role": "FOREIGN_KEY",
                    "varda:references": target,
                },
            },
            "order_id": {
                "required": True,
                "annotations": {"varda:role": "DEGENERATE_DIMENSION"},
            },
            "amount": {
                "range": "decimal",
                "annotations": {
                    "varda:role": "MEASURE",
                    "varda:additivity": "ADDITIVE",
                },
            },
        },
    }


def _conformed(tmp_path: pathlib.Path) -> Model:
    """Load a mart whose fact references a conformed, imported dimension.

    Type 2, so the dimension carries claims of its own for the
    expectations to leave out.
    """
    path = two_files(
        tmp_path, {"FctSale": _sale("DimShared")}, {"DimShared": _customer()}
    )
    return _loaded(path)


def test_a_run_told_where_imported_tables_are_creates_only_its_own(
    tmp_path: pathlib.Path,
) -> None:
    """And references one where it is, checked by the assertions.

    Two marts in two DuckDB files, one holding the conformed dimension and
    the other attaching it, is the arrangement this is for. No engine
    enforces a key into another database, so even `enforced` declares no
    FOREIGN KEY there, and says why; the orphans query is the check.
    """
    model = _conformed(tmp_path)
    ddl = generate_sql(model, "mart", "duckdb", imported="core.main")
    assert 'CREATE TABLE "mart"."fct_sale"' in ddl
    assert "dim_shared" not in ddl.split("CREATE TABLE")[1].split(");")[0]
    assert "FOREIGN KEY (" not in ddl
    assert "-- Imported tables: core.main, not created" in ddl
    assert "d_key references core.main.dim_shared.d_key" in ddl

    conn = duckdb.connect()
    conn.execute("ATTACH ':memory:' AS core")
    conn.execute(
        "CREATE TABLE core.main.dim_shared (d_key INTEGER PRIMARY KEY)"
    )
    conn.execute("INSERT INTO core.main.dim_shared VALUES (1)")
    conn.execute(ddl)
    conn.execute(
        "INSERT INTO mart.fct_sale (d_key, order_id) VALUES (1, 'a'), (9, 'b')"
    )
    script = generate_assertions(model, "mart", "core.main")
    [orphans] = [q for q in script.split(";") if '"orphans"' in q]
    assert 'LEFT JOIN "core"."main"."dim_shared"' in orphans
    assert conn.execute(orphans).fetchall() == [(1,)]


def test_without_where_imported_tables_are_they_are_created_as_before(
    tmp_path: pathlib.Path,
) -> None:
    """Beside the model's own, in its schema, with a real FOREIGN KEY.

    The default, and the one that needs nothing else to run: a fact never
    references a table its file does not create.
    """
    ddl = generate_sql(_conformed(tmp_path), "mart", "duckdb")
    assert 'CREATE TABLE "mart"."dim_shared"' in ddl
    assert 'REFERENCES "mart"."dim_shared"' in ddl
    assert "Imported tables" not in ddl
    executes(ddl)


def test_the_module_holds_only_the_tables_the_run_creates(
    tmp_path: pathlib.Path,
) -> None:
    """With no ForeignKey into the other, and `info` saying where it is.

    A `ForeignKey` into a table no `MetaData` here holds stops
    `create_all`, so there is none at any level, and `referenced_in` is the
    way to the join.
    """
    model = _conformed(tmp_path)
    source = gen_sqlalchemy.generate(model, imported="core.main")
    module = _module(source, tmp_path, "conformed_mart")
    assert sorted(module.metadata.tables) == ["mart.fct_sale"]
    key = module.metadata.tables["mart.fct_sale"].c["d_key"]
    assert not key.foreign_keys
    assert key.info["referenced_table"] == "dim_shared"
    assert key.info["referenced_in"] == "core.main"
    module.metadata.create_all(
        sa.create_mock_engine("duckdb://", lambda *_, **__: None),
        checkfirst=False,
    )
    plain = gen_sqlalchemy.generate(model)
    assert "referenced_in" not in plain
    assert 'sa.ForeignKey("dim_shared.d_key")' in plain


def test_every_generator_leaves_an_imported_table_to_whoever_creates_it(
    tmp_path: pathlib.Path,
) -> None:
    """Its claims, comments, sequences and code lists; and names it there.

    Each is the creating run's to write and to check: a second copy, in a
    database that does not hold the table, is a query that cannot run.
    """
    model = _conformed(tmp_path)
    where = "core.main"
    assert "dim_shared" in generate_expectations(model)
    assert "dim_shared" not in generate_expectations(model, "mart", where)

    said = gen_comments.comments(model, imported=where)
    assert {t for t, _, _ in said} == {"fct_sale"}
    assert any("Joins core.main.dim_shared on d_key" in s for *_, s in said)

    manifest = json.loads(gen_bindings.generate(model, imported=where))
    assert [t["name"] for t in manifest["tables"]] == ["mart.fct_sale"]
    [key] = [
        c for c in manifest["tables"][0]["columns"] if c["name"] == "d_key"
    ]
    assert key["joins"] == "core.main.dim_shared"

    drawn = gen_sql.sequences(
        model, "sequence", analysis.Placement("mart", where)
    )
    assert drawn == {}
    assert gen_sql.sequences(model, "sequence")


def test_imported_tables_may_be_in_the_default_schema(
    tmp_path: pathlib.Path,
) -> None:
    """As `--schema ""` names it, and the tables are still not created."""
    model = _conformed(tmp_path)
    ddl = generate_sql(model, "mart", "duckdb", imported="")
    assert "-- Imported tables: default schema, not created" in ddl
    assert "dim_shared" not in ddl.split("-- d_key references")[0]
    script = generate_assertions(model, "mart", "")
    assert 'LEFT JOIN "dim_shared" AS "tgt"' in script


def test_generate_and_verify_take_where_imported_tables_are(
    tmp_path: pathlib.Path,
) -> None:
    """One flag, on both, so `verify` compares the run `generate` wrote."""
    model = _conformed(tmp_path)
    out = tmp_path / "out"
    args = [str(model.source), "--out", str(out), "--imported-in", "core.main"]
    assert cli.main(["generate", *args, "--only", "sql"]) == 0
    ddl = (out / "sql" / "mart.sql").read_text(encoding="utf-8")
    assert "-- Imported tables: core.main, not created" in ddl
    assert cli.main(["verify", *args, "--only", "sql"]) == 0
    assert cli.main(["verify", *args[:3], "--only", "sql"]) == 1


# ---------------------------------------------------------------------------
# [importmap] — schemas a model imports by name
# ---------------------------------------------------------------------------


def _package(root: pathlib.Path) -> None:
    """Install a package shipping a shared schema, on ``root``."""
    data = root / "core_models" / "linkml"
    data.mkdir(parents=True)
    (root / "core_models" / "__init__.py").write_text(
        "raise RuntimeError('imported')\n", encoding="utf-8"
    )
    (data / "core.yaml").write_text(
        _schema("core", {"DimShared": dimension()}, []), encoding="utf-8"
    )


def _importing(tmp_path: pathlib.Path, entry: str) -> pathlib.Path:
    """Write a mart importing `core`, and a varda.toml naming it ``entry``."""
    project = tmp_path / "mart"
    project.mkdir()
    (project / "varda.toml").write_text(
        f'[importmap]\ncore = "{entry}"\n', encoding="utf-8"
    )
    path = project / "mart.yaml"
    path.write_text(
        _schema("mart", {"FctSale": _sale("DimShared")}, ["core"]),
        encoding="utf-8",
    )
    return path


def _with_config(path: pathlib.Path) -> Model:
    """Load a model under Varda and the varda.toml beside it, nothing else."""
    config = Config.load(path.parent / "varda.toml")
    return api.load(path, Registry.of(config=config))


def test_a_model_imports_a_schema_an_installed_package_ships(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Found where the package is, without running it.

    Its `__init__` raises, so finding it by importing it would fail here.
    The tables are the model's, reported as imported from the file.
    """
    site = tmp_path / "site"
    _package(site)
    monkeypatch.syspath_prepend(str(site))
    path = _importing(tmp_path, "pkg:core_models/linkml/core")
    model = _with_config(path)
    shared = model.table("DimShared")
    assert shared is not None
    assert shared.origin == "core.yaml"
    assert model.registry.importmap["core"] == str(
        site / "core_models" / "linkml" / "core"
    )


def test_a_model_imports_a_schema_by_a_path_relative_to_the_config(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With `.yaml` or without it, and `varda importmap` lists it."""
    _package(tmp_path)
    path = _importing(tmp_path, "../core_models/linkml/core.yaml")
    assert _with_config(path).table("DimShared") is not None
    config = str(path.parent / "varda.toml")
    assert cli.main(["--config", config, "importmap", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert pathlib.Path(listed["core"]).parts[-3:] == (
        "core_models",
        "linkml",
        "core",
    )


@pytest.mark.parametrize(
    ("entry", "said"),
    [
        ("pkg:no_such_package_here/core", "which is not installed"),
        ("pkg:json", "but no schema in it"),
        ("pkg:json/core", "and there is no"),
        ("../nowhere/core", "and there is no"),
        ("/srv/models/core", "an absolute path"),
        ("~/models/core", "an absolute path"),
        ("C:/models/core", "an absolute path"),
        ("//server/models/core", "an absolute path"),
    ],
)
def test_an_importmap_entry_that_finds_nothing_is_refused(
    tmp_path: pathlib.Path, entry: str, said: str
) -> None:
    """When the file is read, by every command, naming what is missing."""
    path = _importing(tmp_path, entry)
    with pytest.raises(ExtensionError, match=re.escape(said)):
        _with_config(path)


@pytest.mark.parametrize(
    ("toml", "said"),
    [
        ('importmap = "core"', "names schemas a model may import"),
        ('[importmap]\nvarda = "x"', "LinkML's or an extension's prefix"),
        ('[importmap]\nlinkml = "x"', "LinkML's or an extension's prefix"),
        ('[importmap]\n"a/b" = "x"', "is not a name a model can import"),
        ("[importmap]\ncore = 1", "expected a path"),
    ],
)
def test_an_importmap_that_names_nothing_importable_is_refused(
    tmp_path: pathlib.Path, toml: str, said: str
) -> None:
    """A name taken, or one that is not one word, or no path at all."""
    config = tmp_path / "varda.toml"
    config.write_text(toml + "\n", encoding="utf-8")
    with pytest.raises(ExtensionError, match=re.escape(said)):
        Registry.of(config=Config.load(config))


# ---------------------------------------------------------------------------
# The interface — the snapshot, the registry, and Varda as a library
# ---------------------------------------------------------------------------
#
# What the extension interface promises — SPEC's I9 and I12 — each held by a
# test rather than by the prose.


def _linkml_made(value: object, seen: set[int], path: str) -> Iterator[str]:
    """Walk a snapshot, naming every value whose type LinkML defined.

    Follows dataclass fields, mappings and sequences, and stops at the
    registry: it is the extension set the model was read under, not part of
    what the model says, and its public surface returns plain values.
    """
    if id(value) in seen:
        return
    seen.add(id(value))
    module = type(value).__module__.split(".")[0]
    if module in {"linkml_runtime", "linkml", "jsonasobj2"}:
        yield f"{path}: {type(value).__name__}"
    if isinstance(value, Registry):
        return
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        for field in dataclasses.fields(value):
            yield from _linkml_made(
                getattr(value, field.name, None), seen, f"{path}.{field.name}"
            )
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _linkml_made(item, seen, f"{path}[{key!r}]")
    elif isinstance(value, list | tuple | frozenset):
        for i, item in enumerate(value):
            yield from _linkml_made(item, seen, f"{path}[{i}]")


@pytest.mark.parametrize("example", [RETAIL, SNOWFLAKE])
def test_a_snapshot_holds_nothing_linkml_made(example: pathlib.Path) -> None:
    """The wall along the untyped runtime has no doors in it.

    `DimensionalModel` handed out `table.cls` and `column.slot`, and the
    worked extension read them. A snapshot is plain data: an annotation's
    value arrived as LinkML's `extended_str`, carrying the YAML position it
    came from, and is rebuilt as the builtin it extends.
    """
    leaks = sorted(_linkml_made(load(example), set(), "model"))
    assert not leaks, leaks[:5]


def linked(tmp_path: pathlib.Path) -> Model:
    """Load a model that says what its elements mean, in LinkML's own words.

    No Varda annotation carries any of it: `class_uri`, `slot_uri`, the
    mapping slots, `unit` and an enum value's `meaning` are all LinkML's,
    and the model is a legal one with or without them.
    """
    schema = {
        "id": "https://example.org/t",
        "name": "t",
        "prefixes": {
            "linkml": "https://w3id.org/linkml/",
            "varda": "https://w3id.org/varda/",
            "schema": "http://schema.org/",
            "skos": "http://www.w3.org/2004/02/skos/core#",
            "unit": "http://qudt.org/vocab/unit/",
        },
        "default_prefix": "t",
        "default_range": "string",
        "imports": ["linkml:types"],
        "enums": {
            "Channel": {
                "description": " Where an order was placed. ",
                "enum_uri": "t:Channel",
                "permissible_values": {
                    "WEB": {
                        "meaning": "schema:OnlineStore",
                        "title": "Web shop",
                        "close_mappings": ["skos:Concept"],
                    },
                    "STORE": {},
                },
            }
        },
        "classes": {
            "DimProduct": dimension(
                title="Product",
                aliases=["article", "item"],
                class_uri="schema:Product",
                exact_mappings=["gr:ProductOrService"],
                broad_mappings=["schema:Thing"],
                mappings=["https://example.org/glossary/product"],
            ),
            "FctSale": {
                "annotations": {
                    "varda:role": "FACT",
                    "varda:grain": ["d_key"],
                    "varda:grain_statement": "one row per product sold",
                },
                "attributes": {
                    "d_key": {
                        "range": "integer",
                        "required": True,
                        "annotations": {
                            "varda:role": "FOREIGN_KEY",
                            "varda:references": "DimProduct",
                        },
                    },
                    "net_amount": {
                        "range": "decimal",
                        "title": "Net amount",
                        "slot_uri": "schema:price",
                        "related_mappings": ["schema:totalPrice"],
                        "unit": {
                            "ucum_code": "[USD]",
                            "descriptive_name": "US dollar",
                            "exact_mappings": ["unit:USD"],
                            "has_quantity_kind": "schema:MonetaryAmount",
                        },
                        "annotations": {
                            "varda:role": "MEASURE",
                            "varda:additivity": "ADDITIVE",
                        },
                    },
                },
            },
        },
    }
    path = tmp_path / "t.yaml"
    # Unsorted, because the order permissible values are declared in is
    # part of what is read.
    text = yaml.safe_dump(schema, sort_keys=False)
    path.write_text(text, encoding="utf-8")
    return load(path)


def test_what_a_model_says_an_element_means_reaches_the_snapshot(
    tmp_path: pathlib.Path,
) -> None:
    """`class_uri`, `slot_uri` and the mapping slots are read, as written.

    `varda check` accepted all of them and the snapshot held none, so a
    model could link every table to an ontology and no rule could require
    it and no generator emit it. Kept as the CURIE the model wrote, because
    that spelling is what a finding quotes; `Model.expand` gives the IRI.
    """
    model = linked(tmp_path)
    product = model.table("DimProduct")
    sale = model.table("FctSale")
    assert product is not None
    assert sale is not None
    assert product.uri == "schema:Product"
    assert product.title == "Product"
    assert product.aliases == ("article", "item")
    assert list(product.mappings.items()) == [
        ("exact", "gr:ProductOrService"),
        ("broad", "schema:Thing"),
        ("unqualified", "https://example.org/glossary/product"),
    ]
    amount = sale.column("net_amount")
    assert amount is not None
    assert amount.uri == "schema:price"
    assert amount.title == "Net amount"
    assert amount.mappings.related == ("schema:totalPrice",)
    assert model.expand(amount.uri) == "http://schema.org/price"


def test_an_undeclared_iri_is_none_rather_than_minted(
    tmp_path: pathlib.Path,
) -> None:
    """The snapshot records what the model said, and it said nothing.

    LinkML would name an undeclared slot after the schema's default prefix,
    which gives `d_key` in the dimension and `d_key` in the fact one IRI
    between them — the collision `gen-owl` reports as an ambiguous
    attribute and resolves by dropping the annotations of both. Which IRI
    such a column gets is a generator's decision, so none is stored.
    """
    model = linked(tmp_path)
    sale = model.table("FctSale")
    assert sale is not None
    key = sale.column("d_key")
    assert key is not None
    assert sale.uri is None
    assert sale.title is None
    assert not sale.mappings
    assert key.uri is None
    assert key.aliases == ()
    assert not key.mappings


def test_a_unit_keeps_every_part_the_model_gave(
    tmp_path: pathlib.Path,
) -> None:
    """A label can be printed and cannot be joined on.

    `Column.unit` was the whole of what survived, so a measure that named
    its unit in QUDT reached every generator as the text `[USD]`. The label
    is unchanged and is now one reading of the unit rather than all of it.
    """
    model = linked(tmp_path)
    sale = model.table("FctSale")
    assert sale is not None
    amount = sale.column("net_amount")
    key = sale.column("d_key")
    assert amount is not None
    assert key is not None
    unit = amount.unit_of_measure
    assert unit is not None
    assert amount.unit == unit.label == "[USD]"
    assert unit.symbol is None
    assert unit.descriptive_name == "US dollar"
    assert unit.exact_mappings == ("unit:USD",)
    assert unit.has_quantity_kind == "schema:MonetaryAmount"
    assert model.expand(unit.exact_mappings[0]) == (
        "http://qudt.org/vocab/unit/USD"
    )
    assert key.unit_of_measure is None
    assert key.unit is None


def test_a_curie_expands_through_the_prefixes_the_model_can_see(
    tmp_path: pathlib.Path,
) -> None:
    """An undeclared prefix resolves to nothing, as an unknown name does.

    `gr:` is written in the model and declared nowhere, which is a finding
    for a rule to make and not an error here. The prefixes of what a model
    imports are included, because an imported table's IRIs are written
    against the file that declared it; a full IRI is nobody's CURIE.
    """
    model = linked(tmp_path)
    assert model.expand("schema:Product") == "http://schema.org/Product"
    assert model.expand("gr:ProductOrService") is None
    assert model.expand("Product") is None
    assert model.expand("https://example.org/x") == "https://example.org/x"
    assert model.expand("urn:isbn:0451450523") == "urn:isbn:0451450523"
    assert model.prefixes["xsd"] == "http://www.w3.org/2001/XMLSchema#"
    assert model.declared_prefixes < frozenset(model.prefixes)
    assert "xsd" not in model.declared_prefixes
    assert list(model.prefixes) == sorted(model.prefixes)


def test_an_enum_carries_what_its_values_mean(
    tmp_path: pathlib.Path,
) -> None:
    """A value set is where a model already holds its links to a vocabulary.

    Readable as well as a column type, so a rule about controlled
    vocabularies has something to read.
    """
    model = linked(tmp_path)
    assert [e.name for e in model.enums] == ["Channel"]
    channel = model.enum("Channel")
    assert channel is not None
    assert channel.description == "Where an order was placed."
    assert channel.uri == "t:Channel"
    assert [v.text for v in channel.values] == ["WEB", "STORE"]
    web = channel.value("WEB")
    store = channel.value("STORE")
    assert web is not None
    assert store is not None
    assert web.meaning == "schema:OnlineStore"
    assert web.title == "Web shop"
    assert web.mappings.close == ("skos:Concept",)
    assert store.meaning is None
    assert channel.value("PHONE") is None
    assert model.enum("Nothing") is None
    assert frozenset(e.name for e in model.enums) == model.declared_enums


def test_the_linked_snapshot_holds_nothing_linkml_made(
    tmp_path: pathlib.Path,
) -> None:
    """The examples link to nothing, so they cannot hold this wall up.

    Every field read here is a metaslot LinkML hands over as its own
    `URIorCURIE`, `extended_str` or `UnitOfMeasure`.
    """
    leaks = sorted(_linkml_made(linked(tmp_path), set(), "model"))
    assert not leaks, leaks[:5]


def test_the_profile_says_what_its_own_values_mean() -> None:
    """A `meaning` in the profile is answered as a full IRI.

    The profile's prefixes are its own: a caller handed `time:hasBeginning`
    would have nothing to expand it with, since a model need not declare
    `time` to use `VERSION_START`.
    """
    declared = vocabulary()
    assert declared.meaning("ColumnRole", "VERSION_START") == (
        "http://www.w3.org/2006/time#hasBeginning"
    )
    assert declared.meaning("ColumnRole", "VERSION_END") == (
        "http://www.w3.org/2006/time#hasEnd"
    )
    assert declared.meaning("ColumnRole", "MEASURE") is None
    assert declared.meaning("ColumnRole", "NOT_A_ROLE") is None
    assert declared.meaning("NotAnEnum", "MEASURE") is None


def test_a_value_outside_its_enum_is_reported_once(
    tmp_path: pathlib.Path,
) -> None:
    """A misspelled value is wrong, not missing.

    The typed field is `None` for both, so a rule asking whether an
    annotation is absent reads the annotation rather than the field. Asked
    of the field, `scd: TYPE_9` would be reported by V002 as a bad value
    and by V502 as no value at all — two findings, one of them false.
    """
    misspelled = dimension(
        annotations={"varda:role": "DIMENSION", "varda:scd": "TYPE_9"}
    )
    misspelled["attributes"]["amount"] = {
        "range": "integer",
        "annotations": {
            "varda:role": "MEASURE",
            "varda:additivity": "SOMETIMES",
        },
    }
    fact = {
        "annotations": {"varda:role": "FCT"},
        "attributes": {"x": {"annotations": {"varda:role": "ATTRIBUTE"}}},
    }
    model = build(tmp_path, {"DimThing": misspelled, "FctThing": fact})
    fired = codes(model)
    assert "V002" in fired
    assert {"V101", "V502", "V701"}.isdisjoint(fired)
    dim = model.table("DimThing")
    assert dim is not None
    assert dim.scd is None
    assert dim.annotations["varda:scd"] == "TYPE_9"


def test_config_is_found_from_the_model_not_the_working_directory(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`varda check ../other/model.yaml` applies the model's own config.

    Searched from the working directory, it applied this directory's
    extensions and exemptions to another directory's model — the behaviour
    `find_config` names as the most common way a tool differs between two
    people on one repository.
    """
    monkeypatch.delenv("VARDA_CONFIG", raising=False)
    home = tmp_path / "mart"
    home.mkdir()
    write_config(home, 'exempt = ["V502"]')
    build(
        home, {"DimThing": dimension(annotations={"varda:role": "DIMENSION"})}
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert cli.main(["check", str(home / "t.yaml")]) == 0
    assert "V502" not in capsys.readouterr().out


def test_config_can_be_named_outright(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--config` replaces the search.

    A file that is not there is a usage error, rather than a silently empty
    configuration that exempts nothing while the command line says it should.
    """
    monkeypatch.delenv("VARDA_CONFIG", raising=False)
    model = tmp_path / "model"
    model.mkdir()
    build(
        model, {"DimThing": dimension(annotations={"varda:role": "DIMENSION"})}
    )
    config = write_config(tmp_path, 'exempt = ["V502"]')
    target = str(model / "t.yaml")
    assert cli.main(["--config", str(config), "check", target]) == 0
    assert "V502" not in capsys.readouterr().out
    missing = str(tmp_path / "nowhere.toml")
    assert cli.main(["--config", missing, "check", target]) == 2


def test_the_library_refuses_a_model_that_does_not_conform(
    tmp_path: pathlib.Path,
) -> None:
    """`varda.api` makes the CLI's promises to a caller with no CLI.

    A pre-commit hook or a notebook gets the same refusal, as an exception
    carrying what stopped it, and the same way past it.
    """
    model = build(tmp_path, {"DimThing": {"annotations": {"varda:role": "X"}}})
    with pytest.raises(api.NonconformingError) as refused:
        api.generate(model)
    assert refused.value.blocking
    assert {i.code for i in refused.value.blocking} >= {"V002"}

    generation = api.generate(model, only=["docs"], force=True)
    assert generation.forced_past == refused.value.blocking
    written = api.write(generation, tmp_path / "out")
    assert written == [tmp_path / "out" / "docs" / "model.md"]


def test_the_library_generates_what_the_command_line_does(
    tmp_path: pathlib.Path,
) -> None:
    """One implementation behind both, so the bytes cannot differ."""
    generation = api.generate(load(RETAIL), Options(dialect="duckdb"))
    api.write(generation, tmp_path / "lib")
    argv = ["generate", str(RETAIL), "--out", str(tmp_path / "cli")]
    assert cli.main([*argv, "--dialect", "duckdb"]) == 0
    for rel in generation.artifacts:
        lib = (tmp_path / "lib" / rel).read_text(encoding="utf-8")
        assert lib == (tmp_path / "cli" / rel).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("enum", "declared"),
    [
        (varda_snapshot.TableRole, "TableRole"),
        (varda_snapshot.ColumnRole, "ColumnRole"),
        (varda_snapshot.Additivity, "Additivity"),
        (varda_snapshot.SlowlyChangingType, "SlowlyChangingType"),
        (varda_snapshot.SemiAdditiveAggregate, "SemiAdditiveAggregate"),
        (varda_snapshot.ReferencedKey, "ReferencedKey"),
        (varda_snapshot.FactType, "FactType"),
        (varda_snapshot.UnboundReason, "UnboundReason"),
    ],
)
def test_the_closed_vocabularies_are_the_profiles(
    enum: type[enum_module.StrEnum], declared: str
) -> None:
    """Two lists of one vocabulary are two answers to one question.

    The profile is what `check` enforces and the enum is what generators
    dispatch on; a value added to one and not the other is a value checked
    and never generated, or generated and never checked.
    """
    assert tuple(m.value for m in enum) == vocabulary().permitted(declared)


def test_no_generator_resolves_a_reference_itself() -> None:
    """What a half-broken model looks like is decided in one module.

    Before `analysis.reference`, each generator resolved a foreign key's
    target and guarded against it being absent on its own — two with a
    comment saying V403 had reported it, one without. A generator reading
    `Ref.target` is the start of that again.
    """
    source = ROOT / "src" / "varda"
    readers = sorted(
        path.name
        for path in source.glob("gen_*.py")
        if ".target" in path.read_text(encoding="utf-8")
    )
    assert not readers


@pytest.mark.parametrize("example", [RETAIL, SNOWFLAKE])
def test_every_sql_artifact_meets_the_tables_in_one_order(
    example: pathlib.Path,
) -> None:
    """The DDL, the module and the assertions say they read side by side.

    They did not: the DDL ordered tables by what they reference, and the
    other two by role and then name, so a snowflaked dimension came first
    in two files and after its parents in the third. One order, from
    `analysis.creation_order`, is what makes the comment true.
    """
    model = load(example)
    expected = [t.physical for t in analysis.creation_order(model)]
    sql = generate_sql(model)
    ddl = re.findall(r'^CREATE TABLE "mart"\."(\w+)"', sql, re.MULTILINE)
    code = gen_sqlalchemy.generate(model)
    module = re.findall(r'^\w+ = sa\.Table\(\n    "(\w+)"', code, re.MULTILINE)
    checks = generate_assertions(model)
    named = re.findall(r"^-- (\w+)[.:]", checks, re.MULTILINE)
    assertions = list(dict.fromkeys(n for n in named if n in expected))
    assert ddl == expected
    assert module == expected
    assert assertions == [t for t in expected if t in assertions]


# ---------------------------------------------------------------------------
# Directories — output whose file names come from the model
# ---------------------------------------------------------------------------


def _per_table(*, claim: str = "per/", name: str = "per") -> Generator:
    """Build a generator writing one file per table under a claimed folder.

    The shape an OKF bundle has, and the one a list of paths written before
    the model is read cannot declare.
    """

    def run(ctx: Context) -> dict[str, str]:
        return {
            f"{claim}{t.physical}.md": f"{t.name}\n" for t in ctx.model.tables
        }

    return Generator(name=name, artifacts=(claim,), run=run)


def _producing(*paths: str, claim: str = "per/") -> Registry:
    """Build a registry whose one extra generator produces exactly ``paths``."""

    def run(_ctx: Context) -> dict[str, str]:
        return dict.fromkeys(paths, "x\n")

    gen = Generator(name="zzz", artifacts=(claim,), run=run)
    return Registry.of(_bare("a", "one", generators=(gen,)))


def test_a_directory_claim_covers_what_the_model_names(
    tmp_path: pathlib.Path,
) -> None:
    out = tmp_path / "out"
    registry = Registry.of(_bare("a", "one", generators=(_per_table(),)))
    args = ["generate", str(RETAIL), "--out", str(out), "--only", "per"]
    assert cli.main(args, registry=registry) == 0
    written = sorted(p.name for p in (out / "per").iterdir())
    assert written == sorted(f"{t.physical}.md" for t in load(RETAIL).tables)


def test_a_directory_over_another_generators_file_is_refused() -> None:
    """`sql/` would let one generator write the file `sql` already owns."""
    with pytest.raises(ExtensionError, match="overlap"):
        activate(_bare("a", "one", generators=(_per_table(claim="sql/"),)))


def test_a_directory_inside_another_is_refused() -> None:
    outer = _per_table(claim="per/", name="outer")
    inner = _per_table(claim="per/deeper/", name="inner")
    with pytest.raises(ExtensionError, match="overlap"):
        activate(
            _bare("a", "one", generators=(outer,)),
            _bare("b", "two", generators=(inner,)),
        )


def test_claims_differing_only_in_case_collide() -> None:
    """One file on macOS and Windows, which is where CI runs to catch it."""

    def run(_ctx: Context) -> dict[str, str]:
        return {}

    gen = Generator(name="shout", artifacts=("SQL/MART.SQL",), run=run)
    with pytest.raises(ExtensionError, match="silently overwrite"):
        activate(_bare("a", "one", generators=(gen,)))


def test_a_generator_may_claim_inside_its_own_directory() -> None:
    """It cannot overwrite itself, so declaring a file twice is no collision."""

    def run(_ctx: Context) -> dict[str, str]:
        return {}

    gen = Generator(name="mine", artifacts=("per/", "per/index.md"), run=run)
    activate(_bare("a", "one", generators=(gen,)))


@pytest.mark.parametrize(
    "claim", ["../per/", "/per/", "C:\\per\\", "per/../../x/"]
)
def test_a_directory_claim_that_leaves_the_tree_is_refused(claim: str) -> None:
    with pytest.raises(ExtensionError, match="stay inside"):
        activate(_bare("a", "one", generators=(_per_table(claim=claim),)))


@pytest.mark.parametrize("claim", ["per//", "./per/", "per/./x/", "per\\x/"])
def test_a_claim_spelled_more_than_one_way_is_refused(claim: str) -> None:
    """`per//` and `per/` are one directory and would compare as two."""
    with pytest.raises(ExtensionError, match="spelled one way"):
        activate(_bare("a", "one", generators=(_per_table(claim=claim),)))


def test_a_produced_path_leaving_its_directory_is_refused(
    tmp_path: pathlib.Path,
) -> None:
    """A table named `../x` must not become a file outside the tree.

    The claim passed every check at load; the path under it is built from
    the model, so it is checked again when it is produced.
    """
    out = tmp_path / "out"
    registry = _producing("per/../../escaped.md")
    args = ["generate", str(RETAIL), "--out", str(out), "--only", "zzz"]
    assert cli.main(args, registry=registry) == 1
    assert not (tmp_path / "escaped.md").exists()
    assert not out.exists()


@pytest.mark.parametrize(
    "path", ["per//a.md", "per/./a.md", "per\\a.md", "per/sub/"]
)
def test_a_produced_path_spelled_more_than_one_way_is_refused(
    path: str,
) -> None:
    with pytest.raises(api.GeneratorFailedError, match="spelled one way"):
        api.generate(api.load(RETAIL, _producing(path)), only=["zzz"])


def test_two_produced_paths_differing_only_in_case_are_refused() -> None:
    """Two tables that fold to one name would be one file on a Mac."""
    registry = _producing("per/dim_a.md", "per/DIM_A.md")
    with pytest.raises(api.GeneratorFailedError, match="differ only in case"):
        api.generate(api.load(RETAIL, registry), only=["zzz"])


def test_a_path_outside_the_claim_is_still_undeclared() -> None:
    registry = _producing("per/a.md", "elsewhere/b.md")
    with pytest.raises(api.GeneratorFailedError, match="undeclared"):
        api.generate(api.load(RETAIL, registry), only=["zzz"])


def test_verify_reports_a_file_left_in_an_owned_directory(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A table removed from the model leaves its file, and verify says so.

    The case SPEC parked as needing a manifest of what the last run wrote.
    A claimed directory is that manifest: everything in it is the
    generator's, so a file the run did not produce was left by an earlier
    one. Nested folders are searched too, since the claim is the subtree.
    """
    out = tmp_path / "out"
    registry = Registry.of(_bare("a", "one", generators=(_per_table(),)))
    base = [str(RETAIL), "--out", str(out), "--only", "per"]
    assert cli.main(["generate", *base], registry=registry) == 0
    assert cli.main(["verify", *base], registry=registry) == 0
    (out / "per" / "fct_returns.md").write_text("gone\n", encoding="utf-8")
    (out / "per" / "old").mkdir()
    (out / "per" / "old" / "x.md").write_text("gone\n", encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["verify", *base], registry=registry) == 1
    said = capsys.readouterr().out
    # The path is printed the platform's way, the one its user would delete.
    for left in (out / "per" / "fct_returns.md", out / "per" / "old" / "x.md"):
        assert f"{left} is no longer generated; delete it" in said


def test_verify_leaves_files_beside_an_owned_directory_alone(
    tmp_path: pathlib.Path,
) -> None:
    """Only the claimed directory is the generator's to judge."""
    out = tmp_path / "out"
    registry = Registry.of(_bare("a", "one", generators=(_per_table(),)))
    base = [str(RETAIL), "--out", str(out), "--only", "per"]
    assert cli.main(["generate", *base], registry=registry) == 0
    (out / "notes.md").write_text("mine\n", encoding="utf-8")
    (out / "perhaps").mkdir()
    (out / "perhaps" / "x.md").write_text("mine\n", encoding="utf-8")
    assert cli.main(["verify", *base], registry=registry) == 0


def test_a_directory_claim_reads_as_declared() -> None:
    gen = _per_table()
    assert gen.directories == ("per/",)
    assert gen.declares("per/a.md")
    assert gen.declares("per/deeper/a.md")
    assert not gen.declares("per")
    assert not gen.declares("perhaps/a.md")


# ---------------------------------------------------------------------------
# Output — where varda.toml puts each artifact
# ---------------------------------------------------------------------------

#: A project's own layout: the module inside a package, the model's page in
#: a docs site, everything else under `--out`.
MOVED = """
[output]
sqlalchemy = "src/warehouse/tables.py"
docs = "site/reference/model.md"
"""


def test_output_moves_an_artifact_where_its_reader_looks(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Relative to varda.toml, so `verify` finds it wherever it is run from.

    One `generate` and one `verify` for every file, wherever each goes, and
    a file somebody writes beside a moved one is not Varda's to judge.
    """
    monkeypatch.setenv("VARDA_CONFIG", str(write_config(tmp_path, MOVED)))
    out = tmp_path / "out"
    args = [str(RETAIL), "--out", str(out)]
    assert cli.main(["generate", *args]) == 0
    module = tmp_path / "src" / "warehouse" / "tables.py"
    assert "metadata = sa.MetaData(" in module.read_text(encoding="utf-8")
    assert (tmp_path / "site" / "reference" / "model.md").is_file()
    assert not (out / "python").exists()
    assert not (out / "docs").exists()
    assert (out / "sql" / "mart.sql").is_file()
    (module.parent / "__init__.py").write_text("", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert cli.main(["verify", *args]) == 0
    module.write_text("# edited\n", encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["verify", *args]) == 1
    assert f"{module} differs" in capsys.readouterr().out


def test_output_moves_a_claimed_directory_whole(tmp_path: pathlib.Path) -> None:
    """A file per table, all of them moved, and one left over still found."""
    config = Config.load(write_config(tmp_path, '[output]\nper = "pages/"'))
    registry = Registry.of(
        _bare("a", "one", generators=(_per_table(),)), config=config
    )
    generation = api.generate(api.load(RETAIL, registry), only=["per"])
    out = tmp_path / "out"
    written = api.write(generation, out)
    assert written
    assert all(p.parent == tmp_path / "pages" for p in written)
    assert api.compare(generation, out).clean
    (tmp_path / "pages" / "stray.md").write_text("x\n", encoding="utf-8")
    assert api.compare(generation, out).extra == ("per/stray.md",)


def _two_files() -> Generator:
    """Build a generator declaring two files, which a path alone cannot move."""

    def run(_ctx: Context) -> dict[str, str]:
        return {"two/a.txt": "a\n", "two/b.txt": "b\n"}

    return Generator(name="two", artifacts=("two/a.txt", "two/b.txt"), run=run)


def _moving(tmp_path: pathlib.Path, body: str) -> Registry:
    """Build a registry under a varda.toml with this `[output]`."""
    config = Config.load(write_config(tmp_path, f"[output]\n{body}"))
    extension = _bare("a", "one", generators=(_per_table(), _two_files()))
    return Registry.of(extension, config=config)


def test_output_moves_each_file_of_a_generator_that_writes_several(
    tmp_path: pathlib.Path,
) -> None:
    """A table of its own, naming each file, because a path names one."""
    registry = _moving(
        tmp_path, '[output.two]\n"two/b.txt" = "elsewhere/b.txt"'
    )
    generation = api.generate(api.load(RETAIL, registry), only=["two"])
    out = tmp_path / "out"
    assert api.write(generation, out) == [
        out / "two" / "a.txt",
        tmp_path / "elsewhere" / "b.txt",
    ]


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ('nope = "x.py"', "'nope' is no generator; registered:"),
        ('two = "x.txt"', "name where each goes in [output.two]"),
        ('[output.two]\n"c.txt" = "x.txt"', "two declares no 'c.txt'"),
        ('[output.per]\n"per/x.md" = "x.md"', "move the directory instead"),
        ('sqlalchemy = "../x.py"', "leaves the directory varda.toml"),
        ('sqlalchemy = "/x.py"', "leaves the directory varda.toml"),
        ('sqlalchemy = "a//x.py"', "not spelled one way only"),
        ('sqlalchemy = "lib/"', "a directory moves to a directory"),
        ('per = "pages"', "a directory moves to a directory"),
        ("sqlalchemy = 3", "expected a path or a table"),
        ('[output.two]\n"two/a.txt" = 3', "expected a path"),
        ('sqlalchemy = "lib/x.py"\ndocs = "LIB/X.py"', "onto one another"),
        ('sqlalchemy = "pages/x.py"\nper = "pages/"', "onto one another"),
    ],
)
def test_output_refuses_a_move_that_cannot_work(
    tmp_path: pathlib.Path, body: str, said: str
) -> None:
    """Refused at load, before a run, like a misspelled setting."""
    with pytest.raises(ExtensionError, match=re.escape(said)):
        _moving(tmp_path, body)


def test_output_must_be_a_table(tmp_path: pathlib.Path) -> None:
    config = Config.load(write_config(tmp_path, 'output = "elsewhere"'))
    with pytest.raises(ExtensionError, match="each generator's output goes"):
        Registry.of(config=config)


def test_output_refuses_a_move_onto_a_file_left_under_out(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Refused once `--out` is known, and nothing is written.

    A file left under `--out` is only placed then, so this is the one move
    load cannot refuse. It stops the run as a failing generator does.
    """
    body = '[output]\nsqlalchemy = "out/sql/mart.sql"'
    monkeypatch.setenv("VARDA_CONFIG", str(write_config(tmp_path, body)))
    out = tmp_path / "out"
    assert cli.main(["generate", str(RETAIL), "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert "'python/mart.py' and 'sql/mart.sql' would both be written" in err
    assert "nothing was written" in err
    assert not out.exists()
    assert cli.main(["verify", str(RETAIL), "--out", str(out)]) == 2


def test_output_refuses_a_move_into_a_directory_claimed_under_out(
    tmp_path: pathlib.Path,
) -> None:
    """`verify` would call the moved file left over, so it is not allowed."""
    body = '[output]\nsqlalchemy = "out/per/mart.py"'
    config = Config.load(write_config(tmp_path, body))
    registry = Registry.of(
        _bare("a", "one", generators=(_per_table(),)), config=config
    )
    generation = api.generate(
        api.load(RETAIL, registry), only=["per", "sqlalchemy"]
    )
    with pytest.raises(api.PlacementError, match="inside directory 'per/'"):
        api.write(generation, tmp_path / "out")


# ---------------------------------------------------------------------------
# [options] — the run's options, in the file both commands read
# ---------------------------------------------------------------------------

OPTIONS = """
    [options]
    schema = ""
    constraints = "asserted"
    surrogate-keys = "sequence"
    enums = "native"
"""


def test_options_in_the_config_are_the_run_generate_and_verify_share(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Set once, so a `verify` with no flags compares the run written.

    Four flags on every `generate` and `verify`, in pre-commit and in CI,
    and one forgotten showed only as "differs". A flag still overrides the
    file, so a one-off run needs no edit to it.
    """
    monkeypatch.setenv("VARDA_CONFIG", str(write_config(tmp_path, OPTIONS)))
    out = tmp_path / "out"
    args = [str(RETAIL), "--out", str(out)]
    assert cli.main(["generate", *args]) == 0
    ddl = (out / "sql" / "mart.sql").read_text(encoding="utf-8")
    assert "-- Constraints: asserted" in ddl
    assert "-- Surrogate keys: sequence" in ddl
    assert "-- Enums: native" in ddl
    assert "-- No schema:" in ddl
    assert cli.main(["verify", *args]) == 0
    capsys.readouterr()
    assert cli.main(["verify", *args, "--constraints", "enforced"]) == 1
    assert f"{out / 'sql' / 'mart.sql'} differs" in capsys.readouterr().out
    assert cli.main(["generate", *args, "--schema", "dw"]) == 0
    ddl = (out / "sql" / "mart.sql").read_text(encoding="utf-8")
    assert 'CREATE TABLE "dw".' in ddl
    assert "-- Constraints: asserted" in ddl


def test_the_library_reads_the_options_the_cli_does(
    tmp_path: pathlib.Path,
) -> None:
    """`api.generate` without options takes the file's, as the CLI does.

    Otherwise a script and the command line would generate two runs from
    one project. Options given are taken whole, as they were before.
    """
    config = Config.load(write_config(tmp_path, OPTIONS))
    model = api.load(RETAIL, Registry.of(config=config))
    assert model.registry.options == Options(
        schema="",
        constraints="asserted",
        surrogate_keys="sequence",
        enums="native",
    )
    ddl = api.generate(model).artifacts["sql/mart.sql"]
    assert "-- Constraints: asserted" in ddl
    given = api.generate(model, Options()).artifacts["sql/mart.sql"]
    assert "-- Constraints: enforced" in given
    assert Registry.of().options == Options()


def test_options_may_say_where_imported_tables_are(
    tmp_path: pathlib.Path,
) -> None:
    """`imported-in = ""` is the default schema, and absent is not given."""
    config = Config.load(
        write_config(tmp_path, '[options]\nimported-in = ""\n')
    )
    assert Registry.of(config=config).options.imported == ""
    assert Registry.of().options.imported is None


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ('options = "asserted"', "sets the options generate and verify share"),
        (
            '[options]\nsurrogate_keys = "sequence"',
            "'surrogate_keys' is no option; expected one of schema",
        ),
        ('[options]\nout = "build"', "'out' is no option"),
        ('[options]\nstrict = "true"', "'strict' is no option"),
        ("[options]\nschema = false", "schema is False; expected a string"),
    ],
)
def test_options_that_set_nothing_are_refused(
    tmp_path: pathlib.Path, body: str, said: str
) -> None:
    """A misspelled key would otherwise change nothing and read as working.

    Only the options that change what is written: `--out`, `--strict` and
    the rest decide where it goes or whether it is allowed, and stay flags.
    """
    config = Config.load(write_config(tmp_path, body))
    with pytest.raises(ExtensionError, match=re.escape(said)):
        Registry.of(config=config)


# ---------------------------------------------------------------------------
# Settings — what a generator reads from varda.toml
# ---------------------------------------------------------------------------


def _greeter(name: str = "greet", **settings: type) -> Generator:
    """Build a generator writing what its settings say, one file per key."""

    def run(ctx: Context) -> dict[str, str]:
        body = "".join(f"{k}={v!r}\n" for k, v in sorted(ctx.settings.items()))
        return {f"{name}/settings.txt": body}

    return Generator(
        name=name,
        artifacts=(f"{name}/",),
        run=run,
        settings=settings or {"greeting": str},
    )


def _configured(
    tmp_path: pathlib.Path, body: str, *generators: Generator
) -> Registry:
    """Build a registry under a varda.toml holding ``body``."""
    config = Config.load(write_config(tmp_path, body))
    return Registry.of(
        _bare("a", "one", generators=generators or (_greeter(),)),
        config=config,
    )


def _settings_written(registry: Registry, name: str = "greet") -> str:
    generation = api.generate(api.load(RETAIL, registry), only=[name])
    return generation.artifacts[f"{name}/settings.txt"]


def test_a_generator_reads_its_own_settings(tmp_path: pathlib.Path) -> None:
    registry = _configured(
        tmp_path,
        """
        [generator.greet]
        greeting = "hello"
        """,
    )
    assert _settings_written(registry) == "greeting='hello'\n"


def test_settings_are_empty_when_the_file_gives_none(
    tmp_path: pathlib.Path,
) -> None:
    registry = _configured(tmp_path, "")
    assert _settings_written(registry) == ""
    assert Context(model=load(RETAIL)).settings == {}


def test_a_generator_sees_no_other_generators_settings(
    tmp_path: pathlib.Path,
) -> None:
    """Each gets its own context; one generator's table is not a channel."""
    registry = _configured(
        tmp_path,
        """
        [generator.greet]
        greeting = "hello"
        """,
        _greeter(),
        _greeter("other", greeting=str),
    )
    assert _settings_written(registry, "other") == ""


def test_settings_cannot_be_changed_by_the_generator_reading_them(
    tmp_path: pathlib.Path,
) -> None:
    registry = _configured(
        tmp_path,
        """
        [generator.greet]
        greeting = "hello"
        """,
    )
    settings = registry.settings("greet")
    with pytest.raises(TypeError):
        settings["greeting"] = "changed"  # type: ignore[index]


def test_a_table_naming_no_generator_is_refused(tmp_path: pathlib.Path) -> None:
    """`[generator.greeet]` configures nothing and reads as if it did."""
    with pytest.raises(ExtensionError, match="names no registered generator"):
        _configured(
            tmp_path,
            """
            [generator.greeet]
            greeting = "hello"
            """,
        )


def test_an_undeclared_setting_is_refused(tmp_path: pathlib.Path) -> None:
    """V001's argument, one table down: a typo here does nothing, silently."""
    with pytest.raises(ExtensionError, match="unknown key 'greating'") as err:
        _configured(
            tmp_path,
            """
            [generator.greet]
            greating = "hello"
            """,
        )
    assert "varda.toml" in str(err.value)


@pytest.mark.parametrize(
    ("kind", "value"),
    [(str, "3"), (int, '"3"'), (int, "true"), (bool, "1"), (float, '"1.5"')],
)
def test_a_setting_of_the_wrong_type_is_refused(
    tmp_path: pathlib.Path, kind: type, value: str
) -> None:
    """A boolean is never a number here, although Python counts it as one."""
    with pytest.raises(ExtensionError, match="expected a"):
        _configured(
            tmp_path,
            f"""
            [generator.greet]
            n = {value}
            """,
            _greeter(n=kind),
        )


def test_a_whole_number_is_a_float_setting(tmp_path: pathlib.Path) -> None:
    """TOML writes `2` and `2.0` apart, and a person means one thing by both."""
    registry = _configured(
        tmp_path,
        """
        [generator.greet]
        n = 2
        """,
        _greeter(n=float),
    )
    assert registry.settings("greet") == {"n": 2.0}
    assert isinstance(registry.settings("greet")["n"], float)


def test_a_generator_table_that_is_not_a_table_is_refused(
    tmp_path: pathlib.Path,
) -> None:
    with pytest.raises(ExtensionError, match="one table per generator"):
        _configured(tmp_path, "generator = 3")


def test_a_setting_of_a_type_toml_cannot_give_is_refused() -> None:
    with pytest.raises(ExtensionError, match="a setting is one of"):
        activate(_bare("a", "one", generators=(_greeter(n=dict),)))


def test_generate_and_verify_read_the_same_settings(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The settings live in a file, so the two commands cannot disagree.

    Changing the file is drift like changing the model is: the committed
    output no longer matches what the repository says to produce.
    """
    out = tmp_path / "out"
    config = tmp_path / "cfg"
    config.mkdir()
    base = [str(RETAIL), "--out", str(out), "--only", "greet"]
    before = _configured(config, '[generator.greet]\ngreeting = "hello"\n')
    assert cli.main(["generate", *base], registry=before) == 0
    assert cli.main(["verify", *base], registry=before) == 0
    after = _configured(config, '[generator.greet]\ngreeting = "bye"\n')
    capsys.readouterr()
    assert cli.main(["verify", *base], registry=after) == 1
    assert "settings.txt differs" in capsys.readouterr().out


# --- an enum range is a column of codes ---------------------------------------


def coded(
    tmp_path: pathlib.Path,
    values: Sequence[str] = ("ROAD", "RAIL", "SEA", "AIR"),
    **column: Any,
) -> Model:
    """Load a dimension whose `mode` column holds a code of `TransportMode`."""
    table = dimension()
    # Sized, so SQL Server, which refuses an unsized string, can be asked.
    table["attributes"]["d_id"]["annotations"]["varda:max_length"] = 20
    table["attributes"]["mode"] = {
        "range": "TransportMode",
        "annotations": {
            "varda:role": "ATTRIBUTE",
            **{f"varda:{k}": v for k, v in column.items()},
        },
    }
    schema = {
        "id": "https://example.org/t",
        "name": "t",
        "prefixes": {
            "linkml": "https://w3id.org/linkml/",
            "varda": "https://w3id.org/varda/",
        },
        "default_prefix": "t",
        "default_range": "string",
        "imports": ["linkml:types"],
        "enums": {
            "TransportMode": {
                "permissible_values": {v: {} for v in values},
            }
        },
        "classes": {"DimShipment": table},
    }
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(schema, sort_keys=False), encoding="utf-8")
    return load(path)


def _mode(model: Model) -> Column:
    column = model.tables[0].column("mode")
    assert column is not None
    return column


def test_an_enum_range_is_a_column_of_its_codes(tmp_path: pathlib.Path) -> None:
    """V804 used to refuse it, which left a code list nothing could check.

    Stored as text as wide as its longest code, with a `CHECK` that the
    database enforces: a value outside the list is refused on the write.
    """
    model = coded(tmp_path)
    column = _mode(model)
    assert column.type_chain == ("TransportMode", "string")
    assert column.enum is not None
    assert column.enum.codes == ("ROAD", "RAIL", "SEA", "AIR")
    assert not codes(model)
    ddl = generate_sql(model, dialect_name="duckdb")
    assert '"mode" VARCHAR(4)' in ddl
    assert (
        "CHECK (\"mode\" IN (\n        'ROAD',\n        'RAIL',\n"
        "        'SEA',\n        'AIR'))"
    ) in ddl
    con = duckdb.connect()
    con.execute(ddl)
    con.execute("INSERT INTO mart.dim_shipment VALUES (1, 'a', 'ROAD')")
    con.execute("INSERT INTO mart.dim_shipment VALUES (2, 'b', NULL)")
    with pytest.raises(duckdb.ConstraintException):
        con.execute("INSERT INTO mart.dim_shipment VALUES (3, 'c', 'BIKE')")


def test_a_code_list_left_to_the_loader_is_an_assertion(
    tmp_path: pathlib.Path,
) -> None:
    """Where no `CHECK` is emitted, the assertions find what one would refuse.

    Each value outside the list once, with its rows: the fix is per value.
    """
    model = coded(tmp_path)
    ddl = generate_sql(model, dialect_name="duckdb", level="asserted")
    assert "CHECK" not in ddl.split(");")[0]
    assert (
        "-- mode holds a code of TransportMode; this level leaves it to the "
        "loader, so\n-- the assertions check it."
    ) in ddl
    con = duckdb.connect()
    con.execute(ddl)
    con.execute(
        "INSERT INTO mart.dim_shipment VALUES "
        "(1, 'a', 'ROAD'), (2, 'b', 'Road'), (3, 'c', 'Road'), (4, 'd', NULL)"
    )
    script = generate_assertions(model)
    assert "holds a code of TransportMode" in script
    query = next(q for q in script.split(";") if "NOT IN" in q)
    assert con.execute(query).fetchall() == [("Road", 2)]


def test_snowflake_has_no_check_and_says_so(tmp_path: pathlib.Path) -> None:
    """Not unenforced: absent, so the code list is the assertions' always."""
    ddl = generate_sql(coded(tmp_path), dialect_name="snowflake")
    assert "CHECK" not in ddl.split(");")[0]
    assert "snowflake has no CHECK constraint" in ddl
    bare = generate_sql(coded(tmp_path), dialect_name="duckdb", level="none")
    assert "CHECK" not in bare
    assert "assertions.sql" not in bare


def test_sql_server_is_sized_by_the_codes(tmp_path: pathlib.Path) -> None:
    """A width the codes give is a width, so SQL Server needs no other."""
    ddl = generate_sql(coded(tmp_path), dialect_name="sqlserver")
    assert '"mode" VARCHAR(4)' in ddl


def test_a_declared_width_may_be_wider_but_not_narrower(
    tmp_path: pathlib.Path,
) -> None:
    """Wider is a list allowed to grow; narrower refuses codes it lists."""
    wide = coded(tmp_path, max_length=10)
    assert not codes(wide)
    assert '"mode" VARCHAR(10)' in generate_sql(wide)
    narrow = coded(tmp_path, max_length=3)
    found = [f for f in findings(narrow) if f.code == "V805"]
    assert len(found) == 1
    assert "'ROAD', 'RAIL'" in found[0].message
    assert "at least 4" in found[0].message


def test_an_enum_with_no_values_is_still_refused(
    tmp_path: pathlib.Path,
) -> None:
    """A column needs codes to hold; an empty enum lists none."""
    model = coded(tmp_path, values=())
    found = [f for f in findings(model) if f.code == "V804"]
    assert len(found) == 1
    assert "no permissible values" in found[0].message


def test_the_sqlalchemy_module_checks_the_codes(tmp_path: pathlib.Path) -> None:
    """An expression rather than SQL text, so each engine quotes it itself."""
    model = coded(tmp_path)
    module = _module(gen_sqlalchemy.generate(model), tmp_path, "coded")
    engine = sa.create_engine("sqlite://")
    module.metadata.schema = None
    table = module.metadata.tables["mart.dim_shipment"]
    table.schema = None
    module.metadata.create_all(engine)
    with engine.begin() as con:
        con.execute(table.insert().values(d_key=1, d_id="a", mode="SEA"))
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as con:
        con.execute(table.insert().values(d_key=2, d_id="b", mode="BIKE"))
    assert '"codes_unenforced"' not in gen_sqlalchemy.generate(model)
    for level in ("asserted", "none"):
        weaker = gen_sqlalchemy.generate(model, level=level)
        assert "CheckConstraint" not in weaker
        assert '"codes_unenforced": ["mode"]' in weaker, level


# ---------------------------------------------------------------------------
# Annotations on an enum and its values
# ---------------------------------------------------------------------------

_SOURCE_PROFILE = """
    id: https://example.org/src
    name: src
    prefixes:
      linkml: https://w3id.org/linkml/
      src: https://example.org/src/
    default_prefix: src
    default_range: string
    imports: [linkml:types]
    classes:
      SrcEnumAnnotations:
        annotations:
          src:applies_to: enum
        attributes:
          system:
            required: true
      SrcValueAnnotations:
        annotations:
          src:applies_to: permissible_value
        attributes:
          source_value:
            multivalued: true
          rank:
            range: integer
          kind:
            range: ValueKind
    enums:
      ValueKind:
        permissible_values:
          PRIMARY: {}
          LEGACY: {}
"""


def _source(tmp_path: pathlib.Path) -> Extension:
    """Build an extension whose profile annotates enums and their values."""
    path = tmp_path / "src.yaml"
    path.write_text(textwrap.dedent(_SOURCE_PROFILE).strip(), encoding="utf-8")
    return _bare("src", "src", profile=path)


def _sourced(
    tmp_path: pathlib.Path,
    enum: dict[str, Any],
    values: dict[str, dict[str, Any]],
    **extra: Any,
) -> Model:
    """Load `coded`'s model with these annotations on `TransportMode`.

    ``values`` maps a code to its value's annotations; ``extra`` goes on
    the enum beside them, as LinkML's own metaslots.
    """
    coded(tmp_path)
    path = tmp_path / "t.yaml"
    schema = yaml.safe_load(path.read_text(encoding="utf-8"))
    schema["prefixes"]["src"] = "https://example.org/src/"
    declared = schema["enums"]["TransportMode"]
    declared.update(extra, annotations=enum)
    for code, tagged in values.items():
        declared["permissible_values"][code] = {"annotations": tagged}
    path.write_text(yaml.safe_dump(schema), encoding="utf-8")
    return load(path, _source(tmp_path))


def test_an_enum_and_its_values_carry_their_annotations(
    tmp_path: pathlib.Path,
) -> None:
    """In the snapshot, where a generator — an extension's too — reads them.

    LinkML read them and the snapshot dropped them, so no generator could
    reach a value's source spelling however its extension declared it. A
    column ranged on the enum holds the model's own, not a copy.
    """
    model = _sourced(
        tmp_path,
        {"src:system": "erp"},
        {"ROAD": {"src:source_value": ["R", "Road"], "src:rank": 1}},
    )
    enum = model.enum("TransportMode")
    assert enum is not None
    assert enum.annotations["src:system"] == "erp"
    road = enum.value("ROAD")
    assert road is not None
    assert road.annotations["src:source_value"] == ["R", "Road"]
    assert road.enum is enum
    assert str(road) == "TransportMode.ROAD"
    assert _mode(model).enum is enum
    assert codes(model) == set()


def test_annotations_on_an_enum_are_checked_as_a_tables_are(
    tmp_path: pathlib.Path,
) -> None:
    """Each rule a table's annotations meet, met by an enum's and a value's.

    `varda:max_length: oops` on a value used to pass with no finding at all.
    """
    model = _sourced(
        tmp_path,
        {"src:sytem": "erp"},
        {
            "ROAD": {"src:rank": "first", "varda:max_length": "oops"},
            "SEA": {"src:kind": "BOGUS"},
            "AIR": {"src:rank": [1, 2]},
        },
    )
    said = sorted((f.code, str(f.subject), f.message) for f in findings(model))
    assert said == [
        (
            "V001",
            "TransportMode",
            (
                "unknown enum annotation 'src:sytem'; declare it in src.yaml "
                "or fix the typo"
            ),
        ),
        (
            "V001",
            "TransportMode.ROAD",
            (
                "unknown permissible value annotation 'varda:max_length'; "
                "declare it in varda.yaml or fix the typo"
            ),
        ),
        (
            "V002",
            "TransportMode.SEA",
            (
                "src:kind is 'BOGUS', which is not a value of ValueKind; "
                "expected one of PRIMARY, LEGACY"
            ),
        ),
        (
            "V006",
            "TransportMode",
            "no src:system; src.yaml requires it on every enum",
        ),
        (
            "V007",
            "TransportMode.AIR",
            "src:rank is a list; it takes one integer",
        ),
        (
            "V007",
            "TransportMode.ROAD",
            "src:rank is 'first', which is not a whole number",
        ),
    ]


def test_an_enum_names_the_class_that_governs_it(
    tmp_path: pathlib.Path,
) -> None:
    """LinkML's `instantiates`, read off an enum and checked as a table's."""
    right = _sourced(
        tmp_path,
        {"src:system": "erp"},
        {},
        instantiates=["src:SrcEnumAnnotations"],
    )
    assert codes(right) == set()
    wrong = _sourced(
        tmp_path,
        {"src:system": "erp"},
        {},
        instantiates=["src:SrcValueAnnotations"],
    )
    [found] = findings(wrong)
    assert found.code == "V005"
    assert "governs a permissible value and this is an enum" in found.message


def test_an_imported_enums_findings_name_its_file(
    tmp_path: pathlib.Path,
) -> None:
    """As an imported table's do, and `--skip-imported` leaves them out."""
    codes_file = tmp_path / "codes.yaml"
    codes_file.write_text(
        yaml.safe_dump(
            {
                "id": "https://example.org/codes",
                "name": "codes",
                "prefixes": {"linkml": "https://w3id.org/linkml/"},
                "imports": ["linkml:types"],
                "enums": {
                    "Mode": {
                        "permissible_values": {
                            "SEA": {"annotations": {"varda:nonsense": 1}}
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    table = dimension()
    table["attributes"]["mode"] = {
        "range": "Mode",
        "annotations": {"varda:role": "ATTRIBUTE"},
    }
    model = build(tmp_path, {"DimShipment": table}, imports=["codes"])
    enum = model.enum("Mode")
    assert enum is not None
    assert enum.origin == "codes.yaml"
    [found] = findings(model)
    assert (found.code, str(found.subject)) == ("V001", "Mode.SEA")
    assert found.origin == "codes.yaml"
    assert findings(model, skip_imported=True) == []


def test_ext_command_lists_enum_annotations(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each target the profile annotates, the long one under a short label."""
    registry = Registry.of(_source(tmp_path))
    assert cli.main(["ext", "src"], registry=registry) == 0
    out = capsys.readouterr().out
    assert "    enum        src:system" in out
    assert "    enum value  src:kind, src:rank, src:source_value" in out


# ---------------------------------------------------------------------------
# Enum storage — text with a check, or a type of its own
# ---------------------------------------------------------------------------


def test_native_enums_make_each_code_list_a_type(
    tmp_path: pathlib.Path,
) -> None:
    """`--enums native`: a type of its own, named after the enum.

    At every level, because a type is what the column is rather than a
    claim about it, as `VARCHAR(20)` is: under `none` the `CHECK` would go,
    and the type stays and still refuses a code it does not hold.
    """
    model = coded(tmp_path)
    for level in gen_sql.LEVELS:
        ddl = generate_sql(
            model, dialect_name="duckdb", level=level, enums="native"
        )
        assert (
            'CREATE TYPE "mart"."transport_mode" AS ENUM (\n'
            "    'ROAD',\n    'RAIL',\n    'SEA',\n    'AIR'\n);\n"
        ) in ddl
        assert '    "mode" "mart"."transport_mode"' in ddl
        assert "CHECK" not in ddl
        assert "holds a code of" not in ddl
        con = duckdb.connect()
        con.execute(ddl)
        con.execute("insert into mart.dim_shipment values (1, 'a', 'SEA')")
        with pytest.raises(duckdb.ConversionException):
            con.execute("insert into mart.dim_shipment values (2, 'b', 'BIKE')")
    postgres = generate_sql(model, enums="native")
    assert 'CREATE TYPE "mart"."transport_mode" AS ENUM (' in postgres
    assert "-- Enums: native\n" in postgres
    assert "CREATE TYPE" not in generate_sql(model)


@pytest.mark.parametrize("dialect", ["sqlserver", "snowflake"])
def test_native_enums_are_text_where_the_engine_has_no_enum_type(
    tmp_path: pathlib.Path, dialect: str
) -> None:
    """The DDL `check` would write, and the file says why."""
    model = coded(tmp_path)
    native = generate_sql(model, dialect_name=dialect, enums="native")
    note = f"-- {dialect} has no enum type: code lists are as under check.\n"
    assert note in native
    check = generate_sql(model, dialect_name=dialect)
    assert native.replace(note, "").replace("native", "check") == check


def test_an_enum_type_may_not_take_a_name_already_taken(
    tmp_path: pathlib.Path,
) -> None:
    """PostgreSQL gives every table a type of its own name.

    So a type named as a table stops the DDL at the second of the two, and
    two enums whose names come to one type name would stop it too. Said
    when generating, naming both, rather than by the database.
    """
    coded(tmp_path)
    path = tmp_path / "t.yaml"
    written = yaml.safe_load(path.read_text(encoding="utf-8"))
    table = written["classes"]["DimShipment"]
    table["annotations"]["varda:physical_name"] = "transport_mode"
    path.write_text(yaml.safe_dump(written), encoding="utf-8")
    model = load(path)
    with pytest.raises(GenerationError, match="already table transport_mode"):
        generate_sql(model, enums="native")
    generate_sql(model)

    del table["annotations"]["varda:physical_name"]
    written["enums"]["Transport_Mode"] = written["enums"]["TransportMode"]
    table["attributes"]["other"] = {
        "range": "Transport_Mode",
        "annotations": {"varda:role": "ATTRIBUTE"},
    }
    path.write_text(yaml.safe_dump(written), encoding="utf-8")
    model = load(path)
    with pytest.raises(GenerationError, match="the type of TransportMode"):
        generate_sql(model, enums="native")
    with pytest.raises(GenerationError, match="Known modes: check, native"):
        generate_sql(model, enums="domain")


def test_the_module_has_each_code_list_as_an_enum_class(
    tmp_path: pathlib.Path,
) -> None:
    """A `StrEnum` whose values are the codes, under either mode.

    A member is named as its code wherever Python takes the code as a name,
    and otherwise as one spelled from it. Under `check` the column stays
    text, so a row holding a code the list has since dropped still reads,
    and `info["codes"]` is the way from the column to its class.
    """
    codes = (
        "SEA",
        "road freight",
        "01",
        "class",
        "_x",
        "mro",
        "a-b",
        "a b",
        "a_b",
        "\ufb01",
        "fi",
    )
    model = coded(tmp_path, values=codes)
    module = _module(
        gen_sqlalchemy.generate(model, level="none"), tmp_path, "m"
    )
    members = module.TransportMode
    assert [m.value for m in members] == list(codes)
    assert [m.name for m in members] == [
        "SEA",
        "V_road_freight",
        "V_01",
        "V_class",
        "V__x",
        "V_mro",
        "V_a_b",
        "V_a_b_2",
        "a_b",
        "V__",
        "fi",
    ]
    assert members.SEA == "SEA"
    table = module.metadata.tables["mart.dim_shipment"]
    assert table.c["mode"].info["codes"] == "TransportMode"
    assert getattr(module, table.c["mode"].info["codes"]) is members
    assert isinstance(table.c["mode"].type, sa.String)
    engine = sa.create_engine("sqlite://")
    module.metadata.schema = None
    table.schema = None
    module.metadata.create_all(engine)
    with engine.begin() as con:
        con.execute(table.insert().values(d_key=1, d_id="a", mode=members.SEA))
        con.execute(table.insert().values(d_key=2, d_id="b", mode="PIPE"))
        read = con.execute(sa.select(table.c.mode).order_by(table.c.d_key))
        assert list(read.scalars()) == ["SEA", "PIPE"]


def test_the_module_types_a_column_by_its_enum_natively(
    tmp_path: pathlib.Path,
) -> None:
    """On DuckDB the column is the type and reads back as a member.

    On an engine with no enum type the column is text, and the table's own
    `CHECK` stands in for the type: emitted only there, so DuckDB is not
    given a constraint its type already states.
    """
    model = coded(tmp_path)
    source = gen_sqlalchemy.generate(model, enums="native")
    assert "Enums: native" in source
    module = _module(source, tmp_path, "native")
    members = module.TransportMode
    table = module.metadata.tables["mart.dim_shipment"]
    assert table.c["mode"].type is module.transport_mode
    engine = sa.create_engine(f"duckdb:///{tmp_path / 'native.duckdb'}")
    try:
        with engine.begin() as db:
            db.execute(sa.text("create schema mart"))
        module.metadata.create_all(engine)
        with engine.begin() as db:
            db.execute(table.insert().values(d_key=1, d_id="a", mode="SEA"))
            read = db.execute(sa.select(table.c.mode)).scalar_one()
            assert read is members.SEA
            with pytest.raises(sa.exc.DBAPIError, match="BIKE"):
                db.execute(
                    table.insert().values(d_key=2, d_id="b", mode="BIKE")
                )
    finally:
        engine.dispose()

    lite = _module(source, tmp_path, "native_lite")
    lite.metadata.schema = None
    lite.transport_mode.schema = None
    lite_table = lite.metadata.tables["mart.dim_shipment"]
    lite_table.schema = None
    sqlite = sa.create_engine("sqlite://")
    lite.metadata.create_all(sqlite)
    with sqlite.begin() as con:
        con.execute(lite_table.insert().values(d_key=1, d_id="a", mode="SEA"))
    with pytest.raises(sa.exc.IntegrityError), sqlite.begin() as con:
        con.execute(lite_table.insert().values(d_key=2, d_id="b", mode="BIKE"))
    for level in ("asserted", "none"):
        weaker = gen_sqlalchemy.generate(model, level=level, enums="native")
        assert "CheckConstraint" not in weaker
        assert "codes_unenforced" not in weaker, level


def test_native_enums_adopt_a_database_that_has_the_types(
    tmp_path: pathlib.Path,
) -> None:
    """A mart built before, whose types are already named after the enums.

    `create_all` creates neither the type nor the table, both being there,
    and the loader reads and writes through the type it found.
    """
    path = tmp_path / "adopted.duckdb"
    con = duckdb.connect(str(path))
    con.execute(
        "create schema mart; "
        "create type mart.transport_mode as enum "
        "('ROAD', 'RAIL', 'SEA', 'AIR'); "
        "create table mart.dim_shipment (d_key integer primary key, "
        "d_id varchar(20) not null unique, mode mart.transport_mode); "
        "insert into mart.dim_shipment values (1, 'a', 'RAIL')"
    )
    con.close()
    model = coded(tmp_path)
    source = gen_sqlalchemy.generate(model, enums="native")
    module = _module(source, tmp_path, "adopted_enums")
    members = module.TransportMode
    table = module.metadata.tables["mart.dim_shipment"]
    engine = sa.create_engine(f"duckdb:///{path}")
    try:
        module.metadata.create_all(engine)
        with engine.begin() as db:
            db.execute(
                table.insert().values(d_key=2, d_id="b", mode=members.AIR)
            )
            read = db.execute(sa.select(table.c.mode).order_by(table.c.d_key))
            assert list(read.scalars()) == [members.RAIL, members.AIR]
    finally:
        engine.dispose()


@pytest.mark.parametrize("enums", gen_sql.ENUM_MODES)
@pytest.mark.parametrize("level", gen_sql.LEVELS)
def test_the_module_and_the_ddl_build_the_same_code_lists(
    tmp_path: pathlib.Path, level: str, enums: str
) -> None:
    """The equivalence check, for a model whose column holds codes.

    Built by SQLAlchemy itself this time, through DuckDB's dialect, because
    whether the type or the `CHECK` is emitted is decided there: compiling
    each table, as the check without codes does, would skip both.
    """
    model = coded(tmp_path, values=("SEA", "road freight", "it's"))
    theirs = duckdb.connect()
    theirs.execute(
        generate_sql(model, dialect_name="duckdb", level=level, enums=enums)
    )
    source = gen_sqlalchemy.generate(model, level=level, enums=enums)
    module = _module(source, tmp_path, f"coded_{level}_{enums}")
    path = tmp_path / "ours.duckdb"
    engine = sa.create_engine(f"duckdb:///{path}")
    try:
        with engine.begin() as db:
            db.execute(sa.text("create schema mart"))
        module.metadata.create_all(engine)
    finally:
        engine.dispose()
    ours = duckdb.connect(str(path))
    built = _duckdb_catalog(ours)
    assert built[3] == ([("transport_mode",)] if enums == "native" else [])
    assert _duckdb_catalog(theirs) == built


@pytest.mark.parametrize("enums", gen_sql.ENUM_MODES)
def test_a_module_with_code_lists_is_already_formatted(
    tmp_path: pathlib.Path, enums: str
) -> None:
    """The classes, the types and the guarded checks, as `ruff` writes them.

    A code too long for its line is wrapped, as a long `info` string is.
    """
    model = coded(tmp_path, values=("SEA", "road freight", "x" * 70, 'q"'))
    source = gen_sqlalchemy.generate(model, enums=enums)
    written = tmp_path / "mart.py"
    written.write_text(source, encoding="utf-8")
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not on PATH")
    # S603: the arguments are a resolved executable, literals, and a path
    # written two lines above into a directory pytest made.
    run = subprocess.run(  # noqa: S603
        [ruff, "format", "--check", "--line-length", "80", str(written)],
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr


def test_the_cli_asks_for_native_enums(tmp_path: pathlib.Path) -> None:
    """One flag, read by every generator that stores or compares codes."""
    model = coded(tmp_path)
    assert model.source is not None
    out = tmp_path / "out"
    args = ["generate", str(model.source), "--out", str(out)]
    assert cli.main([*args, "--enums", "native", "--dialect", "duckdb"]) == 0
    sql = (out / "sql" / "mart.sql").read_text(encoding="utf-8")
    module = (out / "python" / "mart.py").read_text(encoding="utf-8")
    assert 'CREATE TYPE "mart"."transport_mode" AS ENUM (' in sql
    assert "transport_mode = sa.Enum(" in module
    assert cli.main([*args, "--enums", "domain"]) != 0


# ---------------------------------------------------------------------------
# No schema — every name the connection's default schema's
# ---------------------------------------------------------------------------


def test_an_empty_schema_names_none() -> None:
    """`--schema ""`: every name bare, wherever the connection points.

    It rendered `CREATE SCHEMA ""` and `""."dim_customer"`, which no engine
    takes. Now every SQL file names its tables bare, and each runs in
    DuckDB's default schema — the catalog queries asking for the current
    schema rather than one named, so applied comments find no drift.
    """
    model = load(RETAIL)
    ddl = generate_sql(model, "", "duckdb", keys="sequence")
    assert "CREATE SCHEMA" not in ddl
    assert '""' not in ddl
    assert "-- No schema: each name is the connection's default" in ddl
    assert 'CREATE TABLE "dim_customer" (' in ddl
    assert "nextval('\"dim_customer_customer_key_seq\"')" in ddl
    conn = duckdb.connect()
    conn.execute(ddl)
    comments = gen_comments.generate(model, schema="", dialect_name="duckdb")
    for script in (
        generate_assertions(model, ""),
        generate_expectations(model, ""),
        comments,
    ):
        assert '""' not in script
        for statement in _statements(script):
            conn.execute(statement).fetchall()
    held = conn.execute(
        "select table_schema, count(*) from information_schema.tables "
        "group by 1"
    ).fetchall()
    assert held == [("main", len(model.tables))]
    drift = gen_binding_assertions.generate(
        model, schema="", dialect_name="duckdb"
    )
    assert "WHERE schema_name = current_schema()" in drift
    assert [
        r for q in _statements(drift) for r in conn.execute(q).fetchall()
    ] == []


def test_the_module_without_a_schema_keys_its_tables_by_name(
    tmp_path: pathlib.Path,
) -> None:
    """`sa.MetaData()`, so `metadata.tables["dim_customer"]` finds it.

    `sa.MetaData(schema="")` keyed every table `.dim_customer`. Bare, the
    module also creates its tables on SQLite, which has no schemas, with
    nothing changed by hand.
    """
    model = load(RETAIL)
    source = gen_sqlalchemy.generate(model, "")
    assert "metadata = sa.MetaData()\n" in source
    module = _module(source, tmp_path, "bare")
    assert "dim_customer" in module.metadata.tables
    engine = sa.create_engine("sqlite://")
    module.metadata.create_all(engine)
    inspector = sa.inspect(engine)
    assert sorted(inspector.get_table_names()) == sorted(
        t.physical for t in model.tables
    )
    assert inspector.get_foreign_keys("fct_sale")


@pytest.mark.parametrize("keys", gen_sql.KEY_MODES)
def test_the_module_and_the_ddl_agree_without_a_schema(
    tmp_path: pathlib.Path, keys: str
) -> None:
    """The equivalence check, in the connection's own schema."""
    model = load(RETAIL)
    theirs = duckdb.connect()
    theirs.execute(generate_sql(model, "", "duckdb", keys=keys))
    source = gen_sqlalchemy.generate(model, "", keys=keys)
    module = _module(source, tmp_path, f"bare_{keys}")
    ours = duckdb.connect()
    dialect = _sa_dialect(sa_postgresql)
    for table in module.metadata.sorted_tables:
        for column in table.columns:
            if isinstance(column.default, sa.Sequence):
                sequence = CreateSequence(column.default)
                ours.execute(str(sequence.compile(dialect=dialect)))
        ours.execute(str(CreateTable(table).compile(dialect=dialect)))
    assert _duckdb_catalog(theirs, "main") == _duckdb_catalog(ours, "main")


def test_native_enums_without_a_schema(tmp_path: pathlib.Path) -> None:
    """A type is the connection's default schema's, as its table is."""
    model = coded(tmp_path)
    ddl = generate_sql(model, "", "duckdb", enums="native")
    assert 'CREATE TYPE "transport_mode" AS ENUM (' in ddl
    assert '    "mode" "transport_mode"' in ddl
    theirs = duckdb.connect()
    theirs.execute(ddl)
    source = gen_sqlalchemy.generate(model, "", enums="native")
    module = _module(source, tmp_path, "bare_enums")
    path = tmp_path / "bare.duckdb"
    engine = sa.create_engine(f"duckdb:///{path}")
    try:
        module.metadata.create_all(engine)
    finally:
        engine.dispose()
    ours = duckdb.connect(str(path))
    assert _duckdb_catalog(ours, "main")[3] == [("transport_mode",)]
    assert _duckdb_catalog(theirs, "main") == _duckdb_catalog(ours, "main")


def test_sql_server_comments_without_a_schema_name_the_default_one(
    tmp_path: pathlib.Path,
) -> None:
    """`sp_addextendedproperty` takes a name or a variable, not a call.

    So the file declares the default schema once, at its top, and every
    statement names the variable; the catalog queries call `SCHEMA_NAME()`
    themselves.
    """
    model = _documented(tmp_path)
    script = gen_comments.generate(model, schema="", dialect_name="sqlserver")
    assert script.count("DECLARE @schema sysname = SCHEMA_NAME();") == 1
    assert "@level0name = @schema" in script
    assert "OBJECT_ID(N'[dim_party]')" in script
    assert "N''" not in script
    drift = gen_binding_assertions.generate(
        model, schema="", dialect_name="sqlserver"
    )
    assert "WHERE s.name = SCHEMA_NAME()" in drift
    named = gen_binding_assertions.generate(model, dialect_name="sqlserver")
    assert "WHERE s.name = N'mart'" in named


def test_the_manifest_without_a_schema_names_tables_bare(
    tmp_path: pathlib.Path,
) -> None:
    """No `schema` in the source, and each table by its name alone."""
    model = _documented(tmp_path)
    manifest = _valid_manifest(gen_bindings.generate(model, schema=""))
    assert "schema" not in manifest["source"]
    names = [t["name"] for t in manifest["tables"]]
    assert names == [t.physical for t in model.tables]
    joins = [
        c["joins"]
        for t in manifest["tables"]
        for c in t["columns"]
        if "joins" in c
    ]
    assert joins
    assert all("." not in j for j in joins)


def test_the_cli_takes_an_empty_schema(tmp_path: pathlib.Path) -> None:
    """`--schema ""` reaches every generator, and `verify` agrees."""
    out = tmp_path / "out"
    args = [str(RETAIL), "--out", str(out), "--schema", ""]
    assert cli.main(["generate", *args]) == 0
    module = (out / "python" / "mart.py").read_text(encoding="utf-8")
    assert "metadata = sa.MetaData()\n" in module
    assert cli.main(["verify", *args]) == 0


# ---------------------------------------------------------------------------
# Binding — the ontology a model is bound to
# ---------------------------------------------------------------------------

ACME = "https://example.org/acme/def/"
CODES = f"{ACME}transport-codes"


def _term(name: str, *broader: str, **extra: Any) -> dict[str, Any]:
    """Build one term of a digest, under ``broader``."""
    out: dict[str, Any] = {
        "iri": f"{ACME}{name}",
        "kind": "term",
        "name": {"en": name.replace("-", " ").capitalize(), "nl": name},
        "definition": {"en": f"What {name} means."},
        "page": f"c/{name}.html",
        "status": "approved",
    }
    if broader:
        out["broader"] = [f"{ACME}{b}" for b in broader]
    out.update(extra)
    return out


def _coded(code: str, system: str = CODES) -> list[dict[str, str]]:
    return [{"code": code, "system": system}]


def _entities() -> list[dict[str, Any]]:
    """Build a transport mode's terms, with the cases a code list meets.

    Four coded kinds, one a draft and one nested a level down; one retired
    kind; and a kind with no code at all.
    """
    return [
        _term("transport-mode"),
        _term("road-transport", "transport-mode", notations=_coded("ROAD")),
        _term(
            "rail-transport",
            "transport-mode",
            notations=_coded("RAIL"),
            status="draft",
        ),
        _term("sea-transport", "transport-mode", notations=_coded("SEA")),
        _term("short-sea", "sea-transport", notations=_coded("SSS")),
        _term(
            "pipeline-transport",
            "transport-mode",
            notations=_coded("PIPE"),
            status="deprecated",
            replacedBy=[f"{ACME}road-transport"],
        ),
        _term("multimodal", "transport-mode"),
        {
            "iri": f"{ACME}ontology/Shipment",
            "kind": "class",
            "name": {"en": "Shipment"},
            "page": "o/Shipment.html",
        },
    ]


def pinned(
    tmp_path: pathlib.Path,
    entities: Sequence[dict[str, Any]] | None = None,
    enums: str = 'TransportModeCode = "acme:transport-mode"\n',
    groups: Sequence[dict[str, Any]] = (),
) -> pathlib.Path:
    """Write a digest and a `varda.toml` pinning it; return the file."""
    digest = {
        "format": "ontology-digest/1",
        "ontology": {
            "title": "Acme",
            "version": "1.4.0",
            "languages": ["en", "nl"],
            "defaultLanguage": "en",
            "prefixes": {"acme": ACME, "acmeo": f"{ACME}ontology/"},
            "modules": [],
        },
        "entities": list(_entities() if entities is None else entities),
        **({"groups": list(groups)} if groups else {}),
    }
    (tmp_path / "meaning").mkdir(exist_ok=True)
    (tmp_path / "meaning" / "acme-1.4.0.digest.json").write_text(
        json.dumps(digest), encoding="utf-8"
    )
    config = tmp_path / "varda.toml"
    config.write_text(
        "# The ontology this package is bound to.\n"
        "[bind]\n"
        'ontologies = { acme = "meaning/acme-1.4.0.digest.json" }\n'
        + (f"\n[bind.enums]\n{enums}" if enums else ""),
        encoding="utf-8",
    )
    return config


def _bind(config: pathlib.Path, *args: str) -> int:
    return cli.main(["--config", str(config), "bind", "enums", *args])


def test_a_code_list_is_the_codes_below_a_term(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A code list is the codes of the terms below a term.

    Every coded term below it at any depth, drafts included, sorted by
    code; a retired term left out and said so; a term with no code skipped.
    Each value means its term, so the meaning travels with the code into
    every generator that reads the enum.
    """
    config = pinned(tmp_path)
    assert _bind(config) == 0
    out = capsys.readouterr().out
    assert (
        "TransportModeCode: 4 codes below acme:transport-mode "
        "(RAIL, ROAD, SEA, SSS)"
    ) in out
    assert "left out PIPE: acme:pipeline-transport is deprecated" in out
    written = (tmp_path / "codes.yaml").read_text(encoding="utf-8")
    assert written.startswith("# Written by `varda bind enums`")
    assert "    # From acme 1.4.0, in code system acme:transport-codes.\n" in (
        written
    )
    view = SchemaView(str(tmp_path / "codes.yaml"))
    enum = view.get_enum("TransportModeCode")
    assert str(enum.enum_uri) == "acme:transport-mode"
    assert enum.title == "Transport mode"
    assert list(enum.permissible_values) == ["RAIL", "ROAD", "SEA", "SSS"]
    road = enum.permissible_values["ROAD"]
    assert str(road.meaning) == "acme:road-transport"
    assert road.title == "Road transport"
    assert road.description == "What road-transport means."
    assert set(view.schema.prefixes) == {"acme"}

    capsys.readouterr()
    assert _bind(config) == 0
    assert "is up to date" in capsys.readouterr().out


def test_a_generated_code_list_is_a_column_type(
    tmp_path: pathlib.Path,
) -> None:
    """A generated code list is a column type like any enum.

    The model imports the file and ranges a column on the enum; from there
    the database refuses a code the ontology does not have.
    """
    config = pinned(tmp_path)
    assert _bind(config) == 0
    table = dimension()
    table["attributes"]["mode"] = {
        "range": "TransportModeCode",
        "annotations": {"varda:role": "ATTRIBUTE"},
    }
    model = build(tmp_path, {"DimShipment": table}, imports=["codes"])
    column = model.tables[0].column("mode")
    assert column is not None
    assert column.enum is not None
    assert column.enum.codes == ("RAIL", "ROAD", "SEA", "SSS")
    assert column.enum.value("SEA") is not None
    assert not codes(model)
    con = duckdb.connect()
    con.execute(generate_sql(model, dialect_name="duckdb"))
    insert = "INSERT INTO mart.dim_shipment (d_key, d_id, mode) VALUES "
    con.execute(insert + "(1, 'a', 'SSS')")
    with pytest.raises(duckdb.ConstraintException):
        con.execute(insert + "(2, 'b', 'PIPE')")


def test_naming_a_term_adds_it_to_bind_enums(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Naming a term adds one line to ``[bind.enums]``.

    At the end of the table, with the file's comments kept, and the name
    made from the term's name unless one is given.
    """
    entities = [
        *_entities(),
        _term("warehouse"),
        _term("cold-store", "warehouse", notations=_coded("COLD", f"{ACME}wh")),
    ]
    config = pinned(tmp_path, entities)
    assert _bind(config, "acme:warehouse") == 0
    assert "added WarehouseCode to [bind.enums]" in capsys.readouterr().out
    assert config.read_text(encoding="utf-8").endswith(
        "[bind.enums]\n"
        'TransportModeCode = "acme:transport-mode"\n'
        'WarehouseCode = "acme:warehouse"\n'
    )
    assert config.read_text(encoding="utf-8").startswith("# The ontology")
    view = SchemaView(str(tmp_path / "codes.yaml"))
    assert set(view.all_enums()) == {"TransportModeCode", "WarehouseCode"}

    # Listed already, under its own name or another: refused, nothing written.
    before = config.read_text(encoding="utf-8")
    assert _bind(config, "acme:warehouse", "--name", "Depot") == 1
    assert "already lists acme:warehouse as WarehouseCode" in (
        capsys.readouterr().err
    )
    assert config.read_text(encoding="utf-8") == before


def test_a_config_with_no_code_lists_gets_the_table(
    tmp_path: pathlib.Path,
) -> None:
    config = pinned(tmp_path, enums="")
    assert _bind(config, "acme:transport-mode", "--name", "Mode") == 0
    assert config.read_text(encoding="utf-8").endswith(
        '\n[bind.enums]\nMode = "acme:transport-mode"\n'
    )


@pytest.mark.parametrize(
    ("term", "expected"),
    [
        (
            "acmeo:Shipment",
            "acmeo:Shipment is a class, not a term",
        ),
        (
            "acme:pipeline-transport",
            "acme:pipeline-transport is deprecated; use acme:road-transport",
        ),
        (
            "acme:nothing",
            "acme:nothing is not in the pinned digest (acme 1.4.0)",
        ),
        ("foo:x", "foo:x: none of the pinned digests declares its prefix"),
        ("acme:multimodal", "no term below acme:multimodal has a code"),
    ],
)
def test_a_term_that_gives_no_code_list_is_refused(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    term: str,
    expected: str,
) -> None:
    """A term that gives no code list is refused, and nothing written.

    Said in the ontology's words. The term is resolved before the config
    file is touched.
    """
    config = pinned(tmp_path, enums="")
    before = config.read_text(encoding="utf-8")
    assert _bind(config, term, "--name", "Mode") == 1
    assert expected in capsys.readouterr().err
    assert config.read_text(encoding="utf-8") == before
    assert not (tmp_path / "codes.yaml").exists()


def test_codes_in_two_systems_need_one_chosen(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Codes in two systems need one chosen.

    The ontology may give a term a code in each of several systems — the
    warehouse system's and a customs authority's. A list holds one.
    """
    entities = [
        *_entities(),
        _term(
            "air-transport",
            "transport-mode",
            notations=[*_coded("AIR"), *_coded("4", f"{ACME}customs")],
        ),
    ]
    config = pinned(tmp_path, entities)
    assert _bind(config) == 1
    err = capsys.readouterr().err
    assert "have codes in 2 systems (acme:customs, acme:transport-codes)" in err
    pinned(
        tmp_path,
        entities,
        'TransportModeCode = { term = "acme:transport-mode", '
        'system = "acme:customs" }\n',
    )
    assert _bind(config) == 0
    view = SchemaView(str(tmp_path / "codes.yaml"))
    # A code that YAML would read as a number is quoted, and stays text.
    assert list(view.get_enum("TransportModeCode").permissible_values) == ["4"]


def test_one_code_for_two_terms_is_refused(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    entities = [
        *_entities(),
        _term("truck", "road-transport", notations=_coded("ROAD")),
    ]
    assert _bind(pinned(tmp_path, entities)) == 1
    assert (
        "ROAD is the code of both acme:road-transport and acme:truck"
        in capsys.readouterr().err
    )


@pytest.mark.parametrize("code", ["01", "NO", "N/A: none", "#1", "- x", "a b"])
def test_a_code_reads_back_as_itself(tmp_path: pathlib.Path, code: str) -> None:
    """Written by hand rather than dumped, so each scalar is checked."""
    entities = [
        _term("transport-mode"),
        _term("odd", "transport-mode", notations=_coded(code)),
    ]
    assert _bind(pinned(tmp_path, entities)) == 0
    view = SchemaView(str(tmp_path / "codes.yaml"))
    assert list(view.get_enum("TransportModeCode").permissible_values) == [code]


def test_verify_fails_when_the_digest_moves_on(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``verify`` fails when the digest moves on and the codes do not.

    The file is generated, so it is held to the digest the way the DDL is
    held to the model: a new ontology release pinned without the code
    lists written again fails the build, and running the command fixes it.
    """
    config = pinned(tmp_path)
    assert _bind(config) == 0
    build(tmp_path, {"DimShipment": dimension()})
    args = ["--config", str(config)]
    gen = [str(tmp_path / "t.yaml"), "--out", str(tmp_path / "out")]
    assert cli.main([*args, "generate", *gen]) == 0
    assert cli.main([*args, "verify", *gen]) == 0
    pinned(
        tmp_path,
        [*_entities(), _term("air", "transport-mode", notations=_coded("AIR"))],
    )
    capsys.readouterr()
    assert cli.main([*args, "verify", *gen]) == 1
    assert "codes.yaml is not what the pinned digests give" in (
        capsys.readouterr().out
    )
    assert _bind(config) == 0
    assert cli.main([*args, "verify", *gen]) == 0


@pytest.mark.parametrize(
    ("bind", "expected"),
    [
        ('ontology = "x"\n', "[bind] has unknown key(s) 'ontology'"),
        ('ontologies = "x"\n', "[bind] ontologies maps a name to a digest"),
        (
            'ontologies = { acme = "missing.json" }\n',
            "no such digest: ",
        ),
        ("enums = { 9x = 'a' }\n", "'9x' is not an enum name"),
        ("enums = { X = 3 }\n", "X names a term"),
    ],
)
def test_bind_settings_are_checked(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    bind: str,
    expected: str,
) -> None:
    config = tmp_path / "varda.toml"
    config.write_text("[bind]\n" + bind.replace("9x", '"9x"'), encoding="utf-8")
    if "enums" in bind:
        config.write_text(
            config.read_text(encoding="utf-8")
            + 'ontologies = { a = "a.json" }\n',
            encoding="utf-8",
        )
    assert _bind(config, "acme:x") == 1
    assert expected in capsys.readouterr().err


def test_a_digest_of_another_format_is_refused(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A digest of another major version is refused.

    It may mean something else by the same field; reading it anyway would
    bind columns to the wrong thing.
    """
    config = pinned(tmp_path)
    digest = tmp_path / "meaning" / "acme-1.4.0.digest.json"
    raw = json.loads(digest.read_text(encoding="utf-8"))
    raw["format"] = "ontology-digest/2"
    digest.write_text(json.dumps(raw), encoding="utf-8")
    assert _bind(config) == 1
    assert "is not an ontology-digest/1 file (it says ontology-digest/2)" in (
        capsys.readouterr().err
    )


def test_no_bind_table_is_a_usage_error(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "varda.toml"
    config.write_text("exempt = []\n", encoding="utf-8")
    assert _bind(config) == 2
    assert "no [bind] table in varda.toml" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Transport mode", "TransportModeCode"),
        ("Élément de coût", "ElementDeCoutCode"),
        ("Country code", "CountryCode"),
        ("3PL provider", None),
        ("—", None),
    ],
)
def test_an_enum_is_named_after_its_term(
    name: str, expected: str | None
) -> None:
    assert bind_module.enum_name(name) == expected


# --- what is not bound says why ----------------------------------------------


def bound_model(
    tmp_path: pathlib.Path,
    classes: dict[str, Any],
    bind: str | None = "",
) -> Model:
    """Load a model under a `varda.toml` with this `[bind]` table.

    ``None`` writes no `[bind]` table at all.
    """
    config = tmp_path / "varda.toml"
    config.write_text(
        "" if bind is None else f"[bind]\n{bind}", encoding="utf-8"
    )
    registry = Registry.of(config=Config.load(config))
    return build(tmp_path, classes, registry=registry)


def _v909(model: Model) -> dict[str, str]:
    return {
        str(i.subject): i.message for i in findings(model) if i.code == "V909"
    }


def _shipment(**extra: Any) -> dict[str, Any]:
    """Build a dimension with a code, a key and history, to bind."""
    table = dimension(**extra)
    table["annotations"]["varda:scd"] = "TYPE_2"
    table["attributes"].update(
        {
            "durable_key": {
                "range": "integer",
                "required": True,
                "annotations": {"varda:role": "DURABLE_KEY"},
            },
            "valid_from": {
                "range": "datetime",
                "required": True,
                "annotations": {"varda:role": "VERSION_START"},
            },
            "valid_to": {
                "range": "datetime",
                "annotations": {"varda:role": "VERSION_END"},
            },
            "status": {"annotations": {"varda:role": "ATTRIBUTE"}},
        }
    )
    return table


def test_nothing_is_asked_of_a_model_with_no_bind_table(
    tmp_path: pathlib.Path,
) -> None:
    """A model that binds nothing meets nothing new."""
    assert not _v909(bound_model(tmp_path, {"DimShipment": _shipment()}, None))


def test_by_default_every_table_is_asked(tmp_path: pathlib.Path) -> None:
    """By default every table is asked, and no column.

    Binding starts table by table, and a first `[bind]` table is not met
    with a finding on every column.
    """
    found = _v909(
        bound_model(
            tmp_path,
            {
                "DimShipment": _shipment(),
                "DimCarrier": dimension(class_uri="acmeo:Carrier"),
                "DimParty": dimension(exact_mappings=["acmeo:Party"]),
                "DimCalendar": dimension(
                    annotations={
                        "varda:role": "DIMENSION",
                        "varda:scd": "TYPE_1",
                        "varda:unbound": "TECHNICAL",
                    }
                ),
            },
        )
    )
    assert found == {
        "DimShipment": (
            "bound to nothing: give it a class_uri or a mapping to what each "
            "row is, or say why not with varda:unbound (TECHNICAL, PENDING, "
            "EXTERNAL or OUT_OF_SCOPE)"
        )
    }


def test_columns_are_asked_when_bind_says_so(tmp_path: pathlib.Path) -> None:
    """Under `columns`, every column but a star's machinery is asked.

    The keys the warehouse assigns and the columns that tell one version
    from the next never mean a term. A natural key does, and is asked.
    """
    table = _shipment(class_uri="acmeo:Shipment")
    attributes = table["attributes"]
    attributes["tracking"] = {
        "slot_uri": "acmeo:trackingNumber",
        "annotations": {"varda:role": "ATTRIBUTE"},
    }
    attributes["weight"] = {
        "range": "decimal",
        "close_mappings": ["acmeo:grossWeight"],
        "annotations": {"varda:role": "ATTRIBUTE"},
    }
    attributes["batch"] = {
        "annotations": {"varda:role": "ATTRIBUTE", "varda:unbound": "PENDING"},
    }
    found = _v909(
        bound_model(tmp_path, {"DimShipment": table}, 'require = "columns"\n')
    )
    assert set(found) == {"DimShipment.d_id", "DimShipment.status"}
    assert found["DimShipment.status"].startswith(
        "bound to nothing: give it a slot_uri or a mapping to what it holds"
    )


def test_a_column_of_codes_is_bound_through_them(
    tmp_path: pathlib.Path,
) -> None:
    """A column of codes from the ontology is bound through them.

    What `varda bind enums` writes binds the column: the enum names its
    term, and each code means one.
    """
    config = pinned(tmp_path)
    assert _bind(config) == 0
    text = config.read_text(encoding="utf-8")
    config.write_text(
        text.replace("[bind]\n", '[bind]\nrequire = "columns"\n'),
        encoding="utf-8",
    )
    table = dimension(
        class_uri="acmeo:Shipment",
        annotations={
            "varda:role": "DIMENSION",
            "varda:scd": "TYPE_1",
        },
    )
    table["attributes"]["d_id"]["slot_uri"] = "acmeo:shipmentNumber"
    table["attributes"]["mode"] = {
        "range": "TransportModeCode",
        "annotations": {"varda:role": "ATTRIBUTE"},
    }
    registry = Registry.of(config=Config.load(config))
    model = build(
        tmp_path, {"DimShipment": table}, ["codes"], registry=registry
    )
    assert model.registry.bind is not None
    assert model.registry.bind.require == "columns"
    assert not _v909(model)


def test_a_table_s_reason_covers_its_columns(tmp_path: pathlib.Path) -> None:
    calendar = dimension(
        annotations={
            "varda:role": "DIMENSION",
            "varda:scd": "TYPE_1",
            "varda:unbound": "TECHNICAL",
        }
    )
    model = bound_model(
        tmp_path, {"DimCalendar": calendar}, 'require = "columns"\n'
    )
    assert model.tables[0].unbound == varda_snapshot.UnboundReason.TECHNICAL
    assert not _v909(model)


def test_bound_and_unbound_at_once_is_reported(tmp_path: pathlib.Path) -> None:
    """Bound and marked unbound at once is reported.

    At the tables level too: one of the two is out of date, and nobody
    reading the model can tell which.
    """
    table = dimension(class_uri="acmeo:Shipment")
    table["attributes"]["status"] = {
        "slot_uri": "acmeo:status",
        "annotations": {"varda:role": "ATTRIBUTE", "varda:unbound": "EXTERNAL"},
    }
    found = _v909(bound_model(tmp_path, {"DimShipment": table}))
    assert found == {
        "DimShipment.status": (
            "bound to acmeo:status and marked varda:unbound EXTERNAL; "
            "remove whichever is out of date"
        )
    }


def test_require_off_asks_nothing(tmp_path: pathlib.Path) -> None:
    model = bound_model(
        tmp_path, {"DimShipment": _shipment()}, 'require = "off"\n'
    )
    assert not _v909(model)


def test_an_unknown_reason_is_an_unknown_value(tmp_path: pathlib.Path) -> None:
    """The reasons are the profile's enum, checked as every enum is."""
    table = dimension()
    table["attributes"]["d_id"]["annotations"]["varda:unbound"] = "LATER"
    assert "V002" in codes(bound_model(tmp_path, {"DimShipment": table}))


def test_a_bad_require_stops_every_command(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A `require` level that does not exist stops every command.

    Checked when the registry is built, not when a rule happens to read it:
    a misspelt level would otherwise be a rule silently doing nothing.
    """
    config = tmp_path / "varda.toml"
    config.write_text('[bind]\nrequire = "all"\n', encoding="utf-8")
    with pytest.raises(bind_module.BindError, match="require is one of"):
        Registry.of(config=Config.load(config))
    build(tmp_path, {"DimShipment": dimension()})
    assert (
        cli.main(["--config", str(config), "check", str(tmp_path / "t.yaml")])
        == 1
    )
    assert "bind: " in capsys.readouterr().err


# --- the bindings against the pinned ontology --------------------------------

XSD = "http://www.w3.org/2001/XMLSchema#"
ONT = f"{ACME}ontology/"


def _entity(name: str, kind: str, **extra: Any) -> dict[str, Any]:
    """Build a class, property or term of the ontology namespace."""
    return {
        "iri": f"{ONT}{name}",
        "kind": kind,
        "name": {"en": re.sub(r"(?<!^)([A-Z])", r" \1", name).lower()},
        "page": f"o/{name}.html",
        "status": "approved",
        **extra,
    }


def _ontology() -> list[dict[str, Any]]:
    """Build a small logistics ontology: parties, shipments, properties."""
    return [
        *_entities(),
        _term("shipment", classes=[f"{ONT}Shipment"]),
        _entity("Party", "class"),
        _entity("Shipper", "class", superclasses=[f"{ONT}Party"]),
        _entity("Carrier", "class", superclasses=[f"{ONT}Party"]),
        _entity("Shipment", "class"),
        _entity("Day", "class"),
        _entity(
            "hasShipper",
            "object",
            domain=[f"{ONT}Shipment"],
            range=[f"{ONT}Shipper"],
        ),
        _entity(
            "hasCarrier",
            "object",
            domain=[f"{ONT}Shipment"],
            range=[f"{ONT}Carrier"],
            status="draft",
        ),
        _entity(
            "trackingNumber",
            "datatype",
            domain=[f"{ONT}Shipment"],
            range=[f"{XSD}string"],
        ),
        _entity("partyName", "datatype", domain=[f"{ONT}Party"]),
        _entity("grossWeight", "datatype", range=[f"{XSD}decimal"]),
        _entity("shipDate", "datatype", range=[f"{XSD}date"]),
        _entity("note", "annotation"),
        _entity(
            "consignmentNumber",
            "datatype",
            status="deprecated",
            renamed=True,
            replacedBy=[f"{ONT}trackingNumber"],
        ),
        _entity(
            "shipperCode",
            "datatype",
            status="withdrawn",
            replacedBy=[f"{ONT}hasShipper"],
            why="A shipper is a party, not a code.",
        ),
    ]


def _bound_schema(
    tmp_path: pathlib.Path,
    classes: dict[str, Any],
    imports: Sequence[str] = (),
) -> pathlib.Path:
    """Write a model declaring the ontology's prefixes; return its path."""
    schema = {
        "id": "https://example.org/t",
        "name": "t",
        "prefixes": {
            "linkml": "https://w3id.org/linkml/",
            "varda": "https://w3id.org/varda/",
            "acme": ACME,
            "acmeo": ONT,
            "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
            "other": "https://example.org/other/",
        },
        "default_prefix": "t",
        "default_range": "string",
        "imports": ["linkml:types", *imports],
        "classes": classes,
    }
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(schema), encoding="utf-8")
    return path


def against(
    tmp_path: pathlib.Path,
    classes: dict[str, Any],
    *,
    bind: str = "",
    imports: Sequence[str] = (),
    groups: Sequence[dict[str, Any]] = (),
) -> Model:
    """Load a model under a `varda.toml` pinning :func:`_ontology`."""
    config = pinned(tmp_path, _ontology(), groups=groups)
    if bind:
        text = config.read_text(encoding="utf-8")
        config.write_text(
            text.replace("[bind]\n", f"[bind]\n{bind}"), encoding="utf-8"
        )
    path = _bound_schema(tmp_path, classes, imports)
    return api.load(path, Registry.of(config=Config.load(config)))


def _bound_said(model: Model, *rules: str) -> dict[str, list[str]]:
    """Map each element to what the named rules said about it."""
    out: dict[str, list[str]] = {}
    for issue in findings(model):
        if issue.code in rules:
            out.setdefault(str(issue.subject), []).append(issue.message)
    return out


def _attribute(**slot: Any) -> dict[str, Any]:
    role = slot.pop("role", "ATTRIBUTE")
    return {**slot, "annotations": {"varda:role": role}}


def test_the_binding_rules_are_silent_with_no_digest(
    tmp_path: pathlib.Path,
) -> None:
    """A model binding to nothing pinned meets nothing new."""
    table = dimension(class_uri="acmeo:Nothing")
    model = bound_model(tmp_path, {"DimParty": table}, "")
    assert model.registry.pinned is None
    assert not {c for c in codes(model) if c.startswith("V90")}


def test_an_iri_the_ontology_lacks_is_reported(tmp_path: pathlib.Path) -> None:
    """An IRI the ontology lacks is reported.

    With a guess from the name; a foreign vocabulary is pointed at
    `[bind] standard`, and an undeclared prefix named.
    """
    table = dimension(class_uri="acmeo:Shipper")
    table["attributes"].update(
        {
            "tracking": _attribute(slot_uri="acmeo:trackingNumbr"),
            "label": _attribute(slot_uri="rdfs:label"),
            "other": _attribute(slot_uri="other:thing"),
            "typo": _attribute(slot_uri="acmx:thing"),
        }
    )
    said = _bound_said(against(tmp_path, {"DimShipper": table}), "V901")
    assert said == {
        "DimShipper.tracking": [
            (
                "slot_uri acmeo:trackingNumbr is not in the pinned ontology "
                '(acme 1.4.0); did you mean "tracking number" '
                "(acmeo:trackingNumber)?"
            )
        ],
        "DimShipper.label": [
            (
                "slot_uri rdfs:label is in none of the pinned digests (acme "
                "1.4.0); if it is a standard vocabulary's, name that "
                "vocabulary "
                "under [bind] standard"
            )
        ],
        "DimShipper.other": [
            (
                "slot_uri other:thing is in none of the pinned digests (acme "
                "1.4.0); if it is a standard vocabulary's, name that "
                "vocabulary "
                "under [bind] standard"
            )
        ],
        "DimShipper.typo": [
            "slot_uri acmx:thing: the model declares no prefix acmx"
        ],
    }
    named = against(
        tmp_path,
        {"DimShipper": table},
        bind='standard = ["rdfs", "https://example.org/other/"]\n',
    )
    assert set(_bound_said(named, "V901")) == {
        "DimShipper.tracking",
        "DimShipper.typo",
    }


def test_a_standard_vocabulary_nobody_knows_is_refused(
    tmp_path: pathlib.Path,
) -> None:
    with pytest.raises(bind_module.BindError, match="standard names 'nope'"):
        against(tmp_path, {}, bind='standard = ["nope"]\n')


def test_a_binding_names_the_right_kind_of_thing(
    tmp_path: pathlib.Path,
) -> None:
    """A term is not a class; the message names the class modeling it."""
    table = dimension(class_uri="acme:shipment")
    table["attributes"]["what"] = _attribute(slot_uri="acmeo:Party")
    said = _bound_said(against(tmp_path, {"DimShipment": table}), "V902")
    assert said == {
        "DimShipment": [
            (
                "class_uri acme:shipment is a term, not a class; the class "
                "that "
                'models it is "shipment" (acmeo:Shipment), or map the table to '
                "the term with exact_mappings"
            )
        ],
        "DimShipment.what": [
            (
                "slot_uri acmeo:Party is a class, not a property; a column "
                "holds "
                "a property's values: name the property, or map the column to "
                "it "
                "with a mapping"
            )
        ],
    }


def test_a_property_applies_to_its_table(tmp_path: pathlib.Path) -> None:
    """The table's class counts with the classes above it."""
    shipper = dimension(class_uri="acmeo:Shipper")
    shipper["attributes"]["name"] = _attribute(slot_uri="acmeo:partyName")
    shipper["attributes"]["tracking"] = _attribute(
        slot_uri="acmeo:trackingNumber"
    )
    said = _bound_said(against(tmp_path, {"DimShipper": shipper}), "V903")
    assert said == {
        "DimShipper.tracking": [
            (
                '"tracking number" (acmeo:trackingNumber) applies to '
                '"shipment" '
                '(acmeo:Shipment), and the rows of DimShipper are "shipper" '
                "(acmeo:Shipper)"
            )
        ]
    }


def _shipments(**columns: dict[str, Any]) -> dict[str, Any]:
    """Build a shipment fact with these columns besides its grain."""
    return {
        "class_uri": "acmeo:Shipment",
        "annotations": {
            "varda:role": "FACT",
            "varda:fact_type": "TRANSACTION",
            "varda:grain": ["shipment_number"],
            "varda:grain_statement": "one row per shipment sent",
        },
        "attributes": {
            "shipment_number": {
                "required": True,
                "annotations": {"varda:role": "DEGENERATE_DIMENSION"},
            },
            **columns,
        },
    }


def _key(target: str, **slot: Any) -> dict[str, Any]:
    return {
        "range": "integer",
        "required": True,
        **slot,
        "annotations": {
            "varda:role": "FOREIGN_KEY",
            "varda:references": target,
        },
    }


def test_a_foreign_key_links_the_rows_it_joins(tmp_path: pathlib.Path) -> None:
    """A foreign key links the rows it joins.

    Its range holds the referenced table's rows, or some of them: a
    role-playing dimension of every party is fine for `has shipper`.
    """
    model = against(
        tmp_path,
        {
            "DimParty": dimension(class_uri="acmeo:Party"),
            "DimCarrier": dimension(class_uri="acmeo:Carrier"),
            "FctShipment": _shipments(
                shipper_key=_key("DimParty", slot_uri="acmeo:hasShipper"),
                wrong_key=_key("DimCarrier", slot_uri="acmeo:hasShipper"),
                noted_key=_key("DimParty", slot_uri="acmeo:note"),
            ),
        },
    )
    assert _bound_said(model, "V904") == {
        "FctShipment.wrong_key": [
            (
                '"has shipper" (acmeo:hasShipper) links to "shipper" '
                '(acmeo:Shipper), and DimCarrier holds "carrier" '
                "(acmeo:Carrier)"
            )
        ],
        "FctShipment.noted_key": [
            (
                '"note" (acmeo:note) is an annotation property; a foreign key '
                "links rows, so it is bound to an object property"
            )
        ],
    }


def test_a_date_key_reaches_its_date_through_the_calendar(
    tmp_path: pathlib.Path,
) -> None:
    calendar = dimension(class_uri="acmeo:Day")
    calendar["attributes"]["d_id"]["range"] = "date"
    labels = dimension(class_uri="acmeo:Day")
    model = against(
        tmp_path,
        {
            "DimDate": calendar,
            "DimLabel": labels,
            "FctShipment": _shipments(
                ship_date_key=_key("DimDate", slot_uri="acmeo:shipDate"),
                label_key=_key("DimLabel", slot_uri="acmeo:shipDate"),
            ),
        },
    )
    assert _bound_said(model, "V905") == {
        "FctShipment.label_key": [
            (
                '"ship date" (acmeo:shipDate) holds a value, and label_key is '
                "a "
                "foreign key: that holds only through one natural key of "
                "DimLabel holding that value, and DimLabel's natural key d_id "
                "is "
                "string"
            )
        ]
    }


def test_a_value_column_is_bound_to_a_property_of_values(
    tmp_path: pathlib.Path,
) -> None:
    """A value column is bound to a property of its kind of value.

    A link is not a value, unless the column holds codes naming things; and
    a datatype property's range says what kind of value.
    """
    config = pinned(tmp_path, _ontology())
    assert _bind(config) == 0
    model = against(
        tmp_path,
        {
            "FctShipment": _shipments(
                carrier_name=_attribute(
                    slot_uri="acmeo:hasCarrier", role="DEGENERATE_DIMENSION"
                ),
                mode=_attribute(
                    range="TransportModeCode",
                    slot_uri="acmeo:hasCarrier",
                    role="DEGENERATE_DIMENSION",
                ),
                weight=_attribute(
                    range="decimal", slot_uri="acmeo:grossWeight"
                ),
                weight_text=_attribute(slot_uri="acmeo:grossWeight"),
            ),
        },
        imports=["codes"],
    )
    assert _bound_said(model, "V906") == {
        "FctShipment.carrier_name": [
            (
                '"has carrier" (acmeo:hasCarrier) links to things, and '
                "carrier_name holds values: make it a foreign key to the "
                "dimension of those things, a code list of them, or bind it to "
                "a "
                "datatype property"
            )
        ],
        "FctShipment.weight_text": [
            (
                '"gross weight" (acmeo:grossWeight) holds decimal, and '
                "weight_text is string"
            )
        ],
    }
    assert _bound_said(model, "V910")["FctShipment.carrier_name"] == [
        "slot_uri acmeo:hasCarrier is still a draft in the ontology"
    ]


def test_a_retired_binding_names_what_replaced_it(
    tmp_path: pathlib.Path,
) -> None:
    """A renamed one is the same thing under a new IRI, and says so."""
    table = dimension(class_uri="acmeo:Shipper")
    table["attributes"]["old"] = _attribute(slot_uri="acmeo:consignmentNumber")
    table["attributes"]["code"] = _attribute(slot_uri="acmeo:shipperCode")
    table["attributes"]["pipe"] = _attribute(
        related_mappings=["acme:pipeline-transport"]
    )
    said = _bound_said(against(tmp_path, {"DimShipper": table}), "V907")
    assert said == {
        "DimShipper.old": [
            (
                "slot_uri acmeo:consignmentNumber was renamed: write "
                "acmeo:trackingNumber, which means the same"
            )
        ],
        "DimShipper.code": [
            (
                "slot_uri acmeo:shipperCode is withdrawn; use "
                "acmeo:hasShipper. "
                "A shipper is a party, not a code."
            )
        ],
        "DimShipper.pipe": [
            (
                "related_mappings acme:pipeline-transport is deprecated; use "
                "acme:road-transport"
            )
        ],
    }


def _retired_bindings(tmp_path: pathlib.Path) -> pathlib.Path:
    """Write a model binding a renamed, a withdrawn and a deprecated IRI.

    With a comment in it, which a fix must keep.
    """
    table = dimension(class_uri="acmeo:Shipper")
    table["attributes"]["old"] = _attribute(slot_uri="acmeo:consignmentNumber")
    table["attributes"]["code"] = _attribute(slot_uri="acmeo:shipperCode")
    table["attributes"]["pipe"] = _attribute(
        related_mappings=["acme:pipeline-transport"]
    )
    against(tmp_path, {"DimShipper": table})
    path = tmp_path / "t.yaml"
    path.write_text(
        "# The shipper dimension, bound to the ontology.\n"
        + path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return path


def _fix(tmp_path: pathlib.Path, *args: str) -> int:
    config = tmp_path / "varda.toml"
    return cli.main(
        [
            "--config",
            str(config),
            "bind",
            "fix",
            str(tmp_path / "t.yaml"),
            *args,
        ]
    )


def test_fix_follows_a_rename_and_lists_the_rest(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rename means the same, so it is written; the others are listed.

    The file keeps its comment and layout: only the IRI changes. The
    binding rule then has nothing to say about the renamed one.
    """
    path = _retired_bindings(tmp_path)
    before = path.read_text(encoding="utf-8")
    capsys.readouterr()
    assert _fix(tmp_path) == 0
    out = capsys.readouterr().out
    assert (
        "DimShipper.old: slot_uri acmeo:consignmentNumber -> "
        "acmeo:trackingNumber (renamed)"
    ) in out
    assert (
        "  DimShipper.code: slot_uri acmeo:shipperCode is withdrawn; use "
        "acmeo:hasShipper (run with --replaced to write it)"
    ) in out
    after = path.read_text(encoding="utf-8")
    assert after == before.replace(
        "acmeo:consignmentNumber", "acmeo:trackingNumber"
    )
    assert after.startswith("# The shipper dimension")
    model = api.load(
        path, Registry.of(config=Config.load(tmp_path / "varda.toml"))
    )
    assert set(_bound_said(model, "V907")) == {
        "DimShipper.code",
        "DimShipper.pipe",
    }


def test_fix_follows_one_replacement_when_asked(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A deprecated term may not mean quite the same: asked, it is written."""
    path = _retired_bindings(tmp_path)
    assert _fix(tmp_path, "--dry-run") == 1, "something to write"
    assert "consignmentNumber" in path.read_text(encoding="utf-8")
    capsys.readouterr()
    assert _fix(tmp_path, "--replaced") == 0
    out = capsys.readouterr().out
    assert "acmeo:shipperCode -> acmeo:hasShipper (replaced)" in out
    assert "acme:pipeline-transport -> acme:road-transport (replaced)" in out
    model = api.load(
        path, Registry.of(config=Config.load(tmp_path / "varda.toml"))
    )
    assert _bound_said(model, "V907") == {}
    assert _fix(tmp_path, "--dry-run") == 0, "nothing left"


def test_fix_follows_a_chain_and_stops_at_a_choice() -> None:
    """A term renamed twice lands on its current name; two successors stop."""
    terms = [
        _term("a", status="deprecated", renamed=True, replacedBy=[f"{ACME}b"]),
        _term("b", status="deprecated", renamed=True, replacedBy=[f"{ACME}c"]),
        _term("c"),
        _term(
            "d",
            status="deprecated",
            replacedBy=[f"{ACME}b", f"{ACME}c"],
        ),
        _term("e", status="withdrawn"),
    ]
    digest = bind_module.Digest.parse(
        "acme",
        pathlib.Path("acme.json"),
        json.dumps(
            {
                "format": "ontology-digest/1",
                "ontology": {"prefixes": {"acme": ACME}},
                "entities": terms,
            }
        ),
    )
    pinned = bind_module.Pinned(digests=(digest,), standard=())
    assert fix_module.successor(pinned, f"{ACME}a", replaced=False) == (
        f"{ACME}c",
        "renamed",
    )
    assert fix_module.successor(pinned, f"{ACME}c", replaced=False) is None
    assert fix_module.successor(pinned, f"{ACME}d", replaced=True) == (
        "is deprecated; use acme:b or acme:c: choose one"
    )
    assert fix_module.successor(pinned, f"{ACME}e", replaced=True) == (
        "is withdrawn, and nothing replaces it"
    )


def test_fix_follows_a_renamed_code_list_term(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A code list's term renamed: `[bind.enums]` follows, and the lists too.

    Without this the pull leaves `codes.yaml` as it was, and someone edits
    `varda.toml` by hand.
    """
    entities = [
        dict(e, broader=[f"{ACME}mode-of-transport"])
        if e.get("broader") == [f"{ACME}transport-mode"]
        else e
        for e in _entities()
        if e["iri"] != f"{ACME}transport-mode"
    ]
    entities += [
        _term(
            "transport-mode",
            status="deprecated",
            renamed=True,
            replacedBy=[f"{ACME}mode-of-transport"],
        ),
        _term("mode-of-transport"),
    ]
    config = pinned(tmp_path, entities)
    config.write_text(
        config.read_text(encoding="utf-8")
        + "# acme:transport-mode is where the codes came from\n",
        encoding="utf-8",
    )
    build(tmp_path, {"DimShipment": dimension()})
    capsys.readouterr()
    assert _fix(tmp_path) == 0
    out = capsys.readouterr().out
    assert (
        "[bind.enums] TransportModeCode: acme:transport-mode -> "
        "acme:mode-of-transport (renamed)"
    ) in out
    text = config.read_text(encoding="utf-8")
    assert 'TransportModeCode = "acme:mode-of-transport"' in text
    assert "# acme:transport-mode is where" in text, "outside [bind.enums]"
    assert "enum_uri: acme:mode-of-transport" in (
        tmp_path / "codes.yaml"
    ).read_text(encoding="utf-8")


def _group(name: str, *members: str, ordered: bool = False) -> dict[str, Any]:
    """Build one group of terms of a digest."""
    return {
        "iri": f"{ACME}{name}",
        "id": name,
        "name": {"en": name.replace("-", " ").capitalize()},
        "definition": {"en": f"What {name} is for."},
        "ordered": ordered,
        "members": [f"{ACME}{m}" for m in members],
        "page": f"g/{name}.html",
    }


#: The modes a booking screen offers, in its order; and the same with a
#: group inside it, and a group that is unordered.
_GROUPS = [
    _group(
        "booking-modes",
        "sea-transport",
        "pipeline-transport",
        "road-transport",
        "fast-modes",
        "multimodal",
        ordered=True,
    ),
    _group("fast-modes", "rail-transport", "road-transport", "booking-modes"),
    _group("plain-modes", "sea-transport", "road-transport"),
]


def test_a_code_list_is_the_codes_of_a_group(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A group of terms gives a code list of its members' codes.

    The choices a screen offers, picked from any level: an ordered group's
    codes keep its order, a group in it gives its own in its place (each
    code once, a loop stopped), a retired member is left out and said so,
    and a member with no code is skipped. An unordered group's codes are
    sorted. The enum means the group, which V902 and V908 accept.
    """
    config = pinned(
        tmp_path,
        enums='BookingModeCode = "acme:booking-modes"\n'
        'PlainModeCode = "acme:plain-modes"\n',
        groups=_GROUPS,
    )
    assert _bind(config) == 0
    out = capsys.readouterr().out
    assert (
        "BookingModeCode: 3 codes in acme:booking-modes (SEA, ROAD, RAIL)"
    ) in out
    assert "left out PIPE: acme:pipeline-transport is deprecated" in out
    assert "PlainModeCode: 2 codes in acme:plain-modes (ROAD, SEA)" in out
    view = SchemaView(str(tmp_path / "codes.yaml"))
    enum = view.get_enum("BookingModeCode")
    assert str(enum.enum_uri) == "acme:booking-modes"
    assert enum.title == "Booking modes"
    assert enum.description == "What booking-modes is for."
    assert list(enum.permissible_values) == ["SEA", "ROAD", "RAIL"]

    fact = {
        "FctShipment": _shipments(
            mode=_attribute(
                range="BookingModeCode", role="DEGENERATE_DIMENSION"
            )
        )
    }
    model = against(tmp_path, fact, imports=["codes"], groups=_GROUPS)
    assert not _bound_said(model, "V901", "V902", "V907", "V908")

    codes_file = tmp_path / "codes.yaml"
    schema = yaml.safe_load(codes_file.read_text(encoding="utf-8"))
    values = schema["enums"]["BookingModeCode"]["permissible_values"]
    values["SSS"] = {"meaning": "acme:short-sea"}
    del values["RAIL"]
    codes_file.write_text(yaml.safe_dump(schema), encoding="utf-8")
    model = against(tmp_path, fact, imports=["codes"], groups=_GROUPS)
    assert sorted(_bound_said(model, "V908")["FctShipment.mode"]) == [
        (
            'BookingModeCode: SSS means "Short sea" (acme:short-sea), which '
            'is not in "Booking modes" (acme:booking-modes)'
        ),
        (
            'BookingModeCode: no value for "Rail transport" '
            "(acme:rail-transport), whose code is RAIL"
        ),
    ]


def test_a_group_with_no_coded_member_gives_no_code_list(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A group whose members have no live code is refused, as a term is."""
    config = pinned(
        tmp_path,
        enums="",
        groups=[_group("odd-modes", "multimodal", "pipeline-transport")],
    )
    assert _bind(config, "acme:odd-modes") == 1
    assert "no member of acme:odd-modes has a code" in capsys.readouterr().err
    assert "[bind.enums]" not in config.read_text(encoding="utf-8")


def test_a_code_list_agrees_with_the_ontology(tmp_path: pathlib.Path) -> None:
    """A generated list agrees; a hand-written one is held to the same."""
    config = pinned(tmp_path, _ontology())
    assert _bind(config) == 0
    fact = {
        "FctShipment": _shipments(
            mode=_attribute(
                range="TransportModeCode", role="DEGENERATE_DIMENSION"
            )
        )
    }
    model = against(tmp_path, fact, imports=["codes"])
    assert not _bound_said(model, "V901", "V902", "V907", "V908")
    assert _bound_said(model, "V910") == {
        "FctShipment.mode": [
            (
                "TransportModeCode: acme:rail-transport (the meaning of RAIL) "
                "is "
                "still a draft in the ontology"
            )
        ]
    }

    codes_file = tmp_path / "codes.yaml"
    schema = yaml.safe_load(codes_file.read_text(encoding="utf-8"))
    values = schema["enums"]["TransportModeCode"]["permissible_values"]
    values["RD"] = values.pop("ROAD")
    values["SEA"]["meaning"] = "acme:shipment"
    values["XX"] = {}
    del values["SSS"]
    codes_file.write_text(yaml.safe_dump(schema), encoding="utf-8")
    model = against(tmp_path, fact, imports=["codes"])
    assert sorted(_bound_said(model, "V908")["FctShipment.mode"]) == [
        (
            'TransportModeCode: RD means "Road transport" '
            "(acme:road-transport), whose code is ROAD"
        ),
        (
            'TransportModeCode: SEA means "Shipment" (acme:shipment), which is '
            'not below "Transport mode" (acme:transport-mode)'
        ),
        (
            "TransportModeCode: XX means no term; give it the meaning of the "
            "term below acme:transport-mode it stands for"
        ),
        (
            'TransportModeCode: no value for "Sea transport" '
            "(acme:sea-transport), whose code is SEA"
        ),
        (
            'TransportModeCode: no value for "Short sea" (acme:short-sea), '
            "whose code is SSS"
        ),
    ]


def test_a_pinned_digest_that_is_missing_stops_every_command(
    tmp_path: pathlib.Path,
) -> None:
    config = tmp_path / "varda.toml"
    config.write_text(
        '[bind]\nontologies = { acme = "gone.json" }\n', encoding="utf-8"
    )
    with pytest.raises(bind_module.BindError, match="no such digest"):
        Registry.of(config=Config.load(config))


# --- pulling a release of the digest -----------------------------------------


def _release(
    tmp_path: pathlib.Path, version: str, entities: Sequence[dict[str, Any]]
) -> pathlib.Path:
    """Publish a digest as a release would, outside the package."""
    folder = tmp_path / "releases"
    folder.mkdir(exist_ok=True)
    path = folder / f"acme-{version}-digest.json"
    digest = {
        "format": "ontology-digest/1",
        "ontology": {
            "title": "Acme",
            "version": version,
            "languages": ["en"],
            "defaultLanguage": "en",
            "prefixes": {"acme": ACME, "acmeo": ONT},
            "modules": [],
        },
        "entities": list(entities),
    }
    path.write_text(json.dumps(digest, indent=1), encoding="utf-8")
    return path


def _next_release() -> list[dict[str, Any]]:
    """Retire a coded term, rename a property, reword one, add a code."""
    out = []
    for original in _ontology():
        entity = dict(original)
        if entity["iri"] == f"{ACME}sea-transport":
            entity.update(
                status="deprecated", replacedBy=[f"{ACME}road-transport"]
            )
        if entity["iri"] == f"{ONT}trackingNumber":
            entity.update(
                status="deprecated",
                renamed=True,
                replacedBy=[f"{ONT}trackingCode"],
            )
        if entity["iri"] == f"{ONT}grossWeight":
            entity["definition"] = {"en": "The weight with its packaging."}
        if entity["iri"] != f"{ONT}partyName":
            out.append(entity)
    return [
        *out,
        _entity("trackingCode", "datatype", domain=[f"{ONT}Shipment"]),
        _term("air", "transport-mode", notations=_coded("AIR")),
    ]


def _pull(config: pathlib.Path, *args: str) -> int:
    return cli.main(["--config", str(config), "bind", "pull", *args])


def test_a_first_pull_pins_the_digest(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A first pull pins the digest.

    From a file: copied into `meaning/`, named for its version, and pinned
    under `[bind]` with the file's comments kept.
    """
    config = tmp_path / "varda.toml"
    config.write_text("# The package.\n[bind]\n", encoding="utf-8")
    release = _release(tmp_path, "1.4.0", _ontology())
    assert _pull(config, "acme", str(release)) == 0
    out = capsys.readouterr().out
    assert "pinned acme 1.4.0 as " in out
    pinned_file = tmp_path / "meaning" / "acme-1.4.0.digest.json"
    assert pinned_file.read_text(encoding="utf-8") == release.read_text(
        encoding="utf-8"
    )
    assert config.read_text(encoding="utf-8") == (
        "# The package.\n[bind]\n"
        'ontologies = { acme = "meaning/acme-1.4.0.digest.json" }\n'
    )
    capsys.readouterr()
    assert _pull(config, "acme", str(release)) == 0
    assert "acme 1.4.0 is pinned already, unchanged" in capsys.readouterr().out


def test_a_pull_by_version_moves_the_package_on(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pull by version moves the package on to the release.

    The digest, `varda.toml` and the code lists change together, and the
    pull says what the release changes for the model; the model itself is
    left for `varda check` to hold to the new release.
    """
    config = pinned(tmp_path, _ontology())
    assert _bind(config) == 0
    _release(tmp_path, "1.5.0", _next_release())
    text = config.read_text(encoding="utf-8")
    releases = (tmp_path / "releases").as_uri()
    config.write_text(
        text.replace(
            "[bind]\n",
            "[bind]\nreleases = { acme = "
            f'"{releases}/acme-{{version}}-digest.json" }}\n',
        ),
        encoding="utf-8",
    )
    table = dimension(class_uri="acmeo:Shipment")
    table["attributes"].update(
        {
            "tracking": _attribute(slot_uri="acmeo:trackingNumber"),
            "weight": _attribute(range="decimal", slot_uri="acmeo:grossWeight"),
            "name": _attribute(slot_uri="acmeo:partyName"),
            "mode": _attribute(range="TransportModeCode"),
        }
    )
    model = _bound_schema(tmp_path, {"DimShipment": table}, ["codes"])
    capsys.readouterr()
    assert _pull(config, "acme", "1.5.0", "--model", str(model)) == 0
    out = capsys.readouterr().out
    assert "(was 1.4.0)" in out
    assert "removed " in out
    assert "  2 added, 1 changed, 2 retired (1 renamed), 1 removed\n" in out
    assert "  TransportModeCode: + AIR; - SEA\n" in out
    assert (
        "  DimShipment.tracking: slot_uri acmeo:trackingNumber was renamed "
        "to acmeo:trackingCode\n"
    ) in out
    assert (
        "  DimShipment.weight: slot_uri acmeo:grossWeight has a new "
        "definition\n"
    ) in out
    assert (
        "  DimShipment.name: slot_uri acmeo:partyName is no longer in the "
        "ontology\n"
    ) in out
    assert sorted(p.name for p in (tmp_path / "meaning").iterdir()) == [
        "acme-1.5.0.digest.json"
    ]
    assert 'acme = "meaning/acme-1.5.0.digest.json"' in config.read_text(
        encoding="utf-8"
    )
    view = SchemaView(str(tmp_path / "codes.yaml"))
    assert "SEA" not in view.get_enum("TransportModeCode").permissible_values
    reloaded = api.load(model, Registry.of(config=Config.load(config)))
    said = _bound_said(reloaded, "V907")
    assert said["DimShipment.tracking"] == [
        (
            "slot_uri acmeo:trackingNumber was renamed: write "
            "acmeo:trackingCode, which means the same"
        )
    ]


def test_github_names_a_termloom_projects_releases() -> None:
    settings = bind_module.Settings(
        where="varda.toml",
        path=pathlib.Path("varda.toml"),
        ontologies={},
        codes=pathlib.Path("codes.yaml"),
        enums=(),
        releases={"acme": "github:acme/ontology"},
    )
    assert pin_module.where_from(settings, "acme", "1.5.0") == (
        "https://github.com/acme/ontology/releases/download/v1.5.0/"
        "acme-1.5.0-digest.json"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("1.5.0", "gives no address for acme's releases"),
        ("ftp://example.org/x.json", "only http, https and file addresses"),
        ("file:///nowhere/x.json", "could not fetch file:///nowhere/x.json"),
    ],
)
def test_a_pull_that_cannot_fetch_changes_nothing(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    source: str,
    expected: str,
) -> None:
    config = pinned(tmp_path)
    before = config.read_text(encoding="utf-8")
    assert _pull(config, "acme", source) == 1
    assert expected in capsys.readouterr().err
    assert config.read_text(encoding="utf-8") == before


def test_a_pull_of_another_format_changes_nothing(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = pinned(tmp_path)
    before = config.read_text(encoding="utf-8")
    other = tmp_path / "other.json"
    other.write_text('{"format": "ontology-digest/2"}', encoding="utf-8")
    assert _pull(config, "acme", str(other)) == 1
    assert "(it says ontology-digest/2)" in capsys.readouterr().err
    assert config.read_text(encoding="utf-8") == before
    assert sorted(p.name for p in (tmp_path / "meaning").iterdir()) == [
        "acme-1.4.0.digest.json"
    ]


def test_a_code_list_whose_term_retired_stops_the_pull_short(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A code list whose term retired stops the pull short.

    The digest is pinned, and the code lists are left as they were for
    somebody to decide about: the pull cannot choose a new term.
    """
    config = pinned(tmp_path)
    assert _bind(config) == 0
    codes_before = (tmp_path / "codes.yaml").read_text(encoding="utf-8")
    entities = [
        {**e, "status": "deprecated"}
        if e["iri"] == f"{ACME}transport-mode"
        else e
        for e in _entities()
    ]
    assert (
        _pull(config, "acme", str(_release(tmp_path, "2.0.0", entities))) == 1
    )
    assert "TransportModeCode: acme:transport-mode is deprecated" in (
        capsys.readouterr().err
    )
    assert "acme-2.0.0" in config.read_text(encoding="utf-8")
    assert (tmp_path / "codes.yaml").read_text(encoding="utf-8") == codes_before


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            '[bind]\nontologies = { other = "o.json" }\n',
            '[bind]\nontologies = { acme = "m/a.json", other = "o.json" }\n',
        ),
        (
            "[bind]\nontologies = {}\n",
            '[bind]\nontologies = { acme = "m/a.json" }\n',
        ),
        (
            "exempt = []\n",
            'exempt = []\n\n[bind]\nontologies = { acme = "m/a.json" }\n',
        ),
    ],
)
def test_a_new_pin_is_one_edit_to_the_file(text: str, expected: str) -> None:
    assert pin_module._pinned_text(text, "acme", None, "m/a.json") == expected


def test_pulling_needs_a_config_file(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("VARDA_CONFIG", raising=False)
    assert cli.main(["bind", "pull", "acme", "1.0"]) == 2
    assert "no varda.toml" in capsys.readouterr().err


# --- the binding manifest -----------------------------------------------------

MANIFEST_SCHEMA = (
    pathlib.Path(__file__).parent
    / "fixtures"
    / "binding-manifest-1.schema.json"
)


def _valid_manifest(text: str) -> dict[str, Any]:
    """Read a manifest, failing unless the format's schema accepts it."""
    # linkml-runtime's, needed here only, and shipped without type stubs.
    import jsonschema  # type: ignore[import-untyped]  # noqa: PLC0415

    manifest: dict[str, Any] = json.loads(text)
    schema = json.loads(MANIFEST_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(manifest)
    return manifest


@pytest.mark.parametrize("example", [RETAIL, SNOWFLAKE])
def test_every_example_has_a_valid_manifest(example: pathlib.Path) -> None:
    """Every example has a manifest the format's schema accepts.

    Bound to nothing, and still a manifest: what each row is and how the
    tables join, in the database's names.
    """
    model = load(example)
    manifest = _valid_manifest(gen_bindings.generate(model))
    assert manifest["format"] == "binding-manifest/1"
    assert manifest["source"]["producer"] == "varda"
    assert [t["model"] for t in manifest["tables"]] == [
        t.name for t in model.tables
    ]
    assert "ontologies" not in manifest
    for table in manifest["tables"]:
        assert table["name"].startswith("mart.")
        for column in table["columns"]:
            if column.get("role") == "foreign_key":
                assert column["joins"].startswith("mart.")
                assert column["on"]


def _documented(tmp_path: pathlib.Path) -> Model:
    """Load a bound shipment mart with every kind of thing to say."""
    config = pinned(tmp_path, _ontology())
    assert _bind(config) == 0
    fact = _shipments(
        shipper_key=_key("DimParty", slot_uri="acmeo:hasShipper"),
        mode=_attribute(range="TransportModeCode", role="DEGENERATE_DIMENSION"),
        weight={
            "range": "decimal",
            "close_mappings": ["acmeo:grossWeight"],
            "unit": {"ucum_code": "kg", "symbol": "kg"},
            "annotations": {
                "varda:role": "MEASURE",
                "varda:additivity": "SEMI_ADDITIVE",
                "varda:semi_additive_over": "shipper_key",
                "varda:semi_additive_aggregate": "LAST",
            },
        },
        batch={
            "description": "The load batch a row arrived in.",
            "annotations": {
                "varda:role": "DEGENERATE_DIMENSION",
                "varda:unbound": "TECHNICAL",
            },
        },
        temperature={
            "range": "decimal",
            "description": "The temperature the goods were kept at.",
            "annotations": {
                "varda:role": "DEGENERATE_DIMENSION",
                "varda:unbound": "PENDING",
                "varda:physical_name": "temp_c",
            },
        },
    )
    return against(
        tmp_path,
        {"DimParty": dimension(class_uri="acmeo:Party"), "FctShipment": fact},
        imports=["codes"],
    )


def test_the_manifest_says_what_each_column_means(
    tmp_path: pathlib.Path,
) -> None:
    """The manifest says what each table and column means.

    In full IRIs, with each code's term and the code system the digest
    gives them, the digest it was checked against, and the terms the data
    team asks for.
    """
    model = _documented(tmp_path)
    manifest = _valid_manifest(gen_bindings.generate(model, engine="duckdb"))
    assert manifest["source"] == {
        "name": "t",
        "engine": "duckdb",
        "schema": "mart",
        "producer": "varda",
    }
    assert manifest["ontologies"] == [
        {"name": "acme", "title": "Acme", "version": "1.4.0"}
    ]
    table = next(t for t in manifest["tables"] if t["model"] == "FctShipment")
    assert table["role"] == "fact"
    assert table["grain"] == ["shipment_number"]
    assert table["grain_statement"] == "one row per shipment sent"
    assert table["is"] == f"{ONT}Shipment"
    columns = {c["name"]: c for c in table["columns"]}
    assert columns["shipper_key"] == {
        "name": "shipper_key",
        "type": "integer",
        "required": True,
        "role": "foreign_key",
        "joins": "mart.dim_party",
        "on": "d_key",
        "is": f"{ONT}hasShipper",
    }
    assert columns["mode"]["codes"] == "TransportModeCode"
    assert columns["weight"] == {
        "name": "weight",
        "type": "decimal",
        "required": False,
        "role": "measure",
        "about": [{"iri": f"{ONT}grossWeight", "match": "close"}],
        "unit": "kg",
        "additivity": "semi_additive",
        "not_summed_over": ["shipper_key"],
        "aggregate": "last",
    }
    assert columns["batch"]["unbound"] == "technical"
    assert columns["temp_c"]["model"] == "temperature"
    assert manifest["wanted"] == [
        {
            "column": "mart.fct_shipment.temp_c",
            "description": "The temperature the goods were kept at.",
        }
    ]
    (code_list,) = manifest["code_lists"]
    assert code_list["kinds_of"] == f"{ACME}transport-mode"
    assert code_list["system"] == CODES
    assert code_list["codes"][0] == {
        "code": "RAIL",
        "means": f"{ACME}rail-transport",
        "title": "Rail transport",
    }


def test_the_source_is_named_in_varda_toml(tmp_path: pathlib.Path) -> None:
    """The source is named in `varda.toml`, where the package says so.

    The LinkML schema's name and version otherwise; the package overrides
    them when the schema is not where it is released.
    """
    config = tmp_path / "varda.toml"
    config.write_text(
        "[generator.bindings]\n"
        'source = "logistics-mart"\n'
        'version = "2.3.0"\n'
        'repository = "https://example.org/logistics-mart"\n',
        encoding="utf-8",
    )
    model = build(
        tmp_path,
        {"DimParty": dimension()},
        registry=Registry.of(config=Config.load(config)),
    )
    generation = api.generate(model, Options(), only=["bindings"])
    manifest = _valid_manifest(generation.artifacts["bindings.json"])
    assert manifest["source"] == {
        "name": "logistics-mart",
        "version": "2.3.0",
        "engine": "postgres",
        "schema": "mart",
        "repository": "https://example.org/logistics-mart",
        "producer": "varda",
    }


# --- the database's own comments ----------------------------------------------


def _comments_in(model: Model, **options: Any) -> dict[str, str]:
    """Build the mart in DuckDB, apply its comments, and read them back."""
    conn = duckdb.connect()
    conn.execute(generate_sql(model))
    conn.execute(gen_comments.generate(model, **options))
    tables = conn.execute(
        "SELECT table_name, comment FROM duckdb_tables() "
        "WHERE schema_name = 'mart' AND comment IS NOT NULL"
    ).fetchall()
    columns = conn.execute(
        "SELECT table_name || '.' || column_name, comment "
        "FROM duckdb_columns() "
        "WHERE schema_name = 'mart' AND comment IS NOT NULL"
    ).fetchall()
    return dict(tables + columns)


@pytest.mark.parametrize("example", [RETAIL, SNOWFLAKE])
def test_every_example_comments_its_own_database(
    example: pathlib.Path,
) -> None:
    """Every example's comments run against the tables its DDL creates.

    Bound to nothing, they still say what a row is, what joins what, and
    what must not be summed.
    """
    model = load(example)
    said = _comments_in(model)
    assert said
    for table in model.tables:
        for column in table.columns:
            found = analysis.reference(column)
            if found is None:
                continue
            assert said[f"{table.physical}.{column.physical}"].endswith(
                f"Joins mart.{found.table.physical} on "
                f"{found.key.physical}, many rows to one."
            )


def test_the_comments_say_what_each_column_means(
    tmp_path: pathlib.Path,
) -> None:
    """The comments name each term, its code and what not to sum."""
    said = _comments_in(_documented(tmp_path))
    assert said["fct_shipment"] == (
        "Grain: one row per shipment sent. "
        "Each row is shipment (acmeo:Shipment)."
    )
    assert said["fct_shipment.shipper_key"] == (
        "Is has shipper (acmeo:hasShipper). "
        "Joins mart.dim_party on d_key, many rows to one."
    )
    assert said["fct_shipment.mode"] == (
        "Codes, each a kind of Transport mode (acme:transport-mode): "
        "RAIL = Rail transport; ROAD = Road transport; "
        "SEA = Sea transport; SSS = Short sea."
    )
    assert said["fct_shipment.weight"] == (
        "Close to: gross weight (acmeo:grossWeight). Unit: kg. "
        "Do not sum across shipper_key; take the last value."
    )
    assert said["fct_shipment.temp_c"] == (
        "The temperature the goods were kept at. "
        "Its term is not in the ontology yet."
    )
    assert "fct_shipment.shipment_number" not in said


def test_a_reworded_definition_rewrites_the_comments(
    tmp_path: pathlib.Path,
) -> None:
    """The definition comes from the pinned digest, in the language asked.

    So pulling a release that rewords it changes `comments.sql`, and
    `verify` fails until the file is regenerated.
    """
    _documented(tmp_path)
    digest = tmp_path / "meaning" / "acme-1.4.0.digest.json"
    data = json.loads(digest.read_text(encoding="utf-8"))
    for entity in data["entities"]:
        if entity["iri"] == f"{ONT}Shipment":
            entity["definition"] = {
                "en": "Goods sent together",
                "nl": "Goederen die samen gaan",
            }
    digest.write_text(json.dumps(data), encoding="utf-8")
    config = tmp_path / "varda.toml"
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "[bind]\n", '[bind]\nlanguage = "nl"\n'
        ),
        encoding="utf-8",
    )
    model = api.load(
        tmp_path / "t.yaml", Registry.of(config=Config.load(config))
    )
    english = gen_comments.generate(model, language="en")
    assert (
        "Each row is shipment (acmeo:Shipment): Goods sent together." in english
    )
    generation = api.generate(model, Options(), only=["comments"])
    dutch = generation.artifacts["sql/comments.sql"]
    assert ": Goederen die samen gaan." in dutch
    assert "RAIL = rail-transport" in dutch


def _statements(script: str) -> list[str]:
    """Split a generated script into its statements, comments dropped."""
    out = []
    for chunk in script.split(";\n"):
        lines = [x for x in chunk.splitlines() if not x.startswith("--")]
        if "".join(lines).strip():
            out.append("\n".join(lines))
    return out


def _held_back(
    conn: duckdb.DuckDBPyConnection, model: Model, enums: str = "check"
) -> list[Any]:
    """Run every binding assertion; return the rows they hand back."""
    script = gen_binding_assertions.generate(
        model, dialect_name="duckdb", enums=enums
    )
    return [
        row
        for statement in _statements(script)
        for row in conn.execute(statement).fetchall()
    ]


def _coded_mode(model: Model) -> Column:
    """Find the shipment fact's coded column."""
    table = model.table("FctShipment")
    assert table is not None
    column = table.column("mode")
    assert column is not None
    return column


def test_rows_holding_a_retired_code_are_counted(
    tmp_path: pathlib.Path,
) -> None:
    """A code the ontology retired is counted where the data still holds it.

    The code list no longer has it — `bind enums` left it out — but the
    rows loaded before still do. The query names what replaces it.
    """
    model = _documented(tmp_path)
    column = _coded_mode(model)
    pinned = model.registry.pinned
    assert pinned is not None
    assert gen_binding_assertions.retired_codes(pinned, model, column) == [
        ("PIPE", f"{ACME}pipeline-transport", [f"{ACME}road-transport"])
    ]
    script = gen_binding_assertions.generate(model, dialect_name="duckdb")
    assert (
        "-- fct_shipment: mode holds a retired code\n"
        '--   PIPE: "Pipeline transport" (acme:pipeline-transport), '
        'deprecated; use "Road transport" (acme:road-transport)\n'
    ) in script
    conn = duckdb.connect()
    conn.execute(generate_sql(model, dialect_name="duckdb", level="none"))
    conn.execute(gen_comments.generate(model))
    conn.execute(
        "INSERT INTO mart.fct_shipment (shipment_number, shipper_key, mode) "
        "VALUES ('S1', 1, 'PIPE'), ('S2', 1, 'ROAD'), ('S3', 1, 'PIPE')"
    )
    assert _held_back(conn, model) == [("PIPE", 2)]


def test_a_retired_code_is_counted_in_an_enum_type(
    tmp_path: pathlib.Path,
) -> None:
    """Compared as text, so the count runs whatever the type holds.

    The database was built before the ontology retired `PIPE`, so its type
    still has the code and its rows still hold it. PostgreSQL refuses to
    compare an enum with a code its type does not hold; as text, the query
    asks the same question of either.
    """
    model = _documented(tmp_path)
    script = gen_binding_assertions.generate(
        model, dialect_name="duckdb", enums="native"
    )
    assert 'WHERE CAST("mode" AS VARCHAR) IN (' in script
    ddl = generate_sql(
        model, dialect_name="duckdb", level="none", enums="native"
    )
    built = ddl.replace("AS ENUM (\n", "AS ENUM (\n    'PIPE',\n")
    assert built.count("'PIPE'") == 1
    conn = duckdb.connect()
    conn.execute(built)
    conn.execute(gen_comments.generate(model))
    conn.execute(
        "INSERT INTO mart.fct_shipment (shipment_number, shipper_key, mode) "
        "VALUES ('S1', 1, 'PIPE'), ('S2', 1, 'ROAD'), ('S3', 1, 'PIPE')"
    )
    assert _held_back(conn, model, enums="native") == [("PIPE", 2)]
    sqlserver = gen_binding_assertions.generate(
        model, dialect_name="sqlserver", enums="native"
    )
    assert 'WHERE "mode" IN (' in sqlserver


def test_a_code_still_in_the_list_for_a_retired_term_is_counted(
    tmp_path: pathlib.Path,
) -> None:
    """Before `bind enums` runs again, the list still holds the code."""
    model = _documented(tmp_path)
    pinned = model.registry.pinned
    assert pinned is not None
    found = pinned.find(f"{ACME}road-transport")
    assert found is not None
    retired = dict(found[1], status="withdrawn")
    entities = {**found[0].entities, f"{ACME}road-transport": retired}
    digests = (dataclasses.replace(found[0], entities=entities),)
    later = dataclasses.replace(pinned, digests=digests)
    codes = gen_binding_assertions.retired_codes(
        later, model, _coded_mode(model)
    )
    assert [c for c, _, _ in codes] == ["PIPE", "ROAD"]


def test_comments_the_database_holds_differently_are_found(
    tmp_path: pathlib.Path,
) -> None:
    """Applied, the comments agree; changed or cleared, the query says where.

    So a pipeline that pulled a release rewording a definition, and did
    not apply `comments.sql`, finds out which comments still describe the
    old meaning.
    """
    model = _documented(tmp_path)
    conn = duckdb.connect()
    conn.execute(generate_sql(model, dialect_name="duckdb"))
    assert sorted(_held_back(conn, model)) == sorted(
        [(t,) for t, c, _ in gen_comments.comments(model) if c is None]
        + [(t, c) for t, c, _ in gen_comments.comments(model) if c]
    ), "nothing applied: every comment is missing"
    conn.execute(gen_comments.generate(model))
    assert _held_back(conn, model) == []
    conn.execute("COMMENT ON COLUMN mart.fct_shipment.mode IS 'Old words.'")
    conn.execute("COMMENT ON TABLE mart.dim_party IS NULL")
    assert sorted(_held_back(conn, model)) == [
        ("dim_party",),
        ("fct_shipment", "mode"),
    ]


@pytest.mark.parametrize("example", [RETAIL, SNOWFLAKE])
def test_every_example_holds_its_comments(example: pathlib.Path) -> None:
    """Every example's comments, once applied, pass their own assertions."""
    model = load(example)
    conn = duckdb.connect()
    conn.execute(generate_sql(model, dialect_name="duckdb"))
    conn.execute(gen_comments.generate(model))
    assert _held_back(conn, model) == []


@pytest.mark.parametrize(
    ("name", "read"),
    [
        ("postgres", "postgres"),
        ("duckdb", "duckdb"),
        ("snowflake", "snowflake"),
        ("sqlserver", "tsql"),
    ],
)
def test_the_binding_assertions_parse_in_every_dialect(
    tmp_path: pathlib.Path, name: str, read: str
) -> None:
    """Each dialect reads its own catalog, in SQL its engine parses."""
    script = gen_binding_assertions.generate(
        _documented(tmp_path), dialect_name=name
    )
    statements = _statements(script)
    assert len(statements) == 3  # the retired code, tables, columns
    for statement in statements:
        sqlglot.parse_one(statement, read=read)
    if name == "sqlserver":
        assert "COLLATE Latin1_General_BIN2" in script
        assert "N'MS_Description'" in script


def test_a_model_with_nothing_to_hold_says_so(tmp_path: pathlib.Path) -> None:
    """A file with no query says why, rather than looking like a failure."""
    model = build(tmp_path, {"Thing": {"attributes": {"code": {}}}})
    script = gen_binding_assertions.generate(model)
    assert "This model sets no comment and holds no retired code." in script


def test_the_language_is_a_word_in_bind(tmp_path: pathlib.Path) -> None:
    """`[bind] language` is a language tag; anything else stops the run."""
    config = pinned(tmp_path)
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "[bind]\n", "[bind]\nlanguage = 1\n"
        ),
        encoding="utf-8",
    )
    with pytest.raises(bind_module.BindError, match="language is a language"):
        Registry.of(config=Config.load(config))


def test_sql_server_keeps_its_comments_as_descriptions() -> None:
    """SQL Server has no `COMMENT ON`: a description replaces the last.

    Names and text are rendered as literals, so a quote or a bracket in
    either is data, and a description over SQL Server's limit is cut.
    """
    statements = gen_comments._set(
        "sqlserver", "mart", "o'brien]s", "note", "x" * 5000
    )
    exists, drop, add = statements
    assert exists.startswith("IF EXISTS (SELECT 1 FROM sys.extended_properties")
    assert "OBJECT_ID(N'[mart].[o''brien]]s]')" in exists
    assert "COLUMNPROPERTY(OBJECT_ID(" in exists
    assert drop.strip().startswith("EXEC sys.sp_dropextendedproperty")
    assert "@level1name = N'o''brien]s'" in drop
    assert "@level2type = N'COLUMN', @level2name = N'note'" in add
    value = re.search(r"@value = N'(x*)…'", add)
    assert value is not None
    assert len(value.group(1)) + 1 == gen_comments.SQLSERVER_LIMIT
    (table,) = gen_comments._set("postgres", "mart", "t", None, "It's one.")[:1]
    assert table == "COMMENT ON TABLE \"mart\".\"t\" IS 'It''s one.';"


# ---------------------------------------------------------------------------
# Binding — proposals for what the model leaves unbound
# ---------------------------------------------------------------------------


def _joining(table: str) -> dict[str, Any]:
    return {
        "range": "integer",
        "annotations": {"varda:role": "FOREIGN_KEY", "varda:references": table},
    }


def _unbound_star() -> dict[str, Any]:
    """Build a star that binds nothing: its names say what each part means."""
    carrier = dimension()
    carrier["attributes"]["carrier_name"] = _attribute()
    shipment: dict[str, Any] = {
        "description": "One row per shipment.",
        "annotations": {"varda:role": "FACT"},
        "attributes": {
            "shipper_key": _joining("DimParty"),
            "carrier_key": _joining("DimCarrier"),
            "tracking_number": _attribute(role="DEGENERATE_DIMENSION"),
            "gross_weight_kg": _attribute(range="decimal", role="MEASURE"),
            "total_gross_weight_kg": _attribute(
                range="decimal", role="MEASURE"
            ),
            "party_name": _attribute(),
            "ship_date": _attribute(range="integer"),
            "later": {
                "annotations": {
                    "varda:role": "ATTRIBUTE",
                    "varda:unbound": "PENDING",
                }
            },
        },
    }
    return {
        "DimParty": dimension(),
        "DimCarrier": carrier,
        "DimTransportModeType": dimension(),
        "DimShipmentUnit": dimension(),
        "FctShipment": shipment,
    }


def _proposed(plan: suggest_module.Plan) -> dict[str, str]:
    return {s.where: s.said for s in plan.found}


def test_suggest_proposes_by_join_by_name_and_with_a_reason(
    tmp_path: pathlib.Path,
) -> None:
    """Each proposal names what it binds and why; nothing else is proposed.

    A foreign key joins the relationship between its table's class and
    the joined one's, by name where two fit. A name that is a property's is
    that property, unless its domain or its kind of value says otherwise; a
    name with more in it is a close match. *Shipment* in *shipment unit* is
    not what the table is about; and a reason not to bind is respected.
    """
    model = against(tmp_path, _unbound_star())
    plan = suggest_module.plan(model, model.registry.bind)
    assert _proposed(plan) == {
        "DimParty": "class_uri acmeo:Party",
        "DimCarrier": "class_uri acmeo:Carrier",
        "DimTransportModeType": "exact_mappings acme:transport-mode",
        "FctShipment": "class_uri acmeo:Shipment",
        "FctShipment.shipper_key": "slot_uri acmeo:hasShipper",
        "FctShipment.carrier_key": "slot_uri acmeo:hasCarrier",
        "FctShipment.tracking_number": "slot_uri acmeo:trackingNumber",
        "FctShipment.gross_weight_kg": "slot_uri acmeo:grossWeight",
        "FctShipment.total_gross_weight_kg": "close_mappings acmeo:grossWeight",
        "FctShipment.party_name": "close_mappings acmeo:partyName",
    }
    why = {s.where: s.why for s in plan.found}
    assert why["FctShipment.carrier_key"] == (
        "joins DimCarrier, whose rows are carrier (proposed above); has "
        "carrier goes from shipment to carrier; it is still a draft in the "
        "ontology"
    )
    assert why["FctShipment.party_name"] == (
        "its name is the property's, but its domain is party, and this "
        "table's rows are shipment"
    )
    assert why["FctShipment.total_gross_weight_kg"] == (
        "its name has the property's, gross weight, and more: total"
    )
    assert why["DimTransportModeType"] == (
        "its rows are kinds of transport mode, and the term has 6 below it"
    )
    assert "DimShipmentUnit" in plan.left
    assert "FctShipment.ship_date" in plan.left  # a number, not a date
    assert "DimParty.d_id" in plan.left  # dcterms: neither pinned nor standard
    assert not any("later" in x for x in (*plan.left, *_proposed(plan)))


def test_suggest_finds_a_term_by_a_search_only_name(
    tmp_path: pathlib.Path,
) -> None:
    """A table named by a term's search-only name is about that term.

    termloom's digests carry ``searchNames`` (skos:hiddenLabel) since 0.5:
    misspellings and other words people search with. The reason says the
    name is one, as it is no name of the term's own.
    """
    pallet = _term(
        "pallet",
        otherNames={"en": ["skid"]},
        searchNames={"en": ["palet", "skid"], "nl": ["pallet bord"]},
    )
    config = pinned(tmp_path, [*_ontology(), pallet])
    classes = {
        "DimPalet": dimension(),
        "DimSkid": dimension(),
        "FctPaletMovement": dimension(),
    }
    path = _bound_schema(tmp_path, classes, ())
    model = api.load(path, Registry.of(config=Config.load(config)))
    plan = suggest_module.plan(model, model.registry.bind)
    proposed = _proposed(plan)
    assert proposed["DimPalet"] == "exact_mappings acme:pallet"
    assert proposed["DimSkid"] == "exact_mappings acme:pallet"
    assert proposed["FctPaletMovement"] == "close_mappings acme:pallet"
    why = {s.where: s.why for s in plan.found}
    assert why["DimPalet"] == (
        "its name is a search-only name of the term Pallet: palet"
    )
    assert why["DimSkid"] == "its name is the term's: skid"  # a synonym too
    assert why["FctPaletMovement"] == (
        "its name has a search-only name of the term Pallet, palet, and "
        "more: movement"
    )


def test_suggest_proposes_the_identifier_and_label_every_table_has(
    tmp_path: pathlib.Path,
) -> None:
    """A natural key is the row's identifier, a name its label.

    Only for a vocabulary the model may bind: one a digest holds, or one
    `[bind] standard` names.
    """
    model = against(
        tmp_path,
        _unbound_star(),
        bind='standard = ["rdfs", "http://purl.org/dc/terms/"]\n',
    )
    found = _proposed(suggest_module.plan(model, model.registry.bind))
    assert found["DimCarrier.carrier_name"] == "slot_uri rdfs:label"
    assert (
        found["DimParty.d_id"] == "slot_uri http://purl.org/dc/terms/identifier"
    )


def _suggest(tmp_path: pathlib.Path, *args: str) -> int:
    return cli.main(
        [
            "--config",
            str(tmp_path / "varda.toml"),
            "bind",
            "suggest",
            str(tmp_path / "t.yaml"),
            *args,
        ]
    )


def test_suggest_writes_only_what_is_accepted(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is written without asking; then a line per binding.

    The file keeps its comment and layout, the binding goes after the
    description, and `varda check` no longer asks for what was bound.
    """
    against(tmp_path, _unbound_star())
    path = tmp_path / "t.yaml"
    path.write_text(
        "# The shipments, bound by proposal.\n"
        + path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    before = path.read_text(encoding="utf-8")
    capsys.readouterr()
    assert _suggest(tmp_path) == 0
    out = capsys.readouterr().out
    assert "FctShipment.carrier_key: slot_uri acmeo:hasCarrier  " in out
    assert "write them with --apply" in out
    assert path.read_text(encoding="utf-8") == before
    assert _suggest(tmp_path, "--accept", "FctShipment.nothing") == 2
    assert (
        _suggest(
            tmp_path,
            "--accept",
            "FctShipment",
            "--accept",
            "FctShipment.tracking_number",
        )
        == 0
    )
    assert "wrote" in capsys.readouterr().out
    after = path.read_text(encoding="utf-8")
    assert after.startswith("# The shipments, bound by proposal.")
    assert (
        "  FctShipment:\n    class_uri: acmeo:Shipment\n    annotations:\n"
        in after
    )
    assert (
        "      tracking_number:\n        slot_uri: acmeo:trackingNumber\n"
        in after
    )
    assert [x for x in after.splitlines() if x not in before.splitlines()] == [
        "    class_uri: acmeo:Shipment",
        "        slot_uri: acmeo:trackingNumber",
    ]
    assert _suggest(tmp_path, "--apply") == 0
    config = Config.load(tmp_path / "varda.toml")
    model = api.load(path, Registry.of(config=config))
    plan = suggest_module.plan(model, model.registry.bind)
    assert plan.found == ()
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["classes"][
        "FctShipment"
    ]["attributes"]["total_gross_weight_kg"]["close_mappings"] == [
        "acmeo:grossWeight"
    ]


def test_suggest_leaves_what_it_cannot_write_in_place() -> None:
    """An inline mapping, or an element the file doesn't hold, is listed."""
    proposal = suggest_module.Suggestion(
        "T.c", "T", "c", "slot_uri", f"{ONT}x", "acmeo:x", "x", "because"
    )
    inline = "classes:\n  T:\n    attributes:\n      c: {range: string}\n"
    text, written, left = suggest_module.apply(inline, [proposal])
    assert (text, written, left) == (inline, (), (proposal,))
    elsewhere = (
        "classes:\n  U:\n    attributes:\n      c:\n        range: string\n"
    )
    assert suggest_module.apply(elsewhere, [proposal])[2] == (proposal,)
    block = (
        "classes:\n  T:  # the table\n    attributes:\n"
        "      c:\n        range: string\n"
    )
    text, written, left = suggest_module.apply(block, [proposal])
    assert written == (proposal,)
    assert left == ()
    assert text.splitlines()[4] == "        slot_uri: acmeo:x"


def test_suggest_names_the_term_whose_codes_an_enum_holds(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An enum of a term's codes is its code list: drafts count, retired not."""
    pinned(tmp_path, _ontology(), enums="")
    table = dimension()
    table["attributes"]["mode"] = _attribute(range="ModeCode")
    path = _bound_schema(tmp_path, {"DimShipment": table})
    schema = yaml.safe_load(path.read_text(encoding="utf-8"))
    schema["enums"] = {
        "ModeCode": {"permissible_values": {"ROAD": {}, "RAIL": {}, "SEA": {}}},
        "Other": {"permissible_values": {"ROAD": {}, "PIPE": {}}},
    }
    path.write_text(yaml.safe_dump(schema), encoding="utf-8")
    table["attributes"]["other"] = _attribute(range="Other")
    schema["classes"]["DimShipment"] = table
    path.write_text(yaml.safe_dump(schema), encoding="utf-8")
    capsys.readouterr()
    assert _suggest(tmp_path) == 0
    out = capsys.readouterr().out
    assert (
        "  ModeCode (DimShipment.mode): its values (RAIL, ROAD, SEA) are "
        'codes of the terms below "Transport mode" (acme:transport-mode), '
        "which has 4\n"
        "    varda bind enums acme:transport-mode --name ModeCode\n"
    ) in out
    assert "Other (" not in out  # PIPE is retired


def test_names_are_read_as_words() -> None:
    assert suggest_module.words("FctShipmentUnit") == (
        "fct",
        "shipment",
        "unit",
    )
    assert suggest_module.words("total_gross_weight_kg") == (
        "total",
        "gross",
        "weight",
        "kg",
    )
    assert suggest_module.words("SKUCode") == ("sku", "code")
    assert suggest_module.words("Shipments") == ("shipment",)
    assert suggest_module.words("address") == ("address",)


def test_suggest_puts_a_binding_after_the_description() -> None:
    """Where a person would write it: below the title and description."""
    proposal = suggest_module.Suggestion(
        "T", "T", None, "class_uri", f"{ONT}T", "acmeo:T", "T", "because"
    )
    text = (
        "classes:\n"
        "  T:\n"
        "    description: >-\n"
        "      Two lines\n"
        "      of it.\n"
        "    attributes:\n"
        "      c: {}\n"
    )
    edited, written, _ = suggest_module.apply(text, [proposal])
    assert written == (proposal,)
    assert edited.splitlines()[5] == "    class_uri: acmeo:T"
