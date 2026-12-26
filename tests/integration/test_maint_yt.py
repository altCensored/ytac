from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import patch

import pytest

from ytac import sources
from ytac.db import Source, Video
from ytac.maint import yt


_video_number = count()


def _source(session, cid, **kw):
    s = Source(extractor_data=cid, url=f'https://www.youtube.com/channel/{cid}',
               delta=timedelta(days=5), **kw)
    s.videos.append(Video(extractor_data=f'{next(_video_number):011d}'))
    session.add(s)
    session.flush()
    return s


def _item():
    return {'snippet': {}, 'statistics': {'viewCount': '5'}}


def _patched(answers=None, batch=None):
    """channel_batch answering with batch, browse_status from answers, sleeps skipped."""
    return (
        patch.object(yt.ytapi, 'channel_batch', side_effect=batch),
        patch.object(sources.innertube, 'browse_status', side_effect=lambda cid: answers[cid]),
        patch.object(sources.time, 'sleep'),
    )


class TestCheckChannelsExist:
    def test_missing_channels_are_confirmed_before_deleting(self, base):
        base.yt_api_key = 'key'
        s = base.session
        live = _source(s, 'UClive0000000000000000000')
        gone = _source(s, 'UCgone0000000000000000000', allow=False)   # disabled: sync never checks it
        blip = _source(s, 'UCblip0000000000000000000', allow=False)   # missing from the API, InnerTube says live
        dead = _source(s, 'UCdead0000000000000000000', deleted=True)  # already deleted: not queried
        answers = {gone.extractor_data: ('gone', 'This channel was removed.'), blip.extractor_data: ('live', 'Blip')}
        asked = []

        def batch(ids, key):
            asked.extend(ids)
            return {i: _item() for i in ids if i == live.extractor_data}
        api, browse, sleep = _patched(answers, batch)
        with api, browse, sleep:
            yt.check_channels_exist(base)

        assert dead.extractor_data not in asked
        assert live.deleted is False
        assert (gone.deleted, gone.allow, gone.deleted_reason) == (True, False, 'This channel was removed.')
        assert all(v.deleted for v in gone.videos)
        assert blip.deleted is False

    def test_checks_channels_not_due_a_refresh_and_leaves_their_metadata(self, base):
        base.yt_api_key = 'key'
        today = datetime.now(timezone.utc).date()
        src = _source(base.session, 'UCrecent00000000000000000', maint_yt_last=today, view_count=1)
        api, browse, sleep = _patched({}, lambda ids, key: {i: _item() for i in ids})
        with api as channel_batch, browse, sleep:
            yt.check_channels_exist(base)
        channel_batch.assert_called_once()
        assert (src.view_count, src.maint_yt_last) == (1, today)

    def test_asks_in_batches_of_50(self, base):
        base.yt_api_key = 'key'
        for n in range(51):
            _source(base.session, f'UC{n:022d}')
        api, browse, sleep = _patched({}, lambda ids, key: {i: _item() for i in ids})
        with api as channel_batch, browse, sleep:
            yt.check_channels_exist(base)
        assert sorted(len(call.args[0]) for call in channel_batch.call_args_list) == [1, 50]

    def test_shard_limits_the_check(self, base):
        base.yt_api_key = 'key'
        _source(base.session, 'UCaaaaaaaaaaaaaaaaaaaaaaA')
        _source(base.session, 'UCaaaaaaaaaaaaaaaaaaaaaaQ')
        asked = []

        def batch(ids, key):
            asked.extend(ids)
            return {i: _item() for i in ids}
        api, browse, sleep = _patched({}, batch)
        with api, browse, sleep:
            yt.check_channels_exist(base, shard='A')
        assert asked == ['UCaaaaaaaaaaaaaaaaaaaaaaA']

    def test_no_key_does_nothing(self, base):
        base.yt_api_key = None
        _source(base.session, 'UCaaaaaaaaaaaaaaaaaaaaaaA')
        with patch.object(yt.ytapi, 'channel_batch') as channel_batch:
            yt.check_channels_exist(base)
        channel_batch.assert_not_called()

    def test_api_error_deletes_nothing_and_stops_the_run(self, base):
        base.yt_api_key = 'key'
        base.maint_check_interval = timedelta(days=30)
        src = _source(base.session, 'UCaaaaaaaaaaaaaaaaaaaaaaA')
        api, browse, sleep = _patched({}, OSError('quota'))
        with api, browse as browse_status, sleep, pytest.raises(OSError):
            yt.run(base)
        browse_status.assert_not_called()
        assert src.deleted is False
        assert src.maint_yt_last is None


class TestEnrichChannels:
    def test_missing_channel_is_stamped_not_deleted(self, base):
        base.yt_api_key = 'key'
        base.maint_check_interval = timedelta(days=30)
        live = _source(base.session, 'UClive0000000000000000000')
        absent = _source(base.session, 'UCabsent00000000000000000')
        api, browse, sleep = _patched({}, lambda ids, key: {live.extractor_data: _item()})
        with api, browse as browse_status, sleep:
            yt.enrich_channels(base)
        browse_status.assert_not_called()
        assert (live.deleted, live.view_count) == (False, 5)
        assert absent.deleted is False
        assert all(src.maint_yt_last is not None for src in (live, absent))
