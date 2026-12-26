from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from ytac import config, proxies
from ytac.ytdl import ytdl_params

A, B, C = 'http://u:p@h:1', 'http://u:p@h:2', 'http://u:p@h:3'


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


class TestCycleStart:
    @pytest.mark.parametrize('now, day, expected', [
        (utc(2026, 11, 10), 9, utc(2026, 11, 9)),
        (utc(2026, 11, 9, 5), 9, utc(2026, 11, 9)),
        (utc(2026, 11, 8), 9, utc(2026, 10, 9)),
        (utc(2027, 1, 3), 9, utc(2026, 12, 9)),
        (utc(2026, 3, 1), 31, utc(2026, 2, 28)),
    ])
    def test_start(self, now, day, expected):
        assert proxies.cycle_start(now, day) == expected


def _session(rows):
    session = MagicMock()
    session.execute.return_value = rows
    return session


class TestChoose:
    def test_no_pool_is_none(self, monkeypatch):
        monkeypatch.setattr(config, 'PROXY_POOL', [])
        assert proxies.choose() is None
        assert proxies.choose(_session([])) is None

    def test_fewest_bytes_wins(self, monkeypatch):
        monkeypatch.setattr(config, 'PROXY_POOL', [A, B, C])
        session = _session([(proxies.key(A), 9_000, 3), (proxies.key(B), 5_000, 2)])
        assert proxies.choose(session, now=utc(2026, 11, 10)) == C  # unused counts as 0 bytes

    def test_ties_are_all_candidates(self, monkeypatch):
        monkeypatch.setattr(config, 'PROXY_POOL', [A, B, C])
        session = _session([(proxies.key(A), 9_000, 3)])
        picks = {proxies.choose(session, now=utc(2026, 11, 10)) for _ in range(100)}
        assert picks == {B, C}

    def test_failed_query_falls_back_to_random_and_rolls_back(self, monkeypatch):
        monkeypatch.setattr(config, 'PROXY_POOL', [A, B])
        session = MagicMock()
        session.execute.side_effect = RuntimeError('db down')
        assert proxies.choose(session) in (A, B)
        session.rollback.assert_called_once()

    def test_without_session_picks_from_pool(self, monkeypatch):
        monkeypatch.setattr(config, 'PROXY_POOL', [A, B])
        assert {proxies.choose() for _ in range(100)} == {A, B}


class TestUsage:
    def test_maps_masked_url_to_bytes_and_count(self):
        out = proxies.usage(_session([('http://***@h:1', 7, 2)]), utc(2026, 11, 9))
        assert out == {'http://***@h:1': (7, 2)}


    def test_counts_only_attempts_that_downloaded(self):
        session = _session([])
        proxies.usage(session, utc(2026, 11, 9))
        sql = str(session.execute.call_args.args[0].compile(compile_kwargs={'literal_binds': True}))
        assert "outcome IN ('success', 'ia_fail', 'transient')" in sql
        assert 'skipped' not in sql and 'yt_fail' not in sql


class TestYtdlParamsPool:
    def test_job_proxy_stays_pinned_over_pool(self, monkeypatch):
        monkeypatch.setattr(config, 'PROXY_POOL', [A])
        monkeypatch.setattr(config, 'VIDEO_PROXY', 'http://video:1')
        assert ytdl_params('video')['proxy'] == 'http://video:1'

    def test_pool_used_when_job_has_no_proxy(self, monkeypatch):
        monkeypatch.setattr(config, 'PROXY_POOL', [A])
        monkeypatch.setattr(config, 'SOURCE_PROXY', None)
        assert ytdl_params('source')['proxy'] == A

    def test_cli_proxy_beats_pool(self, monkeypatch):
        monkeypatch.setattr(config, 'PROXY_POOL', [A])
        assert ytdl_params('source', proxy='http://cli:2')['proxy'] == 'http://cli:2'


def test_proxies_command_lists_pool_and_other_proxies(monkeypatch, capsys):
    from ytac import cli
    monkeypatch.setattr(config, 'PROXY_POOL', [A, B])
    base = MagicMock()
    base.session.execute.return_value = [(proxies.key(A), 2_500_000_000, 5), ('http://***@old:9', 1, 1)]
    monkeypatch.setattr(cli, '_build_base', lambda args: base)
    cli._cmd_proxies(MagicMock())
    out = capsys.readouterr().out
    assert 'http://***@h:1' in out and '2.50 GB' in out and 'pool' in out
    assert 'http://***@h:2' in out and 'http://***@old:9' in out and 'other' in out
    assert 'u:p' not in out
