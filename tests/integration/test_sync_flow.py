"""fetch / sync end to end on PostgreSQL, with a fake yt-dlp and InnerTube (no network).

What this covers that the unit tests can't: the real session, commits and rollbacks, the
find_due SQL, and the order sources.update -> videos.enrich -> sync_next across a batch.
"""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import yt_dlp
from sqlalchemy import delete, select
from sqlalchemy.orm import sessionmaker

from ytac import sources, sync, videos as video_module, ytdl
from ytac.db import Source, UploadAttempt, Video

UC_A = 'UC' + 'a' * 21 + 'A'
UC_B = 'UC' + 'b' * 21 + 'Q'
UC_C = 'UC' + 'c' * 21 + 'g'
GONE = 'This channel was removed because it violated our Community Guidelines.'


def videos_tab(uc):
    return f'https://www.youtube.com/channel/{uc}/videos'


def other_tab(uc, tab):
    return f'https://www.youtube.com/channel/{uc}/{tab}'


def entry(video_id, **kw):
    return dict(id=video_id, title=f'listed {video_id}', **kw)


def listing(uc, *entries, **kw):
    return dict(id=uc, channel=f'Channel {uc[-3:]}', entries=[e if isinstance(e, dict) else entry(e) for e in entries], **kw)


def video_info(video_id, **kw):
    info = dict(id=video_id, title=f'fetched {video_id}', channel='Channel', description='about',
                upload_date='20260101', duration=60, view_count=5, live_status='not_live')
    info.update(kw)
    return info


def _claimed(source):
    """Nothing was stored: only the claim moved sync_next, a day on."""
    return _near(source.sync_next, datetime.now(timezone.utc) + timedelta(days=1))


def dl_error(msg):
    return yt_dlp.DownloadError(msg)


class FakeYdl:
    """extract_info answers by URL. A route is an info dict, an exception to raise, or a list of
    those given in turn (the last one repeats). An unrouted URL fails like a missing tab."""
    get_data_from_info = staticmethod(ytdl.YoutubeDL.get_data_from_info)

    def __init__(self):
        self.routes = {}
        self.calls = []

    def extract_info(self, url, download=False):
        self.calls.append(url)
        answer = self.routes.get(url, dl_error(f'ERROR: nothing routed in the test for {url}'))
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def flow(db_engine, monkeypatch):
    conn = db_engine.connect()
    tx = conn.begin()
    # create_savepoint: a commit releases a savepoint and a rollback undoes only the work since
    # the last commit, as in production. The default would roll back the whole test transaction,
    # seeded rows included, the first time sync rolls back one failing source.
    session = sessionmaker(bind=conn, join_transaction_mode='create_savepoint')()

    sleeps = []
    monkeypatch.setattr('time.sleep', sleeps.append)

    base = SimpleNamespace(session=session, ytdl=FakeYdl(), ytdl_video=FakeYdl(), yt_api_key=None,
                           live_check_days=3, warnings=[], logs=[])
    base.warn = base.warnings.append
    base.log = base.logs.append

    flow = SimpleNamespace(base=base, ydl=base.ytdl, vydl=base.ytdl_video, sleeps=sleeps,
                           browse=[('gone', GONE)] * 3, session=session)

    def browse_status(extractor_data):
        answers = flow.browse
        return answers.pop(0) if len(answers) > 1 else answers[0]
    monkeypatch.setattr(sources.innertube, 'browse_status', browse_status)

    def video(video_id, **cols):
        cols = dict(dict(description='stored', title=f'stored {video_id}',
                         added_date=datetime.now(timezone.utc).date()), **cols)
        return Video(extractor_data=video_id, **cols)

    def source(uc, videos=(), **cols):
        src = Source(extractor_data=uc, url=f'https://www.youtube.com/channel/{uc}',
                     delta=timedelta(days=5), **cols)
        src.videos.extend(v if isinstance(v, Video) else video(v) for v in videos)
        session.add(src)
        session.commit()
        return src

    flow.video, flow.source = video, source
    yield flow
    session.close()
    tx.rollback()
    conn.close()


def _near(ts, expected, seconds=120):
    return abs(ts - expected) < timedelta(seconds=seconds)


def _attempts(flow):
    return flow.session.scalars(select(UploadAttempt).order_by(UploadAttempt.id)).all()


