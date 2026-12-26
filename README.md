# ytac

YouTube archive companion: tracks YouTube channels and playlists, and their videos, in
PostgreSQL. It discovers new videos with yt-dlp, enriches their metadata, detects deleted
videos and channels, and keeps materialized views for the altCensored web app.

It downloads nothing; uploading lives in the separate `ytac-archive` package.

## Requirements

- Python 3.12+
- PostgreSQL
- SQLAlchemy 2.1+, psycopg 3 (needs the system libpq, e.g. Debian `libpq5`)
- yt-dlp (only for the CLI, via the `cli` extra)

## Installation

```bash
git clone https://github.com/altCensored/ytac.git
cd ytac
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[cli]"          # add ,dev for pytest
```

To get just the models, e.g. for the web app:
`pip install "ytac @ git+https://github.com/altCensored/ytac.git@v<version>"`

## Database setup

```bash
sudo -u postgres psql -c "CREATE USER ytac WITH PASSWORD 'yourpassword';"
sudo -u postgres psql -c "CREATE DATABASE ytac OWNER ytac;"

export YTAC_DATABASE_URL=postgresql://ytac:yourpassword@host/ytac   # or pass --db URL
# plain postgresql:// uses psycopg 3; postgresql+psycopg2:// needs psycopg2 installed
ytac init --create-views
```

Every command applies pending schema migrations before it runs. See `.env.example` for all
environment variables (cookies, proxy, YouTube Data API key, intervals).

## Usage

```bash
ytac channel add https://www.youtube.com/channel/UCxxxxxxxxxxxxxxxxxxxxxx --delta 5
ytac channel add https://www.youtube.com/playlist?list=PLxxxxxxxx
ytac channel add https://www.youtube.com/@name --sync   # add and sync it at once
ytac channel add https://www.youtube.com/@name --archive top   # set the archive level on add
ytac channel status                 # saved/live of total videos, deleted count, next sync
ytac channel set UCxxxx --archive top
ytac channel set UCxxxx --views 1000 --subs 50   # deleted channels only
ytac channel hide UCxxxx            # hide its videos, stop sync; --channel-too hides the channel
ytac channel unhide UCxxxx          # show all of them again
ytac fetch                          # discover new videos for sources that are due
ytac sync                           # discover + fetch full metadata per video
ytac maint yt                       # check channels still exist, refresh due ones via the Data API
ytac maint live                     # refresh live/upcoming videos via the YouTube Data API
ytac maint dates                    # fill missing upload dates of live videos via the Data API
ytac refresh                        # refresh materialized views
ytac video refresh ID ... | --file ids.txt | --search TEXT   # fetch chosen videos' metadata again
```

`ytac wayback sync [URL]` reads a channel's archived pages and RSS feed
from the Wayback Machine, and adds the videos ytac lacks as deleted videos. One is added only if its
archived watch page names the channel or the RSS feed listed it. It never changes an existing video.
On a channel that isn't deleted, a missing video is added (as deleted, today) only if YouTube's
oEmbed says it is unavailable; those still up are printed as `live`.

Without a URL it works through every due channel (`--shard A|Q|g|w`): never-searched ones first, deleted
before live. A searched channel is due again after a year, or when it is marked deleted; a failed one the
next day. `source.wayback_next` in the year 2999 excludes a channel (set by hand or by `channel hide`). Hidden channels are skipped.

`ytac wayback sync URL --fill` adds nothing: it fills the empty view counts and upload dates of the
channel's archived deleted videos from their watch captures (a count is the highest seen, so a minimum).

