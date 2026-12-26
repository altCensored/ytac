"""`.env.example` must be readable as is by systemd's EnvironmentFile= and by `docker --env-file`.

Both take each line literally: they keep quotes and `# comment` after a value as part of the value (the
login loaders on the nodes read the file the same way, line by line, not by sourcing it). A shell would drop
a trailing `# comment`, which is why this one is easy to get wrong:
`YTAC_MAINT_INTERVAL=30  # days` made `int()` fail in every unit (found in the www2 rehearsal, 2026-10-31).
"""
import re
from pathlib import Path

ENV_EXAMPLE = Path(__file__).resolve().parent.parent / '.env.example'


def _assignments():
    for number, line in enumerate(ENV_EXAMPLE.read_text().splitlines(), 1):
        if line.strip() and not line.lstrip().startswith('#') and '=' in line:
            yield number, line


def test_no_inline_comments():
    bad = [f'{n}: {line}' for n, line in _assignments() if re.search(r'=[^"\']*\s#', line)]
    assert not bad, 'inline comments in .env.example (systemd would read them as part of the value):\n' + '\n'.join(bad)


def test_numeric_settings_are_plain_numbers():
    for n, line in _assignments():
        key, value = line.split('=', 1)
        if key in ('YTAC_LIVE_CHECK_DAYS', 'YTAC_MAINT_INTERVAL') or key.endswith(('_INTERVAL', '_DAYS', '_MINUTES', '_SECONDS')):
            assert re.fullmatch(r'\d+', value.strip()), f'{n}: {line}'


def test_values_are_plain_key_value():
    # docker --env-file and systemd's EnvironmentFile= keep quotes as part of the value (a quoted
    # YTAC_UPLOAD_FORMAT matched no format and broke every upload on the Docker workers, 2026-11-05), and the
    # login loaders read the file line by line instead of sourcing it: so no quotes, no `export`, no spaces
    # around `=`
    for n, line in _assignments():
        key, value = line.split('=', 1)
        assert not line.startswith('export '), f'{n}: {line}'
        assert key == key.strip() and value == value.lstrip(), f'{n}: {line}'
        assert not value.strip().startswith(('"', "'")), f'{n}: {line}'
