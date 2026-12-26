from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
import yt_dlp

from ytac import sources
from ytac.sources import _resize_yt_url, _best_thumbnail, _apply_source_metadata
from tests.conftest import make_source


class TestResizeYtUrl:
    def test_replaces_existing_size(self):
        url = 'https://yt3.ggpht.com/photo.jpg=s88-c-k'
        assert _resize_yt_url(url, 250) == 'https://yt3.ggpht.com/photo.jpg=s250-c-k'

    def test_no_size_param_unchanged(self):
        url = 'https://i.ytimg.com/vi/abc/hqdefault.jpg'
        assert _resize_yt_url(url, 250) == url

    def test_replaces_larger_size(self):
        url = 'https://yt3.ggpht.com/photo=s900'
        assert _resize_yt_url(url, 250) == 'https://yt3.ggpht.com/photo=s250'


class TestBestThumbnail:
    def _thumb(self, url, width=None, height=None):
        return {'url': url, 'width': width, 'height': height}

    def test_prefers_square_thumbnail(self):
        info = {'thumbnails': [
            self._thumb('https://example.com/rect.jpg', 320, 180),
            self._thumb('https://example.com/square.jpg', 240, 240),
        ]}
        result = _best_thumbnail(info, max_size=250)
        assert 'square' in result

    def test_falls_back_to_candidate_within_max_size(self):
        info = {'thumbnails': [
            self._thumb('https://example.com/small.jpg', 120, 90),
        ]}
        assert _best_thumbnail(info, max_size=250) == 'https://example.com/small.jpg'

    def test_falls_back_to_thumbnail_field(self):
        info = {'thumbnail': 'https://example.com/fallback.jpg', 'thumbnails': []}
        assert _best_thumbnail(info) == 'https://example.com/fallback.jpg'

    def test_returns_none_when_nothing_available(self):
        assert _best_thumbnail({}) is None

    def test_ignores_thumbnails_without_dimensions(self):
        info = {
            'thumbnails': [{'url': 'https://example.com/nodims.jpg'}],
            'thumbnail': 'https://example.com/fallback.jpg',
        }
        assert _best_thumbnail(info) == 'https://example.com/fallback.jpg'

    def test_picks_largest_square(self):
        info = {'thumbnails': [
            self._thumb('https://example.com/small.jpg', 88, 88),
            self._thumb('https://example.com/large.jpg', 240, 240),
        ]}
        result = _best_thumbnail(info, max_size=250)
        assert 'large' in result


class TestApplySourceMetadata:
    def _source(self, **stored):
        fields = ('title', 'description', 'thumbnail_ytdlp', 'tags', 'uploader_id',
                  'channel_follower_count', 'view_count', 'video_count')
        return MagicMock(**{f: stored.get(f) for f in fields})

    def test_sets_channel_title_for_uc_id(self):
        source = self._source()
        info = {'id': 'UCabc', 'channel': 'My Channel', 'title': 'Videos'}
        _apply_source_metadata(source, info)
        assert source.title == 'My Channel'

    def test_falls_back_to_uploader_for_uc(self):
        source = self._source()
        info = {'id': 'UCabc', 'channel': None, 'uploader': 'Uploader Name', 'title': 'Videos'}
        _apply_source_metadata(source, info)
        assert source.title == 'Uploader Name'

    def test_uses_title_for_non_uc_id(self):
        source = self._source()
        info = {'id': 'PLabc', 'title': 'My Playlist', 'channel': 'Channel'}
        _apply_source_metadata(source, info)
        assert source.title == 'My Playlist'

    def test_sets_follower_count(self):
        source = self._source()
        info = {'id': 'UCabc', 'channel': 'X', 'channel_follower_count': 42000}
        _apply_source_metadata(source, info)
        assert source.channel_follower_count == 42000

    def test_empty_tags_becomes_empty_list(self):
        source = self._source()
        info = {'id': 'PLabc', 'title': 'X', 'tags': None}
        _apply_source_metadata(source, info)
        assert source.tags == []

    def test_missing_fields_keep_stored_values(self):
        source = self._source(title='Old', uploader_id='@old', channel_follower_count=5,
                              video_count=9, tags=['a'], description='d')
        _apply_source_metadata(source, {'id': 'UCabc'})
        assert (source.title, source.uploader_id, source.channel_follower_count,
                source.video_count, source.tags, source.description) == ('Old', '@old', 5, 9, ['a'], 'd')

    def test_thumbnail_ytdlp_is_left_alone(self):
        # it holds the AC object name '<UCid>.jpg' (ytac-archive maint thumbs), not a YouTube URL
        source = self._source(thumbnail_ytdlp='UCabc.jpg')
        info = {'id': 'UCabc', 'channel': 'X', 'thumbnails': [
            {'url': 'https://yt3.ggpht.com/a=s88', 'width': 88, 'height': 88}]}
        _apply_source_metadata(source, info)
        assert source.thumbnail_ytdlp == 'UCabc.jpg'

    def test_zero_counts_are_applied(self):
        source = self._source(view_count=100)
        _apply_source_metadata(source, {'id': 'UCabc', 'channel': 'X', 'view_count': 0})
        assert source.view_count == 0


