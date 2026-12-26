"""systemd/ holds the cutover's starting-point units. Check what a typo would only reveal at 00:00:
every timer names a service that exists, every ExecStart runs a ytac command the CLI accepts, and
the units keep the settings they copy from yt-syncac's live ones."""
import configparser
import re
import shlex
from pathlib import Path

import pytest

from ytac import cli

SYSTEMD = Path(__file__).resolve().parent.parent / 'systemd'
UNITS = sorted(SYSTEMD.iterdir())
SERVICES = [p for p in UNITS if p.suffix == '.service']
TIMERS = [p for p in UNITS if p.suffix == '.timer']


def _parse(path):
    # systemd allows repeated keys (several ExecStart=); keep them all
    parser = configparser.ConfigParser(strict=False, interpolation=None, delimiters=('=',))
    parser.optionxform = str
    parser.read_string('\n'.join(
        line for line in path.read_text().splitlines() if not line.startswith('#')))
    return parser


def _exec_lines(path):
    return [line.split('=', 1)[1].strip().lstrip('-') for line in path.read_text().splitlines()
            if line.startswith('ExecStart')]


def _ytac_argv(execline):
    """The ytac arguments inside an ExecStart (directly or inside bash -c '...')."""
    m = re.search(r'/usr/local/bin/ytac\s+(.*?)(?:\'|$)', execline)
    return shlex.split(m.group(1)) if m else None


def _shards_of(path):
    return re.findall(r'ytac_sync@(\w+):', path.read_text())


@pytest.fixture
def parse_ok(monkeypatch):
    handled = []
    for name in [n for n in dir(cli) if n.startswith('_cmd_')]:
        monkeypatch.setattr(cli, name, lambda args, name=name: handled.append(name))

    def _check(argv):
        handled.clear()
        monkeypatch.setattr('sys.argv', ['ytac', *argv])
        cli.main()
        return handled[0]
    return _check


def test_units_exist():
    assert SERVICES and TIMERS


@pytest.mark.parametrize('path', TIMERS, ids=lambda p: p.name)
def test_timer_names_an_existing_service(path):
    unit = _parse(path)['Timer']['Unit']
    template = re.sub(r'@[^.]*\.service$', '@.service', unit)
    assert (SYSTEMD / unit).exists() or (SYSTEMD / template).exists(), unit
    assert _parse(path)['Install']['WantedBy'] == 'timers.target'
    assert 'OnCalendar' in _parse(path)['Timer']


def test_sync_timers_cover_each_shard_once():
    timers = [p for p in TIMERS if p.name.startswith('ytac_sync')]
    assert sorted(re.match(r'ytac_sync:(\w+):', p.name).group(1) for p in timers) == ['A', 'Q', 'g', 'other', 'w']
    for p in timers:
        shard = re.match(r'ytac_sync:(\w+):', p.name).group(1)
        assert _parse(p)['Timer']['Unit'].startswith(f'ytac_sync@{shard}:ys')


@pytest.mark.parametrize('path', SERVICES, ids=lambda p: p.name)
def test_service_failure_is_emailed(path):
    assert _parse(path)['Unit']['OnFailure'] == 'status-email-admin@%n.service'


@pytest.mark.parametrize('path', SERVICES, ids=lambda p: p.name)
def test_every_ytac_command_parses(path, parse_ok):
    seen = 0
    for line in _exec_lines(path):
        argv = _ytac_argv(line)
        if argv is None:
            continue                    # psql, redis-cli
        # the sync and wayback units take their shard from the instance name
        argv = [{'$SHARD': 'other', '%i': 'A'}.get(a, a) for a in argv]
        parse_ok(argv)
        seen += 1
    if path.name != 'ytac_refresh.service':
        assert seen
    else:
        assert seen == 1


def test_sync_runs_sync_with_a_shard_from_the_instance():
    line = '\n'.join(_exec_lines(SYSTEMD / 'ytac_sync@.service'))
    assert 'ytac sync --shard $SHARD' in line
    assert 'SHARD=$(echo %i | cut -d : -f 1)' in line


def test_env_file_is_the_nodes_ytac_env():
    for name in ('ytac_sync@.service', 'ytac_maint.service'):
        assert _parse(SYSTEMD / name)['Service']['EnvironmentFile'] == '/opt/altcen/ytac.env'


def test_refresh_runs_as_postgres_and_flushes_redis():
    text = (SYSTEMD / 'ytac_refresh.service').read_text()
    assert _parse(SYSTEMD / 'ytac_refresh.service')['Service']['User'] == 'postgres'
    assert 'TRUNCATE counter' in text
    # refresh before the flush, so the app never re-caches stale pages
    assert 'ytac --db postgresql:///ytac refresh' in text
    # DB 1 only: DB 0 holds API credit counters
    assert 'redis-cli -n 1 FLUSHDB' in text and 'redis-cli -n 0' not in text


def test_maint_runs_live_before_yt_in_one_unit():
    lines = _exec_lines(SYSTEMD / 'ytac_maint.service')
    assert [_ytac_argv(line)[:2] for line in lines] == [['maint', 'live'], ['maint', 'yt']]
