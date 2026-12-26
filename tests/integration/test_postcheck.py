"""scripts/postcheck.py's DB checks on PostgreSQL, against a small ytac database with the mv_* views.

Needs YTAC_TEST_MIGRATE_URL, a scratch ytac DB with "test" in its name (see test_migrate.py); it is
wiped and rebuilt for every test. Each test breaks one thing and checks that the script says so.
"""
import importlib.util
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

psycopg2 = pytest.importorskip('psycopg2')

from ytac import migrate, sync, views
from ytac.base import YtacBase
from ytac.db import Source, UploadAttempt, Video

from tests.integration import scratch

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / 'scripts' / 'postcheck.py'
spec = importlib.util.spec_from_file_location('postcheck', SCRIPT)
postcheck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(postcheck)

NOW = datetime.now(timezone.utc)
DELTA = timedelta(days=5)


def _q(url, sql, *params):
    conn = psycopg2.connect(url)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


@pytest.fixture
def url():
    """A ytac DB with: a source synced an hour ago (one video without metadata, one deleted today),
    one 3 days overdue (one video without metadata), a disabled one and a deleted one (videos
    without metadata that don't count), an orphan video, upload attempts, and the five views."""
    db_url = scratch.url('YTAC_TEST_MIGRATE_URL')
    name = scratch.dbname(db_url)
    if 'test' not in name:
        pytest.exit(f'refusing to run: database {name!r} has no "test" in its name', returncode=1)
    scratch.wipe(db_url)
    base = YtacBase(make_url(db_url).set(drivername='postgresql+psycopg'))
    try:
        sync.init(base)
        s = base.session

        def source(uc, **kw):
            src = Source(extractor_data=uc, url=f'https://www.youtube.com/channel/{uc}', delta=DELTA, **kw)
            s.add(src)
            return src
        fresh = source('UC' + 'a' * 22, sync_next=NOW + DELTA - timedelta(hours=1))
        late = source('UC' + 'b' * 22, sync_next=NOW - timedelta(days=3))
        off = source('UC' + 'c' * 22, allow=False)
        gone = source('UC' + 'd' * 22, allow=False, deleted=True)
        fresh.videos += [Video(extractor_data='aaaaaaaaaaa', description='x'),
                         Video(extractor_data='bbbbbbbbbbb'),                       # no metadata
                         Video(extractor_data='ddddddddddd', description='x', deleted=True,
                               deleted_date=NOW.date())]
        late.videos.append(Video(extractor_data='eeeeeeeeeee'))                     # no metadata
        off.videos.append(Video(extractor_data='fffffffffff'))                      # not counted
        gone.videos.append(Video(extractor_data='ggggggggggg'))                     # not counted
        s.add(Video(extractor_data='hhhhhhhhhhh'))                                   # on no source
        for destination, outcome, ago in (('ia', 'ok', 2), ('yt', 'yt_fail', 3), ('ia', 'ok', 72)):
            when = NOW - timedelta(hours=ago)
            s.add(UploadAttempt(extractor_id='aaaaaaaaaaa', destination=destination, outcome=outcome,
                                job='upload', started_at=when, finished_at=when))
        s.commit()
        views.create_all(s)
    finally:
        base.session.close()
        base.engine.dispose()
    yield db_url
    scratch.wipe(db_url)


def check(url, **kw):
    conn = postcheck.connect(url)
    try:
        rep = postcheck.Report()
        postcheck.check_db(rep, conn, kw.pop('hours', 24), **kw)
        return rep
    finally:
        conn.close()


def item(rep, name):
    found = [(s, d) for s, n, d in rep.items if n == name]
    assert found, f'no {name!r} in {[n for _, n, _ in rep.items]}'
    return found[0]


def test_a_healthy_database_has_no_failure_and_the_right_numbers(url):
    rep = check(url)
    assert not rep.counts.get(postcheck.FAIL), rep.items
    assert item(rep, 'schema version') == (postcheck.PASS, f'DB {migrate.SCHEMA_VERSION}, installed ytac {migrate.SCHEMA_VERSION}')
    assert item(rep, 'sources')[1] == '4 total, 2 enabled'
    assert item(rep, 'sources overdue by more than 2 days')[0] == postcheck.WARN      # the late one
    assert item(rep, 'sources overdue by more than 2 days')[1].startswith('1:')
    assert item(rep, 'sources synced in the last 24 h') == (postcheck.PASS, '1 (by sync_next - delta)')
    assert item(rep, 'videos without metadata, enabled sources')[1].startswith('2 ')   # not the disabled, deleted, orphan
    assert item(rep, 'videos marked deleted since yesterday')[1] == '1'
    assert item(rep, 'upload_attempt ia/ok')[1] == '1 in the last 24 h'               # the 72 h old one is outside
    assert item(rep, 'upload_attempt yt/yt_fail')[1] == '1 in the last 24 h'
    for view in postcheck.VIEWS:
        assert item(rep, view)[0] in (postcheck.PASS, postcheck.WARN)


