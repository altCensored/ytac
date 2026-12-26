"""The CLI's argument wiring. The systemd units, CUTOVER_RUNBOOK.md and altcensored's admin page
call these exact commands, so a renamed flag or subcommand must fail a test, not a night's timer."""
import pytest

from ytac import cli, sync


@pytest.fixture
def run(monkeypatch):
    """run('channel', 'add', URL) -> (handler name, parsed args); no DB, no network."""
    calls = []
    for name in [n for n in dir(cli) if n.startswith('_cmd_')]:
        monkeypatch.setattr(cli, name, lambda args, name=name: calls.append((name, args)))

    def _run(*argv):
        calls.clear()
        monkeypatch.setattr('sys.argv', ['ytac', *argv])
        cli.main()
        return calls[0] if calls else (None, None)
    return _run


UC = 'UCuAXFkgsw1L7xaCfnd5JJOw'
URL = f'https://www.youtube.com/channel/{UC}'


# every command in CLAUDE.md "Commands" and the runbook's admin.py command map
@pytest.mark.parametrize('argv, handler', [
    (('init',), '_cmd_init'),
    (('init', '--create-views'), '_cmd_init'),
    (('fetch',), '_cmd_fetch'),
    (('fetch', UC, '-f', '--shard', 'Q'), '_cmd_fetch'),
    (('sync',), '_cmd_sync'),
    (('sync', UC), '_cmd_sync'),
    (('sync', '--shard', 'g'), '_cmd_sync'),
    (('sync', '--shard', 'other'), '_cmd_sync'),
    (('refresh',), '_cmd_refresh'),
    (('channel', 'add', URL), '_cmd_channel_add'),
    (('channel', 'add', URL, '--delta', '7'), '_cmd_channel_add'),
    (('channel', 'remove', UC), '_cmd_channel_remove'),
    (('channel', 'enable', UC), '_cmd_channel_enable'),
    (('channel', 'disable', UC), '_cmd_channel_disable'),
    (('channel', 'status'), '_cmd_channel_status'),
    (('channel', 'status', UC, '--brief'), '_cmd_channel_status'),
    (('channel', 'status', '--deleted', '--disabled', '--archive', 'top', '--shard', 'w'),
     '_cmd_channel_status'),
    (('channel', 'set', UC, '--archive', 'all', '--delta', '3'), '_cmd_channel_set'),
    (('channel', 'set', UC, '--deleted'), '_cmd_channel_set'),
    (('channel', 'set', UC, '--deleted', '2026-10-01'), '_cmd_channel_set'),
    (('channel', 'set', UC, '--no-deleted'), '_cmd_channel_set'),
    (('video', 'list'), '_cmd_video_list'),
    (('video', 'list', UC), '_cmd_video_list'),
    (('video', 'parents', 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'), '_cmd_video_parents'),
    (('video', 'refresh', 'dQw4w9WgXcQ', '--limit', '5'), '_cmd_video_refresh'),
    (('video', 'refresh', '--file', 'ids.txt'), '_cmd_video_refresh'),
    (('video', 'refresh', '--search', 'text'), '_cmd_video_refresh'),
    (('maint', 'yt'), '_cmd_maint_yt'),
    (('maint', 'yt', '-f', '--shard', 'A'), '_cmd_maint_yt'),
    (('maint', 'live'), '_cmd_maint_live'),
    (('maint', 'live', UC, '--shard', 'A', '--limit', '100'), '_cmd_maint_live'),
    (('maint', 'status', '--never-yt', '--before-yt', '2026-01-01'), '_cmd_maint_status'),
    (('--db', 'postgresql:///x', '--proxy', 'http://p', '--cookies', 'c.txt', '--netrc', 'sync'),
     '_cmd_sync'),
])
def test_command_reaches_its_handler(run, argv, handler):
    assert run(*argv)[0] == handler


def test_channel_add_defaults_and_values(run):
    _, args = run('channel', 'add', URL)
    assert (args.url, args.delta) == (URL, 5)
    assert run('channel', 'add', URL, '--delta', '9')[1].delta == 9
    assert args.archive == 'none'
    assert run('channel', 'add', URL, '--archive', 'top')[1].archive == 'top'


def test_sync_options_are_parsed(run):
    _, args = run('sync', UC, '-f', '--shard', 'w')
    assert (args.url, args.force, args.shard) == (UC, True, 'w')
    _, args = run('sync')
    assert (args.url, args.force, args.shard) == (None, False, None)


def test_global_options_are_parsed(run):
    _, args = run('--db', 'postgresql:///x', '--proxy', 'http://p', '--cookies', 'c.txt', '--netrc', 'refresh')
    assert (args.db, args.proxy, args.cookies, args.netrc) == ('postgresql:///x', 'http://p', 'c.txt', True)


def test_channel_set_deleted_forms(run):
    assert run('channel', 'set', UC, '--deleted')[1].deleted == 'today'
    assert run('channel', 'set', UC, '--deleted', '2026-10-01')[1].deleted == '2026-10-01'
    _, args = run('channel', 'set', UC, '--no-deleted')
    assert args.no_deleted is True and args.deleted is None


def test_channel_hide_and_unhide(run):
    assert run('channel', 'hide', UC)[1].channel_too is False
    assert run('channel', 'hide', UC, '--channel-too')[1].channel_too is True
    assert run('channel', 'unhide', UC)[0] == '_cmd_channel_unhide'


def test_maint_live_limit_default(run):
    assert run('maint', 'live')[1].limit == 5000


@pytest.mark.parametrize('argv', [
    ('sync', '--shard', 'X'),            # shards are A, Q, g, w
    ('channel', 'status', '--archive', 'some'),
    ('channel', 'add'),                  # needs a URL
    ('nonsense',),
    (),                                  # no command
    ('maint', 'status', '--before-yt', 'yesterday'),
])
def test_bad_arguments_exit_nonzero(run, argv):
    with pytest.raises(SystemExit) as e:
        run(*argv)
    assert e.value.code != 0 or argv == ()


def test_question_mark_means_help(run, capsys):
    with pytest.raises(SystemExit) as e:
        run('sync', '?')
    assert e.value.code == 0
    assert '--shard' in capsys.readouterr().out


def test_group_without_subcommand_prints_help(run, capsys):
    with pytest.raises(SystemExit) as e:
        run('channel')
    assert e.value.code == 0
    assert 'add' in capsys.readouterr().out


def test_version(run, capsys):
    with pytest.raises(SystemExit) as e:
        run('-v')
    assert e.value.code == 0
    assert capsys.readouterr().out.startswith('ytac ')


def test_source_batch_error_exits_1(monkeypatch, capsys):
    def boom(args):
        raise sync.SourceBatchError('sync', ['UCa', 'UCb'])
    monkeypatch.setattr(cli, '_cmd_sync', boom)
    monkeypatch.setattr('sys.argv', ['ytac', 'sync'])
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code == 1
    assert '2 source(s) failed: UCa, UCb' in capsys.readouterr().err


def test_verbose_is_a_global_option_and_off_by_default(run):
    assert run('--verbose', 'sync')[1].verbose is True
    assert run('sync')[1].verbose is False


@pytest.mark.parametrize('verbose', [True, False])
def test_build_base_prints_the_proxy_masked_only_when_verbose(monkeypatch, capsys, verbose):
    monkeypatch.setattr(cli, 'YtacBase', lambda *a, **k: object())
    monkeypatch.setattr(cli.sync, 'init', lambda base: None)
    args = type('A', (), dict(db='postgresql:///x', cookies=None, netrc=False, verbose=verbose,
                              proxy='socks5h://user:secret@proxy.example:1'))()
    cli._build_base(args)
    err = capsys.readouterr().err
    assert 'secret' not in err and 'user' not in err
    expected = ['[ytac] source proxy: socks5h://***@proxy.example:1',
                '[ytac] video proxy: socks5h://***@proxy.example:1'] if verbose else []
    assert err.splitlines() == expected


def test_build_base_needs_a_database_url(monkeypatch, capsys):
    monkeypatch.setattr(cli.config, 'DATABASE_URL', None)
    args = type('A', (), dict(db=None, cookies=None, proxy=None, netrc=False))()
    with pytest.raises(SystemExit) as e:
        cli._build_base(args)
    assert e.value.code == 1
    assert 'YTAC_DATABASE_URL' in capsys.readouterr().err
