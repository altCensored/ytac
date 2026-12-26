"""scripts/postcheck.py's unit checks, against a fake systemctl: no systemd, no DB."""
import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / 'scripts' / 'postcheck.py'
spec = importlib.util.spec_from_file_location('postcheck', SCRIPT)
postcheck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(postcheck)

NOW = 1_793_000_000
HOUR = 3600


class FakeSystemctl:
    """Answers the three systemctl calls postcheck makes, from plain dicts."""

    def __init__(self, timers=(), props=None, failed=()):
        self.timers = list(timers)         # (name, state) of every timer unit file
        self.props = props or {}           # unit -> {property: value}
        self.failed = list(failed)

    def __call__(self, argv):
        if argv[:2] == ['systemctl', 'list-unit-files']:
            return ''.join(f'{name} {state} -\n' for name, state in self.timers)
        if argv[:2] == ['systemctl', 'list-units']:
            return ''.join(f'{unit} loaded failed failed {unit}\n' for unit in self.failed)
        assert argv[:3] == ['systemctl', 'show', '--timestamp=unix']
        unit = argv[3]
        wanted = [argv[i + 1] for i, a in enumerate(argv) if a == '-p']
        return ''.join(f'{k}={self.props.get(unit, {}).get(k, "")}\n' for k in wanted)


def timer_props(service, active='active', nxt='Sat 2026-10-31 03:00:00 UTC'):
    return {'ActiveState': active, 'Unit': service, 'NextElapseUSecRealtime': nxt}


def service_props(result='success', ago_hours=2, active='inactive', status='0', started=True):
    stamp = f'@{NOW - int(ago_hours * HOUR)}' if started else ''
    return {'ActiveState': active, 'Result': result, 'ExecMainStatus': status,
            'ExecMainStartTimestamp': stamp, 'ExecMainExitTimestamp': stamp}


def check(fake, stale_hours=36):
    rep = postcheck.Report()
    postcheck.check_systemd(rep, fake, NOW, stale_hours)
    return rep


def statuses(rep):
    return [(s, n) for s, n, _ in rep.items]


def one(rep, name):
    return [(s, d) for s, n, d in rep.items if n == name]


def healthy():
    return FakeSystemctl(
        timers=[('ytac_refresh.timer', 'enabled'), ('ytac-archive_maint.timer', 'enabled')],
        props={'ytac_refresh.timer': timer_props('ytac_refresh.service'),
               'ytac_refresh.service': service_props(),
               'ytac-archive_maint.timer': timer_props('ytac-archive_maint.service'),
               'ytac-archive_maint.service': service_props(ago_hours=20)})


def test_healthy_units_pass():
    rep = check(healthy())
    assert not rep.counts.get(postcheck.FAIL) and not rep.counts.get(postcheck.WARN)
    assert one(rep, 'ytac_refresh.service')[0][0] == postcheck.PASS
    assert one(rep, 'ytac-archive_maint.service')[0][0] == postcheck.PASS     # ytac-archive units count too
    assert statuses(rep)[0] == (postcheck.PASS, 'no yt-syncac timer enabled')


# real timer names on www (2026-10-31), and ours
@pytest.mark.parametrize('name', ['forcespam.timer', 'pgsync.timer', 'recode.timer', 'ytsmaint.timer',
                                  'sync:A:ys1.timer', 'sync:Q:ys2.timer', 'sync:g:ys3.timer', 'sync:w:ys4.timer',
                                  'yts_upload_part.timer', 'ytsfind.timer'])
def test_every_enabled_yt_syncac_timer_is_a_failure(name):
    rep = check(FakeSystemctl(timers=[(name, 'enabled')]))
    assert one(rep, f'yt-syncac timer enabled: {name}')[0][0] == postcheck.FAIL


@pytest.mark.parametrize('name', ['ytac_sync:A:ys1.timer', 'ytac_refresh.timer', 'ytac_maint.timer',
                                  'ytac-archive_recode.timer', 'ytac-archive_forcespam.timer',
                                  'ytac-archive_upload_full:A:ys1.timer'])
def test_our_timers_are_not_mistaken_for_yt_syncac_ones(name):
    assert not postcheck.LEGACY.match(name) and postcheck.OURS.match(name)


def test_a_disabled_yt_syncac_timer_is_fine():
    rep = check(FakeSystemctl(timers=[('pgsync.timer', 'disabled'), ('sync:A:ys1.timer', 'masked')]))
    assert not rep.counts.get(postcheck.FAIL)


def test_no_ytac_timer_enabled_is_a_warning():
    rep = check(FakeSystemctl(timers=[('apt-daily.timer', 'enabled')]))
    assert one(rep, 'ytac timers')[0][0] == postcheck.WARN


