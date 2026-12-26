from datetime import date, timedelta
from unittest.mock import patch

from sqlalchemy import select

from ytac import wayback
from ytac.db import Source, Video

UC = 'UC' + 'a' * 22


def test_recover_creates_links_and_leaves_rows_alone(base):
    base.ytdl.get_data_from_info.side_effect = lambda info: info['id']
    s = base.session
    source = Source(extractor_data=UC, url=f'https://www.youtube.com/channel/{UC}', deleted=True,
                    deleted_date=date(2025, 5, 7), allow=False, delta=timedelta(days=30))
    other = Video(extractor_data='bbbbbbbbbbb', title='kept', deleted=False)
    s.add_all([source, other])
    s.flush()
    meta = {'title': 'T', 'description': None, 'published': date(2017, 9, 7), 'duration': 126, 'channel_id': UC}
    watched = {'aaaaaaaaaaa': (meta, False), 'bbbbbbbbbbb': (meta, False),
               'ccccccccccc': ({**meta, 'channel_id': 'UCother'}, False), 'ddddddddddd': (None, True)}
    with patch.object(wayback, '_listed_ids', return_value=dict.fromkeys(watched, False)), \
            patch.object(wayback, '_watch', side_effect=lambda base, vid: watched[vid]), \
            patch.object(s, 'commit', s.flush):
        result = wayback.recover(base, source.url)
    assert result == {'created': ['aaaaaaaaaaa'], 'linked': ['bbbbbbbbbbb'], 'live': [], 'unconfirmed': ['ccccccccccc'],
                      'failed': ['ddddddddddd'], 'unread': []}
    new = s.scalars(select(Video).where(Video.extractor_data == 'aaaaaaaaaaa')).one()
    assert (new.deleted, new.deleted_date, new.published, new.description) == (True, date(2025, 5, 7), date(2017, 9, 7), '')
    assert (other.title, other.deleted) == ('kept', False)
    assert sorted(v.extractor_data for v in source.videos) == ['aaaaaaaaaaa', 'bbbbbbbbbbb']


def test_undeleting_a_channel_makes_it_due_for_sync(base):
    from datetime import datetime, timezone

    from ytac import sources

    source = Source(extractor_data=UC, url='u', deleted=True, allow=False, delta=timedelta(days=30),
                    sync_next=datetime(2030, 1, 1, tzinfo=timezone.utc))
    base.session.add(source)
    base.session.flush()
    with patch.object(base.session, 'commit', base.session.flush):
        sources.mark_undeleted(base, source)
    assert source.sync_next is None


def test_a_live_channel_gets_only_videos_youtube_no_longer_serves(base):
    from datetime import datetime, timezone

    base.ytdl.get_data_from_info.side_effect = lambda info: info['id']
    s = base.session
    source = Source(extractor_data=UC, url=UC, deleted=False, delta=timedelta(days=30))
    s.add_all([source, Video(extractor_data='kkkkkkkkkkk', title='known', deleted=False)])
    s.flush()
    meta = {'title': 'T', 'description': None, 'published': None, 'duration': 1, 'channel_id': UC}
    answers = {'ggggggggggg': False, 'uuuuuuuuuuu': True, 'qqqqqqqqqqq': None}
    ids = [*answers, 'kkkkkkkkkkk']
    with patch.object(wayback, '_listed_ids', return_value=dict.fromkeys(ids, False)), \
            patch.object(wayback, '_watch', return_value=(meta, False)), \
            patch.object(wayback, '_youtube_session'), \
            patch.object(wayback, '_on_youtube', side_effect=lambda b, http, vid: answers[vid]), \
            patch.object(s, 'commit', s.flush):
        result = wayback.recover(base, UC)
    assert (result['created'], result['live'], result['failed'], result['linked']) == (
        ['ggggggggggg'], ['uuuuuuuuuuu'], ['qqqqqqqqqqq'], ['kkkkkkkkkkk'])
    new = s.scalars(select(Video).where(Video.extractor_data == 'ggggggggggg')).one()
    assert (new.deleted, new.deleted_reason) == (True, 'unavailable')
    assert new.deleted_date == datetime.now(timezone.utc).date()