# --- fetch ---

def test_fetch_links_the_listing_and_leaves_sync_next(flow):
    src = flow.source(UC_A)
    flow.ydl.routes.update({
        videos_tab(UC_A): listing(UC_A, 'aaaaaaaaaaa', entry('bbbbbbbbbbb', live_status='is_upcoming'),
                                  'not-an-id-at-all'),
        other_tab(UC_A, 'shorts'): listing(UC_A, 'sssssssssss'),
    })
    sync.fetch(flow.base)

    assert {v.extractor_data: v for v in src.videos}.keys() == {'aaaaaaaaaaa', 'bbbbbbbbbbb', 'sssssssssss'}
    by_id = {v.extractor_data: v for v in src.videos}
    assert by_id['aaaaaaaaaaa'].title == 'listed aaaaaaaaaaa'
    assert by_id['aaaaaaaaaaa'].live_status == 'not_live'
    assert by_id['bbbbbbbbbbb'].live_status == 'is_upcoming'
    assert src.title == f'Channel {UC_A[-3:]}'
    assert src.sync_next is None                       # fetch alone leaves the schedule

    sync.fetch(flow.base)                              # a second fetch adds nothing
    assert len(flow.session.scalars(select(Video)).all()) == 3


def test_fetch_refreshes_known_videos_view_count_from_the_listing(flow):
    src = flow.source(UC_A, videos=[flow.video('aaaaaaaaaaa', view_count=597),
                                    flow.video('bbbbbbbbbbb', view_count=40)])
    flow.ydl.routes.update({
        videos_tab(UC_A): listing(UC_A, entry('aaaaaaaaaaa', view_count=875), 'bbbbbbbbbbb'),
        other_tab(UC_A, 'shorts'): listing(UC_A, entry('sssssssssss', view_count=12)),
    })
    sync.fetch(flow.base)

    by_id = {v.extractor_data: v for v in src.videos}
    assert by_id['aaaaaaaaaaa'].view_count == 875       # refreshed from the listing
    assert by_id['bbbbbbbbbbb'].view_count == 40        # no count listed: kept
    assert by_id['sssssssssss'].view_count is None      # new: enrich sets it
    assert by_id['aaaaaaaaaaa'].description == 'stored' # nothing else touched


def test_fetch_reuses_a_video_another_source_already_has(flow):
    other = flow.source(UC_B, videos=['aaaaaaaaaaa'])
    src = flow.source(UC_A)
    flow.ydl.routes[videos_tab(UC_A)] = listing(UC_A, 'aaaaaaaaaaa')
    sync.fetch(flow.base, url=UC_A)
    videos = flow.session.scalars(select(Video).where(Video.extractor_data == 'aaaaaaaaaaa')).all()
    assert len(videos) == 1
    assert set(videos[0].sources) == {src, other}


# --- sync ---

def test_sync_enriches_new_videos_and_schedules_the_next_sync(flow):
    src = flow.source(UC_A)
    flow.ydl.routes[videos_tab(UC_A)] = listing(UC_A, 'aaaaaaaaaaa', 'bbbbbbbbbbb')
    flow.vydl.routes.update({
        ytdl.video_url('aaaaaaaaaaa'): video_info('aaaaaaaaaaa'),
        ytdl.video_url('bbbbbbbbbbb'): video_info('bbbbbbbbbbb', description=None),
    })
    sync.sync(flow.base)

    by_id = {v.extractor_data: v for v in src.videos}
    assert by_id['aaaaaaaaaaa'].title == 'fetched aaaaaaaaaaa'
    assert by_id['aaaaaaaaaaa'].description == 'about'
    assert by_id['aaaaaaaaaaa'].published == date(2026, 1, 1)
    assert by_id['aaaaaaaaaaa'].maint_yt_last == datetime.now(timezone.utc).date()
    assert by_id['bbbbbbbbbbb'].description == ''      # not NULL: it must leave the queue
    assert _near(src.sync_next, datetime.now(timezone.utc) + timedelta(days=5))

    calls = len(flow.ydl.calls) + len(flow.vydl.calls)
    sync.sync(flow.base)                               # not due again
    assert len(flow.ydl.calls) + len(flow.vydl.calls) == calls


