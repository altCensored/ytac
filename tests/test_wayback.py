from datetime import date
from email.message import Message
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import pytest

from ytac import wayback

UC = 'UC' + 'a' * 22


def test_parse_watch_player_response():
    page = ('var ytInitialPlayerResponse = {"videoDetails":{"videoId":"abcdefghijk","title":"T",'
            f'"channelId":"{UC}","lengthSeconds":"126","shortDescription":"D"}},'
            '"microformat":{"playerMicroformatRenderer":{"uploadDate":"2017-09-07T01:02:03-07:00"}}};')
    assert wayback.parse_watch(page, 'abcdefghijk') == {
        'title': 'T', 'description': 'D', 'published': date(2017, 9, 7), 'duration': 126, 'view_count': None,
        'channel_id': UC, 'channel': None}
    assert wayback.parse_watch(page, 'zzzzzzzzzzz')['title'] is None     # another video's data


def test_parse_watch_meta_and_legacy():
    page = ('<meta property="og:title" content="A &amp; B - YouTube">'
            f'<meta itemprop="channelId" content="{UC}"><meta itemprop="duration" content="PT3M16S">'
            '<span id="watch-video-date" >Aug 24, 2016</span>')
    meta = wayback.parse_watch(page, 'abcdefghijk')
    assert (meta['title'], meta['published'], meta['duration'], meta['channel_id']) == (
        'A & B', date(2016, 8, 24), 196, UC)


def test_a_replayed_429_is_not_throttling():
    def error(code, *names):
        headers = Message()
        for name in names:
            headers[name] = 'x'
        return HTTPError('u', code, 'no', headers, None)
    assert wayback.throttled(error(429))
    assert not wayback.throttled(error(429, 'Memento-Datetime'))
    assert not wayback.throttled(error(503))
    assert not wayback.throttled(TimeoutError())


def test_a_saved_429_is_not_a_failed_lookup():
    captures = [('1', 'u'), ('2', 'u')]
    for error, failed in ((wayback.SavedRefusal, False), (wayback.Failed, True)):
        with patch.object(wayback, '_captures', return_value=captures), \
                patch.object(wayback, '_page', side_effect=[error('u'), '<html></html>']):
            assert wayback._watch(MagicMock(), 'abcdefghijk') == (None, failed)


def test_parse_watch_channel_name():
    page = f'<div class="yt-user-info">\n    <a href="/channel/{UC}" class="a" data-x="y" >A &amp; B</a>\n  </div>'
    assert wayback.parse_watch(page, 'abcdefghijk')['channel'] == 'A & B'


def test_parse_watch_channel_name_from_author_markup():
    page = ('<span itemprop="author" itemscope>\n  <link itemprop="url" href="http://www.youtube.com/user/a">\n'
            '    <link itemprop="name" content="Someone">\n</span>')
    assert wayback.parse_watch(page, 'abcdefghijk')['channel'] == 'Someone'


@pytest.mark.parametrize('before', ['var ytInitialPlayerResponse = null;', 'ytInitialPlayerResponse = [];',
                                    'ytInitialPlayerResponse = oops;', 'ytplayer.config = null;'])
def test_parse_watch_skips_an_assignment_that_is_not_an_object(before):
    page = before + 'ytInitialPlayerResponse = {"videoDetails": {"videoId": "abcdefghijk", "title": "T"}};'
    assert wayback.parse_watch(page, 'abcdefghijk')['title'] == 'T'
    assert wayback.parse_watch(before, 'abcdefghijk')['title'] is None


def test_a_damaged_brotli_body_is_a_failed_lookup():
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'not brotli'
    response.__enter__.return_value.headers.get.return_value = 'br'
    with patch.object(wayback.urllib.request, 'urlopen', return_value=response), \
            patch.object(wayback.time, 'sleep'), pytest.raises(wayback.Failed):
        wayback._get(MagicMock(), 'http://x/')


@pytest.mark.parametrize('page, views, published', [
    ('ytInitialPlayerResponse = {"videoDetails": {"videoId": "abcdefghijk", "viewCount": "119"}};'
     '"dateText":{"simpleText":"Published on Jan 31, 2018"}', 119, date(2018, 1, 31)),
    ('<meta itemprop="interactionCount" content="12813">', 12813, None),
    ('<div class="watch-view-count">7,390</div><span class="watch-video-date" >May 10, 2012</span>',
     7390, date(2012, 5, 10)),
    ('ytplayer.config = {"args": {"video_id": "abcdefghijk", "view_count": "50"}};', 50, None),
    ('<title>YouTube</title>', None, None),
])
def test_parse_watch_view_count_and_date(page, views, published):
    meta = wayback.parse_watch(page, 'abcdefghijk')
    assert (meta['view_count'], meta['published']) == (views, published)


def test_spread_keeps_the_first_and_last():
    assert wayback._spread(list(range(20)), 6) == [0, 4, 8, 11, 15, 19]
    assert wayback._spread([1, 2], 6) == [1, 2]


def test_only_a_feed_entry_is_listed_by_the_feed():
    feed = ('<entry><yt:videoId>aaaaaaaaaaa</yt:videoId>'
            '<media:description>see https://youtube.com/watch?v=bbbbbbbbbbb</media:description></entry>')
    source = MagicMock(extractor_data=UC, uploader_id=None)
    with patch.object(wayback, '_captures', side_effect=lambda base, url: [('1', url)] if 'feeds' in url else []), \
            patch.object(wayback, '_page', return_value=feed):
        assert wayback._listed_ids(MagicMock(), source, []) == {'aaaaaaaaaaa': True, 'bbbbbbbbbbb': False}


def test_classify_and_bisect():
    uc = 'UC' + 'x' * 22
    live = f'<script>"channelMetadataRenderer":{{"title":"a","externalId":"{uc}"}} "This channel does not exist"</script>'
    assert wayback._classify(live, uc) == 'alive'
    assert wayback._classify(f'<meta property="og:title" content="a"> {uc}', uc) == 'alive'
    assert wayback._classify('"text":{"simpleText":"This account has been terminated for spam."}', uc) == 'gone'
    assert wayback._classify('<div>This channel does not exist.</div>', uc) == 'gone'
    assert wayback._classify('Before you continue to YouTube', uc) is None
    states = ['alive', 'alive', None, 'alive', 'gone', 'gone', None, 'gone']
    assert wayback._bisect(range(8), lambda i: states[i]) == (3, 4)
    assert wayback._bisect(range(3), lambda i: 'alive') == (2, None)
    assert wayback._bisect([], None) == (None, None)
