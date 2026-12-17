"""Release PR checks and evidence reused by the publisher."""

import json
import os
from pathlib import Path
import re
import subprocess

REPOSITORY = os.environ.get('GITHUB_REPOSITORY', '')
VERSION_PATTERN = r'(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)'


def api(path, *, pages=False):
    flags = ['--paginate', '--slurp'] if pages else []
    data = json.loads(subprocess.check_output(['gh', 'api', *flags, f'repos/{REPOSITORY}/{path}']))
    return [row for page in data for row in page] if pages else data


def version_parts(value):
    if not re.fullmatch(VERSION_PATTERN, value):
        raise ValueError(f'Expected X.Y.Z, got {value!r}')
    return tuple(map(int, value.split('.')))


def validate_version(value, published):
    current = version_parts(value)
    if not published and value != '1.0.0':
        raise ValueError('Complete the first v1.0.0 release before increasing VERSION')
    if published and current <= max(map(version_parts, published)):
        raise ValueError(f'Version {value} must exceed the last published release')


def suggest(previous, changes):
    if not previous:
        return '1.0.0'
    major, minor, patch = version_parts(previous)
    if re.search(r'^(?:\w+(?:\([^\n)]*\))?!:|BREAKING[ -]CHANGE:)', changes, re.MULTILINE):
        return f'{major + 1}.0.0'
    if re.search(r'^feat(?:\([^\n)]*\))?:', changes, re.MULTILINE):
        return f'{major}.{minor + 1}.0'
    return f'{major}.{minor}.{patch + 1}'


HARDWARE_SOURCE = (
    'services/robot/src/',
    'packages/protocol/src/',
    'packages/sdk/src/lite3/connection/',
    'packages/sdk/src/lite3/deployment/',
    'packages/sdk/src/lite3/sdk/managed/',
    'packages/sdk/src/lite3/sdk/devices/',
    'packages/sdk/src/lite3/sdk/_transport.py',
    'apps/studio/src/input/',
    'apps/studio/worker/commands.py',
    'apps/studio/worker/maintenance.py',
)


def declaration(body, sha, comments, changed=()):
    """Require public, commit-specific evidence. A bot cannot approve a waiver."""
    fields = {}
    for line in body.splitlines():
        key, sep, value = line.partition(':')
        if sep and key in {
            'Candidate',
            'Components',
            'Hardware',
            'Evidence',
            'Tester',
            'Environment',
            'Scenarios',
            'Results',
            'Limits',
            'Approver',
            'Reason',
        }:
            if key in fields:
                raise ValueError(f'Duplicate declaration field {key}')
            fields[key] = value.strip()
    if fields.get('Candidate') != sha:
        raise ValueError(f'Update Candidate to {sha} and reassess hardware evidence')
    outcome = fields.get('Hardware')
    required = {
        'verified': ('Tester', 'Environment', 'Scenarios', 'Results', 'Limits'),
        'waived': ('Approver', 'Reason', 'Results'),
        'unnecessary': ('Reason',),
    }
    if outcome not in required:
        raise ValueError('Hardware must be verified, waived or unnecessary')
    names = ('Candidate', 'Components', 'Hardware', 'Evidence', *required[outcome])
    for key in names:
        if not fields.get(key) or fields[key].startswith(('<', 'TODO')):
            raise ValueError(f'Missing {key} in release declaration')
    if outcome == 'unnecessary':
        impact = next((path for path in changed if path.startswith(HARDWARE_SOURCE)), None)
        if impact:
            raise ValueError(f'{impact} requires hardware verification or a human waiver')
    if outcome == 'waived':
        for comment in comments:
            author = comment['user']
            if (
                author['type'] == 'User'
                and comment['author_association'] in ('OWNER', 'MEMBER', 'COLLABORATOR')
                and fields['Approver'] == '@' + author['login']
                and comment['body'].strip() == f'Waive hardware {sha}'
            ):
                fields['Approval'] = comment['html_url']
                names += ('Approval',)
                break
        else:
            raise ValueError(
                'The named human maintainer must comment on the release PR: Waive hardware ' + sha
            )
    return '\n'.join(f'- {key}: {fields[key]}' for key in names)


def evidence_for(pr):
    comments = api(f"issues/{pr['number']}/comments?per_page=100", pages=True)
    files = api(f"pulls/{pr['number']}/files?per_page=100", pages=True)
    changed = [item[key] for item in files for key in ('filename', 'previous_filename') if key in item]
    return declaration(pr['body'] or '', pr['head']['sha'], comments, changed), comments


def release_pr(commit):
    prs = api(f'commits/{commit}/pulls')
    matches = [
        p for p in prs if p['base']['ref'] == 'main' and p['merged_at'] and p['merge_commit_sha'] == commit
    ]
    if len(matches) != 1:
        raise ValueError('Expected one merged release PR for this main commit')
    return matches[0]


def changes(version, commit):
    releases = api('releases?per_page=100', pages=True)
    published = [
        r['tag_name'][1:]
        for r in releases
        if not r['draft'] and not r['prerelease'] and re.fullmatch('v' + VERSION_PATTERN, r['tag_name'])
    ]
    validate_version(version, published)
    last = max(published, key=version_parts, default=None)
    revision = f'v{last}..{commit}' if last else commit
    log = subprocess.check_output(['git', 'log', '--format=%B', revision], encoding='utf-8')
    print(f'Suggested version {suggest(last, log)}. Selected version {version}.')
    if subprocess.check_output(['git', 'tag', '--list', 'v' + version]).strip():
        raise ValueError(f'Tag v{version} already exists')
    return revision


if __name__ == '__main__':
    pr = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text(encoding='utf-8'))['pull_request']
    head = pr['head']['sha']
    changes(Path('VERSION').read_text().strip(), head)
    evidence, _ = evidence_for(pr)
    Path(os.environ['GITHUB_STEP_SUMMARY']).write_text(evidence, encoding='utf-8')
    print('Release policy passed')
