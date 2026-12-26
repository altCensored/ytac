from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

from ytac import videos
from ytac.db import Video


def _info(**kw):
    info = {'title': 't', 'description': 'd', 'channel': 'Some Channel', 'uploader': 'Some Channel',
            'upload_date': '20240102', 'view_count': 5, 'duration': 60, 'live_status': 'not_live'}
    info.update(kw)
    return info


def test_no_channel_and_no_uploader_sets_limited():
    # yt-syncac's yt_limited; mv_video shows archived videos that are deleted or limited
    v = Video(extractor_data='aaaaaaaaaaa', limited=False)
    videos._apply_video_metadata(v, _info(channel=None, uploader=None))
    assert v.limited is True


def test_limited_is_never_cleared():
    v = Video(extractor_data='aaaaaaaaaaa', limited=True)
    videos._apply_video_metadata(v, _info())
    assert v.limited is True


def test_a_channel_or_uploader_keeps_it_unlimited():
    v = Video(extractor_data='aaaaaaaaaaa', limited=False)
    videos._apply_video_metadata(v, _info(channel=None))
    assert v.limited is False


def test_successful_fetch_undeletes_and_dates_the_check():
    v = Video(extractor_data='aaaaaaaaaaa', deleted=True, deleted_date=date(2026, 1, 1),
              deleted_reason='Video unavailable')
    videos._apply_video_metadata(v, _info())
    assert (v.deleted, v.deleted_date, v.deleted_reason) == (False, None, None)
    assert v.maint_yt_last == datetime.now(timezone.utc).date()
    assert (v.title, v.published) == ('t', date(2024, 1, 2))


def test_new_video_takes_title_and_live_status_from_the_listing():
    base = MagicMock()
    base.ytdl.get_data_from_info.side_effect = lambda info: info['id']
    upcoming = videos._create_video(base, {'id': 'aaaaaaaaaaa', 'title': 'Soon', 'live_status': 'is_upcoming'})
    plain = videos._create_video(base, {'id': 'bbbbbbbbbbb', 'title': 'Plain'})
    assert (upcoming.title, upcoming.live_status) == ('Soon', 'is_upcoming')
    assert (plain.title, plain.live_status) == ('Plain', 'not_live')


def test_refresh_pauses_ydl_rl_to_rh_first(monkeypatch):
    monkeypatch.setattr(videos.config, 'YDL_RL', 2)
    monkeypatch.setattr(videos.config, 'YDL_RH', 5)
    base = MagicMock()
    base.ytdl_video.extract_info.return_value = None
    with patch.object(videos.time, 'sleep') as sleep:
        videos.refresh(base, MagicMock(extractor_data='aaaaaaaaaaa'))
    sleep.assert_called_once()
    assert 2 <= sleep.call_args.args[0] <= 5


def test_missing_description_is_stored_empty_not_null():
    # enrich queues description IS NULL; a fetched video must leave that queue
    for info in (_info(description=None), {k: v for k, v in _info().items() if k != 'description'}):
        v = Video(extractor_data='aaaaaaaaaaa')
        videos._apply_video_metadata(v, info)
        assert v.description == ''


def test_description_is_kept():
    v = Video(extractor_data='aaaaaaaaaaa')
    videos._apply_video_metadata(v, _info(description='text'))
    assert v.description == 'text'