class TestUpdateTabs:
    """sources.update when the /videos tab is missing (yt-syncac 4e367d0)."""

    def _run(self, tab_results):
        source = make_source(extractor_data='UCxxxxxxxxxxxxxxxxxxxxxx')
        source.videos = []
        source.sync_next = None
        source.delta = timedelta(days=5)
        for f in ('title', 'description', 'thumbnail_ytdlp', 'tags', 'uploader_id',
                  'channel_follower_count', 'view_count', 'video_count'):
            setattr(source, f, None)
        source.deleted = False

        def extract(url, download=False):
            tab = url.rsplit('/', 1)[1]
            if tab == 'videos':
                raise yt_dlp.DownloadError('This channel does not have a videos tab')
            result = tab_results.get(tab)
            if result is None:
                raise yt_dlp.DownloadError(f'This channel does not have a {tab} tab')
            return result

        base = MagicMock()
        base.ytdl.extract_info.side_effect = extract
        base.ytdl.get_data_from_info.side_effect = lambda info: info['id']
        with patch('ytac.sources.video_module._info_video', side_effect=lambda b, e: MagicMock(extractor_data=e['id'])):
            stored = sources.update(base, source, force=True)
        return source, base, stored

    def test_collects_other_tabs_when_videos_tab_missing(self):
        shorts = {'id': 'UCxxxxxxxxxxxxxxxxxxxxxx', 'channel': 'Chan', 'entries': [{'id': 'aaaaaaaaaaa'}]}
        releases = {'id': 'UCxxxxxxxxxxxxxxxxxxxxxx', 'entries': [{'id': 'bbbbbbbbbbb'}]}
        source, base, stored = self._run({'shorts': shorts, 'releases': releases})
        assert [v.extractor_data for v in source.videos] == ['aaaaaaaaaaa', 'bbbbbbbbbbb']
        assert source.title == 'Chan'
        assert source.deleted is False
        # stored, but sync_next is sync.sync_source's job (after the per-video metadata)
        assert stored is True
        assert source.sync_next is None

    def test_backs_off_7_days_when_no_tab_has_content(self):
        source, base, stored = self._run({})
        assert stored is False
        assert source.videos == []
        assert source.deleted is False
        delta = source.sync_next - datetime.now(timezone.utc)
        assert timedelta(days=6, hours=23) < delta <= timedelta(days=7)


class TestUpdateEmptied:
    """sources.update for a channel YouTube still has, with its videos gone."""
    UC = 'UCxxxxxxxxxxxxxxxxxxxxxx'

    def _run(self, entries, count='0', have=True, emptied=None, tabs=True):
        source = make_source(extractor_data=self.UC)
        source.videos = [MagicMock(extractor_data='aaaaaaaaaaa', view_count=1)] if have else []
        source.sync_next, source.delta, source.deleted = None, timedelta(days=5), False
        source.emptied_date = emptied
        for f in ('title', 'description', 'thumbnail_ytdlp', 'tags', 'uploader_id',
                  'channel_follower_count', 'view_count', 'video_count'):
            setattr(source, f, None)

        def extract(url, download=False):
            if not tabs:
                raise yt_dlp.DownloadError('This channel does not have a videos tab')
            return {'id': self.UC, 'channel': 'Chan', 'entries': entries if url.endswith('/videos') else []}

        base = MagicMock()
        base.ytdl.extract_info.side_effect = extract
        base.ytdl.get_data_from_info.side_effect = lambda info: info['id']
        answer = {self.UC: {'statistics': {'videoCount': count}}}
        api = {'side_effect': OSError('down')} if count is None else {'return_value': answer}
        with patch('ytac.sources.ytapi.channel_batch', **api):
            stored = sources.update(base, source, force=True)
        return source, stored

    def _assert_rechecked_in_a_month(self, source):
        delta = source.sync_next - datetime.now(timezone.utc)
        assert timedelta(days=29, hours=23) < delta <= timedelta(days=30)
        assert source.delta == timedelta(days=5) and source.deleted is False

    @pytest.mark.parametrize('tabs', [True, False])
    def test_no_videos_left_marks_emptied(self, tabs):
        source, stored = self._run([], tabs=tabs)
        assert stored is False
        assert source.emptied_date == datetime.now(timezone.utc).date()
        self._assert_rechecked_in_a_month(source)

    def test_first_date_is_kept(self):
        source, _ = self._run([], emptied=date(2026, 1, 2))
        assert source.emptied_date == date(2026, 1, 2)

    @pytest.mark.parametrize('kwargs', [{'count': '3'}, {'count': None}, {'have': False}])
    def test_not_marked_without_proof(self, kwargs):
        source, stored = self._run([], **kwargs)
        assert source.emptied_date is None
        assert stored is True

    def test_returning_videos_clear_it(self):
        source, stored = self._run([{'id': 'aaaaaaaaaaa'}], emptied=date(2026, 1, 2))
        assert stored is True
        assert source.emptied_date is None


