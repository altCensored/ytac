"""import_from_altcen.py and scripts/parity.py against real PostgreSQL.

Needs two scratch databases, both with "test" in the name:
  YTAC_TEST_IMPORT_OLD_URL  holds the altcen tables (altcen_schema.sql), refilled with sample rows
  YTAC_TEST_IMPORT_NEW_URL  the ytac DB the import writes to
e.g. postgresql:///?service=NAME for a scratch DB (the URLs may name a libpq service, so no password
is in the environment; ytac_yt_test is empty, ytac_ac_test holds fixtures this test would drop). Before each use, every
table, view and sequence the connecting role owns in these two databases is dropped.

The sample data holds the cases that matter at cutover: yt-syncac's year-1 `next`, a deleted
source, a video stored twice (the IA row old, the newer one not), NULL exists_ia, links to the
dropped duplicate, and the webapp and IA tables.
"""
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip('psycopg2')  # import_from_altcen needs ytac[import]

from sqlalchemy.engine import make_url

from ytac import sync
from ytac.base import YtacBase

from tests.integration import scratch

ROOT = Path(__file__).resolve().parent.parent.parent
SCHEMA = Path(__file__).with_name('altcen_schema.sql')

DUP = '9jzs7y_MIJs'


@pytest.fixture(scope='module')
def urls():
    old, new = scratch.url('YTAC_TEST_IMPORT_OLD_URL'), scratch.url('YTAC_TEST_IMPORT_NEW_URL')
    names = (scratch.dbname(old), scratch.dbname(new))
    for name in names:
        # the databases are wiped, so refuse anything that doesn't look like a throwaway one
        if 'test' not in name:
            pytest.exit(f'refusing to run: database {name!r} has no "test" in its name', returncode=1)
    if names[0] == names[1]:
        pytest.exit('refusing to run: the old and new databases are the same', returncode=1)
    return old, new


