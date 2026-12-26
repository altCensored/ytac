import os
from unittest.mock import MagicMock

import pytest

# config.py reads YTAC_* once at import, so a shell that sourced ytac.env (thresholds, proxies,
# YTAC_DATABASE_URL) would change test results. Clear them before anything imports it, except
# the YTAC_TEST_* ones that point the integration tests at their scratch databases. A live run
# (YTAC_LIVE_TESTS=1) talks to the real services and needs the real environment, so it clears
# nothing.
if os.environ.get('YTAC_LIVE_TESTS') != '1':
    for _name in [n for n in os.environ if n.startswith('YTAC_') and not n.startswith('YTAC_TEST_')]:
        del os.environ[_name]

from ytac.db import Video, Source


def pytest_sessionstart(session):
    """Stop before anything runs if the migrate suites and the other integration suites would share a
    database (see scratch.shared_database_reason)."""
    from tests.integration import scratch
    reason = scratch.shared_database_reason()
    if reason:
        pytest.exit(reason, returncode=1)


def pytest_collection_modifyitems(config, items):
    """live tests reach real services (read-only, a few requests, ~2 Data API quota units);
    they run only with YTAC_LIVE_TESTS=1."""
    if os.environ.get('YTAC_LIVE_TESTS') == '1':
        return
    skip = pytest.mark.skip(reason='live test: set YTAC_LIVE_TESTS=1 to run')
    for item in items:
        if 'live' in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _no_ydl_pause(monkeypatch):
    """videos.refresh pauses YTAC_YDL_RL..RH seconds before each fetch; not in tests."""
    from ytac import config
    monkeypatch.setattr(config, 'YDL_RL', 0)
    monkeypatch.setattr(config, 'YDL_RH', 0)


@pytest.fixture(autouse=True)
def _no_deleted_refresh(monkeypatch):
    """sources.mark_deleted and sources.add run ytac-archive (IA/AC refresh, channel image),
    installed on www; not in tests:
    sources finds no ytac-archive (only its own shutil name is replaced)."""
    from types import SimpleNamespace
    from ytac import sources
    monkeypatch.setattr(sources, 'shutil', SimpleNamespace(which=lambda name: None))


def make_video(**kwargs):
    v = MagicMock(spec=Video)
    v.id = kwargs.get('id', 1)
    v.extractor_key = kwargs.get('extractor_key', 'Youtube')
    v.extractor_data = kwargs.get('extractor_data', 'dQw4w9WgXcQ')
    v.title = kwargs.get('title', 'Test Video')
    v.description = kwargs.get('description', None)
    v.thumbnail_ytdlp = kwargs.get('thumbnail_ytdlp', None)
    v.tags = kwargs.get('tags', [])
    v.view_count = kwargs.get('view_count', 0)
    v.duration = kwargs.get('duration', 60)
    v.filesize_approx = kwargs.get('filesize_approx', None)
    v.published = kwargs.get('published', None)
    v.live_status = kwargs.get('live_status', None)
    v.deleted = kwargs.get('deleted', False)
    v.allow = kwargs.get('allow', True)
    v.ia_exists = kwargs.get('ia_exists', False)
    v.ac_exists = kwargs.get('ac_exists', False)
    return v


def make_source(**kwargs):
    s = MagicMock(spec=Source)
    s.id = kwargs.get('id', 1)
    s.extractor_key = kwargs.get('extractor_key', 'YoutubeTab')
    s.extractor_data = kwargs.get('extractor_data', 'UCxxxxxxxxxxxxxxxxxxxxxx')
    s.url = kwargs.get('url', 'https://www.youtube.com/channel/UCxxxxxxxxxxxxxxxxxxxxxx')
    s.title = kwargs.get('title', 'Test Channel')
    s.allow = kwargs.get('allow', True)
    s.archive_full = kwargs.get('archive_full', False)
    s.archive_part = kwargs.get('archive_part', False)
    s.archive_latest = kwargs.get('archive_latest', False)
    return s


def make_base(**kwargs):
    base = MagicMock()
    base.live_check_days = kwargs.get('live_check_days', 3)
    return base
