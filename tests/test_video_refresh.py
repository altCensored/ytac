import sys
from unittest.mock import MagicMock, patch

import pytest

from ytac import cli, videos


@pytest.mark.parametrize('text, expected', [
    ('dQw4w9WgXcQ', 'dQw4w9WgXcQ'),
    ('https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=3', 'dQw4w9WgXcQ'),
    ('https://youtu.be/dQw4w9WgXcQ', 'dQw4w9WgXcQ'),
    ('https://www.youtube.com/shorts/dQw4w9WgXcQ', 'dQw4w9WgXcQ'),
    ('  dQw4w9WgXcQ\n', 'dQw4w9WgXcQ'),
    ('nope', None),
    ('https://www.youtube.com/channel/UCxxxxxxxxxxxxxxxxxxxxxx', None),
])
def test_video_id(text, expected):
    assert videos.video_id(text) == expected


def _run(argv):
    with (
        patch.object(sys, 'argv', ['ytac', '--db', 'postgresql://x/test', 'video', 'refresh', *argv]),
        patch.object(cli, '_build_base', return_value=MagicMock()),
        patch.object(cli.videos, 'refresh_many', return_value=({'enriched': 1}, [])) as m,
    ):
        cli.main()
    return m.call_args.kwargs


def test_ids_file_and_search(tmp_path):
    f = tmp_path / 'ids.txt'
    f.write_text('# a comment\nhttps://youtu.be/aaaaaaaaaaa\n\nbbbbbbbbbbb\n')
    kw = _run(['ccccccccccc', '--file', str(f), '--search', 'cats', '--limit', '5'])
    assert kw == {'ids': ['ccccccccccc', 'aaaaaaaaaaa', 'bbbbbbbbbbb'], 'search': 'cats', 'limit': 5}


def test_bad_id_is_an_error():
    with pytest.raises(SystemExit) as e:
        _run(['nope'])
    assert e.value.code == 1
