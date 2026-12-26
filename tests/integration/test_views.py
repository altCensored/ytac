from datetime import date, timedelta

import pytest
from sqlalchemy import text

from ytac import views
from ytac.db import Source, Video


def _kinds(session):
    return dict(session.execute(text(
        "SELECT relname, relkind FROM pg_class WHERE relname = ANY(:names) AND relnamespace = 'public'::regnamespace"
    ), {'names': views._NAMES}).all())


def test_create_all_is_rerunnable(session):
    views.create_all(session)
    assert _kinds(session) == {name: 'm' for name in views._NAMES}
    views.create_all(session)
    assert _kinds(session) == {name: 'm' for name in views._NAMES}


def test_create_all_replaces_a_plain_table(session):
    session.execute(text('CREATE TABLE mv_playlist (id integer)'))
    views.create_all(session)
    assert _kinds(session)['mv_playlist'] == 'm'


def _names(session, pattern):
    return set(session.execute(text(
        "SELECT relname FROM pg_class WHERE relname LIKE :p AND relnamespace = 'public'::regnamespace"
    ), {'p': pattern}).scalars())


def test_create_all_leaves_the_final_names_and_no_temporary_objects(session):
    views.create_all(session)
    views.create_all(session)                  # the second run is the rebuild-and-swap path
    assert _names(session, '%\\_\\_next') == set()
    expected = {views._INDEX.search(stmt).group(2)
                for name, _, ix_sql in views._VIEWS
                for stmt in views._index_statements(name, ix_sql, views.has_pg_search(session))}
    assert expected <= _names(session, 'ix\\_mv\\_%')


def test_create_all_replaces_a_leftover_from_a_failed_run(session):
    session.execute(text('CREATE TABLE mv_video__next (id integer)'))
    views.create_all(session)
    assert _kinds(session)['mv_video'] == 'm'
    assert _names(session, 'mv\\_video\\_\\_next') == set()


def test_rebuild_keeps_the_rows_and_refresh_still_works(session):
    chan = _source(session, UC_ONE, 'The channel')
    _archived_deleted_video(session, 'keep0000001', chan)
    session.flush()
    views.create_all(session)
    views.create_all(session)
    views.refresh_all(session)                 # CONCURRENTLY needs the unique index under its final name
    assert session.execute(text('SELECT extractor_data FROM mv_video')).scalars().all() == ['keep0000001']
    assert session.execute(text('SELECT count(*) FROM mv_channel')).scalar() == 1


UC_ONE = 'UC' + 'a' * 21 + 'A'
UC_TWO = 'UC' + 'b' * 21 + 'Q'
PL_ONE = 'PL' + 'x' * 31 + 'k'


def _source(session, extractor_data, title):
    kind = 'channel' if extractor_data.startswith('UC') else 'playlist'
    src = Source(extractor_data=extractor_data, title=title, delta=timedelta(days=5),
                 url=f'https://www.youtube.com/{kind}/{extractor_data}')
    session.add(src)
    return src


def _archived_deleted_video(session, video_id, *sources):
    video = Video(extractor_data=video_id, title=f'video {video_id}', description='d', deleted=True,
                  ac_exists=True, added_date=date(2026, 1, 1))
    video.sources.extend(sources)
    session.add(video)
    return video


def _shown_channels(session):
    return {
        ext: (src_ext, src_title)
        for ext, src_ext, src_title in session.execute(text(
            'SELECT extractor_data, source_extractor_data, source_title FROM mv_video'
        )).all()
    }


def test_mv_video_shows_the_channel_not_the_playlist(session):
    # the app joins on source_extractor_data to find the channel's page, and 'PL…' sorts before 'UC…':
    # min() over all sources showed the playlist for a video that is in both (59 live rows, 2026-11-01)
    chan = _source(session, UC_ONE, 'The channel')
    play = _source(session, PL_ONE, 'A playlist')
    _archived_deleted_video(session, 'both0000001', chan, play)
    session.flush()
    views.create_all(session)
    assert _shown_channels(session) == {'both0000001': (UC_ONE, 'The channel')}


def test_mv_video_takes_id_and_title_from_the_same_source(session):
    # a video in two channels: min(title) and min(extractor_data) used to be picked independently
    first = _source(session, UC_ONE, 'Zebra channel')
    second = _source(session, UC_TWO, 'Aardvark channel')
    _archived_deleted_video(session, 'two00000001', first, second)
    session.flush()
    views.create_all(session)
    assert _shown_channels(session) == {'two00000001': (UC_ONE, 'Zebra channel')}


