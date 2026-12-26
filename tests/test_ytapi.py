import io
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from ytac import ytapi


def error(code):
    return HTTPError('url', code, 'error', {}, None)


def call(*answers):
    with patch.object(ytapi.urllib.request, 'urlopen', side_effect=answers) as urlopen, \
            patch.object(ytapi.time, 'sleep'):
        try:
            return ytapi.video_batch(['a'], 'key')
        finally:
            assert urlopen.call_count == len(answers)


def test_503_then_success_returns_the_data():
    assert call(error(503), io.BytesIO(b'{"items": [{"id": "a"}]}')) == {'a': {'id': 'a'}}


@pytest.mark.parametrize('answers', [[error(403)], [error(503)] * 4])
def test_error_is_raised(answers):
    with pytest.raises(HTTPError) as raised:
        call(*answers)
    assert raised.value is answers[-1]