class TestAddErrors:
    def test_download_error_is_raised_not_reported_as_tracked(self):
        import pytest
        base = MagicMock()
        base.session.execute.return_value.scalars.return_value.first.return_value = None
        base.ytdl.extract_info.side_effect = yt_dlp.DownloadError('ERROR: [generic] x: is not a valid URL')
        with pytest.raises(yt_dlp.DownloadError):
            sources.add(base, 'not-a-url', timedelta(days=5))
        base.session.rollback.assert_called_once()

    def test_already_tracked_returns_none(self):
        base = MagicMock()
        base.session.execute.return_value.scalars.return_value.first.return_value = MagicMock()
        assert sources.add(base, 'https://www.youtube.com/channel/UCx', timedelta(days=5)) is None
        base.ytdl.extract_info.assert_not_called()


class TestCliChannelAdd:
    def _run(self, capsys, **patch_kwargs):
        import pytest
        from types import SimpleNamespace
        from ytac import cli
        args = SimpleNamespace(url='UCbogus', delta=5, archive='all')
        with patch('ytac.cli._build_base'), patch('ytac.cli.sources.add', **patch_kwargs):
            with pytest.raises(SystemExit) as e:
                cli._cmd_channel_add(args)
        return e.value.code, capsys.readouterr().err

    def test_fetch_error_message(self, capsys):
        code, err = self._run(capsys, side_effect=yt_dlp.DownloadError('\x1b[0;31mERROR:\x1b[0m bad URL'))
        assert code == 1
        assert err == 'error: could not fetch UCbogus: ERROR: bad URL\n'

    def test_already_tracked_message(self, capsys):
        code, err = self._run(capsys, return_value=None)
        assert (code, err) == (1, 'error: channel already tracked\n')


class TestAddUploadsChannelImage:
    def _add(self, extractor_data):
        base = MagicMock(yt_api_key=None)
        base.session.execute.return_value.scalars.return_value.first.return_value = None
        base.ytdl.extract_info.return_value = {'id': extractor_data, 'webpage_url': 'u'}
        base.ytdl.get_data_from_info.return_value = extractor_data
        with patch.object(sources, 'upload_channel_image',
                          side_effect=lambda b, s: base.session.commit.assert_called_once()) as upload:
            source = sources.add(base, 'u', timedelta(days=5))
        return source, upload

    def test_uploads_after_the_commit(self):
        source, upload = self._add('UCx')
        upload.assert_called_once()
        assert upload.call_args.args[1] is source

    def test_not_for_a_playlist(self):
        _, upload = self._add('PLx')
        upload.assert_not_called()


class TestUploadChannelImage:
    def _run(self, monkeypatch, exe='/usr/local/bin/ytac-archive', returncode=0, error=None):
        from types import SimpleNamespace
        monkeypatch.setattr(sources, 'shutil', SimpleNamespace(which=lambda name: exe))
        base, source = MagicMock(), MagicMock(url='https://www.youtube.com/channel/UCx')
        run = MagicMock(return_value=MagicMock(returncode=returncode), side_effect=error)
        with patch.object(sources.subprocess, 'run', run):
            sources.upload_channel_image(base, source)
        return base, run

    def test_runs_maint_thumbs(self, monkeypatch):
        base, run = self._run(monkeypatch)
        assert run.call_args.args[0] == ['/usr/local/bin/ytac-archive', 'maint', 'thumbs']
        base.warn.assert_not_called()

    def test_skipped_without_ytac_archive(self, monkeypatch):
        _, run = self._run(monkeypatch, exe=None)
        run.assert_not_called()

    def test_failure_only_warns(self, monkeypatch):
        for returncode, error in [(1, None), (None, OSError('exec failed'))]:
            base, _ = self._run(monkeypatch, returncode=returncode, error=error)
            assert 'nightly run retries' in base.warn.call_args.args[0]
