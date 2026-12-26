import urllib.error
from datetime import date
from unittest.mock import patch

from ytac.db import Video
from ytac.maint import dates


def _item(day):
    return {'snippet': {'publishedAt': f'{day}T23:30:00Z'}}


def test_fills_only_undated_live_videos(base):
    base.yt_api_key = 'key'
    s = base.session
    s.add_all([
        Video(extractor_data='undated0001'),
        Video(extractor_data='gone0000001'),
        Video(extractor_data='dated000001', published=date(2020, 1, 1)),
        Video(extractor_data='deleted0001', deleted=True),
    ])
    s.flush()
    api = {i: _item('2021-03-04') for i in ('undated0001', 'dated000001', 'deleted0001')}
    with patch.object(dates.ytapi, 'video_batch', return_value=api):
        dates.run(base)
    s.expire_all()
    got = {v.extractor_data: v.published for v in s.query(Video)}
    assert got == {'undated0001': date(2021, 3, 4), 'gone0000001': None,
                   'dated000001': date(2020, 1, 1), 'deleted0001': None}


def test_refused_request_stops_the_run(base):
    base.yt_api_key = 'key'
    base.session.add_all([Video(extractor_data=f'v{i:010d}') for i in range(60)])
    base.session.flush()
    refused = urllib.error.HTTPError('u', 403, 'quotaExceeded', None, None)
    with patch.object(dates.ytapi, 'video_batch', side_effect=refused) as api:
        dates.run(base)
    assert api.call_count == 1
