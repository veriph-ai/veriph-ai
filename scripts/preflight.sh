#!/usr/bin/env bash
# Everything that must pass before output reaches a practitioner.
#
# ⚠️ **The live tests exist only if something runs them.** They were moved behind
# `-m live` because one spent 42s in CourtListener rate-limit backoff, and a suite
# slow enough to skip under pressure is a suite that does not run. But nothing
# then scheduled them, which turns "keep both" into "keep one and a comment".
# This script is the something.
#
#     scripts/preflight.sh
#
# Exits non-zero on the first failure. Run it before sending a review to anyone.

set -euo pipefail
cd "$(dirname "$0")/.."

PY=${PY:-.venv/bin/python}

# The token lives in .env, not the shell. Without this the live stage always
# skipped.
if [ -z "${COURTLISTENER_API_TOKEN:-}" ] && [ -f .env ]; then
    set -a; . ./.env; set +a
fi

echo "==> offline suite"
$PY -m pytest -q

echo
echo "==> lint (non-gating, but errors are NOT assumed to be style)"
# Non-gating while a human reads the output. Style codes are listed explicitly
# so anything else stands out as unclassified — a blanket "pre-existing style"
# label would swallow a new F821 (undefined name, a real bug).
$PY -m ruff check src/ tests/ evals/ reports/ scripts/ || {
    echo "!! ruff reported findings. RUF001/RUF002 (ambiguous typography) and" >&2
    echo "!! UP031 are known pre-existing style. ANY OTHER CODE IS UNTRIAGED —" >&2
    echo "!! read the output above before treating this stage as passed." >&2
}

echo
echo "==> dependency age quarantine"
$PY scripts/check_dependency_age.py

echo
echo "==> preserved input matches its recorded hash"
# Without this an edited input still "re-derives" its numbers perfectly, which
# would make the artefact self-confirming rather than reproducible.
EXPECTED=b1293ec594558b11739dafb893500096ef08693d5333b59202c97dda89c8f3de
ACTUAL=$(shasum -a 256 evals/smoke_test/inputs/gamez-ecf12.txt | cut -d' ' -f1)
if [ "$ACTUAL" != "$EXPECTED" ]; then
    echo "!! gamez-ecf12.txt does not match its recorded sha256." >&2
    echo "!!   expected $EXPECTED" >&2
    echo "!!   actual   $ACTUAL" >&2
    exit 1
fi
echo "    sha256 ok"

echo
echo "==> report counts partition (render_report._check_counts)"
$PY -c "import sys; sys.path.insert(0, 'reports'); import render_report; render_report._check_counts(); print('    counts ok')"

echo
echo "==> smoke test re-derives from the preserved input"
$PY evals/smoke_test/run_gamez.py

echo
echo "==> live CourtListener contract (slow; rate-limited)"
if [ -n "${COURTLISTENER_API_TOKEN:-}" ]; then
    $PY -m pytest -q -m live
else
    # Rule 1: a check that did not run must not read as passed.
    echo "!! SKIPPED — COURTLISTENER_API_TOKEN unset."
    echo "!! The live API contract is UNVERIFIED. This is not a pass."
    exit 2
fi

echo
echo "all preflight checks passed"