def test_sync_only_fetches_videos_without_a_description(flow):
    flow.source(UC_A, videos=['aaaaaaaaaaa', flow.video('bbbbbbbbbbb', description=None)])
    flow.ydl.routes[videos_tab(UC_A)] = listing(UC_A, 'aaaaaaaaaaa', 'bbbbbbbbbbb')
    flow.vydl.routes[ytdl.video_url('bbbbbbbbbbb')] = video_info('bbbbbbbbbbb')
    sync.sync(flow.base)
    assert flow.vydl.calls == [ytdl.video_url('bbbbbbbbbbb')]


def test_sync_applies_video_errors_and_logs_each_one(flow):
    src = flow.source(UC_A)
    flow.ydl.routes[videos_tab(UC_A)] = listing(UC_A, 'aaaaaaaaaaa', 'bbbbbbbbbbb', 'ccccccccccc')
    flow.vydl.routes.update({
        ytdl.video_url('aaaaaaaaaaa'): dl_error('ERROR: [youtube] aaaaaaaaaaa: Video unavailable'),
        ytdl.video_url('bbbbbbbbbbb'): dl_error('ERROR: [youtube] bbbbbbbbbbb: Sign in to confirm your age. '
                                                'This video may be inappropriate for some users.'),
        ytdl.video_url('ccccccccccc'): dl_error('ERROR: [youtube] ccccccccccc: This live event will begin in 2 days.'),
    })
    sync.sync(flow.base)

    by_id = {v.extractor_data: v for v in src.videos}
    today = datetime.now(timezone.utc).date()
    gone = by_id['aaaaaaaaaaa']
    assert (gone.deleted, gone.deleted_date, gone.deleted_reason, gone.published) == (
        True, today, 'Video unavailable', today)
    assert (by_id['bbbbbbbbbbb'].deleted, by_id['bbbbbbbbbbb'].description) == (False, None)   # retried next sync
    assert (by_id['ccccccccccc'].deleted, by_id['ccccccccccc'].live_status) == (False, 'is_upcoming')
    rows = {a.extractor_id: a for a in _attempts(flow)}
    assert {k: (a.error_code, a.outcome, a.job, a.destination) for k, a in rows.items()} == {
        'aaaaaaaaaaa': ('YTDeleted', 'yt_fail', 'sync_video', 'yt'),
        'bbbbbbbbbbb': ('YTAgeRestricted', 'yt_fail', 'sync_video', 'yt'),
        'ccccccccccc': ('YTLiveEvent', 'yt_fail', 'sync_video', 'yt'),
    }
    assert src.sync_next is not None                   # the source still moves on


def test_a_fetched_video_that_was_marked_deleted_is_undeleted(flow):
    gone = flow.video('aaaaaaaaaaa', description=None, deleted=True, deleted_date=date(2026, 5, 1),
                      deleted_reason='Video unavailable')
    flow.source(UC_A, videos=[gone])
    flow.ydl.routes[videos_tab(UC_A)] = listing(UC_A, 'aaaaaaaaaaa')
    flow.vydl.routes[ytdl.video_url('aaaaaaaaaaa')] = video_info('aaaaaaaaaaa')
    # deleted videos aren't queued by enrich; video refresh is how they come back
    assert video_module.refresh(flow.base, gone) == 'enriched'
    assert (gone.deleted, gone.deleted_date, gone.deleted_reason) == (False, None, None)


def test_live_recheck_is_throttled_by_check_live_last(flow):
    src = flow.source(UC_A, videos=[flow.video('aaaaaaaaaaa', live_status='is_live')])
    flow.ydl.routes[videos_tab(UC_A)] = listing(UC_A, 'aaaaaaaaaaa')
    flow.vydl.routes[ytdl.video_url('aaaaaaaaaaa')] = video_info('aaaaaaaaaaa', live_status='is_live')

    sync.sync(flow.base)
    assert len(flow.vydl.calls) == 1                   # check_live_last was NULL: rechecked
    assert src.check_live_last == datetime.now(timezone.utc).date()    # still live: remembered

    sync.sync(flow.base, force=True)
    assert len(flow.vydl.calls) == 1                   # checked today: not again


# --- listing failures ---

