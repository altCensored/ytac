"""The guard against pointing the migrate suites and the other integration suites at one database."""
import os
import subprocess
import sys
from pathlib import Path

from tests.integration import scratch

ROOT = Path(__file__).resolve().parent.parent
A = 'postgresql:///ytac_yt_test?service=one'
B = 'postgresql:///ytac_yt_test?service=two'


def _env(**kw):
    return {k: v for k, v in kw.items() if v is not None}


def _no_connection(url):
    raise AssertionError('identical strings need no connection')


def test_same_string_is_shared():
    env = _env(YTAC_TEST_MIGRATE_URL=A, YTAC_TEST_DATABASE_URL=A)
    assert 'same database' in scratch.shared_database_reason(env, resolve=_no_connection)


def test_different_strings_for_the_same_database_are_shared():
    env = _env(YTAC_TEST_MIGRATE_URL=A, YTAC_TEST_DATABASE_URL=B)
    same = lambda u: ('ytac_yt_test', '127.0.0.1', 5432)
    assert scratch.shared_database_reason(env, resolve=same)


def test_different_databases_are_fine():
    env = _env(YTAC_TEST_MIGRATE_URL=A, YTAC_TEST_DATABASE_URL=B)
    by_url = {A: ('ytac_yt_test', '127.0.0.1', 5432), B: ('ytac_ac_test', '127.0.0.1', 5432)}
    assert scratch.shared_database_reason(env, resolve=by_url.get) is None


def test_same_name_on_another_server_is_fine():
    env = _env(YTAC_TEST_MIGRATE_URL=A, YTAC_TEST_DATABASE_URL=B)
    by_url = {A: ('ytac_yt_test', '10.0.0.1', 5432), B: ('ytac_yt_test', '10.0.0.2', 5432)}
    assert scratch.shared_database_reason(env, resolve=by_url.get) is None


def test_one_variable_alone_is_fine():
    assert scratch.shared_database_reason(_env(YTAC_TEST_MIGRATE_URL=A)) is None
    assert scratch.shared_database_reason(_env(YTAC_TEST_DATABASE_URL=A)) is None
    assert scratch.shared_database_reason({}) is None


def test_unresolvable_urls_are_not_called_shared():
    def boom(url):
        raise OSError('no connection')
    assert scratch.shared_database_reason(_env(YTAC_TEST_MIGRATE_URL=A, YTAC_TEST_DATABASE_URL=B), resolve=boom) is None


def test_pytest_refuses_to_start_with_one_database_for_both():
    """End to end: a child pytest with both variables equal stops before running a test."""
    env = dict(os.environ, YTAC_TEST_MIGRATE_URL=A, YTAC_TEST_DATABASE_URL=A)
    out = subprocess.run([sys.executable, '-m', 'pytest', 'tests/test_db.py', '-q', '-p', 'no:cacheprovider'],
                         cwd=ROOT, env=env, capture_output=True, text=True)
    assert out.returncode == 1
    assert 'name the same database' in out.stdout + out.stderr
    assert 'passed' not in out.stdout


def test_pytest_starts_with_distinct_variables():
    env = dict(os.environ, YTAC_TEST_MIGRATE_URL=A, YTAC_TEST_DATABASE_URL='postgresql:///other?service=x')
    # resolve fails (no such service), which is treated as not shared; the unit test then runs
    out = subprocess.run([sys.executable, '-m', 'pytest', 'tests/test_db.py', '-q', '-p', 'no:cacheprovider'],
                         cwd=ROOT, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