def test_a_page_that_cannot_be_read_does_not_end_the_run(base):
    base.ytdl.get_data_from_info.side_effect = lambda info: info['id']
    source = Source(extractor_data=UC, url=UC, deleted=True, allow=False, delta=timedelta(days=30))
    base.session.add(source)
    base.session.flush()
    meta = {'title': 'T', 'description': None, 'published': None, 'duration': 1, 'channel_id': UC}

    def watch(base, vid):
        if vid == 'aaaaaaaaaaa':
            raise AttributeError('boom')
        return meta, False

    with patch.object(wayback, '_listed_ids', return_value={'aaaaaaaaaaa': False, 'bbbbbbbbbbb': False}), \
            patch.object(wayback, '_watch', side_effect=watch), \
            patch.object(base.session, 'commit', base.session.flush):
        result = wayback.recover(base, UC)
    assert (result['failed'], result['created']) == (['aaaaaaaaaaa'], ['bbbbbbbbbbb'])


def test_fill_sets_only_empty_values_of_archived_deleted_videos(base):
    source = Source(extractor_data=UC, url=UC, deleted=True, allow=False, delta=timedelta(days=30))
    gone = {'deleted': True, 'ac_exists': True}
    source.videos = [Video(extractor_data='aaaaaaaaaaa', **gone),
                     Video(extractor_data='bbbbbbbbbbb', view_count=5, **gone),
                     Video(extractor_data='ccccccccccc', view_count=5, published=date(2010, 1, 1), **gone),
                     Video(extractor_data='ddddddddddd', deleted=True),         # no copy
                     Video(extractor_data='eeeeeeeeeee', ac_exists=True),       # not deleted
                     Video(extractor_data='fffffffffff', **gone)]
    base.session.add(source)
    base.session.flush()
    found = {'aaaaaaaaaaa': (100, date(2017, 1, 1), False), 'bbbbbbbbbbb': (999, date(2016, 1, 1), False),
             'fffffffffff': (None, None, True)}
    with patch.object(wayback, '_counts', side_effect=lambda base, vid: found[vid]), \
            patch.object(base.session, 'commit', base.session.flush):
        result = wayback.fill(base, UC)
    assert {k: sorted(v) for k, v in result.items()} == {
        'filled': ['aaaaaaaaaaa', 'bbbbbbbbbbb'], 'nothing': [], 'failed': ['fffffffffff']}
    values = {v.extractor_data: (v.view_count, v.published) for v in source.videos}
    assert values['aaaaaaaaaaa'] == (100, date(2017, 1, 1))
    assert values['bbbbbbbbbbb'] == (5, date(2016, 1, 1))


def test_sync_due_takes_each_due_channel_of_the_shard_once_deleted_first(base):
    from datetime import datetime, timezone

    s = base.session
    now = datetime.now(timezone.utc)

    def channel(letter, last='A', **kw):
        uc = 'UC' + letter * 21 + last
        s.add(Source(extractor_data=uc, url=uc, delta=timedelta(days=5), **kw))
        return uc

    live = channel('a')
    gone = channel('b', deleted=True, deleted_date=date(2025, 1, 1))
    unread = channel('c', wayback_next=now - timedelta(days=1))
    channel('d', last='Q')
    channel('e', hidden=True)
    excluded = channel('f', wayback_next=datetime(2999, 1, 1, tzinfo=timezone.utc))
    s.flush()
    seen = []

    def recover(base, uc, popular):
        seen.append(uc)
        return {'unread': ['youtube.com/channel/x'] if uc == unread else ['2020 one-capture']}

    with patch.object(wayback, 'recover', side_effect=recover), patch.object(s, 'commit', s.flush):
        wayback.sync_due(base, 'A')

    assert seen == [gone, live, unread]
    due = {x.extractor_data: x.wayback_next for x in s.scalars(select(Source))}
    assert due[gone] > now + timedelta(days=300) and due[unread] < now + timedelta(days=2)
    assert due[excluded].year == 2999


