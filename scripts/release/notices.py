"""Collect notices from the resolved dependency trees used to build this target."""

from importlib.metadata import distribution
from io import BytesIO
import hashlib
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from packaging.requirements import Requirement

from scripts.release.artifacts import DIST, SERVICE, filename
from scripts.release.installed import install
from scripts.release.linux_notices import appimage_notices

STUDIO = Path('apps/studio')
NAMES = ('license', 'licence', 'copying', 'notice', 'copyright', 'unlicense')


def upstream(path):
    """A few distributions omit the license files in their published source tree."""
    directory = Path('.cache/release-notices')
    directory.mkdir(exist_ok=True, parents=True)
    dest = directory / hashlib.sha256(path.encode()).hexdigest()
    if not dest.exists():
        text = subprocess.check_output(
            [
                'curl',
                '--connect-timeout',
                '10',
                '--max-time',
                '60',
                '--retry',
                '3',
                '--fail',
                '--silent',
                '--show-error',
                '--location',
                f'https://raw.githubusercontent.com/{path}',
            ]
        )
        if not text.strip():
            raise ValueError(f'Missing notice: {path}')
        dest.write_bytes(text)
    return dest.read_text(encoding='utf-8')


def documents(directory):
    return [
        p.read_text(encoding='utf-8', errors='replace')
        for p in sorted(directory.iterdir())
        if p.name.lower().startswith(NAMES) and p.is_file()
    ]


def python_notices():
    root = Path(sys.base_prefix)
    licenses = documents(root) + documents(Path(sysconfig.get_path('stdlib')))
    if not licenses:
        licenses = [upstream(f'python/cpython/v{platform.python_version()}/LICENSE')]
    yield f'CPython {platform.python_version()}', '\n'.join(licenses)

    with (
        ZipFile(DIST / SERVICE) as service,
        ZipFile(BytesIO(service.read('_lite3_dependencies.zip'))) as deps,
    ):
        for name in sorted(deps.namelist()):
            if Path(name).name.lower().startswith(NAMES):
                yield 'Robot package ' + name, deps.read(name).decode()

    pending = [Requirement(r).name for r in distribution('lite3-workspace').requires or []]
    pending.append('pyinstaller')
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        dep = distribution(name)
        if name != 'pyinstaller':
            for dependency in map(Requirement, dep.requires or []):
                if not dependency.marker or dependency.marker.evaluate():
                    pending.append(dependency.name)
        text = [
            dep.locate_file(p).read_text(encoding='utf-8', errors='replace')
            for p in dep.files or []
            if p.name.lower().startswith(NAMES) and p.suffix != '.py'
        ]
        if not text and name == 'mcap':
            text = [upstream(f'foxglove/mcap/releases/python/mcap/v{dep.version}/LICENSE')]
        if not text:
            raise ValueError(f'Missing Python license for {name} {dep.version}')
        yield f'Python {name} {dep.version}', '\n'.join(text)


def collect():
    notices = dict(python_notices())
    lock = json.loads((STUDIO / 'package-lock.json').read_text(encoding='utf-8'))
    for key, item in lock['packages'].items():
        path = STUDIO / key
        if not key or item.get('dev') or not path.exists():
            continue
        package = json.loads((path / 'package.json').read_text(encoding='utf-8'))
        texts = documents(path)
        if not texts:
            raise ValueError(f'Missing npm license for {key}')
        notices[f"npm {package['name']} {package['version']}"] = '\n'.join(texts)

    triple = subprocess.check_output(['rustc', '--print', 'host-tuple'], text=True).strip()
    metadata = json.loads(
        subprocess.check_output(
            ['cargo', 'metadata', '--locked', '--format-version', '1', '--filter-platform', triple],
            cwd=STUDIO / 'src-tauri',
        )
    )
    for package in metadata['packages']:
        if package['id'] in metadata['workspace_members']:
            continue
        path = Path(package['manifest_path']).parent
        label = f"Rust {package['name']} {package['version']}"
        texts = documents(path)
        if not texts and package['license_file']:
            texts = [(path / package['license_file']).read_text(encoding='utf-8')]
        repo = package['repository'] or ''
        license_id = package['license'] or ''
        if not texts:
            if repo in {
                'https://github.com/dropbox/rust-alloc-no-stdlib',
                'https://github.com/madsmtm/objc2',
            }:
                revision = json.loads((path / '.cargo_vcs_info.json').read_text())['git']['sha1']
                source = repo.removeprefix('https://github.com/')
                file = 'LICENSE.md' if repo.endswith('/objc2') else 'LICENSE'
                texts.append(upstream(f'{source}/{revision}/{file}'))
            identifiers = re.findall(r'[\w.-]+', license_id)
            if not identifiers:
                raise ValueError(f'Missing license identity for {label}')
            for identifier in identifiers:
                if identifier not in {'OR', 'AND', 'WITH'}:
                    notices['SPDX ' + identifier] = upstream(
                        f'spdx/license-list-data/v3.27.0/text/{identifier}.txt'
                    )
            texts.append('Authors: ' + ', '.join(package['authors']))
        notices[label] = '\n'.join([repo, license_id, *texts])

    rust = Path(subprocess.check_output(['rustc', '--print', 'sysroot'], text=True).strip())
    library = rust / 'share/doc/rust/COPYRIGHT-library.html'
    if library.exists():
        notices['Rust standard library'] = library.read_text(encoding='utf-8')
    if sys.platform == 'linux':
        package = DIST / 'linux-x64' / filename('linux-x64', 'AppImage')
        with TemporaryDirectory() as directory:
            install(package.resolve(), Path(directory))
            notices.update(appimage_notices(Path(directory) / 'squashfs-root'))
    elif sys.platform == 'win32':
        notices['Microsoft Edge WebView2 Runtime (Evergreen)'] = (
            'Copyright Microsoft Corporation. All rights reserved.\n'
            'Lite3 Studio for Windows includes the Evergreen Standalone Installer.\n'
            'To read the Microsoft Software License Terms, select x64 under Evergreen Standalone Installer at\n'
            'https://developer.microsoft.com/en-us/microsoft-edge/webview2/#download-section\n'
            'WebView2 includes Microsoft Defender SmartScreen. When enabled, SmartScreen collects and '
            'sends information about you to Microsoft to check sites and downloads.\n'
            'Microsoft Privacy Statement: https://aka.ms/privacy\n'
            'SmartScreen: https://learn.microsoft.com/en-us/microsoft-edge/privacy-whitepaper#smartscreen'
        )
    return notices


if __name__ == '__main__':
    contents = collect()
    (DIST / sys.argv[1] / 'notices.json').write_text(json.dumps(contents), encoding='utf-8')
    print(f'Collected {len(contents)} release notices for {sys.argv[1]}.')
