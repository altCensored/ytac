"""migrate.py on PostgreSQL: a fresh DB, a re-run, and old databases moved up the chain.

Needs a scratch ytac DB with "test" in its name, YTAC_TEST_MIGRATE_URL (may be
postgresql:///?service=NAME). Every table the connecting role owns in it is dropped before each test.

The old databases are built from schema_snapshots/vNN.sql: the DDL of ytac/db.py at the git commit
that had SCHEMA_VERSION = NN. Snapshots exist for v13, v19 and v23 only. v24-v26's models lived in a
separate package, and below v13 the chain no longer runs: v12 -> v13 renames source.created_at, which
v10 -> v11 already renamed. Every ytac DB that exists today is v27 (v28 after its next `ytac init`) or fresh.
"""
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

psycopg2 = pytest.importorskip('psycopg2')

from ytac import keywords, migrate, sync
from ytac.base import YtacBase
from ytac.db import AltcenUser, Playlist, Video

from tests.integration import scratch

SNAPSHOTS = Path(__file__).with_name('schema_snapshots')
SOURCE_ID = 'UC' + 'a' * 22
SYNC_NEXT = datetime(2026, 11, 3, 6, 30, tzinfo=timezone.utc)


@pytest.fixture
def url():
    db_url = scratch.url('YTAC_TEST_MIGRATE_URL')
    name = scratch.dbname(db_url)
    if 'test' not in name:
        pytest.exit(f'refusing to run: database {name!r} has no "test" in its name', returncode=1)
    scratch.wipe(db_url)
    yield db_url
    scratch.wipe(db_url)


def _bases(url):
    """Open YtacBase objects, so a test can close them before the next wipe (an idle
    transaction holds a lock and the DROP TABLE would wait for it)."""
    opened = []

    def open_base():
        base = YtacBase(make_url(url).set(drivername='postgresql+psycopg'))
        opened.append(base)
        return base
    return open_base, opened


@pytest.fixture
def open_base(url):
    open_base, opened = _bases(url)
    yield open_base
    for base in opened:
        base.session.close()
        base.engine.dispose()


def _q(url, sql, *params):
    conn = psycopg2.connect(url, options='-c timezone=UTC')
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


def _version(url):
    return _q(url, "SELECT value FROM config WHERE id = 'version'")[0][0]


def _catalog(url):
    """Columns, indexes and constraints: what a migration may change."""
    return {
        'columns': set(_q(url, """SELECT table_name, column_name, data_type, is_nullable, column_default
                                  FROM information_schema.columns WHERE table_schema = 'public'""")),
        'indexes': set(_q(url, "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")),
        'constraints': set(_q(url, """SELECT conrelid::regclass::text, conname, contype FROM pg_constraint
                                      WHERE connamespace = 'public'::regnamespace""")),
    }


# --- a fresh database ---

def test_a_fresh_database_is_stamped_with_the_current_version(url, open_base):
    sync.init(open_base())
    assert _version(url) == str(migrate.SCHEMA_VERSION)


def test_a_second_init_changes_nothing(url, open_base):
    sync.init(open_base())
    before = _catalog(url)
    sync.init(open_base())                     # `ytac init` twice, as the smoke test does
    assert _catalog(url) == before
    assert _version(url) == str(migrate.SCHEMA_VERSION)


def test_the_upload_log_ddl_gives_the_tables_the_models_expect(url, open_base):
    """import_from_altcen.py and migration v27 create upload_attempt from UPLOAD_LOG_DDL, `ytac init`
    from db.UploadAttempt. They are one contract and must produce the same table."""
    sync.init(open_base())
    from_model = {k: {r for r in v if r[0] == 'upload_attempt'} for k, v in _catalog(url).items()}
    _q(url, 'DROP TABLE upload_attempt')
    conn = psycopg2.connect(url)
    with conn, conn.cursor() as cur:
        for stmt in migrate.UPLOAD_LOG_DDL:
            cur.execute(stmt)
    conn.close()
    from_ddl = {k: {r for r in v if r[0] == 'upload_attempt'} for k, v in _catalog(url).items()}

    def shape(rows):
        # constraint and index names, defaults (SERIAL's nextval) and index definitions may differ
        # in spelling; the columns, types and nullability must not
        return {(r[1], r[2], r[3]) for r in rows}
    assert shape(from_ddl['columns']) == shape(from_model['columns'])
    assert {r[1] for r in from_ddl['indexes']} == {r[1] for r in from_model['indexes']}


