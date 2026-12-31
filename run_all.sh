#!/usr/bin/env bash
# The gate. Every step must pass; there is no "warnings are fine" mode.
set -euo pipefail
cd "$(dirname "$0")"

PY=${PY:-.venv/bin}
step() { printf '\n\033[1m== %s\033[0m\n' "$1"; }

step "ruff check"
"$PY/ruff" check .

step "ruff format --check"
"$PY/ruff" format --check .

step "actionlint"
"$PY/actionlint" .github/workflows/*.yml
echo "workflows ok"

step "mypy --strict"
"$PY/mypy"

step "pytest"
"$PY/python" -m pytest -q

step "generate the docs reference pages"
"$PY/python" scripts/gen_reference.py

step "the docs agree with the tool"
"$PY/python" scripts/check_docs.py

step "varda check the examples --strict"
for model in examples/*/; do
  "$PY/varda" check "$model" --strict
done

step "varda generate (into a temp tree, then discarded)"
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"' EXIT
"$PY/varda" generate examples/retail --out "$OUT"

step "every dialect and level generates from every example"
# The tables are checked against sqlglot in the suite; this checks that a
# whole shipped model reaches the end of the generator under each of them,
# which is where a schema statement or a refused column shows up. Every
# level too: what a weaker one emits is a different shape, not a subset —
# a dropped constraint becomes a comment block, and a dropped reference
# takes the ordering constraint with it.
DIA=$(mktemp -d)
trap 'rm -rf "$OUT" "$DIA"' EXIT
for dialect in postgres duckdb snowflake sqlserver; do
  for level in enforced asserted none; do
    # Not examples/package: its varda.yaml has a place for the module.
    for model in examples/{retail,logistics,snowflake}/; do
      "$PY/varda" generate "$model" --out "$DIA/$dialect-$level" \
        --dialect "$dialect" --constraints "$level" >/dev/null
    done
  done
done
echo "4 dialects x 3 levels x 3 examples ok"

step "varda convert turns a LinkML model into a project that passes"
CONV=$(mktemp -d)
trap 'rm -rf "$OUT" "$DIA" "$CONV"' EXIT
for model in tests/fixtures/linkml/*.yaml; do
  made="$CONV/$(basename "$model" .yaml)"
  "$PY/varda" convert "$model" --out "$made" >/dev/null
  "$PY/varda" check "$made" --strict
done

step "varda import reads the module varda generates"
for model in retail logistics snowflake; do
  "$PY/varda" generate "examples/$model" --out "$CONV/$model-tables" >/dev/null
  PYTHONPATH="$CONV/$model-tables/python" "$PY/varda" import sqlalchemy \
    mart:metadata --out "$CONV/$model-again" >/dev/null
done

step "varda import reads the database varda generates"
for model in retail logistics snowflake; do
  "$PY/varda" generate "examples/$model" --out "$CONV/$model-duck" \
    --dialect duckdb >/dev/null
  "$PY/python" -c 'import duckdb, pathlib, sys
duckdb.connect(sys.argv[2]).execute(pathlib.Path(sys.argv[1]).read_text())' \
    "$CONV/$model-duck/sql/mart.sql" "$CONV/$model.duckdb"
  "$PY/varda" compare "$CONV/$model.duckdb" "examples/$model" >/dev/null
  "$PY/varda" import duckdb "$CONV/$model.duckdb" \
    --out "$CONV/$model-from-duck" >/dev/null
done

step "generation is deterministic"
OUT2=$(mktemp -d)
trap 'rm -rf "$OUT" "$DIA" "$CONV" "$OUT2"' EXIT
"$PY/varda" generate examples/retail --out "$OUT2" >/dev/null
diff -r "$OUT" "$OUT2"
echo "same bytes on a second run"

step "varda verify accepts what generate wrote"
"$PY/varda" verify examples/retail --out "$OUT"

printf '\n\033[1;32mPASS\033[0m\n'