def test_the_window_decides_which_attempts_count(url):
    rep = check(url, hours=100)
    assert item(rep, 'upload_attempt ia/ok')[1] == '2 in the last 100 h'


def test_a_missing_view_fails(url):
    _q(url, 'DROP MATERIALIZED VIEW mv_category CASCADE')
    assert item(check(url), 'mv_category')[0] == postcheck.FAIL


def test_an_unpopulated_view_fails(url):
    _q(url, 'REFRESH MATERIALIZED VIEW mv_category WITH NO DATA')
    status, detail = item(check(url), 'mv_category')
    assert status == postcheck.FAIL and 'not populated' in detail


def test_an_empty_view_only_warns(url):
    _q(url, 'DELETE FROM category')                  # mv_category is built from it
    _q(url, 'REFRESH MATERIALIZED VIEW mv_category')
    assert item(check(url), 'mv_category') == (postcheck.WARN, '0 rows')


def test_a_schema_version_that_differs_from_the_installed_ytac_fails(url):
    _q(url, "UPDATE config SET value = '26' WHERE id = 'version'")
    assert item(check(url), 'schema version')[0] == postcheck.FAIL


def test_a_missing_version_row_fails(url):
    _q(url, "DELETE FROM config WHERE id = 'version'")
    assert item(check(url), 'schema version') == (postcheck.FAIL, 'no version row in config')


def test_no_overdue_source_passes(url):
    _q(url, "UPDATE source SET sync_next = now() WHERE sync_next < now()")
    assert item(check(url), 'no source overdue by more than 2 days')[0] == postcheck.PASS


def test_nothing_synced_recently_warns(url):
    _q(url, "UPDATE source SET sync_next = now() - interval '30 days' WHERE allow AND NOT deleted")
    assert item(check(url), 'sources synced in the last 24 h')[0] == postcheck.WARN


def test_never_synced_sources_are_counted_not_overdue(url):
    _q(url, "UPDATE source SET sync_next = NULL WHERE allow AND NOT deleted")
    rep = check(url)
    assert '2 never synced' in item(rep, 'sources due now')[1]
    assert item(rep, 'no source overdue by more than 2 days')[0] == postcheck.PASS


@pytest.mark.parametrize('expect, level', [(True, postcheck.WARN), (False, postcheck.INFO)])
def test_no_upload_attempts_warn_only_where_uploads_are_expected(url, expect, level):
    _q(url, 'DELETE FROM upload_attempt')
    assert item(check(url, expect_uploads=expect), 'upload_attempt in the last 24 h')[0] == level


def test_a_deleted_source_that_is_still_enabled_warns(url):
    _q(url, 'UPDATE source SET allow = true WHERE deleted')
    assert item(check(url), 'deleted sources still enabled')[0] == postcheck.WARN


def test_the_script_cannot_write_even_with_a_read_write_role(url):
    conn = postcheck.connect(url)
    try:
        with pytest.raises(Exception, match='read-only'):
            with conn.cursor() as cur:
                cur.execute("INSERT INTO config (id, value) VALUES ('x', 'y')")
    finally:
        conn.close()


def run_script(url, *flags):
    env = {k: v for k, v in os.environ.items() if k != 'YTAC_DATABASE_URL'}
    return subprocess.run([sys.executable, str(SCRIPT), '--no-systemd', '--db', url, *flags],
                          capture_output=True, text=True, env=env)


def test_the_script_exits_0_on_a_healthy_database_and_1_on_a_failure(url):
    done = run_script(url)
    assert done.returncode == 0, done.stdout + done.stderr
    assert 'postcheck passed' in done.stdout
    _q(url, 'DROP MATERIALIZED VIEW mv_video CASCADE')
    done = run_script(url)
    assert done.returncode == 1 and 'POSTCHECK FAILED' in done.stdout and '[FAIL] mv_video' in done.stdout