# --- v26 -> v27 ---

def test_v26_moves_to_v27_and_keeps_its_data(url, open_base):
    """v26 is today's schema without upload_attempt and with ytac's own redesigned ia_upload_log
    (migration v23, with a foreign key to video). The one step that mattered: DBs at v26 existed."""
    base = open_base()
    sync.init(base)
    with Session(base.engine) as session:
        video = Video(extractor_data='aaaaaaaaaaa', title='kept')
        session.add(video)
        session.commit()
        video_id = video.id
    _q(url, 'DROP TABLE upload_attempt')
    _q(url, """DROP TABLE IF EXISTS ia_upload_log;
               CREATE TABLE ia_upload_log (
                   id SERIAL PRIMARY KEY,
                   video_id INTEGER NOT NULL REFERENCES video(id) ON DELETE CASCADE,
                   extractor_id TEXT NOT NULL, started_at TIMESTAMPTZ NOT NULL, ended_at TIMESTAMPTZ NOT NULL,
                   dest TEXT NOT NULL, log_code TEXT, error_detail JSONB)""")
    _q(url, "INSERT INTO ia_upload_log (video_id, extractor_id, started_at, ended_at, dest) "
            "VALUES (%s, 'aaaaaaaaaaa', now(), now(), 'ia')", video_id)
    _q(url, "UPDATE config SET value = '26' WHERE id = 'version'")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)         # v26 -> v27 -> v28
    assert _q(url, 'SELECT title FROM video') == [('kept',)]
    assert _q(url, 'SELECT count(*) FROM upload_attempt') == [(0,)]
    archive = {r[0] for r in _q(url, "SELECT column_name FROM information_schema.columns "
                                     "WHERE table_name = 'ia_upload_log'")}
    assert 'video_id' not in archive and {'date', 'extractor_id', 'ip_add', 'log_full'} <= archive
    assert _q(url, 'SELECT count(*) FROM ia_upload_log') == [(0,)]     # the importer refills it
    before = _catalog(url)
    sync.init(open_base())
    assert _catalog(url) == before


# --- v27 -> v28 ---

def _delete_rule(url):
    """playlist.user_id's foreign key delete rule: 'a' no action, 'c' cascade."""
    return _q(url, """SELECT c.confdeltype::text FROM pg_constraint c
                      JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
                      WHERE c.contype = 'f' AND c.conrelid = 'playlist'::regclass AND a.attname = 'user_id'""")


def test_a_fresh_database_has_the_playlist_cascade(url, open_base):
    sync.init(open_base())
    assert _delete_rule(url) == [('c',)]


@pytest.mark.parametrize('constraint', ['playlist_user_id_fkey', 'some_other_name'])
def test_v27_moves_to_v28_and_playlists_cascade(url, open_base, constraint):
    """v27 had the foreign key without a delete rule (the import lost altcen's ON DELETE CASCADE), under
    whatever name; the step finds it by its column."""
    base = open_base()
    sync.init(base)
    with Session(base.engine) as session:
        user = AltcenUser(email='a@example.invalid', username='a')
        user.playlists.append(Playlist(hashid='kept'))
        session.add(user)
        session.commit()
    _q(url, f'ALTER TABLE playlist DROP CONSTRAINT playlist_user_id_fkey; '
            f'ALTER TABLE playlist ADD CONSTRAINT {constraint} FOREIGN KEY (user_id) REFERENCES altcen_user (id)')
    _q(url, "UPDATE config SET value = '27' WHERE id = 'version'")
    assert _delete_rule(url) == [('a',)]

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert _delete_rule(url) == [('c',)]
    assert _q(url, 'SELECT count(*) FROM playlist') == [(1,)]              # the data is kept
    before = _catalog(url)
    sync.init(open_base())
    assert _catalog(url) == before
    _q(url, 'DELETE FROM altcen_user')                                     # and the database now cascades
    assert _q(url, 'SELECT count(*) FROM playlist') == [(0,)]