def test_marking_deleted_makes_a_searched_channel_due_but_not_an_excluded_one(base):
    from datetime import datetime, timezone

    from ytac import sources

    far = datetime(2999, 1, 1, tzinfo=timezone.utc)
    searched = Source(extractor_data=UC, url='u', delta=timedelta(days=5),
                      wayback_next=datetime(2030, 1, 1, tzinfo=timezone.utc))
    excluded = Source(extractor_data=UC[:-1] + 'Q', url='v', delta=timedelta(days=5), wayback_next=far)
    base.session.add_all([searched, excluded])
    base.session.flush()
    with patch.object(base.session, 'commit', base.session.flush), patch.object(sources, 'refresh_deleted'):
        for source in (searched, excluded):
            sources.mark_deleted(base, source, 'gone')
    assert searched.wayback_next is None and excluded.wayback_next == far


def test_add_removed_adds_a_gone_channel_once_from_its_archived_page(base):
    from ytac import sources

    s = base.session
    page = (f'<meta property="og:title" content="Gone TV"><meta property="og:description" content="about">'
            f'<meta property="og:image" content="https://yt3.example/a=s900">{UC}')
    with patch.object(sources, 'confirm_deleted', return_value='terminated'), \
            patch.object(sources, 'upload_channel_image') as image, \
            patch.object(wayback, '_captures', return_value=[('2020', 'u')]), \
            patch.object(wayback, '_page', return_value=page), \
            patch.object(wayback, 'set_dates') as dated, \
            patch.object(s, 'commit', s.flush):
        source = wayback.add_removed(base, UC, timedelta(days=9))
        assert wayback.add_removed(base, f'https://www.youtube.com/channel/{UC}', timedelta(days=9)) is None
    dated.assert_called_once_with(base, source)
    assert source.delta == timedelta(days=9)
    assert (source.title, source.description, source.deleted, source.allow) == ('Gone TV', 'about', True, False)
    assert (source.deleted_reason, source.deleted_date) == ('terminated', None)
    assert source.thumbnail_ytapi == 'https://web.archive.org/web/2020im_/https://yt3.example/a%3Ds900'
    image.assert_called_once()


def test_add_removed_leaves_a_live_channel_and_a_handle_alone(base):
    from ytac import sources

    with patch.object(sources, 'confirm_deleted', return_value=None) as confirm:
        assert wayback.add_removed(base, UC, timedelta(days=9)) is None
        assert wayback.add_removed(base, 'https://www.youtube.com/@name', timedelta(days=9)) is None
    assert confirm.call_count == 1


def test_popular_adds_the_grid_videos_most_viewed_first_with_their_counts(base):
    base.ytdl.get_data_from_info.side_effect = lambda info: info['id']
    s = base.session
    source = Source(extractor_data=UC, url=UC, deleted=True, allow=False, delta=timedelta(days=5),
                    alive_last=date(2025, 1, 1))     # dated already
    s.add(source)
    s.flush()
    old = ('<li data-context-item-id="aaaaaaaaaaa"><ul class="yt-lockup-meta-info">\n<li>3 years ago</li><li>683,731 views</li></ul>'
           '<li data-context-item-id="bbbbbbbbbbb"><ul class="yt-lockup-meta-info"><li>12 views</li></ul>')
    new = ('"gridVideoRenderer":{"videoId":"bbbbbbbbbbb","x":1,"viewCountText":{"simpleText":"13.382.975 x"}}'
           '"videoId":"zzzzzzzzzzz"')     # not in the grid
    meta = {'title': 'T', 'description': None, 'published': None, 'duration': 1, 'channel_id': UC,
            'view_count': 100}
    asked = []

    def watch(b, vid):
        asked.append(vid)
        return meta, False

    with patch.object(wayback, '_get', return_value='[["timestamp","original"],["1","a"],["2","b"]]'), \
            patch.object(wayback, '_page', side_effect=[old, new]), \
            patch.object(wayback, '_watch', side_effect=watch), \
            patch.object(s, 'commit', s.flush):
        wayback.sync_source(base, source, popular=True)

    assert asked == ['bbbbbbbbbbb', 'aaaaaaaaaaa']
    counts = {v.extractor_data: v.view_count for v in source.videos}
    assert counts == {'bbbbbbbbbbb': 13382975, 'aaaaaaaaaaa': 683731}
    assert source.wayback_next.year < 2999


