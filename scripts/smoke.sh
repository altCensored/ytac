#!/usr/bin/env bash
# Pre-deploy smoke test. Installs the committed HEAD from a fresh clone into a temp venv, then
# drives the ytac CLI against an EMPTY scratch database with real YouTube (read-only):
# init twice, channel add, fetch, one video refresh, MV refresh, init again, then row checks.
#
#   SMOKE_DATABASE_URL=postgresql://user:pass@host/ytac_smoke_test scripts/smoke.sh
#
# SMOKE_DATABASE_URL must name a database containing "test" and must have no ytac tables yet,
# so the run proves a clean install; drop and recreate the DB between runs. Uncommitted changes
# are not tested (the clone is of HEAD). SMOKE_CHANNEL overrides the channel URL. Needs network.
# The URL is passed through the environment and never printed.
set -euo pipefail

: "${SMOKE_DATABASE_URL:?set SMOKE_DATABASE_URL to an empty scratch database whose name contains \"test\"}"
SMOKE_CHANNEL=${SMOKE_CHANNEL:-https://www.youtube.com/channel/UCuAXFkgsw1L7xaCfnd5JJOw}

dbname=$(python3 -c 'import os, urllib.parse as u; print(u.urlparse(os.environ["SMOKE_DATABASE_URL"]).path.lstrip("/"))')
case $dbname in
    *test*) ;;
    *) echo "refusing to run: database \"$dbname\" has no \"test\" in its name" >&2; exit 1 ;;
esac

repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

step() {
    local name=$1
    shift
    printf '%-34s' "$name"
    if out=$("$@" 2>&1); then
        echo ok
    else
        echo FAILED
        echo "$out" | tail -25
        exit 1
    fi
}

# the CLI reads its database from the environment, so the URL stays out of argv and output
export YTAC_DATABASE_URL=$SMOKE_DATABASE_URL
unset YTAC_TEST_DATABASE_URL

step 'clone HEAD' git clone -q "$repo" "$tmp/src"
step 'create venv' python3 -m venv "$tmp/venv"
step 'pip install ytac[cli]' "$tmp/venv/bin/pip" install -q "$tmp/src[cli]"
ytac=$tmp/venv/bin/ytac
py=$tmp/venv/bin/python

step 'database is empty' "$py" -I -c '
import os, sys
from sqlalchemy import create_engine, inspect
if inspect(create_engine(os.environ["YTAC_DATABASE_URL"])).has_table("source"):
    sys.exit("the database already has ytac tables; use a fresh one")
'
step 'ytac --version' "$ytac" -v
step 'init --create-views' "$ytac" init --create-views
step 'init --create-views (again)' "$ytac" init --create-views
step 'channel add' "$ytac" channel add "$SMOKE_CHANNEL"
step 'fetch' timeout 600 "$ytac" fetch "$SMOKE_CHANNEL"

video=$("$py" -I -c '
import os
from sqlalchemy import create_engine, text
with create_engine(os.environ["YTAC_DATABASE_URL"]).connect() as c:
    print(c.execute(text("SELECT extractor_data FROM video ORDER BY id LIMIT 1")).scalar() or "")
')
[ -n "$video" ] || { echo "fetch stored no videos" >&2; exit 1; }

step 'video refresh (1 video)' timeout 600 "$ytac" video refresh "$video"
step 'refresh (materialized views)' "$ytac" refresh
step 'init --create-views (final)' "$ytac" init --create-views

step 'row checks' "$py" -I -c '
import os
from sqlalchemy import create_engine, text
from ytac.migrate import SCHEMA_VERSION

def one(c, sql):
    return c.execute(text(sql)).scalar()

with create_engine(os.environ["YTAC_DATABASE_URL"]).connect() as c:
    checks = {
        "schema version": one(c, "SELECT value FROM config WHERE id = '\''version'\''") == str(SCHEMA_VERSION),
        "1 source": one(c, "SELECT count(*) FROM source") == 1,
        "videos stored": one(c, "SELECT count(*) FROM video") > 0,
        "1 video enriched": one(c, "SELECT count(*) FROM video WHERE description IS NOT NULL") >= 1,
        "mv_channel has the source": one(c, "SELECT count(*) FROM mv_channel") == 1,
    }
bad = [k for k, ok in checks.items() if not ok]
assert not bad, f"failed: {bad}"
'
echo 'smoke test passed'
