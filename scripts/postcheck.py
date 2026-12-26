#!/usr/bin/env python3
"""Check a node after the cutover: are the ytac units running, and is the ytac DB moving?

Read-only. Standalone: needs only psycopg (3) or psycopg2 for the DB part and systemctl for the unit
part; the DB connection is a read-only transaction, so it can't write even with a read-write role.
Run it on each node (www, orcl) a few hours after the first scheduled runs and again the next
morning; the runbook's "Watch the first day" step.

    scripts/postcheck.py                      # $YTAC_DATABASE_URL, the units on this node
    scripts/postcheck.py --db postgresql://…  # another DB
    scripts/postcheck.py --no-systemd         # DB only (e.g. from a laptop)
    scripts/postcheck.py --no-db              # units only
    --hours N          the window for "recent" (default 24)
    --stale-hours N    WARN when a unit's last run is older than this (default 36)
    --expect-uploads   WARN when upload_attempt has no row in the window (use it on the upload node)

Units: every enabled ytac* timer must be active, and its service's last run must have succeeded
(a unit that hasn't run yet is INFO: the first day). Any enabled yt-syncac timer is a FAIL, because
two writers would sync and upload twice. Any failed ytac* or status-email unit is a FAIL.

DB: schema version equals the installed ytac's; sources are being scheduled and none is overdue by
more than 2 days; the materialized views exist, are populated and have rows; upload attempts in the
window by destination and outcome; the enrich backlog (videos of enabled sources without metadata);
a consistency check.

Exit status 1 if any check FAILs. WARN means look at it; INFO is just a number.
"""
import argparse
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone


PASS, FAIL, WARN, INFO, SKIP = 'PASS', 'FAIL', 'WARN', 'INFO', 'SKIP'

VIEWS = ['mv_video', 'mv_channel', 'mv_category', 'mv_playlist', 'mv_altcen_user', 'mv_search_words']
# ytac's and ytac-archive's units
OURS = re.compile(r'^ytac')
# yt-syncac's timers (www and orcl); any still enabled after the cutover is a second writer
LEGACY = re.compile(r'^(sync:|yts_|ytsfind|ytsmaint|pgsync\.|recode\.|forcespam\.)')
FAILED_UNITS = re.compile(r'^(ytac|status-email)')


class Report:
    def __init__(self):
        self.counts = {}
        self.items = []

    def add(self, status, name, detail=''):
        print(f'[{status}] {name:<46} {detail}'.rstrip(), flush=True)
        self.counts[status] = self.counts.get(status, 0) + 1
        self.items.append((status, name, detail))


def run_command(argv):
    return subprocess.run(argv, capture_output=True, text=True).stdout


def show(run, unit, *names):
    """systemctl show <unit> as a dict; timestamps as @<epoch> (systemd 255 and later)."""
    argv = ['systemctl', 'show', '--timestamp=unix', unit]
    for name in names:
        argv += ['-p', name]
    props = {}
    for line in run(argv).splitlines():
        key, _, value = line.partition('=')
        props[key] = value
    return props


def unix(value):
    m = re.fullmatch(r'@(\d+)', value or '')
    return int(m.group(1)) if m else None