def _seed(url):
    scratch.wipe(url)
    conn = psycopg2.connect(url)
    with conn.cursor() as cur:
        cur.execute(SCHEMA.read_text())

        def entity(id, type, key, data, **kw):
            cols = dict(id=id, type=type, extractor_key=key, extractor_data=data, allow=True)
            cols.update(kw)
            cur.execute(f'INSERT INTO entity ({", ".join(cols)}) VALUES ({", ".join(["%s"] * len(cols))})',
                        list(cols.values()))

        def source(id, ytc_id, **kw):
            entity(id, 'source', 'Youtube', ytc_id)
            cols = dict(id=id, next=datetime(2026, 11, 3, 6, 30), delta='5 days',
                        url=f'https://www.youtube.com/channel/{ytc_id}', extractor_match='x',
                        ytc_id=ytc_id, ytc_title=f'channel {ytc_id}')
            cols.update(kw)
            cur.execute(f'INSERT INTO source ({", ".join(cols)}) VALUES ({", ".join(["%s"] * len(cols))})',
                        list(cols.values()))

        def video(id, data, key='Youtube', **kw):
            entity(id, 'video', key, data, **kw)
            cur.execute('INSERT INTO video (id) VALUES (%s)', (id,))

        # yt-syncac's year-1 "sync now", a schedule to keep, and a channel deleted earlier
        source(101, 'UCaaaaaaaaaaaaaaaaaaaaaa', next=datetime(1, 1, 1), ytc_archive=True)
        source(102, 'UCbbbbbbbbbbbbbbbbbbbbbb', ytc_partarchive=True)
        source(103, 'UCcccccccccccccccccccccc', ytc_deleted=True, ytc_deleteddate=date(2026, 5, 1),
               next=datetime(1, 1, 1))

        # DUP is stored twice, under two extractor keys (altcen's unique key includes it): 201 is old
        # and on IA, 204 is the newer row and is not
        video(201, DUP, key='YoutubeOld', title='old row', exists_ia=True, uploaderother_ia=True,
              prev=datetime(2026, 7, 1, 12))
        video(204, DUP, title='new row', prev=datetime(2026, 9, 1, 12))
        # exists_ia NULL, tags to convert
        video(202, 'aaaaaaaaaaa', title='never checked', tags='music, live',
              prev=datetime(2026, 8, 1, 10), yt_views=10)
        video(203, 'bbbbbbbbbbb', title='gone', yt_deleted=True, yt_deleted_date=datetime(2026, 5, 2),
              yt_error_message='Video unavailable')
        video(205, 'ccccccccccc', title='on AC', exists_ac=True, thumbnail_ac='ccccccccccc.webp',
              ac_views=7)

        for pair in [(101, 201), (101, 202), (102, 201), (102, 204), (102, 205), (103, 203)]:
            cur.execute('INSERT INTO content (source_id, video_id) VALUES (%s, %s)', pair)

        cur.execute("INSERT INTO category (cat_id, cat_name, cat_image) VALUES (1, 'Music', 'music.png')")
        cur.execute("INSERT INTO language (lang_id, lang_name, lang_image, lang_tagstring, lang_code, lang_image_css) "
                    "VALUES (1, 'English', 'en.png', 'en', 'en', 'flag-en')")
        cur.execute("INSERT INTO translation (varname, en, de) VALUES ('hello', 'Hello', 'Hallo')")
        cur.execute('INSERT INTO counter (hash) VALUES (12345)')
        cur.execute("INSERT INTO crypto (id, name, tag, address) VALUES (1, 'Bitcoin', 'BTC', 'bc1fake')")
        cur.execute("INSERT INTO find_text (term) VALUES ('some term')")
        cur.execute("INSERT INTO email_list (id, email, username, email_source) "
                    "VALUES (3, 'list@example.invalid', 'listed', 'import')")
        cur.execute("INSERT INTO altcen_user (id, email, username) VALUES (7, 'user@example.invalid', 'someone')")
        cur.execute("INSERT INTO playlist (id, hashid, user_id, title, videos) "
                    "VALUES (9, 'abc123', 7, 'my list', ARRAY['aaaaaaaaaaa'])")
        cur.execute("INSERT INTO ia_user_new (id, \"user\", s3_access, s3_secret, name, disable) "
                    "VALUES (2, 'ia@example.invalid', 'FAKE_ACCESS', 'FAKE_SECRET', 'ia name', false)")
        cur.execute("INSERT INTO upload_attempt (id, extractor_id, destination, outcome, job, started_at, finished_at) "
                    "VALUES (50, 'aaaaaaaaaaa', 'ia', 'ok', 'upload', '2026-10-01 10:00', '2026-10-01 10:05'), "
                    "(51, 'bbbbbbbbbbb', 'yt', 'yt_fail', 'sync_video', '2026-10-02 10:00', '2026-10-02 10:00')")
        cur.execute("INSERT INTO ia_upload_log (id, date, extractor_id, log_code) "
                    "VALUES (80, '2026-09-01 10:00', 'aaaaaaaaaaa', 'ok')")
    conn.commit()
    conn.close()


def _fresh_new(url):
    """An empty ytac-schema DB, as `ytac init` leaves it."""
    scratch.wipe(url)
    base = YtacBase(make_url(url).set(drivername='postgresql+psycopg'))
    sync.init(base)
    base.engine.dispose()


def _import(old, new, *flags):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.run([sys.executable, '-I', str(ROOT / 'import_from_altcen.py'), old, new, *flags],
                          capture_output=True, text=True, env=env, cwd=ROOT)


def _parity(old, new, *flags):
    return subprocess.run([sys.executable, '-I', str(ROOT / 'scripts' / 'parity.py'), '--no-views', *flags],
                          capture_output=True, text=True, cwd=ROOT,
                          env=dict(os.environ, OLD_DATABASE_URL=old, NEW_DATABASE_URL=new))


