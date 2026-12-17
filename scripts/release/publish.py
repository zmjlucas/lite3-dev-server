"""Publish a complete candidate from its main merge commit. No package is rebuilt here."""

from collections import defaultdict
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from scripts.release.artifacts import VERSION, checksums, digest, filename
from scripts.release.policy import REPOSITORY, api, changes, evidence_for, release_pr

TAG = f'v{VERSION}'
CANDIDATE = Path('dist/candidate')


def windows_evidence(comments, owner, checksum):
    for comment in comments:
        user = comment['user']
        if user['type'] != 'User' or user['login'] != owner:
            continue
        match = re.match(rf'^Windows 11 passed {checksum} build (\d+(?:\.\d+)*)\b', comment['body'].strip())
        if match:
            return (
                f"Windows 11 build {match[1]}. @{owner} verified installation, launch, idle worker response "
                f"and clean exit for `{checksum}`. [Owner report]({comment['html_url']})"
            )
    raise ValueError('Missing Windows 11 owner report for this exact installer')


def compare_assets(release, directory):
    local = {file.name: 'sha256:' + digest(file) for file in directory.iterdir()}
    remote = {item['name']: item['digest'] for item in release['assets']}
    for name, checksum in remote.items():
        if local.get(name) != checksum:
            raise ValueError(f'Unexpected or changed remote file {name}. Retire the failed draft first.')
    return sorted(local.keys() - remote.keys())


def stage_draft(draft, commit, notes, directory):
    """Use the draft and asset responses while GitHub updates its release listing."""
    if draft is None:
        payload = {
            'tag_name': TAG,
            'target_commitish': commit,
            'name': f'Lite3 Studio {VERSION}',
            'body': notes,
            'draft': True,
        }
        draft = json.loads(
            subprocess.check_output(
                ['gh', 'api', '--method', 'POST', f'repos/{REPOSITORY}/releases', '--input', '-'],
                input=json.dumps(payload).encode(),
            )
        )
    if not draft['draft'] or draft['target_commitish'] != commit:
        raise ValueError('Expected an unpublished draft for this commit')
    endpoint = draft['upload_url'].partition('{')[0]
    for name in compare_assets(draft, directory):
        path = directory / name
        asset = subprocess.check_output(
            [
                'gh',
                'api',
                '--method',
                'POST',
                endpoint + '?' + urlencode({'name': name}),
                '--header',
                'Content-Type: application/octet-stream',
                '--header',
                f'Content-Length: {path.stat().st_size}',
                '--input',
                str(path),
            ]
        )
        draft['assets'].append(json.loads(asset))
    if compare_assets(draft, directory):
        raise ValueError('Draft is incomplete')
    return draft


def verify_public(commit):
    published = api(f'releases/tags/{TAG}')
    ref = api(f'git/ref/tags/{TAG}')
    if ref['object']['sha'] != commit or not published['immutable'] or published['draft']:
        raise ValueError(f'Check published tag, commit and immutable status for {TAG}')
    if compare_assets(published, CANDIDATE):
        raise ValueError('Published assets are incomplete')
    with TemporaryDirectory() as directory:
        subprocess.run(['gh', 'release', 'download', TAG, '--dir', directory], check=True)
        if checksums(Path(directory)) != checksums(CANDIDATE) or (
            Path(directory) / 'SHA256SUMS'
        ).read_text() != checksums(CANDIDATE):
            raise ValueError('Public downloads failed verification')


def prepare(commit):
    pr = release_pr(commit)
    evidence, comments = evidence_for(pr)
    span = changes(VERSION, commit)
    history = subprocess.check_output(
        ['git', 'log', '--no-merges', '--format=%s%x1f%b%x1e', span], encoding='utf-8'
    )
    groups = defaultdict(list)
    for change in history.split('\x1e'):
        title, _, body = change.strip().partition('\x1f')
        if not title:
            continue
        kind = title.partition(':')[0].partition('(')[0]
        if '!:' in title or re.search(r'^BREAKING[ -]CHANGE:', body, re.MULTILINE):
            category = 'Breaking changes'
        else:
            category = {'feat': 'Features', 'fix': 'Fixes', 'docs': 'Documentation'}.get(kind, 'Maintenance')
        groups[category].append('- ' + title)
    notes = [
        f"Built from `{commit}` via [PR #{pr['number']}]({pr['html_url']}).",
        '## Install',
        'Download the installer for your OS and CPU. Windows builds are unsigned. '
        'macOS builds use ad-hoc signatures and have no notarization. Your OS can show a warning.',
        f'For Python, run `python -m pip install https://github.com/{REPOSITORY}/releases/download/{TAG}/'
        f'lite3_sdk-{VERSION}-py3-none-any.whl`.',
        '## Verification',
        f"[Hosted checks and images](https://github.com/{REPOSITORY}/actions/runs/{os.environ['GITHUB_RUN_ID']}) "
        'cover Ubuntu 22.04 x64, Windows Server 2025 x64 and macOS 15 on Intel and Apple Silicon. '
        'Windows 10 desktop remains unverified.',
        '## Hardware',
        evidence,
    ]
    for category in ('Breaking changes', 'Features', 'Fixes', 'Documentation', 'Maintenance'):
        if groups[category]:
            notes += ['## ' + category, '\n'.join(groups[category][:50])]
            if len(groups[category]) > 50:
                notes.append(f'See [full history](https://github.com/{REPOSITORY}/commits/{commit}/).')
    return '\n\n'.join(notes), comments


if __name__ == '__main__':
    if os.environ['GITHUB_REF'] != 'refs/heads/main' or os.environ['GITHUB_EVENT_NAME'] != 'push':
        sys.exit('Publishing requires a push to main')
    sha = os.environ['GITHUB_SHA']
    if checksums(CANDIDATE) != (CANDIDATE / 'SHA256SUMS').read_text():
        sys.exit('Release candidate files changed')
    releases = [r for r in api('releases?per_page=100', pages=True) if r['tag_name'] == TAG]
    if releases and not releases[0]['draft']:
        verify_public(sha)
        sys.exit(0)
    if releases and releases[0]['target_commitish'] != sha:
        sys.exit('Retire the unpublished draft for the previous commit before retrying')
    notes, comments = prepare(sha)
    installer_hash = digest(CANDIDATE / filename('windows-x64', 'exe'))
    if sys.argv[1] == 'draft':
        draft = stage_draft(releases[0] if releases else None, sha, notes, CANDIDATE)
        Path(os.environ['GITHUB_STEP_SUMMARY']).write_text(
            f"[Release draft]({draft['html_url']})\n\nWindows installer SHA-256 `{installer_hash}`\n",
            encoding='utf-8',
        )
    elif sys.argv[1] == 'publish':
        (draft,) = releases
        if compare_assets(draft, CANDIDATE):
            sys.exit('Draft is incomplete')
        if VERSION == '1.0.0':
            notes += '\n\n' + windows_evidence(comments, REPOSITORY.split('/')[0], installer_hash)
        subprocess.run(
            ['gh', 'release', 'edit', TAG, '--draft=false', '--latest', '--notes-file', '-'],
            input=notes,
            text=True,
            check=True,
        )
        verify_public(sha)
    else:
        sys.exit('Expected draft or publish')