def when(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime('%Y-%m-%d %H:%M UTC')


def check_systemd(rep, run, now, stale_hours):
    print('\n== systemd')
    timers = []
    for line in run(['systemctl', 'list-unit-files', '--type=timer', '--no-legend', '--plain', '--no-pager']).splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[1] == 'enabled':
            timers.append(fields[0])
    ours = [t for t in timers if OURS.match(t)]
    legacy = [t for t in timers if LEGACY.match(t)]

    for timer in legacy:
        rep.add(FAIL, f'yt-syncac timer enabled: {timer}', 'two writers; disable it (cutover step 1)')
    if not legacy:
        rep.add(PASS, 'no yt-syncac timer enabled')
    if not ours:
        rep.add(WARN, 'ytac timers', 'none enabled on this node (cutover step 5 not done, or it runs none)')

    for timer in ours:
        t = show(run, timer, 'ActiveState', 'Unit', 'NextElapseUSecRealtime')
        if t.get('ActiveState') != 'active':
            rep.add(FAIL, timer, f'timer is {t.get("ActiveState") or "unknown"}, not active')
            continue
        service = t.get('Unit') or re.sub(r'\.timer$', '.service', timer)
        s = show(run, service, 'ActiveState', 'Result', 'ExecMainStatus', 'ExecMainStartTimestamp',
                 'ExecMainExitTimestamp')
        started, exited = unix(s.get('ExecMainStartTimestamp')), unix(s.get('ExecMainExitTimestamp'))
        nxt = t.get('NextElapseUSecRealtime') or 'unknown'     # systemd's own text, in the node's time zone
        if s.get('ActiveState') in ('activating', 'active', 'reloading'):
            rep.add(INFO, service, f'running since {when(started) if started else "?"}')
        elif not started:
            rep.add(INFO, service, f'not run yet; next {nxt}')
        elif s.get('Result') != 'success':
            rep.add(FAIL, service, f'last run {s.get("Result")} (exit {s.get("ExecMainStatus")}) at {when(exited or started)}')
        else:
            age = (now - (exited or started)) / 3600
            if age > stale_hours:
                rep.add(WARN, service, f'last run ok but {age:.0f} h ago ({when(exited or started)})')
            else:
                rep.add(PASS, service, f'last run ok {when(exited or started)} ({age:.1f} h ago)')

    for line in run(['systemctl', 'list-units', '--failed', '--no-legend', '--plain', '--no-pager']).splitlines():
        fields = line.split()
        if fields and FAILED_UNITS.match(fields[0]):
            rep.add(FAIL, f'failed unit: {fields[0]}', 'systemctl status / journalctl -u it')


def connect(url):
    try:
        import psycopg
    except ImportError:
        import psycopg2 as psycopg
    # SQLAlchemy-style URLs (postgresql+psycopg2://) are what the env files hold
    url = re.sub(r'^postgresql\+\w+://', 'postgresql://', url)
    return psycopg.connect(url, options='-c statement_timeout=0 -c timezone=UTC -c default_transaction_read_only=on')


def rows(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or None)
        result = cur.fetchall()
    conn.rollback()      # no transaction stays open between checks
    return result


def check_db(rep, conn, hours, expect_uploads=False):
    print('\n== database')
    describe = rows(conn, 'SELECT current_database(), now()')[0]
    rep.add(INFO, 'database', f'{describe[0]} at {describe[1]:%Y-%m-%d %H:%M UTC}')

    version = rows(conn, "SELECT value FROM config WHERE id = 'version'")
    if not version:
        rep.add(FAIL, 'schema version', 'no version row in config')
    else:
        try:
            from ytac.migrate import SCHEMA_VERSION
        except ImportError:
            rep.add(INFO, 'schema version', f'{version[0][0]} (ytac is not installed here, so not compared)')
        else:
            level = PASS if version[0][0] == str(SCHEMA_VERSION) else FAIL
            rep.add(level, 'schema version', f'DB {version[0][0]}, installed ytac {SCHEMA_VERSION}')

    print('\n== sources')
    total, enabled, never, due, overdue, recent = rows(conn, """
        SELECT count(*),
               count(*) FILTER (WHERE allow AND NOT deleted),
               count(*) FILTER (WHERE allow AND NOT deleted AND sync_next IS NULL),
               count(*) FILTER (WHERE allow AND NOT deleted AND sync_next <= now()),
               count(*) FILTER (WHERE allow AND NOT deleted AND sync_next < now() - interval '2 days'),
               count(*) FILTER (WHERE allow AND NOT deleted AND sync_next - delta > now() - make_interval(hours => %s))
        FROM source
    """, (hours,))[0]
    rep.add(INFO, 'sources', f'{total} total, {enabled} enabled')
    rep.add(INFO, 'sources due now', f'{due} with sync_next past, {never} never synced (NULL)')
    if overdue:
        rep.add(WARN, 'sources overdue by more than 2 days', f'{overdue}: syncs are not keeping up, or the timers are off')
    else:
        rep.add(PASS, 'no source overdue by more than 2 days')
    if enabled and not recent:
        rep.add(WARN, f'sources synced in the last {hours} h', 'none (sync_next - delta is older)')
    else:
        rep.add(PASS if enabled else INFO, f'sources synced in the last {hours} h', f'{recent} (by sync_next - delta)')

    print('\n== videos')
    # only videos of enabled sources: those are the ones a sync fetches (the rest never are)
    backlog = rows(conn, """
        SELECT count(DISTINCT v.id) FROM video v
        JOIN content c ON c.video_id = v.id JOIN source s ON s.id = c.source_id
        WHERE v.description IS NULL AND v.allow AND NOT v.deleted AND s.allow AND NOT s.deleted
    """)[0][0]
    today, deleted_recent = rows(conn, """
        SELECT count(*) FILTER (WHERE maint_yt_last = (now() AT TIME ZONE 'UTC')::date),
               count(*) FILTER (WHERE deleted AND deleted_date >= (now() AT TIME ZONE 'UTC')::date - 1)
        FROM video
    """)[0]
    rep.add(INFO, 'videos without metadata, enabled sources', f'{backlog} (the first syncs work it down)')
    rep.add(INFO, 'videos fetched today', f'{today}')
    rep.add(INFO, 'videos marked deleted since yesterday', f'{deleted_recent}')

    print('\n== upload attempts')
    attempts = rows(conn, """
        SELECT destination, outcome, count(*) FROM upload_attempt
        WHERE finished_at > now() - make_interval(hours => %s) GROUP BY 1, 2 ORDER BY 1, 2
    """, (hours,))
    for destination, outcome, n in attempts:
        rep.add(INFO, f'upload_attempt {destination}/{outcome}', f'{n} in the last {hours} h')
    if not attempts:
        rep.add(WARN if expect_uploads else INFO, f'upload_attempt in the last {hours} h',
                'none' + ('' if expect_uploads else ' (normal on a node that doesn\'t upload)'))

    print('\n== materialized views')
    for view in VIEWS:
        state = rows(conn, 'SELECT ispopulated FROM pg_matviews WHERE schemaname = \'public\' AND matviewname = %s', (view,))
        if not state:
            rep.add(FAIL, view, 'missing; ytac init --create-views, then ytac refresh')
        elif not state[0][0]:
            rep.add(FAIL, view, 'not populated; ytac refresh')
        else:
            n = rows(conn, f'SELECT count(*) FROM {view}')[0][0]
            rep.add(PASS if n else WARN, view, f'{n} rows')

    print('\n== consistency')
    bad = rows(conn, 'SELECT count(*) FROM source WHERE deleted AND allow')[0][0]
    rep.add(WARN if bad else PASS, 'deleted sources still enabled', f'{bad}' if bad else '')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--db', default=os.environ.get('YTAC_DATABASE_URL'), help='ytac URL (or $YTAC_DATABASE_URL)')
    ap.add_argument('--hours', type=int, default=24)
    ap.add_argument('--stale-hours', type=int, default=36)
    ap.add_argument('--expect-uploads', action='store_true')
    ap.add_argument('--no-systemd', action='store_true')
    ap.add_argument('--no-db', action='store_true')
    args = ap.parse_args()
    if not args.no_db and not args.db:
        ap.error('set YTAC_DATABASE_URL (or pass --db), or use --no-db')

    rep = Report()
    started = time.time()
    if not args.no_systemd:
        check_systemd(rep, run_command, started, args.stale_hours)
    if not args.no_db:
        conn = connect(args.db)
        try:
            check_db(rep, conn, args.hours, args.expect_uploads)
        finally:
            conn.close()

    summary = ', '.join(f'{rep.counts.get(s, 0)} {s}' for s in (PASS, FAIL, WARN, INFO, SKIP))
    print(f'\n{summary} ({time.time() - started:.0f}s)')
    if rep.counts.get(FAIL):
        print('POSTCHECK FAILED')
        sys.exit(1)
    print('postcheck passed')


if __name__ == '__main__':
    main()