def test_a_video_only_in_a_playlist_is_not_listed_for_now(session):
    # playlists are kept out of the site until their pages are designed (user, 2026-11-01): a video with no
    # channel source would link to a channel page that mv_channel no longer has
    play = _source(session, PL_ONE, 'A playlist')
    _archived_deleted_video(session, 'only0000001', play)
    session.flush()
    views.create_all(session)
    assert _shown_channels(session) == {}


def test_mv_channel_has_no_playlists(session):
    chan = _source(session, UC_ONE, 'The channel')
    play = _source(session, PL_ONE, 'A playlist')
    _archived_deleted_video(session, 'both0000001', chan, play)
    _archived_deleted_video(session, 'pl000000001', play)
    session.flush()
    views.create_all(session)
    rows = session.execute(text('SELECT extractor_data, total, limited FROM mv_channel')).all()
    assert rows == [(UC_ONE, 1, 1)]


def test_mv_channel_leaves_out_a_hidden_channel(session):
    shown = _source(session, UC_ONE, 'The channel')
    hidden = _source(session, UC_TWO, 'The hidden channel')
    hidden.hidden = True
    _archived_deleted_video(session, 'show0000001', shown)
    _archived_deleted_video(session, 'hide0000001', hidden)
    session.flush()
    views.create_all(session)
    assert session.execute(text('SELECT extractor_data FROM mv_channel')).scalars().all() == [UC_ONE]


def test_mv_video_lists_a_video_once_and_skips_one_without_a_source(session):
    chan = _source(session, UC_ONE, 'The channel')
    play = _source(session, PL_ONE, 'A playlist')
    _archived_deleted_video(session, 'once0000001', chan, play)
    _archived_deleted_video(session, 'none0000001')
    session.flush()
    views.create_all(session)
    assert set(_shown_channels(session)) == {'once0000001'}


def _bm25_indexes(session):
    return set(session.execute(text(
        "SELECT ix.relname FROM pg_index i JOIN pg_class ix ON ix.oid = i.indexrelid "
        "JOIN pg_am am ON am.oid = ix.relam WHERE am.amname IN ('paradedb', 'bm25') AND i.indisvalid"
    )).scalars())


def test_no_bm25_indexes_without_pg_search(session):
    if views.has_pg_search(session):
        pytest.skip('pg_search is installed in this database')
    views.create_all(session)
    assert _bm25_indexes(session) == set()


def test_bm25_indexes_with_pg_search(session):
    if not views.has_pg_search(session):
        pytest.skip('pg_search is not installed in this database')
    views.create_all(session)
    assert _bm25_indexes(session) == {f'ix_{name}_bm25' for name in views._BM25}


def test_search_words_counts_title_and_channel_words_and_follows_a_rebuild(session):
    chan = _source(session, UC_ONE, 'Mersey 24')
    a = _archived_deleted_video(session, 'word0000001', chan)
    a.title = 'Holocaust history 1945'
    b = _archived_deleted_video(session, 'word0000002', chan)
    b.title = 'holocaust survivors spotnik'          # an excluded word
    session.flush()
    views.create_all(session)                   # a fresh build: mv_video exists only as mv_video__next first
    words = dict(session.execute(text('SELECT word, ndoc FROM mv_search_words')).all())
    assert words == {'holocaust': 2, 'history': 1, 'survivors': 1, 'mersey': 2}   # numbers left out
    b.title = 'holocaust today'
    session.flush()
    views.create_all(session)                   # a rebuild reads the new mv_video
    views.refresh_all(session)
    words = dict(session.execute(text('SELECT word, ndoc FROM mv_search_words')).all())
    assert words == {'holocaust': 2, 'history': 1, 'today': 1, 'mersey': 2}
    assert session.execute(text(
        "SELECT word FROM mv_search_words WHERE word % 'holocost' ORDER BY similarity(word, 'holocost') DESC LIMIT 1"
    )).scalar() == 'holocaust'
    assert session.execute(text(
        "SELECT word FROM mv_search_words WHERE word % 'mersy' ORDER BY similarity(word, 'mersy') DESC LIMIT 1"
    )).scalar() == 'mersey'
