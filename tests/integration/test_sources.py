from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest

from ytac import sources
from ytac.db import Source, Video


def _mock_info(channel_id='UCtest1234567890123456789', title='Test Channel'):
    return {
        'id': channel_id,
        'ie_key': 'YoutubeTab',
        'extractor_key': 'YoutubeTab',
        'webpage_url': f'https://www.youtube.com/channel/{channel_id}',
        'channel_url': f'https://www.youtube.com/channel/{channel_id}',
        'title': title,
        'channel': title,
        'description': 'A test channel',
        'thumbnails': [],
        'tags': [],
        'uploader_id': 'testchannel',
        'channel_follower_count': 1000,
        'view_count': 50000,
        'playlist_count': 10,
        'entries': [],
    }


def _mock_ytdl(info):
    ytdl = MagicMock()
    ytdl.extract_info.return_value = info
    ytdl.get_key_from_info.return_value = info['extractor_key']
    ytdl.get_data_from_info.return_value = info['id']
    ytdl.get_matcher_from_info.return_value = f'["{info["id"]}"]'
    ytdl.get_matcher_from_url.return_value = f'["{info["id"]}"]'
    extractor = MagicMock()
    extractor.ie_key.return_value = info['extractor_key']
    ytdl.get_info_extractor_from_url.return_value = extractor
    return ytdl


class TestSourcesFind:
    def test_find_all_returns_empty_on_fresh_db(self, base):
        assert sources.find(base) == []

    def test_find_by_url_returns_empty(self, base):
        base.ytdl = _mock_ytdl(_mock_info())
        result = sources.find(base, 'https://www.youtube.com/channel/UCtest1234567890123456789')
        assert result == []


class TestSourcesAdd:
    def test_add_creates_source(self, base):
        info = _mock_info()
        base.ytdl = _mock_ytdl(info)
        source = sources.add(base, info['webpage_url'], timedelta(days=1))
        assert source is not None
        assert source.extractor_data == info['id']
        assert source.title == info['channel']

    def test_add_duplicate_returns_none(self, base):
        info = _mock_info()
        base.ytdl = _mock_ytdl(info)
        sources.add(base, info['webpage_url'], timedelta(days=1))
        result = sources.add(base, info['webpage_url'], timedelta(days=1))
        assert result is None

    def test_add_sets_delta(self, base):
        info = _mock_info()
        base.ytdl = _mock_ytdl(info)
        source = sources.add(base, info['webpage_url'], timedelta(days=7))
        assert source.delta == timedelta(days=7)


class TestSourcesRemove:
    def test_remove_returns_false_when_not_found(self, base):
        base.ytdl = _mock_ytdl(_mock_info())
        assert sources.remove(base, 'https://www.youtube.com/channel/UCnonexistent0000000000') is False

    def test_remove_deletes_source(self, base):
        info = _mock_info()
        base.ytdl = _mock_ytdl(info)
        sources.add(base, info['webpage_url'], timedelta(days=1))
        result = sources.remove(base, info['webpage_url'])
        assert result is True
        assert sources.find(base) == []


def test_remove_deletes_only_the_channels_own_videos(base):
    from sqlalchemy import select

    from ytac.db import Source, Video

    s = base.session
    gone, kept = (Source(extractor_data=c, url=c, delta=timedelta(days=1)) for c in ('UCgone', 'UCkept'))
    own, shared, loose = (Video(extractor_data=c * 11) for c in 'osl')
    gone.videos, kept.videos = [own, shared], [shared]
    s.add_all([gone, kept, loose])
    s.flush()
    with patch.object(s, 'commit', s.flush):
        assert sources.remove(base, 'UCgone') is True
    assert sorted(s.scalars(select(Video.extractor_data))) == ['l' * 11, 's' * 11]


class TestSourcesEnableDisable:
    def test_disable_sets_allow_false(self, base):
        info = _mock_info()
        base.ytdl = _mock_ytdl(info)
        sources.add(base, info['webpage_url'], timedelta(days=1))
        sources.disable(base, info['webpage_url'])
        result = sources.find(base, info['webpage_url'])
        assert result[0].allow is False

    def test_enable_sets_allow_true(self, base):
        info = _mock_info()
        base.ytdl = _mock_ytdl(info)
        sources.add(base, info['webpage_url'], timedelta(days=1))
        sources.disable(base, info['webpage_url'])
        sources.enable(base, info['webpage_url'])
        result = sources.find(base, info['webpage_url'])
        assert result[0].allow is True


