"""Install and verify a Studio SDK artifact in a clean, independent consumer."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from zipfile import ZipFile

from lite3.provenance import capture_build, sdk_sources
from scripts.build.packages import ROOT, VERSION, DIST, build_sdk, service


def artifacts() -> tuple[Path, Path, Path]:
    wheel = DIST / f'lite3_sdk-{VERSION}-py3-none-any.whl'
    source = DIST / f'lite3_sdk-{VERSION}.tar.gz'
    archive = service()
    revision = capture_build(ROOT, [])
    if not wheel.is_file() or not source.is_file():
        build_sdk()
    elif not os.environ.get('GITHUB_ACTIONS'):
        # A checkout can advance without changing VERSION. Rebuild local outputs
        # in that case, while always checking the supplied CI candidate as-is.
        with ZipFile(wheel) as installed:
            manifest = json.loads(installed.read('lite3/_build.json'))
        if (revision.source_dirty is not False or manifest['source_dirty']
                or manifest['source_commit'] != revision.source_commit):
            build_sdk()
    return wheel, source, archive


def verify(wheel: Path, archive: Path) -> dict:
    with ZipFile(wheel) as installed:
        manifest = json.loads(installed.read('lite3/_build.json'))
        build = capture_build(ROOT, [])
        assert manifest['version'] == VERSION
        assert manifest['source_commit'] == build.source_commit
        assert manifest['source_dirty'] == build.source_dirty
        assert installed.read('lite3/lite3-service.zip') == archive.read_bytes()
        assert all(installed.read('lite3/' + name) == data for name, data in sdk_sources(ROOT))
        return manifest


def install(workspace: Path, wheel: Path) -> Path:
    venv = workspace / 'Lite3 SDK'
    subprocess.run(['uv', 'venv', '--python', sys.executable, str(venv)], cwd=workspace, check=True)
    python = venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    subprocess.run(['uv', 'pip', 'install', '--python', str(python), str(wheel)], cwd=workspace, check=True)
    return python


def typecheck(workspace: Path, python: Path, files: list[Path]) -> None:
    config = workspace / 'mypy.ini'
    config.write_text('[mypy]\npython_version = 3.11\nstrict = True\n', encoding='utf-8')
    for file in files:
        shutil.copy(file, workspace)
    env = dict(os.environ)
    for key in ('MYPYPATH', 'PYTHONPATH'):
        env.pop(key, None)
    subprocess.run([sys.executable, '-m', 'mypy', '--config-file', str(config), '--python-executable',
                    str(python), *(file.name for file in files)], cwd=workspace, check=True, env=env)


def check_distribution(workspace: Path) -> None:
    wheel, source, archive = artifacts()
    manifest = verify(wheel, archive)
    with tarfile.open(source) as data:
        data.extractall(workspace / 'source', filter='data')
    unpacked, = (workspace / 'source').iterdir()
    subprocess.run([sys.executable, '-m', 'build', '--wheel', '--no-isolation', '--outdir', str(workspace),
                    str(unpacked)], cwd=workspace, check=True)
    assert verify(workspace / wheel.name, archive) == manifest, 'Rebuilt wheel lost its source identity'
    python = install(workspace, wheel)
    fixtures = ROOT / 'tests/fixtures'
    typecheck(workspace, python, [fixtures / 'sdk_typecheck.py'])
    for device in ('arm', 'dog'):
        subprocess.run([sys.executable, str(ROOT / 'scripts' / f'check_{device}_range_types.py'),
                        '--installed-python', str(python)], cwd=workspace, check=True)
    for name in ('installed_sdk_smoke.py', 'installed_tools_smoke.py'):
        shutil.copy(fixtures / name, workspace)
    manifest['service_sha256'] = hashlib.sha256(archive.read_bytes()).hexdigest()
    (workspace / 'expected-build.json').write_text(json.dumps(manifest), encoding='utf-8')
    subprocess.run([str(python), '-I', '-B', 'installed_tools_smoke.py'], cwd=workspace, check=True, timeout=90)
    print('Verified the installed SDK, source rebuild and service', manifest['service_sha256'])
