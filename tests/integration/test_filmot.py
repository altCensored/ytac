from datetime import date, timedelta

from sqlalchemy import select

from ytac import config, filmot
from ytac.db import FilmotChannel, FilmotVideo, Source, Video

KNOWN, UNKNOWN = 'UC' + 'k' * 22, 'UC' + 'u' * 22


def _fake(calls, pages):
    def get(self, endpoint, cost, **query):
        if self.max_credits is not None and self.spent + cost > self.max_credits:
            raise filmot.OutOfCredits('max')
        self.spent += cost
        calls.append(endpoint)
        if endpoint == 'getchannels':
            return [{'channelid': KNOWN, 'handle': '@known', 'username': None,
                     'counts': {'indexedvideos': None, 'partialdatavideos': pages}, 'description': 'about', 'subcount': 5,
                     'totalviewcount': -1, 'joindate': '2019-08-01', 'name': 'Name',
                     'wordcloud': [{'text': 'talmud', 'weight': 1, 'lang': 'en'}]}]
        start = (query['page'] - 1) * query['countPerChannel']
        return [{'id': f'filmot{n:05d}', 'channelid': KNOWN, 'title': None if n else 'First', 'duration': None,
                 'uploaddate': '2021-03-04', 'viewcount': 7, 'category': 'Comedy', 'likecount': 3, 'islivestream': n == 0} for n in range(pages)][start:start + query['countPerChannel']]
    return get


def _sources(base):
    for uc in (KNOWN, UNKNOWN):
        base.session.add(Source(extractor_data=uc, url=uc, deleted=True, allow=False, delta=timedelta(days=5),
                                deleted_date=date(2022, 1, 1), deleted_reason='terminated'))
    base.session.flush()


def test_sync_stores_adds_and_never_asks_twice(base, monkeypatch):
    calls = []
    monkeypatch.setattr(config, 'FILMOT_API_KEY', 'key')
    monkeypatch.setattr(filmot, '_INTERVAL', 0)
    monkeypatch.setattr(filmot.Api, 'get', _fake(calls, pages=250))
    monkeypatch.setattr(base.session, 'commit', base.session.flush)
    base.ytdl.get_data_from_info = lambda info: info['id']
    _sources(base)
    base.session.add(Video(extractor_data='filmot00001', title='Ours', description='', view_count=1))
    base.session.flush()
    # out of credits after the profile and one page: nothing added yet, the next run goes on
    assert filmot.sync(base, max_credits=4) == 4
    assert base.session.get(FilmotChannel, KNOWN).videos_at is None
    calls.clear()
    assert filmot.sync(base) == 6
    assert calls == ['getchannelvideos', 'getchannelvideos']      # the profiles are not paid for again
    videos = base.session.scalars(select(Video)).all()
    assert len(videos) == 250 and len(base.session.scalars(select(FilmotVideo)).all()) == 250
    first = next(v for v in videos if v.extractor_data == 'filmot00000')
    assert (first.title, first.deleted, first.published) == ('First', True, date(2021, 3, 4))
    known = base.session.scalar(select(Source).where(Source.extractor_data == KNOWN))
    assert known.uploader_id == '@known' and len(known.videos) == 250
    assert base.session.get(FilmotChannel, UNKNOWN).found is False
    assert (first.category, first.live_status) == ('Comedy', 'was_live')
    ours = next(v for v in videos if v.extractor_data == 'filmot00001')
    assert (ours.title, ours.view_count, ours.published, ours.category) == ('Ours', 1, date(2021, 3, 4), 'Comedy')
    assert (known.description, known.channel_follower_count, known.view_count, known.published_at, known.tags,
            known.title) == ('about', 5, None, date(2019, 8, 1), ['talmud'], 'Name')
    assert base.session.get(FilmotVideo, 'filmot00000').data['likecount'] == 3
    assert base.session.get(FilmotChannel, KNOWN).data['handle'] == '@known'
    calls.clear()
    assert filmot.sync(base) == 0 and calls == []


def test_channels_never_synced_go_first(base):
    def source(letter, added, videos):
        uc = 'UC' + letter * 22
        s = Source(extractor_data=uc, url=uc, deleted=True, allow=False, delta=timedelta(days=5),
                   added_date=added, deleted_date=date(2022, 1, 1))
        s.videos = [Video(extractor_data=f'{letter}{n:010d}') for n in range(videos)]
        base.session.add(s)

    source('a', date(2020, 1, 1), 0)     # tracked while live
    source('b', None, 0)
    source('c', date(2023, 1, 1), 3)     # added already removed
    source('d', date(2022, 1, 1), 1)
    base.session.flush()
    assert [s.extractor_data[2] for s in filmot._targets(base)] == ['d', 'c', 'a', 'b']


def test_video_without_a_channel_id(base, monkeypatch):
    def get(self, endpoint, cost, **query):
        return [{'id': 'filmot00000', 'channelid': None}]

    monkeypatch.setattr(filmot, '_INTERVAL', 0)
    monkeypatch.setattr(filmot.Api, 'get', get)
    monkeypatch.setattr(base.session, 'commit', base.session.flush)
    base.ytdl.get_data_from_info = lambda info: info['id']
    _sources(base)
    for uc in (KNOWN, UNKNOWN):
        base.session.add(FilmotChannel(channel_id=uc, found=True, video_count=1, asked_at=date(2026, 1, 1)))
    base.session.flush()
    sources_ = {s.extractor_data: s for s in base.session.scalars(select(Source))}
    filmot._videos(base, filmot.Api('key'), sources_)      # two asked: whose it is isn't known
    assert base.session.get(FilmotVideo, 'filmot00000') is None
    filmot._videos(base, filmot.Api('key'), {KNOWN: sources_[KNOWN]})
    assert base.session.get(FilmotVideo, 'filmot00000').channel_id == KNOWN
    assert [v.extractor_data for v in sources_[KNOWN].videos] == ['filmot00000']


def test_max_videos(base, monkeypatch):
    calls = []
    monkeypatch.setattr(filmot, '_INTERVAL', 0)
    monkeypatch.setattr(filmot.Api, 'get', _fake(calls, pages=900))
    monkeypatch.setattr(base.session, 'commit', base.session.flush)
    base.ytdl.get_data_from_info = lambda info: info['id']
    _sources(base)
    base.session.add(FilmotChannel(channel_id=KNOWN, found=True, video_count=900, asked_at=date(2026, 1, 1)))
    # rows an earlier run stored, older than any the fake sends: they must not be added
    base.session.add_all(FilmotVideo(video_id=f'stored{n:05d}', channel_id=KNOWN, published=date(2001, 1, 1),
                                     fetched_at=date(2026, 1, 1)) for n in range(300))
    base.session.flush()
    source = base.session.scalar(select(Source).where(Source.extractor_data == KNOWN))
    filmot._videos(base, filmot.Api('key'), {KNOWN: source}, max_videos=250)
    assert calls == ['getchannelvideos'] * 2      # 200 a page: stops once over the limit
    added = [v.extractor_data for v in source.videos]
    assert len(added) == 250 and all(a.startswith('filmot') for a in added)
    assert base.session.get(FilmotChannel, KNOWN).videos_at is not None