def test_add_deleted_channel_and_video(base):
    from datetime import date
    from unittest.mock import patch

    import pytest

    from ytac import sources, videos

    base.ytdl.get_data_from_info.side_effect = lambda info: info['id']
    channel = 'UC' + 'z' * 22
    with patch.object(base.session, 'commit', base.session.flush):
        source = sources.add_deleted(base, channel, {'channel': 'Gone', 'uploader_id': '@gone'})
        assert sources.add_deleted(base, channel, {'channel': 'Again'}) is None
        meta = {'title': 'T', 'description': None, 'duration': 5, 'published': date(2020, 1, 2)}
        assert videos.add_deleted(base, source, 'aaaaaaaaaaa', meta) == 'created'
        assert videos.add_deleted(base, source, 'aaaaaaaaaaa', {**meta, 'title': 'new'}) == 'linked'
        with pytest.raises(ValueError):
            sources.add_deleted(base, 'PLx', {'channel': 'x'})
    assert (source.title, source.deleted, source.allow, source.deleted_reason) == ('Gone', True, False, 'unavailable')
    assert not (source.archive_full or source.archive_part or source.archive_latest)
    assert source.deleted_date is None and source.added_date is not None
    (video,) = source.videos
    assert (video.title, video.deleted, video.deleted_date) == ('T', True, source.added_date)
    base.ytdl.extract_info.assert_not_called()


def test_hide_and_unhide_a_channel(base):
    s = base.session
    one, other = (Source(extractor_data=c, url=c, delta=timedelta(days=1)) for c in ('UChide', 'UCother'))
    own, shared, already = (Video(extractor_data=c * 11) for c in 'osa')
    already.allow = False
    one.videos, other.videos = [own, shared, already], [shared]
    s.add_all([one, other])
    s.flush()
    with patch.object(s, 'commit', s.flush):
        assert sources.hide(base, 'UCnone') is None
        assert sources.hide(base, 'UChide') == 2
        assert (one.allow, one.hidden, one.wayback_next.year) == (False, False, 2999)
        assert not (own.allow or shared.allow) and other.allow
        assert sources.hide(base, 'UChide', channel_too=True) == 0
        assert one.hidden
        assert sources.unhide(base, 'UChide') == 3
        assert (one.allow, one.hidden, one.wayback_next) == (True, False, None)
        assert own.allow and shared.allow and already.allow
        one.deleted = True
        sources.hide(base, 'UChide')
        sources.unhide(base, 'UChide')
        assert one.allow is False


def test_channel_set_counts_redate_and_status(base, monkeypatch, capsys):
    from datetime import date

    from ytac import cli

    s = base.session
    source = Source(extractor_data='UCset', url='UCset', delta=timedelta(days=1))
    with_channel, earlier = (Video(extractor_data=c * 11) for c in 'we')
    source.videos = [with_channel, earlier]
    s.add(source)
    s.flush()
    monkeypatch.setattr(cli, '_build_base', lambda args: base)
    monkeypatch.setattr(sources, 'refresh_deleted', lambda *a: None)

    def run(*argv):
        monkeypatch.setattr('sys.argv', ['ytac', 'channel', *argv])
        cli.main()

    with patch.object(s, 'commit', s.flush):
        with pytest.raises(SystemExit):
            run('set', 'UCset', '--views', '1')
        assert source.view_count is None
        earlier.deleted, earlier.deleted_date = True, date(2020, 1, 1)
        sources.mark_deleted(base, source, 'terminated', date(2026, 1, 1))
        run('set', 'UCset', '--deleted', '2026-02-02', '--views', '0', '--subs', '7')
        assert (source.deleted_reason, source.view_count, source.channel_follower_count) == ('terminated', 0, 7)
        assert (source.deleted_date, with_channel.deleted_date, earlier.deleted_date) == (
            date(2026, 2, 2), date(2026, 2, 2), date(2020, 1, 1))
        with pytest.raises(SystemExit):
            run('set', 'UCset', '--no-deleted', '--subs', '8')
        capsys.readouterr()
        run('status', 'UCset')
        assert 'Views:0; Subs:7; DeletedDate:2026-02-02; Hidden:False' in capsys.readouterr().out


