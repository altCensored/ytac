from unittest.mock import MagicMock, patch

import pytest

from ytac import sources


def _confirm(statuses, extractor_data='UCx', api=None, api_error=False, key='key'):
    base = MagicMock(yt_api_key=key)
    source = MagicMock(extractor_data=extractor_data, url='u')
    batch = MagicMock(side_effect=RuntimeError('quota')) if api_error else MagicMock(return_value=api or {})
    with (
        patch.object(sources.innertube, 'browse_status', side_effect=statuses) as browse,
        patch.object(sources.ytapi, 'channel_batch', batch),
        patch.object(sources.time, 'sleep'),
    ):
        return sources.confirm_deleted(base, source), browse.call_count, batch.call_count


GONE = ('gone', 'This channel does not exist.')


def test_three_gone_and_not_in_api():
    assert _confirm([GONE] * 3) == ('This channel does not exist.', 3, 1)


@pytest.mark.parametrize('second', [('live', 'T'), (None, 'HTTP 500')])
def test_anything_else_stops_at_once(second):
    assert _confirm([GONE, second, GONE]) == (None, 2, 0)


def test_data_api_still_has_it():
    assert _confirm([GONE] * 3, api={'UCx': {}})[0] is None


def test_data_api_error_means_keep():
    assert _confirm([GONE] * 3, api_error=True)[0] is None


def test_no_key_relies_on_innertube():
    assert _confirm([GONE] * 3, key=None) == ('This channel does not exist.', 3, 0)


def test_playlist_skips_data_api():
    assert _confirm([('gone', 'The playlist does not exist.')] * 3, extractor_data='PLx')[2] == 0


def _video(deleted=False, deleted_date=None, reason=None):
    return MagicMock(deleted=deleted, deleted_date=deleted_date, deleted_reason=reason)


class TestMarkDeleted:
    def test_dates_videos_clears_archive_and_disables(self):
        from datetime import date
        old = _video(deleted=True, deleted_date=date(2026, 1, 2))
        live = _video()
        source = MagicMock(wayback_next=None, videos=[old, live], archive_full=True, archive_part=True, archive_latest=True)
        sources.mark_deleted(MagicMock(), source, 'gone', date(2026, 10, 1))
        assert (source.deleted, source.allow, source.deleted_date, source.deleted_reason) == (
            True, False, date(2026, 10, 1), 'gone')
        assert (source.archive_full, source.archive_part, source.archive_latest) == (False, False, False)
        # a video YouTube removed earlier keeps its own date
        assert (old.deleted, old.deleted_date) == (True, date(2026, 1, 2))
        assert (live.deleted, live.deleted_date) == (True, date(2026, 10, 1))

    def test_date_defaults_to_today_utc(self):
        from datetime import datetime, timezone
        source = MagicMock(wayback_next=None, videos=[], deleted=False, deleted_reason=None)
        sources.mark_deleted(MagicMock(), source, None)
        assert source.deleted_date == datetime.now(timezone.utc).date()
        assert source.deleted_reason is None


    def test_refreshes_after_the_commit(self):
        base, source = MagicMock(), MagicMock(wayback_next=None, videos=[])
        with patch.object(sources, 'refresh_deleted',
                          side_effect=lambda b, s: base.session.commit.assert_called_once()) as refresh:
            sources.mark_deleted(base, source, 'gone')
        refresh.assert_called_once_with(base, source)


class TestRefreshDeleted:
    def _run(self, monkeypatch, exe='/usr/local/bin/ytac-archive', returncode=0, error=None):
        from types import SimpleNamespace
        monkeypatch.setattr(sources, 'shutil', SimpleNamespace(which=lambda name: exe))
        base, source = MagicMock(), MagicMock(id=42, url='https://www.youtube.com/channel/UCx')
        run = MagicMock(return_value=MagicMock(returncode=returncode), side_effect=error)
        with patch.object(sources.subprocess, 'run', run):
            sources.refresh_deleted(base, source)
        return base, run

    def test_runs_deleted_sources_for_the_source(self, monkeypatch):
        base, run = self._run(monkeypatch)
        assert run.call_args.args[0] == ['/usr/local/bin/ytac-archive', 'maint', 'deleted-sources',
                                         '--source-id', '42']
        base.warn.assert_not_called()

    def test_skipped_without_ytac_archive(self, monkeypatch):
        base, run = self._run(monkeypatch, exe=None)
        run.assert_not_called()

    @pytest.mark.parametrize('returncode, error', [(1, None), (None, OSError('exec failed'))])
    def test_failure_only_warns(self, monkeypatch, returncode, error):
        base, _ = self._run(monkeypatch, returncode=returncode, error=error)
        assert 'nightly run retries' in base.warn.call_args.args[0]


class TestMarkUndeleted:
    def test_only_videos_deleted_with_the_source(self):
        from datetime import date
        earlier = _video(True, date(2026, 1, 2), 'Video unavailable')
        same_day = _video(True, date(2026, 10, 1))
        later = _video(True, date(2026, 10, 5))
        undated = _video(True, None)
        source = MagicMock(videos=[earlier, same_day, later, undated], deleted=True,
                           deleted_date=date(2026, 10, 1), deleted_reason='gone', allow=False)
        sources.mark_undeleted(MagicMock(), source)
        assert (source.deleted, source.deleted_date, source.deleted_reason, source.allow) == (
            False, None, None, True)
        assert source.alive_last is None
        assert (earlier.deleted, earlier.deleted_date) == (True, date(2026, 1, 2))
        for v in (same_day, later, undated):
            assert (v.deleted, v.deleted_date, v.deleted_reason) == (False, None, None)