def _q(url, sql, *params):
    conn = psycopg2.connect(url, options='-c timezone=UTC')
    try:
        with conn, conn.cursor() as cur:    # `with conn` commits
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


@pytest.fixture(scope='module')
def old(urls):
    _seed(urls[0])
    return urls[0]


@pytest.fixture
def new(urls, old):
    _fresh_new(urls[1])
    return urls[1]


@pytest.fixture(scope='module')
def imported(urls, old):
    """One full import, for the tests that only read the result. They come first in this file:
    the tests below with the `new` fixture wipe the same database."""
    _fresh_new(urls[1])
    done = _import(old, urls[1], '--reset')
    assert done.returncode == 0, done.stdout + done.stderr
    return urls[1]


def test_sources_keep_their_schedule(imported):
    rows = {r[0]: r[1:] for r in _q(imported, 'SELECT id, extractor_data, sync_next, deleted, '
                                              'maint_ia_last, maint_ac_last FROM source')}
    assert set(rows) == {101, 102, 103}
    assert rows[101][1] is None                               # year-1 sentinel: sync now
    assert rows[102][1] == datetime(2026, 11, 3, 6, 30, tzinfo=timezone.utc)
    today = datetime.now(timezone.utc).date()
    assert rows[103][3:] == (today, today)                    # deleted before the import
    assert rows[101][3:] == (None, None)
    assert rows[101][0] == 'UCaaaaaaaaaaaaaaaaaaaaaa'


def test_duplicate_video_is_merged_into_the_newest_row(imported):
    rows = _q(imported, 'SELECT id, title, ia_exists, ia_uploadother FROM video WHERE extractor_data = %s', DUP)
    assert rows == [(204, 'new row', True, True)]
    assert _q(imported, 'SELECT count(*) FROM video') == [(4,)]


def test_links_follow_the_merged_video(imported):
    assert set(_q(imported, 'SELECT source_id, video_id FROM content')) == {
        (101, 204), (101, 202), (102, 204), (102, 205), (103, 203)}


def test_video_fields_are_converted(imported):
    rows = {r[0]: r[1:] for r in _q(imported, 'SELECT id, ia_exists, maint_yt_last, tags::text, deleted, '
                                              'deleted_date, deleted_reason, ac_exists, thumbnail_ac, '
                                              'view_count_ac FROM video')}
    assert rows[202][0] is False                              # NULL exists_ia becomes False
    assert rows[202][1] == date(2026, 8, 1)                   # prev -> maint_yt_last
    assert '"music"' in rows[202][2] and '"live"' in rows[202][2]
    assert rows[203][3:6] == (True, date(2026, 5, 2), 'Video unavailable')
    assert rows[205][6:] == (True, 'ccccccccccc.webp', 7)


def test_webapp_tables_are_copied(imported):
    for table, expected in [('category', 1), ('language', 1), ('translation', 1), ('counter', 1),
                            ('crypto', 1), ('find_text', 1), ('email_list', 1), ('altcen_user', 1),
                            ('playlist', 1)]:
        assert _q(imported, f'SELECT count(*) FROM {table}') == [(expected,)], table
    assert _q(imported, 'SELECT username FROM altcen_user') == [('someone',)]
    assert _q(imported, 'SELECT user_id, hashid FROM playlist') == [(7, 'abc123')]


def test_ia_tables_are_copied(imported):
    assert _q(imported, 'SELECT "user", s3_access, success FROM ia_user') == [('ia@example.invalid', 'FAKE_ACCESS', 0)]
    assert _q(imported, 'SELECT id, outcome FROM upload_attempt ORDER BY id') == [(50, 'ok'), (51, 'yt_fail')]
    assert _q(imported, 'SELECT id, log_code FROM ia_upload_log') == [(80, 'ok')]


def test_sequences_continue_after_the_copied_ids(imported):
    # a new row must not collide with the copied ids
    assert _q(imported, "SELECT nextval('source_id_seq')") == [(104,)]
    assert _q(imported, "SELECT nextval('video_id_seq')") == [(206,)]
    assert _q(imported, "SELECT nextval('upload_attempt_id_seq')") == [(52,)]
    assert _q(imported, "SELECT nextval('altcen_user_id_seq')") == [(8,)]


