import os
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from ytac.db import Base

from tests.integration import scratch


@pytest.fixture(scope='session')
def db_engine():
    url = os.environ.get('YTAC_TEST_DATABASE_URL')
    if not url:
        pytest.skip('YTAC_TEST_DATABASE_URL not set')
    # drop_all runs on teardown — refuse anything that doesn't look like a throwaway DB
    dbname = make_url(url).database or ''
    if 'test' not in dbname:
        pytest.exit(f'refusing to run integration tests: database {dbname!r} has no "test" in its name', returncode=1)
    engine = create_engine(url)
    # a name with "test" in it isn't enough: a DB holding an import must not get drop_all
    with engine.connect() as conn:
        reason = scratch.in_use(conn)
    if reason:
        engine.dispose()
        pytest.exit(f'refusing to run integration tests: database {dbname!r} looks like real data: {reason}. '
                    'Point YTAC_TEST_DATABASE_URL at an empty scratch database.', returncode=1)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def session(db_engine):
    conn = db_engine.connect()
    tx = conn.begin()
    Session = sessionmaker(bind=conn)
    s = Session()
    yield s
    s.close()
    tx.rollback()
    conn.close()


@pytest.fixture
def base(session):
    b = MagicMock()
    b.session = session
    b.maint_check_interval = timedelta(days=30)
    b.live_check_interval = timedelta(hours=4)
    b.live_upcoming_abandon = timedelta(days=14)
    b.live_active_slow_after = timedelta(days=7)
    b.live_active_abandon = timedelta(days=30)
    b.live_postlive_abandon = timedelta(days=3)
    b.yt_api_key = None
    return b
