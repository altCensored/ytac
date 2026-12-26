from unittest.mock import patch

from ytac import videos
from ytac.db import Video


def _refresh(base, **kw):
    with patch.object(videos, 'refresh', return_value='enriched') as m:
        counts, unknown = videos.refresh_many(base, **kw)
    return sorted(c.args[1].extractor_data for c in m.call_args_list), counts, unknown


def test_ids_search_limit_and_unknown(base):
    s = base.session
    s.add_all([
        Video(extractor_data='aaaaaaaaaaa', title='about cats'),
        Video(extractor_data='bbbbbbbbbbb', title='dogs', tags=['cats']),
        Video(extractor_data='ccccccccccc', title='birds'),
    ])
    s.flush()
    assert _refresh(base, ids=['ccccccccccc', 'zzzzzzzzzzz']) == (['ccccccccccc'], {'enriched': 1}, ['zzzzzzzzzzz'])
    refreshed, counts, _ = _refresh(base, search='cats')
    assert refreshed == ['aaaaaaaaaaa', 'bbbbbbbbbbb'] and counts == {'enriched': 2}
    assert _refresh(base, ids=['ccccccccccc'], search='cats')[0] == ['aaaaaaaaaaa', 'bbbbbbbbbbb', 'ccccccccccc']
    assert len(_refresh(base, search='cats', limit=1)[0]) == 1
    assert _refresh(base) == ([], {}, [])
