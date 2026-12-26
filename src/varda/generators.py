"""Varda's own generators, registered through the public interface.

The core's generators go through exactly the mechanism a third party gets.
That is deliberate: if the built-in ones needed a shortcut, the interface
would be a facade and nobody would find out until they tried to use it.
"""

from __future__ import annotations

from . import (
    gen_assertions,
    gen_binding_assertions,
    gen_bindings,
    gen_comments,
    gen_docs,
    gen_expectations,
    gen_hints,
    gen_r2rml,
    gen_sql,
    gen_sqlalchemy,
)
from .ext import Generator

BUILTIN: tuple[Generator, ...] = (
    Generator(
        name="sql",
        artifacts=("sql/mart.sql",),
        run=gen_sql.run,
    ),
    # Registered unconditionally rather than only under a weaker
    # `--constraints`. A generator whose output appears and disappears with
    # a flag is one nobody wires into a pipeline, and this file is worth
    # running against an enforcing database too: it is the same claims,
    # checked when the data changes rather than on every write, and it is
    # the only form of them a warehouse that cannot enforce keys can run.
    Generator(
        name="assertions",
        artifacts=("sql/assertions.sql",),
        run=gen_assertions.run,
    ),
    # Beside the assertions rather than inside them. Those return nothing
    # exactly when the dropped constraints would have held; these are the
    # claims no constraint can state — a type-2 history that is sound, a
    # hierarchy that rolls up — and mixing the two would cost the first
    # file the one meaning it has.
    Generator(
        name="expectations",
        artifacts=(gen_expectations.ARTIFACT,),
        run=gen_expectations.run,
    ),
    # What the data makes you ask, in a file that no pipeline fails on: a row
    # in either file above is a mistake, and one here may be right.
    Generator(
        name="hints",
        artifacts=(gen_hints.ARTIFACT,),
        run=gen_hints.run,
    ),
    Generator(
        name="docs",
        artifacts=("docs/model.md",),
        run=gen_docs.run,
    ),
    # The same model as `sql`, rendered as objects a program holds rather
    # than a script it runs. Registered beside it rather than behind a flag:
    # the two are checked against each other, and a generator that only runs
    # when asked is one nobody checks.
    Generator(
        name="sqlalchemy",
        artifacts=("python/mart.py",),
        run=gen_sqlalchemy.run,
    ),
    # What each table and column means, as data, for the ontology's side
    # to read: termloom shows it on every term a column binds. Written for
    # every model, because a manifest of tables that bind nothing yet still
    # says what each row is and how they join.
    Generator(
        name="bindings",
        artifacts=(gen_bindings.ARTIFACT,),
        run=gen_bindings.run,
        settings=gen_bindings.SETTINGS,
    ),
    # The same meanings, where every SQL tool and every agent already
    # looks: the database's own comments. Beside the DDL rather than in it,
    # because a comment changes when the ontology does and the tables do
    # not, and a pipeline applies this file on every release without
    # touching a table.
    Generator(
        name="comments",
        artifacts=(gen_comments.ARTIFACT,),
        run=gen_comments.run,
    ),
    # Where the data has not caught up with the ontology: rows holding a
    # code it retired, and comments the database holds differently from
    # the ones `comments` sets. A file of its own rather than more of
    # `assertions`, which holds only what the model claims of its data;
    # these hold the data to the ontology, and fail when it moves.
    Generator(
        name="binding_assertions",
        artifacts=(gen_binding_assertions.ARTIFACT,),
        run=gen_binding_assertions.run,
    ),
    # Always registered, and it writes nothing until the project says where
    # its rows have their addresses. That is not a flag: it is in the
    # committed varda.yaml, so `generate` and `verify` agree on it, and no
    # default could be right — an address, once given, has to stay.
    Generator(
        name="r2rml",
        artifacts=(gen_r2rml.ARTIFACT,),
        run=gen_r2rml.run,
        settings=gen_r2rml.SETTINGS,
    ),
)