`ytac filmot sync [URL]` adds the videos [Filmot](https://filmot.com) knows of removed channels as deleted
videos, and gives a channel with no handle its handle. Of the channels not asked yet, those added after they
were removed go first, then those with the fewest videos
(`--limit N` channels, `--max-credits N`). A channel gives at most its newest 5,000 videos
(`--max-videos N`) and is then done. Requests cost credits of your `YTAC_FILMOT_API_KEY`; the answers
are stored (`filmot_channel`, `filmot_video`), so a channel is paid for once, and one Filmot didn't know is
asked again after a year.

`ytac <command> --help` (or `?`) shows the options for any command. Global options go before the
command: `--db URL` (overrides `YTAC_DATABASE_URL`), `--cookies`, `--proxy`, `--netrc` and
`--verbose` (shows the proxies in use, login masked, and each yt-dlp request). Other commands:
`channel remove|enable|disable`, `channel set --delta/--deleted/--no-deleted/--views/--subs`, `video list`,
`video parents` and `maint status`.

- `--shard A|Q|g|w|other` limits a command to sources whose ID ends in that character (`other`:
  none of the four, i.e. playlists). `fetch`, `sync`, `channel status`, `maint yt` and `maint live`
  take it.
- `-f` ignores the schedule. `fetch`, `sync` and `maint yt` take it. `maint yt`'s existence check
  runs every time regardless; `-f` only forces its metadata refresh.

## Scheduling

`systemd/` has ytac's units, modelled on yt-syncac's units on www:

- `ytac_sync@.service`: one `ytac sync --shard <shard>` per instance, with a daily timer for each
  of A, Q, g, w and `other` (playlists).
- `ytac_refresh`: a daily view refresh at 03:30. It runs as `postgres` over the local socket
  against the database `ytac`, so it doesn't read the env file.
- `ytac_maint`: daily at 02:30, runs `maint live` and then `maint yt`.
- `ytac_wayback@.service`: `ytac wayback sync --shard <shard>`, with a daily timer for each of A, Q, g, w.

The sync and maint services read their settings from `/opt/altcen/ytac.env`. Copy the units to
`/etc/systemd/system/`, adjust, then `systemctl daemon-reload` and enable the timers.

## Documentation

Project documents are in `.claude/docs/`: `MAINTENANCE.md`, `CUTOVER_RUNBOOK.md`,
`YTAC_CUTOVER.md`, `YTSYNCAC_COMPARISON.md`, `UPLOADS.md`, `DBASE_PLAN.md`,
`IMPROVEMENTS.md`, `LIVE_STATUS.md` and `YTDLP_INNERTUBE_METADATA.md`.

## Tests

```bash
pytest                       # unit tests (integration ones skip without their variables)
scripts/test-all.sh          # every suite, in the isolation each needs, with counts per step
```

`scripts/test-all.sh [SCRATCH_URL]` runs the unit tests, the integration tests (`YTAC_TEST_DATABASE_URL`)
and the migrate/guard tests (`YTAC_TEST_MIGRATE_URL`) one after the other against the scratch database
(default `ytac_yt_test` on www), each with only its own variable set. The migrate suites drop and recreate
tables, so they can't share a database with the rest in one run: pytest refuses to start if both variables
name the same database. A step where nothing passed counts as a failure.

Live tests, which check the real YouTube services (read-only, a few requests), run only with
`YTAC_LIVE_TESTS=1`. Integration tests run only when `YTAC_TEST_DATABASE_URL` is set. They create and then **drop**
all tables, so point it at an empty scratch database. They refuse a database whose name doesn't
contain `test`, one with views in `public` (an import has the `mv_*` views), or one with rows in
`source` or `video`. The import and migration tests use further scratch databases (see
`.env.example`) and need psycopg2: `pip install -e ".[cli,dev,import]"` (`cli` too: some tests spawn a
child pytest that imports the full package). `test_scratch_guard.py` is gated on `YTAC_TEST_MIGRATE_URL`.

`import_from_altcen.py` copies an altcen production database into a ytac one (needs the `import`
extra); `scripts/` has `parity.py` (checks an import against altcen), `postcheck.py` (checks a node's ytac
units and database after the cutover) and `smoke.sh` (a pre-deploy smoke test against an empty
scratch database).