# --- v28 -> v29 ---

TRGM = {'ix_video_title_trgm', 'ix_video_description_trgm', 'ix_video_tags_trgm'}


def _trgm_indexes(url):
    return {n for (n,) in _q(url, "SELECT indexname FROM pg_indexes WHERE tablename = 'video' "
                                  "AND indexdef LIKE '%%gin_trgm_ops%%'")}


def test_a_fresh_database_has_the_trigram_indexes(url, open_base):
    sync.init(open_base())
    assert _trgm_indexes(url) == TRGM


def test_v28_moves_to_v29_and_gets_the_trigram_indexes(url, open_base):
    sync.init(open_base())
    for name in TRGM:
        _q(url, f'DROP INDEX {name}')
    _q(url, "UPDATE config SET value = '28' WHERE id = 'version'")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)         # v28 -> v29 -> v30
    assert _trgm_indexes(url) == TRGM
    before = _catalog(url)
    sync.init(open_base())
    assert _catalog(url) == before


def test_v29_step_keeps_indexes_built_beforehand(url, open_base):
    """Production builds the indexes with CONCURRENTLY before upgrading; the step must leave them."""
    sync.init(open_base())
    before = _catalog(url)
    _q(url, "UPDATE config SET value = '28' WHERE id = 'version'")
    sync.init(open_base())
    assert _version(url) == str(migrate.SCHEMA_VERSION)         # v28 -> v29 -> v30
    assert _catalog(url) == before



def test_v29_step_does_not_wait_for_writers_when_the_indexes_exist(url, open_base):
    """CREATE INDEX IF NOT EXISTS takes a share lock on video before it checks the name: behind an open
    write it would wait, and every other write would queue behind it. With the indexes built beforehand
    the step must not touch that lock (it once did: www, 2026-11-25)."""
    sync.init(open_base())
    _q(url, "INSERT INTO video (extractor_data, allow, limited, deleted, ac_exists, ac_exists_mkv, ia_exists, "
            "ia_novideo, ia_restricted, ia_loggedin, ia_uploadother, ia_dark, found) "
            "VALUES ('wwwwwwwwww1', true, false, false, false, false, false, false, false, false, false, false, false)")
    _q(url, "UPDATE config SET value = '28' WHERE id = 'version'")
    writer = psycopg2.connect(url)
    try:
        with writer.cursor() as cur:
            cur.execute("UPDATE video SET title = 'open write' WHERE extractor_data = 'wwwwwwwwww1'")  # left open
        base = YtacBase(make_url(url).set(drivername='postgresql+psycopg')
                        .update_query_dict({'options': '-c lock_timeout=2000'}))
        try:
            sync.init(base)                    # raises LockNotAvailable if the step waits for the writer
        finally:
            base.session.close()
            base.engine.dispose()
    finally:
        writer.rollback()
        writer.close()
    assert _version(url) == str(migrate.SCHEMA_VERSION)         # v28 -> v29 -> v30

# --- the chain from real old schemas ---

def _seed(url, version):
    """One source, two videos and a link, written with the columns that exist in this version.
    Dates are noon UTC: v16 -> v17 casts timestamptz to date in the session's time zone, so a
    midnight value would land on the day before in a zone behind UTC."""
    conn = psycopg2.connect(url, options='-c timezone=UTC')
    with conn, conn.cursor() as cur:
        def insert(table, values):
            cur.execute("SELECT column_name, data_type FROM information_schema.columns "
                        "WHERE table_name = %s AND is_nullable = 'NO' AND column_default IS NULL", (table,))
            fill = {'boolean': False, 'interval': '5 days', 'integer': 0, 'bigint': 0,
                    'character varying': 'x', 'text': 'x'}
            row = {c: fill[t] for c, t in cur.fetchall()}
            cur.execute('SELECT column_name FROM information_schema.columns WHERE table_name = %s', (table,))
            have = {c for (c,) in cur.fetchall()}
            row.update({c: v for c, v in values.items() if c in have})
            cur.execute(f'INSERT INTO {table} ({", ".join(row)}) VALUES ({", ".join(["%s"] * len(row))}) RETURNING id',
                        list(row.values()))
            return cur.fetchone()[0]

        source = insert('source', dict(extractor_data=SOURCE_ID, url=f'https://www.youtube.com/channel/{SOURCE_ID}',
                                       title='a channel', next_sync=SYNC_NEXT, sync_next=SYNC_NEXT))
        gone = insert('video', dict(extractor_data='gggggggggg1', title='gone', unavailable_date='2026-05-02 12:00:00+00',
                                    unavailable_reason='Video unavailable', deleted_date='2026-05-02 12:00:00+00',
                                    deleted_reason='Video unavailable'))
        live = insert('video', dict(extractor_data='llllllllll2', title='alive'))
        for video in (gone, live):
            cur.execute('INSERT INTO content (source_id, video_id) VALUES (%s, %s)', (source, video))
        cur.execute("INSERT INTO config (id, value) VALUES ('version', %s)", (str(version),))
    conn.close()


