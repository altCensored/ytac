from unittest.mock import MagicMock, patch

import requests

from ytac import innertube


def _status(body=None, code=200, exc=None, json_error=False):
    resp = MagicMock(status_code=code)
    resp.json.side_effect = ValueError if json_error else None
    resp.json.return_value = body
    with patch.object(innertube.requests, 'post', side_effect=exc, return_value=resp) as post:
        result = innertube.browse_status('UCaaaaaaaaaaaaaaaaaaaaaa')
    return result, post


def _alert(text):
    return {'alerts': [{'alertRenderer': {'text': {'runs': [{'text': text}]}}}]}


def test_live_channel():
    body = {'header': {'pageHeaderRenderer': {}}, 'metadata': {'channelMetadataRenderer': {'title': 'Rick Astley'}}}
    assert _status(body)[0] == ('live', 'Rick Astley')


def test_removed_channel():
    # a removed channel still has a header, but no title and YouTube's alert
    body = {'header': {}, **_alert('This channel was removed because it violated our Community Guidelines.')}
    assert _status(body)[0] == ('gone', 'This channel was removed because it violated our Community Guidelines.')


def test_channel_does_not_exist_simple_text():
    body = {'alerts': [{'alertRenderer': {'text': {'simpleText': 'This channel does not exist.'}}}]}
    assert _status(body)[0] == ('gone', 'This channel does not exist.')


def test_not_available_is_not_gone():
    # a live channel can get this (found by the yt-syncac session); so can transient failures
    body = {'header': {'pageHeaderRenderer': {}}, **_alert('This channel is not available.')}
    assert _status(body)[0] == (None, 'alert: This channel is not available.')
    assert _status(_alert('Something new from YouTube.'))[0][0] is None


def test_playlist_does_not_exist():
    assert _status(_alert('The playlist does not exist.'))[0] == ('gone', 'The playlist does not exist.')


def test_live_playlist_header_without_alert():
    assert _status({'header': {'pageHeaderRenderer': {}}})[0][0] == 'live'


def test_unclear_answers_are_unknown():
    assert _status({})[0][0] is None
    assert _status({'header': {}, 'metadata': {'channelMetadataRenderer': {'title': 'x'}}, **_alert('y')})[0][0] == 'live'
    assert _status(code=500)[0] == (None, 'HTTP 500')
    assert _status(json_error=True)[0] == (None, 'not JSON')
    assert _status(exc=requests.ConnectionError())[0][0] is None


def test_browse_ids():
    assert innertube.browse_id('UCaaaaaaaaaaaaaaaaaaaaaa') == 'UCaaaaaaaaaaaaaaaaaaaaaa'
    assert innertube.browse_id('PLbbbb') == 'VLPLbbbb'
