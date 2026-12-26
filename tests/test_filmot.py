from types import SimpleNamespace

import pytest

from ytac import filmot


def test_groups_fit_the_request_limits():
    rows = [SimpleNamespace(video_count=n) for n in (600, 0, None, 5, 20, 21, 90) + (1,) * 12]
    got = list(filmot._groups(rows))
    assert sum(len(g) for g, _ in got) == len(rows)
    for group, per in got:
        assert len(group) <= 10 and len(group) * per <= 200
        assert len(group) == 1 or per >= max(r.video_count or 0 for r in group)


def test_max_credits_stops_before_the_request(monkeypatch):
    monkeypatch.setattr(filmot.urllib.request, 'urlopen', lambda *a, **k: pytest.fail('requested'))
    with pytest.raises(filmot.OutOfCredits):
        filmot.Api('key', max_credits=2).get('getchannelvideos', 3, channelID='UC1')