@pytest.fixture(params=[13, 19, 23], ids=lambda v: f'from-v{v}')
def old_database(request, url):
    conn = psycopg2.connect(url)
    with conn, conn.cursor() as cur:
        cur.execute((SNAPSHOTS / f'v{request.param}.sql').read_text())
    conn.close()
    _seed(url, request.param)
    return url


def test_the_chain_applies_to_an_old_database_and_keeps_its_data(old_database, open_base):
    sync.init(open_base())
    url = old_database

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert _q(url, 'SELECT title FROM source') == [('a channel',)]
    assert _q(url, 'SELECT sync_next FROM source') == [(SYNC_NEXT,)]            # next_sync was renamed
    assert sorted(_q(url, 'SELECT title FROM video')) == [('alive',), ('gone',)]
    # unavailable_* became deleted_*, and the date lost its time of day on the way
    assert _q(url, "SELECT deleted_date, deleted_reason FROM video WHERE title = 'gone'") == [
        (date(2026, 5, 2), 'Video unavailable')]
    assert _q(url, 'SELECT count(*) FROM content') == [(2,)]
    assert _q(url, 'SELECT count(*) FROM upload_attempt') == [(0,)]
    columns = {c for (c,) in _q(url, "SELECT column_name FROM information_schema.columns "
                                     "WHERE table_name IN ('source', 'video')")}
    assert not {'next_sync', 'last_synced', 'sync_last', 'unavailable_date', 'available', 'live_since',
                'api_checked_at', 'maint_checked'} & columns


def test_rerunning_init_on_a_migrated_database_changes_nothing(old_database, open_base):
    sync.init(open_base())
    before = _catalog(old_database)
    sync.init(open_base())
    assert _catalog(old_database) == before


@pytest.mark.xfail(strict=True, reason=(
    'No migration drops source.extractor_key, source.extractor_match and video.extractor_key, which are '
    'NOT NULL and not in the models any more, so a database migrated from v23 or older cannot store a '
    'video the current code creates. Harmless today: every ytac DB is v27 or fresh. When a migration '
    'drops them this XPASSes (strict): remove the marker.'))
def test_a_migrated_database_accepts_a_video_from_the_current_models(url, open_base):
    conn = psycopg2.connect(url)
    with conn, conn.cursor() as cur:
        cur.execute((SNAPSHOTS / 'v23.sql').read_text())
    conn.close()
    _seed(url, 23)
    base = open_base()
    sync.init(base)
    with Session(base.engine) as session:
        session.add(Video(extractor_data='nnnnnnnnnn3'))
        session.commit()
        assert session.scalars(select(Video).where(Video.extractor_data == 'nnnnnnnnnn3')).one()


# --- v29 -> v30 ---

def test_v29_moves_to_v30_and_source_gets_hidden(url, open_base):
    sync.init(open_base())
    _q(url, 'ALTER TABLE source DROP COLUMN hidden')
    _q(url, "UPDATE config SET value = '29' WHERE id = 'version'")
    _q(url, "INSERT INTO source (extractor_data, url, delta, allow, deleted, archive_full, archive_part, archive_latest, "
            "archive_full_was, archive_part_was) VALUES ('UCold', 'u', '5 days', true, false, false, false, false, false, false)")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert _q(url, "SELECT hidden FROM source WHERE extractor_data = 'UCold'") == [(False,)]
    before = _catalog(url)
    sync.init(open_base())
    assert _catalog(url) == before