def test_sync_dates_an_undated_removed_channel_before_adding_videos(base):
    undated = _removed(base, UC, None)
    order = []
    with patch.object(wayback, 'set_dates', side_effect=lambda *a: order.append('dates')), \
            patch.object(wayback, 'recover', side_effect=lambda *a: order.append('recover') or {'unread': []}), \
            patch.object(base.session, 'commit', base.session.flush):
        wayback.sync_source(base, undated)
        undated.alive_last = date(2025, 1, 1)
        wayback.sync_source(base, undated)
    assert order == ['dates', 'recover', 'recover']


def _removed(base, uc, deleted_date, *videos, alive_last=None):
    source = Source(extractor_data=uc, url=f'https://www.youtube.com/channel/{uc}', deleted=True, allow=False,
                    deleted_date=deleted_date, alive_last=alive_last, delta=timedelta(days=30))
    source.videos = list(videos)
    base.session.add(source)
    base.session.flush()
    return source


def test_set_dates_moves_the_date_to_the_first_gone_capture_and_the_videos_with_it(base):
    old = date(2025, 6, 1)
    source = _removed(base, UC, old,
                      Video(extractor_data='aaaaaaaaaa1', published=date(2025, 1, 10), deleted=True, deleted_date=old),
                      Video(extractor_data='aaaaaaaaaa2', published=date(2024, 1, 10), deleted=True, deleted_date=date(2024, 2, 2)))
    states = {'20250120000000': 'alive', '20250220000000': 'alive', '20250320000000': 'gone', '20250420000000': 'gone'}
    caps = [(ts, f'https://www.youtube.com/channel/{UC}', '200') for ts in states]
    with patch.object(wayback, '_status_captures', return_value=caps), \
            patch.object(wayback, '_page', side_effect=lambda b, ts, original: ts), \
            patch.object(wayback, '_classify', side_effect=lambda page, uc: states[page]), \
            patch.object(base.session, 'commit', base.session.flush):
        wayback.set_dates(base, source)
    assert (source.alive_last, source.deleted_date) == (date(2025, 2, 20), date(2025, 3, 20))
    assert [v.deleted_date for v in source.videos] == [date(2025, 3, 20), date(2024, 2, 2)]   # only the sharing one moved


def test_set_dates_without_an_archived_page_keeps_the_dates(base):
    source = _removed(base, UC, None, Video(extractor_data='aaaaaaaaaa1', published=date(2025, 1, 10), deleted=True))
    with patch.object(wayback, '_status_captures', return_value=[]), patch.object(base.session, 'commit', base.session.flush):
        wayback.set_dates(base, source)
    assert (source.alive_last, source.deleted_date) == (date(2025, 1, 10), None)


def test_dates_takes_removed_channels_without_alive_last_only(base):
    undated = _removed(base, UC, None)
    _removed(base, 'UC' + 'b' * 22, None, alive_last=date(2025, 1, 1))
    live = _removed(base, 'UC' + 'c' * 22, None)
    live.deleted = False
    base.session.flush()
    with patch.object(wayback, 'set_dates') as dated:
        assert wayback.dates(base) == [(undated, None)]
        assert wayback.dates(base, undated.extractor_data) == [(undated, None)]
    assert dated.call_count == 2
