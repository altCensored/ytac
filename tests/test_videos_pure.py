from datetime import date
from unittest.mock import MagicMock

from ytac import videos
from ytac.videos import _video_thumbnail, _apply_video_metadata
from tests.conftest import make_video


class TestVideoThumbnail:
    def _info(self, thumbnails, fallback=None):
        return {'thumbnails': thumbnails, 'thumbnail': fallback}

    def test_prefers_sddefault(self):
        info = self._info([
            {'url': 'https://i.ytimg.com/vi/abc/sddefault.jpg'},
            {'url': 'https://i.ytimg.com/vi/abc/hqdefault.jpg'},
        ])
        assert 'sddefault' in _video_thumbnail(info)

    def test_falls_back_to_hqdefault(self):
        info = self._info([
            {'url': 'https://i.ytimg.com/vi/abc/hqdefault.jpg'},
            {'url': 'https://i.ytimg.com/vi/abc/mqdefault.jpg'},
        ])
        assert 'hqdefault' in _video_thumbnail(info)

    def test_ignores_urls_with_query_string(self):
        info = self._info([
            {'url': 'https://i.ytimg.com/vi/abc/sddefault.jpg?sqp=foo'},
        ], fallback='https://i.ytimg.com/vi/abc/fallback.jpg')
        assert _video_thumbnail(info) == 'https://i.ytimg.com/vi/abc/fallback.jpg'

    def test_falls_back_to_thumbnail_field(self):
        info = self._info([], fallback='https://example.com/thumb.jpg')
        assert _video_thumbnail(info) == 'https://example.com/thumb.jpg'

    def test_returns_none_when_nothing(self):
        assert _video_thumbnail({'thumbnails': [], 'thumbnail': None}) is None


class TestApplyVideoMetadata:
    def test_sets_title_and_description(self):
        video = make_video()
        _apply_video_metadata(video, {'title': 'My Video', 'description': 'Desc',
                                       'thumbnails': [], 'tags': [], 'categories': [],
                                       'live_status': None})
        assert video.title == 'My Video'
        assert video.description == 'Desc'

    def test_parses_upload_date(self):
        video = make_video()
        _apply_video_metadata(video, {'upload_date': '20240115', 'thumbnails': [],
                                       'tags': [], 'categories': [], 'live_status': None})
        assert video.published == date(2024, 1, 15)

    def test_empty_tags_becomes_empty_list(self):
        video = make_video()
        _apply_video_metadata(video, {'tags': None, 'thumbnails': [], 'categories': [], 'live_status': None})
        assert video.tags == []

    def test_first_category_picked(self):
        video = make_video()
        _apply_video_metadata(video, {'categories': ['News', 'Politics'], 'thumbnails': [],
                                       'tags': [], 'live_status': None})
        assert video.category == 'News'

    def test_sets_live_status(self):
        video = make_video()
        _apply_video_metadata(video, {'live_status': 'is_live', 'thumbnails': [],
                                       'tags': [], 'categories': []})
        assert video.live_status == 'is_live'


class TestEnrichErrors:
    """enrich: every YouTube failure is classified, applied and logged (as yt-syncac sync_video)."""

    def _run(self, message, **video_kw):
        import yt_dlp
        from ytac import db
        from ytac.videos import enrich
        from tests.conftest import make_base
        video = make_video(description=None, deleted=False, **video_kw)
        video.added_date = video_kw.get('added_date')
        video.deleted_reason = None
        source = MagicMock(videos=[video], check_live_last=date.today())
        base = make_base()
        base.ytdl_video.extract_info.side_effect = yt_dlp.DownloadError(message)
        enrich(base, source)
        rows = [c.args[0] for c in base.session.add.call_args_list if isinstance(c.args[0], db.UploadAttempt)]
        return video, rows

    def test_removed_is_deleted_and_logged(self):
        video, [row] = self._run('ERROR: [youtube] x: This video has been removed by the uploader')
        assert video.deleted is True
        assert video.deleted_reason == 'This video has been removed by the uploader'
        assert (row.destination, row.outcome, row.error_code, row.job) == ('yt', 'yt_fail', 'YTDeleted', 'sync_video')
        assert row.started_at.tzinfo is not None

    def test_age_restricted_is_not_deleted_but_logged(self):
        video, [row] = self._run('ERROR: [youtube] x: Sign in to confirm your age')
        assert video.deleted is False
        assert row.error_code == 'YTAgeRestricted'

    def test_geo_blocked_is_deleted(self):
        video, [row] = self._run('ERROR: [youtube] x: not made this video available in your country')
        assert video.deleted is True

    def test_recent_live_event_is_upcoming_not_deleted(self):
        video, [row] = self._run('ERROR: [youtube] x: This live event will begin in 2 days.', added_date=date.today())
        assert (video.live_status, video.deleted) == ('is_upcoming', False)
        assert row.error_code == 'YTLiveEvent'

    def test_live_event_added_31_days_ago_is_deleted(self):
        from datetime import timedelta
        video, _ = self._run('ERROR: [youtube] x: Premieres in 2 days', added_date=date.today() - timedelta(days=31))
        assert video.deleted is True

    def test_transient_error_logged_video_unchanged(self):
        video, [row] = self._run('ERROR: [youtube] x: HTTP Error 429: Too Many Requests')
        assert video.deleted is False
        assert row.error_code == 'YTRateLimit'

    def test_rate_limit_saying_video_unavailable_does_not_delete(self):
        video, [row] = self._run("ERROR: [youtube] x: Video unavailable. This content isn't available, "
                                 'try again later. Your account has been rate-limited by YouTube for up to an hour.')
        assert (video.deleted, video.deleted_reason) == (False, None)
        assert row.error_code == 'YTRateLimit'


class TestVideoShards:
    ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'

    def test_groups_are_the_16_possible_last_characters_of_an_11_char_id(self):
        # an 11-char ID is 64 bits in 66 bits of base64, so its last character has 4 free bits:
        # the base64 indexes that are multiples of 4
        expected = {self.ALPHABET[i] for i in range(0, 64, 4)}
        all_chars = ''.join(videos.VIDEO_SHARDS.values())
        assert len(all_chars) == 16 and set(all_chars) == expected

    def test_each_group_is_a_quarter_of_the_alphabet_named_by_a_member(self):
        for name, chars in videos.VIDEO_SHARDS.items():
            assert name in chars
            assert len({self.ALPHABET.index(c) >> 4 for c in chars}) == 1
