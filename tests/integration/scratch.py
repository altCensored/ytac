"""Helpers for integration tests that fill a scratch database and wipe it again.

Both destructive paths (this module's wipe and the shared db_engine fixture's drop_all) first refuse
a database that looks like real data. A name containing "test" is not enough: orcl's
ytac_test_migration holds a full import (millions of videos, the mv_* views) that other sessions use
as a reference, and only the views' dependencies stopped drop_all from deleting it.
"""
import os

import pytest
from sqlalchemy import text

# Sample data in these tests is a handful of rows; an import of production is millions.
MAX_SCRATCH_ROWS = 1000
DATA_TABLES = ('video', 'source', 'entity')


class NotScratch(RuntimeError):
    """The database looks like real data, not a scratch one."""


def url(name):
    """The scratch database URL in the environment, or skip. May name a libpq service
    (postgresql:///?service=NAME), so no password is in the environment."""
    value = os.environ.get(name)
    if not value:
        pytest.skip(f'{name} not set')
    return value


def dbname(db_url):
    import psycopg2
    with psycopg2.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute('SELECT current_database()')
        return cur.fetchone()[0]


def _rows_up_to(execute, table, cap):
    """Rows in public.<table> counted up to cap + 1 (so it is cheap on a big table); 0 if absent."""
    if execute('SELECT to_regclass(:name)', name=f'public.{table}') is None:
        return 0
    return execute(f'SELECT count(*) FROM (SELECT 1 FROM public.{table} LIMIT {cap + 1}) t')


def too_big(execute):
    """A description if the database has more than MAX_SCRATCH_ROWS rows in a data table."""
    for table in DATA_TABLES:
        rows = _rows_up_to(execute, table, MAX_SCRATCH_ROWS)
        if rows > MAX_SCRATCH_ROWS:
            return f'more than {MAX_SCRATCH_ROWS} rows in {table}'
    return None


def in_use(conn):
    """Why the SQLAlchemy connection's database must not be the integration tests' (they run
    create_all and drop_all), or None. Views mean an imported database; rows in source or video mean
    data. A scratch database holds empty tables at most, because every test rolls back."""
    def execute(sql, **params):
        return conn.execute(text(sql), params).scalar()

    views = execute("""SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE n.nspname = 'public' AND c.relkind IN ('v', 'm')""")
    if views:
        return f'it has {views} view(s) in public (an imported database has the mv_* views)'
    for table in ('source', 'video'):
        if _rows_up_to(execute, table, 0):
            return f'table {table} has rows'
    return None


def wipe(db_url):
    """Drop what the connecting role owns in public. Not DROP OWNED, which would also revoke the
    role's CREATE on the schema. Raises NotScratch, dropping nothing, for a database with a lot of data."""
    import psycopg2
    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            def execute(sql, **params):
                cur.execute(sql.replace(':name', '%(name)s'), params)
                return cur.fetchone()[0]

            reason = too_big(execute)
            if reason:
                raise NotScratch(f'refusing to wipe: {reason}. It looks like real data, not a scratch database.')
            cur.execute("""
                SELECT c.relkind, c.relname FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND pg_get_userbyid(c.relowner) = current_user
                  AND c.relkind IN ('r', 'p', 'v', 'm')
            """)
            for kind, name in cur.fetchall():
                what = {'v': 'VIEW', 'm': 'MATERIALIZED VIEW'}.get(kind, 'TABLE')
                cur.execute(f'DROP {what} IF EXISTS public."{name}" CASCADE')
        conn.commit()
    finally:
        conn.close()


def identity(db_url):
    """(database, server address, server port) a URL connects to. Two URLs can differ as strings
    (a service name, a database parameter) and still name the same database."""
    import psycopg2
    with psycopg2.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute('SELECT current_database(), inet_server_addr()::text, inet_server_port()')
        return cur.fetchone()


def same_database(url_a, url_b, resolve=identity):
    """True if the two URLs are the same string or connect to the same database. A URL that cannot be
    resolved (psycopg2 missing, no connection) is not reported as shared: its own tests fail loudly."""
    if url_a == url_b:
        return True
    try:
        return resolve(url_a) == resolve(url_b)
    except Exception:
        return False


def shared_database_reason(env=os.environ, resolve=identity):
    """Why the run must stop, or None. The migrate suites (YTAC_TEST_MIGRATE_URL) drop and recreate
    tables, so they must never share a database with the others (YTAC_TEST_DATABASE_URL), whose session
    tables they would pull out from under them partway through the run."""
    migrate, shared = env.get('YTAC_TEST_MIGRATE_URL'), env.get('YTAC_TEST_DATABASE_URL')
    if migrate and shared and same_database(migrate, shared, resolve):
        return ('YTAC_TEST_MIGRATE_URL and YTAC_TEST_DATABASE_URL name the same database. The migrate and '
                'guard suites drop and recreate tables, which breaks every other integration test mid-run '
                '(58 failures on 2026-11-06). Run them separately, each with only its own variable set: '
                'scripts/test-all.sh does.')
    return None
