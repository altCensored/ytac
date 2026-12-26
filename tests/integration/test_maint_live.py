from datetime import timedelta
from unittest.mock import patch

import pytest

from ytac.db import Source, Video
from ytac.maint import live


def _item(status):
    return {
        'is_upcoming': {'snippet': {'liveBroadcastContent': 'upcoming'}, 'liveStreamingDetails': {}},
        'is_live': {'snippet': {'liveBroadcastContent': 'live'}, 'liveStreamingDetails': {}},
        'was_live': {'snippet': {}, 'liveStreamingDetails': {'actualEndTime': 'x'}},
        'post_live': {'snippet': {}, 'liveStreamingDetails': {'actualStartTime': 'x'}},
        'not_live': {'snippet': {}},
    }[status]


def _source(session, channel_id, *videos):
    source = Source(extractor_data=channel_id, url=f'https://www.youtube.com/channel/{channel_id}',
                    delta=timedelta(days=5))
    source.videos.extend(videos)
    session.add(source)
    session.flush()
    return source


def _run(base, api, **kw):
    """Run maint live with the Data API answering api ({video_id: status}); returns refreshed ids."""
    def batch(ids, key):
        return {i: _item(api[i]) for i in ids if i in api}
    with (
        patch.object(live.ytapi, 'video_batch', side_effect=batch) as m_batch,
        patch.object(live.videos, 'refresh') as m_refresh,
    ):
        live.run(base, **kw)
    return sorted(c.args[1].extractor_data for c in m_refresh.call_args_list), m_batch


@pytest.fixture
def api_base(base):
    base.yt_api_key = 'key'
    return base


class TestMaintLive:
    def test_updates_statuses_and_refreshes_ended_ones(self, api_base):
        s = api_base.session
        _source(s, 'UCaaaaaaaaaaaaaaaaaaaaaA',
                Video(extractor_data='ended000001', live_status='is_live'),
                Video(extractor_data='vod00000001', live_status='is_upcoming'),
                Video(extractor_data='still000001', live_status='is_upcoming'),
                Video(extractor_data='proc0000001', live_status='is_live'),
                Video(extractor_data='gone0000001', live_status='is_upcoming'),
                Video(extractor_data='normal00001', live_status=None),
                Video(extractor_data='deleted0001', live_status='is_live', deleted=True))
        refreshed, m_batch = _run(api_base, {
            'ended000001': 'was_live', 'vod00000001': 'not_live', 'still000001': 'is_upcoming',
            'proc0000001': 'post_live', 'normal00001': 'not_live', 'deleted0001': 'was_live',
        })
        status = {v.extractor_data: v.live_status for v in s.query(Video)}
        assert status['ended000001'] == 'was_live'
        assert status['vod00000001'] == 'not_live'
        assert status['still000001'] == 'is_upcoming'
        assert status['proc0000001'] == 'post_live'
        assert status['gone0000001'] == 'is_upcoming'  # missing from the API: left for maint deleted
        assert status['normal00001'] is None and status['deleted0001'] == 'is_live'  # not candidates
        assert refreshed == ['ended000001', 'vod00000001']

    def test_shard_and_limit(self, api_base):
        s = api_base.session
        _source(s, 'UCaaaaaaaaaaaaaaaaaaaaaA', Video(extractor_data='shardA00001', live_status='is_live'))
        _source(s, 'UCbbbbbbbbbbbbbbbbbbbbbQ', Video(extractor_data='shardQ00001', live_status='is_live'))
        refreshed, _ = _run(api_base, {'shardA00001': 'was_live', 'shardQ00001': 'was_live'}, shard='A')
        assert refreshed == ['shardA00001']
        refreshed, _ = _run(api_base, {'shardQ00001': 'was_live'}, limit=1)
        assert refreshed == ['shardQ00001']

    def test_url_limits_to_one_source(self, api_base):
        s = api_base.session
        _source(s, 'UCaaaaaaaaaaaaaaaaaaaaaA', Video(extractor_data='inside00001', live_status='is_live'))
        _source(s, 'UCbbbbbbbbbbbbbbbbbbbbbQ', Video(extractor_data='outside0001', live_status='is_live'))
        refreshed, _ = _run(api_base, {'inside00001': 'was_live', 'outside0001': 'was_live'},
                            url='https://www.youtube.com/channel/UCaaaaaaaaaaaaaaaaaaaaaA')
        assert refreshed == ['inside00001']

    def test_failed_batch_is_skipped(self, api_base):
        s = api_base.session
        _source(s, 'UCaaaaaaaaaaaaaaaaaaaaaA', *[
            Video(extractor_data=f'v{i:010d}', live_status='is_live') for i in range(60)])
        calls = []

        def batch(ids, key):
            calls.append(len(ids))
            if len(calls) == 1:
                raise OSError('quota exceeded')
            return {i: _item('was_live') for i in ids}
        with patch.object(live.ytapi, 'video_batch', side_effect=batch), \
                patch.object(live.videos, 'refresh') as m_refresh:
            live.run(api_base)
        assert calls == [50, 10]
        assert m_refresh.call_count == 10

    def test_no_api_key_does_nothing(self, base):
        base.yt_api_key = None
        with patch.object(live.ytapi, 'video_batch') as m_batch:
            live.run(base)
        m_batch.assert_not_called()
