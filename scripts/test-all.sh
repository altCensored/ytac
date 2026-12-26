#!/usr/bin/env bash
# Run every ytac test suite with the isolation they need, and print passed/skipped per step.
#
#   scripts/test-all.sh [SCRATCH_URL]
#
# SCRATCH_URL defaults to the documented scratch database, ytac_yt_test on www. It must name a
# database with "_test" in its name (never ytac_ac_test: altcensored fixtures and mv_* views). The
# integration suites run create_all/drop_all on it.
#
# The steps run one at a time because the migrate/guard suites (YTAC_TEST_MIGRATE_URL) drop and
# recreate tables and would break the others if they shared the database (tests/conftest.py refuses
# that). Each step gets only its own variable; any YTAC_TEST_* already in the shell is cleared.
# A step in which nothing passed (all skipped) fails: an all-skipped run proves nothing.
#
# Not run: the import suites (need YTAC_TEST_IMPORT_OLD_URL / _NEW_URL) and the live tests
# (YTAC_LIVE_TESTS=1, they reach real services). They show as skips in the integration step.
set -u
cd "$(dirname "$0")/.."

URL=${1:-postgresql:///ytac_yt_test?service=ytac_yt_test-www}
PY=.venv/bin/python

case $URL in *_test*) ;; *) echo "refusing: $URL has no _test in its name" >&2; exit 2 ;; esac
case $URL in *ac_test*) echo "refusing: $URL is the altcensored scratch DB, not ytac's" >&2; exit 2 ;; esac
[ -x $PY ] || { echo "no $PY: python3 -m venv .venv && .venv/bin/pip install -e '.[cli,dev,import]'" >&2; exit 2; }

for v in $(env | sed -n 's/^\(YTAC_TEST_[A-Z_]*\)=.*/\1/p'); do unset "$v"; done

LOG=$(mktemp); trap 'rm -f "$LOG"' EXIT
FAILED=0
SUMMARY=()

# step NAME [VAR=value ...] -- pytest args
step() {
    local name=$1; shift
    local envs=(); while [ "$1" != -- ]; do envs+=("$1"); shift; done; shift
    echo "== $name"
    env "${envs[@]}" $PY -m pytest "$@" -q -p no:cacheprovider >"$LOG" 2>&1
    local rc=$?
    local line; line=$(tail -n 1 "$LOG")
    local passed; passed=$(echo "$line" | grep -oE '[0-9]+ passed' | grep -oE '[0-9]+' | head -n 1); passed=${passed:-0}
    local verdict=ok
    if [ $rc -ne 0 ]; then verdict=FAILED; elif [ "$passed" -eq 0 ]; then verdict="NOTHING PASSED"; fi
    [ "$verdict" = ok ] || { FAILED=1; grep -E '^(FAILED|ERROR)|^Exit:' "$LOG" | head -10; }
    SUMMARY+=("$(printf '%-12s %-15s %s' "$name" "$verdict" "${line//=/}")")
}

step unit -- tests --ignore=tests/integration
step integration YTAC_TEST_DATABASE_URL="$URL" -- tests/integration \
    --ignore=tests/integration/test_scratch_guard.py --ignore=tests/integration/test_migrate.py \
    --ignore=tests/integration/test_postcheck.py
step migrate YTAC_TEST_MIGRATE_URL="$URL" -- tests/integration/test_scratch_guard.py \
    tests/integration/test_migrate.py tests/integration/test_postcheck.py

echo; echo "database: $URL"
printf '%s\n' "${SUMMARY[@]}"
exit $FAILED