def test_v30_moves_to_v31_and_source_gets_emptied_date(url, open_base):
    sync.init(open_base())
    _q(url, 'ALTER TABLE source DROP COLUMN emptied_date')
    _q(url, "UPDATE config SET value = '30' WHERE id = 'version'")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert _q(url, "SELECT data_type, is_nullable FROM information_schema.columns "
                   "WHERE table_name = 'source' AND column_name = 'emptied_date'") == [('date', 'YES')]
    before = _catalog(url)
    sync.init(open_base())
    assert _catalog(url) == before


def test_v31_moves_to_v32_and_source_gets_alive_last(url, open_base):
    sync.init(open_base())
    _q(url, 'ALTER TABLE source DROP COLUMN alive_last')
    _q(url, "UPDATE config SET value = '31' WHERE id = 'version'")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert _q(url, "SELECT data_type, is_nullable FROM information_schema.columns "
                   "WHERE table_name = 'source' AND column_name = 'alive_last'") == [('date', 'YES')]
    before = _catalog(url)
    sync.init(open_base())
    assert _catalog(url) == before


def test_v32_moves_to_v33_and_source_gets_wayback_next(url, open_base):
    sync.init(open_base())
    _q(url, 'ALTER TABLE source DROP COLUMN wayback_next')
    _q(url, "UPDATE config SET value = '32' WHERE id = 'version'")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert _q(url, "SELECT data_type, is_nullable FROM information_schema.columns "
                   "WHERE table_name = 'source' AND column_name = 'wayback_next'") == [
        ('timestamp with time zone', 'YES')]


def test_v33_moves_to_v34_and_find_text_ignores_case(url, open_base):
    base = open_base()
    sync.init(base)
    fresh = _catalog(url)
    _q(url, 'DROP INDEX ux_find_text_lower')
    _q(url, "INSERT INTO find_text (term) VALUES ('Word'), ('word'), ('WORD'), ('Only')")
    _q(url, "UPDATE config SET value = '33' WHERE id = 'version'")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert sorted(_q(url, 'SELECT term FROM find_text')) == [('Only',), ('word',)]
    assert _catalog(url) == fresh
    assert not keywords.add(base, 'ONLY')
    assert keywords.remove(base, 'ONLY')
    assert keywords.add(base, 'Only')


def test_v34_moves_to_v35_and_find_text_gets_twitter(url, open_base):
    sync.init(open_base())
    fresh = _catalog(url)
    _q(url, 'ALTER TABLE find_text DROP COLUMN twitter')
    _q(url, "INSERT INTO find_text (term) VALUES ('word')")
    _q(url, "UPDATE config SET value = '34' WHERE id = 'version'")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert _q(url, 'SELECT term, twitter FROM find_text') == [('word', False)]
    assert _catalog(url) == fresh


def test_v38_moves_to_v39_and_upload_attempt_gets_uploaded_bytes(url, open_base):
    sync.init(open_base())
    _q(url, 'ALTER TABLE upload_attempt DROP COLUMN uploaded_bytes')
    _q(url, "UPDATE config SET value = '38' WHERE id = 'version'")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert _q(url, "SELECT data_type, is_nullable FROM information_schema.columns "
                   "WHERE table_name = 'upload_attempt' AND column_name = 'uploaded_bytes'") == [('bigint', 'YES')]
    before = _catalog(url)
    sync.init(open_base())
    assert _catalog(url) == before


def test_v37_moves_to_v38_and_source_gets_ac_mirrored(url, open_base):
    sync.init(open_base())
    _q(url, 'ALTER TABLE source DROP COLUMN ac_mirrored')
    _q(url, "UPDATE config SET value = '37' WHERE id = 'version'")

    sync.init(open_base())

    assert _version(url) == str(migrate.SCHEMA_VERSION)
    assert _q(url, "SELECT data_type, is_nullable FROM information_schema.columns "
                   "WHERE table_name = 'source' AND column_name = 'ac_mirrored'") == [('boolean', 'NO')]
    before = _catalog(url)
    sync.init(open_base())
    assert _catalog(url) == before