def test_a_confirmed_gone_channel_is_deleted_with_its_videos(flow):
    kept = flow.video('bbbbbbbbbbb', deleted_date=date(2026, 1, 1))
    src = flow.source(UC_A, videos=['aaaaaaaaaaa', kept], archive_full=True, archive_part=True)
    flow.ydl.routes[videos_tab(UC_A)] = dl_error('ERROR: [youtube:tab] x: This channel was terminated')
    sync.sync(flow.base)

    today = datetime.now(timezone.utc).date()
    assert flow.ydl.calls.count(videos_tab(UC_A)) == 1      # a permanent error isn't retried
    assert flow.sleeps == [5, 5]                            # three InnerTube checks, 5 s apart
    assert (src.deleted, src.allow, src.deleted_date, src.deleted_reason) == (True, False, today, GONE)
    assert (src.archive_full, src.archive_part, src.archive_latest) == (False, False, False)
    by_id = {v.extractor_data: v for v in src.videos}
    assert (by_id['aaaaaaaaaaa'].deleted, by_id['aaaaaaaaaaa'].deleted_date) == (True, today)
    assert (by_id['bbbbbbbbbbb'].deleted, by_id['bbbbbbbbbbb'].deleted_date) == (True, date(2026, 1, 1))
    assert _claimed(src) and flow.vydl.calls == []           # no sync after a deletion


@pytest.mark.parametrize('answers, api', [
    ([('live', 'Channel title')], None),                                   # InnerTube says it exists
    ([('gone', GONE), (None, 'unclear answer')], None),                    # gone once, then unsure
    ([('gone', GONE)] * 3, 'has-channel'),                                 # the Data API still has it
    ([('gone', GONE)] * 3, 'api-error'),                                   # the Data API failed
], ids=['says-exists', 'unsure', 'api-has-it', 'api-down'])
def test_an_unconfirmed_deletion_changes_nothing(flow, monkeypatch, answers, api):
    src = flow.source(UC_A, videos=['aaaaaaaaaaa'], archive_full=True)
    flow.browse = list(answers)
    flow.ydl.routes[videos_tab(UC_A)] = dl_error('ERROR: [youtube:tab] x: This channel was terminated')
    if api:
        flow.base.yt_api_key = 'key'

        def channel_batch(ids, key):
            if api == 'api-error':
                raise RuntimeError('quota')
            return {ids[0]: {'id': ids[0]}}
        monkeypatch.setattr(sources.ytapi, 'channel_batch', channel_batch)
    sync.sync(flow.base)

    assert (src.deleted, src.allow, src.archive_full) == (False, True, True)
    assert src.videos[0].deleted is False
    assert _claimed(src)                              # tried again tomorrow


def test_transient_errors_are_retried_ten_seconds_apart(flow):
    src = flow.source(UC_A)
    flow.ydl.routes[videos_tab(UC_A)] = [dl_error('ERROR: HTTP Error 500: Internal Server Error'),
                                         dl_error('ERROR: Unable to download webpage: timed out'),
                                         listing(UC_A, 'aaaaaaaaaaa')]
    sync.fetch(flow.base)
    assert flow.ydl.calls.count(videos_tab(UC_A)) == 3
    assert flow.sleeps == [10, 10]
    assert [v.extractor_data for v in src.videos] == ['aaaaaaaaaaa']


def test_six_failed_attempts_give_up_without_deleting(flow):
    src = flow.source(UC_A, videos=['aaaaaaaaaaa'])
    flow.ydl.routes[videos_tab(UC_A)] = dl_error('ERROR: HTTP Error 500: Internal Server Error')
    flow.browse = [(None, 'unclear')]
    sync.sync(flow.base)
    assert flow.ydl.calls.count(videos_tab(UC_A)) == 6
    assert flow.sleeps == [10] * 5
    assert (src.deleted, src.allow) == (False, True) and _claimed(src)


def test_an_unexpected_exception_skips_the_source_without_retrying(flow):
    src = flow.source(UC_A)
    flow.ydl.routes[videos_tab(UC_A)] = RuntimeError('boom')
    sync.sync(flow.base)
    assert flow.ydl.calls.count(videos_tab(UC_A)) == 1
    assert not src.deleted and _claimed(src)
    assert any('unexpected error' in w for w in flow.base.warnings)


# --- channels without a /videos tab ---

