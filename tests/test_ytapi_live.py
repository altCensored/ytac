import pytest

from ytac import ytapi


@pytest.mark.parametrize('item, expected', [
    ({'snippet': {'liveBroadcastContent': 'upcoming'}, 'liveStreamingDetails': {}}, 'is_upcoming'),
    ({'snippet': {'liveBroadcastContent': 'live'}, 'liveStreamingDetails': {'actualStartTime': 'x'}}, 'is_live'),
    ({'snippet': {'liveBroadcastContent': 'none'}, 'liveStreamingDetails': {'actualEndTime': 'x'}}, 'was_live'),
    ({'snippet': {'liveBroadcastContent': 'none'}, 'liveStreamingDetails': {'actualStartTime': 'x'}}, 'post_live'),
    ({'snippet': {'liveBroadcastContent': 'none'}}, 'not_live'),
    ({}, 'not_live'),
])
def test_live_status(item, expected):
    # as yt-syncac's _map_live_status
    assert ytapi.live_status(item) == expected
