"""The migration chain's structure, without a database: SCHEMA_VERSION, _MIGRATIONS and the
functions must agree, or a DB is left half-migrated or a step is silently skipped.
tests/integration/test_migrate.py runs the SQL."""
import inspect
import re
from unittest.mock import MagicMock

import pytest

from ytac import migrate


def test_the_chain_ends_at_the_schema_version():
    # one entry per version step, from _CHAIN_START
    assert migrate._CHAIN_START + len(migrate._MIGRATIONS) == migrate.SCHEMA_VERSION


def test_steps_are_listed_in_order_and_each_one_exists():
    expected = [f'_migrate_v{n}_to_v{n + 1}'
                for n in range(migrate._CHAIN_START, migrate.SCHEMA_VERSION)]
    assert migrate._MIGRATIONS == expected
    for name in expected:
        assert callable(getattr(migrate, name)), name


@pytest.mark.parametrize('name', migrate._MIGRATIONS)
def test_each_step_stamps_the_next_version_and_commits(name):
    source = inspect.getsource(getattr(migrate, name))
    target = int(re.fullmatch(r'_migrate_v\d+_to_v(\d+)', name).group(1))
    assert f"base._set_config('version', \"{target}\")" in source
    assert source.index('base._set_config') < source.rindex('base.session.commit()')
    assert source.lstrip().split('\n', 1)[1].lstrip().startswith('"""'), 'a docstring says what it does'


def _recording(monkeypatch):
    calls = []
    for name in migrate._MIGRATIONS:
        monkeypatch.setattr(migrate, name, lambda base, name=name: calls.append(name))
    return calls


def _base(version):
    base = MagicMock()
    base._get_config.return_value = MagicMock(value=str(version)) if version else None
    return base


def test_a_database_without_a_version_is_stamped_current_and_not_migrated(monkeypatch):
    calls = _recording(monkeypatch)
    base = _base(None)
    migrate.run(base)
    base._set_config.assert_called_once_with('version', str(migrate.SCHEMA_VERSION))
    assert calls == []


def test_a_current_database_runs_no_step(monkeypatch):
    calls = _recording(monkeypatch)
    migrate.run(_base(migrate.SCHEMA_VERSION))
    assert calls == []


@pytest.mark.parametrize('start', [2, 13, 25, migrate.SCHEMA_VERSION - 1])
def test_an_old_database_runs_every_step_from_its_version_in_order(monkeypatch, start):
    calls = _recording(monkeypatch)
    migrate.run(_base(start))
    assert calls == [f'_migrate_v{n}_to_v{n + 1}' for n in range(start, migrate.SCHEMA_VERSION)]


def test_version_1_is_refused(monkeypatch):
    calls = _recording(monkeypatch)
    with pytest.raises(RuntimeError, match='V1'):
        migrate.run(_base(1))
    assert calls == []


def test_each_step_lifts_the_statement_timeout_first(monkeypatch):
    # a per-role timeout must not stop a migration halfway; each step commits, so set it per step
    _recording(monkeypatch)
    base = _base(migrate.SCHEMA_VERSION - 2)
    migrate.run(base)
    sqls = [str(c.args[0]) for c in base.session.execute.call_args_list]
    assert sqls == ['SET LOCAL statement_timeout = 0'] * 2


def test_upload_log_ddl_is_rerunnable():
    # init runs it on every start of an import, and migration v27 on a database that has them
    for stmt in migrate.UPLOAD_LOG_DDL:
        assert 'IF NOT EXISTS' in stmt