NO_VIDEOS_TAB = 'ERROR: [youtube:tab] x: This channel does not have a videos tab'


def test_a_channel_without_a_videos_tab_uses_the_other_tabs(flow):
    src = flow.source(UC_A)
    flow.ydl.routes.update({
        videos_tab(UC_A): dl_error(NO_VIDEOS_TAB),
        other_tab(UC_A, 'streams'): listing(UC_A, 'sssssssssss'),
    })
    sync.fetch(flow.base)
    assert [v.extractor_data for v in src.videos] == ['sssssssssss']
    assert src.title == f'Channel {UC_A[-3:]}'        # metadata from the tab that answered
    assert flow.ydl.calls.count(videos_tab(UC_A)) == 1


def test_a_channel_with_no_tab_content_backs_off_seven_days(flow):
    src = flow.source(UC_A)
    flow.ydl.routes[videos_tab(UC_A)] = dl_error(NO_VIDEOS_TAB)
    sync.sync(flow.base)
    assert _near(src.sync_next, datetime.now(timezone.utc) + timedelta(days=7))
    assert (src.deleted, src.allow) == (False, True)


def test_a_playlist_without_content_is_skipped(flow):
    src = Source(extractor_data='PL' + 'x' * 32, url='https://www.youtube.com/playlist?list=PL' + 'x' * 32,
                 delta=timedelta(days=5))
    flow.session.add(src)
    flow.session.commit()
    flow.ydl.routes[src.url] = dl_error(NO_VIDEOS_TAB)
    sync.sync(flow.base)
    assert not src.deleted and _claimed(src)
    assert any('playlist has no fetchable content' in w for w in flow.base.warnings)


# --- batches ---

def test_one_failing_source_does_not_stop_the_batch(flow):
    bad = flow.source(UC_A)
    good = flow.source(UC_B)
    flow.ydl.routes.update({videos_tab(UC_A): listing(UC_A, 'aaaaaaaaaaa'),
                            videos_tab(UC_B): listing(UC_B, 'bbbbbbbbbbb')})
    flow.vydl.routes.update({ytdl.video_url('aaaaaaaaaaa'): RuntimeError('boom'),      # not a DownloadError
                             ytdl.video_url('bbbbbbbbbbb'): video_info('bbbbbbbbbbb')})

    with pytest.raises(sync.SourceBatchError) as e:
        sync.sync(flow.base)

    assert e.value.failed == [bad.url]
    assert 'sync: 1 source(s) failed' in str(e.value)
    assert good.sync_next is not None and good.videos[0].description == 'about'
    assert _near(bad.sync_next, datetime.now(timezone.utc) + timedelta(days=1))
    assert flow.ydl.calls.count(videos_tab(UC_A)) == 1     # not taken again in the same run
    assert any('Traceback' in w and 'boom' in w for w in flow.base.warnings)


def test_claim_takes_each_due_source_once(flow):
    now = datetime.now(timezone.utc)
    past = flow.source(UC_A, sync_next=now - timedelta(days=1))
    never = flow.source(UC_B)
    flow.source(UC_C, allow=False)
    flow.source('UC' + 'f' * 21 + 'A', sync_next=now + timedelta(days=1))

    taken = set()
    assert sources.claim_due(flow.base, None, taken) == never
    assert _near(never.sync_next, now + timedelta(days=1))
    never.sync_next = now                              # due again, but this run had it
    assert sources.claim_due(flow.base, None, taken) == past
    assert sources.claim_due(flow.base, None, taken) is None


def test_two_sessions_claim_different_sources(db_engine):
    Session = sessionmaker(bind=db_engine)
    with Session() as s:
        s.add_all(Source(extractor_data=uc, url=videos_tab(uc), delta=timedelta(days=5)) for uc in (UC_A, UC_B))
        s.commit()
    try:
        with Session() as one, Session() as two:
            # the first claim is held open, as by a node that has not committed yet
            first = SimpleNamespace(session=one)
            one.commit = one.flush
            a = sources.claim_due(first, None, set())
            b = sources.claim_due(SimpleNamespace(session=two), None, set())
            assert {a.extractor_data, b.extractor_data} == {UC_A, UC_B}
            one.rollback()
    finally:
        with Session() as s:
            s.execute(delete(Source).where(Source.extractor_data.in_([UC_A, UC_B])))
            s.commit()