def test_skip_ia_tables_leaves_ia_keys_behind(urls, old, new):
    done = _import(old, new, '--reset', '--skip-ia-tables')
    assert done.returncode == 0, done.stdout + done.stderr
    assert _q(new, "SELECT to_regclass('public.ia_user')") == [(None,)]
    assert _q(new, 'SELECT count(*) FROM upload_attempt') == [(0,)]
    assert _q(new, 'SELECT count(*) FROM video') == [(4,)]


def test_limit_imports_one_source_and_its_videos(urls, old, new):
    done = _import(old, new, '--reset', '--limit=1', '--skip-ia-tables')
    assert done.returncode == 0, done.stdout + done.stderr
    assert _q(new, 'SELECT id FROM source') == [(101,)]
    assert _q(new, 'SELECT id FROM video ORDER BY id') == [(202,), (204,)]
    assert set(_q(new, 'SELECT source_id, video_id FROM content')) == {(101, 204), (101, 202)}


def test_reset_makes_a_rerun_identical(urls, old, new):
    for _ in range(2):
        done = _import(old, new, '--reset')
        assert done.returncode == 0, done.stdout + done.stderr
        assert _q(new, 'SELECT count(*) FROM source') == [(3,)]
        assert _q(new, 'SELECT count(*) FROM video') == [(4,)]
        assert _q(new, 'SELECT count(*) FROM upload_attempt') == [(2,)]


def test_a_rerun_without_reset_fails_and_changes_nothing(urls, old, new):
    assert _import(old, new, '--reset').returncode == 0
    again = _import(old, new)
    assert again.returncode != 0
    assert _q(new, 'SELECT count(*) FROM video') == [(4,)]


def test_parity_passes_on_a_clean_import(urls, old, new):
    assert _import(old, new, '--reset').returncode == 0
    done = _parity(old, new)
    assert done.returncode == 0, done.stdout + done.stderr
    assert '[FAIL]' not in done.stdout
    for key in ('playlist.user_id -> altcen_user', 'content.source_id -> source', 'content.video_id -> video'):
        assert f'[PASS] {key}' in done.stdout, done.stdout       # the delete rules were compared, and match


def test_parity_passes_on_a_skip_ia_import(urls, old, new):
    assert _import(old, new, '--reset', '--skip-ia-tables').returncode == 0
    done = _parity(old, new, '--skip-ia')
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize('what, sql', [
    ('a video title', "UPDATE video SET title = 'changed' WHERE id = 202"),
    ('a video flag', 'UPDATE video SET ia_exists = true WHERE id = 202'),
    ('a lost link', 'DELETE FROM content WHERE source_id = 103'),
    ('a source schedule', "UPDATE source SET sync_next = now() WHERE id = 102"),
    ('a lost source', 'DELETE FROM source WHERE id = 101'),
    ('a changed user', "UPDATE altcen_user SET username = 'other'"),
    ('a lost upload log row', 'DELETE FROM upload_attempt WHERE id = 51'),
    ('a changed IA key', "UPDATE ia_user SET s3_secret = 'other'"),
    ('a lost delete rule', 'ALTER TABLE playlist DROP CONSTRAINT playlist_user_id_fkey; '
                           'ALTER TABLE playlist ADD CONSTRAINT playlist_user_id_fkey '
                           'FOREIGN KEY (user_id) REFERENCES altcen_user (id)'),
])
def test_parity_catches_a_corrupted_copy(urls, old, new, what, sql):
    assert _import(old, new, '--reset').returncode == 0
    _q(new, sql)
    done = _parity(old, new)
    assert done.returncode == 1, f'parity missed {what}:\n{done.stdout}{done.stderr}'
    assert '[FAIL]' in done.stdout
