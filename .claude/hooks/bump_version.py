#!/usr/bin/env python3
"""PostToolUse hook: after `git push` of master, bump the version to YYYY.M.D.N,
commit and push (no tag: the nodes pip install from master, pinned by commit).

Ported from yt-syncac's hook (no Docker build). The hook's `if: Bash(git push*)`
filter also lets through commands that are not pushes, so this script re-checks
the command from the hook input and refuses to run unless a real push of new work
to this repo just happened. The push must be its own command: `git push ...`,
optionally after a single `cd <this repo> &&`. `--dry-run` pushes and pushes of other
refs than master are ignored. Pushes made from the ytac-suite root are routed here by
the suite's own dispatcher (ytac-suite/.claude/hooks/bump_version.py).

BUMP_DRY_RUN=1 prints the decision and the new version without changing anything.
"""
import datetime
import json
import os
import re
import shlex
import subprocess
import sys

script_dir = os.path.dirname(os.path.abspath(__file__))
project_dir = os.path.dirname(os.path.dirname(script_dir))
pyproject_path = os.path.join(project_dir, 'pyproject.toml')
pkg_info_path = os.path.join(project_dir, 'ytac.egg-info', 'PKG-INFO')

BRANCH = 'master'
BUMP_SUBJECT_PREFIX = 'Bump version: '
PUSH_COMMAND_RE = re.compile(r'^\s*(?:cd\s+(?P<dir>\S+)\s*&&\s*)?git\s+push\b')
VERSION_RE = re.compile(r'^(version|current_version) = "(\d+\.\d+\.\d+\.\d+)"$', re.MULTILINE)


def git(*args):
    return subprocess.run(
        ['git', *args], cwd=project_dir, capture_output=True, text=True
    ).stdout.strip()


def push_target(command, cwd):
    """The directory a `git push` command runs in, or None if it is not a push."""
    m = PUSH_COMMAND_RE.match(command)
    if not m:
        return None
    target = cwd or ''
    if m.group('dir'):
        target = os.path.join(target, os.path.expanduser(shlex.split(m.group('dir'))[0]))
    return os.path.realpath(target) if target else None


BRANCH_REFS = (BRANCH, f'refs/heads/{BRANCH}', 'HEAD')


def is_real_push(command):
    """True unless the push is a dry run or names refspecs none of which goes to BRANCH."""
    m = PUSH_COMMAND_RE.match(command)
    if not m:
        return False
    args = re.split(r'[;&|]', command[m.end():], maxsplit=1)[0].split()
    if any(a in ('-n', '--dry-run') for a in args):
        return False
    refspecs = [a for a in args if not a.startswith('-')][1:]
    return not refspecs or any(r.split(':')[-1].lstrip('+') in BRANCH_REFS for r in refspecs)


def pushes_this_repo(command, cwd):
    return push_target(command, cwd) == os.path.realpath(project_dir) and is_real_push(command)


def should_bump(command, cwd, branch, head, origin_head, head_subject):
    if branch != BRANCH or not pushes_this_repo(command, cwd):
        return False
    # Push must have landed: local master matches origin/master
    if not head or head != origin_head:
        return False
    # Nothing new since the last bump
    return not head_subject.startswith(BUMP_SUBJECT_PREFIX)


def next_version(current, today):
    prefix = f'{today.year}.{today.month}.{today.day}'
    base, n = current.rsplit('.', 1)
    return f'{prefix}.{int(n) + 1 if base == prefix else 1}'


def read_hook_input():
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return '', ''
    return (data.get('tool_input') or {}).get('command', '') or '', data.get('cwd', '') or ''


def main():
    command, cwd = read_hook_input()
    dry_run = os.environ.get('BUMP_DRY_RUN') == '1'
    bump = should_bump(
        command,
        cwd,
        branch=git('branch', '--show-current'),
        head=git('rev-parse', 'HEAD'),
        origin_head=git('rev-parse', f'origin/{BRANCH}'),
        head_subject=git('log', '-1', '--format=%s'),
    )
    if not bump:
        if dry_run:
            print('no bump')
        sys.exit(0)

    with open(pyproject_path) as f:
        content = f.read()
    versions = {m.group(2) for m in VERSION_RE.finditer(content)}
    if len(versions) != 1:
        print(json.dumps({'systemMessage': f'Version bump skipped: pyproject.toml versions disagree: {sorted(versions)}'}))
        sys.exit(0)
    current = versions.pop()
    new_ver = next_version(current, datetime.date.today())
    if dry_run:
        print(f'bump {current} -> {new_ver}')
        sys.exit(0)

    content = VERSION_RE.sub(lambda m: f'{m.group(1)} = "{new_ver}"', content)
    with open(pyproject_path, 'w') as f:
        f.write(content)
    files = [pyproject_path]
    if os.path.exists(pkg_info_path):
        with open(pkg_info_path) as f:
            info = f.read()
        with open(pkg_info_path, 'w') as f:
            f.write(re.sub(r'^Version: .*$', f'Version: {new_ver}', info, count=1, flags=re.MULTILINE))
        # rewritten so an editable install reports the new version, but never staged: it is git-ignored
        # (*.egg-info/), and `git add` of an ignored path fails after pyproject.toml was already rewritten

    message = f'{BUMP_SUBJECT_PREFIX}{current} → {new_ver}'
    subprocess.run(['git', 'add', *files], cwd=project_dir, check=True)
    subprocess.run(['git', 'commit', '-q', '--no-verify', '-m', message], cwd=project_dir, check=True)
    subprocess.run(['git', 'push', '-q', 'origin', BRANCH], cwd=project_dir, check=True)
    print(json.dumps({'systemMessage': f'Version bumped to {new_ver} and pushed'}))


if __name__ == '__main__':
    main()