def test_find_due_honours_schedule_flags_and_force(flow):
    now = datetime.now(timezone.utc)
    never = flow.source(UC_A)
    past = flow.source('UC' + 'p' * 21 + 'P', sync_next=now - timedelta(days=1))
    future = flow.source('UC' + 'f' * 21 + 'F', sync_next=now + timedelta(days=1))
    flow.source('UC' + 'd' * 21 + 'D', allow=False)
    flow.source('UC' + 'x' * 21 + 'X', deleted=True)

    assert set(sources.find_due(flow.base)) == {never, past}
    assert set(sources.find_due(flow.base, force=True)) == {never, past, future}
    # a URL or ID looks the source up whatever its schedule; update() then decides
    assert sources.find_due(flow.base, future.extractor_data) == [future]


def test_a_source_that_is_not_due_is_fetched_only_with_force(flow):
    future = flow.source(UC_A, sync_next=datetime.now(timezone.utc) + timedelta(days=1))
    flow.ydl.routes[videos_tab(UC_A)] = listing(UC_A, 'aaaaaaaaaaa')
    sync.fetch(flow.base, url=UC_A)
    assert flow.ydl.calls == [] and future.videos == []
    sync.fetch(flow.base, url=UC_A, force=True)
    assert [v.extractor_data for v in future.videos] == ['aaaaaaaaaaa']


def test_disabled_and_deleted_sources_are_never_fetched_even_by_url(flow):
    flow.source(UC_A, allow=False)
    flow.source(UC_B, deleted=True)
    sync.fetch(flow.base, url=UC_A, force=True)
    sync.fetch(flow.base, url=UC_B, force=True)
    assert flow.ydl.calls == []


def test_shard_selects_channels_by_the_last_character(flow):
    for uc in (UC_A, UC_B, UC_C):
        flow.source(uc)
        flow.ydl.routes[videos_tab(uc)] = listing(uc)
    sync.fetch(flow.base, shard='Q')
    assert [u for u in flow.ydl.calls if u.endswith('/videos')] == [videos_tab(UC_B)]
    flow.ydl.calls.clear()
    sync.fetch(flow.base, shard='g')
    assert [u for u in flow.ydl.calls if u.endswith('/videos')] == [videos_tab(UC_C)]


def test_shard_other_selects_what_no_letter_shard_covers(flow):
    playlist = 'PL' + 'x' * 31 + 'k'
    url = f'https://www.youtube.com/playlist?list={playlist}'
    flow.source(UC_A)
    flow.session.add(Source(extractor_data=playlist, url=url, delta=timedelta(days=5)))
    flow.session.commit()
    flow.ydl.routes[videos_tab(UC_A)] = listing(UC_A)
    flow.ydl.routes[url] = listing(playlist)
    sync.fetch(flow.base, shard='other')
    assert flow.ydl.calls == [url]


# --- deleting and undeleting a source ---

def test_undeleting_a_source_restores_only_what_was_deleted_with_it(flow):
    earlier = flow.video('aaaaaaaaaaa', deleted=True, deleted_date=date(2026, 1, 1), deleted_reason='removed')
    alive = flow.video('bbbbbbbbbbb')
    undated = flow.video('ccccccccccc', deleted=True)
    src = flow.source(UC_A, videos=[earlier, alive, undated], archive_full=True)

    sources.mark_deleted(flow.base, src, GONE, deleted_date=date(2026, 6, 1))
    assert (src.deleted, src.allow, src.archive_full) == (True, False, False)
    assert (alive.deleted, alive.deleted_date) == (True, date(2026, 6, 1))
    assert (undated.deleted, undated.deleted_date) == (True, date(2026, 6, 1))
    assert earlier.deleted_date == date(2026, 1, 1)                       # keeps its own date

    sources.mark_undeleted(flow.base, src)
    assert (src.deleted, src.allow, src.deleted_date, src.deleted_reason) == (False, True, None, None)
    assert (alive.deleted, alive.deleted_date) == (False, None)
    assert (undated.deleted, undated.deleted_date) == (False, None)
    assert (earlier.deleted, earlier.deleted_reason) == (True, 'removed')  # YouTube removed it earlier
