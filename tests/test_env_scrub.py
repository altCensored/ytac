import os

import pytest


@pytest.mark.skipif(os.environ.get('YTAC_LIVE_TESTS') == '1', reason='a live run keeps the real environment')
def test_ambient_ytac_env_is_cleared():
    """conftest.py drops YTAC_* before config is imported, so tests don't depend on the shell."""
    left = [n for n in os.environ if n.startswith('YTAC_') and not n.startswith('YTAC_TEST_')]
    assert left == []