def test_an_inactive_timer_fails_and_its_service_is_not_looked_at():
    fake = FakeSystemctl(timers=[('ytac_maint.timer', 'enabled')],
                         props={'ytac_maint.timer': timer_props('ytac_maint.service', active='inactive')})
    rep = check(fake)
    assert one(rep, 'ytac_maint.timer')[0] == (postcheck.FAIL, 'timer is inactive, not active')
    assert not one(rep, 'ytac_maint.service')


def test_a_failed_last_run_fails_with_its_result_and_exit_status():
    fake = healthy()
    fake.props['ytac_refresh.service'] = service_props(result='exit-code', status='3')
    status, detail = one(check(fake), 'ytac_refresh.service')[0]
    assert status == postcheck.FAIL and 'exit-code' in detail and 'exit 3' in detail


def test_a_unit_that_has_not_run_yet_is_info_with_its_next_run():
    fake = healthy()
    fake.props['ytac_refresh.service'] = service_props(started=False)
    status, detail = one(check(fake), 'ytac_refresh.service')[0]
    assert status == postcheck.INFO and 'not run yet' in detail and 'Sat 2026-10-31 03:00:00 UTC' in detail


def test_a_running_unit_is_info():
    fake = healthy()
    fake.props['ytac_refresh.service'] = service_props(active='activating', ago_hours=1)
    assert one(check(fake), 'ytac_refresh.service')[0][0] == postcheck.INFO


@pytest.mark.parametrize('ago, level', [(35, postcheck.PASS), (37, postcheck.WARN)])
def test_a_stale_last_run_warns_after_the_limit(ago, level):
    fake = healthy()
    fake.props['ytac_refresh.service'] = service_props(ago_hours=ago)
    assert one(check(fake, stale_hours=36), 'ytac_refresh.service')[0][0] == level


def test_failed_units_fail_but_only_ours():
    fake = healthy()
    fake.failed = ['ytac_maint.service', 'status-email-admin@ytac_maint.service', 'apt-daily.service']
    rep = check(fake)
    assert one(rep, 'failed unit: ytac_maint.service')[0][0] == postcheck.FAIL
    assert one(rep, 'failed unit: status-email-admin@ytac_maint.service')[0][0] == postcheck.FAIL
    assert not one(rep, 'failed unit: apt-daily.service')


def test_a_systemctl_without_timestamp_support_does_not_crash():
    # `--timestamp=unix` is systemd 255+; older ones return nothing useful
    fake = healthy()
    fake.props['ytac_refresh.service'] = {'ActiveState': 'inactive', 'Result': 'success',
                                          'ExecMainStartTimestamp': 'Fri 2026-10-30 02:20:05 UTC'}
    assert one(check(fake), 'ytac_refresh.service')[0][0] == postcheck.INFO     # "not run yet", not an error


# --- helpers ---

def test_show_parses_properties():
    run = lambda argv: 'A=1\nB=two=2\nC=\n'
    assert postcheck.show(run, 'x.service', 'A', 'B', 'C') == {'A': '1', 'B': 'two=2', 'C': ''}


@pytest.mark.parametrize('value, expected', [('@1793000000', 1793000000), ('', None), ('n/a', None),
                                             ('Fri 2026-10-30 02:20:05 UTC', None), (None, None)])
def test_unix_reads_only_epoch_stamps(value, expected):
    assert postcheck.unix(value) == expected


def test_connect_is_read_only_and_accepts_sqlalchemy_urls(monkeypatch):
    seen = {}

    class FakePsycopg:
        @staticmethod
        def connect(url, options=None):
            seen.update(url=url, options=options)
            return 'conn'
    monkeypatch.setitem(sys.modules, 'psycopg', FakePsycopg)
    assert postcheck.connect('postgresql+psycopg2://u:p@h/db') == 'conn'
    assert seen['url'] == 'postgresql://u:p@h/db'
    assert 'default_transaction_read_only=on' in seen['options']


# --- main ---

def run_main(monkeypatch, *argv):
    monkeypatch.setattr(sys, 'argv', ['postcheck.py', *argv])
    monkeypatch.delenv('YTAC_DATABASE_URL', raising=False)
    try:
        postcheck.main()
    except SystemExit as e:
        return e.code
    return 0


def test_main_exits_1_when_a_check_fails(monkeypatch, capsys):
    monkeypatch.setattr(postcheck, 'run_command', FakeSystemctl(timers=[('pgsync.timer', 'enabled')]))
    assert run_main(monkeypatch, '--no-db') == 1
    assert 'POSTCHECK FAILED' in capsys.readouterr().out


def test_main_exits_0_on_warnings_only(monkeypatch, capsys):
    monkeypatch.setattr(postcheck, 'run_command', FakeSystemctl())       # no ytac timers: a WARN
    assert run_main(monkeypatch, '--no-db') == 0
    assert 'postcheck passed' in capsys.readouterr().out


def test_main_wants_a_database_unless_told_not_to(monkeypatch):
    assert run_main(monkeypatch, '--no-systemd') == 2                   # argparse error