@pytest.mark.parametrize('given', ['https://www.youtube.com/@testchannel', 'UCtest1234567890123456789'])
def test_channel_add_sync_syncs_the_added_row(base, monkeypatch, given):
    from ytac import cli, sync

    base.ytdl = _mock_ytdl(_mock_info())
    monkeypatch.setattr(cli, '_build_base', lambda args: base)
    monkeypatch.setattr(sources, 'upload_channel_image', lambda *a: None)
    monkeypatch.setattr('sys.argv', ['ytac', 'channel', 'add', given, '--sync'])
    with patch.object(base.session, 'commit', base.session.flush), patch.object(sync, 'sync_source') as synced:
        cli.main()
    added = synced.call_args.args[1]
    assert (added.extractor_data, synced.call_args.kwargs) == ('UCtest1234567890123456789', {'force': True})


@pytest.mark.parametrize('level, flags', [
    (None, (False, False, False)), ('none', (False, False, False)), ('all', (True, False, False)),
    ('top', (False, True, False)), ('latest', (False, False, True))])
def test_channel_add_archive_is_set_before_sync(base, monkeypatch, level, flags):
    from ytac import cli, sync

    base.ytdl = _mock_ytdl(_mock_info())
    monkeypatch.setattr(cli, '_build_base', lambda args: base)
    monkeypatch.setattr(sources, 'upload_channel_image', lambda *a: None)
    option = ['--archive', level] if level else []
    monkeypatch.setattr('sys.argv', ['ytac', 'channel', 'add', 'UCtest1234567890123456789', '--sync', *option])
    seen = []
    with patch.object(base.session, 'commit', base.session.flush), patch.object(
            sync, 'sync_source',
            lambda b, s, **kw: seen.append((s.archive_full, s.archive_part, s.archive_latest))):
        cli.main()
        assert seen == [flags]
        # already tracked: nothing changes
        monkeypatch.setattr('sys.argv', ['ytac', 'channel', 'add', 'UCtest1234567890123456789', '--archive', 'all'])
        with pytest.raises(SystemExit):
            cli.main()
    source = base.session.execute(sources._query_source(base, 'UCtest1234567890123456789')).scalars().one()
    assert (source.archive_full, source.archive_part, source.archive_latest) == flags


def test_channel_add_sync_skips_a_channel_added_as_deleted(base, monkeypatch, capsys):
    from types import SimpleNamespace

    import yt_dlp

    from ytac import cli, sync, wayback

    gone = SimpleNamespace(title='Gone', deleted_reason='terminated', extractor_data='UCgone')
    monkeypatch.setattr(cli, '_build_base', lambda args: base)
    monkeypatch.setattr('sys.argv', ['ytac', 'channel', 'add', 'UCgone', '--sync', '--delta', '9', '--archive', 'all'])
    with patch.object(sources, 'add', side_effect=yt_dlp.DownloadError('gone')), \
            patch.object(wayback, 'add_removed', return_value=gone) as removed, \
            patch.object(sync, 'sync_source') as synced:
        cli.main()
    removed.assert_called_once_with(base, 'UCgone', timedelta(days=9))
    synced.assert_not_called()
    out = capsys.readouterr().out
    assert 'ytac wayback sync UCgone' in out
    assert '--archive all not applied' in out


def test_add_takes_a_bare_channel_id(base, monkeypatch):
    uc = 'UC' + 'b' * 22
    base.ytdl = _mock_ytdl(_mock_info(uc))
    monkeypatch.setattr(sources, 'upload_channel_image', lambda *a: None)
    with patch.object(base.session, 'commit', base.session.flush):
        assert sources.add(base, uc, timedelta(days=1)).extractor_data == uc
        assert sources.add(base, uc, timedelta(days=1)) is None
    base.ytdl.extract_info.assert_any_call(f'https://www.youtube.com/channel/{uc}', download=False)
    assert uc not in [c.args[0] for c in base.ytdl.extract_info.call_args_list]
