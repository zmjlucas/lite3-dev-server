"""Normalize native filenames and check the package bytes that the release will distribute."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import zipfile

from scripts.release.ci import RUNNERS

BUNDLES = {
    # Check the standalone image before apt can install extra libraries or binaries.
    'linux-x64': ('AppImage', 'deb'),
    'macos-arm64': ('dmg',),
    'macos-x64': ('dmg',),
    'windows-x64': ('exe',),
}
DIST = Path('dist')
VERSION = Path('VERSION').read_text().strip()
SERVICE = f'lite3-service-{VERSION}.zip'
WHEEL = f'lite3_sdk-{VERSION}-py3-none-any.whl'
SOURCE = f'lite3_sdk-{VERSION}.tar.gz'


def filename(target, extension):
    return f'Lite3-Studio_{VERSION}_{target}.{extension}'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def checksums(directory):
    expected = {SERVICE, WHEEL, SOURCE, 'THIRD-PARTY-NOTICES.txt'}
    expected.update(filename(target, ext) for target in RUNNERS for ext in BUNDLES[target])
    actual = {p.name for p in directory.iterdir()} - {'SHA256SUMS'}
    if actual != expected:
        raise ValueError(f'Missing {expected - actual}, unexpected {actual - expected}')
    lines = []
    for name in sorted(expected):
        path = directory / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f'Empty or invalid asset {name}')
        lines.append(f'{digest(path)}  {name}\n')
    return ''.join(lines)


def check_identity(info, commit):
    if (
        info['version'] != VERSION
        or info['source_commit'] != commit
        or info['source_dirty'] is not False
        or not info['build_id'].startswith('sha256:')
    ):
        raise ValueError(f'Incorrect version, revision or build identity: {info}')


def check_archives(directory, commit):
    archive = directory / SERVICE
    with zipfile.ZipFile(archive) as service:
        if service.testzip():
            raise ValueError('Damaged service archive')
        manifest = json.loads(service.read('_build.json'))
        check_identity(manifest, commit)
        if not manifest['control_protocol'] or not manifest['camera_protocol']:
            raise ValueError('Missing service protocol revisions')
    data = archive.read_bytes()
    with zipfile.ZipFile(directory / WHEEL) as wheel:
        check_identity(json.loads(wheel.read('lite3/_build.json')), commit)
        if wheel.read('lite3/lite3-service.zip') != data:
            raise ValueError('Wheel contains a different service archive')
    with tarfile.open(directory / SOURCE) as source:
        (member,) = (m for m in source if m.name.endswith('/lite3-service.zip'))
        if source.extractfile(member).read() != data:
            raise ValueError('Source distribution contains a different service archive')


if __name__ == '__main__':
    if sys.argv[1] == 'collect':
        target = sys.argv[2]
        bundles = Path('apps/studio/src-tauri/target/release/bundle')
        out = DIST / target
        out.mkdir(exist_ok=True)
        for ext in BUNDLES[target]:
            (package,) = bundles.glob(f'*/*.{ext}')
            shutil.copyfile(package, out / filename(target, ext))
    elif sys.argv[1] == 'assemble':
        check_archives(DIST, os.environ['GITHUB_SHA'])
        out = DIST / 'candidate'
        out.mkdir(exist_ok=True)
        for name in (SERVICE, WHEEL, SOURCE):
            shutil.copyfile(DIST / name, out / name)
        notices = {}
        for target in RUNNERS:
            directory = DIST / target
            for ext in BUNDLES[target]:
                package = directory / filename(target, ext)
                shutil.copyfile(package, out / package.name)
            notices.update(json.loads((directory / 'notices.json').read_text(encoding='utf-8')))
        with (out / 'THIRD-PARTY-NOTICES.txt').open('w', encoding='utf-8') as stream:
            print(Path('LICENSE').read_text(encoding='utf-8'), file=stream)
            for component, text in sorted(notices.items()):
                print(f'\n{component}\n{"=" * len(component)}\n{text}', file=stream)
        (out / 'SHA256SUMS').write_text(checksums(out), encoding='utf-8')
    else:
        sys.exit('Expected collect or assemble')
