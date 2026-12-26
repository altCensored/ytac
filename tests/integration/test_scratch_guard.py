"""The guards that keep the integration tests off a database holding real data (see scratch.py).

Needs YTAC_TEST_MIGRATE_URL, a scratch ytac DB with "test" in its name. The tests create small
tables and a view in it and remove them again by name, so they don't depend on the wipe they check.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

psycopg2 = pytest.importorskip('psycopg2')

from tests.integration import scratch

ROOT = Path(__file__).resolve().parent.parent.parent
OURS = ('video', 'source', 'entity')


def _run(url, sql):
    conn = psycopg2.connect(url)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


def _clean(url):
    _run(url, 'DROP VIEW IF EXISTS probe_view; ' + ' '.join(f'DROP TABLE IF EXISTS {t} CASCADE;' for t in OURS))


@pytest.fixture
def url():
    db_url = scratch.url('YTAC_TEST_MIGRATE_URL')
    name = scratch.dbname(db_url)
    if 'test' not in name:
        pytest.exit(f'refusing to run: database {name!r} has no "test" in its name', returncode=1)
    scratch.wipe(db_url)
    yield db_url
    _clean(db_url)


def _table(url, name, rows):
    _run(url, f'CREATE TABLE {name} (id integer PRIMARY KEY); '
              f'INSERT INTO {name} SELECT g FROM generate_series(1, {rows}) g')


# --- wipe ---

@pytest.mark.parametrize('table', OURS)
def test_wipe_refuses_a_database_with_a_lot_of_data_and_drops_nothing(url, table):
    _table(url, table, scratch.MAX_SCRATCH_ROWS + 1)
    with pytest.raises(scratch.NotScratch, match=f'more than {scratch.MAX_SCRATCH_ROWS} rows in {table}'):
        scratch.wipe(url)
    assert _run(url, f'SELECT count(*) FROM {table}') == [(scratch.MAX_SCRATCH_ROWS + 1,)]


def test_wipe_drops_what_a_scratch_database_holds(url):
    _table(url, 'video', scratch.MAX_SCRATCH_ROWS)           # the most the sample data may hold
    _table(url, 'source', 5)
    scratch.wipe(url)
    assert _run(url, "SELECT to_regclass('public.video'), to_regclass('public.source')") == [(None, None)]


# --- in_use (the db_engine fixture's check) ---

@pytest.fixture
def conn(url):
    engine = create_engine(make_url(url).set(drivername='postgresql+psycopg'))
    with engine.connect() as connection:
        yield connection
    engine.dispose()


def test_an_empty_database_is_not_in_use(conn):
    assert scratch.in_use(conn) is None


def test_tables_without_rows_are_not_in_use(url, conn):
    _table(url, 'video', 0)
    _table(url, 'source', 0)
    assert scratch.in_use(conn) is None


@pytest.mark.parametrize('table', ['source', 'video'])
def test_a_row_in_source_or_video_is_in_use(url, conn, table):
    _table(url, table, 1)
    assert f'table {table} has rows' in scratch.in_use(conn)


def test_a_view_means_an_imported_database(url, conn):
    _run(url, 'CREATE VIEW probe_view AS SELECT 1 AS x')
    assert 'view' in scratch.in_use(conn)


# --- the shared fixture refuses before it creates or drops anything ---

def _url_with_name(url):
    """The fixture reads the database name from the URL itself, so a service-only URL needs it added."""
    if make_url(url).database:
        return url
    return f'postgresql:///{scratch.dbname(url)}?service={url.split("service=")[1].split("&")[0]}'


def test_integration_tests_refuse_a_database_that_looks_imported(url):
    _run(url, 'CREATE VIEW probe_view AS SELECT 1 AS x')
    # the child gets only DATABASE_URL: with MIGRATE_URL inherited too it would stop at the shared-database
    # check (tests/conftest.py) before reaching the refusal under test
    env = {k: v for k, v in os.environ.items() if k != 'YTAC_TEST_MIGRATE_URL'}
    env['YTAC_TEST_DATABASE_URL'] = _url_with_name(url)
    done = subprocess.run([sys.executable, '-m', 'pytest', 'tests/integration/test_sources.py', '-q', '-x',
                           '-p', 'no:cacheprovider'], cwd=ROOT, env=env, capture_output=True, text=True)
    assert done.returncode == 1, done.stdout + done.stderr
    assert 'looks like real data' in done.stdout + done.stderr
    # nothing was created or dropped: the view is there and the ytac tables are not
    assert _run(url, "SELECT to_regclass('public.probe_view'), to_regclass('public.source')") == [('probe_view', None)]
