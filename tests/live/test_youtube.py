"""Live checks of the outside services ytac relies on (read-only). YTAC_LIVE_TESTS=1 to run.

They catch a service changing under us: the Data API's video and channel answers, and
InnerTube's live/removed/missing answers that the deletion rule depends on.
"""
import os

import pytest

from ytac import config, innertube, ytapi

pytestmark = pytest.mark.live

VIDEO = 'dQw4w9WgXcQ'  # a long-lived, stable public video
CHANNEL = 'UCuAXFkgsw1L7xaCfnd5JJOw'  # its channel
REMOVED = 'UCGJkJ4Tn9aUp5ay-Rcwdt_g'  # terminated by YouTube (2026)
NOT_AVAILABLE = 'UCkBKczhvyTDI1WqCjJbaOTw'  # live, but InnerTube says "not available" (2026-10-29)
NO_CHANNEL = 'UC' + 'x' * 22  # well-formed, doesn't exist


@pytest.fixture(scope='module')
def api_key():
    key = config.YT_API_KEY or os.environ.get('GOOGLE_DEVELOPER_KEY')
    if not key:
        pytest.skip('no YTAC_YT_API_KEY (or GOOGLE_DEVELOPER_KEY)')
    return key


def test_video_live_status(api_key):
    items = ytapi.video_batch([VIDEO], api_key)
    assert ytapi.live_status(items[VIDEO]) == 'not_live'


def test_channel_batch_leaves_out_missing_channels(api_key):
    # maint yt treats a channel missing from this answer as possibly deleted
    items = ytapi.channel_batch([CHANNEL, NO_CHANNEL], api_key)
    assert CHANNEL in items and NO_CHANNEL not in items


def test_innertube_status():
    assert innertube.browse_status(CHANNEL) == ('live', 'Rick Astley')
    status, alert = innertube.browse_status(REMOVED)
    assert status == 'gone' and 'terminated' in alert
    assert innertube.browse_status(NO_CHANNEL) == ('gone', 'This channel does not exist.')
    # "not available" must never count as gone; skip if YouTube has fixed this channel since
    status, detail = innertube.browse_status(NOT_AVAILABLE)
    assert status != 'gone', detail
