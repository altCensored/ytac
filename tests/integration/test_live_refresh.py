"""videos.refresh with real yt-dlp into the test DB. YTAC_LIVE_TESTS=1 (and YTAC_TEST_DATABASE_URL)."""
from datetime import date

import pytest

from ytac import videos, ytdl
from ytac.db import Video

pytestmark = pytest.mark.live


def test_refresh_fills_an_empty_video(base):
    base.ytdl_video = ytdl.YoutubeDL(ytdl.ytdl_params('video'))
    video = Video(extractor_data='dQw4w9WgXcQ')
    base.session.add(video)
    base.session.flush()
    assert videos.refresh(base, video) == 'enriched'
    assert 'Never Gonna Give You Up' in video.title
    assert video.published == date(2009, 10, 25)
    assert video.duration > 200 and video.view_count > 1_000_000
