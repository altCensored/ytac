import importlib.util
import os

spec = importlib.util.spec_from_file_location(
    'bump_version',
    os.path.join(os.path.dirname(__file__), '..', '.claude', 'hooks', 'bump_version.py'),
)
bump = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bump)


def test_push_in_repo_dir():
    assert bump.pushes_this_repo('git push', bump.project_dir)


def test_push_after_cd_absolute():
    assert bump.pushes_this_repo(f'cd {bump.project_dir} && git push', '/')


def test_push_after_cd_tilde(monkeypatch):
    monkeypatch.setenv('HOME', os.path.dirname(bump.project_dir))
    name = os.path.basename(bump.project_dir)
    assert bump.pushes_this_repo(f'cd ~/{name} && git push', '/')


def test_push_elsewhere():
    assert not bump.pushes_this_repo('git push', '/tmp')


def test_dry_run_push_is_ignored():
    assert not bump.pushes_this_repo('git push --dry-run', bump.project_dir)
    assert not bump.pushes_this_repo('git push -n origin master', bump.project_dir)


def test_push_of_other_ref_is_ignored():
    assert not bump.pushes_this_repo('git push origin feature/x', bump.project_dir)
    assert not bump.pushes_this_repo('git push origin v2026.1.1.1', bump.project_dir)


def test_push_of_master_refspecs():
    assert bump.pushes_this_repo('git push origin master', bump.project_dir)
    assert bump.pushes_this_repo('git push -u origin HEAD:master', bump.project_dir)


def test_no_archive_delegation():
    assert not hasattr(bump, 'delegate_to_archive')


def test_bump_commits_and_pushes_without_a_tag(tmp_path, monkeypatch, capsys):
    """The nodes install from master by commit; nothing reads tags, so the hook makes none."""
    pyproject = tmp_path / 'pyproject.toml'
    pyproject.write_text('[project]\nversion = "2026.11.5.1"\n[tool.bumpversion]\ncurrent_version = "2026.11.5.1"\n')
    calls = []
    monkeypatch.setattr(bump, 'pyproject_path', str(pyproject))
    monkeypatch.setattr(bump, 'pkg_info_path', str(tmp_path / 'absent'))
    monkeypatch.setattr(bump, 'project_dir', str(tmp_path))
    monkeypatch.setattr(bump, 'read_hook_input', lambda: ('git push', str(tmp_path)))
    monkeypatch.setattr(bump, 'should_bump', lambda *a, **k: True)
    monkeypatch.setattr(bump, 'git', lambda *a: '')
    monkeypatch.setattr(bump.subprocess, 'run', lambda cmd, **k: calls.append(cmd))
    monkeypatch.delenv('BUMP_DRY_RUN', raising=False)

    bump.main()

    assert [c[:2] for c in calls] == [['git', 'add'], ['git', 'commit'], ['git', 'push']]
    assert all('tag' not in c and '--atomic' not in c for c in calls)
    assert calls[-1] == ['git', 'push', '-q', 'origin', 'master']
    assert 'tagged' not in capsys.readouterr().out
    assert 'version = "2026.11.5.1"' not in pyproject.read_text()


def test_bumpversion_config_does_not_tag():
    import tomllib
    with open(os.path.join(bump.project_dir, 'pyproject.toml'), 'rb') as f:
        cfg = tomllib.load(f)['tool']['bumpversion']
    assert cfg['tag'] is False and 'tag_name' not in cfg


def _bump_in_real_repo(tmp_path, monkeypatch):
    """Run the hook's main() in a throwaway git repo with a real add/commit; only the push is recorded."""
    import subprocess as sp

    def run(*cmd):
        sp.run(cmd, cwd=tmp_path, check=True, capture_output=True)

    run('git', 'init', '-q', '-b', 'master')
    for k, v in (('GIT_AUTHOR_NAME', 't'), ('GIT_AUTHOR_EMAIL', 't@t'), ('GIT_COMMITTER_NAME', 't'),
                 ('GIT_COMMITTER_EMAIL', 't@t')):
        monkeypatch.setenv(k, v)
    (tmp_path / '.gitignore').write_text('*.egg-info/\n')
    pyproject = tmp_path / 'pyproject.toml'
    pyproject.write_text('[project]\nversion = "2026.11.5.1"\n[tool.bumpversion]\ncurrent_version = "2026.11.5.1"\n')
    info = tmp_path / 'ytac.egg-info' / 'PKG-INFO'
    info.parent.mkdir()
    info.write_text('Metadata-Version: 2.4\nVersion: 2026.11.5.1\n')
    run('git', 'add', '.gitignore', 'pyproject.toml')
    run('git', 'commit', '-q', '-m', 'init')

    pushes = []
    real_run = sp.run
    monkeypatch.setattr(bump, 'project_dir', str(tmp_path))
    monkeypatch.setattr(bump, 'pyproject_path', str(pyproject))
    monkeypatch.setattr(bump, 'pkg_info_path', str(info))
    monkeypatch.setattr(bump, 'read_hook_input', lambda: ('git push', str(tmp_path)))
    monkeypatch.setattr(bump, 'should_bump', lambda *a, **k: True)
    monkeypatch.setattr(bump.subprocess, 'run',
                        lambda cmd, **k: pushes.append(cmd) if cmd[:2] == ['git', 'push'] else real_run(cmd, **k))
    monkeypatch.delenv('BUMP_DRY_RUN', raising=False)
    bump.main()
    committed = real_run(['git', 'show', '--name-only', '--format=%s', 'HEAD'], cwd=tmp_path,
                         capture_output=True, text=True).stdout.split()
    return pyproject, info, pushes, committed


def test_bump_survives_an_ignored_pkg_info(tmp_path, monkeypatch):
    """An editable install leaves a git-ignored ytac.egg-info/PKG-INFO; `git add` of it used to fail
    after pyproject.toml was rewritten, leaving a half-done bump (2026-11-06)."""
    pyproject, info, pushes, committed = _bump_in_real_repo(tmp_path, monkeypatch)
    assert 'Bump' in committed and 'pyproject.toml' in committed
    assert 'ytac.egg-info/PKG-INFO' not in committed
    assert pushes == [['git', 'push', '-q', 'origin', 'master']]
    assert '2026.11.5.1' not in pyproject.read_text()
    assert '2026.11.5.1' not in info.read_text()  # still rewritten, so the editable install reports the new version

